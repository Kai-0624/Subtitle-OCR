# -*- coding: utf-8 -*-
# A part of the subtitleOCR add-on for NVDA.
# This file is covered by the GNU General Public License, version 2 or later.

"""OCR through the text recogniser built into Windows 10 and later.

This is one of the choices in the add-on's flat model list; it is not a
separate "engine" the user has to combine with a device setting.  The
window/region is captured by :mod:`capture`; this module only adapts the
pixels to NVDA's ``contentRecog.uwpOcr`` recogniser and converts the words it
returns into :class:`~.base.OcrLine` objects.
"""

from __future__ import annotations

import threading
import time

import addonHandler

from . import base
from .. import config as cfg
from .. import dedup
from .. import modelPacks

addonHandler.initTranslation()

RECOGNITION_TIMEOUT_S = 12.0


class WindowsOcrEngine(base.Engine):
	modelId = modelPacks.WINDOWS_ID

	def __init__(self):
		self._language = ""
		self._recognizer = None
		self._cancel = threading.Event()

	# -- discovery ---------------------------------------------------------
	@staticmethod
	def availableLanguages() -> list[str]:
		try:
			from contentRecog import uwpOcr

			return list(uwpOcr.getLanguages())
		except Exception:  # noqa: BLE001 - reported as unavailable instead
			return []

	@staticmethod
	def defaultLanguage() -> str:
		configured = cfg.get("windowsLanguage", "") or ""
		if configured:
			return configured
		languages = WindowsOcrEngine.availableLanguages()
		if not languages:
			return ""
		try:
			import languageHandler

			primary = languageHandler.getLanguage().split("_")[0].lower()
			for code in languages:
				if code.replace("-", "_").lower().startswith(primary):
					return code
		except Exception:  # noqa: BLE001
			pass
		return languages[0]

	# -- configuration -----------------------------------------------------
	def configure(self, scheme: dict) -> None:
		self._language = cfg.get("windowsLanguage", "") or ""

	def isAvailable(self) -> tuple[bool, str]:
		try:
			from contentRecog import uwpOcr  # noqa: F401
		except Exception:
			return False, _("此版本的 NVDA 不提供 Windows OCR")
		languages = self.availableLanguages()
		if not languages:
			return False, _("系统未安装任何 OCR 语言包")
		return True, ""

	def prepare(self) -> None:
		try:
			from contentRecog import uwpOcr
		except Exception as error:  # noqa: BLE001
			raise base.EngineUnavailable(
				_("此版本的 NVDA 不提供 Windows OCR：{error}").format(error=error),
			) from error
		language = self._language or self.defaultLanguage() or None
		try:
			recognizer = uwpOcr.UwpOcr(language=language)
		except Exception:
			# An installed language may have been removed; fall back to NVDA's choice.
			recognizer = uwpOcr.UwpOcr(language=None)
		# NVDA 2026 initialises the engine in the constructor; older versions
		# exposed an explicit initRecognizer()/uninitRecognizer() pair.
		initializer = getattr(recognizer, "initRecognizer", None)
		if callable(initializer):
			initializer()
		self._recognizer = recognizer
		self._cancel.clear()

	def recognize(self, pixels, imageInfo) -> base.OcrResult:
		if self._recognizer is None:
			raise base.EngineError(_("识别模型尚未准备好"))
		started = time.perf_counter()
		finished = threading.Event()
		holder: dict = {}

		def onResult(result) -> None:
			holder["result"] = result
			finished.set()

		self._recognizer.recognize(pixels, imageInfo, onResult)
		deadline = time.monotonic() + RECOGNITION_TIMEOUT_S
		while not finished.wait(0.05):
			# A stop request must not wait for the full timeout: Windows OCR
			# does not always invoke the callback after cancel().
			if self._cancel.is_set():
				try:
					self._recognizer.cancel()
				except Exception:  # noqa: BLE001
					pass
				raise base.EngineError(_("识别已取消"))
			if time.monotonic() >= deadline:
				try:
					self._recognizer.cancel()
				except Exception:  # noqa: BLE001
					pass
				raise base.EngineError(_("Windows OCR 超时"))
		result = holder.get("result")
		if isinstance(result, BaseException):
			raise base.EngineError(
				_("Windows OCR 识别失败：{error}").format(error=result),
			) from result
		if result is None:
			raise base.EngineError(_("Windows OCR 没有返回结果"))
		lines = self._convertResult(result, imageInfo)
		return base.OcrResult(
			modelId=self.modelId,
			lines=lines,
			durationMs=(time.perf_counter() - started) * 1000.0,
		)

	def cancel(self) -> None:
		self._cancel.set()
		if self._recognizer is not None:
			try:
				self._recognizer.cancel()
			except Exception:  # noqa: BLE001
				pass

	def close(self) -> None:
		recognizer, self._recognizer = self._recognizer, None
		if recognizer is None:
			return
		for method in ("uninitRecognizer", "terminate"):
			callback = getattr(recognizer, method, None)
			if callable(callback):
				try:
					callback()
				except Exception:  # noqa: BLE001
					pass

	# -- conversion --------------------------------------------------------
	@staticmethod
	def _convertResult(result, imageInfo) -> list[base.OcrLine]:
		"""Convert a ``LinesWordsResult`` into plain lines.

		NVDA's ``LinesWordsResult`` exposes the raw lines/words structure as
		``data`` (word rectangles in recognised-image coordinates).  Older
		versions exposed the nested list as ``lines``, so both layouts are
		accepted.
		"""
		data = getattr(result, "data", None)
		if not isinstance(data, (list, tuple)):
			legacy = getattr(result, "lines", None)
			data = legacy if isinstance(legacy, (list, tuple)) else []
		rawLines = [line for line in data if isinstance(line, (list, tuple))]
		words: list[dict] = []
		for line in rawLines:
			for word in line:
				if isinstance(word, dict) and "text" in word:
					words.append(word)
		if not words:
			return []
		screenSpace = _looksLikeScreenCoordinates(words, imageInfo)
		offsetX = imageInfo.screenLeft if screenSpace else 0
		offsetY = imageInfo.screenTop if screenSpace else 0

		lines: list[base.OcrLine] = []
		for line in rawLines:
			rects: list[tuple[float, float, float, float]] = []
			texts: list[str] = []
			for word in line:
				if not isinstance(word, dict) or "text" not in word:
					continue
				try:
					x = float(word.get("x", 0)) - offsetX
					y = float(word.get("y", 0)) - offsetY
					width = float(word.get("width", 0))
					height = float(word.get("height", 0))
				except (TypeError, ValueError):
					continue
				text = str(word.get("text") or "").strip()
				if not text:
					continue
				texts.append(text)
				rects.append((x, y, width, height))
			if not texts or not rects:
				continue
			left = max(0, int(round(min(rect[0] for rect in rects))))
			top = max(0, int(round(min(rect[1] for rect in rects))))
			right = int(round(max(rect[0] + rect[2] for rect in rects)))
			bottom = int(round(max(rect[1] + rect[3] for rect in rects)))
			lines.append(
				base.OcrLine(
					text=_joinWords(texts),
					left=left,
					top=top,
					width=max(0, right - left),
					height=max(0, bottom - top),
				),
			)
		lines.sort(key=lambda item: (item.top, item.left))
		return lines


def _looksLikeScreenCoordinates(words: list[dict], imageInfo) -> bool:
	"""Tell whether Windows OCR rectangles are relative to the screen.

	NVDA versions differ in whether ``LinesWordsResult`` keeps recognised image
	coordinates or already converts them to screen coordinates.  Both cases are
	handled by checking whether the rectangles can fit in the captured image.
	"""
	maxRight = 0.0
	maxBottom = 0.0
	for word in words:
		try:
			maxRight = max(maxRight, float(word.get("x", 0)) + float(word.get("width", 0)))
			maxBottom = max(maxBottom, float(word.get("y", 0)) + float(word.get("height", 0)))
		except (TypeError, ValueError):
			continue
	tolerance = 2.0
	if imageInfo.screenLeft > 0 and maxRight > imageInfo.recogWidth + tolerance:
		return True
	if imageInfo.screenTop > 0 and maxBottom > imageInfo.recogHeight + tolerance:
		return True
	return False


def _joinWords(words: list[str]) -> str:
	result = words[0]
	for word in words[1:]:
		if dedup.CJK_RE.search(result[-1:]) and dedup.CJK_RE.search(word[:1]):
			result += word
		else:
			result += " " + word
	return result
