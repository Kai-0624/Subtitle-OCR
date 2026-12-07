# -*- coding: utf-8 -*-
# A part of the subtitleOCR add-on for NVDA.
# This file is covered by the GNU General Public License, version 2 or later.

"""Model based factory for the recognition pipeline.

There is no user visible notion of an "engine" any more: the add-on offers a
flat list of :class:`~..modelPacks.Model` objects and creates the code that
runs the selected model.  The model and the GPU preference are global
settings, so creating an engine reads them from the configuration every time.
"""

from __future__ import annotations

import addonHandler

from . import base
from . import onnx_ppocr
from . import vendor
from . import windows_ocr
from .. import config as cfg
from .. import modelPacks

addonHandler.initTranslation()

__all__ = [
	"Engine",
	"EngineError",
	"EngineUnavailable",
	"OcrLine",
	"OcrResult",
	"createEngine",
	"currentModelId",
	"modelAvailability",
	"availableModelIds",
	"nextModel",
	"vendor",
	"windows_ocr",
	"onnx_ppocr",
]


def currentModelId() -> str:
	"""Return the model the add-on is configured to use."""
	return modelPacks.getPack(cfg.get("modelPack", modelPacks.DEFAULT_PACK)).id


def createEngine(scheme: dict | None = None) -> base.Engine:
	"""Create and configure the recogniser for the selected model."""
	model = modelPacks.getPack(cfg.get("modelPack", modelPacks.DEFAULT_PACK))
	if model.isWindows:
		engine: base.Engine = windows_ocr.WindowsOcrEngine()
	else:
		engine = onnx_ppocr.OnnxPpocrEngine()
	engine.configure(dict(scheme or {}))
	return engine


def modelAvailability(identifier: str, customDir: str | None = None) -> tuple[bool, str]:
	"""Cheap availability check for one model."""
	model = modelPacks.getPack(identifier)
	if model.isWindows:
		return windows_ocr.WindowsOcrEngine().isAvailable()
	instance = onnx_ppocr.OnnxPpocrEngine()
	instance.configure(
		{
			"modelPack": model.id,
			"customModelDir": cfg.get("customModelDir", "") if customDir is None else customDir,
		},
	)
	try:
		usable, reason = instance.isAvailable()
	finally:
		instance.close()
	return usable, reason


def availableModelIds() -> list[str]:
	"""Return the ids of the models that can be used right now."""
	result: list[str] = []
	for model in modelPacks.MODELS:
		usable, _reason = modelAvailability(model.id)
		if usable:
			result.append(model.id)
	return result


def nextModel(current: str | None = None) -> str:
	"""Return the next usable model after ``current`` in the catalogue order."""
	usable = availableModelIds()
	if not usable:
		return modelPacks.getPack(current).id
	currentId = modelPacks.getPack(current).id
	if currentId not in usable:
		return usable[0]
	index = usable.index(currentId)
	return usable[(index + 1) % len(usable)]


def plannedRuntimeDescription(modelId: str | None = None) -> str:
	"""Describe how the selected model will run, without loading any model.

	The real device mix is measured when a recognition session prepares (see
	:meth:`..engines.onnx_ppocr.OnnxPpocrEngine.runtimeDescription`); this cheap
	answer is for the settings panel, which must not block NVDA while it is
	opened or saved.
	"""
	model = modelPacks.getPack(modelId or currentModelId())
	if model.isWindows:
		return _("CPU（Windows OCR 不使用显卡）")
	if cfg.gpuMode() == cfg.GPU_OFF:
		return _("CPU")
	try:
		providers = vendor.availableProviders()
	except vendor.VendorError:
		# The status line/re-detect button reports the real error; the planned
		# description must never raise while the settings panel is opening.
		return _("CPU")
	if "DmlExecutionProvider" in providers:
		return _("显卡加速（DirectML）")
	return _("CPU")
