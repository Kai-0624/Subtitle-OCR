# -*- coding: utf-8 -*-
# A part of the subtitleOCR add-on for NVDA.
# This file is covered by the GNU General Public License, version 2 or later.

"""Recognition schemes (profiles) and their JSON persistence.

A scheme bundles everything that influences *where* and *how often* the add-on
recognises text for one kind of video: region, refresh interval, de-duplication
settings and speech behaviour.  The recognition model and the GPU preference
are global settings (see :mod:`config`), so every scheme uses the same model.

Schemes are stored in ``<configDir>/subtitleOCR/schemes.json`` so that they
survive NVDA restarts and are independent of NVDA configuration profiles.
"""

from __future__ import annotations

import json
import os
import shutil
import time
import uuid
from pathlib import Path

import addonHandler
from logHandler import log

from . import config as cfg
from . import geometry
from . import modelPacks

addonHandler.initTranslation()

SCHEMA_VERSION = 6
MAX_SCHEMES = 100
#: Refuse absurdly large scheme files: a corrupt or hostile file must not make
#: NVDA read hundreds of megabytes at startup.  A full store is a few hundred
#: kilobytes at most.
MAX_FILE_BYTES = 512 * 1024

#: Suffix appended to the name of a temporary scheme.  Temporary schemes hold
#: "what the user is trying right now": the first edit made to any permanent
#: scheme (region, engine, ...) is written into a copy of it instead of
#: changing the permanent scheme.  Exactly one temporary scheme exists at a
#: time; it can be saved as a permanent scheme from the scheme manager.
TEMPORARY_SUFFIX = "（临时）"

#: Names created by version 1 of the add-on.  They are replaced by the new
#: region based presets so that existing installations get the better set
#: without losing any user created scheme.
LEGACY_PRESET_NAMES = frozenset(
	{
		"窗口底部字幕",
		"窗口底部字幕（内置引擎 / CPU）",
		"窗口底部字幕（内置引擎 / 显卡）",
		"整窗字幕（显示器基准）",
	},
)


class SchemeError(Exception):
	"""Raised when a scheme or a schemes file is invalid."""


def _newId() -> str:
	return uuid.uuid4().hex[:16]


def _clampInt(value, default: int, minimum: int, maximum: int) -> int:
	try:
		number = int(value)
	except (TypeError, ValueError):
		return default
	return max(minimum, min(maximum, number))


def defaultScheme(
	name: str | None = None,
	basis: str = geometry.BASIS_WINDOW,
	region=None,
) -> dict:
	return {
		"id": _newId(),
		"name": name or _("新方案"),
		"basis": basis if basis in geometry.BASES else geometry.BASIS_WINDOW,
		"region": geometry.normalizeRegion(region or geometry.DEFAULT_REGION),
		"detLimitSide": 960,
		"refreshIntervalMs": cfg.intValue("refreshIntervalMs", 300, 150, 3000),
		"changeThresholdPct": cfg.intValue("changeThresholdPct", 30, 0, 100),
		"stableFrames": cfg.intValue("stableFrames", 2, 1, 5),
		"minChars": cfg.intValue("minChars", 2, 0, 20),
		"interruptMode": cfg.get("interruptMode", cfg.INTERRUPT_REPLACE),
		"braille": False,
		"ignoreRegex": "",
		"temporary": False,
		"baseId": "",
	}


def legacyModelId(raw) -> str | None:
	"""Return the model a pre-5 scheme referred to, if it can be told.

	Versions before 0.8.0 stored an ``engine`` (``windowsOcr`` or
	``onnxPpocr``) and a ``modelPack`` per scheme.  The model is a global
	setting now, so the active scheme's choice is carried over once.  Model
	packs that were removed later are mapped to the current default, so a scheme
	file written by an old release cannot resurrect them.
	"""
	if not isinstance(raw, dict):
		return None
	engine = raw.get("engine")
	if engine == cfg.LEGACY_ENGINE_WINDOWS:
		return modelPacks.WINDOWS_ID
	pack = str(raw.get("modelPack") or "")
	if pack in cfg.REMOVED_MODEL_PACKS:
		return modelPacks.DEFAULT_PACK
	if pack and modelPacks.isValidPack(pack):
		return pack
	return None


