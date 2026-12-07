# -*- coding: utf-8 -*-
# A part of the subtitleOCR add-on for NVDA.
# This file is covered by the GNU General Public License, version 2 or later.

"""Pure geometry helpers for the recognition region.

A region is a mapping with ``left``, ``top``, ``width`` and ``height`` values
between 0 and 1, relative to a *basis* rectangle (the client area of the target
window, or the monitor that contains it).  Everything here is free of NVDA
imports so that it can be unit tested outside of NVDA.
"""

from __future__ import annotations

from dataclasses import dataclass

REGION_KEYS = ("left", "top", "width", "height")
BASIS_WINDOW = "window"
BASIS_SCREEN = "screen"
BASES = (BASIS_WINDOW, BASIS_SCREEN)

DEFAULT_REGION = {"left": 0.05, "top": 0.76, "width": 0.90, "height": 0.20}
MIN_PIXEL_WIDTH = 16
MIN_PIXEL_HEIGHT = 8
MIN_FRACTION = 0.002


@dataclass(frozen=True)
class Rect:
	"""A rectangle in physical screen pixels."""

	x: int
	y: int
	width: int
	height: int

	@property
	def right(self) -> int:
		return self.x + self.width

	@property
	def bottom(self) -> int:
		return self.y + self.height

	@property
	def area(self) -> int:
		return max(0, self.width) * max(0, self.height)

	def is_empty(self) -> bool:
		return self.width <= 0 or self.height <= 0

	def as_tuple(self) -> tuple[int, int, int, int]:
		return (self.x, self.y, self.width, self.height)

	def clipped(self, outer: "Rect") -> "Rect":
		left = max(self.x, outer.x)
		top = max(self.y, outer.y)
		right = min(self.right, outer.right)
		bottom = min(self.bottom, outer.bottom)
		return Rect(left, top, max(0, right - left), max(0, bottom - top))

	def inflated(self, margin: int) -> "Rect":
		return Rect(self.x - margin, self.y - margin, self.width + 2 * margin, self.height + 2 * margin)

	def translated(self, dx: int, dy: int) -> "Rect":
		return Rect(self.x + dx, self.y + dy, self.width, self.height)

	def intersects(self, other: "Rect") -> bool:
		return (
			self.x < other.right
			and other.x < self.right
			and self.y < other.bottom
			and other.y < self.bottom
		)

	def union(self, other: "Rect") -> "Rect":
		"""Return the smallest rectangle that contains both rectangles."""
		left = min(self.x, other.x)
		top = min(self.y, other.y)
		right = max(self.right, other.right)
		bottom = max(self.bottom, other.bottom)
		return Rect(left, top, right - left, bottom - top)


def normalizeRegion(region) -> dict:
	"""Return a validated copy of ``region`` with all keys clamped to 0..1."""
	out = dict(DEFAULT_REGION)
	if not isinstance(region, dict):
		return out
	for key in REGION_KEYS:
		try:
			out[key] = float(region.get(key, out[key]))
		except (TypeError, ValueError):
			out[key] = DEFAULT_REGION[key]
	out["left"] = min(max(out["left"], 0.0), 1.0 - MIN_FRACTION)
	out["top"] = min(max(out["top"], 0.0), 1.0 - MIN_FRACTION)
	out["width"] = min(max(out["width"], MIN_FRACTION), 1.0 - out["left"])
	out["height"] = min(max(out["height"], MIN_FRACTION), 1.0 - out["top"])
	return out


def regionIsUsable(region) -> bool:
	try:
		return float(region["width"]) > 0 and float(region["height"]) > 0
	except (KeyError, TypeError, ValueError):
		return False


