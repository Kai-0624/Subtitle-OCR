# -*- coding: utf-8 -*-
"""Throwaway probe: fixed-shape DirectML design for the recogniser.

Compares the current natural-width recogniser input (which forces DirectML
into its slow dynamic-shape path) with a padded fixed-width input, and measures
the resulting end-to-end cost with the detector on DirectML.

    $env:PYTHONPATH = "tools\\.pydeps_dml"
    tools\\.venv312\\Scripts\\python.exe tools\\probe_fixed_rec.py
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
REC_WIDTH_MULTIPLE = 32
REC_MAX_WIDTH = 1600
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


def fixedRecognise(engine, rgb, box, fixedWidth=FIXED_WIDTH):
	numpy = engine._numpy
	left, top, right, bottom = box
	crop = rgb[top:bottom, left:right]
	cropHeight, cropWidth = crop.shape[:2]
	targetWidth = max(8, int(round(cropWidth * REC_HEIGHT / float(cropHeight))))
	targetWidth = min(targetWidth, fixedWidth)
	resized = engine._resize(crop, targetWidth, REC_HEIGHT)
	canvas = numpy.zeros((REC_HEIGHT, fixedWidth, 3), dtype=numpy.float32)
	normalized = (resized.astype(numpy.float32) / 255.0 - 0.5) / 0.5
	canvas[:, : normalized.shape[1]] = normalized
	blob = canvas.transpose(2, 0, 1)[None]
	outputs = engine._rec.run(None, {engine._rec.get_inputs()[0].name: blob})
	scores = outputs[0][0]
	indices = scores.argmax(axis=1)
	probabilities = scores[numpy.arange(scores.shape[0]), indices]
	return engines.onnx_ppocr.decodeCtc(indices, probabilities, engine._characters)


print("== detector: DirectML, fresh session, first shape 896x256 (real region) ==")
for provider in ("CPU", "DML"):
	providers = ["CPUExecutionProvider"] if provider == "CPU" else ["DmlExecutionProvider", "CPUExecutionProvider"]
	options = ort.SessionOptions()
	options.intra_op_num_threads = 1 if provider == "DML" else 4
	options.inter_op_num_threads = 1
	session = ort.InferenceSession(str(MODELS / "det.onnx"), options, providers=providers)
	blob = np.random.rand(1, 3, 256, 896).astype(np.float32)
	times = []
	for index in range(12):
		started = time.perf_counter()
		session.run(None, {session.get_inputs()[0].name: blob})
		times.append((time.perf_counter() - started) * 1000)
	print(f"  det {provider}: first {times[0]:.1f} ms, steady median {statistics.median(times[3:]):.2f} ms")

print("\n== recogniser: natural width (dynamic shapes) vs fixed 1600 ==")
engine = create_engine(cfg.GPU_OFF)
for text in TEXTS:
	grid, info = render(text)
	rgb = engine._pixelsToRgb(grid, info)
	boxes = engine._detect(rgb)
	if not boxes:
		print(f"  {text!r}: no boxes")
		continue
	box = boxes[0]
	natural, _score = engine._recognizeBox(rgb, box)
	naturalWidth = max(8, int(round((box[2] - box[0]) * REC_HEIGHT / float(box[3] - box[1]))))
	print(f"  {text!r}: natural width {naturalWidth} -> {natural!r}")
engine.close()

engine = create_engine(cfg.GPU_ON)
print("  rec provider:", engine._rec.get_providers()[0])
for text in TEXTS:
	grid, info = render(text)
	rgb = engine._pixelsToRgb(grid, info)
	boxes = engine._detect(rgb)
	if not boxes:
		continue
	box = boxes[0]
	natural, _score = engine._recognizeBox(rgb, box)
	fixed, _score2 = fixedRecognise(engine, rgb, box)
	print(f"  {text!r}: natural={natural!r} fixed1600={fixed!r} same={natural == fixed}")
	times = []
	for index in range(8):
		started = time.perf_counter()
		fixedRecognise(engine, rgb, box)
		times.append((time.perf_counter() - started) * 1000)
	print(f"    fixed-1600 steady median {statistics.median(times[2:]):.2f} ms")

print("\n== simulated end to end: DML detector (fast shape) + DML rec fixed 1600 ==")
grid, info = render("Test subtitle 12345")
rgb = engine._pixelsToRgb(grid, info)
# Warm the detector with the real shape first.
engine._detect(rgb)
total = []
for index in range(10):
	started = time.perf_counter()
	boxes = engine._detect(rgb)
	for box in boxes:
		fixedRecognise(engine, rgb, box)
	total.append((time.perf_counter() - started) * 1000)
print(f"  {len(boxes)} lines: first {total[0]:.1f} ms, steady median {statistics.median(total[2:]):.2f} ms")
engine.close()
