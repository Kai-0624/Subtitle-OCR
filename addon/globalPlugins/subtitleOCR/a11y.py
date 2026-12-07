# -*- coding: utf-8 -*-
# A part of the subtitleOCR add-on for NVDA.
# This file is covered by the GNU General Public License, version 2 or later.

"""Small Windows accessibility helpers shared by the add-on's windows.

A plain ``wx.Panel`` has no name that MSAA can see: wx keeps the name in
Python, so a screen reader announces a focused panel as a bare "panel" and the
user cannot tell what it is for.  The window text is what MSAA reports instead,
which is why it is set here.
"""

from __future__ import annotations

import ctypes

from logHandler import log

#: ``GetWindowLongPtr`` index and the flag that makes a window a tab stop.
GWL_STYLE = -16
WS_TABSTOP = 0x00010000


def _user32():
	from . import capture

	return capture.user32


def setAccessibleName(window, name: str) -> None:
	"""Give a wx window an accessible name that a screen reader can announce."""
	try:
		setWindowText = _user32().SetWindowTextW
		setWindowText.argtypes = (ctypes.c_void_p, ctypes.c_wchar_p)
		setWindowText.restype = ctypes.c_bool
		setWindowText(window.GetHandle(), name)
	except Exception:  # noqa: BLE001 - a name must never break a window
		log.debug(f"subtitleOCR: could not name the window {name!r}", exc_info=True)


def removeFromTabOrder(window) -> None:
	"""Drop the native tab stop, which Windows uses for its own Tab key.

	wx is not asked when the user tabs through a dialog, so a control that
	declines the focus in Python can still be reached; the window style is what
	Windows itself looks at.
	"""
	try:
		user32 = _user32()
		handle = window.GetHandle()
		style = int(user32.GetWindowLongPtrW(handle, GWL_STYLE))
		if style & WS_TABSTOP:
			user32.SetWindowLongPtrW(handle, GWL_STYLE, style & ~WS_TABSTOP)
	except Exception:  # noqa: BLE001 - a decorative control must not break a panel
		log.debug("subtitleOCR: could not remove a window from the tab order", exc_info=True)
