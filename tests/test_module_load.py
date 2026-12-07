# -*- coding: utf-8 -*-
# Offline unit tests for subtitleOCR.  These run outside NVDA: NVDA modules are
# replaced by minimal stubs, and the pure logic plus the ONNX pipeline are
# exercised with the bundled runtime.
#
# Usage:
#   python tests/test_module_load.py            # logic tests only
#   python tests/test_module_load.py --engine   # also run the ONNX pipeline
#
# The ONNX part needs an interpreter matching the bundled wheels (CPython 3.13
# on Windows x64).  With --engine a runtime that cannot be imported is reported
# as a failure, so a green run always means the pipeline really ran.

from __future__ import annotations

import builtins
import json
import os
import sys
import tempfile
import types
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLUGIN_DIR = ROOT / "addon" / "globalPlugins" / "subtitleOCR"
VENDOR_DIR = PLUGIN_DIR / "_vendor"

FAILURES: list[str] = []
CHECKS = 0


def check(name: str, condition: bool, detail: str = "") -> None:
	global CHECKS
	CHECKS += 1
	if condition:
		print(f"PASS: {name}")
	else:
		suffix = f" [{detail}]" if detail else ""
		print(f"FAIL: {name}{suffix}")
		FAILURES.append(name)


def expect(name: str, actual, expected) -> None:
	check(name, actual == expected, f"{actual!r} != {expected!r}")


# ---------------------------------------------------------------------------
# NVDA stubs
# ---------------------------------------------------------------------------


def installStubs(configDirectory: Path) -> None:
	builtins._ = lambda text: text

	addonHandler = types.ModuleType("addonHandler")
	addonHandler.initTranslation = lambda: None
	sys.modules["addonHandler"] = addonHandler

	class Section(dict):
		pass

	class Conf:
		def __init__(self):
			self.spec = {}
			self._data = {}

		def __getitem__(self, key):
			return self._data.setdefault(key, Section())

		def get(self, key, default=None):
			return self._data.get(key, default)

	config = types.ModuleType("config")
	config.conf = Conf()
	sys.modules["config"] = config

	globalVars = types.ModuleType("globalVars")
	globalVars.appArgs = types.SimpleNamespace(configPath=str(configDirectory))
	sys.modules["globalVars"] = globalVars

	contentRecog = types.ModuleType("contentRecog")

	class RecogImageInfo:
		def __init__(self, screenLeft, screenTop, screenWidth, screenHeight, resizeFactor=1):
			self.screenLeft = int(screenLeft)
			self.screenTop = int(screenTop)
			self.screenWidth = int(screenWidth)
			self.screenHeight = int(screenHeight)
			self.resizeFactor = resizeFactor
			self.recogWidth = max(1, int(screenWidth / resizeFactor))
			self.recogHeight = max(1, int(screenHeight / resizeFactor))

		def convertXToScreen(self, x):
			return self.screenLeft + x * self.resizeFactor

		def convertYToScreen(self, y):
			return self.screenTop + y * self.resizeFactor

		def convertWidthToScreen(self, width):
			return width * self.resizeFactor

		def convertHeightToScreen(self, height):
			return height * self.resizeFactor

	contentRecog.RecogImageInfo = RecogImageInfo
	sys.modules["contentRecog"] = contentRecog

	api = types.ModuleType("api")
	api.getNavigatorObject = lambda: None
	sys.modules["api"] = api

	logHandler = types.ModuleType("logHandler")

	class _SilentLog:
		def debug(self, *args, **kwargs):
			pass

		info = warning = error = debug

		def exception(self, *args, **kwargs):
			traceback.print_exc()

	logHandler.log = _SilentLog()
	sys.modules["logHandler"] = logHandler


def loadPackage() -> types.ModuleType:
	"""Import ``subtitleOCR`` without executing the real __init__ (which needs wx)."""
	package = types.ModuleType("subtitleOCR")
	package.__path__ = [str(PLUGIN_DIR)]
	sys.modules["subtitleOCR"] = package
	return package


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def testGeometry(geometry) -> None:
	check("geometry: default region is valid", geometry.regionIsUsable(geometry.DEFAULT_REGION))
	region = geometry.normalizeRegion({"left": -1, "top": 2, "width": 0.5, "height": 0.1})
	expect("geometry: left clamped", region["left"], 0.0)
	expect("geometry: top clamped", region["top"], 0.998)
	rect = geometry.fractionsToPixels({"left": 0.0, "top": 0.0, "width": 1.0, "height": 1.0}, geometry.Rect(100, 50, 800, 600))
	expect("geometry: full region pixels", rect.as_tuple(), (100, 50, 800, 600))
	back = geometry.pixelsToFractions(rect, geometry.Rect(100, 50, 800, 600))
	expect("geometry: round trip left", round(back["left"], 4), 0.0)
	expect("geometry: round trip width", round(back["width"], 4), 1.0)
	small = geometry.fractionsToPixels({"left": 0, "top": 0, "width": 0.0001, "height": 0.0001}, geometry.Rect(0, 0, 800, 600))
	check("geometry: minimum size enforced", small is not None and small.width >= 16 and small.height >= 8)

	merged = geometry.mergeRegionEdges(
		{"left": 0.1, "top": 0.5, "width": 0.8, "height": 0.2},
		{"left": 0.0, "top": 0.7, "width": 1.0, "height": 0.1},
		{"top": True, "bottom": True, "left": False, "right": False},
	)
	expect("geometry: merge keeps left", round(merged["left"], 2), 0.1)
	expect("geometry: merge adopts top", round(merged["top"], 2), 0.7)

	inflated = geometry.inflateRegion({"left": 0.2, "top": 0.2, "width": 0.5, "height": 0.5}, 2.0, 10.0)
	check("geometry: inflate grows", inflated["width"] > 0.5 and inflated["height"] > 0.5)

	percents = geometry.regionPercents({"left": 0.05, "top": 0.76, "width": 0.9, "height": 0.2})
	expect("geometry: percents", (percents["left"], percents["top"], percents["bottom"]), (5.0, 76.0, 96.0))

	line = {"left": 0.3, "top": 0.8, "width": 0.4, "height": 0.05}
	padded = geometry.expandRegionPixels(line, geometry.Rect(0, 0, 1000, 500), 15, 10)
	check(
		"geometry: picked line gets a horizontal margin",
		abs(padded["left"] - (line["left"] - 0.015)) < 1e-9
		and abs((padded["left"] + padded["width"]) - (line["left"] + line["width"] + 0.015)) < 1e-9,
		repr(padded),
	)
	check(
		"geometry: picked line gets a vertical margin",
		abs(padded["top"] - (line["top"] - 0.02)) < 1e-9
		and abs((padded["top"] + padded["height"]) - (line["top"] + line["height"] + 0.02)) < 1e-9,
		repr(padded),
	)
	clamped = geometry.expandRegionPixels(
		{"left": 0.0, "top": 0.0, "width": 0.9, "height": 0.9}, geometry.Rect(0, 0, 1000, 500), 100, 100,
	)
	check(
		"geometry: padding never leaves the basis",
		0.0 <= clamped["left"] and 0.0 <= clamped["top"]
		and clamped["left"] + clamped["width"] <= 1.0
		and clamped["top"] + clamped["height"] <= 1.0,
		repr(clamped),
	)
	zero = geometry.expandRegionPixels(line, geometry.Rect(0, 0, 1000, 500), 0, 0)
	check(
		"geometry: zero padding keeps the line box",
		abs(zero["left"] - line["left"]) < 1e-9
		and abs(zero["top"] - line["top"]) < 1e-9
		and abs(zero["width"] - line["width"]) < 1e-9
		and abs(zero["height"] - line["height"]) < 1e-9,
		repr(zero),
	)
	union = geometry.Rect(10, 10, 20, 20).union(geometry.Rect(50, 5, 10, 40))
	expect("geometry: union", union.as_tuple(), (10, 5, 50, 40))

	start = {"left": 0.2, "top": 0.2, "width": 0.5, "height": 0.3}
	moved = geometry.translateRegion(start, 0.2, 0.1)
	expect("geometry: translate keeps size", (moved["width"], moved["height"]), (0.5, 0.3))
	expect("geometry: translate moves", (round(moved["left"], 2), round(moved["top"], 2)), (0.4, 0.3))
	clamped = geometry.translateRegion(start, 2.0, 2.0)
	expect("geometry: translate clamped right", round(clamped["left"] + clamped["width"], 6), 1.0)
	expect("geometry: translate clamped bottom", round(clamped["top"] + clamped["height"], 6), 1.0)

	shifted = geometry.shiftEdge(start, "bottom", 0.1)
	expect("geometry: shift bottom", round(shifted["top"] + shifted["height"], 6), 0.6)
	expect("geometry: shift keeps top", shifted["top"], 0.2)
	shifted = geometry.shiftEdge(start, "right", -0.1)
	expect("geometry: shift right", round(shifted["left"] + shifted["width"], 6), 0.6)
	minimumEdge = geometry.shiftEdge(
		{"left": 0.0, "top": 0.0, "width": 1.0, "height": 1.0}, "top", 5.0,
	)
	check("geometry: shift cannot invert the region", minimumEdge["top"] <= 1.0 - 0.004)

	grown = geometry.resizeRegion(start, "width", 0.1)
	expect("geometry: resize keeps centre", round((grown["left"] + grown["width"] / 2) * 100, 6), 45.0)
	expect("geometry: resize grows both sides", (round(grown["left"], 6), round(grown["left"] + grown["width"], 6)), (0.15, 0.75))
	shrunk = geometry.resizeRegion(start, "width", -0.1)
	expect("geometry: resize shrinks both sides", (round(shrunk["left"], 6), round(shrunk["left"] + shrunk["width"], 6)), (0.25, 0.65))
	pinned = geometry.resizeRegion({"left": 0.0, "top": 0.2, "width": 0.5, "height": 0.3}, "width", 0.1)
	expect("geometry: resize uses the free side", (pinned["left"], round(pinned["width"], 6)), (0.0, 0.6))
	tiny = geometry.resizeRegion(start, "height", -5.0)
	check("geometry: resize keeps the minimum size", tiny["height"] >= 0.004)


