# -*- coding: utf-8 -*-
# A part of the subtitleOCR add-on for NVDA.
# This file is covered by the GNU General Public License, version 2 or later.

"""The "Subtitle OCR" panel in NVDA's Settings dialog.

The panel only ever talks about *models*: the recognition model and one global
"use the GPU" preference.  Saving really applies the changes - the model and
the GPU preference restart the recogniser of a running session immediately,
and the tuning values are copied into the active scheme.
"""

from __future__ import annotations

import addonHandler
import ui
import wx
from gui import guiHelper
from gui.settingsDialogs import SettingsPanel
from logHandler import log

from .. import a11y
from .. import config as cfg
from .. import engines
from .. import modelPacks
from .. import palette
from ..engines import vendor

addonHandler.initTranslation()

INTERRUPT_CHOICES = (
	(cfg.INTERRUPT_REPLACE, _("替换当前朗读（推荐）")),
	(cfg.INTERRUPT_QUEUE, _("排队朗读")),
)
GPU_CHOICES = (
	(cfg.GPU_AUTO, _("自动（推荐）")),
	(cfg.GPU_ON, _("开")),
	(cfg.GPU_OFF, _("关")),
)
DET_CHOICES = (640, 960, 1280)


class _ColourSwatch(wx.Panel):
	"""The decorative colour preview.

	The swatch only shows a colour and has no setting of its own, so it must
	never take the keyboard focus: a screen reader would announce a bare
	"panel" between the colour choice and the thickness controls, with nothing
	to say about what it is.
	"""

	# wx asks these two questions when the user tabs through the panel.
	def AcceptsFocus(self) -> bool:  # noqa: N802 - part of the wx API
		return False

	def AcceptsFocusFromKeyboard(self) -> bool:  # noqa: N802 - part of the wx API
		return False


