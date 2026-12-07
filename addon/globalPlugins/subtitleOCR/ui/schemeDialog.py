# -*- coding: utf-8 -*-
# A part of the subtitleOCR add-on for NVDA.
# This file is covered by the GNU General Public License, version 2 or later.

"""Non-modal dialogs for managing and editing recognition schemes.

Everything here is deliberately non-modal: ``ShowModal()`` runs a nested wx
event loop that starves NVDA's main thread (the watchdog reported 50 second
freezes), which stops speech until the window is closed.  All windows use
``Show()`` with callbacks instead, and no ``wx.MessageBox``/``wx.TextEntryDialog``
modal helpers are used.
"""

from __future__ import annotations

import json
from pathlib import Path

import addonHandler
import gui
import ui
import wx
from logHandler import log

from .. import capture
from .. import config as cfg
from .. import geometry
from .. import schemes

addonHandler.initTranslation()

BASIS_CHOICES = (
	(geometry.BASIS_WINDOW, _("当前窗口")),
	(geometry.BASIS_SCREEN, _("当前显示器")),
)
INTERRUPT_CHOICES = (
	(cfg.INTERRUPT_REPLACE, _("替换当前朗读")),
	(cfg.INTERRUPT_QUEUE, _("排队朗读")),
)
DET_CHOICES = (640, 960, 1280)
DELETE_CONFIRM_MS = 4000


def _indexOf(values, value) -> int:
	try:
		return list(values).index(value)
	except ValueError:
		return -1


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


def openSchemeManager(plugin, parent=None):
	"""Open (or focus) the single scheme manager window for ``plugin``."""
	existing = getattr(plugin, "schemeDialog", None)
	if existing is not None:
		try:
			existing.Raise()
			existing.listBox.SetFocus()
			return existing
		except Exception:  # noqa: BLE001
			plugin.schemeDialog = None
	_prePopup()
	try:
		dialog = SchemeManagerDialog(parent, plugin)
	finally:
		_postPopup()
	dialog.Show()
	dialog.Raise()
	dialog.listBox.SetFocus()
	return dialog