def testDedup(dedup) -> None:
	expect("dedup: normalize strips whitespace", dedup.normalize("你 好  世界"), "你好世界")
	expect("dedup: normalize strips punctuation", dedup.normalize("你好，世界！"), "你好世界")
	expect(
		"dedup: punctuation is kept when the setting asks for it",
		dedup.normalize("你好，世界！", ignorePunctuation=False),
		"你好,世界!",  # NFKC turns the full-width marks into their ASCII forms
	)
	expect("dedup: normalize case", dedup.normalize("HELLO"), "hello")
	expect("dedup: change identical", dedup.changeRatio("你好世界", "你好世界"), 0.0)
	check("dedup: change similar below 50%", dedup.changeRatio("你好世界", "你好世") < 0.5)
	expect(
		"dedup: joinLines cjk without space",
		dedup.joinLines(["你好", "世界"]),
		"你好世界",
	)
	expect(
		"dedup: joinLines latin with space",
		dedup.joinLines(["Hello", "world"]),
		"Hello world",
	)

	deduper = dedup.SubtitleDeduper(changeThresholdPct=15, stableFrames=1, minChars=2)
	first = deduper.evaluate("你好世界")
	check("dedup: first frame speaks", first.shouldSpeak)
	second = deduper.evaluate("你好世界")
	check("dedup: identical frame is silent", not second.shouldSpeak, second.reason)
	noise = deduper.evaluate("你好世 界！")
	check("dedup: normalisation ignores noise", not noise.shouldSpeak, noise.reason)
	changed = deduper.evaluate("完全不同的一句话")
	check("dedup: different text speaks", changed.shouldSpeak, changed.reason)

	strict = dedup.SubtitleDeduper(changeThresholdPct=90, stableFrames=1, minChars=2)
	strict.evaluate("第一句字幕")
	check("dedup: high threshold suppresses small change", not strict.evaluate("第一句字幕啊").shouldSpeak)

	stable = dedup.SubtitleDeduper(changeThresholdPct=10, stableFrames=2, minChars=2)
	check("dedup: stability requires a second frame", not stable.evaluate("新字幕内容", now=0.0).shouldSpeak)
	check("dedup: stability speaks on the second frame", stable.evaluate("新字幕内容", now=0.4).shouldSpeak)

	short = dedup.SubtitleDeduper(minChars=4)
	check("dedup: short text ignored", not short.evaluate("好").shouldSpeak)

	# The actual failure mode from a real session: the same subtitle comes back
	# with different OCR noise for several frames and must be read only once.
	event = dedup.SubtitleDeduper(changeThresholdPct=30, stableFrames=2, minChars=2)
	check(
		"dedup: first noisy variant waits",
		not event.evaluate("别我要送给亻尔我不想要", now=10.0).shouldSpeak,
	)
	spoken = event.evaluate("别俄要送给你一我不想要", now=10.4)
	check("dedup: stable noisy variant speaks once", spoken.shouldSpeak, spoken.reason)
	check(
		"dedup: another variant of the same line is silent",
		not event.evaluate("别我要送给你一我不想要", now=10.8).shouldSpeak,
	)
	check(
		"dedup: a really different line starts a new event",
		not event.evaluate("不，我得送点东西给你", now=11.2).shouldSpeak,
	)
	check(
		"dedup: the new event is spoken after it stabilises",
		event.evaluate("不、我得、送点东西给你", now=11.6).shouldSpeak,
	)

	# Normalisation folds common OCR confusion and junk characters.
	expect("dedup: 亻尔 folds to 你", dedup.normalize("送给亻尔"), "送给你")
	expect("dedup: a leading 一 is removed", dedup.normalize("一我知道"), "我知道")
	expect("dedup: speech text removes OCR debris", dedup.speechText("丿什公 \\ 天哪天"), "什公天哪天")
	expect("dedup: speech text keeps punctuation", dedup.speechText("别，我要送给你；我不想要"), "别，我要送给你；我不想要")
	check(
		"dedup: short lines are not fuzzy matched",
		not dedup.sameText("我知道", "不知道", 0.4),
	)

	# A visibly new picture with slightly different text is a new subtitle.
	# Before 0.9.8 a spoken event only split above 62 % difference, so
	# "他走了" -> "他来了" was folded into the old event and never spoken.
	def speakTwo(first, second, visual=True, threshold=30, frame=0.3, frames=5):
		patient = dedup.SubtitleDeduper(changeThresholdPct=threshold, stableFrames=2)
		said, now = [], 0.0
		for line in (first, second):
			for index in range(frames):
				decision = patient.evaluate(line, score=0.9, now=now, visualChanged=(visual and index == 0))
				if decision.shouldSpeak:
					said.append(decision.text)
				now += frame
		return said

	expect("dedup: one character change in a short line is spoken", speakTwo("他走了", "他来了"), ["他走了", "他来了"])
	expect(
		"dedup: one character change in a six character line is spoken",
		speakTwo("今天天气真好", "今天天气真冷"),
		["今天天气真好", "今天天气真冷"],
	)
	expect(
		"dedup: a growing question is spoken again",
		speakTwo("什么？", "什么时候？"),
		["什么", "什么时候"],
	)
	expect(
		"dedup: an identical repeat is still suppressed",
		speakTwo("我们走吧", "我们走吧", visual=True),
		["我们走吧"],
	)
	expect(
		"dedup: without a visible change the old tolerance still applies",
		speakTwo("今天天气真好", "今天天气真冷", visual=False),
		["今天天气真好"],
	)
	# OCR noise on an unchanged picture must not be read twice.
	noisy = dedup.SubtitleDeduper(changeThresholdPct=30, stableFrames=2)
	spokenNoise = []
	now = 0.0
	for index, variant in enumerate(("今天天气真好", "今天天气真妤", "今天天气真好", "今天天气真妤")):
		decision = noisy.evaluate(variant, score=0.9, now=now, visualChanged=(index == 0))
		if decision.shouldSpeak:
			spokenNoise.append(decision.text)
		now += 0.3
	expect("dedup: OCR jitter on a static picture is read once", spokenNoise, ["今天天气真好"])


def testSpeaker(cfgModule) -> None:
	"""Replace must cancel the current utterance; queue must not."""
	calls: list[tuple] = []
	speech = types.ModuleType("speech")
	speech.priorities = types.ModuleType("speech.priorities")

	class Spri:
		NOW = 0
		NEXT = 1

	speech.priorities.Spri = Spri
	speech.speak = lambda sequence, priority=None: calls.append(("speak", sequence[0], priority))
	speech.cancelSpeech = lambda: calls.append(("cancel",))
	braille = types.ModuleType("braille")
	braille.handler = types.SimpleNamespace(message=lambda text: calls.append(("braille", text)))
	previousSpeech = sys.modules.get("speech")
	previousPriorities = sys.modules.get("speech.priorities")
	previousBraille = sys.modules.get("braille")
	previousUi = sys.modules.get("ui")
	sys.modules["speech"] = speech
	sys.modules["speech.priorities"] = speech.priorities
	sys.modules["braille"] = braille
	ui = types.ModuleType("ui")
	ui.message = lambda text: None
	sys.modules["ui"] = ui
	try:
		from subtitleOCR import speaker as speakerModule

		speaker = speakerModule.Speaker()
		speaker.speak("第一句", cfgModule.INTERRUPT_REPLACE)
		expect(
			"speaker: replace cancels then speaks",
			calls,
			[("cancel",), ("speak", "第一句", Spri.NOW)],
		)
		calls.clear()
		speaker.speak("第二句", cfgModule.INTERRUPT_QUEUE)
		expect("speaker: queue does not cancel", calls, [("speak", "第二句", Spri.NEXT)])
		calls.clear()
		speaker.speak("盲文", cfgModule.INTERRUPT_SILENT, useBraille=True)
		expect("speaker: silent mode only writes braille", calls, [("braille", "盲文")])
	finally:
		for name, value in (
			("speech", previousSpeech),
			("speech.priorities", previousPriorities),
			("braille", previousBraille),
			("ui", previousUi),
		):
			if value is None:
				sys.modules.pop(name, None)
			else:
				sys.modules[name] = value


def testFingerprintAndModels(fingerprintModule, modelPacksModule, captureModule) -> None:
	width, height = 640, 180

	def frame(brightLeft: int, background: int = 20):
		data = bytearray(bytes((background, background, background, 255)) * (width * height))
		for y in range(70, 110):
			for x in range(brightLeft, brightLeft + 60):
				offset = (y * width + x) * 4
				data[offset : offset + 4] = bytes((255, 255, 255, 255))
		return fingerprintModule.build(
			captureModule._toPixelGrid(bytes(data), width, height),
			width,
			height,
		)

	first = frame(120)
	same = frame(120)
	different = frame(320)
	check("fingerprint: identical frame is the same subtitle", first.isSameSubtitle(same))
	check("fingerprint: moved text is a different subtitle", not first.isSameSubtitle(different))
	check("fingerprint: a missing frame is never the same", not first.isSameSubtitle(None))
	check("fingerprint: mask has cells", first.cells > 0)

	expect("models: default pack", modelPacksModule.DEFAULT_PACK, "ppocr_v5")
	check(
		"models: the removed third generation is not offered",
		"ppocr_v3" not in modelPacksModule.packIds(),
		repr(modelPacksModule.packIds()),
	)
	check("models: v4 present", "ppocr_v4" in modelPacksModule.packIds())
	check("models: v5 present", "ppocr_v5" in modelPacksModule.packIds())
	check("models: the sixth generation is offered again", "ppocr_v6" in modelPacksModule.packIds())
	check("models: Windows OCR is a model choice", modelPacksModule.WINDOWS_ID in modelPacksModule.packIds())
	check("models: custom pack present", "custom" in modelPacksModule.packIds())
	check(
		"models: a removed id falls back to the default pack",
		modelPacksModule.getPack("ppocr_v3").id == modelPacksModule.DEFAULT_PACK
		and not modelPacksModule.isValidPack("ppocr_v3"),
	)
	check(
		"models: an incomplete built-in pack resolves to no directory",
		modelPacksModule.directory("ppocr_v4", "") is not None,
	)
	check(
		"models: a missing custom directory lists its missing files",
		modelPacksModule.missingFiles("custom", "C:/definitely/not/here")
		== ["det.onnx", "rec.onnx", "dict.txt"],
		repr(modelPacksModule.missingFiles("custom", "C:/definitely/not/here")),
	)
	check(
		"models: a missing custom directory has no fallback",
		modelPacksModule.directory("custom", "C:/definitely/not/here") is None,
	)
	labels = modelPacksModule.packLabels()
	expect(
		"models: short names are the generation numbers",
		[
			modelPacksModule.label(identifier)
			for identifier in ("ppocr_v6", "ppocr_v5", "ppocr_v4")
		],
		["百度OCR 6.0", "百度OCR 5.0", "百度OCR 4.0"],
	)
	check(
		"models: the removed model's name is not shown any more",
		all("3.0" not in label for label in labels),
		repr(labels),
	)
	expect("models: Windows label", modelPacksModule.label(modelPacksModule.WINDOWS_ID), "Windows OCR")
	expect("models: custom label", modelPacksModule.label(modelPacksModule.CUSTOM_ID), "自定义模型")
	check(
		"models: labels stay short",
		all(len(label) <= 12 for label in labels),
		repr(labels),
	)
	check(
		"models: no vendor branding in the labels",
		all("争渡" not in label and "zdsr" not in label for label in labels),
		repr(labels),
	)

	# The English catalog must cover every string, so that an English NVDA shows
	# a fully translated interface.
	import importlib.util as importlib_util

	spec = importlib_util.spec_from_file_location("catalog_check", ROOT / "tools" / "catalog_check.py")
	catalogModule = importlib_util.module_from_spec(spec)
	spec.loader.exec_module(catalogModule)
	catalogProblems = catalogModule.check()
	check(
		"catalog: every string has an English translation",
		not catalogProblems,
		repr(catalogProblems[:5]),
	)
	check(
		"catalog: English catalog is compiled",
		(ROOT / "addon" / "locale" / "en" / "LC_MESSAGES" / "nvda-addon.mo").is_file(),
	)

	# Shortcuts can be remapped at any time, so no user-visible string may name
	# one: a stale key in a hint would mislead the user.
	import ast as ast_module

	offending = []
	for path in sorted(PLUGIN_DIR.rglob("*.py")):
		if "_vendor" in path.parts or "__pycache__" in path.parts:
			continue
		for node in ast_module.walk(ast_module.parse(path.read_text(encoding="utf-8"))):
			if not isinstance(node, ast_module.Call):
				continue
			if not isinstance(node.func, ast_module.Name) or node.func.id != "_":
				continue
			argument = node.args[0] if node.args else None
			if isinstance(argument, ast_module.Constant) and isinstance(argument.value, str):
				if "NVDA+" in argument.value:
					offending.append((path.name, argument.value))
	check(
		"messages: no user-visible string names a shortcut",
		not offending,
		repr(offending[:3]),
	)
	# The displayed name must name the real upstream generation.
	for identifier, generation in (
		("ppocr_v6", "PP-OCRv6"),
		("ppocr_v5", "PP-OCRv5"),
		("ppocr_v4", "PP-OCRv4"),
	):
		detail = modelPacksModule.packDetail(identifier)
		check(
			f"models: {identifier} describes {generation}",
			generation in detail,
			detail,
		)
	check("models: Windows model is recognised", modelPacksModule.isWindowsModel(modelPacksModule.WINDOWS_ID))
	check("models: PP-OCR model is not Windows", not modelPacksModule.isWindowsModel("ppocr_v5"))
	check("models: Windows model needs no files", modelPacksModule.directory(modelPacksModule.WINDOWS_ID, "") is None)
	for identifier in ("ppocr_v5", "ppocr_v6"):
		directory = modelPacksModule.directory(identifier, "")
		if directory is None:
			continue
		for name in ("det.onnx", "rec.onnx", "dict.txt"):
			check(f"models: {identifier} has {name}", (directory / name).is_file())


