# -*- coding: utf-8 -*-
# A part of the subtitleOCR add-on for NVDA.
# This file is covered by the GNU General Public License, version 2 or later.

"""Screen capture and window geometry helpers.

Capture uses NVDA's own content recognition backend first (which handles the
screen curtain and prefers Windows Graphics Capture when available), then falls
back to ``screenBitmap`` and finally to Pillow's ImageGrab.  Captured pixels are
returned as a 2D ctypes array of RGBQUAD values, the format expected by
``ContentRecognizer.recognize``.
"""

from __future__ import annotations

import ctypes
import os
import time
from contextlib import contextmanager
from dataclasses import dataclass, field

import addonHandler

from . import fingerprint as fingerprintModule
from .geometry import Rect

addonHandler.initTranslation()

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
try:
	psapi = ctypes.WinDLL("psapi", use_last_error=True)
except OSError:  # pragma: no cover - always present on Windows
	psapi = kernel32

MONITOR_DEFAULTTONEAREST = 2
GA_ROOT = 2
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
SWP_HIDEWINDOW = 0x0080
HWND_TOPMOST = ctypes.c_void_p(-1)
WDA_EXCLUDEFROMCAPTURE = 0x00000011

#: Per-monitor v2 DPI awareness context.  Passing it to
#: ``SetThreadDpiAwarenessContext`` makes every user32 call on the current
#: thread use physical screen pixels, even if the host process (or another
#: add-on) changed the process default.  Without this, window rectangles and
#: overlay placement are virtualised at 125%/150% scaling, which makes the
#: highlight box and the captured region drift apart.
DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = ctypes.c_void_p(-4)

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79
GA_ROOTOWNER = 3


class RECT(ctypes.Structure):
	_fields_ = [
		("left", ctypes.c_long),
		("top", ctypes.c_long),
		("right", ctypes.c_long),
		("bottom", ctypes.c_long),
	]


class POINT(ctypes.Structure):
	_fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class MONITORINFO(ctypes.Structure):
	_fields_ = [
		("cbSize", ctypes.c_ulong),
		("rcMonitor", RECT),
		("rcWork", RECT),
		("dwFlags", ctypes.c_ulong),
	]


class RGBQUAD(ctypes.Structure):
	"""A single 32-bit BGRA pixel, matching ``winGDI.RGBQUAD``."""

	_fields_ = [
		("rgbBlue", ctypes.c_byte),
		("rgbGreen", ctypes.c_byte),
		("rgbRed", ctypes.c_byte),
		("rgbReserved", ctypes.c_byte),
	]


user32.GetForegroundWindow.restype = ctypes.c_void_p
user32.GetAncestor.restype = ctypes.c_void_p
user32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
user32.IsWindow.argtypes = [ctypes.c_void_p]
user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
user32.IsIconic.argtypes = [ctypes.c_void_p]
user32.GetClientRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(RECT)]
user32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(RECT)]
user32.ClientToScreen.argtypes = [ctypes.c_void_p, ctypes.POINTER(POINT)]
user32.MonitorFromWindow.restype = ctypes.c_void_p
user32.MonitorFromWindow.argtypes = [ctypes.c_void_p, ctypes.c_uint]
user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(MONITORINFO)]
user32.SetWindowPos.argtypes = [
	ctypes.c_void_p,
	ctypes.c_void_p,
	ctypes.c_int,
	ctypes.c_int,
	ctypes.c_int,
	ctypes.c_int,
	ctypes.c_uint,
]
user32.GetWindowLongPtrW.restype = ctypes.c_longlong
user32.GetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
user32.SetWindowLongPtrW.restype = ctypes.c_longlong
user32.SetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_longlong]
user32.SetLayeredWindowAttributes.argtypes = [
	ctypes.c_void_p,
	ctypes.c_uint,
	ctypes.c_ubyte,
	ctypes.c_uint,
]
user32.SetWindowDisplayAffinity.argtypes = [ctypes.c_void_p, ctypes.c_uint]
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
user32.SetForegroundWindow.restype = ctypes.c_bool
user32.BringWindowToTop.argtypes = [ctypes.c_void_p]
try:
	user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
	user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
except AttributeError:  # pragma: no cover - Windows 10 1607 and older
	pass
try:
	user32.GetDpiForWindow.argtypes = [ctypes.c_void_p]
	user32.GetDpiForWindow.restype = ctypes.c_uint
except AttributeError:  # pragma: no cover - Windows 10 1607 and older
	pass


