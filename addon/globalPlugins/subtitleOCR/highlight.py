# -*- coding: utf-8 -*-
# A part of the subtitleOCR add-on for NVDA.
# This file is covered by the GNU General Public License, version 2 or later.

"""The highlight rectangle shown while editing or picking a region.

The overlay is a layered, click-through, always-on-top frame whose interior is
transparent through a colour key.  Borders are drawn *outside* the highlighted
rectangle, so the region itself is never painted over and OCR is not affected.
The window is also excluded from screen capture where Windows supports it.

Two rectangles can be shown at once: the recognition region in the configured
colour (yellow by default) and, while a whole-window OCR result is browsed, the
exact text line in a second colour (cyan by default).  The single overlay
window spans both rectangles, so the two highlights always stay in the same
coordinate space and cannot drift apart.

The colours and thicknesses are user settings; they are read every time the
overlay is shown so a settings change applies to the next highlight without
recreating the window.
"""

from __future__ import annotations

from dataclasses import dataclass

import addonHandler
import wx

from . import config as cfg
from . import palette
from .capture import (
	HWND_TOPMOST,
	SWP_NOACTIVATE,
	SWP_NOSIZE,
	SWP_NOZORDER,
	SWP_HIDEWINDOW,
	SWP_SHOWWINDOW,
	WDA_EXCLUDEFROMCAPTURE,
	physicalCoordinates,
	user32,
)
from .geometry import Rect

addonHandler.initTranslation()

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x00000080
LWA_COLORKEY = 0x00000001
SWP_NOMOVE = 0x0002

DEFAULT_THICKNESS = 2
DEFAULT_OUTLINE_COLOUR = (0, 0, 0)
DEFAULT_OUTLINE_THICKNESS = 6
DEFAULT_LINE_COLOUR = (0, 255, 255)
DEFAULT_LINE_THICKNESS = 2

#: The colour key must not be used by the border colours.  It is a magenta
#: that users are unlikely to pick, and the overlay never paints inside the
#: highlighted rectangle.
KEY_COLOUR = wx.Colour(255, 0, 254)


@dataclass(frozen=True)
class HighlightStyle:
	"""Resolved colours and line widths for one highlight."""

	colour: wx.Colour
	thickness: int
	outlineColour: wx.Colour
	outlineThickness: int
	lineColour: wx.Colour
	lineThickness: int

	@property
	def margin(self) -> int:
		"""Total border width drawn outside the region, in pixels."""
		return max(1, self.thickness + self.outlineThickness)

	@property
	def lineMargin(self) -> int:
		return max(1, self.lineThickness)


def currentStyle() -> HighlightStyle:
	"""Build the style from the add-on configuration."""
	thickness = cfg.intValue("highlightThickness", DEFAULT_THICKNESS, 1, 24)
	outlineThickness = cfg.intValue("highlightOutlineThickness", DEFAULT_OUTLINE_THICKNESS, 0, 24)
	preset = cfg.get("highlightColourPreset", palette.DEFAULT_PRESET)
	return HighlightStyle(
		colour=_borderColour(palette.presetColour(preset)),
		thickness=thickness,
		outlineColour=wx.Colour(*DEFAULT_OUTLINE_COLOUR),
		outlineThickness=outlineThickness,
		lineColour=wx.Colour(*DEFAULT_LINE_COLOUR),
		lineThickness=cfg.intValue("highlightLineThickness", DEFAULT_LINE_THICKNESS, 1, 24),
	)


def _borderColour(rgb) -> wx.Colour:
	"""Never let a user colour become the transparent colour key."""
	key = (KEY_COLOUR.Red(), KEY_COLOUR.Green(), KEY_COLOUR.Blue())
	if tuple(rgb[:3]) == key:
		return wx.Colour(255, 0, 253)
	return wx.Colour(*rgb[:3])