def normalizeScheme(raw, fallbackName: str | None = None) -> dict:
	"""Validate an arbitrary mapping and return a complete scheme dict."""
	if not isinstance(raw, dict):
		raise SchemeError("scheme must be an object")
	scheme = defaultScheme(name=fallbackName or str(raw.get("name") or _("新方案")))
	scheme["id"] = str(raw.get("id") or _newId())
	name = str(raw.get("name") or "").strip()
	if name:
		scheme["name"] = name[:80]
	basis = raw.get("basis")
	if basis in geometry.BASES:
		scheme["basis"] = basis
	scheme["region"] = geometry.normalizeRegion(raw.get("region"))
	scheme["detLimitSide"] = _clampInt(raw.get("detLimitSide"), 960, 480, 1600)
	scheme["refreshIntervalMs"] = _clampInt(
		raw.get("refreshIntervalMs"), cfg.intValue("refreshIntervalMs", 300, 150, 3000), 150, 3000,
	)
	scheme["changeThresholdPct"] = _clampInt(
		raw.get("changeThresholdPct"), cfg.intValue("changeThresholdPct", 30, 0, 100), 0, 100,
	)
	scheme["stableFrames"] = _clampInt(raw.get("stableFrames"), cfg.intValue("stableFrames", 2, 1, 5), 1, 5)
	scheme["minChars"] = _clampInt(raw.get("minChars"), cfg.intValue("minChars", 2, 0, 20), 0, 20)
	if raw.get("interruptMode") in cfg.INTERRUPT_MODES:
		scheme["interruptMode"] = raw["interruptMode"]
	# Braille output is not offered in this release, so a scheme that still asks
	# for the removed "braille only" mode would be silent forever; normalise it
	# to normal speech and never write to a display.
	if scheme["interruptMode"] == cfg.INTERRUPT_SILENT:
		scheme["interruptMode"] = cfg.INTERRUPT_REPLACE
	scheme["braille"] = False
	scheme["ignoreRegex"] = str(raw.get("ignoreRegex") or "")[:500]
	scheme["temporary"] = bool(raw.get("temporary", False))
	scheme["baseId"] = str(raw.get("baseId") or "")[:32]
	if scheme["temporary"] and not scheme["baseId"]:
		# A temporary scheme without a base is still usable, but it can no longer
		# be reverted; keep it valid rather than dropping the user's work.
		scheme["baseId"] = ""
	return scheme


def describeScheme(scheme: dict) -> str:
	percents = geometry.regionPercents(scheme.get("region"))
	# Translators: Announcement of the current recognition scheme.
	return _("{name}，区域 左 {left}% 上 {top}% 宽 {width}% 高 {height}%").format(
		name=scheme.get("name") or "",
		left=percents["left"],
		top=percents["top"],
		width=percents["width"],
		height=percents["height"],
	)


DEFAULT_PRESET_INDEX = 2


def _presets() -> list[dict]:
	# Translators: Name of a preset recognition scheme covering the lower half of the window.
	bottomHalf = _("窗口下 1/2")
	# Translators: Name of a preset recognition scheme covering the lower third of the window.
	bottomThird = _("窗口下 1/3")
	# Translators: Name of a preset recognition scheme covering the lower quarter of the window.
	bottomQuarter = _("窗口下 1/4")
	# Translators: Name of a preset recognition scheme covering the whole screen.
	wholeScreen = _("整个屏幕")
	return [
		defaultScheme(
			name=bottomHalf,
			basis=geometry.BASIS_WINDOW,
			region={"left": 0.0, "top": 0.5, "width": 1.0, "height": 0.5},
		),
		defaultScheme(
			name=bottomThird,
			basis=geometry.BASIS_WINDOW,
			region={"left": 0.0, "top": 0.6667, "width": 1.0, "height": 0.3333},
		),
		defaultScheme(
			name=bottomQuarter,
			basis=geometry.BASIS_WINDOW,
			region={"left": 0.0, "top": 0.75, "width": 1.0, "height": 0.25},
		),
		defaultScheme(
			name=wholeScreen,
			basis=geometry.BASIS_SCREEN,
			region={"left": 0.0, "top": 0.0, "width": 1.0, "height": 1.0},
		),
	]