@contextmanager
def physicalCoordinates():
	"""Temporarily make this thread use physical screen pixels.

	NVDA itself is per-monitor DPI aware, but other add-ons or the host system
	can leave a thread with a virtualised context.  Forcing the context around
	geometry queries and overlay placement keeps the highlight and the captured
	image in the same coordinate space at every scale factor.
	"""
	setter = getattr(user32, "SetThreadDpiAwarenessContext", None)
	previous = None
	if setter is not None:
		try:
			previous = setter(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)
		except Exception:  # noqa: BLE001 - fall back to the current context
			previous = None
	try:
		yield
	finally:
		if previous:
			try:
				setter(previous)
			except Exception:  # noqa: BLE001
				pass


def windowProcessId(hwnd: int) -> int:
	"""Return the process ID that owns ``hwnd`` (0 when unknown)."""
	if not hwnd:
		return 0
	try:
		pid = ctypes.c_ulong()
		user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid))
		return int(pid.value)
	except Exception:  # noqa: BLE001
		return 0


def isOwnWindow(hwnd: int) -> bool:
	"""Whether ``hwnd`` belongs to NVDA itself (a dialog, the settings panel...)."""
	return bool(hwnd) and windowProcessId(hwnd) == os.getpid()


def activateWindow(hwnd: int) -> bool:
	"""Bring ``hwnd`` back to the foreground (best effort).

	The add-on restores focus to the video window after its own virtual
	windows close, so subsequent shortcuts and the "pause in background"
	check keep referring to the video instead of to an NVDA window.
	"""
	if not hwnd or not isWindow(hwnd):
		return False
	try:
		with physicalCoordinates():
			user32.BringWindowToTop(ctypes.c_void_p(hwnd))
			return bool(user32.SetForegroundWindow(ctypes.c_void_p(hwnd)))
	except Exception:  # noqa: BLE001
		return False


def windowDpi(hwnd: int) -> int:
	"""Return the DPI of the monitor that contains ``hwnd`` (96 when unknown)."""
	getter = getattr(user32, "GetDpiForWindow", None)
	if getter is None or not hwnd:
		return 96
	try:
		with physicalCoordinates():
			value = int(getter(ctypes.c_void_p(hwnd)))
		return value or 96
	except Exception:  # noqa: BLE001
		return 96


@dataclass
class CaptureResult:
	"""Pixels plus the metadata needed to map coordinates back to the screen."""

	pixels: object
	imageInfo: object
	width: int
	height: int
	signature: bytes = b""
	fingerprint: object | None = None
	blank: bool = False
	durationMs: float = 0.0
	notes: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Window / monitor geometry
# ---------------------------------------------------------------------------


def getForegroundWindow() -> int:
	try:
		return int(user32.GetForegroundWindow() or 0)
	except Exception:  # noqa: BLE001
		return 0


def isWindow(hwnd: int) -> bool:
	return bool(hwnd) and bool(user32.IsWindow(hwnd))


def isWindowValid(hwnd: int) -> bool:
	return isWindow(hwnd) and bool(user32.IsWindowVisible(hwnd))


def isMinimized(hwnd: int) -> bool:
	return bool(user32.IsIconic(hwnd))


def rootWindow(hwnd: int) -> int:
	try:
		return int(user32.GetAncestor(hwnd, GA_ROOT) or hwnd)
	except Exception:  # noqa: BLE001
		return hwnd


def clientRect(hwnd: int) -> Rect | None:
	"""Return the client area of ``hwnd`` in physical screen pixels."""
	if not isWindow(hwnd) or isMinimized(hwnd):
		return None
	rect = RECT()
	point = POINT(0, 0)
	with physicalCoordinates():
		if not user32.GetClientRect(hwnd, ctypes.byref(rect)):
			return None
		width = rect.right - rect.left
		height = rect.bottom - rect.top
		if width <= 0 or height <= 0:
			return None
		if not user32.ClientToScreen(hwnd, ctypes.byref(point)):
			return None
	return Rect(int(point.x), int(point.y), int(width), int(height))


def windowRect(hwnd: int) -> Rect | None:
	"""Return the full window rectangle (including the frame)."""
	if not isWindow(hwnd) or isMinimized(hwnd):
		return None
	rect = RECT()
	with physicalCoordinates():
		if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
			return None
	width = rect.right - rect.left
	height = rect.bottom - rect.top
	if width <= 0 or height <= 0:
		return None
	return Rect(int(rect.left), int(rect.top), int(width), int(height))


