# -*- coding: utf-8 -*-
"""Throwaway probe: where the time goes inside the current pipeline stages.

    $env:PYTHONPATH = "tools\\.pydeps_dml"
    tools\\.venv312\\Scripts\\python.exe tools\\probe_stages.py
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
onnx_module = engines.onnx_ppocr


def render(text, size=40, width=1920, height=270):
	image = Image.new("RGB", (width, height), (12, 12, 12))
	draw = ImageDraw.Draw(image)
	font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", size)
	draw.text((40, 60), text, font=font, fill=(255, 255, 255))
	draw.text((40, 160), "第二行字幕内容", font=font, fill=(255, 255, 255))
	array = np.asarray(image.convert("RGB"), dtype=np.uint8)
	bgra = np.dstack(
		[array[:, :, 2], array[:, :, 1], array[:, :, 0], np.full(array.shape[:2], 255, np.uint8)],
	)
	grid = capture._toPixelGrid(bgra.tobytes(), width, height)
	info = sys.modules["contentRecog"].RecogImageInfo(0, 0, width, height, 1)
	return grid, info


def make(mode):
	cfg.setValue("gpuMode", mode)
	engine = onnx_module.OnnxPpocrEngine()
	engine.configure({"detLimitSide": 960, "modelPack": "ppocr_v5", "customModelDir": ""})
	engine.prepare()
	return engine


def timed(fn, repeat=8):
	values = []
	for index in range(repeat):
		started = time.perf_counter()
		result = fn()
		values.append((time.perf_counter() - started) * 1000)
	return values, result


grid, info = render("什么？天哪天哪，这里真的有钱")
for mode in (cfg.GPU_OFF, cfg.GPU_ON):
	engine = make(mode)
	print(f"\n== {mode} usedProvider={engine._usedProvider}")
	inspect = engine._pixelsToRgb(grid, info)
	times, rgb = timed(lambda: engine._pixelsToRgb(grid, info))
	print(f"  pixelsToRgb        {statistics.median(times):7.2f} ms  {rgb.shape}")

	times, boxes = timed(lambda: engine._detect(rgb))
	print(f"  _detect total      {statistics.median(times):7.2f} ms  boxes={boxes}")
	# Break the detector down by re-implementing its parts.
	height, width = rgb.shape[:2]
	scale = min(engine._limitSide / float(max(width, height)), 1.0)
	targetWidth = max(32, int(width * scale) // 32 * 32)
	targetHeight = max(32, int(height * scale) // 32 * 32)
	times, resized = timed(lambda: engine._resize(rgb, targetWidth, targetHeight))
	print(f"    resize           {statistics.median(times):7.2f} ms  -> {resized.shape}")
	times, array = timed(lambda: (resized.astype(np.float32) / 255.0 - 0.5) / 0.5)
	print(f"    normalise        {statistics.median(times):7.2f} ms")
	times, blob = timed(lambda: array.transpose(2, 0, 1)[None])
	print(f"    transpose        {statistics.median(times):7.2f} ms")
	times, outputs = timed(lambda: engine._det.run(None, {engine._det.get_inputs()[0].name: blob}))
	print(f"    det session.run  {statistics.median(times):7.2f} ms")
	probability = outputs[0][0, 0]
	times, detected = timed(lambda: onnx_module.detectBoxes(probability, width, height, np))
	print(f"    detectBoxes      {statistics.median(times):7.2f} ms  boxes={len(detected)}")
	binary = probability > onnx_module.DET_BINARIZE
	times, components = timed(lambda: onnx_module.componentBoxes(binary, np))
	print(f"      componentBoxes {statistics.median(times):7.2f} ms  runs={len(components)}")

	times, rec = timed(lambda: engine._recognizeBox(rgb, boxes[0]))
	print(f"  _recognizeBox      {statistics.median(times):7.2f} ms text={rec[0]!r}")
	engine.close()
