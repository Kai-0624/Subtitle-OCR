# -*- coding: utf-8 -*-
# A part of the subtitleOCR add-on for NVDA.
# This file is covered by the GNU General Public License, version 2 or later.

"""Interactive region editing in a small focus-holding window.

The editor is deliberately a real (but tiny) window instead of a set of global
arrow shortcuts: while it has focus, plain Left/Right and Up/Down never reach
the video player underneath, exactly like NVDA's own OCR result window.
Left/Right selects one of the parameters, Up/Down adjusts it (or switches the
recognition scheme when the "方案" item is selected), Shift makes the step
coarser, Enter saves and Escape cancels.

Every change is written to a *temporary* copy of the active scheme, so the
presets and the user's own schemes are never modified by an experiment.
"""

from __future__ import annotations

import threading

import addonHandler
import gui
import wx
from logHandler import log

from . import a11y
from . import capture
from . import config as cfg
from . import engines
from . import geometry
from . import modelPacks

addonHandler.initTranslation()

STEP = 0.005
COARSE_FACTOR = 10
PREVIEW_DELAY_MS = 500
#: Bounded wait for the preview engine threads when the editor closes.  The
#: preview only recognises one small crop, so this is a safety net for a stuck
#: native call; it must stay small because it runs on NVDA's main thread.
PREVIEW_JOIN_TIMEOUT_S = 2.0

#: "mode" is listed first so that entering the editor immediately offers the
#: recognition scheme (the former NVDA+Alt+PageUp behaviour).
OPTIONS = ("mode", "top", "bottom", "left", "right", "x", "y", "width", "height")

OPTION_LABELS = {
	"mode": _("识别方案"),
	"top": _("上边缘"),
	"bottom": _("下边缘"),
	"left": _("左边缘"),
	"right": _("右边缘"),
	"y": _("整体上下位置"),
	"x": _("整体左右位置"),
	"width": _("区域左右宽度"),
	"height": _("区域上下高度"),
}

#: Short spoken hint for the direction of Up/Down on each item.  Up always
#: moves a boundary or the whole region towards the top-left corner, except
#: for the right edge, where Up moves the edge to the right; width and height
#: grow.  Down does the opposite.  Keeping this in one place makes the
#: behaviour predictable and easy to announce.
ADJUST_HINTS = {
	"top": _("上调上移，下调下移"),
	"bottom": _("上调上移，下调下移"),
	"left": _("上调左移，下调右移"),
	"right": _("上调右移，下调左移"),
	"y": _("上调上移，下调下移"),
	"x": _("上调左移，下调右移"),
	"width": _("上调变宽，下调变窄"),
	"height": _("上调变高，下调变矮"),
}

EDGE_OPTIONS = frozenset(("top", "bottom", "left", "right"))


def adjustRegion(region, option: str, delta: float) -> dict:
	"""Return a new region with one parameter adjusted by ``delta`` (fraction).

	``delta`` is positive for the Up arrow.  The right edge uses the intuitive
	mapping "Up increases the value", so Up drags it to the right and Down to
	the left.  The other edges and the whole region move towards the top-left
	corner when ``delta`` is positive, while width and height grow.  Down does
	the opposite.
	"""
	if option == "right":
		return geometry.shiftEdge(region, "right", delta)
	if option in EDGE_OPTIONS:
		return geometry.shiftEdge(region, option, -delta)
	if option == "x":
		return geometry.translateRegion(region, -delta, 0.0)
	if option == "y":
		return geometry.translateRegion(region, 0.0, -delta)
	if option == "width":
		return geometry.resizeRegion(region, "width", delta)
	if option == "height":
		return geometry.resizeRegion(region, "height", delta)
	return geometry.normalizeRegion(region)


