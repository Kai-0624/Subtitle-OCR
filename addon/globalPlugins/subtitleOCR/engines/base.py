# -*- coding: utf-8 -*-
# A part of the subtitleOCR add-on for NVDA.
# This file is covered by the GNU General Public License, version 2 or later.

"""Recogniser protocol and result types shared by all models.

An *engine* here is only the code that runs a model; the add-on no longer
exposes engines as a user choice.  Users pick a model (see :mod:`..modelPacks`)
and the matching engine is created behind the scenes.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import addonHandler

from .. import dedup

addonHandler.initTranslation()


class EngineError(Exception):
	"""Raised when an engine cannot recognise the current image."""


class EngineUnavailable(EngineError):
	"""Raised when an engine's files or runtime are not available."""


@dataclass(frozen=True)
class OcrLine:
	"""One recognised text line.

	Coordinates are in the coordinate space of the image passed to
	``recognize`` (that is, relative to the captured region), not in screen
	pixels.
	"""

	text: str
	left: int
	top: int
	width: int
	height: int
	score: float = 1.0

	@property
	def right(self) -> int:
		return self.left + self.width

	@property
	def bottom(self) -> int:
		return self.top + self.height

	def normalizedText(self) -> str:
		return self.text.strip()


@dataclass
class OcrResult:
	modelId: str
	lines: list[OcrLine] = field(default_factory=list)
	durationMs: float = 0.0
	#: Non-fatal notes shown in the log (for example a CPU fallback).
	notes: list[str] = field(default_factory=list)

	def joinText(self, separator: str = "space") -> str:
		return dedup.joinLines([line.text for line in self.lines], separator)

	def confidence(self) -> float:
		"""Length-weighted mean confidence of the recognised text (0..1)."""
		total = 0
		weighted = 0.0
		for line in self.lines:
			text = line.text.strip()
			if not text:
				continue
			total += len(text)
			weighted += max(0.0, min(1.0, float(line.score or 0.0))) * len(text)
		return weighted / total if total else 0.0

	def isBlank(self) -> bool:
		return not any(line.text.strip() for line in self.lines)


class Engine:
	"""Base class for recognisers.

	Engines are used from a single worker thread.  ``prepare`` may block
	(loading models, warming up) and ``recognize`` is synchronous; ``cancel``
	is called from another thread and must be cheap and thread safe.
	"""

	#: Identifier of the model this engine runs (see :mod:`..modelPacks`).
	modelId: str = ""

	def isAvailable(self) -> tuple[bool, str]:
		"""Return ``(usable, reason)`` for the current configuration."""
		return True, ""

	def configure(self, scheme: dict) -> None:
		"""Apply per-scheme recognition settings before ``prepare``."""

	def setCaptureSize(self, width: int, height: int) -> None:
		"""Tell the engine the pixel size of the capture region, if known.

		Engines may use this to prepare device specific resources before the
		first frame (the DirectML detector compiles its graph for the exact
		input shape).  The default does nothing.
		"""

	def prepare(self) -> None:
		"""Load models and warm up.  Raises ``EngineUnavailable`` on failure."""

	def recognize(self, pixels, imageInfo) -> OcrResult:
		raise NotImplementedError

	def cancel(self) -> None:
		"""Request cancellation of an in-flight recognition."""

	def close(self) -> None:
		"""Release models and other resources."""

	def describe(self) -> str:
		"""Return the user facing model name (never an engine or device)."""
		from .. import modelPacks

		return modelPacks.label(self.modelId)

	def runtimeDescription(self) -> str:
		"""Describe which device actually runs this engine.

		Used by the settings panel and the log to show whether "GPU
		acceleration" really takes effect; the default is the CPU.
		"""
		return _("CPU")
