# -*- coding: utf-8 -*-
# A part of the subtitleOCR add-on for NVDA.
# This file is covered by the GNU General Public License, version 2 or later.

"""Cheap visual fingerprint of the subtitle area.

The video behind a subtitle changes constantly, so an 8x8 brightness signature
of the whole region says "changed" on almost every frame.  That is why the old
loop ran OCR again and again although the subtitle itself was still the same.

This module samples a small grid of cells and keeps two masks that are typical
for burned-in subtitles:

* ``bright`` - cells containing a bright pixel (white or yellow lettering),
* ``ink``    - cells with strong local contrast (letter strokes and outlines).

Both masks are stored as Python integers, so comparing two frames is a couple
of ``bit_count`` operations.  A subtitle change moves many bits; video motion
mostly moves the ``ink`` bits while the ``bright`` mask stays put, which is why
the two masks are weighted differently.
"""

from __future__ import annotations

import ctypes
from dataclasses import dataclass

CELLS_X = 64
CELLS_Y = 16
#: Sample offsets inside each cell (fractions of the cell size).
SAMPLE_OFFSETS = (0.25, 0.5, 0.75)
#: A cell is "bright" when one of its samples reaches this luminance.
BRIGHT_LEVEL = 170
#: A cell is "ink" when the local luminance range reaches this value.
CONTRAST_LEVEL = 55

#: Only near-identical bright masks count as "same subtitle".  Video motion
#: behind a subtitle mostly moves the ink mask; the bright mask tracks the
#: lettering itself.  The ink tolerance therefore stays wider than the bright
#: one, but a new line still changes the bright mask enough to force OCR.
#: In a 45-case synthetic probe, two different lines changed the bright mask
#: by at least 1 %, while the same lettering changed by 0 %.
DEFAULT_BRIGHT_TOLERANCE = 0.005
DEFAULT_INK_TOLERANCE = 0.10


@dataclass(frozen=True)
class Fingerprint:
	"""Two bit masks describing where the subtitle's ink is."""

	bright: int
	ink: int
	cells: int
	width: int
	height: int

	def brightChange(self, other: "Fingerprint") -> float:
		return _maskChange(self.bright, other.bright, self.cells)

	def inkChange(self, other: "Fingerprint") -> float:
		return _maskChange(self.ink, other.ink, self.cells)

	def isSameSubtitle(
		self,
		other: "Fingerprint | None",
		brightTolerance: float = DEFAULT_BRIGHT_TOLERANCE,
		inkTolerance: float = DEFAULT_INK_TOLERANCE,
	) -> bool:
		"""Whether ``other`` still shows the same subtitle."""
		if other is None or other.cells != self.cells:
			return False
		return (
			self.brightChange(other) <= brightTolerance
			and self.inkChange(other) <= inkTolerance
		)


def _maskChange(first: int, second: int, cells: int) -> float:
	if not cells:
		return 0.0
	return (first ^ second).bit_count() / float(cells)


def build(grid, width: int, height: int, cellsX: int = CELLS_X, cellsY: int = CELLS_Y) -> Fingerprint:
	"""Sample a captured RGBQUAD grid and return its subtitle fingerprint."""
	width = max(1, int(width))
	height = max(1, int(height))
	cellsX = max(1, min(cellsX, width))
	cellsY = max(1, min(cellsY, height))
	address = ctypes.addressof(grid)
	pixel = ctypes.cast(address, ctypes.POINTER(ctypes.c_ubyte))

	bright = 0
	ink = 0
	bit = 0
	stepX = width / float(cellsX)
	stepY = height / float(cellsY)
	for cellY in range(cellsY):
		top = int(cellY * stepY)
		bottom = max(top + 1, int((cellY + 1) * stepY))
		for cellX in range(cellsX):
			left = int(cellX * stepX)
			right = max(left + 1, int((cellX + 1) * stepX))
			low = 255
			high = 0
			for offsetY in SAMPLE_OFFSETS:
				y = min(height - 1, top + int((bottom - top) * offsetY))
				row = y * width
				for offsetX in SAMPLE_OFFSETS:
					x = min(width - 1, left + int((right - left) * offsetX))
					base = (row + x) * 4
					# Use the strongest channel: white text is bright in all
					# channels, yellow text in red and green, blue text in blue.
					value = max(pixel[base], pixel[base + 1], pixel[base + 2])
					if value > high:
						high = value
					if value < low:
						low = value
			if high >= BRIGHT_LEVEL:
				bright |= 1 << bit
			if high - low >= CONTRAST_LEVEL:
				ink |= 1 << bit
			bit += 1
	return Fingerprint(bright=bright, ink=ink, cells=bit, width=width, height=height)