def fractionsToPixels(
	region,
	basis: Rect,
	minWidth: int = MIN_PIXEL_WIDTH,
	minHeight: int = MIN_PIXEL_HEIGHT,
) -> Rect | None:
	"""Convert a fractional region into a pixel rectangle inside ``basis``."""
	if basis.is_empty():
		return None
	data = normalizeRegion(region)
	width = max(minWidth, int(round(data["width"] * basis.width)))
	height = max(minHeight, int(round(data["height"] * basis.height)))
	left = basis.x + int(round(data["left"] * basis.width))
	top = basis.y + int(round(data["top"] * basis.height))
	rect = Rect(left, top, width, height).clipped(basis)
	if rect.width < minWidth or rect.height < minHeight:
		return None
	return rect


def pixelsToFractions(rect: Rect, basis: Rect) -> dict:
	"""Convert a pixel rectangle back into fractions of ``basis``."""
	if basis.is_empty():
		return dict(DEFAULT_REGION)
	left = (rect.x - basis.x) / basis.width
	top = (rect.y - basis.y) / basis.height
	width = rect.width / basis.width
	height = rect.height / basis.height
	return normalizeRegion({"left": left, "top": top, "width": width, "height": height})


def clampRegionToBasis(region, basis: Rect) -> dict:
	rect = fractionsToPixels(region, basis)
	if rect is None:
		return dict(DEFAULT_REGION)
	return pixelsToFractions(rect, basis)


def regionPercents(region) -> dict:
	data = normalizeRegion(region)
	return {
		"left": round(data["left"] * 100, 1),
		"top": round(data["top"] * 100, 1),
		"width": round(data["width"] * 100, 1),
		"height": round(data["height"] * 100, 1),
		"right": round((data["left"] + data["width"]) * 100, 1),
		"bottom": round((data["top"] + data["height"]) * 100, 1),
	}


def mergeRegionEdges(current: dict, candidate: dict, edges: dict) -> dict:
	"""Merge selected edges of ``candidate`` into ``current``.

	``edges`` is a mapping such as ``{"top": True, "bottom": True, "left":
	False, "right": False}``.
	"""
	cur = normalizeRegion(current)
	cand = normalizeRegion(candidate)
	left = cand["left"] if edges.get("left") else cur["left"]
	top = cand["top"] if edges.get("top") else cur["top"]
	right = (cand["left"] + cand["width"]) if edges.get("right") else (cur["left"] + cur["width"])
	bottom = (cand["top"] + cand["height"]) if edges.get("bottom") else (cur["top"] + cur["height"])
	left, right = min(left, right), max(left, right)
	top, bottom = min(top, bottom), max(top, bottom)
	return normalizeRegion(
		{"left": left, "top": top, "width": max(right - left, MIN_FRACTION), "height": max(bottom - top, MIN_FRACTION)},
	)


def translateRegion(region, dx: float, dy: float) -> dict:
	"""Move the whole region by fractions of the basis, keeping it inside it."""
	data = normalizeRegion(region)
	left = min(max(0.0, data["left"] + float(dx)), 1.0 - data["width"])
	top = min(max(0.0, data["top"] + float(dy)), 1.0 - data["height"])
	return normalizeRegion(
		{"left": left, "top": top, "width": data["width"], "height": data["height"]},
	)


def shiftEdge(region, edge: str, delta: float) -> dict:
	"""Move one edge by ``delta``; positive values move it right or down.

	The opposite edge is never moved, and the region never becomes smaller than
	the minimum size, so a single edge can be dragged straight past the limit
	without flipping the rectangle.
	"""
	data = normalizeRegion(region)
	left = data["left"]
	top = data["top"]
	right = left + data["width"]
	bottom = top + data["height"]
	minimum = MIN_FRACTION * 2
	if edge == "top":
		top = min(max(0.0, top + delta), bottom - minimum)
	elif edge == "bottom":
		bottom = min(max(top + minimum, bottom + delta), 1.0)
	elif edge == "left":
		left = min(max(0.0, left + delta), right - minimum)
	elif edge == "right":
		right = min(max(left + minimum, right + delta), 1.0)
	else:
		return data
	return normalizeRegion(
		{"left": left, "top": top, "width": right - left, "height": bottom - top},
	)


