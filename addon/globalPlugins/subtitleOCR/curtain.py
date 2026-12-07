# -*- coding: utf-8 -*-
# A part of the subtitleOCR add-on for NVDA.
# This file is covered by the GNU General Public License, version 2 or later.

"""Temporarily disable NVDA's Screen Curtain while subtitles are recognised.

Screen Curtain paints the whole desktop black with the Windows Magnification
API.  The pixels are still there, but some capture backends return a black
frame, and NVDA itself refuses some content recognition while the curtain is
active.  Disabling the curtain for the duration of a recognition session makes
the feature work for users who normally keep the curtain on; it is restored as
soon as recognition stops.

The controller is NVDA's ``screenCurtain.screenCurtain`` singleton (NVDA
2026.1 and later).  Both calls use ``persist=False`` so the user's saved screen
curtain setting is never changed by this add-on.
"""

from __future__ import annotations

import addonHandler
from logHandler import log

addonHandler.initTranslation()


class ScreenCurtainGuard:
	"""Remember and restore the Screen Curtain state around a session."""

	def __init__(self) -> None:
		self._suspended = False
		self._restoreFailed = False

	@staticmethod
	def _controller():
		try:
			import screenCurtain
		except Exception:  # noqa: BLE001 - older NVDA or an import failure
			return None
		return getattr(screenCurtain, "screenCurtain", None)

	@property
	def suspended(self) -> bool:
		return self._suspended

	@property
	def restoreFailed(self) -> bool:
		"""Whether the last restore attempt could not turn the curtain back on."""
		return self._restoreFailed

	@property
	def available(self) -> bool:
		return self._controller() is not None

	def suspend(self) -> bool:
		"""Turn the curtain off and remember that it must be restored.

		Returns True only when this call actually changed the state.
		"""
		if self._suspended:
			return False
		self._restoreFailed = False
		controller = self._controller()
		if controller is None:
			return False
		try:
			if not controller.enabled:
				return False
			controller.disable(persist=False)
			if controller.enabled:
				# The Magnification API silently failed; do not claim success.
				return False
		except Exception:  # noqa: BLE001 - never break recognition for this
			log.debug("subtitleOCR: could not suspend the screen curtain", exc_info=True)
			return False
		self._suspended = True
		self._restoreFailed = False
		return True

	def restore(self) -> bool:
		"""Turn the curtain back on if this guard suspended it."""
		if not self._suspended:
			return False
		self._suspended = False
		controller = self._controller()
		if controller is None:
			return False
		try:
			controller.enable(persist=False)
		except Exception:  # noqa: BLE001
			log.debug("subtitleOCR: could not restore the screen curtain", exc_info=True)
			self._restoreFailed = True
			return False
		self._restoreFailed = False
		return True
