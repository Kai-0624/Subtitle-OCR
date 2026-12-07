# -*- coding: utf-8 -*-
# A part of the subtitleOCR add-on for NVDA.
# This file is covered by the GNU General Public License, version 2 or later.

"""Lazy bootstrap for the bundled numpy / onnxruntime runtime.

Nothing here runs at add-on load time: numpy and onnxruntime are only imported
when the built-in OCR engine is used for the first time, so NVDA starts just as
fast as without the add-on.  The bundled packages live in ``_vendor`` next to
this package and are never added to the system Python path permanently.
"""

from __future__ import annotations

import importlib
import os
import sys
import threading
from pathlib import Path

import addonHandler

from .. import modelPacks

addonHandler.initTranslation()

PLUGIN_DIR = Path(__file__).resolve().parent.parent
VENDOR_DIR = PLUGIN_DIR / "_vendor"
MODELS_DIR = PLUGIN_DIR / "models"

_lock = threading.RLock()
_numpy = None
_onnxruntime = None
_error: str | None = None
_dll_handles: list = []


class VendorError(Exception):
	"""Raised when the bundled runtime cannot be loaded."""


def vendorPresent() -> bool:
	return (VENDOR_DIR / "numpy" / "__init__.py").is_file() and (
		VENDOR_DIR / "onnxruntime" / "__init__.py"
	).is_file()


def _ensureDllDirectories() -> None:
	"""Register the bundled DLL directories with the Windows loader.

	``os.add_dll_directory`` is the supported way to make a private runtime
	find its DLLs on Python 3.13, and unlike ``PATH`` it is not inherited by
	processes that other add-ons start.
	"""
	if _dll_handles:
		return
	candidates = (
		VENDOR_DIR,
		VENDOR_DIR / "numpy.libs",
		VENDOR_DIR / "onnxruntime" / "capi",
	)
	for candidate in candidates:
		if not candidate.is_dir():
			continue
		try:
			_dll_handles.append(os.add_dll_directory(str(candidate)))
		except (AttributeError, OSError):
			pass


def _moduleIsBundled(module) -> bool:
	path = getattr(module, "__file__", "") or ""
	if not path:
		return False
	try:
		return Path(path).resolve().is_relative_to(VENDOR_DIR.resolve())
	except (OSError, ValueError):
		return False


def _importBundled(name: str):
	"""Import ``name`` from ``_vendor`` without leaking the global ``sys.path``.

	NVDA runs every add-on in one Python process.  A permanent ``sys.path``
	entry would make every later ``import numpy`` in any add-on resolve to the
	bundled copy, so the path entry exists only for the duration of this import
	(the imported package keeps working through its own ``__path__``).
	"""
	existing = sys.modules.get(name)
	if existing is not None:
		if not _moduleIsBundled(existing):
			# Another add-on already imported a different build of this runtime.
			# Mixing it with the bundled DLLs can crash the process, so refuse
			# with an explanation instead of risking an access violation.
			raise VendorError(
				_("另一个插件已加载不同版本的 {name}，无法安全使用内置 OCR").format(name=name),
			)
		return existing
	path = str(VENDOR_DIR)
	inserted = path not in sys.path
	if inserted:
		sys.path.insert(0, path)
	try:
		return importlib.import_module(name)
	finally:
		if inserted:
			try:
				sys.path.remove(path)
			except ValueError:
				pass


def importNumpy():
	"""Import and cache the bundled numpy."""
	global _numpy, _error
	with _lock:
		if _numpy is not None:
			return _numpy
		if not vendorPresent():
			raise VendorError("bundled runtime is missing")
		_ensureDllDirectories()
		try:
			module = _importBundled("numpy")
		except VendorError:
			raise
		except Exception as error:  # noqa: BLE001 - report the real reason
			_error = f"numpy: {error}"
			raise VendorError(_error) from error
		_numpy = module
		return module


def importOrt():
	"""Import and cache the bundled onnxruntime."""
	global _onnxruntime, _error
	with _lock:
		if _onnxruntime is not None:
			return _onnxruntime
		if not vendorPresent():
			raise VendorError("bundled runtime is missing")
		_ensureDllDirectories()
		importNumpy()
		try:
			module = _importBundled("onnxruntime")
		except VendorError:
			raise
		except Exception as error:  # noqa: BLE001
			_error = f"onnxruntime: {error}"
			raise VendorError(_error) from error
		_onnxruntime = module
		return module


def availableProviders() -> list[str]:
	"""Return the execution providers of the bundled runtime.

	Raises :class:`VendorError` when the runtime cannot be loaded, so callers
	can report the real reason ("another add-on loaded a different numpy")
	instead of claiming that the graphics card is unsupported.
	"""
	ort = importOrt()
	return list(ort.get_available_providers())


def modelDirectory(pack: str, customDirectory: str = "") -> Path | None:
	"""Resolve the directory holding det.onnx / rec.onnx / dict.txt."""
	return modelPacks.directory(pack, customDirectory)


def status() -> dict:
	"""Return a small diagnostic mapping for the settings panel."""
	numpyPath = VENDOR_DIR / "numpy" / "__init__.py"
	ortPath = VENDOR_DIR / "onnxruntime" / "capi" / "onnxruntime.dll"
	model = modelDirectory(modelPacks.DEFAULT_PACK, "")
	try:
		providers = availableProviders()
	except VendorError:
		providers = []
	return {
		"vendorPresent": vendorPresent(),
		"numpy": numpyPath.is_file(),
		"onnxruntime": ortPath.is_file(),
		"models": model is not None,
		"modelPath": str(model) if model else "",
		"providers": providers,
		"error": _error or "",
	}


def reset() -> None:
	"""Forget cached modules (used by tests)."""
	global _numpy, _onnxruntime, _error
	with _lock:
		_numpy = None
		_onnxruntime = None
		_error = None
