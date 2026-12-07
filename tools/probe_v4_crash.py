# -*- coding: utf-8 -*-
"""Throwaway probe: reproduce the reported PP-OCRv4 crash.

Run with:
    $env:PYTHONPATH = "tools\\.pydeps_dml"
    tools\\.venv312\\Scripts\\python.exe tools\\probe_v4_crash.py <scenario>

Each scenario runs in its own process because a native crash kills the
interpreter without a Python traceback.  The last printed line tells us how
far the engine got.
"""

from __future__ import annotations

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
from subtitleOCR import config as cfg  # noqa: E402
from subtitleOCR import engines  # noqa: E402

vendor = engines.onnx_ppocr.vendor
vendor.importNumpy = lambda: np
vendor.importOrt = lambda: ort
vendor.availableProviders = lambda: list(ort.get_available_providers())


class Info:
	def __init__(self, width, height):
		self.recogWidth = width
		self.recogHeight = height


def render(width=900, height=260, second="Second line 67890"):
	image = Image.new("RGB", (width, height), (12, 12, 12))
	draw = ImageDraw.Draw(image)
	font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 40)
	draw.text((30, 30), "Test subtitle 12345", font=font, fill=(255, 255, 255))
	draw.text((30, 120), second, font=font, fill=(255, 255, 255))
	array = np.asarray(image.convert("RGB"), dtype=np.uint8)
	bgra = np.dstack(
		[array[:, :, 2], array[:, :, 1], array[:, :, 0], np.full(array.shape[:2], 255, np.uint8)],
	)
	return bgra.tobytes(), Info(width, height)


def step(message):
	print(message, flush=True)


def new_engine(pack, gpu_mode):
	cfg.setValue("gpuMode", gpu_mode)
	engine = engines.onnx_ppocr.OnnxPpocrEngine()
	engine.configure({"detLimitSide": 960, "modelPack": pack, "customModelDir": ""})
	return engine


def run_engine(pack, gpu_mode, width=900, height=260, repeats=3):
	engine = new_engine(pack, gpu_mode)
	engine.setCaptureSize(width, height)
	usable, reason = engine.isAvailable()
	step(f"  isAvailable={usable} {reason!r}")
	if not usable:
		return
	started = time.perf_counter()
	engine.prepare()
	step(
		"  prepare %.0f ms runtime=%s note=%r"
		% ((time.perf_counter() - started) * 1000.0, engine.runtimeDescription(), engine.runtimeNote()),
	)
	pixels, info = render(width, height)
	for index in range(repeats):
		started = time.perf_counter()
		result = engine.recognize(pixels, info)
		step(
			"  run %d %.1f ms lines=%d %r"
			% (
				index,
				(time.perf_counter() - started) * 1000.0,
				len(result.lines),
				[line.text for line in result.lines],
			),
		)
	engine.close()
	step("  closed")


def main():
	scenario = sys.argv[1] if len(sys.argv) > 1 else "v4-auto"
	step(f"scenario={scenario}")
	if scenario == "v4-switch":
		# Force the calibration to move the recogniser back to the CPU.  This
		# runs _switchRecogniserToCpu, which destroys the DirectML recogniser
		# right after it has been warmed up and measured.
		engines.onnx_ppocr.chooseRecognitionDevice = lambda *args, **kwargs: engines.onnx_ppocr.REC_CPU
		run_engine("ppocr_v4", cfg.GPU_ON)
		return
	if scenario == "v5-switch":
		engines.onnx_ppocr.chooseRecognitionDevice = lambda *args, **kwargs: engines.onnx_ppocr.REC_CPU
		run_engine("ppocr_v5", cfg.GPU_ON)
		return
	if scenario.startswith("v4-"):
		mode = scenario.split("-", 1)[1]
		run_engine("ppocr_v4", {"auto": cfg.GPU_AUTO, "on": cfg.GPU_ON, "off": cfg.GPU_OFF}[mode])
	elif scenario == "v5-auto":
		run_engine("ppocr_v5", cfg.GPU_AUTO)
	elif scenario == "switch":
		first = new_engine("ppocr_v5", cfg.GPU_AUTO)
		first.setCaptureSize(900, 260)
		first.prepare()
		step("  v5 prepared")
		pixels, info = render()
		first.recognize(pixels, info)
		step("  v5 recognised")
		second = new_engine("ppocr_v4", cfg.GPU_AUTO)
		second.setCaptureSize(900, 260)
		second.prepare()
		step("  v4 prepared while v5 alive")
		second.recognize(pixels, info)
		step("  v4 recognised")
		first.close()
		step("  v5 closed")
		second.close()
		step("  v4 closed")
	elif scenario == "cross":
		# Two engines alive at once (tracker + editor preview): closing one must
		# not break the other.  This used to kill the process on the next frame.
		first = new_engine("ppocr_v5", cfg.GPU_AUTO)
		first.setCaptureSize(900, 260)
		first.prepare()
		pixels, info = render()
		first.recognize(pixels, info)
		step("  engine A prepared and ran")
		second = new_engine("ppocr_v5", cfg.GPU_AUTO)
		second.setCaptureSize(900, 260)
		second.prepare()
		second.recognize(pixels, info)
		step("  engine B prepared and ran")
		second.close()
		step("  engine B closed")
		for index in range(3):
			result = first.recognize(pixels, info)
			step("  engine A run %d lines=%d" % (index, len(result.lines)))
		first.close()
		step("  engine A closed")
	elif scenario == "cross-cpu":
		cfg.setValue("gpuMode", cfg.GPU_OFF)
		first = new_engine("ppocr_v5", cfg.GPU_OFF)
		first.setCaptureSize(900, 260)
		first.prepare()
		pixels, info = render()
		first.recognize(pixels, info)
		second = new_engine("ppocr_v5", cfg.GPU_OFF)
		second.setCaptureSize(900, 260)
		second.prepare()
		second.recognize(pixels, info)
		second.close()
		first.recognize(pixels, info)
		first.close()
		step("  CPU-only two-engine cycle ok")
	elif scenario == "resize":
		engine = new_engine("ppocr_v4", cfg.GPU_AUTO)
		engine.setCaptureSize(900, 260)
		engine.prepare()
		step("  prepared")
		for width, height in ((900, 260), (1600, 900), (900, 260), (2560, 400)):
			pixels, info = render(width, height)
			started = time.perf_counter()
			result = engine.recognize(pixels, info)
			step(
				"  %dx%d %.1f ms lines=%d"
				% (width, height, (time.perf_counter() - started) * 1000.0, len(result.lines)),
			)
		engine.close()
		step("  closed")
	else:
		raise SystemExit(f"unknown scenario {scenario}")
	step("DONE")


if __name__ == "__main__":
	main()
