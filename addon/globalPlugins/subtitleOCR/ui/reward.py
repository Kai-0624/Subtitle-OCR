# -*- coding: utf-8 -*-
# A part of the subtitleOCR add-on for NVDA.
# This file is covered by the GNU General Public License, version 2 or later.

"""Full screen window for the donation QR code.

The image itself and its integrity check live in :mod:`rewardData`; this module
only turns the verified PNG bytes into a borderless full screen window.  The
window closes on Escape, Enter, Space or a mouse click and returns the keyboard
focus to the settings dialog it was opened from.
"""

from __future__ import annotations

import io

import addonHandler
import wx
from logHandler import log

from .. import a11y
from .rewardData import RewardAssetError, loadPng

addonHandler.initTranslation()

#: The one open reward window, if any.
_window = None


def loadImage() -> wx.Image:
	"""Return the decoded wx image; raises :class:`RewardAssetError`."""
	data = loadPng()
	stream = None
	try:
		stream = wx.MemoryInputStream(data, len(data))
	except Exception:  # noqa: BLE001 - older wxPython only takes a file
		stream = None
	if stream is None:
		stream = io.BytesIO(data)
	image = wx.Image(stream, wx.BITMAP_TYPE_PNG)
	if not image.IsOk() or image.GetWidth() <= 0 or image.GetHeight() <= 0:
		raise RewardAssetError(_("打赏图片无法解码"))
	return image


