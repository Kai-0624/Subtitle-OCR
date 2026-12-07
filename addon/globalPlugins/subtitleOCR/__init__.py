# -*- coding: utf-8 -*-
# A part of the subtitleOCR add-on for NVDA.
# This file is covered by the GNU General Public License, version 2 or later.

"""Automatic recognition and speech of hard-coded video subtitles.

The add-on captures a window-relative region on a timer, recognises the text
with one of the bundled offline models (PP-OCR, or the recogniser built into
Windows) and speaks only new subtitles.  See ``readme.html`` for the user
manual.

Interaction model
-----------------
Recognition is started once for the current window with NVDA+Windows+NumPad
Divide; this "recognition mode" is required for region editing and
whole-window picking.  Region editing and the whole-window OCR result list are
presented in small focus-holding windows, so plain arrow keys browse the
results instead of controlling the video player.

There is no notion of an "engine" any more: NVDA+Windows+NumPad Plus switches
the recognition model, and the settings dialog offers the model plus one global
"use the GPU" preference.  Both take effect immediately.

The first change made to a scheme is written to a temporary copy of it; the
presets are never modified by an experiment.  The temporary scheme can be
saved as a permanent scheme from the scheme manager.
"""

from __future__ import annotations

import copy
import threading

import addonHandler
import globalPluginHandler
import gui
import wx
from gui import NVDASettingsDialog
from logHandler import log
from scriptHandler import script

from . import capture
from . import config as cfg
from . import curtain as curtainModule
from . import editor as editorModule
from . import engines
from . import geometry
from . import highlight
from . import magnifier as magnifierModule
from . import modelPacks
from . import schemes
from . import speaker as speakerModule
from . import tracker as trackerModule
from .ui.settingsPanel import SubtitleOcrPanel

addonHandler.initTranslation()

_instance = None


def activePlugin():
	"""Return the running plugin instance (used by the dialogs)."""
	return _instance