class SchemeStore:
	"""Loads, edits and saves the recognition schemes."""

	def __init__(self, path: Path | None):
		self.path = Path(path) if path else None
		self.schemes: list[dict] = []
		self.activeId = ""
		self.loadError: str | None = None
		self.migrated = False
		#: Model the active scheme used before models became global.  The plugin
		#: copies this into the configuration once, so existing users keep the
		#: model they were actually recognising with.
		self.legacyModel: str | None = None
		#: Custom model directory found in a pre-5 scheme file, if any.
		self.legacyCustomDir: str = ""
		#: Path of the backup written when the scheme file could not be read.
		self.corruptBackup: str = ""

	# -- lifecycle ---------------------------------------------------------
	@classmethod
	def load(cls, directory) -> "SchemeStore":
		path = Path(directory) / "schemes.json" if directory else None
		store = cls(path)
		store._load()
		return store

	def _load(self) -> None:
		if self.path is None or not self.path.is_file():
			self._resetToPresets()
			return
		try:
			if self.path.stat().st_size > MAX_FILE_BYTES:
				raise SchemeError("schemes file is too large")
			payload = json.loads(self.path.read_text(encoding="utf-8"))
			schemes = payload.get("schemes", [])
			if not isinstance(schemes, list) or not schemes:
				raise SchemeError("schemes list is empty")
			validated = []
			legacyModels: dict[str, str] = {}
			legacyCustomDirs: dict[str, str] = {}
			for raw in schemes[:MAX_SCHEMES]:
				try:
					validated.append(normalizeScheme(raw))
				except SchemeError:
					continue
				if isinstance(raw, dict):
					model = legacyModelId(raw)
					if model:
						legacyModels[validated[-1]["id"]] = model
					customDir = str(raw.get("customModelDir") or "").strip()
					if customDir:
						legacyCustomDirs[validated[-1]["id"]] = customDir
			if not validated:
				raise SchemeError("no valid scheme")
			schema = int(payload.get("schema") or 1)
			oldActive = str(payload.get("activeSchemeId") or "")
			if schema < 4:
				# The old defaults (15% / 1 frame) were what users saw when the
				# settings panel failed to reach the tracker.  Move only
				# untouched values; keep explicit per-scheme tuning.
				self.migrated = True
				for item in validated:
					if item.get("changeThresholdPct") == 15:
						item["changeThresholdPct"] = cfg.intValue("changeThresholdPct", 30, 0, 100)
					if item.get("stableFrames") == 1:
						item["stableFrames"] = cfg.intValue("stableFrames", 2, 1, 5)
			if schema < 2:
				# Version 1 shipped four presets that mostly differed by engine,
				# not by region.  Replace them with the region presets but keep
				# every scheme the user created.
				self.migrated = True
				custom = [item for item in validated if item["name"] not in LEGACY_PRESET_NAMES]
				presets = _presets()
				self.schemes = presets + custom
				if any(item["id"] == oldActive for item in custom):
					self.activeId = oldActive
				else:
					self.activeId = presets[DEFAULT_PRESET_INDEX]["id"]
			else:
				if schema < 6:
					# 0.9.3 shortened the default refresh interval from 400 ms
					# to 300 ms.  Schemes still holding the old default follow
					# it; a value the user tuned in the scheme editor is kept.
					self.migrated = True
					default = cfg.intValue("refreshIntervalMs", 300, 150, 3000)
					for item in validated:
						if item.get("refreshIntervalMs") == 400:
							item["refreshIntervalMs"] = default
				self.schemes = validated
				self.activeId = (
					oldActive if any(item["id"] == oldActive for item in validated) else validated[0]["id"]
				)
			if schema < SCHEMA_VERSION:
				self.migrated = True
				self.legacyModel = legacyModels.get(self.activeId)
				self.legacyCustomDir = legacyCustomDirs.get(self.activeId, "")
			self._enforceSingleTemporary()
			self.loadError = None
		except Exception as error:  # noqa: BLE001 - any malformed file must not break NVDA startup
			self.loadError = str(error)
			backup = self.path.with_name(f"schemes.corrupt-{int(time.time())}.json")
			try:
				shutil.copyfile(self.path, backup)
				self.corruptBackup = str(backup)
				# Remove the corrupt original before saving: save() keeps the
				# previous file as schemes.json.bak, and that good backup must
				# not be replaced by the corrupt bytes.
				try:
					self.path.unlink()
				except OSError:
					pass
			except OSError:
				self.corruptBackup = ""
			self._resetToPresets()
			self.migrated = True
			# Persist the reset: otherwise the corrupt file is read, backed up
			# and reset again on every start, and the user's next edits may be
			# lost.  The backup above keeps the original bytes for recovery.
			try:
				if not self.save():
					log.warning("subtitleOCR: could not persist the reset scheme file")
			except Exception:  # noqa: BLE001 - saving is best effort here
				log.debug("subtitleOCR: persisting the reset scheme file failed", exc_info=True)

	def _enforceSingleTemporary(self) -> None:
		"""Keep at most one temporary scheme after loading or importing."""
		seen = False
		for scheme in self.schemes:
			if not scheme.get("temporary"):
				continue
			if seen:
				# A second temporary scheme cannot be used; keep its content but
				# make it permanent instead of deleting the user's work.
				scheme["temporary"] = False
				scheme["baseId"] = ""
			else:
				seen = True

	def _resetToPresets(self) -> None:
		self.schemes = _presets()
		if self.schemes:
			index = min(DEFAULT_PRESET_INDEX, len(self.schemes) - 1)
			self.activeId = self.schemes[index]["id"]
		else:
			self.activeId = ""

	def save(self) -> bool:
		if self.path is None:
			return False
		try:
			self.path.parent.mkdir(parents=True, exist_ok=True)
			payload = {
				"schema": SCHEMA_VERSION,
				"activeSchemeId": self.activeId,
				"schemes": self.schemes,
			}
			temporary = self.path.with_suffix(".json.tmp")
			temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
			if self.path.is_file():
				try:
					shutil.copyfile(self.path, self.path.with_suffix(".json.bak"))
				except OSError:
					pass
			os.replace(temporary, self.path)
			return True
		except OSError:
			return False

	# -- queries -----------------------------------------------------------
	def __len__(self) -> int:
		return len(self.schemes)

	def get(self, schemeId: str) -> dict | None:
		for scheme in self.schemes:
			if scheme["id"] == schemeId:
				return scheme
		return None

	def active(self) -> dict | None:
		scheme = self.get(self.activeId)
		if scheme is None and self.schemes:
			scheme = self.schemes[0]
			self.activeId = scheme["id"]
		return scheme

	def indexOf(self, schemeId: str) -> int:
		for index, scheme in enumerate(self.schemes):
			if scheme["id"] == schemeId:
				return index
		return -1

	def uniqueName(self, base: str, excludeId: str | None = None) -> str:
		names = {scheme["name"] for scheme in self.schemes if scheme["id"] != excludeId}
		if base not in names:
			return base
		for number in range(2, 1000):
			candidate = f"{base} {number}"
			if candidate not in names:
				return candidate
		return base

	def presetFor(self, schemeId: str) -> dict | None:
		"""Return the built-in preset with the same name as ``schemeId``, if any."""
		scheme = self.get(schemeId)
		if scheme is None:
			return None
		name = scheme.get("name") or ""
		for preset in _presets():
			if preset["name"] == name:
				return preset
		return None

	def restorePresetRegion(self, schemeId: str) -> bool:
		"""Restore the official region of a built-in preset.

		Older versions edited presets in place, so a preset could end up holding
		a hand-picked box and look inaccurate.  This is deliberately a manual
		action in the scheme manager: the polluted region may be the user's only
		copy of their work.
		"""
		preset = self.presetFor(schemeId)
		scheme = self.get(schemeId)
		if preset is None or scheme is None:
			return False
		scheme["basis"] = preset["basis"]
		scheme["region"] = dict(preset["region"])
		return True

	# -- mutations ---------------------------------------------------------
	def setActive(self, schemeId: str) -> dict | None:
		scheme = self.get(schemeId)
		if scheme is None:
			return None
		self.activeId = schemeId
		return scheme

	def temporary(self) -> dict | None:
		"""Return the single temporary scheme, if any."""
		for scheme in self.schemes:
			if scheme.get("temporary"):
				return scheme
		return None

	def beginTemporary(self, base: dict | None) -> dict | None:
		"""Create (or reuse) the temporary copy of ``base`` and activate it.

		The permanent scheme is never modified: the first edit writes into a
		copy named "<base name>（临时）".  Only one temporary scheme exists, so a
		new base replaces the previous temporary one.
		"""
		if base is None:
			return None
		if base.get("temporary"):
			# Editing the temporary scheme never creates another one.
			self.activeId = base["id"]
			return base
		existing = self.temporary()
		if existing is not None:
			if existing.get("baseId") == base.get("id"):
				self.activeId = existing["id"]
				return existing
			self.schemes.remove(existing)
		clone = normalizeScheme(base)
		clone["id"] = _newId()
		baseName = str(base.get("name") or _("新方案"))
		if baseName.endswith(TEMPORARY_SUFFIX):
			baseName = baseName[: -len(TEMPORARY_SUFFIX)]
		clone["name"] = self.uniqueName(baseName + TEMPORARY_SUFFIX)
		clone["temporary"] = True
		clone["baseId"] = str(base.get("id") or "")
		index = self.indexOf(base.get("id") or "")
		self.schemes.insert(index + 1 if index >= 0 else len(self.schemes), clone)
		while len(self.schemes) > MAX_SCHEMES:
			# Never drop the scheme that was just created.
			candidate = next((item for item in reversed(self.schemes) if item is not clone), None)
			if candidate is None:
				break
			self.schemes.remove(candidate)
		self.activeId = clone["id"]
		return clone

	def promoteTemporary(self, name: str | None = None) -> dict | None:
		"""Turn the temporary scheme into a permanent one."""
		temp = self.temporary()
		if temp is None:
			return None
		baseName = str(temp.get("name") or _("新方案"))
		if baseName.endswith(TEMPORARY_SUFFIX):
			baseName = baseName[: -len(TEMPORARY_SUFFIX)]
		temp["name"] = self.uniqueName((name or baseName).strip()[:80] or baseName, excludeId=temp["id"])
		temp["temporary"] = False
		temp["baseId"] = ""
		return temp

	def revertTemporary(self) -> dict | None:
		"""Reset the temporary scheme to the settings of its base scheme."""
		temp = self.temporary()
		if temp is None:
			return None
		base = self.get(str(temp.get("baseId") or ""))
		if base is None:
			return None
		snapshot = normalizeScheme(base)
		for key, value in snapshot.items():
			if key in ("id", "temporary", "baseId"):
				continue
			temp[key] = value
		return temp

	def removeTemporary(self) -> bool:
		"""Delete the temporary scheme, keeping a valid active scheme."""
		temp = self.temporary()
		if temp is None:
			return False
		index = self.indexOf(temp["id"])
		baseId = str(temp.get("baseId") or "")
		if baseId and self.get(baseId) is not None:
			replacementId = baseId
		elif self.schemes[index - 1] is not temp:
			replacementId = self.schemes[index - 1]["id"]
		elif index + 1 < len(self.schemes):
			replacementId = self.schemes[index + 1]["id"]
		else:
			replacementId = ""
		self.schemes.remove(temp)
		if self.activeId == temp["id"]:
			self.activeId = replacementId
		return True

	def add(self, scheme: dict) -> dict:
		scheme = normalizeScheme(scheme)
		scheme["temporary"] = False
		scheme["baseId"] = ""
		scheme["name"] = self.uniqueName(scheme["name"])
		while any(item["id"] == scheme["id"] for item in self.schemes):
			scheme["id"] = _newId()
		self.schemes.append(scheme)
		if len(self.schemes) > MAX_SCHEMES:
			self.schemes = self.schemes[:MAX_SCHEMES]
		return scheme

	def duplicate(self, schemeId: str) -> dict | None:
		scheme = self.get(schemeId)
		if scheme is None:
			return None
		clone = normalizeScheme(scheme)
		clone["id"] = _newId()
		clone["temporary"] = False
		clone["baseId"] = ""
		baseName = scheme["name"]
		if baseName.endswith(TEMPORARY_SUFFIX):
			baseName = baseName[: -len(TEMPORARY_SUFFIX)]
		clone["name"] = self.uniqueName(baseName + _(" 副本"))
		index = self.indexOf(schemeId)
		self.schemes.insert(index + 1, clone)
		return clone

	def rename(self, schemeId: str, name: str) -> bool:
		scheme = self.get(schemeId)
		name = (name or "").strip()[:80]
		if scheme is None or not name:
			return False
		scheme["name"] = self.uniqueName(name)
		return True

	def delete(self, schemeId: str) -> bool:
		if len(self.schemes) <= 1:
			return False
		index = self.indexOf(schemeId)
		if index < 0:
			return False
		removed = self.schemes.pop(index)
		if self.activeId == removed["id"]:
			replacement = self.schemes[min(index, len(self.schemes) - 1)]
			self.activeId = replacement["id"]
		return True

	def move(self, schemeId: str, delta: int) -> bool:
		index = self.indexOf(schemeId)
		if index < 0:
			return False
		target = index + int(delta)
		if target < 0 or target >= len(self.schemes):
			return False
		self.schemes[index], self.schemes[target] = self.schemes[target], self.schemes[index]
		return True

	def cycle(self, delta: int = 1, includeTemporary: bool = True) -> dict | None:
		"""Activate the next/previous scheme.

		``includeTemporary`` is used by the region editor's "模式" item; the
		temporary scheme is normally part of the list so the user can return to
		their current experiment.
		"""
		candidates = [
			scheme for scheme in self.schemes if includeTemporary or not scheme.get("temporary")
		]
		if not candidates:
			return None
		current = self.active()
		index = -1
		if current is not None:
			index = next((i for i, scheme in enumerate(candidates) if scheme["id"] == current["id"]), -1)
		if index < 0 and current is not None:
			# The active scheme is not among the candidates (a temporary scheme
			# while cycling permanent ones): continue next to its position.
			position = self.indexOf(current["id"])
			before = [
				(candidateIndex, self.indexOf(scheme["id"]))
				for candidateIndex, scheme in enumerate(candidates)
				if self.indexOf(scheme["id"]) < position
			]
			index = max(before)[0] if before else len(candidates) - 1
		index = (index + (1 if delta >= 0 else -1)) % len(candidates)
		self.activeId = candidates[index]["id"]
		return candidates[index]

	# -- import / export ---------------------------------------------------
	def exportTo(self, path) -> None:
		payload = {
			"schema": SCHEMA_VERSION,
			"exportedBy": "subtitleOCR",
			"activeSchemeId": self.activeId,
			"schemes": self.schemes,
		}
		Path(path).write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

	def importFrom(self, path) -> list[dict]:
		source = Path(path)
		try:
			if source.stat().st_size > MAX_FILE_BYTES:
				raise SchemeError("schemes file is too large")
		except OSError as error:
			raise SchemeError(str(error)) from error
		payload = json.loads(source.read_text(encoding="utf-8"))
		if isinstance(payload, dict):
			rawSchemes = payload.get("schemes", [])
		elif isinstance(payload, list):
			rawSchemes = payload
		else:
			raise SchemeError("unsupported schemes file")
		if not isinstance(rawSchemes, list):
			raise SchemeError("unsupported schemes file")
		imported: list[dict] = []
		# Bound the number of entries parsed as well as the number imported, so
		# a file listing millions of schemes cannot stall NVDA.
		rawSchemes = rawSchemes[: MAX_SCHEMES * 2]
		for raw in rawSchemes:
			if len(self.schemes) >= MAX_SCHEMES:
				break
			try:
				scheme = normalizeScheme(raw)
			except SchemeError:
				continue
			scheme["id"] = _newId()
			# A temporary scheme belongs to the machine it was created on; an
			# imported one starts as a normal scheme.
			scheme["temporary"] = False
			scheme["baseId"] = ""
			scheme["name"] = self.uniqueName(scheme["name"])
			self.schemes.append(scheme)
			imported.append(scheme)
		if not imported:
			raise SchemeError("no valid scheme in file")
		return imported