class SchemeManagerDialog(wx.Dialog):
	def __init__(self, parent, plugin) -> None:
		super().__init__(parent, title=_("识别方案管理"))
		self._plugin = plugin
		self._store = plugin.store
		self._editDialog = None
		self._pendingDeleteId = ""
		self._deleteTimer = wx.Timer(self)
		self.Bind(wx.EVT_TIMER, self._onDeleteTimeout, self._deleteTimer)
		self.Bind(wx.EVT_CLOSE, self._onClose)
		self.Bind(wx.EVT_CHAR_HOOK, self._onCharHook)
		self._build()
		self._refreshList()
		plugin.schemeDialog = self

	# -- construction ------------------------------------------------------
	def _build(self) -> None:
		sizer = wx.BoxSizer(wx.VERTICAL)
		hint = wx.StaticText(
			self,
			label=_(
				"识别方案保存字幕区域和识别方式（刷新频率、去重、播报）。"
				"在区域编辑窗口的“识别方案”项目里用上下键切换方案；"
				"任何修改都会自动写入一个临时方案，不会改动现有方案。"
				"在这里可以新建、编辑、排序、导入导出，把临时方案保存为永久方案；"
				"如果旧版本改乱了内置方案的区域，选中它并点“恢复内置区域”。"
				"识别模型和显卡加速是全局设置，在 NVDA 设置的“字幕识别”里调整。",
			),
		)
		hint.Wrap(660)
		sizer.Add(hint, flag=wx.EXPAND | wx.ALL, border=10)

		self.listBox = wx.ListBox(self, style=wx.LB_SINGLE)
		sizer.Add(self.listBox, proportion=1, flag=wx.EXPAND | wx.LEFT | wx.RIGHT, border=10)
		self.listBox.Bind(wx.EVT_LISTBOX, self._onSelectionChanged)
		self.listBox.Bind(wx.EVT_LISTBOX_DCLICK, self._onEdit)

		grid = wx.GridSizer(cols=3, hgap=8, vgap=8)
		self.newButton = wx.Button(self, label=_("新建"))
		self.duplicateButton = wx.Button(self, label=_("复制"))
		self.renameButton = wx.Button(self, label=_("重命名"))
		self.editButton = wx.Button(self, label=_("编辑"))
		self.deleteButton = wx.Button(self, label=_("删除"))
		self.upButton = wx.Button(self, label=_("上移"))
		self.downButton = wx.Button(self, label=_("下移"))
		self.activateButton = wx.Button(self, label=_("设为当前"))
		self.restoreButton = wx.Button(self, label=_("恢复内置区域"))
		for button, handler in (
			(self.newButton, self._onNew),
			(self.duplicateButton, self._onDuplicate),
			(self.renameButton, self._onRename),
			(self.editButton, self._onEdit),
			(self.deleteButton, self._onDelete),
			(self.upButton, lambda event: self._onMove(-1)),
			(self.downButton, lambda event: self._onMove(1)),
			(self.activateButton, self._onActivate),
			(self.restoreButton, self._onRestorePreset),
		):
			button.Bind(wx.EVT_BUTTON, handler)
			grid.Add(button, flag=wx.EXPAND)
		sizer.Add(grid, flag=wx.EXPAND | wx.ALL, border=10)

		temporarySizer = wx.BoxSizer(wx.HORIZONTAL)
		self.saveTempButton = wx.Button(self, label=_("保存临时方案为永久方案…"))
		self.revertTempButton = wx.Button(self, label=_("还原临时方案"))
		self.saveTempButton.Bind(wx.EVT_BUTTON, self._onSaveTemporary)
		self.revertTempButton.Bind(wx.EVT_BUTTON, self._onRevertTemporary)
		temporarySizer.Add(self.saveTempButton, flag=wx.RIGHT, border=8)
		temporarySizer.Add(self.revertTempButton)
		sizer.Add(temporarySizer, flag=wx.LEFT | wx.RIGHT, border=10)

		fileSizer = wx.BoxSizer(wx.HORIZONTAL)
		self.filePicker = wx.FilePickerCtrl(
			self,
			message=_("选择方案文件"),
			wildcard=_("方案文件 (*.json)|*.json"),
			style=wx.FLP_SAVE | wx.FLP_USE_TEXTCTRL,
		)
		importButton = wx.Button(self, label=_("导入"))
		exportButton = wx.Button(self, label=_("导出"))
		importButton.Bind(wx.EVT_BUTTON, self._onImport)
		exportButton.Bind(wx.EVT_BUTTON, self._onExport)
		fileSizer.Add(self.filePicker, proportion=1, flag=wx.EXPAND | wx.RIGHT, border=8)
		fileSizer.Add(importButton, flag=wx.RIGHT, border=8)
		fileSizer.Add(exportButton)
		sizer.Add(fileSizer, flag=wx.EXPAND | wx.LEFT | wx.RIGHT, border=10)

		self.hintLabel = wx.StaticText(self, label="")
		self.hintLabel.Wrap(600)
		sizer.Add(self.hintLabel, flag=wx.EXPAND | wx.ALL, border=10)

		closeButton = wx.Button(self, id=wx.ID_CLOSE, label=_("关闭"))
		closeButton.Bind(wx.EVT_BUTTON, lambda event: self.Close())
		sizer.Add(closeButton, flag=wx.ALIGN_RIGHT | wx.ALL, border=10)

		self.SetSizerAndFit(sizer)
		self.SetSize((720, 620))
		self.CentreOnScreen()

	# -- list --------------------------------------------------------------
	def _refreshList(self, selectId: str | None = None) -> None:
		if selectId is None:
			current = self._current()
			selectId = current["id"] if current else self._store.activeId
		self.listBox.Clear()
		for scheme in self._store.schemes:
			markers = "★ " if scheme["id"] == self._store.activeId else ""
			if scheme.get("temporary"):
				markers += _("[临时] ")
			self.listBox.Append(f"{markers}{scheme['name']}")
		index = self._store.indexOf(selectId)
		if index < 0:
			index = 0
		if self._store.schemes:
			self.listBox.SetSelection(index)
		self._updateHint()

	def _current(self) -> dict | None:
		index = self.listBox.GetSelection()
		if index < 0 or index >= len(self._store.schemes):
			return None
		return self._store.schemes[index]

	def _updateHint(self) -> None:
		scheme = self._current()
		text = schemes.describeScheme(scheme) if scheme else ""
		isTemporary = bool(scheme and scheme.get("temporary"))
		if isTemporary:
			base = self._store.get(str(scheme.get("baseId") or ""))
			if base is not None:
				text = _("{text}\n临时方案，基于“{base}”。可以保存为永久方案，或还原为基准方案的设置。").format(
					text=text,
					base=base.get("name") or "",
				)
			else:
				text = _("{text}\n临时方案。可以保存为永久方案。").format(text=text)
		self.hintLabel.SetLabel(text)
		try:
			self.saveTempButton.Enable(isTemporary)
			self.revertTempButton.Enable(isTemporary and bool(scheme.get("baseId")))
			self.restoreButton.Enable(bool(scheme and self._store.presetFor(scheme["id"]) is not None))
		except Exception:  # noqa: BLE001 - buttons exist after _build
			pass
		self.Layout()

	def _onSelectionChanged(self, event) -> None:
		self._resetDeleteState()
		self._updateHint()

	def _afterChange(self, selectId: str | None = None) -> None:
		self._plugin._checkSaveResult(self._store.save())
		self._plugin.afterSchemesChanged()
		self._refreshList(selectId)

	# -- edit --------------------------------------------------------------
	def _openEditor(self, scheme: dict, focusName: bool = False, convertTemporary: bool = False) -> None:
		if self._editDialog is not None:
			try:
				self._editDialog.Raise()
				self._editDialog.SetFocus()
			except Exception:  # noqa: BLE001
				self._editDialog = None
			return
		self._editDialog = SchemeEditDialog(
			self,
			scheme,
			self._onEdited,
			focusName=focusName,
			convertTemporary=convertTemporary,
		)
		self._editDialog.Show()
		self._editDialog.Raise()
		self._editDialog.nameCtrl.SetFocus()
		if focusName:
			self._editDialog.nameCtrl.SelectAll()

	def _onEdited(self, schemeId: str) -> None:
		scheme = self._store.get(schemeId)
		if scheme is not None:
			scheme["name"] = self._store.uniqueName(scheme["name"], excludeId=schemeId)
		self._afterChange(schemeId)

	def _onNew(self, event) -> None:
		scheme = schemes.defaultScheme(
			name=self._store.uniqueName(_("新方案")),
		)
		scheme["refreshIntervalMs"] = int(cfg.get("refreshIntervalMs", 300))
		scheme["changeThresholdPct"] = int(cfg.get("changeThresholdPct", 30))
		added = self._store.add(scheme)
		self._afterChange(added["id"])
		self._openEditor(added, focusName=True)

	def _onDuplicate(self, event) -> None:
		current = self._current()
		if current is None:
			return
		clone = self._store.duplicate(current["id"])
		if clone:
			self._afterChange(clone["id"])

	def _onRename(self, event) -> None:
		current = self._current()
		if current is not None:
			self._openEditor(current, focusName=True)

	def _onEdit(self, event) -> None:
		current = self._current()
		if current is not None:
			self._openEditor(current)

	def _onMove(self, delta: int) -> None:
		current = self._current()
		if current is None:
			return
		if self._store.move(current["id"], delta):
			self._afterChange(current["id"])

	def _onActivate(self, event) -> None:
		current = self._current()
		if current is None:
			return
		self._store.setActive(current["id"])
		self._afterChange(current["id"])
		self._plugin.previewScheme(current)
		ui.message(_("当前方案：{name}").format(name=current["name"]))

	def _onRestorePreset(self, event) -> None:
		current = self._current()
		if current is None:
			return
		if self._store.presetFor(current["id"]) is None:
			ui.message(_("当前方案不是内置方案，无法恢复默认区域"))
			return
		if not self._store.restorePresetRegion(current["id"]):
			ui.message(_("恢复内置区域失败"))
			return
		self._afterChange(current["id"])
		self._plugin.previewScheme(current)
		ui.message(_("已恢复内置方案“{name}”的默认区域").format(name=current["name"]))

	# -- temporary scheme --------------------------------------------------
	def _onSaveTemporary(self, event) -> None:
		current = self._current()
		if current is None or not current.get("temporary"):
			ui.message(_("请先选择一个临时方案"))
			return
		self._openEditor(current, focusName=True, convertTemporary=True)

	def _onRevertTemporary(self, event) -> None:
		current = self._current()
		if current is None or not current.get("temporary"):
			ui.message(_("请先选择一个临时方案"))
			return
		if not current.get("baseId") or self._store.get(str(current.get("baseId") or "")) is None:
			ui.message(_("找不到临时方案的基准方案，无法还原"))
			return
		reverted = self._store.revertTemporary()
		if reverted is None:
			ui.message(_("无法还原临时方案"))
			return
		self._afterChange(reverted["id"])
		ui.message(_("临时方案已还原为基准方案的设置"))

	# -- delete (two step, no modal dialog) --------------------------------
	def _onDelete(self, event) -> None:
		current = self._current()
		if current is None:
			return
		if len(self._store.schemes) <= 1:
			ui.message(_("至少要保留一个识别方案"))
			return
		if self._pendingDeleteId == current["id"]:
			self._resetDeleteState()
			name = current["name"]
			self._store.delete(current["id"])
			self._afterChange()
			ui.message(_("已删除方案：{name}").format(name=name))
			return
		self._pendingDeleteId = current["id"]
		self.deleteButton.SetLabel(_("确认删除？"))
		self._deleteTimer.StartOnce(DELETE_CONFIRM_MS)
		ui.message(_("再按一次删除，将删除方案“{name}”").format(name=current["name"]))

	def _onDeleteTimeout(self, event) -> None:
		self._resetDeleteState()

	def _resetDeleteState(self) -> None:
		if self._pendingDeleteId:
			self._pendingDeleteId = ""
			try:
				self._deleteTimer.Stop()
			except Exception:  # noqa: BLE001
				pass
			self.deleteButton.SetLabel(_("删除"))

	# -- import / export ---------------------------------------------------
	def _onImport(self, event) -> None:
		path = self.filePicker.GetPath()
		if not path:
			ui.message(_("请先选择要导入的方案文件"))
			return
		try:
			imported = self._store.importFrom(path)
		except Exception as error:  # noqa: BLE001
			ui.message(_("导入失败：{error}").format(error=error))
			return
		self._afterChange(imported[-1]["id"])
		ui.message(_("已导入 {count} 个方案").format(count=len(imported)))

	def _onExport(self, event) -> None:
		path = self.filePicker.GetPath()
		if not path:
			ui.message(_("请先选择导出到的方案文件"))
			return
		try:
			current = self._current()
			if current is not None:
				payload = {
					"schema": schemes.SCHEMA_VERSION,
					"schemes": [current],
				}
				Path(path).write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
			else:
				self._store.exportTo(path)
		except Exception as error:  # noqa: BLE001
			ui.message(_("导出失败：{error}").format(error=error))
			return
		ui.message(_("已导出到 {path}").format(path=path))

	# -- window ------------------------------------------------------------
	def _onCharHook(self, event) -> None:
		if event.GetKeyCode() == wx.WXK_ESCAPE:
			self.Close()
			return
		event.Skip()

	def _onClose(self, event) -> None:
		self._resetDeleteState()
		editDialog, self._editDialog = self._editDialog, None
		if editDialog is not None:
			try:
				editDialog.Destroy()
			except Exception:  # noqa: BLE001
				pass
		if getattr(self._plugin, "schemeDialog", None) is self:
			self._plugin.schemeDialog = None
		# Returning to the video resumes a recognition that paused while the
		# manager had the foreground.
		if getattr(self._plugin, "_sessionActive", False):
			try:
				capture.activateWindow(int(getattr(self._plugin, "_sessionHwnd", 0) or 0))
			except Exception:  # noqa: BLE001
				pass
		self.Destroy()