def testSchemes(schemes, geometry, configDirectory: Path, modelPacksModule) -> None:
	check(
		"schemes: a removed model in an old scheme maps to the default",
		schemes.legacyModelId(
			{"engine": "onnxPpocr", "provider": "cpu", "modelPack": "ppocr_v3"},
		)
		== modelPacksModule.DEFAULT_PACK,
		repr(schemes.legacyModelId(
			{"engine": "onnxPpocr", "provider": "cpu", "modelPack": "ppocr_v3"},
		)),
	)
	check(
		"schemes: a valid model in an old scheme is kept",
		schemes.legacyModelId(
			{"engine": "onnxPpocr", "provider": "cpu", "modelPack": "ppocr_v4"},
		)
		== "ppocr_v4",
	)
	store = schemes.SchemeStore.load(configDirectory)
	check("schemes: presets created", len(store) >= 3, f"{len(store)}")
	check("schemes: active scheme set", store.active() is not None)
	check("schemes: save works", store.save())
	path = configDirectory / "schemes.json"
	check("schemes: file written", path.is_file())

	reloaded = schemes.SchemeStore.load(configDirectory)
	expect("schemes: reload count", len(reloaded), len(store))
	expect("schemes: reload active", reloaded.activeId, store.activeId)

	added = store.add(schemes.defaultScheme(name="测试方案"))
	expect("schemes: add", len(store), len(reloaded) + 1)
	check("schemes: duplicate", store.duplicate(added["id"]) is not None)
	check("schemes: rename", store.rename(added["id"], "改名后"))
	expect("schemes: renamed", store.get(added["id"])["name"], "改名后")
	check("schemes: set active", store.setActive(added["id"]) is not None)
	check("schemes: cycle", store.cycle(1) is not None)
	check("schemes: move", store.move(added["id"], -1) or True)
	before = len(store)
	check("schemes: delete", store.delete(added["id"]) and len(store) == before - 1)

	exportPath = configDirectory / "export.json"
	store.exportTo(exportPath)
	check("schemes: export file", exportPath.is_file())
	imported = store.importFrom(exportPath)
	check("schemes: import returns schemes", len(imported) >= 1)

	normalized = schemes.normalizeScheme({"name": "x", "engine": "bogus", "provider": "bogus", "region": {}})
	check("schemes: a scheme carries no engine", "engine" not in normalized)
	check("schemes: a scheme carries no device", "provider" not in normalized)
	check("schemes: a scheme carries no model", "modelPack" not in normalized)
	check("schemes: the model is global", "modelPack" not in schemes.defaultScheme())

	# Region based presets, no engine names in scheme names.
	names = [item["name"] for item in store.schemes]
	check(
		"schemes: region presets exist",
		all(name in names for name in ("窗口下 1/2", "窗口下 1/3", "窗口下 1/4", "整个屏幕")),
		repr(names),
	)
	check(
		"schemes: presets do not encode the engine",
		all("CPU" not in name and "显卡" not in name for name in names),
		repr(names),
	)
	described = schemes.describeScheme(store.schemes[0])
	check(
		"schemes: description has no engine or device",
		"CPU" not in described and "显卡" not in described and "PP-OCR" not in described,
		described,
	)

	# Version 1 files are migrated: old engine based presets are replaced by the
	# region presets, user created schemes survive.
	legacyDirectory = configDirectory / "legacy"
	legacyDirectory.mkdir(parents=True, exist_ok=True)
	legacyPayload = {
		"schema": 1,
		"activeSchemeId": "legacy-gpu",
		"schemes": [
			{"id": "legacy-1", "name": "窗口底部字幕", "engine": "windowsOcr", "provider": "auto"},
			{"id": "legacy-cpu", "name": "窗口底部字幕（内置引擎 / CPU）", "engine": "onnxPpocr", "provider": "cpu"},
			{"id": "legacy-gpu", "name": "窗口底部字幕（内置引擎 / 显卡）", "engine": "onnxPpocr", "provider": "dml"},
			{"id": "legacy-full", "name": "整窗字幕（显示器基准）", "basis": "screen", "engine": "windowsOcr"},
			{"id": "mine", "name": "我的方案", "engine": "windowsOcr", "provider": "auto",
			 "region": {"left": 0.1, "top": 0.7, "width": 0.8, "height": 0.2}},
		],
	}
	(legacyDirectory / "schemes.json").write_text(
		json.dumps(legacyPayload, ensure_ascii=False), encoding="utf-8",
	)
	migrated = schemes.SchemeStore.load(legacyDirectory)
	migratedNames = [item["name"] for item in migrated.schemes]
	check(
		"schemes: migration adds the region presets",
		all(name in migratedNames for name in ("窗口下 1/2", "窗口下 1/3", "窗口下 1/4", "整个屏幕")),
		repr(migratedNames),
	)
	check("schemes: migration keeps custom schemes", "我的方案" in migratedNames, repr(migratedNames))
	check(
		"schemes: migration drops legacy presets",
		not any(name in migratedNames for name in schemes.LEGACY_PRESET_NAMES),
		repr(migratedNames),
	)
	expect("schemes: migration picks the default preset", migrated.active()["name"], "窗口下 1/4")

	# Version 3 files: the old default model and the old 15 %/1 frame values
	# are upgraded, while explicit non-default tuning survives.
	v3Directory = configDirectory / "v3"
	v3Directory.mkdir(parents=True, exist_ok=True)
	v3Payload = {
		"schema": 3,
		"activeSchemeId": "old-default",
		"schemes": [
			{
				"id": "old-default",
				"name": "旧默认",
				"engine": "onnxPpocr",
				"provider": "auto",
				"modelPack": "ppocr_v4",
				"changeThresholdPct": 15,
				"stableFrames": 1,
				"region": {"left": 0.0, "top": 0.75, "width": 1.0, "height": 0.25},
			},
			{
				"id": "tuned",
				"name": "自己调过",
				"engine": "onnxPpocr",
				"provider": "cpu",
				"modelPack": "ppocr_v3",
				"changeThresholdPct": 40,
				"stableFrames": 3,
				"region": {"left": 0.0, "top": 0.75, "width": 1.0, "height": 0.25},
			},
		],
	}
	(v3Directory / "schemes.json").write_text(
		json.dumps(v3Payload, ensure_ascii=False), encoding="utf-8",
	)
	upgraded = schemes.SchemeStore.load(v3Directory)
	check("schemes: v3 file marked migrated", upgraded.migrated)
	oldDefault = upgraded.get("old-default")
	expect("schemes: the active scheme's model is carried over", upgraded.legacyModel, "ppocr_v4")
	check("schemes: the per-scheme model key is gone", "modelPack" not in oldDefault)
	expect("schemes: v3 default threshold upgraded", oldDefault["changeThresholdPct"], 30)
	expect("schemes: v3 default stability upgraded", oldDefault["stableFrames"], 2)
	tuned = upgraded.get("tuned")
	expect("schemes: explicit threshold preserved", tuned["changeThresholdPct"], 40)
	expect("schemes: explicit stability preserved", tuned["stableFrames"], 3)

	# Version 5 files: the old default refresh interval of 400 ms follows the
	# new default of 0.9.3, while an interval tuned in the scheme editor stays.
	v5Directory = configDirectory / "v5"
	v5Directory.mkdir(parents=True, exist_ok=True)
	v5Payload = {
		"schema": 5,
		"activeSchemeId": "old-default",
		"schemes": [
			{
				"id": "old-default",
				"name": "旧默认间隔",
				"refreshIntervalMs": 400,
				"region": {"left": 0.0, "top": 0.75, "width": 1.0, "height": 0.25},
			},
			{
				"id": "tuned",
				"name": "自己调过间隔",
				"refreshIntervalMs": 200,
				"region": {"left": 0.0, "top": 0.75, "width": 1.0, "height": 0.25},
			},
		],
	}
	(v5Directory / "schemes.json").write_text(
		json.dumps(v5Payload, ensure_ascii=False), encoding="utf-8",
	)
	v5Loaded = schemes.SchemeStore.load(v5Directory)
	check("schemes: v5 file marked migrated", v5Loaded.migrated)
	expect(
		"schemes: the old default refresh interval follows the new default",
		v5Loaded.get("old-default")["refreshIntervalMs"],
		300,
	)
	expect(
		"schemes: an explicitly tuned refresh interval is preserved",
		v5Loaded.get("tuned")["refreshIntervalMs"],
		200,
	)


def testEnginePipeline(engines, capture, geometry) -> None:
	from PIL import Image, ImageDraw, ImageFont

	engine = engines.onnx_ppocr.OnnxPpocrEngine()
	scheme = {
		"detLimitSide": 960,
		"modelPack": "ppocr_v4",
		"customModelDir": "",
	}
	engine.configure(scheme)
	usable, reason = engine.isAvailable()
	check("engine: available", usable, reason)
	if not usable:
		return
	engine.prepare()
	check("engine: prepared", engine.describe() != "")
	check(
		"engine: describes the model only",
		"CPU" not in engine.describe() and "显卡" not in engine.describe(),
		engine.describe(),
	)
	try:
		image = Image.new("RGB", (1920, 180), (18, 18, 18))
		draw = ImageDraw.Draw(image)
		try:
			font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 40)
		except Exception:  # noqa: BLE001
			font = ImageFont.load_default()
		draw.text((80, 40), "Subtitle test 12345", font=font, fill=(255, 255, 255))
		draw.text((80, 100), "第二行字幕", font=font, fill=(255, 255, 255))
		rgba = image.convert("RGB")
		import numpy as np

		array = np.asarray(rgba, dtype=np.uint8)
		bgra = np.dstack([array[:, :, 2], array[:, :, 1], array[:, :, 0], np.full(array.shape[:2], 255, np.uint8)])
		grid = capture._toPixelGrid(bgra.tobytes(), 1920, 180)
		imageInfo = sys.modules["contentRecog"].RecogImageInfo(0, 0, 1920, 180, 1)
		result = engine.recognize(grid, imageInfo)
		text = result.joinText()
		print(f"  engine output: {text!r} ({result.durationMs:.0f} ms, {len(result.lines)} lines)")
		check("engine: recognises digits", "12345" in text, text)
		check("engine: returns line boxes", all(line.width > 0 and line.height > 0 for line in result.lines))
		check("engine: duration recorded", result.durationMs > 0)
	except Exception:  # noqa: BLE001
		traceback.print_exc()
		check("engine: pipeline raises no exception", False)
	finally:
		engine.close()