def _monitorInfo(hwnd: int):
	if not hwnd or not isWindow(hwnd):
		return None
	with physicalCoordinates():
		monitor = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
		if not monitor:
			return None
		info = MONITORINFO()
		info.cbSize = ctypes.sizeof(MONITORINFO)
		if not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
			return None
	return info


def monitorRect(hwnd: int) -> Rect | None:
	"""Return the *whole* monitor that contains ``hwnd`` in physical pixels.

	The screen basis uses the full monitor, not the work area: subtitles are
	part of the picture and must not shift when the taskbar is auto-hidden or
	moved.  The work area is available through :func:`workAreaRect`.
	"""
	info = _monitorInfo(hwnd)
	if info is None:
		return None
	area = info.rcMonitor
	width = area.right - area.left
	height = area.bottom - area.top
	if width <= 0 or height <= 0:
		return None
	return Rect(int(area.left), int(area.top), int(width), int(height))


def workAreaRect(hwnd: int) -> Rect | None:
	"""Return the work area (monitor minus taskbar) that contains ``hwnd``."""
	info = _monitorInfo(hwnd)
	if info is None:
		return None
	area = info.rcWork
	width = area.right - area.left
	height = area.bottom - area.top
	if width <= 0 or height <= 0:
		return None
	return Rect(int(area.left), int(area.top), int(width), int(height))


def virtualScreenRect() -> Rect:
	with physicalCoordinates():
		left = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
		top = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
		width = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
		height = user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
	if width <= 0 or height <= 0:
		width, height = 1920, 1080
	return Rect(int(left), int(top), int(width), int(height))


def basisRect(scheme: dict, hwnd: int) -> Rect | None:
	"""Resolve the basis rectangle for a scheme (window client area or monitor)."""
	if scheme.get("basis") == "screen":
		return monitorRect(hwnd)
	return clientRect(hwnd)


# ---------------------------------------------------------------------------
# Capture
# ---------------------------------------------------------------------------


def captureRegion(rect: Rect, preferWgc: bool = False) -> CaptureResult:
	"""Capture ``rect`` and return pixels usable by any ContentRecognizer."""
	started = time.perf_counter()
	rect = _safeRect(rect)
	notes: list[str] = []

	from contentRecog import RecogImageInfo

	imageInfo = RecogImageInfo(rect.x, rect.y, rect.width, rect.height, 1)

	pixels = None
	if preferWgc:
		pixels = _captureWithWgc(imageInfo, notes)
	if pixels is None:
		pixels = _captureWithNvda(imageInfo, notes)
	if pixels is None:
		pixels = _captureWithScreenBitmap(rect, notes)
	if pixels is None:
		pixels = _captureWithPillow(rect, notes)
	if pixels is None:
		raise RuntimeError("no screen capture backend succeeded")

	grid = _toPixelGrid(pixels, rect.width, rect.height)
	signature = _signatureFromGrid(grid, rect.width, rect.height)
	fingerprint = None
	if rect.width >= 8 and rect.height >= 8:
		try:
			fingerprint = fingerprintModule.build(grid, rect.width, rect.height)
		except Exception:  # noqa: BLE001 - the fingerprint is only an optimisation
			fingerprint = None
	blank = _looksBlank(signature)
	return CaptureResult(
		pixels=grid,
		imageInfo=imageInfo,
		width=rect.width,
		height=rect.height,
		signature=signature,
		fingerprint=fingerprint,
		blank=blank,
		durationMs=(time.perf_counter() - started) * 1000.0,
		notes=notes,
	)


def _safeRect(rect: Rect) -> Rect:
	"""Clamp a rectangle into the virtual desktop."""
	virtual = virtualScreenRect()
	clipped = rect.clipped(virtual)
	if clipped.width <= 0 or clipped.height <= 0:
		raise ValueError("capture rectangle is outside the desktop")
	return clipped


def _captureWithNvda(imageInfo, notes: list[str]):
	try:
		from contentRecog import recogUi
	except Exception:  # noqa: BLE001
		return None
	capture = getattr(recogUi, "_captureImage", None)
	if not callable(capture):
		return None
	try:
		return capture(imageInfo)
	except Exception as error:  # noqa: BLE001
		notes.append(f"nvda capture: {error}")
		return None


def _captureWithWgc(imageInfo, notes: list[str]):
	try:
		from contentRecog import recogUi
	except Exception:  # noqa: BLE001
		return None
	capture = getattr(recogUi, "_captureWithWgc", None)
	if not callable(capture):
		return None
	try:
		return capture(imageInfo)
	except Exception as error:  # noqa: BLE001
		notes.append(f"wgc capture: {error}")
		return None


