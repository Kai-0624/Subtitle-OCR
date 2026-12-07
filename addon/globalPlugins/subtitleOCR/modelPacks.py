# -*- coding: utf-8 -*-
# A part of the subtitleOCR add-on for NVDA.
# This file is covered by the GNU General Public License, version 2 or later.

"""The recognition models the add-on offers.

There is exactly one recognition pipeline and one model choice: the user picks
a model, and every recognition - the running loop, the region editor preview
and the whole-window pass - uses it.  A model is therefore either

* an ONNX model pack, a folder under ``models`` holding the same three files:

  ``det.onnx``
	Text detection (DBNet / PaddleOCR detector).
  ``rec.onnx``
	Text recognition (CTC recogniser).
  ``dict.txt``
	The character dictionary belonging to ``rec.onnx``.

* the text recogniser built into Windows (``contentRecog.uwpOcr``), which needs
  no model files at all, or

* a user supplied model folder with the same three files.

The three ONNX packs are Baidu's PaddleOCR models.  The short names shown to
users ("百度OCR 6.0", "百度OCR 5.0", "百度OCR 4.0") correspond to the PP-OCRv6,
PP-OCRv5 and PP-OCRv4 generations; the description of each model spells the
generation out, and ``tools/fetch_vendor.py`` records the exact upstream file
each pack was taken from.

The third generation (PP-OCRv3) was removed in 0.9.5: it is less accurate than
v4 and slower than the OCR built into Windows, so it had no reason to remain in
the list.  An installation that still had it selected is migrated to the
default model once, see :func:`..config.migrate`.

PP-OCRv6 runs through the same pipeline as the older packs: its recogniser also
takes 48 pixel high crops, and its 18710 output classes are the 18708 character
dictionary plus the CTC blank and the trailing space, exactly like v5.
"""

from __future__ import annotations

import addonHandler

addonHandler.initTranslation()

from pathlib import Path

MODELS_DIR = Path(__file__).resolve().parent / "models"

DET_FILE = "det.onnx"
REC_FILE = "rec.onnx"
DICT_FILE = "dict.txt"

#: A PaddleOCR / PP-OCR ONNX model pack.
KIND_ONNX = "onnx"
#: The OCR engine built into Windows.
KIND_WINDOWS = "windows"
#: A model folder supplied by the user.
KIND_CUSTOM = "custom"

#: Identifier of the Windows recogniser inside the flat model list.
WINDOWS_ID = "windowsOcr"
#: Identifier of the user supplied model folder.
CUSTOM_ID = "custom"


class Model:
	def __init__(
		self,
		identifier: str,
		label: str,
		detail: str,
		kind: str = KIND_ONNX,
		det: str = DET_FILE,
		rec: str = REC_FILE,
		dictionary: str = DICT_FILE,
		recommendedSide: int = 960,
	):
		self.id = identifier
		self.label = label
		self.detail = detail
		self.kind = kind
		self.det = det
		self.rec = rec
		self.dictionary = dictionary
		self.recommendedSide = recommendedSide

	@property
	def isWindows(self) -> bool:
		return self.kind == KIND_WINDOWS

	@property
	def isCustom(self) -> bool:
		return self.kind == KIND_CUSTOM

	@property
	def isOnnx(self) -> bool:
		return self.kind == KIND_ONNX

	@property
	def usesGpu(self) -> bool:
		"""Whether the global GPU preference applies to this model."""
		return not self.isWindows

	@property
	def directoryName(self) -> str:
		return self.id

	def files(self) -> tuple[str, str, str]:
		return (self.det, self.rec, self.dictionary)


