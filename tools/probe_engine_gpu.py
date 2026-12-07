# -*- coding: utf-8 -*-
"""Throwaway probe: compare the reworked engine on CPU and DirectML.

Run with:
    $env:PYTHONPATH = "tools\\.pydeps_dml"
    tools\\.venv312\\Scripts\\python.exe tools\\probe_engine_gpu.py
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


def render(width=900, height=260):
	image = Image.new("RGB", (width, height), (12, 12, 12))
	draw = ImageDraw.Draw(image)
	font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 40)
	draw.text((30, 30), "Test subtitle 12345", font=font, fill=(255, 255, 255))
	draw.text((30, 120), "第二行字幕", font=font, fill=(255, 255, 255))
	array = np.asarray(image.convert("RGB"), dtype=np.uint8)
	bgra = np.dstack(
		[array[:, :, 2], array[:, :, 1], array[:, :, 0], np.full(array.shape[:2], 255, np.uint8)],
	)
	grid = capture._toPixelGrid(bgra.tobytes(), width, height)
	info = sys.modules["contentRecog"].RecogImageInfo(0, 0, width, height, 1)
	return grid, info


def measure(gpu_mode, repeats=8):
	cfg.setValue("gpuMode", gpu_mode)
	engine = engines.onnx_ppocr.OnnxPpocrEngine()
	engine.configure({"detLimitSide": 960, "modelPack": "ppocr_v5", "customModelDir": ""})
	engine.setCaptureSize(900, 260)
	usable, reason = engine.isAvailable()
	print(f"\n== gpuMode={gpu_mode} usable={usable} {reason!r}")
	if not usable:
		return
	started = time.perf_counter()
	engine.prepare()
	print(
		f"prepare: {(time.perf_counter()-started)*1000:.0f} ms, "
		f"runtime={engine.runtimeDescription()!r} "
		f"detDml={engine._detDml} recDml={engine._recDml} fixed={engine._recFixed}"
	)
	grid, info = render()
	durations = []
	text = ""
	for index in range(repeats):
		started = time.perf_counter()
		result = engine.recognize(grid, info)
		durations.append((time.perf_counter() - started) * 1000)
		text = result.joinText()
	print(f"text: {text!r} lines={len(result.lines)}")
	print(f"durations: {[round(item) for item in durations]}")
	print(f"steady median: {statistics.median(durations[2:]):.1f} ms")
	engine.close()


measure(cfg.GPU_OFF)
measure(cfg.GPU_ON)