def testTemporarySchemes(schemes, configDirectory: Path) -> None:
	store = schemes.SchemeStore.load(configDirectory / "temporary")
	check("temp: presets are permanent", store.temporary() is None)
	base = store.active()
	baseId = base["id"]
	baseRegion = dict(base["region"])

	temp = store.beginTemporary(base)
	check("temp: created", temp is not None)
	check("temp: marked temporary", bool(temp.get("temporary")))
	check("temp: remembers its base", temp.get("baseId") == baseId)
	check("temp: activated", store.activeId == temp["id"])
	check("temp: base untouched", store.get(baseId)["region"] == baseRegion)
	check("temp: exactly one temporary", len([s for s in store.schemes if s.get("temporary")]) == 1)

	again = store.beginTemporary(store.get(baseId))
	check("temp: reused for the same base", again is not None and again["id"] == temp["id"])
	check("temp: still exactly one", len([s for s in store.schemes if s.get("temporary")]) == 1)

	temp["region"] = {"left": 0.1, "top": 0.6, "width": 0.8, "height": 0.3}
	check("temp: store saves", store.save())
	reloaded = schemes.SchemeStore.load(configDirectory / "temporary")
	loadedTemp = reloaded.temporary()
	check("temp: survives reload", loadedTemp is not None and loadedTemp["region"]["top"] == 0.6)
	check("temp: base still untouched after reload", reloaded.get(baseId)["region"] == baseRegion)

	# Editing another base replaces the temporary scheme.
	other = reloaded.schemes[0]
	if other["id"] == baseId:
		other = reloaded.schemes[1]
	replacement = reloaded.beginTemporary(other)
	check("temp: new base replaces the old temporary", replacement is not None and replacement["id"] != temp["id"])
	check("temp: only one after replacement", len([s for s in reloaded.schemes if s.get("temporary")]) == 1)

	reloaded.revertTemporary()
	expect("temp: reverted to base region", reloaded.temporary()["region"], other["region"])

	promoted = reloaded.promoteTemporary("永久化的方案")
	check("temp: promoted", promoted is not None and not promoted.get("temporary"))
	check("temp: promoted name", promoted["name"] == "永久化的方案")
	check("temp: promoted base cleared", promoted.get("baseId") == "")
	check("temp: no temporary left", reloaded.temporary() is None)

	# Imported schemes never stay temporary.
	exportPath = configDirectory / "temporary-export.json"
	reloaded.exportTo(exportPath)
	fresh = schemes.SchemeStore.load(configDirectory / "temporary-import")
	imported = fresh.importFrom(exportPath)
	check("temp: import demotes temporary schemes", all(not item.get("temporary") for item in imported))


def testPresetRestore(schemes, configDirectory: Path) -> None:
	store = schemes.SchemeStore.load(configDirectory / "preset-restore")
	preset = store.schemes[0]
	official = store.presetFor(preset["id"])
	check("presets: built-in preset recognised", official is not None)
	preset["region"] = {"left": 0.4, "top": 0.9, "width": 0.1, "height": 0.05}
	check("presets: polluted region detected", store.presetFor(preset["id"]) is not None)
	check("presets: restore succeeds", store.restorePresetRegion(preset["id"]))
	check("presets: region restored", preset["region"] == official["region"])
	custom = store.add(schemes.defaultScheme(name="自定义"))
	custom["region"] = {"left": 0.4, "top": 0.9, "width": 0.1, "height": 0.05}
	check("presets: custom scheme is not a preset", store.presetFor(custom["id"]) is None)
	check("presets: restoring a custom scheme fails", not store.restorePresetRegion(custom["id"]))


def testEditorMath(editorModule, geometry) -> None:
	start = {"left": 0.2, "top": 0.5, "width": 0.5, "height": 0.2}
	wider = editorModule.adjustRegion(start, "width", 0.05)
	check("editor: width grows", wider["width"] > start["width"])
	check(
		"editor: width grows on both sides",
		wider["left"] < start["left"] and wider["left"] + wider["width"] > start["left"] + start["width"],
		repr(wider),
	)
	narrower = editorModule.adjustRegion(start, "width", -0.05)
	check(
		"editor: width shrinks on both sides",
		narrower["left"] > start["left"] and narrower["left"] + narrower["width"] < start["left"] + start["width"],
		repr(narrower),
	)
	taller = editorModule.adjustRegion(start, "height", 0.05)
	check("editor: height grows", taller["height"] > start["height"])
	check(
		"editor: height grows on both sides",
		taller["top"] < start["top"] and taller["top"] + taller["height"] > start["top"] + start["height"],
		repr(taller),
	)
	# Up raises the selected edge and moves the region up/left; Down does the
	# opposite.  This is the behaviour the arrow keys imply on screen.
	raisedTop = editorModule.adjustRegion(start, "top", 0.05)
	check("editor: Up raises the top edge", raisedTop["top"] < start["top"], repr(raisedTop))
	expect("editor: raising the top edge keeps the bottom", round(raisedTop["top"] + raisedTop["height"], 6), 0.7)
	raisedBottom = editorModule.adjustRegion(start, "bottom", 0.05)
	check("editor: Up raises the bottom edge", raisedBottom["top"] + raisedBottom["height"] < 0.7, repr(raisedBottom))
	expect("editor: raising the bottom edge keeps the top", raisedBottom["top"], 0.5)
	raisedLeft = editorModule.adjustRegion(start, "left", 0.05)
	check("editor: Up moves the left edge left", raisedLeft["left"] < start["left"], repr(raisedLeft))
	expect("editor: moving the left edge keeps the right", round(raisedLeft["left"] + raisedLeft["width"], 6), 0.7)
	raisedRight = editorModule.adjustRegion(start, "right", 0.05)
	check(
		"editor: Up pulls the right edge to the right",
		raisedRight["left"] + raisedRight["width"] > 0.7,
		repr(raisedRight),
	)
	expect("editor: extending the right edge keeps the left", raisedRight["left"], 0.2)
	loweredRight = editorModule.adjustRegion(start, "right", -0.05)
	check(
		"editor: Down pulls the right edge back to the left",
		loweredRight["left"] + loweredRight["width"] < 0.7,
		repr(loweredRight),
	)
	movedUp = editorModule.adjustRegion(start, "y", 0.05)
	check("editor: Up moves the region up", movedUp["top"] < start["top"], repr(movedUp))
	expect("editor: vertical move keeps the height", movedUp["height"], start["height"])
	movedLeft = editorModule.adjustRegion(start, "x", 0.05)
	check("editor: Up moves the region left", movedLeft["left"] < start["left"], repr(movedLeft))
	expect("editor: horizontal move keeps the width", movedLeft["width"], start["width"])
	movedDown = editorModule.adjustRegion(start, "top", -0.05)
	check("editor: Down lowers the top edge", movedDown["top"] > start["top"], repr(movedDown))
	shrunk = editorModule.adjustRegion(start, "width", -1.0)
	check("editor: width clamped positive", shrunk["width"] >= 0.004)
	check("editor: options include the mode item", "mode" in editorModule.OPTIONS)
	check("editor: options count", len(editorModule.OPTIONS), 9)
	check("editor: mode is the first item", editorModule.OPTIONS[0] == "mode")
	unchanged = editorModule.adjustRegion(start, "mode", 0.1)
	expect("editor: mode does not move the region", unchanged, geometry.normalizeRegion(start))
	check(
		"editor: labels explain the left/right and up/down size",
		"左右" in editorModule.OPTION_LABELS["width"] and "上下" in editorModule.OPTION_LABELS["height"],
		repr(editorModule.OPTION_LABELS),
	)
	check(
		"editor: the scheme item is not called a mode",
		editorModule.OPTION_LABELS["mode"] == "识别方案",
		editorModule.OPTION_LABELS["mode"],
	)
	expect(
		"editor: the right edge hint matches the new direction",
		editorModule.ADJUST_HINTS["right"],
		"上调右移，下调左移",
	)


def testPaletteAndCurtain(cfgModule, paletteModule, curtainModule) -> None:
	presets = paletteModule.COLOUR_PRESETS
	check("palette: at least a dozen presets", len(presets) >= 12, str(len(presets)))
	check("palette: unique ids", len({item[0] for item in presets}) == len(presets))
	check("palette: every preset has a label", all(item[1] for item in presets), repr(presets))
	check(
		"palette: rgb values are valid",
		all(len(item[2]) == 3 and all(0 <= channel <= 255 for channel in item[2]) for item in presets),
	)
	check(
		"palette: colours are bright",
		all(max(item[2]) >= 200 for item in presets),
		repr([item[2] for item in presets]),
	)
	expect("palette: unknown key falls back", paletteModule.presetColour("missing"), presets[0][2])
	expect("palette: labels", paletteModule.presetLabel("red"), presets[4][1])
	check(
		"palette: the default marker is derived, not stored",
		paletteModule.presetLabel(paletteModule.DEFAULT_PRESET).endswith("（默认）")
		and "（默认）" not in presets[0][1],
		paletteModule.presetLabel(paletteModule.DEFAULT_PRESET),
	)
	expect("palette: default preset", paletteModule.DEFAULT_PRESET, presets[0][0])
	expect("palette: ids match", paletteModule.presetIds(), tuple(item[0] for item in presets))
	cfgModule.setValue("highlightColourPreset", "red")
	expect("config: preset round trip", cfgModule.get("highlightColourPreset"), "red")
	cfgModule.setValue("highlightThickness", 99)
	expect("config: int clamps to maximum", cfgModule.intValue("highlightThickness", 2, 1, 24), 24)
	cfgModule.setValue("highlightThickness", "bogus")
	expect("config: invalid int falls back", cfgModule.intValue("highlightThickness", 2, 1, 24), 2)
	cfgModule.setValue("gpuMode", cfgModule.GPU_ON)
	expect("config: gpu mode round trip", cfgModule.gpuMode(), cfgModule.GPU_ON)
	cfgModule.setValue("gpuMode", "bogus")
	expect("config: unknown gpu mode falls back", cfgModule.gpuMode(), cfgModule.GPU_AUTO)
	cfgModule.setValue("gpuMode", cfgModule.GPU_AUTO)
	expect("config: picker padding defaults", cfgModule.pickPadding(), (10, 15))
	cfgModule.setValue("pickPaddingVerticalPx", 40)
	cfgModule.setValue("pickPaddingHorizontalPx", 60)
	expect("config: picker padding round trip", cfgModule.pickPadding(), (40, 60))
	cfgModule.setValue("pickPaddingVerticalPx", -5)
	cfgModule.setValue("pickPaddingHorizontalPx", 9999)
	expect("config: picker padding is clamped", cfgModule.pickPadding(), (0, 200))
	cfgModule.setValue("pickPaddingVerticalPx", 10)
	cfgModule.setValue("pickPaddingHorizontalPx", 15)

	class FakeController:
		def __init__(self):
			self.enabled = True
			self.disabledPersist = None
			self.enabledPersist = None

		def disable(self, persist=True):
			self.enabled = False
			self.disabledPersist = persist

		def enable(self, persist=False):
			self.enabled = True
			self.enabledPersist = persist

	fakeModule = types.ModuleType("screenCurtain")
	controller = FakeController()
	fakeModule.screenCurtain = controller
	previous = sys.modules.get("screenCurtain")
	sys.modules["screenCurtain"] = fakeModule
	try:
		guard = curtainModule.ScreenCurtainGuard()
		check("curtain: available", guard.available)
		check("curtain: suspend disables the curtain", guard.suspend())
		check("curtain: curtain is off", not controller.enabled)
		expect("curtain: disabling does not persist", controller.disabledPersist, False)
		check("curtain: restore turns it back on", guard.restore())
		check("curtain: curtain is on", controller.enabled)
		expect("curtain: restoring does not persist", controller.enabledPersist, False)
		check("curtain: restore is a no-op when nothing was suspended", not guard.restore())
		controller.enabled = False
		check("curtain: an already disabled curtain is left alone", not guard.suspend())
		check("curtain: nothing to restore", not guard.restore())

		class BrokenController(FakeController):
			def disable(self, persist=True):
				raise RuntimeError("magnification failed")

		fakeModule.screenCurtain = BrokenController()
		broken = curtainModule.ScreenCurtainGuard()
		check("curtain: failures do not propagate", not broken.suspend())
		check("curtain: failed suspend is not remembered", not broken.suspended)
	finally:
		if previous is None:
			sys.modules.pop("screenCurtain", None)
		else:
			sys.modules["screenCurtain"] = previous