class SchemeEditDialog(wx.Dialog):
	def __init__(self, parent, scheme: dict, onSaved, focusName: bool = False, convertTemporary: bool = False) -> None:
		title = _("保存临时方案为永久方案") if convertTemporary else _("编辑识别方案")
		super().__init__(parent, title=title)
		self._scheme = scheme
		self._onSaved = onSaved
		self._convertTemporary = bool(convertTemporary)
		self.Bind(wx.EVT_CLOSE, self._onClose)
		self.Bind(wx.EVT_CHAR_HOOK, self._onCharHook)
		self._build()
		self._load()
		if self.GetParent() is not None:
			self.CentreOnParent()

	# -- construction ------------------------------------------------------
	def _build(self) -> None:
		sizer = wx.BoxSizer(wx.VERTICAL)

		basic = wx.StaticBoxSizer(wx.VERTICAL, self, label=_("基本"))
		basic.Add(wx.StaticText(self, label=_("方案名称")), flag=wx.ALL, border=4)
		self.nameCtrl = wx.TextCtrl(self)
		basic.Add(self.nameCtrl, flag=wx.EXPAND | wx.ALL, border=4)
		basic.Add(wx.StaticText(self, label=_("区域基准")), flag=wx.ALL, border=4)
		self.basisChoice = wx.Choice(self, choices=[label for _value, label in BASIS_CHOICES])
		basic.Add(self.basisChoice, flag=wx.EXPAND | wx.ALL, border=4)
		sizer.Add(basic, flag=wx.EXPAND | wx.ALL, border=8)

		regionBox = wx.StaticBoxSizer(wx.HORIZONTAL, self, label=_("区域（百分比）"))
		self.leftCtrl = wx.SpinCtrlDouble(self, min=0, max=99, inc=1)
		self.topCtrl = wx.SpinCtrlDouble(self, min=0, max=99, inc=1)
		self.widthCtrl = wx.SpinCtrlDouble(self, min=1, max=100, inc=1)
		self.heightCtrl = wx.SpinCtrlDouble(self, min=1, max=100, inc=1)
		for label, control in (
			(_("左"), self.leftCtrl),
			(_("上"), self.topCtrl),
			(_("宽"), self.widthCtrl),
			(_("高"), self.heightCtrl),
		):
			cell = wx.BoxSizer(wx.VERTICAL)
			cell.Add(wx.StaticText(self, label=label))
			cell.Add(control)
			regionBox.Add(cell, flag=wx.ALL, border=4)
		sizer.Add(regionBox, flag=wx.EXPAND | wx.LEFT | wx.RIGHT, border=8)
		note = wx.StaticText(
			self,
			label=_("精确调整请先开始识别，再打开区域编辑窗口；修改会写入临时方案。"),
		)
		sizer.Add(note, flag=wx.LEFT | wx.RIGHT | wx.BOTTOM, border=8)

		detectionBox = wx.StaticBoxSizer(wx.VERTICAL, self, label=_("检测精度"))
		self.detChoice = wx.Choice(self, choices=[str(value) for value in DET_CHOICES])
		detectionBox.Add(wx.StaticText(self, label=_("检测图像长边")), flag=wx.ALL, border=4)
		detectionBox.Add(self.detChoice, flag=wx.EXPAND | wx.ALL, border=4)
		detectionBox.Add(
			wx.StaticText(
				self,
				label=_("识别模型和显卡加速是全局设置，在 NVDA 设置的“字幕识别”里调整，对这里所有方案生效。"),
			),
			flag=wx.ALL,
			border=4,
		)
		sizer.Add(detectionBox, flag=wx.EXPAND | wx.ALL, border=8)

		behaviour = wx.StaticBoxSizer(wx.VERTICAL, self, label=_("刷新与播报"))
		self.intervalCtrl = wx.SpinCtrl(self, min=150, max=3000)
		self.thresholdCtrl = wx.SpinCtrl(self, min=0, max=100)
		self.stableCtrl = wx.SpinCtrl(self, min=1, max=5)
		self.minCharsCtrl = wx.SpinCtrl(self, min=0, max=20)
		self.interruptChoice = wx.Choice(self, choices=[label for _value, label in INTERRUPT_CHOICES])
		self.ignoreRegexCtrl = wx.TextCtrl(self)
		grid = wx.FlexGridSizer(cols=2, vgap=6, hgap=8)
		for label, control in (
			(_("刷新间隔（毫秒）"), self.intervalCtrl),
			(_("变化阈值（百分比）"), self.thresholdCtrl),
			(_("连续稳定帧数"), self.stableCtrl),
			(_("最短播报字数"), self.minCharsCtrl),
			(_("播报方式"), self.interruptChoice),
			(_("忽略正则（可留空）"), self.ignoreRegexCtrl),
		):
			grid.Add(wx.StaticText(self, label=label), flag=wx.ALIGN_CENTER_VERTICAL)
			grid.Add(control, flag=wx.EXPAND)
		behaviour.Add(grid, flag=wx.EXPAND | wx.ALL, border=4)
		sizer.Add(behaviour, flag=wx.EXPAND | wx.LEFT | wx.RIGHT, border=8)

		buttonSizer = wx.BoxSizer(wx.HORIZONTAL)
		okButton = wx.Button(self, wx.ID_OK, label=_("确定"))
		cancelButton = wx.Button(self, wx.ID_CANCEL, label=_("取消"))
		okButton.SetDefault()
		okButton.Bind(wx.EVT_BUTTON, self._onOk)
		cancelButton.Bind(wx.EVT_BUTTON, lambda event: self.Close())
		buttonSizer.AddStretchSpacer()
		buttonSizer.Add(cancelButton, flag=wx.RIGHT, border=8)
		buttonSizer.Add(okButton)
		sizer.Add(buttonSizer, flag=wx.EXPAND | wx.ALL, border=8)

		self.SetSizerAndFit(sizer)
		self.SetSize((640, 700))

	# -- data --------------------------------------------------------------
	def _load(self) -> None:
		scheme = self._scheme
		self.nameCtrl.SetValue(scheme.get("name") or "")
		basisValues = [value for value, _label in BASIS_CHOICES]
		self.basisChoice.SetSelection(max(0, _indexOf(basisValues, scheme.get("basis"))))
		percents = geometry.regionPercents(scheme.get("region"))
		self.leftCtrl.SetValue(percents["left"])
		self.topCtrl.SetValue(percents["top"])
		self.widthCtrl.SetValue(percents["width"])
		self.heightCtrl.SetValue(percents["height"])
		self.detChoice.SetSelection(max(0, _indexOf(DET_CHOICES, int(scheme.get("detLimitSide") or 960))))
		self.intervalCtrl.SetValue(int(scheme.get("refreshIntervalMs") or 300))
		self.thresholdCtrl.SetValue(int(scheme.get("changeThresholdPct") or 30))
		self.stableCtrl.SetValue(int(scheme.get("stableFrames") or 2))
		self.minCharsCtrl.SetValue(int(scheme.get("minChars") or 2))
		interruptValues = [value for value, _label in INTERRUPT_CHOICES]
		self.interruptChoice.SetSelection(max(0, _indexOf(interruptValues, scheme.get("interruptMode"))))
		self.ignoreRegexCtrl.SetValue(scheme.get("ignoreRegex") or "")

	def _onOk(self, event) -> None:
		name = self.nameCtrl.GetValue().strip()
		if not name:
			ui.message(_("方案名称不能为空"))
			self.nameCtrl.SetFocus()
			return
		basisValues = [value for value, _label in BASIS_CHOICES]
		interruptValues = [value for value, _label in INTERRUPT_CHOICES]
		raw = dict(self._scheme)
		raw.update(
			{
				"name": name,
				"basis": basisValues[max(0, self.basisChoice.GetSelection())],
				"region": {
					"left": self.leftCtrl.GetValue() / 100.0,
					"top": self.topCtrl.GetValue() / 100.0,
					"width": self.widthCtrl.GetValue() / 100.0,
					"height": self.heightCtrl.GetValue() / 100.0,
				},
				"detLimitSide": DET_CHOICES[max(0, self.detChoice.GetSelection())],
				"refreshIntervalMs": self.intervalCtrl.GetValue(),
				"changeThresholdPct": self.thresholdCtrl.GetValue(),
				"stableFrames": self.stableCtrl.GetValue(),
				"minChars": self.minCharsCtrl.GetValue(),
				"interruptMode": interruptValues[max(0, self.interruptChoice.GetSelection())],
				# Braille output is not offered in this release (no braille display support);
				# the key stays off so a scheme saved here never writes to a display.
				"braille": False,
				"ignoreRegex": self.ignoreRegexCtrl.GetValue(),
			},
		)
		try:
			normalized = schemes.normalizeScheme(raw)
		except schemes.SchemeError as error:
			ui.message(_("方案无效：{error}").format(error=error))
			return
		normalized["id"] = self._scheme["id"]
		if self._convertTemporary:
			normalized["temporary"] = False
			normalized["baseId"] = ""
			name = normalized["name"]
			if name.endswith(schemes.TEMPORARY_SUFFIX):
				normalized["name"] = name[: -len(schemes.TEMPORARY_SUFFIX)]
		self._scheme.clear()
		self._scheme.update(normalized)
		schemeId = self._scheme["id"]
		try:
			self._onSaved(schemeId)
		except Exception:  # noqa: BLE001
			log.exception("subtitleOCR: saving a scheme failed")
		if self._convertTemporary:
			ui.message(_("临时方案已保存为永久方案：{name}").format(name=self._scheme.get("name") or ""))
		self.Close()

	def _onCharHook(self, event) -> None:
		if event.GetKeyCode() == wx.WXK_ESCAPE:
			self.Close()
			return
		event.Skip()

	def _onClose(self, event) -> None:
		parent = self.GetParent()
		if isinstance(parent, SchemeManagerDialog) and parent._editDialog is self:
			parent._editDialog = None
		self.Destroy()