class RegionEditor:
	"""A small window that owns the keyboard while a region is edited.

	Callbacks
	---------
	``ensureTemporary(scheme)``
		Return the temporary scheme that must receive edits (the plugin creates
		one from ``scheme`` when needed).
	``cycleScheme(delta)``
		Activate the next/previous scheme and return it (used by "识别方案").
	``saveScheme()``
		Persist the scheme store (called after every change, throttled by the
		plugin).
	``onFinished(save)``
		Called exactly once when the editor closes.
	"""

	def __init__(
		self,
		scheme: dict,
		overlay,
		hwnd: int,
		speaker,
		ensureTemporary,
		cycleScheme,
		saveScheme,
		onFinished,
	) -> None:
		self._scheme = scheme
		self._overlay = overlay
		self._hwnd = hwnd
		self._speaker = speaker
		self._ensureTemporary = ensureTemporary
		self._cycleScheme = cycleScheme
		self._saveScheme = saveScheme
		self._onFinished = onFinished
		self._index = 0
		self._active = False
		self._finished = False
		self._frame: wx.Frame | None = None
		self._panel: wx.Panel | None = None
		self._rows: list[wx.StaticText] = []
		self._previewEngine = None
		self._previewReady = False
		self._previewBusy = False
		self._previewCall = None
		self._previewThread = None
		self._previewRunThread = None
		self._previewZombies: list = []
		self._previewGeneration = 0
		self._previewLock = threading.Lock()
		self._lastPreviewText = None
		self._lastSpokenPreview = None
		self._hintedOptions = set()
		self._previewSignature = None
		self._tempNoticePending = False

	# -- lifecycle ---------------------------------------------------------
	@property
	def active(self) -> bool:
		return self._active

	@property
	def scheme(self) -> dict:
		return self._scheme

	@property
	def previewAlive(self) -> bool:
		"""Whether a preview thread is still preparing or recognising.

		The plugin uses this as a barrier before it starts the tracker again:
		two ONNX sessions preparing at the same time have crashed the bundled
		runtime, so the editor must be fully quiet first.  Threads that outlive
		the bounded join in :meth:`_stopPreviewEngine` are remembered here; just
		looking at ``_previewThread`` is not enough because that attribute is
		cleared when the stop begins.
		"""
		self._previewZombies = [worker for worker in self._previewZombies if worker.is_alive()]
		for worker in (self._previewThread, self._previewRunThread, *self._previewZombies):
			if worker is not None and worker.is_alive():
				return True
		return False

	def start(self) -> bool:
		if self._active:
			return True
		if self._basis() is None:
			self._speaker.announce(_("找不到目标窗口"))
			return False
		self._active = True
		self._finished = False
		self._index = 0
		self._hintedOptions = set()
		self._createWindow()
		self._updateOverlay()
		self._refresh()
		self._announceEntry()
		self._startPreviewEngine()
		return True

	def finish(self, save: bool) -> None:
		if not self._active or self._finished:
			return
		self._finished = True
		self._active = False
		self._cancelPreview()
		self._stopPreviewEngine(wait=True)
		try:
			self._overlay.hide()
		except Exception:  # noqa: BLE001
			pass
		self._destroyWindow()
		callback, self._onFinished = self._onFinished, None
		if callback is not None:
			try:
				callback(bool(save), self)
			except Exception:  # noqa: BLE001
				log.exception("subtitleOCR: finishing region editing failed")

	def save(self) -> None:
		self.finish(True)

	def cancel(self) -> None:
		self.finish(False)

	# -- window ------------------------------------------------------------
	def _createWindow(self) -> None:
		position = self._windowPosition()
		_prePopup()
		try:
			frame = wx.Frame(
				None,
				# Translators: Title of the region editor window.
				title=_("字幕区域编辑"),
				pos=position,
				size=(640, 560),
				style=wx.DEFAULT_FRAME_STYLE | wx.STAY_ON_TOP,
			)
			frame.Bind(wx.EVT_CHAR_HOOK, self._onCharHook)
			frame.Bind(wx.EVT_CLOSE, self._onClose)
			panel = wx.Panel(frame, style=wx.WANTS_CHARS)
			# The panel holds the keyboard focus, so a screen reader must be able
			# to say what it is instead of announcing a bare "panel".
			a11y.setAccessibleName(panel, _("字幕区域编辑"))

			outer = wx.BoxSizer(wx.VERTICAL)
			self._header = wx.StaticText(panel, label="")
			font = self._header.GetFont()
			font.MakeBold()
			self._header.SetFont(font)
			outer.Add(self._header, flag=wx.EXPAND | wx.ALL, border=10)

			listBox = wx.BoxSizer(wx.VERTICAL)
			for _option in OPTIONS:
				row = wx.StaticText(panel, label="")
				self._rows.append(row)
				listBox.Add(row, flag=wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, border=4)
			outer.Add(listBox, flag=wx.EXPAND | wx.LEFT | wx.RIGHT, border=12)

			self._status = wx.StaticText(panel, label="")
			outer.Add(self._status, flag=wx.EXPAND | wx.ALL, border=12)

			hint = wx.StaticText(
				panel,
				label=_(
					"左右键选择项目，上下键调整；在“识别方案”上用上下键切换方案。"
					"右边缘上调向右、下调向左；其它边缘和整体位置上调向上或向左，下调相反。"
					"宽高：上调变大，下调变小。按住 Shift 加速。回车保存并继续识别，Esc 取消。"
				),
			)
			hint.Wrap(580)
			outer.Add(hint, flag=wx.EXPAND | wx.LEFT | wx.RIGHT, border=12)

			buttons = wx.BoxSizer(wx.HORIZONTAL)
			saveButton = wx.Button(panel, wx.ID_OK, label=_("保存并关闭"))
			cancelButton = wx.Button(panel, wx.ID_CANCEL, label=_("取消"))
			saveButton.Bind(wx.EVT_BUTTON, lambda event: self.save())
			cancelButton.Bind(wx.EVT_BUTTON, lambda event: self.cancel())
			buttons.AddStretchSpacer()
			buttons.Add(cancelButton, flag=wx.RIGHT, border=8)
			buttons.Add(saveButton)
			outer.Add(buttons, flag=wx.EXPAND | wx.ALL, border=12)

			panel.SetSizer(outer)
			frame.SetMinSize((560, 480))
			self._frame = frame
			self._panel = panel
			frame.Show()
			frame.Raise()
			panel.SetFocus()
			# NVDA normally runs with UI access, which lets the editor become the
			# real foreground window even when a full-screen video has focus.
			capture.activateWindow(frame.GetHandle())
			# Keep the focus off the buttons so Space cannot trigger a command by
			# accident; the arrow keys are handled by the frame's char hook.
			wx.CallAfter(panel.SetFocus)
			wx.CallAfter(self._ensureForeground)
		finally:
			_postPopup()
		self._refreshTitle()

	def _windowPosition(self):
		base = capture.monitorRect(self._hwnd)
		if base is None:
			return wx.DefaultPosition
		x = base.x + 40
		y = base.y + 40
		return wx.Point(int(x), int(y))

	def _destroyWindow(self) -> None:
		frame, self._frame = self._frame, None
		self._panel = None
		self._rows = []
		if frame is None:
			return
		try:
			frame.Hide()
			frame.Destroy()
		except Exception:  # noqa: BLE001
			pass

	def _onClose(self, event) -> None:
		# Closing with the title bar behaves like Escape: the experiment is
		# discarded, the temporary scheme is reverted by the plugin.
		self.cancel()

	def _ensureForeground(self) -> None:
		"""Warn when the editor could not become the real foreground window."""
		if not self._active or self._frame is None:
			return
		if capture.getForegroundWindow() == self._frame.GetHandle():
			return
		self._speaker.announce(
			# Translators: Fallback hint when the editor window cannot take focus.
			_("无法把键盘焦点切到编辑窗口，请改用区域编辑的快捷键调整。"),
		)

	# -- keyboard ----------------------------------------------------------
	def _onCharHook(self, event) -> None:
		code = event.GetKeyCode()
		if code == wx.WXK_ESCAPE:
			self.cancel()
			return
		if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
			self.save()
			return
		if code == wx.WXK_LEFT:
			self.nextOption(-1)
			return
		if code == wx.WXK_RIGHT:
			self.nextOption(1)
			return
		if code == wx.WXK_UP:
			self.adjust(1, event.ShiftDown())
			return
		if code == wx.WXK_DOWN:
			self.adjust(-1, event.ShiftDown())
			return
		event.Skip()

	# -- navigation --------------------------------------------------------
	def nextOption(self, delta: int) -> None:
		if not self._active:
			return
		self._index = (self._index + (1 if delta >= 0 else -1)) % len(OPTIONS)
		self._refresh()
		self._announceOption()

	def adjust(self, direction: int, coarse: bool = False) -> None:
		if not self._active:
			return
		option = OPTIONS[self._index]
		if option == "mode":
			self._cycleMode(direction)
			return
		if not self._ensureEditable():
			return
		step = STEP * (COARSE_FACTOR if coarse else 1) * (1 if direction >= 0 else -1)
		before = geometry.normalizeRegion(self._scheme.get("region"))
		after = adjustRegion(before, option, step)
		if after == before:
			# Say why nothing happened instead of repeating the same value, so
			# a key press at the edge of the window does not look broken.
			self._speaker.announce(_("{label}：已经到达可调范围边界").format(label=OPTION_LABELS[option]))
			return
		self._scheme["region"] = after
		self._changed()
		self._updateOverlay()
		self._refresh()
		message = self._rowText(option)
		if self._tempNoticePending:
			# Fold the "this is now a temporary scheme" notice into the same
			# announcement instead of speaking it separately.
			self._tempNoticePending = False
			message = _("{value}（已转为临时方案，原方案不变）").format(value=message)
		self._speaker.announce(message)
		self._schedulePreview()
	def refreshFromScheme(self, scheme: dict) -> None:
		"""Called by the plugin when the scheme or the model is changed outside."""
		self._scheme = scheme
		if not self._active:
			return
		if self._modelSignature() != self._previewSignature:
			# The model or the GPU preference changed while the editor was
			# open; the warm preview engine is stale.
			self._stopPreviewEngine(wait=True)
			self._startPreviewEngine()
		self._refreshTitle()
		self._refresh()
		self._updateOverlay()

	@staticmethod
	def _modelSignature() -> tuple:
		return (
			modelPacks.getPack(cfg.get("modelPack", modelPacks.DEFAULT_PACK)).id,
			cfg.gpuMode(),
		)

	# -- scheme / mode -----------------------------------------------------
	def _ensureEditable(self) -> bool:
		if self._scheme.get("temporary"):
			return True
		newScheme = self._ensureTemporary(self._scheme)
		if newScheme is None:
			return False
		self._scheme = newScheme
		# The notice is appended to the value of the edit that created the
		# temporary scheme, so one key press still produces one announcement.
		self._tempNoticePending = True
		self._refreshTitle()
		return True

	def _cycleMode(self, delta: int) -> None:
		scheme = self._cycleScheme(delta)
		if scheme is None:
			self._speaker.announce(_("没有可用的识别方案"))
			return
		self._scheme = scheme
		self._updateOverlay()
		self._refresh()
		self._refreshTitle()
		percents = geometry.regionPercents(scheme.get("region"))
		self._speaker.announce(
			# Translators: Announced when the recognition scheme is changed in the editor.
			_("{name}。区域 左 {left}% 上 {top}% 右 {right}% 下 {bottom}%").format(
				name=scheme.get("name") or "",
				left=percents["left"],
				top=percents["top"],
				right=percents["right"],
				bottom=percents["bottom"],
			),
		)
		self._schedulePreview()

	def _changed(self) -> None:
		self._saveScheme()

	# -- rendering ---------------------------------------------------------
	def _basis(self):
		return capture.basisRect(self._scheme, self._hwnd)

	def _refreshTitle(self) -> None:
		if self._frame is None:
			return
		base = _("字幕区域编辑")
		if self._scheme.get("temporary"):
			self._frame.SetTitle(_("{title}（临时方案）").format(title=base))
		else:
			self._frame.SetTitle(base)

	def _refresh(self) -> None:
		if self._frame is None or self._panel is None:
			return
		scheme = self._scheme
		basisLabel = _("当前窗口") if scheme.get("basis") != geometry.BASIS_SCREEN else _("当前显示器")
		percents = geometry.regionPercents(scheme.get("region"))
		# Translators: Header of the region editor.
		header = _("识别方案：{name}（{basis}）。区域 左 {left}% 上 {top}% 右 {right}% 下 {bottom}%").format(
			name=scheme.get("name") or "",
			basis=basisLabel,
			left=percents["left"],
			top=percents["top"],
			right=percents["right"],
			bottom=percents["bottom"],
		)
		if scheme.get("temporary"):
			header = _("{header}（临时方案）").format(header=header)
		self._header.SetLabel(header)
		# The header lists four edges, so it can be wider than the window.
		self._header.Wrap(580)
		for index, option in enumerate(OPTIONS):
			marker = "▶ " if index == self._index else "   "
			self._rows[index].SetLabel(marker + self._rowText(option))
			self._rows[index].SetForegroundColour(wx.Colour(0, 80, 200) if index == self._index else wx.Colour(0, 0, 0))
		self._refreshStatus()
		self._panel.Layout()

	def _refreshStatus(self) -> None:
		if self._status is None:
			return
		if self._lastPreviewText is None:
			self._status.SetLabel(_("预览：移动区域后会显示识别结果"))
		elif self._lastPreviewText:
			self._status.SetLabel(_("预览：{text}").format(text=self._lastPreviewText))
		else:
			self._status.SetLabel(_("预览：没有识别到文字"))

	def _sideName(self) -> str:
		if self._scheme.get("basis") == geometry.BASIS_SCREEN:
			return _("屏幕")
		return _("窗口")

	def _rowText(self, option: str) -> str:
		label = OPTION_LABELS[option]
		scheme = self._scheme
		if option == "mode":
			return _("{label}：{name}").format(label=label, name=scheme.get("name") or "")
		percents = geometry.regionPercents(scheme.get("region"))
		basis = self._basis()
		rect = geometry.fractionsToPixels(scheme.get("region"), basis) if basis else None
		side = self._sideName()
		if option in EDGE_OPTIONS:
			percent = percents[option]
			if rect is not None and basis is not None:
				# Describe where the edge actually is, measured from the side
				# of the window the user is looking at: the right edge is
				# described from the window's right side and the bottom edge
				# from its bottom side, not from the top-left origin.
				if option == "top":
					pixels = rect.y - basis.y
					edge = _("距{side}顶部").format(side=side)
				elif option == "bottom":
					pixels = basis.bottom - rect.bottom
					edge = _("距{side}底部").format(side=side)
				elif option == "left":
					pixels = rect.x - basis.x
					edge = _("距{side}左侧").format(side=side)
				else:
					pixels = basis.right - rect.right
					edge = _("距{side}右侧").format(side=side)
				return _("{label}：{percent}%，{edge} {pixels} 像素").format(
					label=label, percent=percent, edge=edge, pixels=pixels,
				)
			return _("{label}：{percent}%").format(label=label, percent=percent)
		if option == "width":
			pixels = rect.width if rect else 0
			return _("{label}：{percent}%，{pixels} 像素").format(
				label=label, percent=percents["width"], pixels=pixels,
			)
		if option == "height":
			pixels = rect.height if rect else 0
			return _("{label}：{percent}%，{pixels} 像素").format(
				label=label, percent=percents["height"], pixels=pixels,
			)
		if option == "x":
			if rect is not None and basis is not None:
				return _("{label}：{percent}%，距{side}左侧 {pixels} 像素").format(
					label=label, percent=percents["left"], side=side, pixels=rect.x - basis.x,
				)
			return _("{label}：{percent}%").format(label=label, percent=percents["left"])
		if option == "y":
			if rect is not None and basis is not None:
				return _("{label}：{percent}%，距{side}顶部 {pixels} 像素").format(
					label=label, percent=percents["top"], side=side, pixels=rect.y - basis.y,
				)
			return _("{label}：{percent}%").format(label=label, percent=percents["top"])
		return label

	def _updateOverlay(self) -> None:
		basis = self._basis()
		if basis is None:
			return
		rect = geometry.fractionsToPixels(self._scheme.get("region"), basis)
		if rect is not None:
			self._overlay.show(rect)

	def currentRect(self):
		basis = self._basis()
		if basis is None:
			return None
		return geometry.fractionsToPixels(self._scheme.get("region"), basis)

	# -- announcements -----------------------------------------------------
	def _announceEntry(self) -> None:
		option = OPTIONS[self._index]
		# One announcement only: the item, its current value and the keys that
		# work here.  Repeating the item name afterwards was pure noise.
		self._speaker.announce(
			# Translators: Instructions announced when region editing starts.
			_("{value}。左右键换项目，上下键调整，Shift 加速，回车保存，Esc 退出。").format(
				value=self._rowText(option),
			),
		)

	def _announceOption(self) -> None:
		option = OPTIONS[self._index]
		message = self._rowText(option)
		hint = ADJUST_HINTS.get(option)
		if hint and option not in self._hintedOptions:
			# Explain the direction the first time each item is reached; later
			# visits only report the value, so browsing the list stays quick.
			self._hintedOptions.add(option)
			message = _("{value}。{hint}").format(value=message, hint=hint)
		self._speaker.announce(message)

	# -- preview -----------------------------------------------------------
	def _startPreviewEngine(self) -> None:
		self._previewSignature = self._modelSignature()
		if self._previewThread is not None or self.previewAlive or not bool(cfg.get("livePreview", True)):
			# A previous preview worker is still winding down inside a native
			# call; starting another engine now would run two ONNX sessions.
			return
		with self._previewLock:
			self._previewGeneration += 1
			generation = self._previewGeneration
		scheme = dict(self._scheme)
		# Tell the engine the pixel size of the region so that a DirectML
		# detector can compile for the real input shape while the editor opens.
		hint = None
		try:
			basis = capture.basisRect(scheme, self._hwnd)
			rect = geometry.fractionsToPixels(scheme.get("region"), basis) if basis else None
			if rect is not None and rect.width > 0 and rect.height > 0:
				hint = (rect.width, rect.height)
		except Exception:  # noqa: BLE001 - a hint must never block the preview
			hint = None

		def run() -> None:
			engine = None
			try:
				engine = engines.createEngine(scheme)
				if hint is not None:
					engine.setCaptureSize(*hint)
				usable, _reason = engine.isAvailable()
				if not usable:
					return
				engine.prepare()
				with self._previewLock:
					accepted = self._active and generation == self._previewGeneration
					if accepted:
						self._previewEngine = engine
						self._previewReady = True
						engine = None
			except Exception:  # noqa: BLE001 - preview is optional
				log.debug("subtitleOCR: preview engine unavailable", exc_info=True)
			finally:
				if engine is not None:
					self._closePreviewEngine(engine)

		self._previewThread = threading.Thread(target=run, name="subtitleOCR-preview", daemon=True)
		self._previewThread.start()

	def _stopPreviewEngine(self, wait: bool = False) -> None:
		with self._previewLock:
			self._previewGeneration += 1
			thread, self._previewThread = self._previewThread, None
			runThread, self._previewRunThread = self._previewRunThread, None
			engine, self._previewEngine = self._previewEngine, None
			busy = self._previewBusy
			self._previewReady = False
		if wait:
			for worker in (thread, runThread):
				if worker is not None and worker is not threading.current_thread():
					try:
						worker.join(timeout=PREVIEW_JOIN_TIMEOUT_S)
					except Exception:  # noqa: BLE001
						pass
			# Keep references to workers that ignored the bounded join so that
			# previewAlive() can still see them; they close their own engines.
			survivors = [
				worker
				for worker in (thread, runThread)
				if worker is not None and worker.is_alive()
			]
			if survivors:
				with self._previewLock:
					self._previewZombies.extend(survivors)
			with self._previewLock:
				busy = self._previewBusy
		# A preview run that is still inside ``recognize`` owns the engine; it
		# notices that it became stale and closes it itself.  Closing here while
		# the bundled runtime is inside ``run`` used to crash NVDA.
		if engine is not None and not busy:
			self._closePreviewEngine(engine)

	@staticmethod
	def _closePreviewEngine(engine) -> None:
		try:
			engine.close()
		except Exception:  # noqa: BLE001
			log.debug("subtitleOCR: preview engine close failed", exc_info=True)

	def _cancelPreview(self) -> None:
		if self._previewCall is not None:
			try:
				self._previewCall.Stop()
			except Exception:  # noqa: BLE001
				pass
			self._previewCall = None

	def _schedulePreview(self) -> None:
		if not bool(cfg.get("livePreview", True)):
			return
		self._cancelPreview()
		self._previewCall = wx.CallLater(PREVIEW_DELAY_MS, self._runPreview)

	def _runPreview(self) -> None:
		self._previewCall = None
		option = OPTIONS[self._index]
		rect = self.currentRect()
		scheme = self._scheme
		with self._previewLock:
			if not self._active or not self._previewReady or self._previewBusy:
				return
			engine = self._previewEngine
			if engine is None or option == "mode" or rect is None:
				return
			self._previewBusy = True

		def run() -> None:
			text = ""
			try:
				result = capture.captureRegion(rect, preferWgc=bool(cfg.get("preferWgc", False)))
				if not result.blank and self._active and scheme is self._scheme:
					ocrResult = engine.recognize(result.pixels, result.imageInfo)
					text = ocrResult.joinText("space")
			except Exception:  # noqa: BLE001
				text = ""
			finally:
				staleEngine = None
				with self._previewLock:
					self._previewBusy = False
					if self._previewEngine is not engine:
						staleEngine = engine
				if staleEngine is not None:
					self._closePreviewEngine(staleEngine)
			wx.CallAfter(self._showPreview, text)

		runThread = threading.Thread(target=run, name="subtitleOCR-preview-run", daemon=True)
		with self._previewLock:
			self._previewRunThread = runThread
		runThread.start()

	def _showPreview(self, text: str) -> None:
		if not self._active:
			return
		text = (text or "").strip()
		self._lastPreviewText = text
		self._refreshStatus()
		if text and text != getattr(self, "_lastSpokenPreview", None):
			self._lastSpokenPreview = text
			self._speaker.announce(_("预览：{text}").format(text=text))


def _prePopup() -> None:
	mainFrame = getattr(gui, "mainFrame", None)
	if mainFrame is not None:
		try:
			mainFrame.prePopup()
		except Exception:  # noqa: BLE001
			pass


def _postPopup() -> None:
	mainFrame = getattr(gui, "mainFrame", None)
	if mainFrame is not None:
		try:
			mainFrame.postPopup()
		except Exception:  # noqa: BLE001
			pass