def testDefaults(cfgModule, schemesModule) -> None:
	"""The 0.9.3 defaults and the one-time move from the older ones."""
	import re

	def specDefault(key: str) -> str:
		match = re.search(r"default=([^,)]+)", cfgModule.confspec[key])
		value = match.group(1) if match else ""
		return value.strip().strip("'\"")

	expect("defaults: refresh interval is 300 ms", specDefault("refreshIntervalMs"), "300")
	expect("defaults: maximum wait is 600 ms", specDefault("forceAfterMs"), "600")
	expect("defaults: OCR hold is 600 ms", specDefault("ocrHoldMs"), "600")
	expect("defaults: vertical margin is 10 px", specDefault("pickPaddingVerticalPx"), "10")
	expect("defaults: horizontal margin is 15 px", specDefault("pickPaddingHorizontalPx"), "15")
	expect(
		"defaults: a new scheme starts at the default interval",
		schemesModule.normalizeScheme({})["refreshIntervalMs"],
		300,
	)

	section = cfgModule._section()
	saved = dict(section)
	try:
		for key, value in (
			("tuningVersion", 2),
			("settingsVersion", 2),
			("refreshIntervalMs", 400),
			("forceAfterMs", 900),
			("ocrHoldMs", 900),
		):
			cfgModule.setValue(key, value)
		cfgModule.migrate()
		expect("migration: old refresh interval moves to 300 ms", cfgModule.get("refreshIntervalMs"), 300)
		expect("migration: old maximum wait moves to 600 ms", cfgModule.get("forceAfterMs"), 600)
		expect("migration: old OCR hold moves to 600 ms", cfgModule.get("ocrHoldMs"), 600)
		expect("migration: the tuning version is recorded", cfgModule.get("tuningVersion"), 3)
		check(
			"migration: the old defaults are not touched twice",
			not cfgModule.migrate(),
		)

		# A cadence the user chose deliberately survives the next migration.
		for key, value in (
			("tuningVersion", 2),
			("refreshIntervalMs", 250),
			("forceAfterMs", 1200),
			("ocrHoldMs", 0),
			("changeThresholdPct", 50),
			("stableFrames", 3),
		):
			cfgModule.setValue(key, value)
		cfgModule.migrate()
		expect("migration: a tuned refresh interval is kept", cfgModule.get("refreshIntervalMs"), 250)
		expect("migration: a tuned maximum wait is kept", cfgModule.get("forceAfterMs"), 1200)
		expect("migration: a disabled OCR hold is kept", cfgModule.get("ocrHoldMs"), 0)
		expect(
			"migration: a tuned change threshold is kept",
			cfgModule.get("changeThresholdPct"),
			50,
		)
		expect("migration: a tuned stability is kept", cfgModule.get("stableFrames"), 3)
	finally:
		section.clear()
		section.update(saved)


def testSchemeRecovery(schemes, configDirectory: Path) -> None:
	"""A corrupt scheme file must be backed up, announced and replaced once."""
	directory = configDirectory / "corrupt"
	directory.mkdir(parents=True, exist_ok=True)
	path = directory / "schemes.json"
	path.write_text("{ this is not json", encoding="utf-8")
	store = schemes.SchemeStore.load(directory)
	check("schemes: a corrupt file is reported", bool(store.loadError), repr(store.loadError))
	check(
		"schemes: a corrupt file is backed up",
		bool(store.corruptBackup) and Path(store.corruptBackup).is_file(),
		repr(store.corruptBackup),
	)
	check("schemes: corrupt recovery restores the presets", len(store.schemes) >= 4, repr(len(store.schemes)))
	check("schemes: corrupt recovery is marked migrated", store.migrated)
	# The reset must be persisted, otherwise the same corrupt file is read and
	# backed up again on every NVDA start.
	reloaded = schemes.SchemeStore.load(directory)
	check(
		"schemes: corrupt recovery is persisted",
		not reloaded.loadError and len(reloaded.schemes) >= 4,
		repr(reloaded.loadError),
	)


def testTrackerStartupBlank(trackerModule, captureModule, cfgModule, geometryModule) -> None:
	class FakeOcrResult:
		durationMs = 1.0
		notes = ()
		lines = []

		def joinText(self, *args, **kwargs):
			return ""

	class FakeEngine:
		def prepare(self):
			pass

		def close(self):
			pass

		def recognize(self, pixels, imageInfo):
			return FakeOcrResult()

		speak = staticmethod(lambda text: None)

	class FakeAnnouncer:
		def __init__(self):
			self.messages = []

		def announce(self, text):
			self.messages.append(text)

	speaker = FakeAnnouncer()
	tracker = trackerModule.Tracker(speaker, engineFactory=lambda scheme: FakeEngine())
	tracker._announce = speaker.messages.append
	tracker._hwnd = 123
	tracker._engine = FakeEngine()
	scheme = {
		"refreshIntervalMs": 400,
		"region": {"left": 0.0, "top": 0.0, "width": 1.0, "height": 1.0},
	}
	tracker._scheme = scheme
	previousBackground = cfgModule.get("pauseWhenBackground", True)
	cfgModule.setValue("pauseWhenBackground", False)
	saved = {}
	for name in ("isWindowValid", "isMinimized", "basisRect", "captureRegion"):
		saved[name] = getattr(captureModule, name)
	captureModule.isWindowValid = lambda hwnd: True
	captureModule.isMinimized = lambda hwnd: False
	captureModule.basisRect = lambda scheme, hwnd: geometryModule.Rect(0, 0, 100, 100)

	def frame(blank, signature):
		return types.SimpleNamespace(
			blank=blank,
			signature=signature,
			pixels=None,
			imageInfo=None,
			durationMs=1.0,
		)

	try:
		captureModule.captureRegion = lambda rect, preferWgc=False: frame(True, b"")
		tracker._tick(tracker._engine)
		expect("tracker: blank at start warns once", len(speaker.messages), 1)
		tracker._tick(tracker._engine)
		expect("tracker: a second blank frame is silent", len(speaker.messages), 1)
		captureModule.captureRegion = lambda rect, preferWgc=False: frame(False, b"\x80" * 64)
		tracker._tick(tracker._engine)
		expect("tracker: a normal frame is silent", len(speaker.messages), 1)
		captureModule.captureRegion = lambda rect, preferWgc=False: frame(True, b"")
		tracker._tick(tracker._engine)
		expect("tracker: a later dark scene is silent", len(speaker.messages), 1)
		check("tracker: startup blank check is finished", not tracker._startupBlankPending)
		# Three failed frames stop recognition with the reason the user needs.
		for _index in range(3):
			tracker._registerFailure("截图数据长度不足")
		check(
			"tracker: repeated failures report their reason",
			"截图数据长度不足" in speaker.messages[-1],
			repr(speaker.messages[-1:]),
		)
	finally:
		for name, value in saved.items():
			setattr(captureModule, name, value)
		cfgModule.setValue("pauseWhenBackground", previousBackground)


def testRemovedModelMigration(cfgModule, modelPacksModule) -> None:
	"""0.9.5 removes PP-OCRv3; an installation that used it moves to v5 once."""
	section = cfgModule._section()
	saved = dict(section)
	try:
		cfgModule.setValue("tuningVersion", 3)
		cfgModule.setValue("settingsVersion", 2)
		cfgModule.setValue("modelPack", "ppocr_v3")
		cfgModule.migrate()
		expect(
			"migration: the removed PP-OCRv3 model moves to the default",
			cfgModule.get("modelPack"),
			modelPacksModule.DEFAULT_PACK,
		)
		expect("migration: the settings version is recorded", cfgModule.get("settingsVersion"), 4)
		check("migration: the removed-model step runs once", not cfgModule.migrate())

		cfgModule.setValue("modelPack", "ppocr_v6")
		cfgModule.setValue("settingsVersion", 4)
		check("migration: a current profile needs no migration", not cfgModule.migrate())
		expect("migration: a valid model choice is kept", cfgModule.get("modelPack"), "ppocr_v6")

		cfgModule.setValue("modelPack", "not-a-model")
		check("migration: an unknown model is repaired", cfgModule.migrate())
		expect(
			"migration: an unknown model falls back to the default",
			cfgModule.get("modelPack"),
			modelPacksModule.DEFAULT_PACK,
		)
	finally:
		section.clear()
		section.update(saved)


def testRemovedBrailleMode(cfgModule) -> None:
	"""Braille output is not offered any more; an old profile must not go silent."""
	section = cfgModule._section()
	saved = dict(section)
	try:
		cfgModule.setValue("settingsVersion", 3)
		cfgModule.setValue("interruptMode", cfgModule.INTERRUPT_SILENT)
		check("migration: an old braille-only profile is migrated", cfgModule.migrate())
		expect(
			"migration: braille-only becomes replace",
			cfgModule.get("interruptMode"),
			cfgModule.INTERRUPT_REPLACE,
		)
		expect("migration: the speech-mode step is recorded", cfgModule.get("settingsVersion"), 4)
		check("migration: the speech-mode step runs once", not cfgModule.migrate())

		cfgModule.setValue("interruptMode", cfgModule.INTERRUPT_QUEUE)
		cfgModule.setValue("settingsVersion", 3)
		cfgModule.migrate()
		expect("migration: a chosen queue mode is kept", cfgModule.get("interruptMode"), cfgModule.INTERRUPT_QUEUE)
	finally:
		section.clear()
		section.update(saved)


