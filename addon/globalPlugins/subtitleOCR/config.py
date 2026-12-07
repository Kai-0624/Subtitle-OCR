# -*- coding: utf-8 -*-
# A part of the subtitleOCR add-on for NVDA.
# This file is covered by the GNU General Public License, version 2 or later.

"""Configuration schema and typed accessors.

All values live in the ``subtitleOCR`` section of NVDA's configuration.
Recognition schemes (profiles) are stored separately in a JSON file; see
:mod:`schemes`.

The recognition model and the GPU preference are deliberately *global*
settings: there is only one recognition pipeline, and every scheme uses it.
Choosing a model therefore always means the same thing, everywhere, and a
change takes effect immediately.
"""

from __future__ import annotations

import addonHandler
import config
import globalVars
from logHandler import log

addonHandler.initTranslation()

CONF_SECTION = "subtitleOCR"

#: Set once when the configuration section cannot be read, so the log explains
#: why settings appear not to persist instead of silently dropping them.
_sectionWarningLogged = False

#: GPU acceleration preference (global).  ``auto`` uses the graphics card when
#: the bundled runtime supports it and falls back to the CPU otherwise,
#: ``on`` requires the graphics card, ``off`` always uses the CPU.
GPU_AUTO = "auto"
GPU_ON = "on"
GPU_OFF = "off"
GPU_MODES = (GPU_AUTO, GPU_ON, GPU_OFF)

INTERRUPT_REPLACE = "replace"
INTERRUPT_QUEUE = "queue"
INTERRUPT_SILENT = "silent"
INTERRUPT_MODES = (INTERRUPT_REPLACE, INTERRUPT_QUEUE, INTERRUPT_SILENT)

#: Kept for the migration of configuration files written by older versions,
#: which stored a per-scheme "engine" and "provider".
LEGACY_ENGINE_WINDOWS = "windowsOcr"
LEGACY_ENGINE_ONNX = "onnxPpocr"

#: Model packs that older releases offered and later releases removed.  A
#: profile that still selects one of them is moved to the default model once.
REMOVED_MODEL_PACKS = frozenset({"ppocr_v3"})

confspec = {
	"modelPack": "string(default='ppocr_v5')",
	"customModelDir": "string(default='')",
	"gpuMode": f"string(default='{GPU_AUTO}')",
	"windowsLanguage": "string(default='')",
	"refreshIntervalMs": "integer(default=300, min=150, max=3000)",
	"changeThresholdPct": "integer(default=30, min=0, max=100)",
	"stableFrames": "integer(default=2, min=1, max=5)",
	"minChars": "integer(default=2, min=0, max=20)",
	"forceAfterMs": "integer(default=600, min=0, max=5000)",
	"repeatWindowS": "integer(default=8, min=1, max=60)",
	"ocrHoldMs": "integer(default=600, min=0, max=5000)",
	"tuningVersion": "integer(default=1, min=1, max=999)",
	"settingsVersion": "integer(default=1, min=1, max=999)",
	"interruptMode": f"string(default='{INTERRUPT_REPLACE}')",
	"ignorePunctuation": "boolean(default=true)",
	"ignoreWhitespace": "boolean(default=true)",
	"ignoreCase": "boolean(default=true)",
	"livePreview": "boolean(default=true)",
	"pauseWhenBackground": "boolean(default=true)",
	"preferWgc": "boolean(default=false)",
	"lowMemoryMode": "boolean(default=false)",
	"memoryLimitMb": "integer(default=1200, min=400, max=8192)",
	"threads": "integer(default=0, min=0, max=16)",
	"detLimitSide": "integer(default=960, min=480, max=1600)",
	"pickPaddingVerticalPx": "integer(default=10, min=0, max=200)",
	"pickPaddingHorizontalPx": "integer(default=15, min=0, max=200)",
	"debugLog": "boolean(default=false)",
	"disableScreenCurtain": "boolean(default=true)",
	# The magnifier repaints the screen, so a capture made while it runs shows
	# the zoomed desktop instead of the video.  Like the screen curtain it is
	# switched off for the duration of a session and restored afterwards.
	"disableMagnifier": "boolean(default=true)",
	"highlightColourPreset": "string(default='yellow')",
	"highlightThickness": "integer(default=2, min=1, max=24)",
	"highlightOutlineThickness": "integer(default=6, min=0, max=24)",
	"highlightLineThickness": "integer(default=2, min=1, max=24)",
	"activeSchemeId": "string(default='')",
}