def _captureWithScreenBitmap(rect: Rect, notes: list[str]):
	try:
		import screenBitmap
	except Exception:  # noqa: BLE001
		return None
	try:
		bitmap = screenBitmap.ScreenBitmap(rect.width, rect.height)
		return bitmap.captureImage(rect.x, rect.y)
	except Exception as error:  # noqa: BLE001
		notes.append(f"screenBitmap: {error}")
		return None


def _captureWithPillow(rect: Rect, notes: list[str]):
	try:
		from PIL import ImageGrab
	except Exception:  # noqa: BLE001
		return None
	try:
		image = ImageGrab.grab(
			bbox=(rect.x, rect.y, rect.right, rect.bottom),
			all_screens=True,
		)
		return image.convert("RGBA").tobytes("raw", "BGRX")
	except Exception as error:  # noqa: BLE001
		notes.append(f"pillow: {error}")
		return None


#: The frame signature is an ``SIGNATURE_CELLS`` x ``SIGNATURE_CELLS`` grid.
SIGNATURE_CELLS = 8
#: Sample offsets inside one signature cell, as fractions of its size.
SIGNATURE_OFFSETS = (0.125, 0.375, 0.625, 0.875)


def _toPixelGrid(pixels, width: int, height: int):
	"""Normalise bytes or an existing RGBQUAD grid into a 2D grid."""
	if isinstance(pixels, (bytes, bytearray, memoryview)):
		rows = RGBQUAD * width
		gridType = rows * height
		grid = gridType()
		expected = width * height * 4
		data = bytes(pixels)
		if len(data) < expected:
			raise ValueError("captured pixel buffer is too small")
		ctypes.memmove(grid, data, expected)
		return grid
	view = getattr(pixels, "_type_", None)
	if view is not None:
		yield_ = pixels
		return yield_
	raise ValueError(f"unsupported pixel buffer: {type(pixels)!r}")


def _signatureFromGrid(grid, width: int, height: int) -> bytes:
	"""Cheap 8x8 brightness signature, used to skip identical frames.

	Every cell keeps the *brightest* sample of a 4x4 sub-grid.  Reading one
	pixel per cell aliases badly: a thin subtitle line could fall between the
	sample rows (or columns), in which case the whole frame looked black, OCR
	was skipped and the add-on announced protected content instead of
	recognising anything.  Sixteen samples per cell cost about a thousand
	pixel reads per frame, which is far below the cost of the capture itself.
	"""
	if width <= 0 or height <= 0:
		return b""
	address = ctypes.addressof(grid)
	pixel = ctypes.cast(address, ctypes.POINTER(ctypes.c_ubyte))
	values = bytearray(SIGNATURE_CELLS * SIGNATURE_CELLS)
	index = 0
	stepX = width / float(SIGNATURE_CELLS)
	stepY = height / float(SIGNATURE_CELLS)
	for gridY in range(SIGNATURE_CELLS):
		top = int(gridY * stepY)
		bottom = max(top + 1, int((gridY + 1) * stepY))
		cellHeight = bottom - top
		for gridX in range(SIGNATURE_CELLS):
			left = int(gridX * stepX)
			right = max(left + 1, int((gridX + 1) * stepX))
			cellWidth = right - left
			best = 0
			for offsetY in SIGNATURE_OFFSETS:
				y = min(height - 1, top + int(cellHeight * offsetY))
				row = y * width
				for offsetX in SIGNATURE_OFFSETS:
					x = min(width - 1, left + int(cellWidth * offsetX))
					base = (row + x) * 4
					value = (pixel[base] + pixel[base + 1] + pixel[base + 2]) // 3
					if value > best:
						best = value
			values[index] = best
			index += 1
	return bytes(values)


def _looksBlank(signature: bytes) -> bool:
	if not signature:
		return True
	maximum = max(signature)
	if maximum < 8:
		return True
	return maximum - min(signature) == 0 and maximum < 24


def pixelsToBytes(grid, width: int, height: int) -> bytes:
	return ctypes.string_at(ctypes.addressof(grid), width * height * 4)


# ---------------------------------------------------------------------------
# Misc
# ---------------------------------------------------------------------------


def setThreadPriorityBelowNormal() -> None:
	try:
		kernel32.SetThreadPriority(kernel32.GetCurrentThread(), -1)  # THREAD_PRIORITY_BELOW_NORMAL
	except Exception:  # noqa: BLE001
		pass


def processMemoryMb() -> float:
	try:
		import psutil

		return psutil.Process().memory_info().rss / 1048576.0
	except Exception:  # noqa: BLE001
		return 0.0