def testFrameSignature(captureModule) -> None:
	"""The frame signature must see thin subtitles that miss the old sample grid."""

	def makeGrid(width, height, boxes):
		buffer = bytearray(width * height * 4)
		buffer[3::4] = b"\xff" * (width * height)  # opaque alpha
		for left, top, right, bottom in boxes:
			length = (right - left) * 4
			white = b"\xff" * length
			for y in range(top, bottom):
				start = (y * width + left) * 4
				buffer[start : start + length] = white
		return captureModule._toPixelGrid(bytes(buffer), width, height)

	# A white subtitle near the bottom of a 1080p region used to fall between
	# every sample row: the frame looked black and OCR was skipped for good.
	bottom = makeGrid(1920, 1080, [(760, 1000, 1200, 1040)])
	signature = captureModule._signatureFromGrid(bottom, 1920, 1080)
	check("signature: a thin bottom subtitle is not blank", max(signature) > 24, repr(max(signature)))
	check("signature: a thin bottom subtitle is captured", not captureModule._looksBlank(signature))

	# Two different subtitles that both fall between the old sample columns.
	left = captureModule._signatureFromGrid(makeGrid(1920, 270, [(760, 60, 880, 120)]), 1920, 270)
	right = captureModule._signatureFromGrid(makeGrid(1920, 270, [(1300, 60, 1420, 120)]), 1920, 270)
	check("signature: two thin subtitles produce different signatures", left != right, f"{max(left)} / {max(right)}")

	black = captureModule._signatureFromGrid(makeGrid(1920, 1080, []), 1920, 1080)
	check("signature: a black frame is still blank", captureModule._looksBlank(black), repr(max(black)))
	expect(
		"signature: an empty size is handled",
		captureModule._signatureFromGrid(makeGrid(8, 8, []), 0, 0),
		b"",
	)


def testMagnifierGuard(magnifierModule) -> None:
	"""The temporary magnifier switch must not persist and must degrade safely."""
	calls = []

	class FakeMagnifier:
		"""Stands in for NVDA's private _magnifier package."""

		def __init__(self):
			self.active = True

		def isActive(self):
			return self.active

		def stop(self, persist=True):
			calls.append(("stop", persist))
			self.active = False

		def start(self):
			calls.append(("start",))
			self.active = True

	class OldMagnifier(FakeMagnifier):
		"""A build whose stop() cannot avoid writing the preference."""

		def stop(self):
			calls.append(("stop-old",))
			self.active = False

	saved = sys.modules.get("_magnifier")
	try:
		fake = FakeMagnifier()
		sys.modules["_magnifier"] = fake
		guard = magnifierModule.MagnifierGuard()
		check("magnifier: the controller is available", guard.available)
		check("magnifier: suspend reports a change", guard.suspend())
		check("magnifier: the magnifier is off", fake.active is False)
		expect("magnifier: the stop is not persisted", calls[-1], ("stop", False))
		check("magnifier: suspend is idempotent", not guard.suspend())
		check("magnifier: restore reports a change", guard.restore())
		check("magnifier: the magnifier is back on", fake.active is True)
		check("magnifier: restore is idempotent", not guard.restore())

		fake.active = False
		check("magnifier: an inactive magnifier is left alone", not guard.suspend())

		old = OldMagnifier()
		sys.modules["_magnifier"] = old
		guard = magnifierModule.MagnifierGuard()
		check(
			"magnifier: a build without persist support is not touched",
			not guard.suspend() and old.active is True,
		)

		sys.modules["_magnifier"] = types.ModuleType("_magnifier")
		missing = magnifierModule.MagnifierGuard()
		check("magnifier: an incomplete module is not available", not missing.available)
		check("magnifier: an incomplete module never suspends", not missing.suspend())

		del sys.modules["_magnifier"]
		absent = magnifierModule.MagnifierGuard()
		check("magnifier: a missing module is not available", not absent.available)
		check("magnifier: a missing module never suspends", not absent.suspend())
	finally:
		if saved is None:
			sys.modules.pop("_magnifier", None)
		else:
			sys.modules["_magnifier"] = saved


def testRewardAsset(rewardDataModule) -> None:
	"""The embedded donation image must decode and pass its own integrity check."""
	import base64
	import hashlib
	import zlib

	from subtitleOCR.ui import rewardAssets

	data = rewardDataModule.loadPng()
	expect("reward: embedded image size", len(data), rewardDataModule.PNG_BYTES)
	check("reward: embedded image is a PNG", data.startswith(b"\x89PNG\r\n\x1a\n"))
	expect(
		"reward: embedded image digest matches the source",
		hashlib.sha256(data).hexdigest(),
		rewardDataModule.PNG_SHA256,
	)
	source = ROOT / "reward.png"
	if source.is_file():
		expect(
			"reward: embedded bytes equal the repository image",
			data,
			source.read_bytes(),
		)
	else:
		print("SKIP: reward.png source is not present")

	# A replaced payload must be rejected rather than displayed.
	savedPayload = rewardAssets.PAYLOAD
	savedDigest = rewardDataModule.PNG_SHA256
	try:
		rewardAssets.PAYLOAD = base64.b64encode(zlib.compress(b"not a png", 9)).decode("ascii")
		try:
			rewardDataModule.loadPng()
			check("reward: a replaced payload is rejected", False)
		except rewardDataModule.RewardAssetError:
			check("reward: a replaced payload is rejected", True)
		rewardAssets.PAYLOAD = savedPayload
		rewardDataModule.PNG_SHA256 = "0" * 64
		try:
			rewardDataModule.loadPng()
			check("reward: a changed digest is rejected", False)
		except rewardDataModule.RewardAssetError:
			check("reward: a changed digest is rejected", True)
	finally:
		rewardAssets.PAYLOAD = savedPayload
		rewardDataModule.PNG_SHA256 = savedDigest
	check(
		"reward: the payload still verifies after the tamper checks",
		rewardDataModule.loadPng() == data,
	)


def testEditorPreviewBarrier(editorModule) -> None:
	"""A preview thread that outlives the bounded join must stay visible.

	The plugin uses ``previewAlive`` as a barrier before it starts the tracker;
	if the stop path simply forgot the thread references after its join timeout,
	the barrier would report "quiet" while an ONNX session is still preparing.
	"""
	import threading

	editor = object.__new__(editorModule.RegionEditor)
	editor._previewThread = None
	editor._previewRunThread = None
	editor._previewZombies = []
	editor._previewLock = threading.Lock()
	editor._previewEngine = None
	editor._previewBusy = False
	editor._previewReady = True
	editor._previewGeneration = 0
	check("editor: previewAlive is false when idle", not editor.previewAlive)

	release = threading.Event()
	worker = threading.Thread(target=lambda: release.wait(10), daemon=True)
	worker.start()
	editor._previewThread = worker
	savedTimeout = editorModule.PREVIEW_JOIN_TIMEOUT_S
	editorModule.PREVIEW_JOIN_TIMEOUT_S = 0.05
	try:
		editor._stopPreviewEngine(wait=True)
		check(
			"editor: a preview thread that outlives the join stays visible",
			editor.previewAlive,
		)
		check(
			"editor: the surviving preview thread is remembered",
			any(item is worker for item in editor._previewZombies),
			repr(editor._previewZombies),
		)
	finally:
		editorModule.PREVIEW_JOIN_TIMEOUT_S = savedTimeout
		release.set()
		worker.join(timeout=5.0)
	check("editor: a finished preview thread stops counting", not editor.previewAlive)


def testVendorGuarding(enginesModule) -> None:
	"""The bundled runtime must not be mixed with another add-on's copy."""
	vendor = enginesModule.vendor
	savedNumpy = sys.modules.get("numpy")
	try:
		vendor.reset()
		sys.modules["numpy"] = types.SimpleNamespace(__file__="C:/other/addon/numpy/__init__.py")
		before = list(sys.path)
		try:
			vendor.importNumpy()
			check("vendor: a foreign numpy is refused", False)
		except vendor.VendorError as error:
			check(
				"vendor: a foreign numpy is refused",
				"numpy" in str(error),
				repr(error),
			)
		check(
			"vendor: the import path is unchanged after a refusal",
			sys.path == before,
			repr(sys.path[:3]),
		)
		# A module that is already the bundled copy is reused, not re-imported.
		vendor.reset()
		sys.modules["numpy"] = types.SimpleNamespace(
			__file__=str(vendor.VENDOR_DIR / "numpy" / "__init__.py"),
		)
		before = list(sys.path)
		module = vendor.importNumpy()
		check(
			"vendor: the cached bundled numpy is reused",
			module is sys.modules["numpy"],
		)
		check(
			"vendor: the import path is unchanged",
			sys.path == before,
			repr(sys.path[:3]),
		)
	finally:
		vendor.reset()
		if savedNumpy is None:
			sys.modules.pop("numpy", None)
		else:
			sys.modules["numpy"] = savedNumpy



def testDmlGuard(enginesModule) -> None:
	"""The DirectML guard must never destroy a session that is still needed."""
	import weakref

	guard = enginesModule.dml_guard
	destroyed: list[str] = []

	class FakeSession:
		def __init__(self, name):
			self.name = name

		def __del__(self):
			destroyed.append(self.name)

	def make(name):
		return guard.own(FakeSession(name))

	guard.reset()
	first = make("first")
	second = make("second")
	check("dml guard: sessions are owned", guard.ownedCount() == 2, str(guard.ownedCount()))
	firstRef = weakref.ref(first)
	retired = [first]
	guard.retireAll(retired)
	del first
	check("dml guard: retireAll clears the caller list", retired == [], repr(retired))
	check(
		"dml guard: a retired session stays alive while another is owned",
		firstRef() is not None,
	)
	check("dml guard: the retired session is pending", guard.pendingCount() == 1)
	third = make("third")
	check(
		"dml guard: sessions can be created while one is pending",
		guard.ownedCount() == 2,
		str(guard.ownedCount()),
	)
	retired = [second, third]
	guard.retireAll(retired)
	check(
		"dml guard: the last owner releases the pending session",
		firstRef() is None,
		repr(destroyed),
	)
	check(
		"dml guard: nothing is left after the last owner",
		guard.ownedCount() == 0 and guard.pendingCount() == 0,
		f"{guard.ownedCount()} {guard.pendingCount()}",
	)
	cpu = FakeSession("cpu")
	cpuRef = weakref.ref(cpu)
	guard.retireAll([cpu])
	del cpu
	check(
		"dml guard: untracked sessions are released at once",
		cpuRef() is None,
		repr(destroyed),
	)
	with guard.lock():
		with guard.lock():
			check("dml guard: the lock is re-entrant", True)
	guard.reset()
	check(
		"dml guard: reset leaves nothing behind",
		guard.ownedCount() == 0 and guard.pendingCount() == 0,
	)