class HighlightOverlay:
	"""A single reused overlay window that can frame one or two rectangles."""

	def __init__(self):
		self._frame: wx.Frame | None = None
		self._visible = False
		self._rect: Rect | None = None
		self._secondary: Rect | None = None
		self._origin = (0, 0)
		self._style: HighlightStyle | None = None

	# -- creation ----------------------------------------------------------
	def _ensure(self) -> None:
		if self._frame is not None:
			return
		frame = wx.Frame(
			None,
			style=wx.FRAME_NO_TASKBAR | wx.STAY_ON_TOP | wx.BORDER_NONE | wx.FRAME_TOOL_WINDOW,
		)
		frame.SetBackgroundColour(KEY_COLOUR)
		frame.Bind(wx.EVT_PAINT, self._onPaint)
		frame.Bind(wx.EVT_ERASE_BACKGROUND, self._onEraseBackground)
		frame.Show(False)
		hwnd = frame.GetHandle()
		try:
			style = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
			user32.SetWindowLongPtrW(
				hwnd,
				GWL_EXSTYLE,
				style | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW,
			)
			colourRef = KEY_COLOUR.Red() | (KEY_COLOUR.Green() << 8) | (KEY_COLOUR.Blue() << 16)
			user32.SetLayeredWindowAttributes(hwnd, colourRef, 0, LWA_COLORKEY)
		except Exception:  # noqa: BLE001 - a plain frame is still better than nothing
			pass
		try:
			user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)
		except Exception:  # noqa: BLE001 - only supported on newer Windows
			pass
		self._frame = frame

	# -- public API --------------------------------------------------------
	def show(self, rect: Rect, secondary: Rect | None = None) -> None:
		"""Show or move the highlight so that it frames ``rect``.

		``secondary`` is an optional second rectangle (the recognised text line
		that is currently selected); it is drawn inside the same frame in the
		configured line colour.
		"""
		if rect is None or rect.width <= 0 or rect.height <= 0:
			self.hide()
			return
		self._ensure()
		assert self._frame is not None
		style = currentStyle()
		self._style = style
		self._rect = rect
		self._secondary = secondary if secondary is not None and secondary.width > 0 else None
		outer = rect.inflated(style.margin)
		if self._secondary is not None:
			outer = outer.union(self._secondary.inflated(style.lineMargin))
		self._origin = (outer.x, outer.y)
		if not self._visible:
			self._frame.Show(False)
		with physicalCoordinates():
			user32.SetWindowPos(
				self._frame.GetHandle(),
				HWND_TOPMOST,
				outer.x,
				outer.y,
				outer.width,
				outer.height,
				SWP_NOACTIVATE | SWP_SHOWWINDOW,
			)
		self._visible = True
		# Invalidate the whole client area: the window is moved and resized on
		# every key press, and the layered surface keeps the pixels that are
		# not repainted.  Without a full repaint, moving an edge leaves a
		# permanent ghost of its old position behind.
		self._frame.Refresh(False)
		self._frame.Update()

	def hide(self) -> None:
		if self._frame is None or not self._visible:
			return
		try:
			with physicalCoordinates():
				user32.SetWindowPos(
					self._frame.GetHandle(),
					HWND_TOPMOST,
					0,
					0,
					0,
					0,
					SWP_NOACTIVATE | SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_HIDEWINDOW,
				)
		except Exception:  # noqa: BLE001
			pass
		self._visible = False
		self._secondary = None

	def destroy(self) -> None:
		self.hide()
		frame, self._frame = self._frame, None
		self._rect = None
		self._secondary = None
		self._style = None
		if frame is not None:
			try:
				frame.Destroy()
			except Exception:  # noqa: BLE001
				pass

	@property
	def visible(self) -> bool:
		return self._visible

	@property
	def rect(self) -> Rect | None:
		return self._rect

	@property
	def secondary(self) -> Rect | None:
		return self._secondary

	# -- painting ----------------------------------------------------------
	def _onEraseBackground(self, event) -> None:
		# Nothing to erase here: _onPaint repaints the whole client area.
		pass

	def _onPaint(self, event) -> None:
		if self._frame is None:
			return
		dc = wx.PaintDC(self._frame)
		width, height = self._frame.GetClientSize()
		if width <= 0 or height <= 0:
			return
		style = self._style or currentStyle()
		# Clear the complete client area with the colour key.  Repainting only
		# the border bands would leave the previous frame visible where the
		# window has grown, which is what produced the highlight ghosting.
		dc.SetBackground(wx.Brush(KEY_COLOUR))
		dc.Clear()
		originX, originY = self._origin
		dc.SetPen(wx.TRANSPARENT_PEN)
		if self._rect is not None:
			local = Rect(self._rect.x - originX, self._rect.y - originY, self._rect.width, self._rect.height)
			if style.outlineThickness > 0:
				dc.SetBrush(wx.Brush(style.outlineColour))
				self._drawFrame(
					dc,
					local,
					style.thickness + style.outlineThickness,
					style.outlineThickness,
				)
			dc.SetBrush(wx.Brush(style.colour))
			self._drawFrame(dc, local, style.thickness, style.thickness)
		if self._secondary is not None:
			line = Rect(
				self._secondary.x - originX,
				self._secondary.y - originY,
				self._secondary.width,
				self._secondary.height,
			)
			dc.SetBrush(wx.Brush(style.lineColour))
			self._drawFrame(dc, line, style.lineThickness, style.lineThickness)

	@staticmethod
	def _drawFrame(dc, rect: Rect, offset: int, thickness: int) -> None:
		"""Draw a band of ``thickness`` starting ``offset`` pixels outside."""
		left = rect.x - offset
		top = rect.y - offset
		right = rect.right + offset
		bottom = rect.bottom + offset
		dc.DrawRectangle(left, top, right - left, thickness)
		dc.DrawRectangle(left, bottom - thickness, right - left, thickness)
		dc.DrawRectangle(left, top, thickness, bottom - top)
		dc.DrawRectangle(right - thickness, top, thickness, bottom - top)
