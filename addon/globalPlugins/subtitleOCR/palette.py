# -*- coding: utf-8 -*-
# A part of the subtitleOCR add-on for NVDA.
# This file is covered by the GNU General Public License, version 2 or later.

"""Named high-contrast colours for the highlight rectangle.

The settings offer one labelled choice instead of RGB sliders: picking good
colours is hard without sight, and the same sixteen vivid colours work well
for low-vision users against typical video content.  Every preset is bright and
saturated; the black outline drawn by :mod:`highlight` keeps them readable on
light scenes as well.

This module is deliberately free of wx and NVDA geometry imports so the
palette can be checked by the offline unit tests.
"""

from __future__ import annotations

import addonHandler

addonHandler.initTranslation()

#: ``(setting value, spoken/visual label, RGB)`` in the order shown to users.
COLOUR_PRESETS = (
	("yellow", _("亮黄"), (255, 214, 0)),
	("lemon", _("柠檬黄"), (255, 242, 0)),
	("gold", _("金黄"), (255, 179, 0)),
	("orange", _("亮橙"), (255, 122, 0)),
	("red", _("亮红"), (255, 59, 48)),
	("rose", _("玫红"), (255, 45, 149)),
	("pink", _("亮粉"), (255, 105, 180)),
	("magenta", _("品红"), (255, 0, 255)),
	("purple", _("亮紫"), (177, 76, 255)),
	("blue", _("亮蓝"), (46, 125, 255)),
	("sky", _("天蓝"), (0, 191, 255)),
	("cyan", _("亮青"), (0, 255, 255)),
	("teal", _("青绿"), (0, 229, 160)),
	("green", _("亮绿"), (0, 255, 102)),
	("lime", _("荧光绿"), (124, 255, 0)),
	("white", _("白色"), (255, 255, 255)),
)

DEFAULT_PRESET = COLOUR_PRESETS[0][0]


def preset(key) -> tuple[str, str, tuple[int, int, int]]:
	"""Return the preset for ``key``, falling back to the default one."""
	text = str(key or "")
	for item in COLOUR_PRESETS:
		if item[0] == text:
			return item
	return COLOUR_PRESETS[0]


def presetColour(key) -> tuple[int, int, int]:
	return preset(key)[2]


def presetLabel(key) -> str:
	"""Return the spoken label of a preset.

	The "default" marker is added here rather than stored in the label, so it can
	never point at the wrong colour when the default changes.
	"""
	item = preset(key)
	if item[0] == DEFAULT_PRESET:
		# Translators: Appended to the label of the default highlight colour.
		return _("{name}（默认）").format(name=item[1])
	return item[1]


def presetIds() -> tuple[str, ...]:
	return tuple(item[0] for item in COLOUR_PRESETS)


def presetLabels() -> tuple[str, ...]:
	return tuple(presetLabel(item[0]) for item in COLOUR_PRESETS)