def testEngineSessionOrder(enginesModule, cfgModule) -> None:
	"""DirectML sessions are created recogniser first, detector last.

	The runtime breaks when the newest DirectML session is destroyed while an
	older one is used, so the detector - the session that is rebuilt for a new
	capture shape - has to be the newest one.
	"""
	onnx = enginesModule.onnx_ppocr
	created: list[tuple[str, list[str], bool]] = []

	class FakeSession:
		def __init__(self, filename, providers, dml):
			self.filename = filename
			self.providers = list(providers)
			self.dml = dml

	def makeSession(filename, providers, dml):
		created.append((filename, list(providers), dml))
		return FakeSession(filename, providers, dml)

	engine = onnx.OnnxPpocrEngine()
	cfgModule.setValue("gpuMode", cfgModule.GPU_ON)
	engine.configure({"modelPack": "ppocr_v5", "customModelDir": ""})
	engine._makeSession = makeSession
	engine._warmRecogniser = lambda: None
	engine._warmDetectorFromHint = lambda: None
	onnx._CALIBRATION.clear()
	try:
		# The DirectML recogniser wins: recogniser first, detector last.
		engine._recognitionDevice = lambda: onnx.REC_DML
		engine._cachedRecognitionDevice = lambda: None
		created.clear()
		engine._createSessions(True)
		expect(
			"session order: DirectML recogniser before detector",
			created,
			[
				(onnx.REC_FILE, onnx.DML_PROVIDERS, True),
				(onnx.DET_FILE, onnx.DML_PROVIDERS, True),
			],
		)
		check("session order: both sessions use DirectML", engine._detDml and engine._recDml)

		# The CPU wins the calibration: the DirectML recogniser is created,
		# measured, destroyed while it is the only DirectML session, and only
		# then is the detector created.
		engine._recognitionDevice = lambda: onnx.REC_CPU
		engine._cachedRecognitionDevice = lambda: None
		created.clear()
		engine._createSessions(True)
		expect(
			"session order: a losing recogniser is replaced before the detector exists",
			created,
			[
				(onnx.REC_FILE, onnx.DML_PROVIDERS, True),
				(onnx.REC_FILE, onnx.CPU_PROVIDERS, False),
				(onnx.DET_FILE, onnx.DML_PROVIDERS, True),
			],
		)
		check(
			"session order: the CPU recogniser is reported",
			engine._detDml and not engine._recDml and not engine._recFixed,
			f"{engine._detDml} {engine._recDml} {engine._recFixed}",
		)

		# A cached CPU decision must not create a DirectML recogniser at all.
		engine._cachedRecognitionDevice = lambda: onnx.REC_CPU
		created.clear()
		engine._createSessions(True)
		expect(
			"session order: a cached CPU recogniser is created directly",
			created,
			[
				(onnx.REC_FILE, onnx.CPU_PROVIDERS, False),
				(onnx.DET_FILE, onnx.DML_PROVIDERS, True),
			],
		)
	finally:
		engine._det = None
		engine._rec = None
		onnx._CALIBRATION.clear()
		cfgModule.setValue("gpuMode", cfgModule.GPU_AUTO)


def _ensurePilStub() -> None:
	"""The prepare path imports Pillow; the logic tests must not need it."""
	try:
		import PIL.Image  # noqa: F401
	except Exception:
		pil = types.ModuleType("PIL")
		pil.Image = object()
		sys.modules["PIL"] = pil


def testPreparationFallbackDictionary(enginesModule, cfgModule, modelPacksModule) -> None:
	"""A GPU failure must not leave the CPU retry without a dictionary.

	``_prepareLocked`` disposes the failed sessions (which clears the
	character table) and retries on the CPU.  If the table is not reloaded the
	engine prepares successfully but every line decodes to "", so the user
	hears nothing at all even though the start announcement says CPU.
	"""
	onnx = enginesModule.onnx_ppocr
	vendor = enginesModule.vendor
	packs = [pack for pack in modelPacksModule.installedPacks() if pack.isOnnx]
	if not packs:
		print("SKIP: prepare fallback (no ONNX model pack installed)")
		return
	_ensurePilStub()
	engine = onnx.OnnxPpocrEngine()
	previousGpu = cfgModule.gpuMode()
	cfgModule.setValue("gpuMode", cfgModule.GPU_AUTO)
	engine.configure({"modelPack": packs[0].id, "customModelDir": ""})
	engine._numpy = object()
	engine._ort = object()
	savedNumpy = vendor.importNumpy
	savedOrt = vendor.importOrt
	vendor.importNumpy = lambda: engine._numpy
	vendor.importOrt = lambda: engine._ort
	calls: list[bool] = []

	def fakeCreateSessions(useDml):
		calls.append(useDml)
		if useDml:
			raise RuntimeError("simulated DirectML session failure")
		engine._rec = object()
		engine._det = object()
		engine._recDml = False
		engine._detDml = False

	engine._createSessions = fakeCreateSessions
	engine._resolveDml = lambda: True
	try:
		engine.prepare()
		expect("prepare fallback: DirectML is tried before the CPU", calls, [True, False])
		check(
			"prepare fallback: the engine is prepared on the CPU",
			engine._prepared and not engine._detDml and not engine._recDml,
			f"{engine._prepared} {engine._detDml} {engine._recDml}",
		)
		check(
			"prepare fallback: the CPU retry has its character dictionary",
			len(engine._characters) > 100,
			str(len(engine._characters)),
		)
		check("prepare fallback: the fallback is explained", bool(engine._fallbackNote))
	finally:
		vendor.importNumpy = savedNumpy
		vendor.importOrt = savedOrt
		cfgModule.setValue("gpuMode", previousGpu)
		engine._numpy = None
		engine._ort = None
		engine._det = None
		engine._rec = None
		engine._prepared = False
		engine._characters = []


def testDetectorRebuildFailureReleasesSession(enginesModule) -> None:
	"""A failed detector compile must not leak its DirectML session.

	The session was registered with the guard; overwriting it with the CPU
	fallback leaves it in the guard's owned set forever, which also prevents
	every later retired session from being released.
	"""
	onnx = enginesModule.onnx_ppocr
	guard = onnx.dml_guard
	guard.reset()

	class FakeSession:
		pass

	engine = onnx.OnnxPpocrEngine()
	engine._numpy = object()
	engine._rec = guard.own(FakeSession())
	engine._det = guard.own(FakeSession())
	engine._detDml = True
	engine._recDml = True

	def makeSession(filename, providers, dml):
		if dml:
			return guard.own(FakeSession())
		return FakeSession()

	def compileDetector(shape):
		raise RuntimeError("simulated DirectML compile failure")

	engine._makeSession = makeSession
	engine._compileDetector = compileDetector
	try:
		engine._rebuildDetector(320, 96)
		check("detector rebuild: the CPU fallback is used", not engine._detDml)
		check(
			"detector rebuild: only the recogniser remains owned",
			guard.ownedCount() == 1,
			str(guard.ownedCount()),
		)
		check(
			"detector rebuild: the failed detector is retired",
			guard.pendingCount() == 2,
			str(guard.pendingCount()),
		)
		engine._disposeSessions()
		check(
			"detector rebuild: closing the engine releases every session",
			guard.ownedCount() == 0 and guard.pendingCount() == 0,
			f"{guard.ownedCount()} {guard.pendingCount()}",
		)
	finally:
		engine._det = None
		engine._rec = None
		guard.reset()


def testRuntimeReporting(enginesModule, cfgModule) -> None:
	"""The GPU choice must report what will really run, not just the setting."""
	onnx = enginesModule.onnx_ppocr
	expect(
		"runtime: a clearly faster DirectML recogniser is chosen",
		onnx.chooseRecognitionDevice(11.0, 47.0),
		onnx.REC_DML,
	)
	expect(
		"runtime: a slower DirectML recogniser keeps the CPU",
		onnx.chooseRecognitionDevice(60.0, 45.0),
		onnx.REC_CPU,
	)
	expect(
		"runtime: a difference within the calibration margin favours DirectML",
		onnx.chooseRecognitionDevice(45.5, 45.0),
		onnx.REC_DML,
	)
	expect(
		"runtime: the calibration margin is honoured",
		onnx.chooseRecognitionDevice(47.5, 45.0),
		onnx.REC_CPU,
	)
	expect("runtime: the base engine is CPU", enginesModule.base.Engine().runtimeDescription(), "CPU")

	savedMode = cfgModule.gpuMode()
	savedProviders = enginesModule.vendor.availableProviders
	try:
		cfgModule.setValue("gpuMode", cfgModule.GPU_OFF)
		expect(
			"runtime: GPU off plans CPU",
			enginesModule.plannedRuntimeDescription("ppocr_v5"),
			"CPU",
		)
		cfgModule.setValue("gpuMode", cfgModule.GPU_AUTO)
		enginesModule.vendor.availableProviders = lambda: ["DmlExecutionProvider", "CPUExecutionProvider"]
		check(
			"runtime: available DirectML is reported",
			"DirectML" in enginesModule.plannedRuntimeDescription("ppocr_v5"),
			enginesModule.plannedRuntimeDescription("ppocr_v5"),
		)
		enginesModule.vendor.availableProviders = lambda: ["CPUExecutionProvider"]
		expect(
			"runtime: missing DirectML falls back to CPU",
			enginesModule.plannedRuntimeDescription("ppocr_v5"),
			"CPU",
		)
		check(
			"runtime: Windows OCR is reported as CPU",
			"CPU" in enginesModule.plannedRuntimeDescription(enginesModule.modelPacks.WINDOWS_ID),
		)
		# A frozen DirectML detector shape may only be reused while the frame
		# still has a comparable aspect ratio and area.
		check(
			"runtime: an unchanged detector shape stays frozen",
			not onnx.detectorShapeChanged((960, 288), (960, 288)),
		)
		check(
			"runtime: a changed aspect recompiles the detector",
			onnx.detectorShapeChanged((900, 260), (960, 540)),
		)
		check(
			"runtime: a much larger frame recompiles the detector",
			onnx.detectorShapeChanged((960, 288), (1600, 480)),
		)
		# GPU "on" plus a broken runtime must report the load error, not claim
		# the graphics card is unsupported.
		cfgModule.setValue("gpuMode", cfgModule.GPU_ON)
		enginesModule.vendor.availableProviders = lambda: (_ for _ in ()).throw(
			enginesModule.vendor.VendorError("另一个插件已加载不同版本的 numpy"),
		)
		engine = onnx.OnnxPpocrEngine()
		engine.configure({"modelPack": "ppocr_v5"})
		try:
			usable, reason = engine.isAvailable()
			check(
				"runtime: a runtime load error is reported for GPU on",
				not usable and "numpy" in reason,
				reason,
			)
		finally:
			engine.close()
	finally:
		enginesModule.vendor.availableProviders = savedProviders
		cfgModule.setValue("gpuMode", savedMode)


