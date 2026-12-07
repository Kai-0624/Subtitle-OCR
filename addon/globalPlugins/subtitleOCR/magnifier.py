# -*- coding: utf-8 -*-
# A part of the subtitleOCR add-on for NVDA.
# This file is covered by the GNU General Public License, version 2 or later.

"""Temporarily disable NVDA's Magnifier while subtitles are recognised.

The magnifier repaints the screen, so a capture taken while it is running shows
the zoomed desktop instead of the video and OCR reads nothing useful.  This is
the same trade-off as the Screen Curtain: the magnifier is switched off for the
duration of a recognition session and switched back on afterwards, and the
user's saved setting is never changed.

NVDA exposes the magnifier through the private ``_magnifier`` package:
``isActive()`` reports whether it is running, ``stop(persist=False)`` stops it
without writing the preference, and ``start()`` starts it again.  The stop call
is the only one that must not persist; ``start`` is only ever used after this
guard suspended a magnifier that the user had switched on, so it writes back
the value that was already stored.

Every lookup is defensive: the package is private and may change shape, and this
feature must never stop recognition.
"""

from __future__ import annotations

import addonHandler
from logHandler import log

addonHandler.initTranslation()


def _module():
	"""Return NVDA's ``_magnifier`` module, or None when unavailable."""
	try:
		import _magnifier
	except Exception:  # noqa: BLE001 - private module, may not exist
		return None
	for attribute in ("isActive", "stop", "start"):
		if not hasattr(_magnifier, attribute):
			return None
	return _magnifier


class MagnifierGuard:
	"""Remember and restore the magnifier state around a session."""

	def __init__(self) -> None:
		self._suspended = False
		self._restoreFailed = False

	@property
	def suspended(self) -> bool:
		return self._suspended

	@property
	def restoreFailed(self) -> bool:
		"""Whether the last restore attempt could not turn the magnifier back on."""
		return self._restoreFailed

	@property
	def available(self) -> bool:
		return _module() is not None

	def suspend(self) -> bool:
		"""Turn the magnifier off and remember that it must be restored.

		Returns True only when this call actually changed the state.
		"""
		if self._suspended:
			return False
		self._restoreFailed = False
		module = _module()
		if module is None:
			return False
		try:
			if not module.isActive():
				return False
		except Exception:  # noqa: BLE001
			log.debug("subtitleOCR: could not query the magnifier", exc_info=True)
			return False
		try:
			module.stop(persist=False)
		except TypeError:
			# A build whose stop() cannot avoid writing the preference: leaving
			# the magnifier alone is better than silently changing the user's
			# saved setting.
			log.debug("subtitleOCR: magnifier stop() does not support persist=False")
			return False
		except Exception:  # noqa: BLE001 - never break recognition for this
			log.debug("subtitleOCR: could not suspend the magnifier", exc_info=True)
			return False
		try:
			stillActive = bool(module.isActive())
		except Exception:  # noqa: BLE001
			stillActive = False
		if stillActive:
			# The magnifier refused to stop; do not claim success.
			return False
		self._suspended = True
		self._restoreFailed = False
		return True

	def restore(self) -> bool:
		"""Turn the magnifier back on if this guard suspended it."""
		if not self._suspended:
			return False
		self._suspended = False
		module = _module()
		if module is None:
			return False
		try:
			module.start()
			return True
		except Exception:  # noqa: BLE001 - MagnifierStartError carries a message
			log.debug("subtitleOCR: could not restore the magnifier", exc_info=True)
			self._restoreFailed = True
			return False
