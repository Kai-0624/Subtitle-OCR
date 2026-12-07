# -*- coding: utf-8 -*-
"""Build the subtitleOCR NVDA add-on.

Usage:
    python tools/build.py
    python tools/build.py --no-catalogs

The script compiles the gettext catalogs and packs ``addon`` into
``dist/subtitleOCR-<version>.nvda-addon``.
"""

from __future__ import annotations

import argparse
import gettext
import hashlib
import io
import json
import re
import struct
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ADDON_DIR = ROOT / "addon"
DIST_DIR = ROOT / "dist"
MANIFEST = ADDON_DIR / "manifest.ini"
PLUGIN_DIR = ADDON_DIR / "globalPlugins" / "subtitleOCR"
sys.path.insert(0, str(Path(__file__).resolve().parent))

EXCLUDED_SUFFIXES = (".pyc", ".po", ".log", ".part")
EXCLUDED_DIRS = {"__pycache__", ".git", ".cache", ".pytest_cache"}


def parse_po(path: Path) -> dict[str, str]:
	entries: dict[str, str] = {}
	current: dict[str, str] = {}
	key: str | None = None

	def flush() -> None:
		if "msgid" in current and "msgstr" in current:
			entries[current["msgid"]] = current["msgstr"]
		current.clear()

	for raw_line in path.read_text(encoding="utf-8").splitlines():
		line = raw_line.strip()
		if not line:
			flush()
			key = None
			continue
		if line.startswith("#"):
			continue
		match = re.match(r'^(msgid|msgstr)\s+"(.*)"$', line)
		if match:
			key = match.group(1)
			current[key] = _unescape(match.group(2))
			continue
		match = re.match(r'^"(.*)"$', line)
		if match and key:
			current[key] += _unescape(match.group(1))
			continue
	flush()
	return entries


def _unescape(text: str) -> str:
	return (
		text.replace(r"\\", "\\")
		.replace(r"\"", '"')
		.replace(r"\n", "\n")
		.replace(r"\t", "\t")
	)


def compile_mo(entries: dict[str, str]) -> bytes:
	items = sorted(entries.items())
	count = len(items)
	header_size = 7 * 4
	original_table_offset = header_size
	translation_table_offset = original_table_offset + 8 * count
	strings_offset = translation_table_offset + 8 * count

	original_blob = bytearray()
	original_table: list[tuple[int, int]] = []
	for msgid, _ in items:
		encoded = msgid.encode("utf-8")
		original_table.append((len(encoded), strings_offset + len(original_blob)))
		original_blob += encoded + b"\0"

	translation_blob = bytearray()
	translation_table: list[tuple[int, int]] = []
	for _, msgstr in items:
		encoded = msgstr.encode("utf-8")
		translation_table.append((len(encoded), strings_offset + len(original_blob) + len(translation_blob)))
		translation_blob += encoded + b"\0"

	out = bytearray()
	out += struct.pack(
		"<7I",
		0x950412DE,
		0,
		count,
		original_table_offset,
		translation_table_offset,
		0,
		strings_offset,
	)
	for length, offset in original_table:
		out += struct.pack("<2I", length, offset)
	for length, offset in translation_table:
		out += struct.pack("<2I", length, offset)
	out += original_blob
	out += translation_blob
	return bytes(out)


def build_catalogs() -> list[Path]:
	built: list[Path] = []
	for po in sorted(ADDON_DIR.glob("locale/*/LC_MESSAGES/*.po")):
		entries = parse_po(po)
		mo = compile_mo(entries)
		catalog = gettext.GNUTranslations(io.BytesIO(mo))
		non_empty = [key for key in entries if key]
		if non_empty:
			msgid = non_empty[0]
			if catalog.gettext(msgid) != entries[msgid]:
				raise RuntimeError(f"catalog round-trip failed for {po}")
		mo_path = po.with_suffix(".mo")
		mo_path.write_bytes(mo)
		built.append(mo_path)
		print(f"compiled {mo_path.relative_to(ROOT)} ({len(entries)} entries)")
	return built


def read_manifest_field(field: str) -> str:
	for line in MANIFEST.read_text(encoding="utf-8").splitlines():
		if line.strip().startswith(field) and "=" in line:
			return line.split("=", 1)[1].strip().strip('"')
	raise RuntimeError(f"{field} not found in manifest")


def collect_files() -> list[Path]:
	files: list[Path] = []
	for path in sorted(ADDON_DIR.rglob("*")):
		if path.is_dir():
			continue
		if any(part in EXCLUDED_DIRS for part in path.parts):
			continue
		if path.suffix in EXCLUDED_SUFFIXES:
			continue
		files.append(path)
	return files


def report_assets() -> None:
	vendor = PLUGIN_DIR / "_vendor"
	models = PLUGIN_DIR / "models"
	for label, path in (("vendor", vendor), ("models", models)):
		if not path.exists():
			print(f"WARNING: {label} directory missing ({path}); the bundled engine will be unavailable")
			continue
		size = sum(item.stat().st_size for item in path.rglob("*") if item.is_file())
		print(f"{label}: {size / 1048576:.1f} MB")