class _RewardPanel(wx.Panel):
	"""Paints the QR code centred on a black background."""

	def __init__(self, parent, image: wx.Image, title: str, hint: str, onDismiss) -> None:
		super().__init__(parent, style=wx.WANTS_CHARS)
		self.SetBackgroundColour(wx.Colour(0, 0, 0))
		self._image = image
		self._title = title
		self._hint = hint
		self._onDismiss = onDismiss
		self._bitmap: wx.Bitmap | None = None
		self._bitmapKey: tuple[int, int] | None = None
		a11y.setAccessibleName(self, _("微信收款二维码"))
		self.Bind(wx.EVT_PAINT, self._onPaint)
		self.Bind(wx.EVT_SIZE, self._onSize)
		self.Bind(wx.EVT_LEFT_UP, self._onClick)

	def _onSize(self, event) -> None:
		self._bitmapKey = None
		self.Refresh()
		event.Skip()

	def _onClick(self, event) -> None:
		self._onDismiss()

	def _scaledBitmap(self, maxWidth: int, maxHeight: int) -> wx.Bitmap:
		key = (max(1, maxWidth), max(1, maxHeight))
		if self._bitmap is not None and self._bitmapKey == key:
			return self._bitmap
		imageWidth = self._image.GetWidth()
		imageHeight = self._image.GetHeight()
		scale = min(key[0] / float(imageWidth), key[1] / float(imageHeight), 1.0)
		targetWidth = max(1, int(imageWidth * scale))
		targetHeight = max(1, int(imageHeight * scale))
		bitmap = wx.Bitmap(self._image.Scale(targetWidth, targetHeight, wx.IMAGE_QUALITY_HIGH))
		self._bitmap = bitmap
		self._bitmapKey = key
		return bitmap

	def _onPaint(self, event) -> None:
		dc = wx.PaintDC(self)
		dc.SetBackground(wx.Brush(wx.Colour(0, 0, 0)))
		dc.Clear()
		width, height = self.GetClientSize()
		if width < 40 or height < 40:
			return
		margin = max(8, self.FromDIP(18))
		titleFont = self.GetFont()
		titleFont.SetPointSize(max(10, int(self.FromDIP(20))))
		titleFont.MakeBold()
		dc.SetFont(titleFont)
		dc.SetTextForeground(wx.Colour(255, 255, 255))
		titleWidth, titleHeight = dc.GetTextExtent(self._title)
		dc.DrawText(self._title, max(0, (width - titleWidth) // 2), margin)

		hintFont = self.GetFont()
		hintFont.SetPointSize(max(9, int(self.FromDIP(15))))
		dc.SetFont(hintFont)
		dc.SetTextForeground(wx.Colour(210, 210, 210))
		hintWidth, hintHeight = dc.GetTextExtent(self._hint)
		hintY = height - margin - hintHeight
		dc.DrawText(self._hint, max(0, (width - hintWidth) // 2), hintY)

		top = margin + titleHeight + margin
		bottom = hintY - margin
		availableWidth = width - 2 * margin
		availableHeight = bottom - top
		if availableWidth <= 0 or availableHeight <= 0:
			return
		bitmap = self._scaledBitmap(availableWidth, availableHeight)
		x = max(0, (width - bitmap.GetWidth()) // 2)
		y = top + max(0, (availableHeight - bitmap.GetHeight()) // 2)
		dc.DrawBitmap(bitmap, x, y, False)


class RewardWindow(wx.Frame):
	"""Borderless full screen window showing the donation QR code."""

	def __init__(self, image: wx.Image, parent=None) -> None:
		style = wx.FRAME_NO_TASKBAR | wx.STAY_ON_TOP | wx.BORDER_NONE
		# Translators: Title of the donation window.
		super().__init__(None, title=_("打赏"), style=style)
		self._closed = False
		self._parent = parent
		self.SetBackgroundColour(wx.Colour(0, 0, 0))
		self._panel = _RewardPanel(
			self,
			image,
			# Translators: Heading drawn above the donation QR code.
			_("感谢支持"),
			# Translators: Hint drawn below the donation QR code.
			_("打开微信扫一扫，扫描屏幕上的收款二维码。按 Esc 或回车关闭。"),
			self.close,
		)
		sizer = wx.BoxSizer(wx.VERTICAL)
		sizer.Add(self._panel, 1, wx.EXPAND)
		self.SetSizer(sizer)
		self.Bind(wx.EVT_CHAR_HOOK, self._onCharHook)
		self.Bind(wx.EVT_CLOSE, self._onClose)
		self._showOnDisplay(wx.Display.GetFromWindow(parent) if parent is not None else wx.NOT_FOUND)

	def _showOnDisplay(self, displayIndex: int) -> None:
		if displayIndex is None or displayIndex == wx.NOT_FOUND or displayIndex < 0:
			displayIndex = wx.Display.GetFromPoint(wx.GetMousePosition())
		if displayIndex is None or displayIndex < 0:
			displayIndex = 0
		try:
			geometry = wx.Display(displayIndex).GetGeometry()
			self.SetPosition(geometry.GetTopLeft())
			self.SetSize(geometry.GetSize())
		except Exception:  # noqa: BLE001 - fall back to the primary display
			log.debug("subtitleOCR: could not position the reward window", exc_info=True)
		self.ShowFullScreen(True, wx.FULLSCREEN_ALL)
		self.Raise()
		self._panel.SetFocus()
		# NVDA normally runs with UI access, which lets this window become the
		# real foreground window even when the settings dialog is open.
		try:
			from .. import capture

			capture.activateWindow(self.GetHandle())
		except Exception:  # noqa: BLE001 - the window is usable anyway
			pass
		wx.CallAfter(self._panel.SetFocus)

	def _onCharHook(self, event) -> None:
		if event.GetKeyCode() in (wx.WXK_ESCAPE, wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER, wx.WXK_SPACE):
			self.close()
			return
		event.Skip()

	def _onClose(self, event) -> None:
		self.close()

	def close(self) -> None:
		if self._closed:
			return
		self._closed = True
		parent = self._parent
		self._parent = None
		try:
			self.ShowFullScreen(False)
		except Exception:  # noqa: BLE001
			pass
		try:
			self.Hide()
			self.Destroy()
		except Exception:  # noqa: BLE001
			pass
		_forget(self)
		if parent is not None:
			try:
				from .. import capture

				capture.activateWindow(parent.GetHandle())
			except Exception:  # noqa: BLE001 - focus restoration is best effort
				pass


def _forget(window) -> None:
	global _window
	if _window is window:
		_window = None


def showRewardWindow(parent=None) -> RewardWindow:
	"""Show the donation QR code full screen and return its window.

	Raises :class:`RewardAssetError` when the embedded image fails verification;
	the caller turns that into a spoken message.
	"""
	global _window
	if _window is not None:
		try:
			_window.Raise()
			_window._panel.SetFocus()
			return _window
		except Exception:  # noqa: BLE001 - a destroyed window is recreated
			_window = None
	image = loadImage()
	_window = RewardWindow(image, parent)
	return _window


def closeRewardWindow() -> None:
	"""Close the reward window if it is open (used on add-on unload)."""
	global _window
	window, _window = _window, None
	if window is not None:
		try:
			window._closed = True
			window.Destroy()
		except Exception:  # noqa: BLE001
			log.debug("subtitleOCR: could not close the reward window", exc_info=True)
