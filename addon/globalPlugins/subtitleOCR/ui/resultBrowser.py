# -*- coding: utf-8 -*-
# A part of the subtitleOCR add-on for NVDA.
# This file is covered by the GNU General Public License, version 2 or later.

"""The whole-window OCR result browser.

After a whole-window OCR, this small window lists every recognised line and
owns the keyboard: Up/Down browse the results, the highlight follows the
current line (the exact line in cyan, the candidate recognition region in
yellow), Enter uses the current line as the new region and Escape closes the
window.  Because the window has focus, the arrow keys never reach the video
player underneath.
"""

from __future__ import annotations

import addonHandler
import gui
import wx
from logHandler import log

from .. import capture
from .. import config as cfg
from .. import geometry

addonHandler.initTranslation()


class RegionPickWindow(wx.Frame):
	def __init__(self, lines, imageInfo, basis, overlay, speaker, onDone) -> None:
		# Translators: Title of the whole-window OCR result window.
		super().__init__(None, title=_("选择字幕区域"), style=wx.DEFAULT_FRAME_STYLE | wx.STAY_ON_TOP)
		self._lines = list(lines)
		self._imageInfo = imageInfo
		self._basis = basis
		self._overlay = overlay
		self._speaker = speaker
		self._onDone = onDone
		self._finished = False
		self._items: list[dict] = []
		self._build()
		self._populate()
		self._position()
		self._frameShow()

	# -- construction ------------------------------------------------------
	def _build(self) -> None:
		panel = wx.Panel(self)
		outer = wx.BoxSizer(wx.VERTICAL)

		hint = wx.StaticText(
			panel,
			label=_(
				"整窗识别完成。上下方向键浏览识别结果，高亮框显示将采用的区域；"
				"回车使用当前行作为临时方案，Esc 取消。"
			),
		)
		hint.Wrap(700)
		outer.Add(hint, flag=wx.EXPAND | wx.ALL, border=10)

		self.listBox = wx.ListBox(panel, style=wx.LB_SINGLE | wx.LB_NEEDED_SB)
		outer.Add(self.listBox, proportion=1, flag=wx.EXPAND | wx.LEFT | wx.RIGHT, border=10)
		self.listBox.Bind(wx.EVT_LISTBOX, self._onSelectionChanged)
		self.listBox.Bind(wx.EVT_LISTBOX_DCLICK, lambda event: self._choose("apply"))
		self.listBox.Bind(wx.EVT_KEY_DOWN, self._onListKey)

		self.statusLabel = wx.StaticText(panel, label="")
		self.statusLabel.Wrap(700)
		outer.Add(self.statusLabel, flag=wx.EXPAND | wx.ALL, border=10)

		buttons = wx.BoxSizer(wx.HORIZONTAL)
		applyButton = wx.Button(panel, label=_("使用该区域并继续识别"))
		editButton = wx.Button(panel, label=_("使用并打开区域编辑"))
		cancelButton = wx.Button(panel, label=_("取消"))
		applyButton.SetDefault()
		applyButton.Bind(wx.EVT_BUTTON, lambda event: self._choose("apply"))
		editButton.Bind(wx.EVT_BUTTON, lambda event: self._choose("edit"))
		cancelButton.Bind(wx.EVT_BUTTON, lambda event: self._finish(None))
		for button in (applyButton, editButton, cancelButton):
			buttons.Add(button, flag=wx.LEFT, border=6)
		outer.Add(buttons, flag=wx.ALIGN_RIGHT | wx.ALL, border=10)

		panel.SetSizer(outer)
		self.SetMinSize((600, 420))
		self.SetSize((760, 560))
		self.Bind(wx.EVT_CHAR_HOOK, self._onCharHook)
		self.Bind(wx.EVT_CLOSE, self._onClose)

	def _position(self) -> None:
		base = self._basis
		if base is None:
			self.CentreOnScreen()
			return
		x = base.x + 40
		y = base.y + 40
		self.SetPosition(wx.Point(int(x), int(y)))

	def _ensureForeground(self) -> None:
		if self._finished or not self.IsShown():
			return
		if capture.getForegroundWindow() == self.GetHandle():
			return
		self._speaker.announce(
			# Translators: Fallback hint when the result window cannot take focus.
			_("无法把键盘焦点切到结果窗口，请用 Alt+Tab 切换后再用上下键浏览。"),
		)

	def _frameShow(self) -> None:
		_prePopup()
		try:
			self.Show()
			self.Raise()
			self.listBox.SetFocus()
			# Take the real foreground so arrow keys cannot reach the video.
			capture.activateWindow(self.GetHandle())
			wx.CallAfter(self._ensureForeground)
		finally:
			_postPopup()
		if self._items:
			self.listBox.SetSelection(0)
			self._updateSelection()
			text = self._items[0]["line"].text.strip()
			# Translators: Announced when the whole-window OCR result window opens.
			self._speaker.announce(
				_("共识别到 {count} 行。上下键浏览，回车使用当前行。第一行：{text}").format(
					count=len(self._items),
					text=text,
				),
			)
		else:
			self._speaker.announce(_("没有可用的识别结果"))

	def _populate(self) -> None:
		verticalPad, horizontalPad = cfg.pickPadding()
		for index, line in enumerate(self._lines, start=1):
			text = (line.text or "").strip()
			if not text:
				continue
			rect = self._lineRect(line)
			if rect is None or rect.width <= 0 or rect.height <= 0:
				continue
			lineFractions = geometry.pixelsToFractions(rect, self._basis)
			region = geometry.expandRegionPixels(lineFractions, self._basis, horizontalPad, verticalPad)
			self._items.append({"line": line, "rect": rect, "region": region, "index": index})
			percents = geometry.regionPercents(region)
			self.listBox.Append(
				# Translators: One recognised line in the result browser.
				_("第 {index} 行：{text}（上 {top}%，高 {height}%）").format(
					index=index,
					text=text,
					top=percents["top"],
					height=percents["height"],
				),
			)

	# -- geometry ----------------------------------------------------------
	def _lineRect(self, line) -> geometry.Rect | None:
		try:
			left = self._imageInfo.convertXToScreen(line.left)
			top = self._imageInfo.convertYToScreen(line.top)
			width = self._imageInfo.convertWidthToScreen(line.width)
			height = self._imageInfo.convertHeightToScreen(line.height)
		except Exception:  # noqa: BLE001
			return None
		return geometry.Rect(
			int(round(left)),
			int(round(top)),
			max(1, int(round(width))),
			max(1, int(round(height))),
		)

	# -- interaction -------------------------------------------------------
	def _current(self) -> dict | None:
		index = self.listBox.GetSelection()
		if index < 0 or index >= len(self._items):
			return None
		return self._items[index]

	def _onSelectionChanged(self, event) -> None:
		self._updateSelection()

	def _updateSelection(self) -> None:
		item = self._current()
		if item is None:
			self.statusLabel.SetLabel("")
			return
		regionRect = geometry.fractionsToPixels(item["region"], self._basis)
		if regionRect is not None:
			self._overlay.show(regionRect, item["rect"])
		percents = geometry.regionPercents(item["region"])
		self.statusLabel.SetLabel(
			# Translators: Details of the region that Enter would apply.
			_("将采用：左 {left}% 上 {top}% 宽 {width}% 高 {height}%。回车继续，Esc 取消。").format(
				left=percents["left"],
				top=percents["top"],
				width=percents["width"],
				height=percents["height"],
			),
		)
		self.Layout()

	def _onListKey(self, event) -> None:
		code = event.GetKeyCode()
		if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
			self._choose("apply")
			return
		if code == wx.WXK_ESCAPE:
			self._finish(None)
			return
		event.Skip()

	def _onCharHook(self, event) -> None:
		if event.GetKeyCode() == wx.WXK_ESCAPE:
			self._finish(None)
			return
		event.Skip()

	def _choose(self, action: str) -> None:
		item = self._current()
		if item is None:
			self._speaker.announce(_("请先选择一行识别结果"))
			return
		self._finish(
			{
				"action": action,
				"region": dict(item["region"]),
				"line": item["rect"],
				"text": item["line"].text.strip(),
				"index": item["index"],
			},
		)

	# -- closing -----------------------------------------------------------
	def _finish(self, result) -> None:
		if self._finished:
			return
		self._finished = True
		try:
			self._overlay.hide()
		except Exception:  # noqa: BLE001
			pass
		callback, self._onDone = self._onDone, None
		self.Hide()
		if callback is not None:
			try:
				callback(result)
			except Exception:  # noqa: BLE001
				log.exception("subtitleOCR: region picker callback failed")
		self.Destroy()

	def closeSilently(self) -> None:
		"""Close without invoking the callback (used when recognition stops)."""
		if self._finished:
			return
		self._finished = True
		self._onDone = None
		try:
			self._overlay.hide()
		except Exception:  # noqa: BLE001
			pass
		self.Hide()
		self.Destroy()

	def _onClose(self, event) -> None:
		self._finish(None)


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