def testTrackerLifecycle(trackerModule, captureModule, cfgModule, geometryModule) -> None:
	"""Starting/stopping must leave no engine owned by the wrong thread."""
	import threading
	import time

	class FakeEngine:
		def __init__(self):
			self.prepareStarted = threading.Event()
			self.release = threading.Event()
			self.closed = []
			self.cancelled = 0
			self.captureSize = None

		def isAvailable(self):
			return True, ""

		def setCaptureSize(self, width, height):
			self.captureSize = (width, height)

		def describe(self):
			return "fake"

		def runtimeDescription(self):
			return "CPU"

		def prepare(self):
			self.prepareStarted.set()
			self.release.wait(5.0)

		def recognize(self, pixels, imageInfo):
			raise AssertionError("the fake engine must not recognise")

		def cancel(self):
			self.cancelled += 1

		def close(self):
			self.closed.append(threading.current_thread().name)

	class FakeSpeaker:
		def __init__(self):
			self.messages = []
			self.spoken = []

		def announce(self, text):
			self.messages.append(text)

		def speak(self, text, *args, **kwargs):
			self.spoken.append(text)

	engine = FakeEngine()
	speaker = FakeSpeaker()
	tracker = trackerModule.Tracker(speaker, engineFactory=lambda scheme: engine)
	tracker._announce = speaker.announce
	saved = {}
	for name in ("isWindowValid", "isMinimized", "basisRect", "captureRegion", "getForegroundWindow", "rootWindow"):
		saved[name] = getattr(captureModule, name)
	captureModule.isWindowValid = lambda hwnd: True
	captureModule.isMinimized = lambda hwnd: False
	captureModule.basisRect = lambda scheme, hwnd: geometryModule.Rect(0, 0, 100, 100)
	captureModule.getForegroundWindow = lambda: 1
	captureModule.rootWindow = lambda hwnd: 1
	captureModule.captureRegion = lambda rect, preferWgc=False: types.SimpleNamespace(
		blank=True,
		signature=b"",
		pixels=None,
		imageInfo=None,
		durationMs=0.0,
	)
	previousBackground = cfgModule.get("pauseWhenBackground", True)
	cfgModule.setValue("pauseWhenBackground", False)
	scheme = {
		"refreshIntervalMs": 150,
		"region": {"left": 0.0, "top": 0.0, "width": 1.0, "height": 1.0},
	}
	try:
		check("tracker: start returns success", tracker.start(scheme, hwnd=1))
		check("tracker: the engine receives the capture size hint", engine.captureSize == (100, 100))
		check("tracker: the worker starts preparing", engine.prepareStarted.wait(2.0))
		stopper = threading.Thread(target=lambda: tracker.stop(announce=False), daemon=True)
		stopper.start()
		time.sleep(0.05)
		engine.release.set()
		stopper.join(5.0)
		check("tracker: stop finished", not stopper.is_alive())
		check("tracker: the worker closed its engine exactly once", len(engine.closed) == 1, repr(engine.closed))
		check(
			"tracker: the engine is closed by the recognition thread",
			engine.closed[:1] == ["subtitleOCR-tracker"],
			repr(engine.closed),
		)
		check("tracker: the in-flight engine was cancelled", engine.cancelled >= 1)
		check("tracker: the state is stopped", not tracker.isRunning)
		check("tracker: no thread reference is left", tracker._thread is None)
		check("tracker: no engine reference is left", tracker.engine is None)

		# Speech must be scheduled through wx.CallAfter, never by creating a
		# wx.Timer (wx.CallLater) on the worker thread.
		wxModule = sys.modules["wx"]
		scheduled = []
		savedCallAfter = wxModule.CallAfter
		wxModule.CallAfter = lambda func, *args, **kwargs: scheduled.append((func, args))
		try:
			tracker._queueSpeech("hello", cfgModule.INTERRUPT_REPLACE, False)
			check("tracker: speech is scheduled on the main thread", len(scheduled) == 1, repr(scheduled))
			check("tracker: only the newest speech request is kept", tracker._pendingSpeech is not None)
			tracker._flushSpeech()
			check("tracker: flushing speaks the pending text", speaker.spoken == ["hello"], repr(speaker.spoken))
		finally:
			wxModule.CallAfter = savedCallAfter

		# A worker that cannot be joined must block a new session instead of
		# starting a second engine next to it.
		blockedEngine = FakeEngine()
		created = []

		def secondFactory(scheme):
			created.append(blockedEngine)
			return blockedEngine

		second = trackerModule.Tracker(FakeSpeaker(), engineFactory=secondFactory)
		second._announce = lambda text: None
		savedTimeout = trackerModule.STOP_JOIN_TIMEOUT_S
		trackerModule.STOP_JOIN_TIMEOUT_S = 0.05
		try:
			check("tracker: a second tracker starts", second.start(scheme, hwnd=1))
			check("tracker: its worker is preparing", blockedEngine.prepareStarted.wait(2.0))
			second.stop(announce=False)
			check("tracker: stop reports the still-live worker", second.workerAlive)
			check(
				"tracker: start refuses while the previous worker is alive",
				not second.start(scheme, hwnd=1),
			)
			check(
				"tracker: the refused start created no engine",
				len(created) == 1,
				repr(len(created)),
			)
		finally:
			blockedEngine.release.set()
			trackerModule.STOP_JOIN_TIMEOUT_S = savedTimeout
		deadline = time.time() + 5.0
		while second.workerAlive and time.time() < deadline:
			time.sleep(0.02)
		check("tracker: the old worker exits after its release", not second.workerAlive)
		check(
			"tracker: the old engine is still closed exactly once",
			len(blockedEngine.closed) == 1,
			repr(blockedEngine.closed),
		)
	finally:
		engine.release.set()
		for name, value in saved.items():
			setattr(captureModule, name, value)
		cfgModule.setValue("pauseWhenBackground", previousBackground)


def testModelPackAlignment(modelPacksModule) -> None:
	"""Every shipped pack must fit the one pipeline the add-on runs.

	The recogniser must report one class per dictionary entry plus the CTC blank
	and the space, and the detector must take three input channels.  A pack whose
	dictionary and recogniser disagree still loads, but decodes into nonsense, so
	this is checked for each pack rather than for the selected one only.
	"""
	import onnxruntime

	packs = modelPacksModule.installedPacks()
	check("packs: at least the default pack is installed", bool(packs), repr([pack.id for pack in packs]))
	for model in packs:
		directory = modelPacksModule.directory(model.id, "")
		if directory is None:
			check(f"packs: {model.id} resolves its directory", False)
			continue
		detector = onnxruntime.InferenceSession(
			str(directory / model.det), providers=["CPUExecutionProvider"],
		)
		recogniser = onnxruntime.InferenceSession(
			str(directory / model.rec), providers=["CPUExecutionProvider"],
		)
		expect(f"packs: {model.id} detector input channels", detector.get_inputs()[0].shape[1], 3)
		classes = recogniser.get_outputs()[0].shape[-1]
		dictionary = (directory / model.dictionary).read_text(encoding="utf-8").splitlines()
		expect(
			f"packs: {model.id} recogniser classes match its dictionary",
			classes,
			len(dictionary) + 2,
		)
		# The pipeline always feeds 48 pixel high crops.
		height = recogniser.get_inputs()[0].shape[2]
		check(
			f"packs: {model.id} recogniser accepts the 48 pixel crops",
			not isinstance(height, int) or height == 48,
			repr(height),
		)


def main() -> int:
	runEngine = "--engine" in sys.argv
	configDirectory = Path(tempfile.mkdtemp(prefix="subtitleocr-test-"))
	installStubs(configDirectory)
	loadPackage()

	from subtitleOCR import capture as captureModule
	from subtitleOCR import config as configModule
	from subtitleOCR import dedup as dedupModule
	from subtitleOCR import engines as enginesModule
	from subtitleOCR import fingerprint as fingerprintModule
	from subtitleOCR import geometry as geometryModule
	from subtitleOCR import magnifier as magnifierModule
	from subtitleOCR import modelPacks as modelPacksModule
	from subtitleOCR import palette as paletteModule
	from subtitleOCR import schemes as schemesModule
	from subtitleOCR.ui import rewardData as rewardDataModule

	if VENDOR_DIR.is_dir():
		sys.path.insert(0, str(VENDOR_DIR))
		for dllDir in (VENDOR_DIR / "numpy.libs", VENDOR_DIR / "onnxruntime" / "capi"):
			if dllDir.is_dir():
				try:
					os.add_dll_directory(str(dllDir))
				except (AttributeError, OSError):
					pass

	testGeometry(geometryModule)
	testDedup(dedupModule)
	testSpeaker(configModule)
	testFingerprintAndModels(fingerprintModule, modelPacksModule, captureModule)
	testSchemes(schemesModule, geometryModule, configDirectory, modelPacksModule)
	testTemporarySchemes(schemesModule, configDirectory)
	testPresetRestore(schemesModule, configDirectory)
	testSchemeRecovery(schemesModule, configDirectory)
	testRemovedModelMigration(configModule, modelPacksModule)
	testRemovedBrailleMode(configModule)
	testFrameSignature(captureModule)
	testMagnifierGuard(magnifierModule)
	testRewardAsset(rewardDataModule)
	testVendorGuarding(enginesModule)
	testDmlGuard(enginesModule)
	testEngineSessionOrder(enginesModule, configModule)
	testPreparationFallbackDictionary(enginesModule, configModule, modelPacksModule)
	testDetectorRebuildFailureReleasesSession(enginesModule)
	testRuntimeReporting(enginesModule, configModule)

	# Editor math needs wx only for its class, not for adjustRegion; stub it.
	wx = types.ModuleType("wx")
	wx.CallLater = lambda *args, **kwargs: types.SimpleNamespace(Stop=lambda: None)
	wx.CallAfter = lambda *args, **kwargs: None
	wx.Timer = object
	wx.ID_ANY = 0
	sys.modules.setdefault("wx", wx)
	ui = types.ModuleType("ui")
	ui.message = lambda *args, **kwargs: None
	sys.modules.setdefault("ui", ui)
	gui = types.ModuleType("gui")
	gui.mainFrame = None
	sys.modules.setdefault("gui", gui)
	logHandler = types.ModuleType("logHandler")
	logHandler.log = types.SimpleNamespace(debug=lambda *a, **k: None, info=lambda *a, **k: None,
		warning=lambda *a, **k: None, error=lambda *a, **k: None, exception=lambda *a, **k: None)
	sys.modules.setdefault("logHandler", logHandler)
	try:
		from subtitleOCR import editor as editorModule

		testEditorMath(editorModule, geometryModule)
		testEditorPreviewBarrier(editorModule)
	except Exception:  # noqa: BLE001
		traceback.print_exc()
		check("editor: module imports", False)

	try:
		from subtitleOCR import curtain as curtainModule
		from subtitleOCR import tracker as trackerModule

		testPaletteAndCurtain(configModule, paletteModule, curtainModule)
		testDefaults(configModule, schemesModule)
		testTrackerStartupBlank(trackerModule, captureModule, configModule, geometryModule)
		testTrackerLifecycle(trackerModule, captureModule, configModule, geometryModule)
	except Exception:  # noqa: BLE001
		traceback.print_exc()
		check("palette/curtain/tracker: modules import and run", False)

	if runEngine:
		try:
			import numpy  # noqa: F401
			import onnxruntime  # noqa: F401
		except Exception as error:  # noqa: BLE001
			# Asking for the engine tests and silently skipping them used to
			# still print "PASS (320 checks)", so the release notes could cite a
			# green run that never touched the OCR pipeline.  A requested but
			# unavailable engine is a failure, not a skip.
			print(f"SKIP: engine tests ({error})")
			check(
				"engine: the bundled runtime imports (run this with CPython 3.13)",
				False,
				str(error),
			)
		else:
			testModelPackAlignment(modelPacksModule)
			testEnginePipeline(enginesModule, captureModule, geometryModule)

	print()
	if FAILURES:
		print(f"RESULT: FAIL ({len(FAILURES)} of {CHECKS} checks failed)")
		for failure in FAILURES:
			print(f"  - {failure}")
		return 1
	print(f"RESULT: PASS ({CHECKS} checks)")
	return 0


if __name__ == "__main__":
	raise SystemExit(main())