class GlobalPlugin(globalPluginHandler.GlobalPlugin):
	# Translators: Category shown in NVDA's Input Gestures dialog.
	scriptCategory = _("字幕识别")

	def __init__(self):
		super().__init__()
		global _instance
		_instance = self
		self.speaker = speakerModule.Speaker()
		self.overlay = highlight.HighlightOverlay()
		self.curtainGuard = curtainModule.ScreenCurtainGuard()
		self.magnifierGuard = magnifierModule.MagnifierGuard()
		# One-time move to the 0.7.0 defaults.  Do it before loading the scheme
		# store so its migration sees the new values.
		try:
			cfg.migrate()
		except Exception:  # noqa: BLE001 - a broken config must not stop NVDA
			log.debug("subtitleOCR: config migration failed", exc_info=True)
		self.store = schemes.SchemeStore.load(cfg.configDirectory())
		self._applyLegacyModelSettings()
		if getattr(self.store, "migrated", False):
			# Persist the upgraded schema so the migration only runs once.
			try:
				if not self.store.save():
					log.warning("subtitleOCR: saving the migrated schemes failed")
			except Exception:  # noqa: BLE001
				log.debug("subtitleOCR: saving migrated schemes failed", exc_info=True)
		self.tracker = trackerModule.Tracker(self.speaker, onFinished=self._onTrackerFinished)
		self.editor = None
		self.pickWindow = None
		self.schemeDialog = None
		self._sessionActive = False
		self._sessionHwnd = 0
		self._lastTargetHwnd = 0
		self._pickerBusy = False
		self._pickGeneration = 0
		self._regionPreviewCall = None
		self._schemeSaveCall = None
		self._suppressAutoResume = False
		self._editorStartId = ""
		self._editorSnapshot = None
		self._editorStartHadTemp = False
		self._terminated = False
		self._saveFailureAnnounced = False
		self._lastEditor = None
		self._registerPanel()
		self._syncSchemeSettings()
		if self.store.loadError:
			log.warning(f"subtitleOCR: could not read schemes: {self.store.loadError}")
			# Announce after startup: the user must know that their schemes were
			# reset and where the backup is, but not in the middle of NVDA load.
			try:
				wx.CallLater(1500, self._announceSchemeRecovery)
			except Exception:  # noqa: BLE001
				pass
		log.info("subtitleOCR: plugin loaded")

	def _announceSchemeRecovery(self) -> None:
		if self._terminated:
			return
		backup = getattr(self.store, "corruptBackup", "") or ""
		if backup:
			self.speaker.announce(
				_("识别方案文件损坏，已恢复内置方案。原文件已备份为：{path}").format(path=backup),
			)
		else:
			self.speaker.announce(_("识别方案文件损坏，已恢复内置方案"))

	def terminate(self):
		global _instance
		self._terminated = True
		# Flush a debounced scheme save before the window that scheduled it goes
		# away; otherwise edits made in the last 400 ms are silently lost.
		try:
			self._saveSchemes(immediate=True)
		except Exception:  # noqa: BLE001
			log.debug("subtitleOCR: flushing the scheme save failed", exc_info=True)
		for attribute in ("_schemeSaveCall", "_regionPreviewCall"):
			call = getattr(self, attribute, None)
			if call is not None:
				try:
					call.Stop()
				except Exception:  # noqa: BLE001
					pass
				setattr(self, attribute, None)
		try:
			self._stopSession(announce=False)
		except Exception:  # noqa: BLE001
			log.debug("subtitleOCR: stopping the session failed", exc_info=True)
		try:
			for attribute in ("pickWindow", "schemeDialog"):
				window = getattr(self, attribute, None)
				if window is not None:
					try:
						window.Close()
					except Exception:  # noqa: BLE001
						pass
					setattr(self, attribute, None)
		finally:
			try:
				if self.editor is not None:
					self.editor.finish(False)
					self.editor = None
			except Exception:  # noqa: BLE001
				log.debug("subtitleOCR: closing the region editor failed", exc_info=True)
			try:
				self.tracker.stop(announce=False)
			except Exception:  # noqa: BLE001
				log.debug("subtitleOCR: stopping the tracker failed", exc_info=True)
			try:
				self.overlay.destroy()
			except Exception:  # noqa: BLE001
				pass
			try:
				self.curtainGuard.restore()
			except Exception:  # noqa: BLE001
				pass
			try:
				self.magnifierGuard.restore()
			except Exception:  # noqa: BLE001
				pass
			try:
				from .ui import reward

				reward.closeRewardWindow()
			except Exception:  # noqa: BLE001
				log.debug("subtitleOCR: closing the donation window failed", exc_info=True)
			self._unregisterPanel()
			_instance = None
			log.info("subtitleOCR: plugin terminated")
			super().terminate()

	# -- settings panel ----------------------------------------------------
	def _registerPanel(self) -> None:
		try:
			NVDASettingsDialog.categoryClasses.remove(SubtitleOcrPanel)
		except ValueError:
			pass
		NVDASettingsDialog.categoryClasses.append(SubtitleOcrPanel)

	def _unregisterPanel(self) -> None:
		try:
			NVDASettingsDialog.categoryClasses.remove(SubtitleOcrPanel)
		except ValueError:
			pass

	# -- schemes -----------------------------------------------------------
	def _applyLegacyModelSettings(self) -> None:
		"""Carry a pre-0.8.0 per-scheme model over to the global setting.

		Versions before 0.8.0 stored the engine and the model inside every
		scheme.  The model is global now, so the model of the scheme that was
		active migrates first and the user keeps recognising with the same
		model without touching the settings.
		"""
		legacy = getattr(self.store, "legacyModel", None)
		if legacy and modelPacks.isValidPack(legacy):
			cfg.setValue("modelPack", legacy)
		customDir = getattr(self.store, "legacyCustomDir", "") or ""
		if customDir and not (cfg.get("customModelDir", "") or ""):
			cfg.setValue("customModelDir", customDir)
		if not modelPacks.isValidPack(str(cfg.get("modelPack", modelPacks.DEFAULT_PACK) or "")):
			cfg.setValue("modelPack", modelPacks.DEFAULT_PACK)

	def _syncSchemeSettings(self) -> None:
		cfg.setValue("activeSchemeId", self.store.activeId)

	def _saveSchemes(self, immediate: bool = False) -> None:
		"""Persist the scheme store, coalescing the rapid writes of the editor."""
		self._syncSchemeSettings()
		if immediate:
			if self._schemeSaveCall is not None:
				try:
					self._schemeSaveCall.Stop()
				except Exception:  # noqa: BLE001
					pass
				self._schemeSaveCall = None
			self._checkSaveResult(self.store.save())
			return
		if self._schemeSaveCall is not None:
			try:
				self._schemeSaveCall.Stop()
			except Exception:  # noqa: BLE001
				pass
		self._schemeSaveCall = wx.CallLater(400, self._saveSchemesNow)

	def _saveSchemesNow(self) -> None:
		self._schemeSaveCall = None
		self._checkSaveResult(self.store.save())

	def _checkSaveResult(self, saved: bool) -> None:
		"""Warn once when the scheme file cannot be written."""
		if saved:
			self._saveFailureAnnounced = False
			return
		if self._saveFailureAnnounced:
			return
		self._saveFailureAnnounced = True
		log.warning("subtitleOCR: could not save the scheme file")
		try:
			self.speaker.announce(_("无法保存识别方案，请检查配置目录是否可写"))
		except Exception:  # noqa: BLE001
			pass

	def afterSchemesChanged(self) -> None:
		"""Called by the scheme dialog after any change."""
		if self.editor is not None and self.editor.active:
			# The dialog may have edited, renamed or deleted the scheme that the
			# editor is working on; keep the editor's edits and close it before
			# the store changes underneath it.
			self._closeEditor(True)
		self._checkSaveResult(self.store.save())
		self._syncSchemeSettings()
		self._applyToTracker()

	def _applyToTracker(self) -> None:
		"""Push the current scheme and global settings to the running session.

		A model or GPU change makes the tracker restart its recogniser.  If the
		new choice cannot start (for example "GPU on" on a machine without
		DirectML), the session is cleaned up instead of pretending to run.
		"""
		scheme = self.store.active() or {}
		if self.tracker.isRunning:
			restarted = self.tracker.applyScheme(scheme)
			if restarted and not self.tracker.isRunning:
				if self.tracker.workerAlive:
					# The old worker has not finished yet; retry instead of
					# silently stopping a session the user just configured.
					self._resumeRecognition(0)
				else:
					self._stopSession(announce=False)
		if self.editor is not None and self.editor.active:
			self.editor.refreshFromScheme(scheme)

	def afterSettingsChanged(self) -> None:
		"""Apply the global settings panel to the active scheme and the loop.

		The panel edits global preferences, but the region and the
		de-duplication tuning live in a scheme.  Copying the same values into
		the active scheme keeps both views in sync and lets the running tracker
		pick them up without a restart.  The model and the GPU preference are
		global; the tracker reads them itself and restarts the recogniser when
		they changed, so a change in the dialog really takes effect.
		"""
		scheme = self.store.active()
		if scheme is not None:
			scheme["refreshIntervalMs"] = cfg.intValue("refreshIntervalMs", 300, 150, 3000)
			scheme["changeThresholdPct"] = cfg.intValue("changeThresholdPct", 30, 0, 100)
			scheme["stableFrames"] = cfg.intValue("stableFrames", 2, 1, 5)
			scheme["minChars"] = cfg.intValue("minChars", 2, 0, 20)
			scheme["detLimitSide"] = cfg.intValue("detLimitSide", 960, 480, 1600)
			mode = cfg.get("interruptMode", cfg.INTERRUPT_REPLACE)
			if mode in cfg.INTERRUPT_MODES:
				scheme["interruptMode"] = mode
			self._saveSchemes(immediate=True)
		self._applyToTracker()

	def _beginTemporary(self, scheme: dict | None) -> dict | None:
		"""Return the temporary scheme that must receive edits to ``scheme``.

		The permanent scheme is copied on first use; subsequent edits keep using
		the same temporary scheme.
		"""
		if scheme is None:
			return None
		if scheme.get("temporary"):
			return scheme
		temporary = self.store.beginTemporary(scheme)
		if temporary is not None:
			self._syncSchemeSettings()
			self._checkSaveResult(self.store.save())
		return temporary

	def _cycleSchemeForEditor(self, delta: int) -> dict | None:
		scheme = self.store.cycle(delta)
		if scheme is None:
			return None
		self._saveSchemes(immediate=True)
		return scheme

	def previewScheme(self, scheme: dict | None, durationMs: int = 1600) -> None:
		"""Briefly show a scheme's region (used by the scheme manager)."""
		if scheme is None:
			return
		if self.editor is not None and self.editor.active:
			return
		if self._sessionActive:
			hwnd = self._sessionHwnd
		elif capture.isWindowValid(self._lastTargetHwnd):
			hwnd = self._lastTargetHwnd
		else:
			hwnd = self._targetWindow()
		if not hwnd:
			return
		basis = capture.basisRect(scheme, hwnd)
		rect = geometry.fractionsToPixels(scheme.get("region"), basis) if basis else None
		if rect is None:
			return
		if self._regionPreviewCall is not None:
			try:
				self._regionPreviewCall.Stop()
			except Exception:  # noqa: BLE001
				pass
		self.overlay.show(rect)

		def hide() -> None:
			self._regionPreviewCall = None
			if not (self.editor is not None and self.editor.active):
				self.overlay.hide()

		self._regionPreviewCall = wx.CallLater(durationMs, hide)

	# -- window / session helpers -----------------------------------------
	def _targetWindow(self) -> int:
		hwnd = trackerModule.Tracker.resolveWindow()
		if not hwnd:
			return 0
		if capture.isOwnWindow(hwnd):
			# The NVDA settings window or one of our own dialogs is focused;
			# silently treating it as the video would make every preset wrong.
			return 0
		return hwnd

	def _requireSession(self) -> dict | None:
		"""Return the active scheme, or announce that recognition is not on."""
		if not self._sessionActive or not capture.isWindowValid(self._sessionHwnd):
			self.speaker.announce(_("请先打开字幕识别模式"))
			return None
		return self.store.active()

	def _closePickWindow(self) -> None:
		window, self.pickWindow = self.pickWindow, None
		if window is not None:
			try:
				window.closeSilently()
			except Exception:  # noqa: BLE001
				log.debug("subtitleOCR: closing the result window failed", exc_info=True)

	def _asyncEngineBusy(self) -> bool:
		"""Whether an asynchronous OCR engine may still be alive.

		The whole-window picker and the region editor preview create their own
		ONNX sessions off the main thread.  Starting the tracker, a picker or
		another editor while one of them is still preparing or recognising has
		crashed the bundled runtime, so every start path asks this first.
		"""
		editor = self._lastEditor
		if editor is not None and not editor.previewAlive:
			# The retired editor is quiet now; drop the reference so it (and a
			# stale engine) cannot be kept alive by the check itself.
			self._lastEditor = None
			editor = None
		return bool(self._pickerBusy or (editor is not None and editor.previewAlive))

	def _closeRewardWindow(self) -> None:
		"""Close the donation window if it is open (never raises)."""
		try:
			from .ui import reward

			reward.closeRewardWindow()
		except Exception:  # noqa: BLE001
			log.debug("subtitleOCR: closing the donation window failed", exc_info=True)

	def _cancelPick(self) -> None:
		"""Invalidate a running whole-window OCR and close its result window."""
		self._pickGeneration += 1
		self._closePickWindow()

	def _closeEditor(self, save: bool) -> None:
		editor, self.editor = self.editor, None
		if editor is None:
			return
		try:
			editor.finish(save)
		except Exception:  # noqa: BLE001
			log.exception("subtitleOCR: closing the region editor failed")

	def _onEditorFinished(self, save: bool, editor=None) -> None:
		self.editor = None
		self._lastEditor = editor
		if not save:
			self._restoreEditorState()
		self._saveSchemes(immediate=True)
		if self._sessionActive and not self._suppressAutoResume:
			# An asynchronous engine (region preview or whole-window picker)
			# may still be inside prepare()/recognize(); starting the tracker
			# then would run two ONNX sessions at once, which has crashed the
			# bundled runtime before.  Wait for the preview thread and retry.
			if editor is not None and editor.previewAlive:
				self._scheduleEditorResume(0)
				return
			self._resumeRecognition()
		else:
			self.overlay.hide()

	def _restoreEditorState(self) -> None:
		"""Undo the edits of a cancelled editor session."""
		startId = self._editorStartId
		snapshot = self._editorSnapshot
		current = self.store.active()
		temporary = self.store.temporary()
		if self._editorStartHadTemp and snapshot is not None:
			# The session started on a temporary scheme.  If switching modes and
			# editing replaced it with another temporary scheme, put the original
			# one back instead of silently losing it.
			if temporary is not None and temporary["id"] != startId:
				self.store.schemes.remove(temporary)
				temporary = None
			if self.store.get(startId) is None:
				restored = copy.deepcopy(snapshot)
				baseId = str(restored.get("baseId") or "")
				index = self.store.indexOf(baseId)
				self.store.schemes.insert(index + 1 if index >= 0 else len(self.store.schemes), restored)
			current = self.store.active()
		elif not self._editorStartHadTemp:
			if temporary is not None and temporary["id"] != startId:
				# The temporary scheme was created by this editing session.
				self.store.removeTemporary()
				current = self.store.active()
		if snapshot is not None and current is not None and current["id"] == startId:
			current.clear()
			current.update(copy.deepcopy(snapshot))
		if startId and self.store.get(startId) is not None:
			self.store.setActive(startId)
		self._saveSchemes(immediate=True)

	def _scheduleEditorResume(self, attempt: int) -> None:
		"""Wait for a finished editor's preview threads, then resume."""
		if self._terminated:
			return
		if attempt >= 12:
			# Keep ``_lastEditor``: _asyncEngineBusy() must keep refusing new
			# engines until the stuck preview thread really exits.  Dropping the
			# reference here would let an immediate restart create a second
			# ONNX session next to the still-preparing one.
			self._abandonSession()
			self.speaker.announce(
				_("预览引擎仍在停止，请稍候再试；如果长时间无响应，请重启 NVDA"),
			)
			return
		wx.CallLater(300, self._checkEditorResume, attempt)

	def _checkEditorResume(self, attempt: int) -> None:
		if self._terminated or not self._sessionActive or self._suppressAutoResume:
			return
		if self.tracker.isRunning:
			# A picker/other path already resumed recognition.
			return
		if self.editor is not None and self.editor.active:
			# The user reopened the editor while we were waiting; its own finish
			# path will resume recognition later.
			return
		if self._pickerBusy or self.pickWindow is not None:
			# A whole-window OCR started (or its result window is open) while we
			# were waiting; resume only after it finished.  This does not consume
			# the retry budget because it is not a stuck preview engine.
			wx.CallLater(300, self._checkEditorResume, attempt)
			return
		editor = self._lastEditor
		if editor is not None and editor.previewAlive:
			self._scheduleEditorResume(attempt + 1)
			return
		self._lastEditor = None
		self._resumeRecognition()

	def _abandonSession(self) -> None:
		"""Drop session state without another blocking tracker.stop().

		Used when the tracker worker refused to finish inside the stop timeout:
		the worker owns its engine and will close it when it exits, so calling
		stop() again here would only block NVDA's main thread a second time.
		"""
		self._sessionActive = False
		self._sessionHwnd = 0
		self._pickGeneration += 1
		self.overlay.hide()
		self.curtainGuard.restore()

	def _resumeRecognition(self, attempt: int = 0, workerAttempt: int = 0) -> None:
		"""Restart the tracker after an editor/result window closed."""
		if self._terminated:
			return
		if not self._sessionActive or self._suppressAutoResume:
			return
		if self.tracker.isRunning:
			return
		if self._asyncEngineBusy():
			# A picker or a retired preview engine is still alive; wait instead
			# of starting a second ONNX session next to it.
			if attempt < 60 and not self._terminated:
				wx.CallLater(300, self._resumeRecognition, attempt + 1, workerAttempt)
			else:
				self._abandonSession()
				self.speaker.announce(_("正在停止上一次识别，请稍候再试"))
			return
		hwnd = self._sessionHwnd
		scheme = self.store.active()
		if scheme is None or not capture.isWindowValid(hwnd):
			self._stopSession()
			return
		capture.activateWindow(hwnd)
		if self.tracker.start(scheme, hwnd=hwnd):
			return
		if self.tracker.workerAlive:
			# A previous worker is still inside a native call.  Retry instead
			# of silently ending the session; start() already explained it.
			if workerAttempt < 3:
				wx.CallLater(350, self._resumeRecognition, attempt, workerAttempt + 1)
			else:
				self._abandonSession()
				self.speaker.announce(_("正在停止上一次识别，请稍候再试"))
			return
		self._stopSession(announce=False)

	def _stopSession(self, announce: bool = True) -> None:
		# A full-screen donation window steals the keyboard and would keep the
		# focus after the overlay is hidden; close it when recognition stops.
		self._closeRewardWindow()
		if not self._sessionActive and not self.tracker.isRunning and self.editor is None and self.pickWindow is None:
			wasSuspended = self.curtainGuard.suspended or self.magnifierGuard.suspended
			self.curtainGuard.restore()
			self.magnifierGuard.restore()
			if announce:
				if wasSuspended and (self.curtainGuard.restoreFailed or self.magnifierGuard.restoreFailed):
					self.speaker.announce(_("屏幕幕帘或放大镜未能自动恢复，请手动开启"))
				self.speaker.announce(_("字幕识别已停止"))
			return
		sessionHwnd = self._sessionHwnd
		self._sessionActive = False
		self._sessionHwnd = 0
		self._pickGeneration += 1
		self._closePickWindow()
		self._suppressAutoResume = True
		try:
			self._closeEditor(False)
		finally:
			self._suppressAutoResume = False
		restoreFailed = False
		try:
			self.tracker.stop(announce=False)
		finally:
			# The overlay and the temporarily disabled screen curtain /
			# magnifier must be restored even when stopping the worker raises;
			# otherwise a blind user is left with a black screen and no way to
			# turn the curtain back on from this add-on.
			try:
				self.overlay.hide()
			except Exception:  # noqa: BLE001
				log.debug("subtitleOCR: hiding the highlight failed", exc_info=True)
			self.curtainGuard.restore()
			self.magnifierGuard.restore()
			restoreFailed = self.curtainGuard.restoreFailed or self.magnifierGuard.restoreFailed
		if (
			sessionHwnd
			and capture.isWindowValid(sessionHwnd)
			and capture.isOwnWindow(capture.getForegroundWindow())
		):
			# One of our windows had the keyboard; give it back to the video.
			capture.activateWindow(sessionHwnd)
		if announce:
			if restoreFailed:
				self.speaker.announce(_("屏幕幕帘或放大镜未能自动恢复，请手动开启"))
			self.speaker.announce(_("字幕识别已停止"))

	def _onTrackerFinished(self) -> None:
		"""Handle a recognition loop that stopped by itself.

		The tracker already announced the reason (closed window, memory limit,
		repeated failures).  This callback only makes sure the session state and
		the temporarily disabled Screen Curtain are cleaned up, even if the user
		never presses the stop command afterwards.
		"""
		if self.tracker.isRunning:
			# A newer session started before this callback was delivered.
			return
		if self._terminated:
			return
		if not self._sessionActive:
			self.curtainGuard.restore()
			self.magnifierGuard.restore()
			return
		self._sessionActive = False
		self._sessionHwnd = 0
		self._cancelPick()
		self.overlay.hide()
		self.curtainGuard.restore()
		self.magnifierGuard.restore()

	# -- recognition -------------------------------------------------------
	@script(
		# Translators: Description of the command that starts or stops recognition.
		description=_("开始或停止字幕识别"),
		gestures=["kb:NVDA+windows+numpadDivide"],
	)
	def script_toggleRecognition(self, gesture):
		if self._sessionActive:
			self._stopSession()
			return
		self._closeRewardWindow()
		if self._pickerBusy:
			self.speaker.announce(_("正在识别整个窗口，请稍候"))
			return
		if self._asyncEngineBusy():
			self.speaker.announce(_("正在停止上一次识别，请稍候再试"))
			return
		hwnd = self._targetWindow()
		if not hwnd:
			self.speaker.announce(_("请先切换到要识别的视频窗口"))
			return
		scheme = self.store.active()
		if scheme is None:
			self.speaker.announce(_("没有可用的识别方案"))
			return
		self._sessionHwnd = hwnd
		self._lastTargetHwnd = hwnd
		self._sessionActive = True
		self.overlay.hide()
		curtainSuspended = False
		if bool(cfg.get("disableScreenCurtain", True)):
			curtainSuspended = self.curtainGuard.suspend()
		magnifierSuspended = False
		if bool(cfg.get("disableMagnifier", True)):
			# The magnifier repaints the screen, so a capture would show the
			# zoomed desktop instead of the video.  Suspend it after the
			# curtain: NVDA will not start the magnifier while the curtain is
			# active, so the curtain has to go first.
			magnifierSuspended = self.magnifierGuard.suspend()
		if not self.tracker.start(scheme, hwnd=hwnd):
			self._sessionActive = False
			self._sessionHwnd = 0
			self.curtainGuard.restore()
			self.magnifierGuard.restore()
			return
		# The tracker announces "字幕识别已开始…当前模型：…" itself once the
		# model is loaded; repeating it here made the start sound twice.
		if curtainSuspended:
			self.speaker.announce(
				# Translators: Announced when the screen curtain was switched off for recognition.
				_("已临时关闭屏幕幕帘，停止识别后自动恢复"),
			)
		if magnifierSuspended:
			self.speaker.announce(
				# Translators: Announced when the magnifier was switched off for recognition.
				_("已临时关闭放大镜，停止识别后自动恢复"),
			)

	@script(
		# Translators: Description of the command that switches the recognition model.
		description=_("切换识别模型"),
		gestures=["kb:NVDA+windows+numpadPlus"],
	)
	def script_nextModel(self, gesture):
		current = engines.currentModelId()
		target = engines.nextModel(current)
		if target == current:
			usable, _reason = engines.modelAvailability(current)
			if usable:
				# Only one model is usable; its name alone is the whole message.
				self.speaker.announce(modelPacks.label(current))
			else:
				self.speaker.announce(_("没有其他可用的模型"))
			return
		cfg.setValue("modelPack", target)
		self._applyToTracker()
		self.speaker.announce(modelPacks.label(target))

	@script(
		# Translators: Description of the command that opens the add-on settings.
		description=_("打开字幕识别设置"),
		gestures=["kb:NVDA+shift+windows+numpadMinus"],
	)
	def script_openSettings(self, gesture):
		self._openSettings()

	def _openSettings(self) -> None:
		"""Open NVDA's settings dialog on the subtitle OCR category.

		NVDA's ``MainFrame.popupSettingsDialog`` performs the popup bookkeeping
		and the single-instance handling, so it is preferred; the dialog is
		built directly only if that helper is unavailable.
		"""
		mainFrame = getattr(gui, "mainFrame", None)

		def tryPopup(popup, args) -> bool:
			try:
				popup(NVDASettingsDialog, *args)
				return True
			except TypeError:
				return False  # this NVDA does not accept an initial category
			except Exception:  # noqa: BLE001
				log.debug("subtitleOCR: NVDA could not open the settings dialog", exc_info=True)
				return False

		if mainFrame is not None:
			for name in ("popupSettingsDialog", "_popupSettingsDialog"):
				popup = getattr(mainFrame, name, None)
				if callable(popup) and (tryPopup(popup, (SubtitleOcrPanel,)) or tryPopup(popup, ())):
					return

		def build(args) -> bool:
			mainFrame.prePopup()
			try:
				NVDASettingsDialog(mainFrame, *args).Show()
				return True
			except TypeError:
				return False
			except Exception:  # noqa: BLE001
				log.debug("subtitleOCR: could not build the settings dialog", exc_info=True)
				return False
			finally:
				mainFrame.postPopup()

		if mainFrame is not None and (build((SubtitleOcrPanel,)) or build(())):
			return
		log.warning("subtitleOCR: opening the settings dialog failed")
		self.speaker.announce(_("无法打开设置窗口，请从 NVDA 菜单的“设置”中打开"))

	@script(
		# Translators: Description of the command that opens the scheme manager.
		description=_("打开识别方案管理对话框"),
		gestures=["kb:NVDA+windows+numpadMinus"],
	)
	def script_schemeDialog(self, gesture):
		self._openSchemeManager()

	def _openSchemeManager(self) -> None:
		if self.editor is not None and self.editor.active:
			# Do not leave two of our windows fighting for the keyboard.
			self._closeEditor(True)
		from .ui.schemeDialog import openSchemeManager

		openSchemeManager(self)

	# -- region editing ----------------------------------------------------
	@script(
		# Translators: Description of the command that toggles region editing.
		description=_("进入或退出识别区域编辑模式"),
		gestures=["kb:NVDA+windows+numpadMultiply"],
	)
	def script_editRegion(self, gesture):
		if self.editor is not None and self.editor.active:
			self._closeEditor(True)
			return
		scheme = self._requireSession()
		if scheme is None:
			return
		self._startEditor(scheme)

	def _startEditor(self, scheme: dict) -> None:
		if self._asyncEngineBusy():
			# A whole-window OCR or a retired preview engine may still be
			# preparing/recognising; the editor preview must not start next to it.
			self.speaker.announce(_("正在停止上一次识别，请稍候再试"))
			return
		self._cancelPick()
		if self.editor is not None:
			self._suppressAutoResume = True
			try:
				self._closeEditor(False)
			finally:
				self._suppressAutoResume = False
		if self._asyncEngineBusy():
			# The finished editor's preview engine did not stop in time.
			self._scheduleEditorResume(0)
			self.speaker.announce(_("正在停止上一次识别，请稍候再试"))
			return
		if scheme is None:
			scheme = self.store.active()
		if scheme is None:
			self.speaker.announce(_("没有可用的识别方案"))
			return
		hwnd = self._sessionHwnd
		if not capture.isWindowValid(hwnd):
			self._stopSession()
			return
		if capture.basisRect(scheme, hwnd) is None:
			self.speaker.announce(_("无法获取窗口位置，请确认视频窗口没有最小化"))
			return
		self._editorStartId = scheme["id"]
		self._editorSnapshot = copy.deepcopy(scheme)
		self._editorStartHadTemp = bool(scheme.get("temporary"))
		self.tracker.stop(announce=False)
		if self.tracker.workerAlive:
			# The editor preview would prepare a second engine while the tracker
			# worker is still finishing a frame; wait for the next attempt.
			self._abandonSession()
			self.speaker.announce(_("正在停止上一次识别，请稍候再试"))
			return
		self.overlay.hide()
		self.editor = editorModule.RegionEditor(
			scheme,
			self.overlay,
			hwnd,
			self.speaker,
			ensureTemporary=self._beginTemporary,
			cycleScheme=self._cycleSchemeForEditor,
			saveScheme=self._saveSchemes,
			onFinished=self._onEditorFinished,
		)
		if not self.editor.start():
			self.editor = None
			self.speaker.announce(_("无法进入区域编辑，请先切换到视频窗口"))
			self._resumeRecognition()

	@script(
		# Translators: Description of the command that saves the edited region.
		description=_("区域编辑：保存并退出"),
		gestures=["kb:NVDA+windows+numpadEnter"],
	)
	def script_editorSave(self, gesture):
		if self.editor is None or not self.editor.active:
			return
		self._closeEditor(True)

	@script(
		# Translators: Description of the command that cancels region editing.
		description=_("区域编辑：取消并退出"),
		# The numpad decimal point reports as "delete" with NumLock off and as
		# "decimal" with NumLock on; bind both so the command never depends on
		# the NumLock state.
		gestures=["kb:NVDA+windows+numpadDelete", "kb:NVDA+windows+numpadDecimal"],
	)
	def script_editorCancel(self, gesture):
		if self.editor is None or not self.editor.active:
			return
		self._closeEditor(False)

	# -- whole-window picking ----------------------------------------------
	@script(
		# Translators: Description of the command that picks a subtitle region from a whole-window OCR.
		description=_("整窗识别并选择字幕区域"),
		gestures=["kb:NVDA+shift+windows+numpadMultiply"],
	)
	def script_pickRegion(self, gesture):
		scheme = self._requireSession()
		if scheme is None:
			return
		if self._asyncEngineBusy():
			self.speaker.announce(_("正在停止上一次识别，请稍候再试"))
			return
		self._closePickWindow()
		if self.editor is not None and self.editor.active:
			self._closeEditor(False)
		if self._asyncEngineBusy():
			# The closed editor's preview engine is still winding down; wait for
			# it before starting the picker engine (two ONNX sessions at once
			# would crash the bundled runtime).
			self._scheduleEditorResume(0)
			self.speaker.announce(_("正在停止上一次识别，请稍候再试"))
			return
		scheme = self.store.active() or scheme
		hwnd = self._sessionHwnd
		if not capture.isWindowValid(hwnd):
			self._stopSession()
			return
		basis = capture.basisRect(scheme, hwnd)
		if basis is None:
			self.speaker.announce(_("无法获取窗口位置，请确认视频窗口没有最小化"))
			return
		engine = engines.createEngine(scheme)
		try:
			engine.setCaptureSize(basis.width, basis.height)
		except Exception:  # noqa: BLE001 - the hint is an optimisation only
			pass
		usable, reason = engine.isAvailable()
		if not usable:
			engine.close()
			self.speaker.announce(
				_("无法识别窗口：{reason}").format(reason=reason or _("识别模型不可用")),
			)
			return
		self.tracker.stop(announce=False)
		if self.tracker.workerAlive:
			# The tracker worker is still inside a native call.  Starting the
			# picker's engine now would run two recognisers at once, which has
			# crashed the bundled runtime; give the worker time instead.
			engine.close()
			self._pickerBusy = False
			self.overlay.hide()
			self._abandonSession()
			self.speaker.announce(_("正在停止上一次识别，请稍候再试"))
			return
		self._pickerBusy = True
		self._pickGeneration += 1
		generation = self._pickGeneration
		schemeCopy = dict(scheme)
		self.overlay.show(basis)
		self.speaker.announce(_("正在识别整个窗口，请稍候"))

		def work() -> None:
			ocrResult = None
			imageInfo = None
			error = None
			try:
				engine.prepare()
				captured = capture.captureRegion(basis, preferWgc=bool(cfg.get("preferWgc", False)))
				imageInfo = captured.imageInfo
				if captured.blank:
					error = _("无法捕获窗口画面，可能受保护内容或开启了屏幕幕帘")
				else:
					ocrResult = engine.recognize(captured.pixels, imageInfo)
			except Exception as exception:  # noqa: BLE001
				log.exception("subtitleOCR: whole-window OCR failed")
				error = str(exception)
			finally:
				try:
					engine.close()
				except Exception:  # noqa: BLE001
					pass
			wx.CallAfter(self._onPickerReady, generation, schemeCopy, basis, ocrResult, imageInfo, error)

		threading.Thread(target=work, name="subtitleOCR-picker", daemon=True).start()

	def _onPickerReady(self, generation, scheme, basis, ocrResult, imageInfo, error) -> None:
		# The picker worker has finished and closed its engine.  Clear the busy
		# flag even when this run was cancelled, otherwise the session could
		# never start again; the flag must stay set until the engine is really
		# gone so two ONNX sessions never run at once.
		self._pickerBusy = False
		if generation != self._pickGeneration or not self._sessionActive:
			return
		self.overlay.hide()
		if error:
			self.speaker.announce(_("整窗识别失败：{error}").format(error=error))
			self._resumeRecognition()
			return
		if ocrResult is None or not ocrResult.lines:
			self.speaker.announce(_("没有识别到文字，可以使用区域编辑手动调整"))
			self._resumeRecognition()
			return
		from .ui.resultBrowser import RegionPickWindow

		try:
			self.pickWindow = RegionPickWindow(
				ocrResult.lines,
				imageInfo,
				basis,
				self.overlay,
				self.speaker,
				onDone=lambda result: self._onPickChoice(generation, result),
			)
		except Exception:  # noqa: BLE001
			log.exception("subtitleOCR: could not open the result window")
			self.speaker.announce(_("无法打开识别结果窗口"))
			self._resumeRecognition()

	def _onPickChoice(self, generation, result) -> None:
		if generation != self._pickGeneration:
			return
		self.pickWindow = None
		if not self._sessionActive:
			self.overlay.hide()
			return
		if result is None:
			self._resumeRecognition()
			return
		base = self.store.active()
		temporary = self._beginTemporary(base)
		if temporary is None:
			self._resumeRecognition()
			return
		temporary["region"] = dict(result.get("region") or temporary.get("region") or {})
		self._saveSchemes(immediate=True)
		if result.get("action") == "edit":
			self._startEditor(temporary)
			return
		self.speaker.announce(
			# Translators: Announced after a recognised line became the temporary region.
			_("已使用第 {index} 行作为临时方案，正在继续识别。可进入区域编辑继续微调。").format(
				index=result.get("index") or 1,
			),
		)
		self._resumeRecognition()