config.conf.spec[CONF_SECTION] = confspec


def _section():
	global _sectionWarningLogged
	try:
		return config.conf[CONF_SECTION]
	except Exception:  # noqa: BLE001 - a missing section must not break the add-on
		# A missing section should never break the add-on (for example after a
		# failed profile migration); fall back to the defaults.  Writes through
		# setValue() are lost in this state, so log it once instead of silently
		# pretending the settings were saved.
		if not _sectionWarningLogged:
			_sectionWarningLogged = True
			log.warning(
				"subtitleOCR: configuration section is unavailable; settings will not persist",
				exc_info=True,
			)
		return {}


def get(name: str, fallback=None):
	return _section().get(name, fallback)


def setValue(name: str, value) -> None:
	_section()[name] = value


def intValue(name: str, fallback: int, minimum: int | None = None, maximum: int | None = None) -> int:
	"""Read an integer setting, clamped to a safe range."""
	try:
		value = int(get(name, fallback))
	except (TypeError, ValueError):
		value = fallback
	if minimum is not None:
		value = max(minimum, value)
	if maximum is not None:
		value = min(maximum, value)
	return value


def pickPadding() -> tuple[int, int]:
	"""Return the padding around a picked subtitle line, as ``(vertical, horizontal)`` pixels.

	The padding is global rather than per scheme: it describes how much blank
	space the recogniser should see around the lettering, which depends on the
	video and on the user's eyes, not on the region.
	"""
	return (
		intValue("pickPaddingVerticalPx", 10, 0, 200),
		intValue("pickPaddingHorizontalPx", 15, 0, 200),
	)


def debugLogEnabled() -> bool:
	return bool(get("debugLog", False))


def gpuMode() -> str:
	"""Return the global GPU preference, tolerating an unknown stored value."""
	mode = str(get("gpuMode", GPU_AUTO) or GPU_AUTO)
	return mode if mode in GPU_MODES else GPU_AUTO


def migrate() -> bool:
	"""Give existing users the new defaults once.

	Version 0.7.0 changed the defaults from 15 % / 1 frame to 30 % / 2 frames.
	The old settings panel wrote those keys while the tracker read the scheme,
	so a stored 15/1 was almost certainly the untouched default rather than a
	deliberate choice; only those two values are moved, so a tuned threshold or
	frame count stays.  Version 0.9.3 shortened the default cadence: 300 ms
	instead of 400 ms between frames, and 600 ms instead of 900 ms for the
	maximum wait and for the OCR hold while a subtitle does not change.  A
	stored value is only moved when it still equals the old default, so any
	deliberate choice survives.  The speech mode is deliberately left alone
	because a stored "queue" may be a real preference.  Explicit per-scheme
	values are handled separately in :mod:`schemes`.

	Version 0.9.5 removed the PP-OCRv3 pack; an installation that still selects
	it is moved to the default model (see :func:`_migrateRemovedModels`).
	"""
	changed = False
	if intValue("tuningVersion", 1, 1, 999) < 2:
		# The old defaults were 15 % and 1 frame.  Move only values that still
		# equal those defaults: a threshold or frame count the user tuned must
		# survive the upgrade, as the docstring of :func:`migrate` promises.
		if intValue("changeThresholdPct", 30, 0, 100) == 15:
			setValue("changeThresholdPct", 30)
		if intValue("stableFrames", 2, 1, 5) == 1:
			setValue("stableFrames", 2)
		setValue("tuningVersion", 2)
		changed = True
	if intValue("tuningVersion", 2, 1, 999) < 3:
		if intValue("refreshIntervalMs", 300, 150, 3000) == 400:
			setValue("refreshIntervalMs", 300)
		if intValue("forceAfterMs", 600, 0, 5000) == 900:
			setValue("forceAfterMs", 600)
		if intValue("ocrHoldMs", 600, 0, 5000) == 900:
			setValue("ocrHoldMs", 600)
		setValue("tuningVersion", 3)
		changed = True
	if _migrateEngineSettings():
		changed = True
	if _migrateRemovedModels():
		changed = True
	if _migrateRemovedSpeechMode():
		changed = True
	return changed


