# -*- coding: utf-8 -*-
"""Install or uninstall the built subtitleOCR add-on for the current NVDA user."""

from __future__ import annotations

import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST_DIR = ROOT / "dist"
ADDON_ID = "subtitleOCR"
ADDONS_DIR = Path.home() / "AppData" / "Roaming" / "nvda" / "addons"


def _versionKey(path: Path) -> tuple:
	"""Sort ``subtitleOCR-<version>.nvda-addon`` numerically, not lexically."""
	stem = path.stem
	if "-" not in stem:
		return ()
	parts = stem.split("-", 1)[1].split(".")
	key = []
	for part in parts:
		digits = "".join(ch for ch in part if ch.isdigit())
		key.append(int(digits) if digits else 0)
	return tuple(key)


def find_package() -> Path:
	packages = sorted(DIST_DIR.glob(f"{ADDON_ID}-*.nvda-addon"), key=_versionKey)
	if not packages:
		raise SystemExit("No built add-on found. Run tools/build.py first.")
	return packages[-1]


def install() -> None:
	package = find_package()
	target = ADDONS_DIR / ADDON_ID
	if target.exists():
		shutil.rmtree(target)
	target.mkdir(parents=True)
	with zipfile.ZipFile(package) as archive:
		archive.extractall(target)
	print(f"Installed {package.name} to {target}")
	print("Restart NVDA to load the add-on.")


def uninstall() -> None:
	target = ADDONS_DIR / ADDON_ID
	if not target.exists():
		print(f"{target} is not installed")
		return
	shutil.rmtree(target)
	print(f"Removed {target}")
	print("Restart NVDA to unload the add-on.")


if __name__ == "__main__":
	if "--uninstall" in sys.argv:
		uninstall()
	else:
		install()