def verify_license_assets() -> None:
	"""Refuse to build a package without the licences it redistributes."""
	required = (
		(ADDON_DIR / "COPYING.txt", "GNU GENERAL PUBLIC LICENSE", "Version 2"),
		(ADDON_DIR / "LICENSES" / "Apache-2.0.txt", "Apache License", "Version 2.0"),
	)
	problems: list[str] = []
	for path, first, second in required:
		if not path.is_file():
			problems.append(f"missing licence file: {path.relative_to(ROOT)}")
			continue
		text = path.read_text(encoding="utf-8", errors="replace")
		if first not in text or second not in text:
			problems.append(f"unexpected licence text: {path.relative_to(ROOT)}")
	if problems:
		for problem in problems:
			print(f"ERROR: {problem}", file=sys.stderr)
		raise SystemExit(1)
	print("licence assets: verified")


def build_addon() -> Path:
	name = read_manifest_field("name")
	version = read_manifest_field("version")
	DIST_DIR.mkdir(parents=True, exist_ok=True)
	target = DIST_DIR / f"{name}-{version}.nvda-addon"
	files = collect_files()
	with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
		for path in files:
			archive.write(path, path.relative_to(ADDON_DIR).as_posix())
	print(f"built {target.relative_to(ROOT)} ({target.stat().st_size / 1048576:.1f} MB, {len(files)} files)")
	return target


def verify_reward_asset() -> None:
	"""Fail the build if the embedded donation image no longer matches reward.png."""
	import embed_reward

	problems = embed_reward.check()
	if problems:
		for problem in problems:
			print(f"ERROR: reward asset: {problem}", file=sys.stderr)
		raise SystemExit(1)
	print("reward asset: verified")


def verify_vendor_manifest() -> None:
	"""Fail the build unless the shipped models match their recorded digests.

	``vendor_manifest.json`` is written by ``tools/fetch_vendor.py`` and records
	where every model file came from and what its SHA-256 is.  Checking it here
	catches a stale, partial or manually replaced model directory before it is
	packaged (0.9.4 shipped an unlisted PP-OCRv3 directory, which this would
	have rejected).
	"""
	manifestPath = PLUGIN_DIR / "vendor_manifest.json"
	try:
		record = json.loads(manifestPath.read_text(encoding="utf-8"))
	except (OSError, ValueError) as error:
		print(f"ERROR: vendor manifest: cannot read {manifestPath}: {error}", file=sys.stderr)
		raise SystemExit(1)
	recorded = record.get("models") if isinstance(record, dict) else None
	problems: list[str] = []
	if not isinstance(recorded, dict) or not recorded:
		problems.append("vendor_manifest.json lists no models")
		recorded = {}
	modelsDir = PLUGIN_DIR / "models"
	for packId, files in recorded.items():
		if not isinstance(files, dict):
			problems.append(f"{packId}: malformed manifest entry")
			continue
		packDir = modelsDir / packId
		if not packDir.is_dir():
			problems.append(f"missing model directory: {packId}")
			continue
		for name, info in files.items():
			path = packDir / name
			if not path.is_file():
				problems.append(f"missing model file: {packId}/{name}")
				continue
			if path.stat().st_size != info.get("bytes"):
				problems.append(
					f"{packId}/{name}: size {path.stat().st_size} != {info.get('bytes')}",
				)
			digest = hashlib.sha256(path.read_bytes()).hexdigest()
			if digest != info.get("sha256"):
				problems.append(f"{packId}/{name}: SHA-256 does not match the manifest")
		extra = sorted(
			item.name
			for item in packDir.iterdir()
			if item.is_file() and item.name not in files
		)
		if extra:
			problems.append(f"{packId}: files not recorded in the manifest: {extra}")
	if modelsDir.is_dir():
		actual = {item.name for item in modelsDir.iterdir() if item.is_dir()}
		for name in sorted(actual - set(recorded)):
			problems.append(f"models directory contains a pack with no manifest entry: {name}")
	if problems:
		for problem in problems:
			print(f"ERROR: vendor manifest: {problem}", file=sys.stderr)
		raise SystemExit(1)
	print("vendor manifest: verified")


def main() -> int:
	parser = argparse.ArgumentParser(description="Build the subtitleOCR add-on")
	parser.add_argument("--no-catalogs", action="store_true", help="skip .po compilation")
	args = parser.parse_args()
	if not MANIFEST.is_file():
		print(f"manifest not found: {MANIFEST}", file=sys.stderr)
		return 1
	report_assets()
	verify_vendor_manifest()
	verify_reward_asset()
	verify_license_assets()
	if not args.no_catalogs:
		build_catalogs()
	build_addon()
	return 0


if __name__ == "__main__":
	raise SystemExit(main())
