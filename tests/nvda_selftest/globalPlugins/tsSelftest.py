# -*- coding: utf-8 -*-
# Runtime self test for the subtitleOCR add-on.  This module is only included
# in the isolated test configuration, never in the released add-on.
#
# It runs only when a RUN_SELFTEST marker file was placed next to the add-on
# directory, so it can never fire accidentally.

from __future__ import annotations

import ctypes
import inspect
import pathlib
import time

import api
import config
import core
import globalPluginHandler
import keyboardHandler
import ui
import wx
from gui import NVDASettingsDialog
from logHandler import log

PREFIX = "TS-TEST"
MARKER = pathlib.Path(__file__).resolve().parent.parent / "RUN_SELFTEST"

TEXT_SAMPLE = "Test subtitle 12345"
TEXT_SAMPLE_2 = "第二行 67890"


def _isDescendant(child, parent) -> bool:
	while child is not None:
		if child is parent:
			return True
		child = child.GetParent()
	return False


class TestWindow(wx.Frame):
	def __init__(self):
		super().__init__(None, size=(900, 260), style=wx.FRAME_NO_TASKBAR)
		self.SetBackgroundColour(wx.Colour(10, 10, 10))
		self.Bind(wx.EVT_PAINT, self._onPaint)
		self.SetPosition((120, 120))
		self.Show()
		# Stay above other windows without stealing focus from a running NVDA.
		ctypes.windll.user32.SetWindowPos(
			self.GetHandle(), -1, 0, 0, 0, 0,
			0x0002 | 0x0001 | 0x0010,  # NOMOVE | NOSIZE | NOACTIVATE
		)

	def _onPaint(self, event):
		dc = wx.PaintDC(self)
		dc.SetBackground(wx.Brush(wx.Colour(10, 10, 10)))
		dc.Clear()
		font = wx.Font(
			40,
			wx.FONTFAMILY_SWISS,
			wx.FONTSTYLE_NORMAL,
			wx.FONTWEIGHT_BOLD,
			False,
			"Microsoft YaHei",
		)
		dc.SetFont(font)
		dc.SetTextForeground(wx.Colour(255, 255, 255))
		dc.DrawText(TEXT_SAMPLE, 30, 30)
		dc.DrawText(TEXT_SAMPLE_2, 30, 120)


