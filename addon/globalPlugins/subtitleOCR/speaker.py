# -*- coding: utf-8 -*-
# A part of the subtitleOCR add-on for NVDA.
# This file is covered by the GNU General Public License, version 2 or later.

"""Speech, braille and status announcements."""

from __future__ import annotations

import threading
import time
from collections import deque

import addonHandler
import braille
import speech
import ui

from . import config as cfg

addonHandler.initTranslation()

MAX_HISTORY = 200


def _priority(name: str):
	try:
		from speech.priorities import Spri

		return getattr(Spri, name, None)
	except Exception:  # noqa: BLE001
		pass
	try:
		return getattr(speech.Spri, name, None)
	except Exception:  # noqa: BLE001
		return None


class Speaker:
	"""Speaks recognised subtitles according to the scheme's interrupt mode."""

	def __init__(self):
		self._history: deque[tuple[float, str]] = deque(maxlen=MAX_HISTORY)
		self._lock = threading.Lock()
		self.lastSpokenAt = 0.0

	def speak(self, text: str, mode: str = cfg.INTERRUPT_REPLACE, useBraille: bool = False) -> None:
		text = (text or "").strip()
		if not text:
			return
		with self._lock:
			self._history.append((time.time(), text))
			self.lastSpokenAt = time.time()
		if useBraille:
			try:
				braille.handler.message(text)
			except Exception:  # noqa: BLE001
				pass
		if mode == cfg.INTERRUPT_SILENT:
			return
		if mode == cfg.INTERRUPT_QUEUE:
			priority = _priority("NEXT")
			self._speakWithPriority(text, priority)
			return
		# "Replace" must really replace.  Asking NVDA for Spri.NOW is not enough
		# on its own: a burst of OCR results can already sit in the speech
		# manager, and ui.message announcements may be waiting too.  Cancel
		# first, then queue the new subtitle as the next and only utterance.
		try:
			speech.cancelSpeech()
		except Exception:  # noqa: BLE001 - speech must never break recognition
			pass
		self._speakWithPriority(text, _priority("NOW"))

	def _speakWithPriority(self, text: str, priority) -> None:
		try:
			if priority is None:
				speech.speak([text])
			else:
				speech.speak([text], priority=priority)
		except Exception:  # noqa: BLE001 - speech must never break recognition
			try:
				speech.speak([text])
			except Exception:  # noqa: BLE001
				pass

	def announce(self, text: str) -> None:
		"""Speak a status message (engine loaded, paused, errors)."""
		text = (text or "").strip()
		if not text:
			return
		try:
			ui.message(text)
		except Exception:  # noqa: BLE001
			pass

	def stop(self) -> None:
		try:
			speech.cancelSpeech()
		except Exception:  # noqa: BLE001
			pass

	def history(self, limit: int = 20) -> list[tuple[float, str]]:
		with self._lock:
			return list(self._history)[-limit:]

	def clearHistory(self) -> None:
		with self._lock:
			self._history.clear()
