# -*- coding: utf-8 -*-
# A part of the subtitleOCR add-on for NVDA.
# This file is covered by the GNU General Public License, version 2 or later.

"""The recognition loop.

One worker thread captures the configured region, recognises it, de-duplicates
the result and speaks new subtitles.  The loop is intentionally conservative:
only one recognition runs at a time, identical frames are skipped, the interval
adapts to the measured cost and to long idle periods, and repeated failures stop
the loop instead of flooding the log.
"""

from __future__ import annotations

import re
import threading
import time

import addonHandler
import api
import wx
from logHandler import log

from . import capture
from . import config as cfg
from . import dedup
from . import engines
from . import geometry
from . import modelPacks

addonHandler.initTranslation()

STATE_STOPPED = "stopped"
STATE_STARTING = "starting"
STATE_RUNNING = "running"
STATE_PAUSED = "paused"

MAX_FAILURES = 3
SUCCESS_RESET = 1
IDLE_BACKOFF_AFTER_S = 10
#: How long :meth:`Tracker.stop` lets the worker finish before giving up.
#: Recognition frames are short, so this is a safety net for a stuck native
#: call, not the normal path.
STOP_JOIN_TIMEOUT_S = 3.0
MAX_INTERVAL_MS = 1500
SLOW_FRAME_FACTOR = 2.0
SLOW_FRAMES_BEFORE_DOWNGRADE = 3
MEMORY_CHECK_EVERY = 20