def resizeRegion(region, axis: str, delta: float) -> dict:
	"""Grow or shrink one axis symmetrically around the region's centre.

	Positive ``delta`` makes the region bigger; both sides move outwards by the
	same amount.  When one side is already at the edge of the basis, the other
	side takes over the remaining growth, so the region still expands as far as
	possible instead of stopping early.
	"""
	data = normalizeRegion(region)
	left = data["left"]
	top = data["top"]
	right = left + data["width"]
	bottom = top + data["height"]
	if axis == "width":
		left, right = _resizeSpan(left, right, delta)
	elif axis == "height":
		top, bottom = _resizeSpan(top, bottom, delta)
	else:
		return data
	return normalizeRegion(
		{"left": left, "top": top, "width": right - left, "height": bottom - top},
	)


def _resizeSpan(lo: float, hi: float, delta: float) -> tuple[float, float]:
	minimum = MIN_FRACTION * 2
	size = hi - lo
	target = min(max(minimum, size + delta), 1.0)
	change = target - size
	if change >= 0.0:
		each = change / 2.0
		roomLo = lo
		roomHi = 1.0 - hi
		addLo = min(each, roomLo)
		addHi = min(each, roomHi)
		remaining = change - addLo - addHi
		if remaining > 0.0:
			extra = min(remaining, roomLo - addLo)
			addLo += extra
			remaining -= extra
		if remaining > 0.0:
			addHi += min(remaining, roomHi - addHi)
		return lo - addLo, hi + addHi
	each = (-change) / 2.0
	return lo + each, hi - each


def expandRegionPixels(region, basis, padX: int, padY: int) -> dict:
	"""Grow a region by a fixed number of pixels on every side.

	The whole-window picker adopts the box of one recognised subtitle line, and
	a box that touches the lettering cuts off ascenders, descenders and the
	anti-aliased edge of the glyphs; a little blank space around the text makes
	detection noticeably more reliable.  The padding is given in pixels and
	converted to fractions of ``basis`` so that it stays visually constant when
	the window is resized.
	"""
	data = normalizeRegion(region)
	width = getattr(basis, "width", 0) or 0
	height = getattr(basis, "height", 0) or 0
	if width <= 0 or height <= 0:
		return data
	padXFraction = max(0, int(padX)) / float(width)
	padYFraction = max(0, int(padY)) / float(height)
	left = max(0.0, data["left"] - padXFraction)
	top = max(0.0, data["top"] - padYFraction)
	right = min(1.0, data["left"] + data["width"] + padXFraction)
	bottom = min(1.0, data["top"] + data["height"] + padYFraction)
	return normalizeRegion(
		{
			"left": left,
			"top": top,
			"width": max(right - left, MIN_FRACTION),
			"height": max(bottom - top, MIN_FRACTION),
		},
	)


def inflateRegion(region, horizontalPct: float, verticalPctOfHeight: float) -> dict:
	"""Grow a region by percentages, clamped to the basis."""
	data = normalizeRegion(region)
	padX = data["width"] * max(0.0, horizontalPct) / 100.0
	padY = data["height"] * max(0.0, verticalPctOfHeight) / 100.0
	left = max(0.0, data["left"] - padX)
	top = max(0.0, data["top"] - padY)
	right = min(1.0, data["left"] + data["width"] + padX)
	bottom = min(1.0, data["top"] + data["height"] + padY)
	return normalizeRegion(
		{"left": left, "top": top, "width": max(right - left, MIN_FRACTION), "height": max(bottom - top, MIN_FRACTION)},
	)


def intersectFractions(region, basisRegion: dict) -> dict:
	"""Intersect two fractional regions (both relative to the same basis)."""
	a = normalizeRegion(region)
	b = normalizeRegion(basisRegion)
	left = max(a["left"], b["left"])
	top = max(a["top"], b["top"])
	right = min(a["left"] + a["width"], b["left"] + b["width"])
	bottom = min(a["top"] + a["height"], b["top"] + b["height"])
	if right <= left or bottom <= top:
		return dict(DEFAULT_REGION)
	return normalizeRegion({"left": left, "top": top, "width": right - left, "height": bottom - top})