class GlobalPlugin(globalPluginHandler.GlobalPlugin):
	def __init__(self):
		super().__init__()
		if not MARKER.is_file():
			return
		try:
			MARKER.unlink()
		except OSError:
			pass
		self._failures = 0
		self._steps: list = []
		self._frame = None
		self._module = None
		self._plugin = None
		self._spoken: list[str] = []
		self._announcements: list[str] = []
		self._originalSpeak = None
		self._originalAnnounce = None
		core.callLater(2500, self._start)

	# -- helpers -----------------------------------------------------------
	def _log(self, message):
		log.info(f"{PREFIX}: {message}")

	def _check(self, name, ok, detail=""):
		if not ok:
			self._failures += 1
		suffix = f" [{detail}]" if detail else ""
		self._log(f"{'PASS' if ok else 'FAIL'}: {name}{suffix}")

	def _finish(self):
		self._log(f"RESULT: {'PASS' if not self._failures else 'FAIL'} (failures={self._failures})")
		# Quit only this isolated instance; never touch a user's NVDA.
		core.callLater(800, core.triggerNVDAExit)

	def _schedule(self, delayMs: int, callback):
		core.callLater(delayMs, self._safe(callback))

	def _safe(self, callback):
		def wrapper():
			try:
				callback()
			except Exception:
				log.exception(f"{PREFIX}: step failed")
				self._failures += 1
				self._finish()

		return wrapper

	# -- steps -------------------------------------------------------------
	def _start(self):
		try:
			self._run_start()
		except Exception:
			log.exception(f"{PREFIX}: error during start")
			self._failures += 1
			self._finish()

	def _run_start(self):
		from globalPlugins import subtitleOCR

		self._module = subtitleOCR
		self._plugin = subtitleOCR.activePlugin()
		self._check("plugin instance exists", self._plugin is not None)
		if self._plugin is None:
			self._finish()
			return

		self._check(
			"settings panel registered",
			subtitleOCR.ui.settingsPanel.SubtitleOcrPanel in NVDASettingsDialog.categoryClasses,
		)
		self._check(
			"config defaults applied",
			config.conf["subtitleOCR"]["refreshIntervalMs"] == 300
			and config.conf["subtitleOCR"]["forceAfterMs"] == 600
			and config.conf["subtitleOCR"]["ocrHoldMs"] == 600
			and config.conf["subtitleOCR"]["changeThresholdPct"] == 30
			and config.conf["subtitleOCR"]["tuningVersion"] == 3
			and config.conf["subtitleOCR"]["modelPack"] == "ppocr_v5",
			repr({key: config.conf["subtitleOCR"][key] for key in config.conf["subtitleOCR"]}),
		)
		self._check("scheme store has presets", len(self._plugin.store) >= 3, str(len(self._plugin.store)))
		self._check(
			"screen curtain controller available",
			self._plugin.curtainGuard.available,
			repr(self._plugin.curtainGuard),
		)
		self._check("screen curtain is not suspended at start", not self._plugin.curtainGuard.suspended)

		gesture = keyboardHandler.KeyboardInputGesture.fromName("NVDA+windows+numpadDivide")
		script = getattr(gesture, "script", None)
		func = getattr(script, "__func__", script)
		self._check(
			"NVDA+windows+numpadDivide starts/stops recognition",
			getattr(func, "__name__", "") == "script_toggleRecognition",
			getattr(func, "__name__", repr(func)),
		)
		for gestureName, expected in (
			("NVDA+windows+numpadMinus", "script_schemeDialog"),
			("NVDA+shift+windows+numpadMinus", "script_openSettings"),
			("NVDA+windows+numpadEnter", "script_editorSave"),
			("NVDA+windows+numpadDelete", "script_editorCancel"),
			("NVDA+windows+numpadDecimal", "script_editorCancel"),
		):
			gesture = keyboardHandler.KeyboardInputGesture.fromName(gestureName)
			script = getattr(gesture, "script", None)
			func = getattr(script, "__func__", script)
			self._check(
				f"{gestureName} runs {expected}",
				getattr(func, "__name__", "") == expected,
				getattr(func, "__name__", repr(func)),
			)
		gesture = keyboardHandler.KeyboardInputGesture.fromName("NVDA+shift+windows+numpadMultiply")
		script = getattr(gesture, "script", None)
		func = getattr(script, "__func__", script)
		self._check(
			"NVDA+shift+windows+numpadMultiply picks a region",
			getattr(func, "__name__", "") == "script_pickRegion",
			getattr(func, "__name__", repr(func)),
		)
		self._check(
			"old scheme-cycling script removed",
			not hasattr(self._plugin, "script_nextScheme"),
		)
		self._check(
			"magnifier has no conflicting default",
			not hasattr(self._plugin, "script_editorPrevious")
			and not hasattr(self._plugin, "script_editorIncrease"),
		)

		for gestureName, scriptName in (
			("NVDA+windows+numpadPlus", "script_nextModel"),
		):
			try:
				gesture = keyboardHandler.KeyboardInputGesture.fromName(gestureName)
				script = getattr(gesture, "script", None)
				func = getattr(script, "__func__", script)
				boundName = getattr(func, "__name__", "")
			except Exception as error:  # noqa: BLE001
				boundName = f"error: {error}"
			self._check(f"{gestureName} bound", boundName == scriptName, boundName)

		# The magnifier guard must exist and must be a no-op while the magnifier
		# is off (the isolated configuration never enables it).
		self._check(
			"magnifier controller available",
			self._plugin.magnifierGuard.available,
			repr(self._plugin.magnifierGuard),
		)
		self._check(
			"magnifier is not suspended at start",
			not self._plugin.magnifierGuard.suspended and not self._plugin.magnifierGuard.suspend(),
		)
		# The guard must be able to stop the magnifier without writing the saved
		# preference; that is only possible when stop() accepts persist=False.
		try:
			import _magnifier

			parameters = inspect.signature(_magnifier.stop).parameters
			self._check(
				"magnifier stop supports persist=False",
				"persist" in parameters,
				repr(tuple(parameters)),
			)
		except Exception as error:  # noqa: BLE001
			self._check("magnifier stop supports persist=False", False, f"error: {error}")
		# Braille output is not offered in this release; the settings panel must
		# not present the removed "braille only" speech mode.
		try:
			from globalPlugins.subtitleOCR import config as cfgModule
			from globalPlugins.subtitleOCR.ui import settingsPanel as panelModule

			modeValues = [value for value, _label in panelModule.INTERRUPT_CHOICES]
			self._check(
				"braille-only speech mode is not offered",
				cfgModule.INTERRUPT_SILENT not in modeValues,
				repr(modeValues),
			)
			self._check(
				"magnifier setting exists",
				isinstance(config.conf["subtitleOCR"]["disableMagnifier"], bool),
				repr(config.conf["subtitleOCR"]["disableMagnifier"]),
			)
		except Exception as error:  # noqa: BLE001
			self._check("speech modes and magnifier setting", False, f"error: {error}")

		names = [scheme["name"] for scheme in self._plugin.store.schemes]
		presetNames = [preset["name"] for preset in self._module.schemes._presets()]
		names = [scheme["name"] for scheme in self._plugin.store.schemes]
		self._check(
			"region presets exist",
			all(name in names for name in presetNames),
			repr(names),
		)
		self._check(
			"preset names contain no model choice",
			all("CPU" not in name and "显卡" not in name for name in names),
			repr(names),
		)
		self._check(
			"default scheme is the lower quarter",
			self._plugin.store.active()["name"]
			== presetNames[self._module.schemes.DEFAULT_PRESET_INDEX],
			self._plugin.store.active()["name"],
		)

		# The interface language must follow NVDA's own language.
		from languageHandler import getLanguage

		language = (getLanguage() or "").lower()
		english = not language.startswith("zh")
		from globalPlugins.subtitleOCR.ui import settingsPanel as panelModule

		self._check(
			"model label follows the NVDA language",
			self._module.modelPacks.label("ppocr_v5") == ("Baidu OCR 5.0" if english else "百度OCR 5.0")
			and self._module.modelPacks.label("ppocr_v6") == ("Baidu OCR 6.0" if english else "百度OCR 6.0"),
			f"{language}: {self._module.modelPacks.label('ppocr_v5')!r}, "
			f"{self._module.modelPacks.label('ppocr_v6')!r}",
		)
		self._check(
			"settings strings follow the NVDA language",
			panelModule._("使用 GPU 加速")
			== ("Use GPU acceleration" if english else "使用 GPU 加速"),
			f"{language}: {panelModule._('使用 GPU 加速')!r}",
		)
		self._check(
			"scheme names follow the NVDA language",
			presetNames[self._module.schemes.DEFAULT_PRESET_INDEX]
			== ("Lower quarter of window" if english else "窗口下 1/4"),
			repr(presetNames),
		)

		self._frame = TestWindow()
		self._schedule(600, self._stepCapture)

	def _basis(self):
		return self._module.capture.clientRect(self._frame.GetHandle())

	def _stepCapture(self):
		basis = self._basis()
		self._check("client rect available", basis is not None, repr(basis))
		if basis is None:
			self._finish()
			return
		self._check("client rect size", basis.width > 800 and basis.height > 200, str(basis))
		captured = self._module.capture.captureRegion(basis)
		self._check("capture succeeded", captured is not None and captured.pixels is not None)
		self._check("capture not blank", not captured.blank)
		self._captured = captured
		self._basisRect = basis
		self._schedule(200, self._stepWindowsOcr)

	def _stepWindowsOcr(self):
		engines = self._module.engines
		engine = engines.windows_ocr.WindowsOcrEngine()
		engine.configure({})
		usable, reason = engine.isAvailable()
		self._check("Windows OCR available", usable, reason)
		if usable:
			try:
				engine.prepare()
				started = time.time()
				result = engine.recognize(self._captured.pixels, self._captured.imageInfo)
				elapsed = (time.time() - started) * 1000
				text = result.joinText()
				self._windowsText = text
				self._log(f"windows OCR {elapsed:.0f} ms: {text!r}")
				self._check("Windows OCR finds text", "12345" in text, text)
				self._check("Windows OCR has geometry", any(line.width > 0 for line in result.lines))
				self._check("Windows OCR duration", result.durationMs > 0)
			except Exception as error:
				log.exception(f"{PREFIX}: windows OCR failed")
				self._check("Windows OCR runs", False, str(error))
			finally:
				engine.close()
		self._schedule(200, self._stepOnnxOcr)

	def _stepOnnxOcr(self):
		engines = self._module.engines
		vendor = self._module.engines.vendor
		modelPacks = self._module.modelPacks
		self._check("vendor runtime present", vendor.vendorPresent())
		self._check("models present", vendor.modelDirectory("ppocr_v5", "") is not None)
		self._check(
			"the removed PP-OCRv3 model is not offered",
			"ppocr_v3" not in modelPacks.packIds(),
			repr(modelPacks.packIds()),
		)
		self._check(
			"an installation selecting the removed model falls back",
			modelPacks.getPack("ppocr_v3").id == modelPacks.DEFAULT_PACK,
		)
		results = {}
		cfg = self._module.config
		for gpuMode in (cfg.GPU_OFF, cfg.GPU_AUTO):
			cfg.setValue("gpuMode", gpuMode)
			engine = engines.onnx_ppocr.OnnxPpocrEngine()
			engine.configure({"detLimitSide": 960, "modelPack": "ppocr_v5", "customModelDir": ""})
			usable, reason = engine.isAvailable()
			if not usable:
				self._check(f"ONNX model available ({gpuMode})", False, reason)
				continue
			try:
				engine.setCaptureSize(
					self._captured.imageInfo.recogWidth,
					self._captured.imageInfo.recogHeight,
				)
				started = time.time()
				engine.prepare()
				prepared = (time.time() - started) * 1000
				started = time.time()
				result = engine.recognize(self._captured.pixels, self._captured.imageInfo)
				first = (time.time() - started) * 1000
				# The second call is the steady state: no first-shape compile.
				started = time.time()
				result = engine.recognize(self._captured.pixels, self._captured.imageInfo)
				elapsed = (time.time() - started) * 1000
				text = result.joinText()
				runtime = engine.runtimeDescription()
				results[gpuMode] = (text, elapsed, prepared, runtime, engine._detDml, engine._recDml)
				self._log(
					f"onnx {gpuMode} first {first:.0f} ms steady {elapsed:.0f} ms "
					f"(prepare {prepared:.0f} ms, runtime {runtime!r}, "
					f"detDml={engine._detDml} recDml={engine._recDml}): {text!r}",
				)
				self._check(f"ONNX ({gpuMode}) finds text", "12345" in text, text)
				self._check(f"ONNX ({gpuMode}) returns boxes", len(result.lines) >= 1)
				self._check(f"ONNX ({gpuMode}) under 3000 ms", elapsed < 3000, f"{elapsed:.0f} ms")
				self._check(f"ONNX ({gpuMode}) reports a runtime mode", bool(runtime), repr(runtime))
				if gpuMode == cfg.GPU_OFF:
					self._check(
						"ONNX on the CPU reports CPU",
						runtime == "CPU" and not engine._detDml and not engine._recDml and not engine._recFixed,
						f"{runtime!r} {engine._detDml} {engine._recDml} {engine._recFixed}",
					)
			except Exception as error:
				log.exception(f"{PREFIX}: ONNX OCR failed for {gpuMode}")
				self._check(f"ONNX ({gpuMode}) runs", False, str(error))
			finally:
				engine.close()
		hasDml = "DmlExecutionProvider" in vendor.availableProviders()
		if cfg.GPU_OFF in results and cfg.GPU_AUTO in results:
			cpuMs = results[cfg.GPU_OFF][1]
			gpuMs = results[cfg.GPU_AUTO][1]
			runtime = results[cfg.GPU_AUTO][3]
			if hasDml:
				self._check(
					"GPU mode uses DirectML for the detector",
					results[cfg.GPU_AUTO][4] is True,
					repr(results[cfg.GPU_AUTO]),
				)
				self._check(
					"GPU mode reports the graphics card",
					"显卡" in runtime,
					repr(runtime),
				)
				self._check(
					"GPU mode is not slower than the CPU path",
					gpuMs <= cpuMs * 1.15 + 5.0,
					f"cpu {cpuMs:.1f} ms, gpu {gpuMs:.1f} ms",
				)
				self._log(f"GPU vs CPU steady state: {gpuMs:.1f} ms vs {cpuMs:.1f} ms")
			else:
				self._check(
					"without DirectML the GPU mode stays on the CPU",
					results[cfg.GPU_AUTO][4] is False,
					repr(results[cfg.GPU_AUTO]),
				)
		# The sixth-generation pack has to work through the very same engine.
		directory = vendor.modelDirectory("ppocr_v6", "")
		self._check("sixth-generation model present", directory is not None, repr(directory))
		if directory is not None:
			cfg.setValue("gpuMode", cfg.GPU_OFF)
			engine = engines.onnx_ppocr.OnnxPpocrEngine()
			engine.configure({"detLimitSide": 960, "modelPack": "ppocr_v6", "customModelDir": ""})
			usable, reason = engine.isAvailable()
			self._check("sixth-generation model available", usable, reason)
			if usable:
				try:
					started = time.time()
					engine.prepare()
					result = engine.recognize(self._captured.pixels, self._captured.imageInfo)
					elapsed = (time.time() - started) * 1000
					text = result.joinText()
					self._log(f"onnx ppocr_v6 {elapsed:.0f} ms: {text!r}")
					self._check("sixth-generation model finds text", "12345" in text, text)
					self._check("sixth-generation model returns boxes", len(result.lines) >= 1)
					self._check("sixth-generation model under 5000 ms", elapsed < 5000, f"{elapsed:.0f} ms")
				except Exception as error:
					log.exception(f"{PREFIX}: PP-OCRv6 OCR failed")
					self._check("sixth-generation model runs", False, str(error))
				finally:
					engine.close()
			cfg.setValue("gpuMode", cfg.GPU_AUTO)
		self._onnxResults = results
		self._schedule(200, self._stepDirectMlFallback)

	def _stepDirectMlFallback(self):
		"""Regression: DirectML sessions must survive being replaced.

		When the DirectML recogniser is slower than the CPU it is destroyed and
		replaced while the DirectML detector is still alive.  That used to tear
		down a device shared by every DirectML session, and the next detector
		frame killed NVDA with an access violation (the pack that reproduced it
		for a user was PP-OCRv4).  A second engine that is opened and closed
		while the first one stays alive is the same failure mode.
		"""
		engines = self._module.engines
		cfg = self._module.config
		onnx = engines.onnx_ppocr
		previousDecision = onnx.chooseRecognitionDevice
		savedMode = cfg.gpuMode()
		onnx._CALIBRATION.clear()
		onnx.chooseRecognitionDevice = lambda *args, **kwargs: onnx.REC_CPU
		try:
			cfg.setValue("gpuMode", cfg.GPU_ON)
			engine = engines.onnx_ppocr.OnnxPpocrEngine()
			engine.configure({"detLimitSide": 960, "modelPack": "ppocr_v4", "customModelDir": ""})
			usable, reason = engine.isAvailable()
			self._check("DirectML fallback: PP-OCRv4 available", usable, reason)
			if usable:
				try:
					engine.setCaptureSize(
						self._captured.imageInfo.recogWidth,
						self._captured.imageInfo.recogHeight,
					)
					engine.prepare()
					result = engine.recognize(self._captured.pixels, self._captured.imageInfo)
					text = result.joinText()
					runtime = engine.runtimeDescription()
					self._log(
						f"DirectML fallback: runtime {runtime!r} text {text!r} "
						f"detDml={engine._detDml} recDml={engine._recDml}"
					)
					self._check(
						"DirectML fallback: the detector stays on the graphics card",
						engine._detDml,
					)
					self._check(
						"DirectML fallback: the recogniser uses the CPU",
						not engine._recDml and not engine._recFixed,
					)
					self._check(
						"DirectML fallback: the mixed runtime is reported",
						"显卡" in runtime and "CPU" in runtime,
						repr(runtime),
					)
					self._check("DirectML fallback: recognition still works", "12345" in text, text)
					# A second frame proves the surviving detector session is healthy.
					result = engine.recognize(self._captured.pixels, self._captured.imageInfo)
					self._check(
						"DirectML fallback: the next frame still works",
						"12345" in result.joinText(),
						result.joinText(),
					)
				except Exception as error:  # noqa: BLE001
					log.exception(f"{PREFIX}: DirectML fallback failed")
					self._check("DirectML fallback: no exception", False, str(error))
				finally:
					engine.close()
		finally:
			onnx.chooseRecognitionDevice = previousDecision
			onnx._CALIBRATION.clear()
			cfg.setValue("gpuMode", savedMode)
		self._schedule(200, self._stepTwoEngines)

	def _stepTwoEngines(self):
		"""Two engines alive at once: closing one must not break the other."""
		engines = self._module.engines
		cfg = self._module.config
		savedMode = cfg.gpuMode()
		cfg.setValue("gpuMode", cfg.GPU_AUTO)
		first = None
		second = None
		try:
			first = engines.onnx_ppocr.OnnxPpocrEngine()
			first.configure({"detLimitSide": 960, "modelPack": "ppocr_v5", "customModelDir": ""})
			first.setCaptureSize(
				self._captured.imageInfo.recogWidth,
				self._captured.imageInfo.recogHeight,
			)
			first.prepare()
			firstText = first.recognize(self._captured.pixels, self._captured.imageInfo).joinText()
			self._check("two engines: the first engine works", "12345" in firstText, firstText)
			second = engines.onnx_ppocr.OnnxPpocrEngine()
			second.configure({"detLimitSide": 960, "modelPack": "ppocr_v5", "customModelDir": ""})
			second.setCaptureSize(
				self._captured.imageInfo.recogWidth,
				self._captured.imageInfo.recogHeight,
			)
			second.prepare()
			secondText = second.recognize(self._captured.pixels, self._captured.imageInfo).joinText()
			self._check("two engines: the second engine works", "12345" in secondText, secondText)
			second.close()
			self._check(
				"two engines: the second engine closed",
				not second._prepared and second._det is None and second._rec is None,
			)
			second = None
			result = first.recognize(self._captured.pixels, self._captured.imageInfo)
			self._check(
				"two engines: the first engine survives the second closing",
				"12345" in result.joinText(),
				result.joinText(),
			)
		except Exception as error:  # noqa: BLE001
			log.exception(f"{PREFIX}: two engine lifecycle failed")
			self._check("two engines: no exception", False, str(error))
		finally:
			for engine in (second, first):
				if engine is not None:
					try:
						engine.close()
					except Exception:  # noqa: BLE001
						pass
			cfg.setValue("gpuMode", savedMode)
		self._schedule(200, self._stepOverlay)

	def _stepOverlay(self):
		plugin = self._plugin
		overlay = plugin.overlay
		inner = self._module.geometry.Rect(self._basisRect.x + 20, self._basisRect.y + 20, 300, 80)
		overlay.show(inner)
		self._check("overlay visible after show", overlay.visible)
		hwnd = overlay._frame.GetHandle() if overlay._frame else 0
		exStyle = self._module.capture.user32.GetWindowLongPtrW(hwnd, -20) if hwnd else 0
		self._check("overlay is layered", bool(exStyle & 0x00080000), hex(exStyle))
		self._check("overlay is click-through", bool(exStyle & 0x00000020), hex(exStyle))
		overlay.hide()
		self._check("overlay hidden", not overlay.visible)
		self._schedule(200, self._stepSettingsPanel)

	def _stepSettingsPanel(self):
		from globalPlugins.subtitleOCR import config as cfg
		from globalPlugins.subtitleOCR.ui.settingsPanel import SubtitleOcrPanel

		parent = wx.Frame(None)
		panel = None
		try:
			panel = SubtitleOcrPanel(parent)
			self._check("settings panel builds", panel is not None)
			self._check(
				"highlight colour choice lists presets",
				hasattr(panel, "highlightColourChoice") and panel.highlightColourChoice.GetCount() >= 12,
				str(panel.highlightColourChoice.GetCount()),
			)
			self._check(
				"highlight colour preview exists",
				hasattr(panel, "colourPreview") and panel.colourPreview.GetBackgroundColour().IsOk(),
			)
			self._check(
				"settings panel offers the flat model list",
				hasattr(panel, "modelChoice") and panel.modelChoice.GetCount() >= 4,
				str(panel.modelChoice.GetCount()) if hasattr(panel, "modelChoice") else "missing",
			)
			self._check(
				"settings panel offers the GPU choice",
				hasattr(panel, "gpuChoice") and panel.gpuChoice.GetCount() == 3,
				str(panel.gpuChoice.GetCount()) if hasattr(panel, "gpuChoice") else "missing",
			)
			self._check(
				"settings panel has no engine choice",
				not hasattr(panel, "engineChoice"),
			)
			self._check(
				"settings panel offers the picker margins",
				hasattr(panel, "pickVerticalCtrl") and hasattr(panel, "pickHorizontalCtrl"),
			)
			boxes = [
				child.GetLabel() for child in panel.GetChildren() if isinstance(child, wx.StaticBox)
			]
			self._check(
				"the margins have no group box of their own",
				len(boxes) == 5,
				repr(boxes),
			)
			from globalPlugins.subtitleOCR.ui import settingsPanel as panelModule

			hint = panel.pickPaddingHint.GetLabel()
			expectedHint = panelModule._(
				"整窗识别并选择字幕区域支持，在识别到的文字周围额外留出的空白，"
				"单位为像素。适当留白可以减少文字被裁掉的情况，通常能提高识别准确率。",
			)
			self._check(
				"the margin hint uses the requested wording",
				hint == expectedHint,
				repr(hint),
			)
			self._check(
				"the margin hint names no shortcut",
				"NVDA" not in hint,
				repr(hint),
			)
			self._check(
				"the model description is not repeated by the panel",
				not hasattr(panel, "modelDetail"),
			)
			self._check(
				"the GPU hint is not repeated by the panel",
				not hasattr(panel, "gpuHint"),
			)
			self._check(
				"the model status line is not repeated by the panel",
				not hasattr(panel, "statusLabel"),
			)
			status = panel._statusText()
			self._check(
				"the Check again button still reports the model state",
				panel.modelChoice.GetString(panel.modelChoice.GetSelection()) in status,
				repr(status),
			)
			expectedRuntimePrefix = panelModule._("运行方式：{mode}").format(mode="")
			self._check(
				"the model status reports the runtime mode",
				expectedRuntimePrefix in status,
				repr(status),
			)
			self._check(
				"settings panel offers the donation button",
				hasattr(panel, "rewardButton")
				and panel.rewardButton.GetLabel() == panelModule._("打赏（微信收款二维码）"),
				repr(getattr(panel, "rewardButton", None) and panel.rewardButton.GetLabel()),
			)
			previewAcceptsFocus = getattr(
				panel.colourPreview, "AcceptsFocusFromKeyboard", lambda: True,
			)()
			self._check(
				"the colour preview is not a tab stop",
				not previewAcceptsFocus,
				repr(previewAcceptsFocus),
			)
			nameBuffer = ctypes.create_unicode_buffer(256)
			ctypes.windll.user32.GetWindowTextW(
				panel.colourPreview.GetHandle(), nameBuffer, 256,
			)
			self._check(
				"the colour preview has an accessible name",
				nameBuffer.value == panelModule._("高亮颜色预览"),
				repr(nameBuffer.value),
			)
			self._check(
				"the settings panel shows the new defaults",
				panel.intervalCtrl.GetValue() == 300
				and panel.forceCtrl.GetValue() == 600
				and panel.holdCtrl.GetValue() == 600,
				f"{panel.intervalCtrl.GetValue()} {panel.forceCtrl.GetValue()} {panel.holdCtrl.GetValue()}",
			)
			panel.highlightThicknessCtrl.SetValue(4)
			panel.highlightColourChoice.SetSelection(4)
			panel._refreshColourPreview()
			from globalPlugins.subtitleOCR import palette as paletteModule

			expected = paletteModule.presetColour("red")
			preview = panel.colourPreview.GetBackgroundColour()
			self._check(
				"colour preview follows the selection",
				(preview.Red(), preview.Green(), preview.Blue()) == expected,
				f"{(preview.Red(), preview.Green(), preview.Blue())} != {expected}",
			)
			panel.curtainCheckBox.SetValue(False)
			panel.gpuChoice.SetSelection(2)
			panel.pickVerticalCtrl.SetValue(20)
			panel.pickHorizontalCtrl.SetValue(35)
			panel.onSave()
			self._check(
				"GPU mode saved",
				cfg.gpuMode() == cfg.GPU_OFF,
				cfg.gpuMode(),
			)
			self._check(
				"highlight settings saved",
				cfg.get("highlightThickness") == 4 and cfg.get("highlightColourPreset") == "red",
				f"{cfg.get('highlightThickness')} {cfg.get('highlightColourPreset')}",
			)
			self._check(
				"screen curtain setting saved",
				cfg.get("disableScreenCurtain") is False,
				repr(cfg.get("disableScreenCurtain")),
			)
			self._check(
				"picker margins saved",
				cfg.pickPadding() == (20, 35),
				repr(cfg.pickPadding()),
			)
			panel._onRestoreDefaults(None)
			panel.onSave()
			self._check(
				"highlight defaults restored",
				cfg.get("highlightColourPreset") == "yellow" and cfg.get("highlightThickness") == 2,
				f"{cfg.get('highlightColourPreset')} {cfg.get('highlightThickness')}",
			)
			self._check(
				"screen curtain default is on",
				cfg.get("disableScreenCurtain") is True,
				repr(cfg.get("disableScreenCurtain")),
			)
			self._check(
				"picker margins restored to their defaults",
				cfg.pickPadding() == (10, 15),
				repr(cfg.pickPadding()),
			)
		finally:
			if panel is not None:
				panel.Destroy()
			parent.Destroy()
		self._schedule(200, self._stepSettingsTabOrder)

	def _stepSettingsTabOrder(self):
		"""Tab through the settings panel and record what really takes the focus.

		The colour preview only shows a colour, so tabbing must never stop on
		it: a screen reader would announce a bare "panel" with no name.  The
		speech of every stop is logged as well, which shows whether a long hint
		is read again on each focus change.
		"""
		from speech import speech as speechModule

		from globalPlugins.subtitleOCR.ui.settingsPanel import SubtitleOcrPanel

		dialog = wx.Dialog(None, title="ts-tab-order")
		panel = None
		stops = []
		spoken: list[str] = []
		originalSpeak = speechModule.speak

		def captureSpeak(sequence, *args, **kwargs):
			try:
				text = " ".join(item for item in sequence if isinstance(item, str))
				if text.strip():
					spoken.append(text.strip())
			except Exception:  # noqa: BLE001 - capture must not break speech
				pass
			return originalSpeak(sequence, *args, **kwargs)

		try:
			speechModule.speak = captureSpeak
			panel = SubtitleOcrPanel(dialog)
			sizer = wx.BoxSizer(wx.VERTICAL)
			sizer.Add(panel, 1, wx.EXPAND)
			dialog.SetSizer(sizer)
			dialog.SetSize((640, 480))
			dialog.Show()
			dialog.Raise()
			try:
				self._module.capture.activateWindow(dialog.GetHandle())
			except Exception:  # noqa: BLE001 - the log shows whether it worked
				log.debug(f"{PREFIX}: could not activate the tab-order dialog", exc_info=True)
			panel.modelChoice.SetFocus()
			time.sleep(0.3)
			spoken.clear()
			simulator = wx.UIActionSimulator()
			for _ in range(15):
				simulator.KeyDown(wx.WXK_TAB)
				simulator.KeyUp(wx.WXK_TAB)
				wx.Yield()
				time.sleep(0.3)
				wx.Yield()
				window = wx.Window.FindFocus()
				stops.append(window)
				self._log(
					f"tab {len(stops)}: {type(window).__name__} :: "
					f"{' | '.join(spoken) if spoken else '(silent)'}",
				)
				spoken.clear()
			names = [type(window).__name__ for window in stops]
			self._check(
				"Tab never stops on the colour preview",
				panel.colourPreview not in stops,
				repr(names),
			)
			self._log(
				f"tab order: {len({id(window) for window in stops})} distinct stops, "
				f"{sum(1 for window in stops if window is None)} without focus",
			)
		finally:
			speechModule.speak = originalSpeak
			dialog.Destroy()
		self._schedule(200, self._stepSettingsDialogShortcut)

	def _stepSettingsDialogShortcut(self):
		"""The settings shortcut must really open NVDA's settings on our panel."""
		from globalPlugins.subtitleOCR.ui.settingsPanel import SubtitleOcrPanel

		plugin = self._plugin
		before = set(wx.GetTopLevelWindows())
		try:
			plugin.script_openSettings(None)
		except Exception as error:  # noqa: BLE001
			log.exception(f"{PREFIX}: opening the settings dialog failed")
			self._check("settings shortcut runs", False, repr(error))
			self._schedule(200, self._stepReward)
			return
		opened = [
			window
			for window in wx.GetTopLevelWindows()
			if window not in before and hasattr(window, "categoryClasses")
		]
		self._check("settings shortcut opens the settings dialog", bool(opened), repr(opened))
		if opened:
			dialog = opened[0]
			self._check(
				"settings dialog lists our category",
				SubtitleOcrPanel in getattr(dialog, "categoryClasses", []),
			)
			current = getattr(dialog, "currentCategory", None)
			self._check(
				"settings dialog opens on our category",
				isinstance(current, SubtitleOcrPanel) or current is SubtitleOcrPanel,
				repr(current),
			)
			try:
				dialog.Close()
			finally:
				if dialog in wx.GetTopLevelWindows():
					dialog.Destroy()
		self._schedule(200, self._stepReward)

	def _stepReward(self):
		"""The donation QR code must verify, show full screen and close on Escape."""
		from globalPlugins.subtitleOCR.ui import reward
		from globalPlugins.subtitleOCR.ui import rewardData

		self._rewardWindow = None
		try:
			data = rewardData.loadPng()
			self._check(
				"donation image passes its integrity check",
				len(data) == rewardData.PNG_BYTES and data.startswith(b"\x89PNG\r\n\x1a\n"),
				repr(len(data)),
			)
			image = reward.loadImage()
			self._check(
				"donation image decodes",
				image.IsOk() and image.GetWidth() == rewardData.PNG_WIDTH,
				repr((image.IsOk(), image.GetWidth())),
			)
			self._rewardWindow = reward.showRewardWindow(self._frame)
			wx.Yield()
			time.sleep(0.4)
			wx.Yield()
			window = self._rewardWindow
			self._check("donation window is shown", window.IsShown())
			self._check("donation window is full screen", window.IsFullScreen())
			index = wx.Display.GetFromPoint(window.GetScreenPosition())
			if index < 0:
				index = 0
			geometry = wx.Display(index).GetGeometry()
			self._check(
				"donation window covers the monitor",
				window.GetSize() == geometry.GetSize(),
				f"{window.GetSize()} != {geometry.GetSize()}",
			)
			nameBuffer = ctypes.create_unicode_buffer(256)
			ctypes.windll.user32.GetWindowTextW(
				window._panel.GetHandle(), nameBuffer, 256,
			)
			self._check(
				"donation panel has an accessible name",
				nameBuffer.value == reward._("微信收款二维码"),
				repr(nameBuffer.value),
			)
			event = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
			event.SetKeyCode(wx.WXK_ESCAPE)
			window._onCharHook(event)
			wx.Yield()
			time.sleep(0.3)
			wx.Yield()
			self._check("donation window closes on Escape", reward._window is None)
			self._check(
				"donation window is destroyed",
				not any(isinstance(item, reward.RewardWindow) for item in wx.GetTopLevelWindows()),
			)
			# The add-on unload path must be able to close the window too.
			self._rewardWindow = reward.showRewardWindow(self._frame)
			wx.Yield()
			time.sleep(0.3)
			wx.Yield()
			reward.closeRewardWindow()
			wx.Yield()
			time.sleep(0.3)
			wx.Yield()
			self._check(
				"donation window can be closed programmatically",
				reward._window is None,
				repr(reward._window),
			)
		except Exception as error:  # noqa: BLE001
			log.exception(f"{PREFIX}: donation window failed")
			self._check("donation window flow runs", False, repr(error))
		finally:
			try:
				reward.closeRewardWindow()
			except Exception:  # noqa: BLE001
				pass
		self._schedule(200, self._stepTracker)

	def _stepTracker(self):
		plugin = self._plugin
		self._spoken = []
		self._announcements = []
		self._originalSpeak = plugin.speaker.speak
		self._originalAnnounce = plugin.speaker.announce

		def speak(text, mode="replace", useBraille=False):
			self._spoken.append(text)

		def announce(text):
			self._announcements.append(text)

		plugin.speaker.speak = speak
		plugin.speaker.announce = announce
		scheme = dict(plugin.store.active() or {})
		# The Windows recogniser needs no model files, so the tracker test does
		# not depend on the ONNX runtime being loadable.
		config.conf["subtitleOCR"]["modelPack"] = "windowsOcr"
		scheme["refreshIntervalMs"] = 200
		scheme["changeThresholdPct"] = 5
		scheme["region"] = {"left": 0.0, "top": 0.0, "width": 1.0, "height": 1.0}
		self._previousBackgroundSetting = config.conf["subtitleOCR"]["pauseWhenBackground"]
		config.conf["subtitleOCR"]["pauseWhenBackground"] = False
		self._trackerScheme = scheme
		started = plugin.tracker.start(scheme, hwnd=self._frame.GetHandle())
		self._check("tracker starts", started)
		self._schedule(2600, self._stepTrackerCheck)

	def _stepTrackerCheck(self):
		plugin = self._plugin
		speaks = list(self._spoken)
		self._log(f"tracker spoke {len(speaks)} time(s): {speaks[:3]!r}")
		self._log(f"tracker announcements: {self._announcements[:6]!r}")
		self._check("tracker spoke a subtitle", any("12345" in text for text in speaks), repr(speaks))
		self._check("tracker did not repeat endlessly", len(speaks) <= 2, str(len(speaks)))
		stats = plugin.tracker.stats()
		self._log(f"tracker stats: {stats}")
		self._check("tracker captured frames", stats["frames"] >= 2, str(stats["frames"]))
		self._check("tracker recognised frames", stats["ocr"] >= 1, str(stats["ocr"]))

		# NVDA+Alt+PageDown switches the model and announces only its name.
		plugin.script_nextModel(None)
		last = self._announcements[-1] if self._announcements else ""
		expected = self._module.modelPacks.label(config.conf["subtitleOCR"]["modelPack"])
		self._check(
			"model switch announces the model name only",
			last == expected and "CPU" not in last and "显卡" not in last and "模型" not in last,
			f"{last!r} != {expected!r}",
		)
		# A settings/model change must reach the running recogniser immediately.
		signature = getattr(plugin.tracker, "_engineSignature", None)
		self._check(
			"model switch applies to the running session",
			plugin.tracker.isRunning and signature is not None and signature[0] == config.conf["subtitleOCR"]["modelPack"],
			repr(signature),
		)
		# Go back to the model without external files for the remaining steps.
		config.conf["subtitleOCR"]["modelPack"] = "windowsOcr"
		plugin.afterSettingsChanged()

		plugin.tracker.stop(announce=False)
		self._check("tracker stopped", not plugin.tracker.isRunning)
		plugin.speaker.speak = self._originalSpeak
		plugin.speaker.announce = self._originalAnnounce
		try:
			config.conf["subtitleOCR"]["pauseWhenBackground"] = self._previousBackgroundSetting
		except Exception:
			pass
		# The rest of the test drives the recognition session directly: the
		# isolated NVDA's own window is in the foreground, so starting the
		# session through the shortcut would (correctly) refuse to run.
		plugin._sessionHwnd = self._frame.GetHandle()
		plugin._sessionActive = True
		self._schedule(200, self._stepEditor)

	def _stepEditor(self):
		plugin = self._plugin
		scheme = plugin.store.active()
		# Use a region that can grow in every direction: the full-screen preset
		# is already at the edges and cannot be enlarged any further.
		scheme["region"] = {"left": 0.1, "top": 0.6, "width": 0.8, "height": 0.3}
		plugin.store.save()
		self._baseId = scheme["id"]
		self._baseRegion = dict(scheme["region"])
		plugin.overlay.hide()
		plugin.script_editRegion(None)
		editor = plugin.editor
		self._check("editor active", editor is not None and editor.active)
		self._check("overlay visible while editing", plugin.overlay.visible)
		self._check("editor has a real window", editor is not None and editor._frame is not None and editor._frame.IsShown())
		if editor is not None and editor._panel is not None:
			panelName = ctypes.create_unicode_buffer(256)
			ctypes.windll.user32.GetWindowTextW(editor._panel.GetHandle(), panelName, 256)
			self._check(
				"the region editor panel has an accessible name",
				panelName.value == self._module.editorModule._("字幕区域编辑"),
				repr(panelName.value),
			)
		if editor is None:
			self._schedule(300, self._stepSchemeUI)
			return
		frameHwnd = editor._frame.GetHandle()
		foreground = self._module.capture.getForegroundWindow()
		focus = wx.Window.FindFocus()
		self._log(f"editor hwnd={frameHwnd:#x} foreground={foreground:#x} focus={focus!r}")
		self._check("editor owns the foreground window", foreground == frameHwnd, hex(foreground))
		self._check("keyboard focus is inside the editor", focus is not None and _isDescendant(focus, editor._frame), repr(focus))
		self._editorIndexBefore = editor._index
		simulator = wx.UIActionSimulator()
		self._simulator = simulator
		simulator.KeyDown(wx.WXK_RIGHT)
		simulator.KeyUp(wx.WXK_RIGHT)
		self._schedule(400, self._stepEditorKeyCheck)

	def _stepEditorKeyCheck(self):
		plugin = self._plugin
		editor = plugin.editor
		if editor is None:
			self._check("editor survived the right arrow", False)
			self._schedule(300, self._stepSchemeUI)
			return
		self._check(
			"plain Right arrow changes the editor item",
			editor._index != self._editorIndexBefore,
			f"{self._editorIndexBefore} -> {editor._index}",
		)
		self._regionBeforeUp = dict(editor.scheme["region"])
		self._simulator.KeyDown(wx.WXK_UP)
		self._simulator.KeyUp(wx.WXK_UP)
		self._schedule(500, self._stepEditorKeyCheck2)

	def _stepEditorKeyCheck2(self):
		plugin = self._plugin
		editor = plugin.editor
		if editor is None:
			self._check("editor survived the up arrow", False)
			self._schedule(300, self._stepSchemeUI)
			return
		self._check(
			"plain Up arrow adjusts the region",
			editor.scheme["region"] != self._regionBeforeUp,
			f"{self._regionBeforeUp} -> {editor.scheme['region']}",
		)
		temporary = plugin.store.temporary()
		self._check("first edit creates a temporary scheme", temporary is not None)
		self._check("temporary scheme is active", temporary is not None and plugin.store.activeId == temporary["id"])
		self._check("editor edits the temporary scheme", editor.scheme is temporary)
		self._check(
			"base scheme is untouched",
			plugin.store.get(self._baseId)["region"] == self._baseRegion,
			f"{self._baseRegion} -> {plugin.store.get(self._baseId)['region']}",
		)
		self._check("temporary region changed", temporary is not None and temporary["region"] != self._baseRegion)
		editor.save()
		self._check("editor closed after save", plugin.editor is None)
		self._check("overlay hidden after save", not plugin.overlay.visible)
		temporary = plugin.store.temporary()
		self._check("temporary region persisted", temporary is not None and temporary["region"] != self._baseRegion)
		self._check("recognition resumed after saving", plugin.tracker.isRunning)
		plugin.tracker.stop(announce=False)
		self._schedule(400, self._stepEditorCancel)

	def _stepEditorCancel(self):
		plugin = self._plugin
		plugin.script_editRegion(None)
		editor = plugin.editor
		self._check("editor reopened", editor is not None and editor.active)
		if editor is None:
			self._schedule(300, self._stepSchemeUI)
			return
		startId = plugin.store.activeId
		startRegion = dict(plugin.store.active()["region"])
		editor.adjust(1)  # "模式": switch to another scheme
		self._check("mode item switches schemes", plugin.store.activeId != startId)
		editor.adjust(1)  # switch again, stays on the mode item
		editor.nextOption(1)  # "上边缘"
		editor.adjust(1)  # modify the newly selected scheme -> temporary
		# End the session first so cancelling does not restart the tracker.
		plugin._sessionActive = False
		plugin._sessionHwnd = 0
		editor.cancel()
		self._check("editor closed after cancel", plugin.editor is None)
		self._check("cancel restored the starting scheme", plugin.store.activeId == startId)
		self._check("cancel restored the starting region", plugin.store.active()["region"] == startRegion)
		self._schedule(300, self._stepSchemeUI)

	def _stepSchemeUI(self):
		plugin = self._plugin
		plugin.script_schemeDialog(None)
		dialog = plugin.schemeDialog
		self._check("scheme manager opened", dialog is not None and dialog.IsShown())
		if dialog is None:
			self._schedule(200, self._stepPicker)
			return
		focus = wx.Window.FindFocus()
		self._check("focus is inside the scheme manager", _isDescendant(focus, dialog), repr(focus))
		self._alive = False
		core.callLater(150, self._markAlive)
		self._managerDialog = dialog
		self._schedule(700, self._stepSchemeUICheck)

	def _markAlive(self):
		self._alive = True

	def _stepSchemeUICheck(self):
		plugin = self._plugin
		dialog = self._managerDialog
		self._check("NVDA stays responsive while the manager is open", self._alive)
		if dialog is None:
			self._schedule(200, self._stepPicker)
			return
		dialog._openEditor(dialog._current())
		edit = dialog._editDialog
		self._check("scheme editor opened", edit is not None and edit.IsShown())
		if edit is not None:
			current = dialog._current()
			self._log(
				f"manager selection: {current['id'] if current else None} "
				f"{current['name'] if current else None}; active: {plugin.store.activeId} "
				f"{plugin.store.active()['name']}; editing: {edit._scheme['id']} {edit._scheme['name']}",
			)
			edit.nameCtrl.SetValue("自检方案")
			edit._onOk(None)
			saved = plugin.store.active()
			self._check(
				"edited scheme saved",
				saved["name"] == "自检方案",
				f"active={saved['name']} id={saved['id']} current={current['id'] if current else None} "
				f"names={[s['name'] for s in plugin.store.schemes]}",
			)
			self._check("editor closed after save", dialog._editDialog is None)
			active = plugin.store.active()
			if active is not None and active.get("temporary"):
				self._check("save-temporary button enabled", dialog.saveTempButton.IsEnabled())
				self._check("revert-temporary button enabled", dialog.revertTempButton.IsEnabled())
				base = plugin.store.get(str(active.get("baseId") or ""))
				dialog._onRevertTemporary(None)
				self._check(
					"revert restores the base region",
					base is not None and plugin.store.active()["region"] == base["region"],
					repr(base["region"]) if base else "no base",
				)
		dialog.Close()
		self._check("scheme manager reference cleared", plugin.schemeDialog is None)
		self._schedule(300, self._stepPicker)

	def _onPickerDone(self, result):
		self._pickerResult = result

	def _stepPicker(self):
		# End-to-end whole-window picking: OCR the test window, let the result
		# window open, then apply the first recognised line.
		plugin = self._plugin
		plugin._sessionHwnd = self._frame.GetHandle()
		plugin._sessionActive = True
		plugin.script_pickRegion(None)
		self._check("whole-window OCR started", plugin._pickerBusy)
		self._schedule(3000, self._stepPickerFlowCheck)

	def _stepPickerFlowCheck(self):
		from globalPlugins.subtitleOCR.ui.resultBrowser import RegionPickWindow

		plugin = self._plugin
		window = plugin.pickWindow
		self._check("whole-window OCR opened the result window", window is not None and window.IsShown())
		if window is None:
			plugin._pickerBusy = False
			plugin.overlay.hide()
			self._schedule(300, self._stepMemory)
			return
		self._check("result window lists recognised lines", len(window._items) >= 1, str(len(window._items)))
		plugin.overlay.hide()
		# Synthetic window checks (the real window has already been exercised).
		line = self._module.engines.base.OcrLine(
			text=TEXT_SAMPLE, left=30, top=30, width=400, height=50,
		)
		self._pickerResult = "unset"
		synthetic = RegionPickWindow(
			[line],
			self._captured.imageInfo,
			self._basisRect,
			plugin.overlay,
			plugin.speaker,
			onDone=self._onPickerDone,
		)
		self._check("synthetic result window shows one line", len(synthetic._items) == 1, str(len(synthetic._items)))
		self._check("synthetic window highlights the line", plugin.overlay.visible and plugin.overlay.secondary is not None)
		if synthetic._items:
			region = synthetic._items[0]["region"]
			self._check("synthetic window computes a region", region is not None, repr(region))
			self._check("synthetic region inside basis", 0.0 <= region["left"] <= 1.0 and 0.0 <= region["top"] <= 1.0)
			self._check("synthetic region has size", region["width"] > 0 and region["height"] > 0)
			# The adopted region must include the configured blank margin around
			# the recognized line, not just the tight text box.
			verticalPad, horizontalPad = self._module.config.pickPadding()
			basis = self._basisRect
			imageInfo = self._captured.imageInfo
			raw = self._module.geometry.pixelsToFractions(
				self._module.geometry.Rect(
					int(round(imageInfo.convertXToScreen(line.left))),
					int(round(imageInfo.convertYToScreen(line.top))),
					max(1, int(round(imageInfo.convertWidthToScreen(line.width)))),
					max(1, int(round(imageInfo.convertHeightToScreen(line.height)))),
				),
				basis,
			)
			expectedWidth = raw["width"] + 2.0 * horizontalPad / basis.width
			expectedHeight = raw["height"] + 2.0 * verticalPad / basis.height
			self._check(
				"picker applies the horizontal margin",
				abs(region["width"] - expectedWidth) < 1e-6,
				f"{region['width']} != {expectedWidth}",
			)
			self._check(
				"picker applies the vertical margin",
				abs(region["height"] - expectedHeight) < 1e-6,
				f"{region['height']} != {expectedHeight}",
			)
		synthetic.closeSilently()
		self._check("synthetic window closes without callback", self._pickerResult == "unset")
		before = dict(plugin.store.active()["region"])
		window._choose("apply")
		self._check("picked line becomes the active region", plugin.store.active()["region"] != before)
		self._check("result window closed after applying", plugin.pickWindow is None)
		self._check("temporary scheme active after picking", plugin.store.temporary() is not None)
		plugin.tracker.stop(announce=False)
		plugin._sessionActive = False
		plugin._sessionHwnd = 0
		self._schedule(300, self._stepMemory)

	def _stepMemory(self):
		import psutil

		process = psutil.Process()
		before = process.memory_info().rss / 1048576.0
		engine = self._module.engines.onnx_ppocr.OnnxPpocrEngine()
		engine.configure(
			{"detLimitSide": 960, "modelPack": "ppocr_v5", "customModelDir": ""},
		)
		usable, _reason = engine.isAvailable()
		if usable:
			engine.prepare()
			started = time.time()
			for index in range(10):
				engine.recognize(self._captured.pixels, self._captured.imageInfo)
			average = (time.time() - started) * 1000 / 10
			engine.close()
			after = process.memory_info().rss / 1048576.0
			self._log(f"ONNX average {average:.0f} ms, RSS {before:.0f} -> {after:.0f} MB")
			self._check("ONNX average under 500 ms", average < 500, f"{average:.0f} ms")
			self._check("memory growth under 200 MB", after - before < 200, f"{after - before:.0f} MB")
		self._schedule(300, self._stepTeardown)

	def _stepTeardown(self):
		plugin = self._plugin
		self._check(
			"no dialogs left open",
			plugin.schemeDialog is None and plugin.pickWindow is None and plugin.editor is None,
		)
		plugin.terminate()
		self._check("plugin instance cleared", self._module.activePlugin() is None)
		self._check(
			"settings panel removed",
			self._module.ui.settingsPanel.SubtitleOcrPanel not in NVDASettingsDialog.categoryClasses,
		)
		self._check("overlay destroyed", not plugin.overlay.visible)
		if self._frame is not None:
			try:
				self._frame.Destroy()
			except Exception:
				pass
		self._finish()
