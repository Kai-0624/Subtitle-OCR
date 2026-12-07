# -*- coding: utf-8 -*-
"""Check that the English catalog covers every translatable string.

The add-on keeps its source strings in Simplified Chinese and ships an English
catalog (``addon/locale/en/LC_MESSAGES/nvda-addon.po``).  NVDA loads the catalog
that matches its own interface language, so an English NVDA shows English
strings while a Chinese NVDA falls back to the source strings.

This tool extracts every ``_()`` literal from the plug-in sources, compares it
with the catalog, and verifies that a translation does not change the named
placeholders of its message.
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "addon" / "globalPlugins" / "subtitleOCR"
CATALOG = ROOT / "addon" / "locale" / "en" / "LC_MESSAGES" / "nvda-addon.po"
SKIP_PARTS = {"_vendor", "__pycache__"}
PLACEHOLDER = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")


def sourceStrings() -> dict[str, set[str]]:
	"""Return every translatable literal, mapped to the files using it."""
	found: dict[str, set[str]] = {}
	for path in sorted(PLUGIN.rglob("*.py")):
		if SKIP_PARTS & set(path.parts):
			continue
		tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
		for node in ast.walk(tree):
			if not isinstance(node, ast.Call):
				continue
			if not isinstance(node.func, ast.Name) or node.func.id not in ("_", "ngettext"):
				continue
			arguments = node.args[:1] if node.func.id == "_" else node.args[:2]
			for argument in arguments:
				if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
					found.setdefault(argument.value, set()).add(path.name)
	return found


def parsePo(path: Path) -> dict[str, str]:
	sys.path.insert(0, str(ROOT / "tools"))
	from build import parse_po

	return parse_po(path)


def placeholders(text: str) -> list[str]:
	return sorted(PLACEHOLDER.findall(text))


def check(catalogPath: Path = CATALOG) -> list[str]:
	problems: list[str] = []
	strings = sourceStrings()
	catalog = parsePo(catalogPath) if catalogPath.is_file() else {}
	for msgid in sorted(strings):
		if msgid not in catalog:
			problems.append(f"missing translation: {msgid!r} ({', '.join(sorted(strings[msgid]))})")
			continue
		msgstr = catalog[msgid]
		if not msgstr.strip():
			problems.append(f"empty translation: {msgid!r}")
		elif placeholders(msgid) != placeholders(msgstr):
			problems.append(f"placeholder mismatch: {msgid!r} -> {msgstr!r}")
	for msgid in sorted(catalog):
		if msgid and msgid not in strings:
			problems.append(f"unused translation: {msgid!r}")
	return problems


def main() -> int:
	problems = check()
	for problem in problems:
		print(problem)
	catalog = parsePo(CATALOG) if CATALOG.is_file() else {}
	print(
		f"catalog: {len(catalog)} entries, {len(sourceStrings())} source strings, "
		f"{len(problems)} problem(s)",
	)
	return 1 if problems else 0


if __name__ == "__main__":
	sys.exit(main())