class SubtitleOcrPanel(SettingsPanel):
	# Translators: Title of the subtitle OCR settings panel.
	title = _("字幕识别")

	# -- construction ------------------------------------------------------
	def _activeScheme(self) -> dict | None:
		try:
			from .. import activePlugin

			plugin = activePlugin()
			if plugin is not None:
				return plugin.store.active()
		except Exception:  # noqa: BLE001 - the panel must also work standalone
			pass
		return None

	def _liveValue(self, key: str, fallback):
		scheme = self._activeScheme()
		if scheme is not None and key in scheme:
			return scheme.get(key)
		return cfg.get(key, fallback)

	def makeSettings(self, sizer):
		helper = guiHelper.BoxSizerHelper(self, sizer=sizer)

		modelBox = guiHelper.BoxSizerHelper(
			self,
			sizer=wx.StaticBoxSizer(wx.VERTICAL, self, label=_("识别模型")),
		)
		helper.addItem(modelBox)

		self._modelIds = list(modelPacks.packIds())
		self.modelChoice = modelBox.addLabeledControl(
			# Translators: Label of the model choice inside the "recognition model" box.
			_("模型"),
			wx.Choice,
			choices=[modelPacks.getPack(identifier).label for identifier in self._modelIds],
		)
		self.modelChoice.SetSelection(
			max(0, self._indexOf(self._modelIds, cfg.get("modelPack", modelPacks.DEFAULT_PACK))),
		)

		self.customModelCtrl = modelBox.addLabeledControl(_("自定义模型目录"), wx.TextCtrl)
		self.customModelCtrl.SetValue(cfg.get("customModelDir", "") or "")

		self._gpuIds = [item[0] for item in GPU_CHOICES]
		self.gpuChoice = modelBox.addLabeledControl(
			_("使用 GPU 加速"),
			wx.Choice,
			choices=[item[1] for item in GPU_CHOICES],
		)
		self.gpuChoice.SetSelection(max(0, self._indexOf(self._gpuIds, cfg.gpuMode())))

		self._languageCodes = [""] + list(engines.windows_ocr.WindowsOcrEngine.availableLanguages())
		languageLabels = [_("跟随 NVDA")] + [code for code in self._languageCodes[1:]]
		self.languageChoice = modelBox.addLabeledControl(
			_("Windows OCR 语言"),
			wx.Choice,
			choices=languageLabels,
		)
		self.languageChoice.SetSelection(
			max(0, self._indexOf(self._languageCodes, cfg.get("windowsLanguage", "") or "")),
		)

		self.detectButton = modelBox.addItem(wx.Button(self, label=_("重新检测")))
		self.detectButton.Bind(wx.EVT_BUTTON, self._onDetect)

		regionBox = guiHelper.BoxSizerHelper(
			self,
			sizer=wx.StaticBoxSizer(wx.VERTICAL, self, label=_("刷新与识别")),
		)
		helper.addItem(regionBox)
		self.intervalCtrl = regionBox.addLabeledControl(
			_("刷新间隔（毫秒）"),
			wx.SpinCtrl,
			min=150,
			max=3000,
			initial=int(self._liveValue("refreshIntervalMs", 300)),
		)
		self._detIndex = DET_CHOICES.index(
			min(DET_CHOICES, key=lambda value: abs(value - int(self._liveValue("detLimitSide", 960)))),
		)
		self.detChoice = regionBox.addLabeledControl(
			_("检测精度（图像长边）"),
			wx.Choice,
			choices=[str(value) for value in DET_CHOICES],
		)
		self.detChoice.SetSelection(self._detIndex)
		self.wgcCheckBox = regionBox.addItem(
			wx.CheckBox(self, label=_("优先使用 Windows 图形捕获（视频兼容模式）")),
		)
		self.wgcCheckBox.SetValue(bool(cfg.get("preferWgc", False)))
		self.backgroundCheckBox = regionBox.addItem(
			wx.CheckBox(self, label=_("目标窗口不在前台时暂停识别")),
		)
		self.backgroundCheckBox.SetValue(bool(cfg.get("pauseWhenBackground", True)))
		self.previewCheckBox = regionBox.addItem(
			wx.CheckBox(self, label=_("区域编辑时实时预览识别结果")),
		)
		self.previewCheckBox.SetValue(bool(cfg.get("livePreview", True)))
		self.curtainCheckBox = regionBox.addItem(
			wx.CheckBox(self, label=_("开始识别时临时关闭屏幕幕帘，停止识别后自动恢复")),
		)
		self.curtainCheckBox.SetValue(bool(cfg.get("disableScreenCurtain", True)))
		self.magnifierCheckBox = regionBox.addItem(
			wx.CheckBox(self, label=_("开始识别时临时关闭放大镜，停止识别后自动恢复")),
		)
		self.magnifierCheckBox.SetValue(bool(cfg.get("disableMagnifier", True)))

		# The two margins belong to the whole-window picking command, so they get
		# no group box of their own: a box title describes the same thing as the
		# hint below it, and a screen reader then reads that explanation twice.
		self.pickVerticalCtrl = helper.addLabeledControl(
			_("上下边距（像素）"),
			wx.SpinCtrl,
			min=0,
			max=200,
			initial=cfg.intValue("pickPaddingVerticalPx", 10, 0, 200),
		)
		self.pickHorizontalCtrl = helper.addLabeledControl(
			_("左右边距（像素）"),
			wx.SpinCtrl,
			min=0,
			max=200,
			initial=cfg.intValue("pickPaddingHorizontalPx", 15, 0, 200),
		)
		self.pickPaddingHint = helper.addItem(
			wx.StaticText(
				self,
				label=_(
					"整窗识别并选择字幕区域支持，在识别到的文字周围额外留出的空白，"
					"单位为像素。适当留白可以减少文字被裁掉的情况，通常能提高识别准确率。",
				),
			),
		)
		self._wrap(self.pickPaddingHint)

		highlightBox = guiHelper.BoxSizerHelper(
			self,
			sizer=wx.StaticBoxSizer(wx.VERTICAL, self, label=_("高亮边框")),
		)
		helper.addItem(highlightBox)
		self._colourIds = list(palette.presetIds())
		self.highlightColourChoice = highlightBox.addLabeledControl(
			_("高亮颜色"),
			wx.Choice,
			choices=list(palette.presetLabels()),
		)
		currentColour = cfg.get("highlightColourPreset", palette.DEFAULT_PRESET)
		self.highlightColourChoice.SetSelection(max(0, self._indexOf(self._colourIds, currentColour)))
		self.highlightColourChoice.Bind(wx.EVT_CHOICE, self._onColourChanged)
		self.colourPreview = _ColourSwatch(self, size=(120, 24), style=wx.BORDER_SIMPLE)
		self.colourPreview.SetMinSize((120, 24))
		self.colourPreview.SetName(_("高亮颜色预览"))
		a11y.setAccessibleName(self.colourPreview, _("高亮颜色预览"))
		a11y.removeFromTabOrder(self.colourPreview)
		previewRow = wx.BoxSizer(wx.HORIZONTAL)
		previewRow.Add(
			wx.StaticText(self, label=_("颜色预览")),
			flag=wx.ALIGN_CENTER_VERTICAL | wx.RIGHT,
			border=8,
		)
		previewRow.Add(self.colourPreview, flag=wx.ALIGN_CENTER_VERTICAL)
		highlightBox.addItem(previewRow)
		self._refreshColourPreview()
		self.highlightThicknessCtrl = highlightBox.addLabeledControl(
			_("边框粗细（像素）"),
			wx.SpinCtrl,
			min=1,
			max=24,
			initial=cfg.intValue("highlightThickness", 2, 1, 24),
		)
		self.outlineThicknessCtrl = highlightBox.addLabeledControl(
			_("外描边粗细（像素，0 为不描边）"),
			wx.SpinCtrl,
			min=0,
			max=24,
			initial=cfg.intValue("highlightOutlineThickness", 6, 0, 24),
		)
		self.lineThicknessCtrl = highlightBox.addLabeledControl(
			_("结果行粗细（像素）"),
			wx.SpinCtrl,
			min=1,
			max=24,
			initial=cfg.intValue("highlightLineThickness", 2, 1, 24),
		)

		dedupBox = guiHelper.BoxSizerHelper(
			self,
			sizer=wx.StaticBoxSizer(wx.VERTICAL, self, label=_("去重与播报")),
		)
		helper.addItem(dedupBox)
		self.thresholdCtrl = dedupBox.addLabeledControl(
			_("变化阈值（百分比，越大越不灵敏）"),
			wx.SpinCtrl,
			min=0,
			max=100,
			initial=int(self._liveValue("changeThresholdPct", 30)),
		)
		self.stableCtrl = dedupBox.addLabeledControl(
			_("连续稳定帧数"),
			wx.SpinCtrl,
			min=1,
			max=5,
			initial=int(self._liveValue("stableFrames", 2)),
		)
		self.minCharsCtrl = dedupBox.addLabeledControl(
			_("最短播报字数"),
			wx.SpinCtrl,
			min=0,
			max=20,
			initial=int(self._liveValue("minChars", 2)),
		)
		self.forceCtrl = dedupBox.addLabeledControl(
			_("最长等待（毫秒，识别不稳定时也播报）"),
			wx.SpinCtrl,
			min=0,
			max=5000,
			initial=int(cfg.get("forceAfterMs", 600)),
		)
		self.holdCtrl = dedupBox.addLabeledControl(
			_("字幕未变化时暂停 OCR（毫秒，0 为不暂停）"),
			wx.SpinCtrl,
			min=0,
			max=5000,
			initial=int(cfg.get("ocrHoldMs", 600)),
		)
		self._interruptIds = [item[0] for item in INTERRUPT_CHOICES]
		self.interruptChoice = dedupBox.addLabeledControl(
			_("新字幕的播报方式"),
			wx.Choice,
			choices=[item[1] for item in INTERRUPT_CHOICES],
		)
		self.interruptChoice.SetSelection(
			max(0, self._indexOf(self._interruptIds, self._liveValue("interruptMode", cfg.INTERRUPT_REPLACE))),
		)
		self.punctuationCheckBox = dedupBox.addItem(
			wx.CheckBox(self, label=_("比较时忽略标点符号")),
		)
		self.punctuationCheckBox.SetValue(bool(cfg.get("ignorePunctuation", True)))
		self.whitespaceCheckBox = dedupBox.addItem(
			wx.CheckBox(self, label=_("比较时忽略空白字符")),
		)
		self.whitespaceCheckBox.SetValue(bool(cfg.get("ignoreWhitespace", True)))
		self.caseCheckBox = dedupBox.addItem(
			wx.CheckBox(self, label=_("比较时忽略大小写")),
		)
		self.caseCheckBox.SetValue(bool(cfg.get("ignoreCase", True)))

		performanceBox = guiHelper.BoxSizerHelper(
			self,
			sizer=wx.StaticBoxSizer(wx.VERTICAL, self, label=_("性能与内存")),
		)
		helper.addItem(performanceBox)
		self.lowMemoryCheckBox = performanceBox.addItem(
			wx.CheckBox(self, label=_("低内存模式（关闭内存池、减少线程、降低检测精度）")),
		)
		self.lowMemoryCheckBox.SetValue(bool(cfg.get("lowMemoryMode", False)))
		self.memoryCtrl = performanceBox.addLabeledControl(
			_("内存占用上限（MB，超过后自动停止）"),
			wx.SpinCtrl,
			min=400,
			max=8192,
			initial=int(cfg.get("memoryLimitMb", 1200)),
		)
		self.threadsCtrl = performanceBox.addLabeledControl(
			_("CPU 线程数（0 为自动）"),
			wx.SpinCtrl,
			min=0,
			max=16,
			initial=int(cfg.get("threads", 0)),
		)
		self.debugCheckBox = performanceBox.addItem(
			wx.CheckBox(self, label=_("在 NVDA 日志中记录识别详情")),
		)
		self.debugCheckBox.SetValue(bool(cfg.get("debugLog", False)))

		buttonSizer = wx.BoxSizer(wx.HORIZONTAL)
		self.schemeButton = wx.Button(self, label=_("管理识别方案…"))
		self.schemeButton.Bind(wx.EVT_BUTTON, self._onManageSchemes)
		self.defaultsButton = wx.Button(self, label=_("恢复默认设置"))
		self.defaultsButton.Bind(wx.EVT_BUTTON, self._onRestoreDefaults)
		self.rewardButton = wx.Button(self, label=_("打赏（微信收款二维码）"))
		self.rewardButton.Bind(wx.EVT_BUTTON, self._onReward)
		buttonSizer.Add(self.schemeButton)
		buttonSizer.Add(self.defaultsButton, flag=wx.LEFT, border=8)
		buttonSizer.Add(self.rewardButton, flag=wx.LEFT, border=8)
		helper.addItem(buttonSizer)

	# -- helpers -----------------------------------------------------------
	@staticmethod
	def _indexOf(values, value) -> int:
		try:
			return values.index(value)
		except ValueError:
			return -1

	def _onColourChanged(self, event) -> None:
		self._refreshColourPreview()

	def _refreshColourPreview(self) -> None:
		index = max(0, self.highlightColourChoice.GetSelection())
		key = self._colourIds[index] if index < len(self._colourIds) else palette.DEFAULT_PRESET
		self.colourPreview.SetBackgroundColour(wx.Colour(*palette.presetColour(key)))
		self.colourPreview.Refresh()

	def _wrap(self, control) -> None:
		try:
			control.Wrap(self.scaleSize(520))
		except AttributeError:
			control.Wrap(520)

	def _statusText(self) -> str:
		"""Describe the selected model in one sentence.

		The panel shows no status text of its own: a screen reader reads a
		static text that follows a control as that control's description on
		every focus change, so a permanent status line would be repeated while
		the panel is browsed.  The text is handed to the "Check again" button
		instead, which speaks it on request and only then.
		"""
		model = modelPacks.getPack(self._currentModel())
		usable, reason = engines.modelAvailability(
			self._currentModel(), self.customModelCtrl.GetValue().strip(),
		)
		if usable:
			state = _("可用")
		else:
			state = _("不可用：{reason}").format(reason=reason)
		lines = [_("当前模型：{name}，{state}").format(name=model.label, state=state)]
		lines.append(
			_("运行方式：{mode}").format(mode=self._runtimeDescription()),
		)
		if model.isOnnx or model.isCustom:
			directory = vendor.modelDirectory(
				self._currentModel(), self.customModelCtrl.GetValue().strip(),
			)
			lines.append(
				_("模型目录：{path}").format(path=str(directory) if directory else _("未找到")),
			)
		return "。".join(lines)

	def _runtimeDescription(self) -> str:
		"""Report the running engine's device mix, or the planned one.

		A prepared engine knows which provider it really selected (including
		the measured recogniser device), which is the only honest answer to
		"does the GPU switch do anything".  Without a session, the panel only
		reports what will be attempted, without loading models on the main
		thread.
		"""
		try:
			from .. import activePlugin

			plugin = activePlugin()
			engine = getattr(getattr(plugin, "tracker", None), "engine", None)
			if engine is not None:
				description = getattr(engine, "runtimeDescription", None)
				if callable(description):
					return description()
		except Exception:  # noqa: BLE001 - a status line must never fail
			log.debug("subtitleOCR: could not read the runtime description", exc_info=True)
		try:
			return engines.plannedRuntimeDescription(self._currentModel())
		except Exception:  # noqa: BLE001
			return _("CPU")

	def _onReward(self, event) -> None:
		"""Show the donation QR code full screen on this window's monitor."""
		try:
			from .reward import showRewardWindow

			showRewardWindow(wx.GetTopLevelParent(self) or self)
		except Exception as error:  # noqa: BLE001 - report instead of crashing the panel
			log.debug("subtitleOCR: could not show the donation window", exc_info=True)
			ui.message(_("无法显示打赏二维码：{error}").format(error=error))
			return
		ui.message(_("已全屏显示微信收款二维码。按 Esc 或回车关闭。"))

	def _onDetect(self, event) -> None:
		try:
			engines.vendor.reset()
		except Exception:  # noqa: BLE001
			pass
		try:
			providers = vendor.availableProviders()
		except Exception as error:  # noqa: BLE001 - report why the runtime failed
			providers = []
			log.debug(f"subtitleOCR: could not query onnxruntime providers: {error}")
		log.debug(f"subtitleOCR: onnxruntime providers: {providers}")
		ui.message(self._statusText())

	def _currentModel(self) -> str:
		index = max(0, self.modelChoice.GetSelection())
		return self._modelIds[index] if index < len(self._modelIds) else modelPacks.DEFAULT_PACK

	def _applyNow(self) -> None:
		"""Hand the freshly written settings to the running plugin."""
		try:
			from .. import activePlugin

			plugin = activePlugin()
			if plugin is not None:
				plugin.afterSettingsChanged()
		except Exception:  # noqa: BLE001 - saving settings must not fail
			log.debug("subtitleOCR: applying settings to the running tracker failed", exc_info=True)

	def _onManageSchemes(self, event) -> None:
		from .. import activePlugin
		from .schemeDialog import openSchemeManager

		plugin = activePlugin()
		if plugin is None:
			ui.message(_("字幕识别插件未加载"))
			return
		openSchemeManager(plugin)

	def _onRestoreDefaults(self, event) -> None:
		self.modelChoice.SetSelection(
			max(0, self._indexOf(self._modelIds, modelPacks.DEFAULT_PACK)),
		)
		self.customModelCtrl.SetValue("")
		self.gpuChoice.SetSelection(max(0, self._indexOf(self._gpuIds, cfg.GPU_AUTO)))
		self.languageChoice.SetSelection(0)
		self.intervalCtrl.SetValue(300)
		self.detChoice.SetSelection(DET_CHOICES.index(960))
		self.wgcCheckBox.SetValue(False)
		self.backgroundCheckBox.SetValue(True)
		self.previewCheckBox.SetValue(True)
		self.curtainCheckBox.SetValue(True)
		self.magnifierCheckBox.SetValue(True)
		self.pickVerticalCtrl.SetValue(10)
		self.pickHorizontalCtrl.SetValue(15)
		self.highlightColourChoice.SetSelection(0)
		self._refreshColourPreview()
		self.highlightThicknessCtrl.SetValue(2)
		self.outlineThicknessCtrl.SetValue(6)
		self.lineThicknessCtrl.SetValue(2)
		self.thresholdCtrl.SetValue(30)
		self.stableCtrl.SetValue(2)
		self.minCharsCtrl.SetValue(2)
		self.forceCtrl.SetValue(600)
		self.holdCtrl.SetValue(600)
		self.interruptChoice.SetSelection(0)
		self.punctuationCheckBox.SetValue(True)
		self.whitespaceCheckBox.SetValue(True)
		self.caseCheckBox.SetValue(True)
		self.lowMemoryCheckBox.SetValue(False)
		self.memoryCtrl.SetValue(1200)
		self.threadsCtrl.SetValue(0)
		self.debugCheckBox.SetValue(False)

	# -- persistence -------------------------------------------------------
	def onSave(self):
		cfg.setValue("modelPack", self._currentModel())
		cfg.setValue("customModelDir", self.customModelCtrl.GetValue().strip())
		gpuIndex = max(0, self.gpuChoice.GetSelection())
		cfg.setValue("gpuMode", self._gpuIds[min(gpuIndex, len(self._gpuIds) - 1)])
		languageIndex = max(0, self.languageChoice.GetSelection())
		cfg.setValue(
			"windowsLanguage",
			self._languageCodes[languageIndex] if languageIndex < len(self._languageCodes) else "",
		)
		cfg.setValue("refreshIntervalMs", int(self.intervalCtrl.GetValue()))
		cfg.setValue("detLimitSide", DET_CHOICES[max(0, self.detChoice.GetSelection())])
		cfg.setValue("preferWgc", bool(self.wgcCheckBox.GetValue()))
		cfg.setValue("pauseWhenBackground", bool(self.backgroundCheckBox.GetValue()))
		cfg.setValue("livePreview", bool(self.previewCheckBox.GetValue()))
		cfg.setValue("disableScreenCurtain", bool(self.curtainCheckBox.GetValue()))
		cfg.setValue("disableMagnifier", bool(self.magnifierCheckBox.GetValue()))
		cfg.setValue("pickPaddingVerticalPx", int(self.pickVerticalCtrl.GetValue()))
		cfg.setValue("pickPaddingHorizontalPx", int(self.pickHorizontalCtrl.GetValue()))
		colourIndex = max(0, self.highlightColourChoice.GetSelection())
		cfg.setValue(
			"highlightColourPreset",
			self._colourIds[colourIndex] if colourIndex < len(self._colourIds) else palette.DEFAULT_PRESET,
		)
		cfg.setValue("highlightThickness", int(self.highlightThicknessCtrl.GetValue()))
		cfg.setValue("highlightOutlineThickness", int(self.outlineThicknessCtrl.GetValue()))
		cfg.setValue("highlightLineThickness", int(self.lineThicknessCtrl.GetValue()))
		cfg.setValue("changeThresholdPct", int(self.thresholdCtrl.GetValue()))
		cfg.setValue("stableFrames", int(self.stableCtrl.GetValue()))
		cfg.setValue("minChars", int(self.minCharsCtrl.GetValue()))
		cfg.setValue("forceAfterMs", int(self.forceCtrl.GetValue()))
		cfg.setValue("ocrHoldMs", int(self.holdCtrl.GetValue()))
		interruptIndex = max(0, self.interruptChoice.GetSelection())
		cfg.setValue("interruptMode", self._interruptIds[interruptIndex])
		cfg.setValue("ignorePunctuation", bool(self.punctuationCheckBox.GetValue()))
		cfg.setValue("ignoreWhitespace", bool(self.whitespaceCheckBox.GetValue()))
		cfg.setValue("ignoreCase", bool(self.caseCheckBox.GetValue()))
		cfg.setValue("lowMemoryMode", bool(self.lowMemoryCheckBox.GetValue()))
		cfg.setValue("memoryLimitMb", int(self.memoryCtrl.GetValue()))
		cfg.setValue("threads", int(self.threadsCtrl.GetValue()))
		cfg.setValue("debugLog", bool(self.debugCheckBox.GetValue()))
		self._applyNow()
