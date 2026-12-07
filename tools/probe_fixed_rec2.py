# -*- coding: utf-8 -*-
"""Throwaway probe: clean DirectML sessions warmed with the exact runtime shapes.

    $env:PYTHONPATH = "tools\\.pydeps_dml"
    tools\\.venv312\\Scripts\\python.exe tools\\probe_fixed_rec2.py
"""

from __future__ import annotations

import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
import test_module_load as harness  # noqa: E402

import numpy as np  # noqa: E402
import onnxruntime as ort  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

PLUGIN = ROOT / "addon" / "globalPlugins" / "subtitleOCR"
MODELS = PLUGIN / "models" / "ppocr_v5"
REC_HEIGHT = 48
FIXED_WIDTH = 1600

config_directory = Path(tempfile.mkdtemp(prefix="probe-config-"))
harness.installStubs(config_directory)
harness.loadPackage()
from subtitleOCR import capture  # noqa: E402
from subtitleOCR import config as cfg  # noqa: E402
from subtitleOCR import engines  # noqa: E402

vendor = engines.onnx_ppocr.vendor
vendor.importNumpy = lambda: np
vendor.importOrt = lambda: ort
vendor.availableProviders = lambda: list(ort.get_available_providers())

TEXTS = (
	"Test subtitle 12345",
	"第二行字幕",
	"什么？天哪天哪，这里真的有钱",
	"我知道",
	"别，我要送给你，我不想要",
)


def render(text, size=40, width=1600, height=180):
	image = Image.new("RGB", (width, height), (12, 12, 12))
	draw = ImageDraw.Draw(image)
	font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", size)
	draw.text((30, 30), text, font=font, fill=(255, 255, 255))
	array = np.asarray(image.convert("RGB"), dtype=np.uint8)
	bgra = np.dstack(
		[array[:, :, 2], array[:, :, 1], array[:, :, 0], np.full(array.shape[:2], 255, np.uint8)],
	)
	grid = capture._toPixelGrid(bgra.tobytes(), width, height)
	info = sys.modules["contentRecog"].RecogImageInfo(0, 0, width, height, 1)
	return grid, info


def create_engine(gpu_mode):
	cfg.setValue("gpuMode", gpu_mode)
	engine = engines.onnx_ppocr.OnnxPpocrEngine()
	engine.configure({"detLimitSide": 960, "modelPack": "ppocr_v5", "customModelDir": ""})
	engine.prepare()
	return engine


def new_session(path, providers, threads=1):
	options = ort.SessionOptions()
	options.intra_op_num_threads = threads
	options.inter_op_num_threads = 1
	options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
	return ort.InferenceSession(str(path), options, providers=providers)


cpu_engine = create_engine(cfg.GPU_OFF)
natural_text = {}
natural_width = {}
for text in TEXTS:
	grid, info = render(text)
	rgb = cpu_engine._pixelsToRgb(grid, info)
	boxes = cpu_engine._detect(rgb)
	box = boxes[0]
	natural_text[text] = cpu_engine._recognizeBox(rgb, box)[0]
	natural_width[text] = max(8, int(round((box[2] - box[0]) * REC_HEIGHT / float(box[3] - box[1]))))
cpu_engine.close()

print("== recogniser: DirectML session whose first shape is the fixed width 1600 ==")
rec = new_session(MODELS / "rec.onnx", ["DmlExecutionProvider", "CPUExecutionProvider"])
name = rec.get_inputs()[0].name
warm = np.zeros((1, 3, REC_HEIGHT, FIXED_WIDTH), dtype=np.float32)
started = time.perf_counter()
rec.run(None, {name: warm})
print(f"  first (compile) call: {(time.perf_counter()-started)*1000:.1f} ms")
engine = create_engine(cfg.GPU_ON)

def fixed_rgb(engine_obj, rgb, box):
	left, top, right, bottom = box
	crop = rgb[top:bottom, left:right]
	cropHeight, cropWidth = crop.shape[:2]
	targetWidth = min(max(8, int(round(cropWidth * REC_HEIGHT / float(cropHeight)))), FIXED_WIDTH)
	resized = engine_obj._resize(crop, targetWidth, REC_HEIGHT)
	canvas = np.zeros((REC_HEIGHT, FIXED_WIDTH, 3), dtype=np.float32)
	canvas[:, : resized.shape[1]] = (resized.astype(np.float32) / 255.0 - 0.5) / 0.5
	return canvas.transpose(2, 0, 1)[None]

all_ok = True
for text in TEXTS:
	grid, info = render(text)
	rgb = engine._pixelsToRgb(grid, info)
	box = engine._detect(rgb)[0]
	blob = fixed_rgb(engine, rgb, box)
	times = []
	texts = []
	for index in range(8):
		started = time.perf_counter()
		outputs = rec.run(None, {name: blob})
		times.append((time.perf_counter() - started) * 1000)
		scores = outputs[0][0]
		indices = scores.argmax(axis=1)
		probabilities = scores[np.arange(scores.shape[0]), indices]
		texts.append(engines.onnx_ppocr.decodeCtc(indices, probabilities, engine._characters)[0].strip())
	same = texts[-1] == natural_text[text]
	all_ok = all_ok and same
	print(
		f"  {text!r}: natural width {natural_width[text]}, steady {statistics.median(times[1:]):.2f} ms, "
		f"same-as-natural={same} {'' if same else (natural_text[text], texts[-1])}",
	)
print("  all fixed-padding results match natural:", all_ok)

print("\n== end to end: DirectML detector (896x256, warmed) + recogniser fixed 1600 ==")
grid, info = render("Test subtitle 12345", width=900, height=260)
rgb = engine._pixelsToRgb(grid, info)
engine._detect(rgb)  # compile detector for this shape
boxes = engine._detect(rgb)
total = []
for index in range(10):
	started = time.perf_counter()
	boxes = engine._detect(rgb)
	for box in boxes:
		blob = fixed_rgb(engine, rgb, box)
		rec.run(None, {name: blob})
	total.append((time.perf_counter() - started) * 1000)
print(f"  {len(boxes)} lines, first {total[0]:.1f} ms, steady median {statistics.median(total[2:]):.2f} ms")
engine.close()