def _migrateEngineSettings() -> bool:
	"""Fold the removed engine/provider settings into model + GPU settings.

	Older versions let the user pick an engine ("Windows OCR" or the bundled
	PP-OCR) together with a device ("auto"/"cpu"/"dml") and stored per-scheme
	models.  The add-on now has a single model choice and one global GPU
	preference, so the old values are translated once here.  Scheme files are
	migrated in :mod:`schemes`.
	"""
	from . import modelPacks

	if intValue("settingsVersion", 1, 1, 999) >= 2:
		return False
	section = _section()
	legacyEngine = section.get("defaultEngine")
	legacyProvider = section.get("defaultProvider")
	model = str(get("modelPack", modelPacks.DEFAULT_PACK) or modelPacks.DEFAULT_PACK)
	if legacyEngine == LEGACY_ENGINE_WINDOWS:
		model = modelPacks.WINDOWS_ID
	if not modelPacks.isValidPack(model):
		model = modelPacks.DEFAULT_PACK
	setValue("modelPack", model)
	gpu = GPU_AUTO
	if legacyProvider == "dml":
		gpu = GPU_ON
	elif legacyProvider == "cpu":
		gpu = GPU_OFF
	# Only translate when the new setting has never been written; a value the
	# user has already chosen with the new panel always wins.
	if "gpuMode" not in section:
		setValue("gpuMode", gpu)
	setValue("settingsVersion", 2)
	return True


def _migrateRemovedModels() -> bool:
	"""Move a user off a model that a later version removed.

	PP-OCRv3 ("百度OCR 3.0") was removed in 0.9.5: it is less accurate than
	PP-OCRv4 and slower than the OCR built into Windows.  A profile that still
	selects it would otherwise report an unavailable model, so the selection is
	translated once to the default model; the panel and recognition agree.
	"""
	from . import modelPacks

	version = intValue("settingsVersion", 1, 1, 999)
	model = str(get("modelPack", modelPacks.DEFAULT_PACK) or modelPacks.DEFAULT_PACK)
	changed = False
	if version < 3:
		# Models that existed in earlier releases but were removed later.  The
		# sixth generation was briefly removed in 0.8.0 and added back in 0.9.4,
		# so only v3 is mapped here.
		if model in REMOVED_MODEL_PACKS:
			setValue("modelPack", modelPacks.DEFAULT_PACK)
		setValue("settingsVersion", 3)
		changed = True
	if not modelPacks.isValidPack(model):
		setValue("modelPack", modelPacks.DEFAULT_PACK)
		changed = True
	return changed


def _migrateRemovedSpeechMode() -> bool:
	"""Move a profile off the removed braille-only speech mode once.

	Braille output is not offered any more (the switch was removed because this
	release does not target braille displays).  A stored "silent" would leave
	the user with no output at all, so it is translated to "replace"; the value
	itself stays in :data:`INTERRUPT_MODES` so an old profile still validates.
	"""
	if intValue("settingsVersion", 1, 1, 999) >= 4:
		return False
	if str(get("interruptMode", INTERRUPT_REPLACE) or "") == INTERRUPT_SILENT:
		setValue("interruptMode", INTERRUPT_REPLACE)
	setValue("settingsVersion", 4)
	return True


def configDirectory():
	"""Return the directory where the add-on stores its own data files."""
	try:
		import os

		base = globalVars.appArgs.configPath
	except Exception:
		base = None
	if not base:
		return None
	import os

	path = os.path.join(base, "subtitleOCR")
	try:
		os.makedirs(path, exist_ok=True)
	except OSError:
		return None
	return path