class Tracker:
	def __init__(self, speaker, engineFactory=None, onFinished=None):
		self._speaker = speaker
		self._engineFactory = engineFactory or engines.createEngine
		self._onFinished = onFinished
		self._stopping = False
		self._thread: threading.Thread | None = None
		self._stopEvent = threading.Event()
		self._generation = 0
		self._state = STATE_STOPPED
		self._scheme: dict = {}
		self._engine = None
		self._deduper = dedup.SubtitleDeduper()
		self._hwnd = 0
		self._baseIntervalMs = 300
		self._intervalMs = 300
		self._lastSignature: bytes | None = None
		self._fingerprint = None
		self._lastOcrAt = 0.0
		self._lastOcrText = ""
		self._lastOcrScore = 0.0
		self._ocrHoldMs = 900
		self._lastSpokeAt = 0.0
		self._failures = 0
		self._slowFrames = 0
		self._frames = 0
		self._ocrCount = 0
		self._skipped = 0
		self._speakCount = 0
		self._totalMs = 0.0
		self._lastMs = 0.0
		self._pausedReason = ""
		self._startupBlankPending = True
		self._downgradeAnnounced = False
		self._ignorePattern: re.Pattern | None = None
		self._lastText = ""
		self._pendingSpeech = None
		self._lastFailure = ""
		self._memoryWarningLogged = False
		self._lock = threading.Lock()

	# -- properties --------------------------------------------------------
	@property
	def state(self) -> str:
		return self._state

	@property
	def isRunning(self) -> bool:
		return self._state in (STATE_STARTING, STATE_RUNNING, STATE_PAUSED)

	@property
	def workerAlive(self) -> bool:
		"""Whether a recognition worker thread is still winding down.

		Callers that are about to start another engine (the whole-window picker
		or the region editor preview) use this as a barrier: the bundled
		onnxruntime crashed when two engines prepared at the same time.
		"""
		thread = self._thread
		return thread is not None and thread.is_alive()

	@property
	def scheme(self) -> dict:
		return self._scheme

	@property
	def engine(self):
		return self._engine

	def stats(self) -> dict:
		average = (self._totalMs / self._ocrCount) if self._ocrCount else 0.0
		return {
			"frames": self._frames,
			"ocr": self._ocrCount,
			"skipped": self._skipped,
			"spoken": self._speakCount,
			"lastMs": self._lastMs,
			"averageMs": average,
			"intervalMs": self._intervalMs,
			"state": self._state,
		}

	# -- window resolution -------------------------------------------------
	@staticmethod
	def resolveWindow() -> int:
		hwnd = capture.getForegroundWindow()
		if capture.isWindowValid(hwnd) and not capture.isMinimized(hwnd) and not capture.isOwnWindow(hwnd):
			return hwnd
		try:
			navigator = api.getNavigatorObject()
			candidate = int(getattr(navigator, "windowHandle", 0) or 0)
			if candidate and capture.isWindowValid(candidate) and not capture.isOwnWindow(candidate):
				return candidate
		except Exception:  # noqa: BLE001
			pass
		if capture.isWindowValid(hwnd) and not capture.isOwnWindow(hwnd):
			return hwnd
		return 0

	# -- lifecycle ---------------------------------------------------------
	def _captureHint(self, scheme: dict, hwnd: int) -> tuple[int, int] | None:
		"""Return the pixel size of the region, used to pre-warm the engine."""
		try:
			basis = capture.basisRect(scheme, hwnd)
			if basis is None:
				return None
			rect = geometry.fractionsToPixels(scheme.get("region"), basis)
			if rect is None or rect.width <= 0 or rect.height <= 0:
				return None
			return rect.width, rect.height
		except Exception:  # noqa: BLE001 - a hint must never block starting
			log.debug("subtitleOCR: could not compute the capture size", exc_info=True)
			return None

	def start(self, scheme: dict, hwnd: int | None = None) -> bool:
		if self.isRunning:
			self.stop(announce=False)
		if self.workerAlive:
			# A previous worker is still inside a native call.  Starting a new
			# engine now would leave two engines preparing at once, which has
			# crashed the bundled runtime; refuse and let the caller retry.
			self._speaker.announce(_("正在停止上一次识别，请稍候再试"))
			return False
		target = int(hwnd or 0)
		if not target:
			target = self.resolveWindow()
		if not target or not capture.isWindowValid(target):
			self._speaker.announce(_("找不到目标窗口，请先切换到视频窗口"))
			return False
		engine = self._engineFactory(scheme)
		try:
			hint = self._captureHint(scheme, target)
			if hint is not None:
				engine.setCaptureSize(*hint)
			usable, reason = engine.isAvailable()
		except Exception as error:  # noqa: BLE001
			usable, reason = False, str(error)
		if not usable:
			self._speaker.announce(
				_("无法开始识别：{reason}").format(reason=reason or _("识别模型不可用")),
			)
			try:
				engine.close()
			except Exception:  # noqa: BLE001
				pass
			return False
		# Every start gets its own generation and stop event.  A worker that is
		# still winding down from an earlier session must never write to the
		# state of the new one (it only closes its own engine and then exits).
		self._generation += 1
		generation = self._generation
		stopEvent = threading.Event()
		self._stopEvent = stopEvent
		self._scheme = dict(scheme)
		self._engine = engine
		self._engineSignature = self._signature(self._scheme)
		self._hwnd = target
		self._configureScheme(scheme)
		self._stopping = False
		self._resetCounters()
		self._state = STATE_STARTING
		self._thread = threading.Thread(
			target=self._run,
			args=(engine, stopEvent, generation),
			name="subtitleOCR-tracker",
			daemon=True,
		)
		self._thread.start()
		return True

	def stop(self, announce: bool = True, reason: str | None = None) -> None:
		if self._state == STATE_STOPPED and self._thread is None:
			if announce and reason:
				self._speaker.announce(reason)
			return
		self._stopping = True
		self._stopEvent.set()
		self._cancelSpeech()
		engine = self._engine
		if engine is not None:
			try:
				engine.cancel()
			except Exception:  # noqa: BLE001
				pass
		thread = self._thread
		threaded = thread is not None and thread is not threading.current_thread()
		if threaded:
			thread.join(timeout=STOP_JOIN_TIMEOUT_S)
			if thread.is_alive():
				# The worker is stuck inside a native call.  Do NOT close its
				# engine from this thread: destroying an ONNX session while
				# ``run`` is in progress can crash the bundled runtime.  The
				# worker owns the engine and closes it when it finally returns;
				# the generation guard keeps it away from a newer session.
				log.warning("subtitleOCR: recognition thread did not stop in time")
				self._state = STATE_STOPPED
				self._pausedReason = ""
				if announce:
					self._speaker.announce(reason or _("字幕识别已停止"))
				return
		self._thread = None
		self._engine = None
		self._state = STATE_STOPPED
		self._pausedReason = ""
		if announce:
			self._speaker.announce(reason or _("字幕识别已停止"))

	def toggle(self, schemeProvider) -> None:
		if self.isRunning:
			self.stop()
			return
		scheme = schemeProvider() if callable(schemeProvider) else schemeProvider
		if not scheme:
			self._speaker.announce(_("没有可用的识别方案"))
			return
		self.start(scheme)

	# -- scheme updates ----------------------------------------------------
	def _configureScheme(self, scheme: dict) -> None:
		self._baseIntervalMs = max(150, min(3000, int(scheme.get("refreshIntervalMs") or cfg.get("refreshIntervalMs", 300))))
		self._intervalMs = self._baseIntervalMs
		# De-duplication and speech can be tuned per scheme (scheme editor) or
		# globally (settings panel, which writes the active scheme too).  The
		# global configuration is the fallback for older scheme files.
		self._deduper = dedup.SubtitleDeduper(
			changeThresholdPct=int(scheme.get("changeThresholdPct", cfg.intValue("changeThresholdPct", 30, 0, 100))),
			stableFrames=int(scheme.get("stableFrames", cfg.intValue("stableFrames", 2, 1, 5))),
			minChars=int(scheme.get("minChars", cfg.intValue("minChars", 2, 0, 20))),
			ignorePunctuation=bool(cfg.get("ignorePunctuation", True)),
			ignoreWhitespace=bool(cfg.get("ignoreWhitespace", True)),
			ignoreCase=bool(cfg.get("ignoreCase", True)),
			forceAfterMs=cfg.intValue("forceAfterMs", 600, 0, 5000),
			repeatWindowS=cfg.intValue("repeatWindowS", 8, 1, 60),
		)
		self._ocrHoldMs = cfg.intValue("ocrHoldMs", 600, 0, 5000)
		pattern = str(scheme.get("ignoreRegex") or "").strip()
		self._ignorePattern = None
		if pattern:
			try:
				self._ignorePattern = re.compile(pattern)
			except re.error:
				log.warning(f"subtitleOCR: invalid ignoreRegex {pattern!r}; the filter is disabled")

	def refreshTuning(self) -> None:
		"""Apply settings changed while recognition is running."""
		if not self.isRunning:
			return
		self.applyScheme(self._scheme)

	def _signature(self, scheme: dict) -> tuple:
		"""Return everything that requires a fresh engine when it changes.

		The model, the GPU preference and the runtime tuning are global
		settings; they are read here so that changing them in the settings
		dialog restarts the recognition engine immediately instead of only
		after the next NVDA restart.
		"""
		return (
			modelPacks.getPack(cfg.get("modelPack", modelPacks.DEFAULT_PACK)).id,
			str(cfg.get("customModelDir", "") or ""),
			cfg.gpuMode(),
			int(scheme.get("detLimitSide") or 960),
			bool(cfg.get("lowMemoryMode", False)),
			cfg.intValue("threads", 0, 0, 16),
			str(cfg.get("windowsLanguage", "") or ""),
		)

	def applyScheme(self, scheme: dict) -> bool:
		"""Apply settings changes.  Returns True when a restart was required."""
		if not self.isRunning:
			return False
		restart = self._signature(scheme) != getattr(self, "_engineSignature", None)
		self._scheme = dict(scheme)
		self._configureScheme(scheme)
		if restart:
			target = self._hwnd
			self.stop(announce=False)
			# Keep recognising the same window even if a dialog is in the
			# foreground when the model or the GPU preference changes.
			self.start(scheme, hwnd=target)
		return restart

	def _resetCounters(self) -> None:
		self._lastSignature = None
		self._fingerprint = None
		self._lastOcrAt = 0.0
		self._lastOcrText = ""
		self._lastOcrScore = 0.0
		self._failures = 0
		self._slowFrames = 0
		self._frames = 0
		self._ocrCount = 0
		self._skipped = 0
		self._speakCount = 0
		self._totalMs = 0.0
		self._lastMs = 0.0
		self._pausedReason = ""
		self._startupBlankPending = True
		self._downgradeAnnounced = False
		self._lastSpokeAt = 0.0
		self._lastText = ""
		self._pendingSpeech = None
		self._lastFailure = ""
		self._memoryWarningLogged = False

	# -- worker ------------------------------------------------------------
	def _run(self, engine, stopEvent: threading.Event, generation: int) -> None:
		"""Recognition worker; owns its engine and closes it when it exits."""
		capture.setThreadPriorityBelowNormal()
		try:
			# No "loading" progress message: the model is already chosen and the
			# only thing worth hearing is that recognition is running, together
			# with the model in use.
			engine.prepare()
			if stopEvent.is_set():
				return
			self._state = STATE_RUNNING
			if stopEvent.is_set():
				# stop() may have landed between the assignment and the
				# announcement; do not announce a start after the stop.
				return
			runtime = ""
			describeRuntime = getattr(engine, "runtimeDescription", None)
			if callable(describeRuntime):
				try:
					runtime = describeRuntime()
				except Exception:  # noqa: BLE001 - a status note must not block start
					runtime = ""
			if runtime:
				self._announce(
					_("字幕识别已开始。当前模型：{model}。运行方式：{mode}").format(
						model=engine.describe(),
						mode=runtime,
					),
				)
			else:
				self._announce(
					_("字幕识别已开始。当前模型：{model}").format(model=engine.describe()),
				)
			while not stopEvent.is_set():
				started = time.monotonic()
				try:
					self._tick(engine)
				except _StopRequested as request:
					self._announce(str(request))
					break
				except Exception as error:
					if stopEvent.is_set():
						# Stopping cancels the engine, which makes the in-flight
						# recognition raise; that is expected, not a failure.
						break
					log.exception("subtitleOCR: recognition frame failed")
					self._registerFailure(str(error))
					if self._failures >= MAX_FAILURES:
						break
					continue
				elapsed = time.monotonic() - started
				wait = max(0.02, (self._intervalMs / 1000.0) - elapsed)
				stopEvent.wait(wait)
		except Exception as error:  # noqa: BLE001
			log.exception("subtitleOCR: recognition loop stopped")
			self._announce(_("字幕识别未能开始：{error}").format(error=error))
		finally:
			self._closeEngine(engine)
			if generation == self._generation:
				self._thread = None
				self._engine = None
				wasStopped = self._state == STATE_STOPPED
				self._state = STATE_STOPPED
				if not wasStopped and not self._stopping:
					# The loop ended by itself (closed window, memory limit,
					# repeated failures).  Let the plugin clean up the session,
					# including the temporarily disabled Screen Curtain.
					self._notifyFinished()

	def _tick(self, engine) -> None:
		scheme = self._scheme
		hwnd = self._hwnd
		if not capture.isWindowValid(hwnd):
			raise _StopRequested(_("目标窗口已关闭，字幕识别已停止"))
		if capture.isMinimized(hwnd):
			self._setPaused(_("目标窗口已最小化"))
			return
		if bool(cfg.get("pauseWhenBackground", True)):
			foreground = capture.rootWindow(capture.getForegroundWindow())
			if foreground and foreground != capture.rootWindow(hwnd):
				self._setPaused(_("目标窗口不在前台，已暂停"))
				return
		self._setPaused("")
		basis = capture.basisRect(scheme, hwnd)
		if basis is None:
			return
		rect = geometry.fractionsToPixels(scheme.get("region"), basis)
		if rect is None:
			return
		self._frames += 1
		if self._frames % MEMORY_CHECK_EVERY == 0:
			self._checkMemory()
		result = capture.captureRegion(rect, preferWgc=bool(cfg.get("preferWgc", False)))
		if result.blank:
			# A black frame is normal between scenes, so the warning is only
			# meaningful once, right after recognition starts.  Repeating it on
			# every dark frame was noisy and interruption-heavy.
			if self._startupBlankPending:
				self._startupBlankPending = False
				self._announce(_("无法捕获画面，可能受保护内容或开启了屏幕幕帘"))
			return
		self._startupBlankPending = False
		now = time.monotonic()
		fingerprint = getattr(result, "fingerprint", None)
		visualChanged = True
		if fingerprint is not None and self._fingerprint is not None:
			visualChanged = not fingerprint.isSameSubtitle(self._fingerprint)
		if fingerprint is not None:
			self._fingerprint = fingerprint
		if self._lastSignature is not None and result.signature == self._lastSignature:
			self._skipped += 1
			self._advanceStableSubtitle()
			self._maybeIdleBackoff()
			return
		self._lastSignature = result.signature
		# While the subtitle itself is visibly unchanged, skip the OCR pass for
		# a short while.  OCR sees the same glyphs anyway, and the video behind
		# the subtitle is what used to trigger a full recognition every frame.
		if (
			not visualChanged
			and self._lastOcrText
			and self._ocrHoldMs > 0
			and self._lastOcrAt
			and (now - self._lastOcrAt) * 1000.0 < self._ocrHoldMs
		):
			self._skipped += 1
			self._advanceStableSubtitle()
			self._maybeIdleBackoff()
			return
		ocrResult = engine.recognize(result.pixels, result.imageInfo)
		self._ocrCount += 1
		self._lastMs = ocrResult.durationMs or result.durationMs
		self._totalMs += self._lastMs
		self._failures = 0
		for note in ocrResult.notes:
			log.debug(f"subtitleOCR: {note}")
		self._adaptToCost(self._lastMs)
		text = ocrResult.joinText("space")
		if cfg.debugLogEnabled():
			# Opt-in diagnostic log.  It includes the recognised text, which may
			# be private, so it is only written when the user enabled "record
			# recognition details" in the settings and is capped in length.
			log.info(
				"subtitleOCR: OCR %.0f ms, %d line(s), text=%r",
				self._lastMs,
				len(ocrResult.lines),
				text[:200],
			)
		if self._ignorePattern is not None and text and self._ignorePattern.search(text[:1000]):
			text = ""
		self._lastOcrAt = time.monotonic()
		if not text:
			self._lastOcrText = ""
			self._maybeIdleBackoff()
			return
		self._lastOcrText = text
		self._lastOcrScore = ocrResult.confidence()
		decision = self._deduper.evaluate(text, score=self._lastOcrScore, visualChanged=visualChanged)
		if not decision.shouldSpeak:
			self._maybeIdleBackoff()
			return
		self._speakDecision(decision, scheme)

	def _advanceStableSubtitle(self) -> None:
		"""Feed a frame that is identical to the previous one to the deduper.

		An unchanged screenshot is positive evidence that the subtitle is
		stable, so the event may mature and be spoken even though OCR is
		skipped.  Without this, ``stableFrames = 2`` would never be reached on a
		frozen frame and the first subtitle would stay silent.
		"""
		if not self._lastOcrText:
			return
		decision = self._deduper.evaluate(
			self._lastOcrText,
			score=self._lastOcrScore,
			visualChanged=False,
		)
		if decision.shouldSpeak:
			self._speakDecision(decision, self._scheme)

	def _speakDecision(self, decision, scheme: dict) -> None:
		self._lastText = decision.text
		self._speakCount += 1
		self._lastSpokeAt = time.monotonic()
		self._intervalMs = self._baseIntervalMs
		self._slowFrames = 0
		self._downgradeAnnounced = False
		# Speech behaviour follows the scheme, with the global setting as the
		# fallback for scheme files created before the two views were synced.
		mode = scheme.get("interruptMode") or cfg.get("interruptMode", cfg.INTERRUPT_REPLACE)
		if mode not in cfg.INTERRUPT_MODES:
			mode = cfg.INTERRUPT_REPLACE
		# Braille output is deliberately disabled in this release: braille
		# displays are not supported yet, so the switch was removed from the
		# interface and the (unchanged) braille path is never taken.
		useBraille = False
		self._queueSpeech(decision.text, mode, useBraille)

	def _queueSpeech(self, text: str, mode: str, useBraille: bool) -> None:
		"""Coalesce rapid speech requests so a burst cannot build a queue.

		Only the newest text survives; the actual call happens on NVDA's main
		thread, where :class:`~.speaker.Speaker` can cancel the previous
		utterance before starting the new one.  ``wx.CallLater``/``wx.Timer``
		must be created on the main thread, so the worker only schedules a
		flush with :func:`wx.CallAfter`.
		"""
		if mode == cfg.INTERRUPT_QUEUE:
			wx.CallAfter(self._speaker.speak, text, mode, useBraille)
			return
		self._pendingSpeech = (text, mode, useBraille)
		wx.CallAfter(self._flushSpeech)

	def _flushSpeech(self) -> None:
		pending, self._pendingSpeech = self._pendingSpeech, None
		if pending is not None:
			self._speaker.speak(*pending)

	def _cancelSpeech(self) -> None:
		self._pendingSpeech = None

	# -- helpers -----------------------------------------------------------
	def _adaptToCost(self, durationMs: float) -> None:
		if durationMs <= self._intervalMs * SLOW_FRAME_FACTOR:
			self._slowFrames = 0
			return
		self._slowFrames += 1
		if self._slowFrames < SLOW_FRAMES_BEFORE_DOWNGRADE:
			return
		self._slowFrames = 0
		old = self._intervalMs
		self._intervalMs = min(MAX_INTERVAL_MS, int(self._intervalMs * 1.5))
		log.debug(f"subtitleOCR: slow OCR ({durationMs:.0f} ms), interval {old} -> {self._intervalMs}")
		if not self._downgradeAnnounced:
			self._downgradeAnnounced = True
			self._announce(_("识别较慢，已自动降低刷新频率"))

	def _maybeIdleBackoff(self) -> None:
		if not self._lastSpokeAt:
			return
		if time.monotonic() - self._lastSpokeAt < IDLE_BACKOFF_AFTER_S:
			return
		target = min(MAX_INTERVAL_MS, int(self._baseIntervalMs * 2))
		if self._intervalMs < target:
			self._intervalMs = target
			log.debug(f"subtitleOCR: idle backoff, interval now {self._intervalMs}")

	def _checkMemory(self) -> None:
		try:
			limit = int(cfg.get("memoryLimitMb", 1200) or 1200)
		except (TypeError, ValueError):
			limit = 1200
		usage = capture.processMemoryMb()
		if not usage:
			# psutil (or the process query) failed.  The guard cannot work, but
			# the reason must be in the log instead of vanishing silently.
			if not getattr(self, "_memoryWarningLogged", False):
				self._memoryWarningLogged = True
				log.warning("subtitleOCR: memory usage is unavailable; the memory limit is inactive")
			return
		if usage > limit:
			raise _StopRequested(
				_("内存占用过高（{usage} MB），已停止字幕识别").format(usage=int(usage)),
			)

	def _registerFailure(self, message: str) -> None:
		self._failures += 1
		self._lastMs = 0.0
		if message:
			self._lastFailure = str(message)[:160]
		if self._failures >= MAX_FAILURES:
			if self._lastFailure:
				self._announce(
					_("连续识别失败（{reason}），已停止字幕识别").format(reason=self._lastFailure),
				)
			else:
				self._announce(_("连续识别失败，已停止字幕识别"))

	def _setPaused(self, reason: str) -> None:
		if reason:
			if self._state != STATE_PAUSED:
				self._state = STATE_PAUSED
				if reason != self._pausedReason:
					self._pausedReason = reason
					self._announce(reason)
			return
		if self._state == STATE_PAUSED:
			self._state = STATE_RUNNING
			self._pausedReason = ""
			self._announce(_("继续识别"))

	def _announce(self, message: str) -> None:
		wx.CallAfter(self._speaker.announce, message)

	def _notifyFinished(self) -> None:
		callback = self._onFinished
		if callback is None:
			return
		try:
			wx.CallAfter(callback)
		except Exception:  # noqa: BLE001 - shutdown in progress
			pass

	@staticmethod
	def _closeEngine(engine) -> None:
		"""Close an engine owned by the caller; never touches the current one."""
		if engine is None:
			return
		try:
			engine.close()
		except Exception:  # noqa: BLE001
			log.debug("subtitleOCR: engine close failed", exc_info=True)


class _StopRequested(Exception):
	"""Raised inside the worker to stop the loop with a spoken reason."""