MODELS: tuple[Model, ...] = (
	Model(
		"ppocr_v5",
		# Translators: Short name of the recommended OCR model.
		_("百度OCR 5.0"),
		# Translators: Description of an OCR model.
		_("百度飞桨 PP-OCRv5 离线模型。准确率高、速度较快，推荐使用。"),
		recommendedSide=960,
	),
	Model(
		"ppocr_v6",
		# Translators: Short name of the newest OCR model.
		_("百度OCR 6.0"),
		# Translators: Description of an OCR model.
		_(
			"百度飞桨 PP-OCRv6 离线模型。准确率与 5.0 相当、部分画面略好，"
			"但模型更大、速度约为 5.0 的六成，适合更看重准确率的电脑。",
		),
		recommendedSide=960,
	),
	Model(
		"ppocr_v4",
		# Translators: Short name of an OCR model.
		_("百度OCR 4.0"),
		# Translators: Description of an OCR model.
		_("百度飞桨 PP-OCRv4 离线模型。体积小、速度快，适合配置较低的电脑。"),
		recommendedSide=960,
	),
	Model(
		WINDOWS_ID,
		# Translators: Short name of the text recogniser built into Windows.
		_("Windows OCR"),
		# Translators: Description of the Windows OCR choice.
		_(
			"使用 Windows 10/11 自带的文字识别功能，无需模型文件，"
			"但需要系统安装对应的 OCR 语言包；不使用显卡加速。",
		),
		kind=KIND_WINDOWS,
	),
	Model(
		CUSTOM_ID,
		# Translators: Short name of the custom model directory option.
		_("自定义模型"),
		# Translators: Description of the custom model directory option.
		_("使用自行转换的模型目录，目录中需包含 det.onnx、rec.onnx 和 dict.txt。"),
		kind=KIND_CUSTOM,
	),
)

_BY_ID = {model.id: model for model in MODELS}

DEFAULT_PACK = "ppocr_v5"


def getPack(identifier: str | None) -> Model:
	"""Return the model definition, falling back to the default model."""
	if identifier and identifier in _BY_ID:
		return _BY_ID[identifier]
	return _BY_ID[DEFAULT_PACK]


def packIds() -> tuple[str, ...]:
	return tuple(model.id for model in MODELS)


def packLabels() -> list[str]:
	return [model.label for model in MODELS]


def packDetail(identifier: str) -> str:
	return getPack(identifier).detail


def label(identifier: str | None) -> str:
	"""Return the user facing name of a model."""
	return getPack(identifier).label


def isValidPack(identifier: str) -> bool:
	return identifier in _BY_ID


def isWindowsModel(identifier: str | None) -> bool:
	return getPack(identifier).isWindows


def missingFiles(identifier: str | None, customDirectory: str = "") -> list[str]:
	"""Return the model files that are absent for the selected pack.

	The resolver never silently substitutes another pack: running a model whose
	name does not match the announcement confused users.  Callers report the
	missing file names instead, and the user can switch models explicitly.
	"""
	model = getPack(identifier)
	if model.isWindows:
		return []
	if model.isCustom:
		if not customDirectory:
			return list(model.files())
		base = Path(customDirectory)
	else:
		base = MODELS_DIR / model.directoryName
	return [name for name in model.files() if not (base / name).is_file()]


def directory(identifier: str | None, customDirectory: str = "") -> Path | None:
	"""Resolve the folder holding a model's three model files.

	Returns ``None`` for a Windows model, an invalid custom directory or an
	incomplete built-in pack.  There is deliberately no fall back to another
	pack: that used to run a different model than the user selected while the
	UI still announced the selected one.
	"""
	model = getPack(identifier)
	if model.isWindows:
		return None
	if model.isCustom:
		if not customDirectory:
			return None
		path = Path(customDirectory)
	else:
		path = MODELS_DIR / model.directoryName
	if all((path / name).is_file() for name in model.files()):
		return path
	return None


def installedPacks() -> list[Model]:
	"""Return the ONNX packs whose three files are present."""
	result = []
	for model in MODELS:
		if model.isWindows or model.isCustom:
			continue
		path = MODELS_DIR / model.directoryName
		if all((path / name).is_file() for name in model.files()):
			result.append(model)
	return result
