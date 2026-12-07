#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Developer benchmark: DirectML vs CPU for the shipped PP-OCRv5 pipeline.

This script exists because the "use the GPU" setting felt ineffective in real
use.  It measures the two inferences the add-on runs per frame separately:

* the DBNet detector on the resized subtitle strip, and
* the CTC recogniser on one cropped subtitle line.

Run it with the DirectML developer runtime on ``PYTHONPATH``::

    $env:PYTHONPATH = "tools\\.pydeps_dml"
    tools\\.venv312\\Scripts\\python.exe tools\\bench_gpu.py

Both engines load the models from ``addon/globalPlugins/subtitleOCR/models``,
so the numbers are the ones the add-on itself would see.

What the numbers mean
---------------------
DirectML compiles a graph for each input *shape*.  Models with a dynamic
width therefore recompile whenever a subtitle line has a different length,
which costs tens of milliseconds per call.  A fixed-width bucket keeps the
compiled graph, and a batch turns several line recognitions into one GPU
dispatch.  The benchmark prints both cases so the effect is visible.
"""

from __future__ import annotations

import argparse
import os
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "addon" / "globalPlugins" / "subtitleOCR"
MODEL_DIR = PLUGIN / "models" / "ppocr_v5"

os.environ.setdefault("OMP_NUM_THREADS", "1")

import numpy as np  # noqa: E402
import onnxruntime as ort  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

REC_HEIGHT = 48
DET_BINARIZE = 0.3

TEXTS = (
	"什么？天哪天哪，这里真的有钱",
	"我知道",
	"怪女孩，你在干嘛啊",
	"别，我要送给你，我不想要",
	"你请我喝汽水，我们就扯平了，好吗",
)


def render_strip(text: str, width: int = 1920, height: int = 270, size: int = 34) -> Image.Image:
	rng = np.random.default_rng(abs(hash(text)) % 0xFFFF)
	base = rng.integers(10, 90, size=(max(1, height // 8), max(1, width // 8), 3), dtype=np.uint8)
	image = Image.fromarray(base).resize((width, height), Image.BICUBIC)
	draw = ImageDraw.Draw(image)
	font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", size)
	box = draw.textbbox((0, 0), text, font=font, stroke_width=2)
	x = max(8, (width - (box[2] - box[0])) // 2)
	y = (height - (box[3] - box[1])) // 2 - box[1]
	draw.text((x, y), text, font=font, fill=(255, 255, 255), stroke_width=2, stroke_fill=(0, 0, 0))
	return image


def resize_chw(image: Image.Image, width: int, height: int):
	array = np.asarray(image.resize((width, height), Image.BILINEAR), dtype=np.float32)
	array = (array / 255.0 - 0.5) / 0.5
	return np.ascontiguousarray(array.transpose(2, 0, 1)[None])


def session(path: Path, providers, threads: int) -> ort.InferenceSession:
	options = ort.SessionOptions()
	options.intra_op_num_threads = threads
	options.inter_op_num_threads = 1
	options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
	for key, value in (
		("session.intra_op.allow_spinning", "0"),
		("session.use_ort_model_bytes_directly", "1"),
	):
		try:
			options.add_session_config_entry(key, value)
		except Exception:
			pass
	return ort.InferenceSession(str(path), options, providers=providers)


def timed(run, repeat: int, warmup: int, per_shape_warmup: bool = False) -> dict:
	durations = []
	first = None
	for index in range(warmup + repeat):
		started = time.perf_counter()
		run()
		elapsed = (time.perf_counter() - started) * 1000.0
		if index == 0:
			first = elapsed
		if index >= warmup:
			durations.append(elapsed)
	return {
		"first": first,
		"median": statistics.median(durations),
		"min": min(durations),
		"p90": sorted(durations)[min(len(durations) - 1, int(len(durations) * 0.9))],
	}


def format_result(label: str, data: dict) -> str:
	return (
		f"{label:34s} first={data['first']:7.2f} ms  median={data['median']:7.2f} ms  "
		f"min={data['min']:7.2f} ms  p90={data['p90']:7.2f} ms"
	)


def main() -> int:
	parser = argparse.ArgumentParser(description="DirectML vs CPU benchmark for subtitleOCR")
	parser.add_argument("--repeat", type=int, default=20)
	parser.add_argument("--warmup", type=int, default=3)
	parser.add_argument("--threads", type=int, default=4)
	parser.add_argument("--only", default="", help="run only tests whose name contains this text")
	args = parser.parse_args()

	if not MODEL_DIR.is_dir():
		print(f"models not found: {MODEL_DIR}", file=sys.stderr)
		return 1
	print(f"onnxruntime {ort.__version__}: {ort.get_available_providers()}")
	print(f"numpy {np.__version__}, threads={args.threads}, repeat={args.repeat}")

	providers_cpu = ["CPUExecutionProvider"]
	providers_dml = ["DmlExecutionProvider", "CPUExecutionProvider"]
	dml_options = [{"device_id": 0}]
	try:
		ort.InferenceSession(
			str(MODEL_DIR / "det.onnx"),
			ort.SessionOptions(),
			providers=providers_dml,
			provider_options=[dml_options[0], {}],
		)
		print("DirectML provider options accepted: device_id=0")
	except Exception as error:  # noqa: BLE001
		print(f"DirectML provider options rejected ({error}); using defaults")
		dml_options = []

	dml_session_options = {}
	if dml_options:
		dml_session_options["provider_options"] = [dml_options[0], {}]

	def create(path: Path, providers):
		if providers is providers_dml and dml_options:
			options = ort.SessionOptions()
			options.intra_op_num_threads = 1
			options.inter_op_num_threads = 1
			options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
			for key, value in (
				("session.intra_op.allow_spinning", "0"),
				("session.use_ort_model_bytes_directly", "1"),
			):
				try:
					options.add_session_config_entry(key, value)
				except Exception:
					pass
			return ort.InferenceSession(
				str(path), options, providers=providers, provider_options=[dml_options[0], {}],
			)
		return session(path, providers, 1 if providers is providers_dml else args.threads)

	tests = {}

	def want(name: str) -> bool:
		return not args.only or args.only.lower() in name.lower()

	strip = render_strip(TEXTS[0])
	det_input = resize_chw(strip, 960, 128)
	det_cpu = create(MODEL_DIR / "det.onnx", providers_cpu)
	det_dml = create(MODEL_DIR / "det.onnx", providers_dml)
	det_cpu_input = det_cpu.get_inputs()[0].name
	det_dml_input = det_dml.get_inputs()[0].name

	if want("detector"):
		print("\n== DBNet detector, fixed input 1x3x128x960 ==")
		tests["det_cpu_fixed"] = timed(lambda: det_cpu.run(None, {det_cpu_input: det_input}), args.repeat, args.warmup)
		print(format_result("CPU", tests["det_cpu_fixed"]))
		tests["det_dml_fixed"] = timed(lambda: det_dml.run(None, {det_dml_input: det_input}), args.repeat, args.warmup)
		print(format_result("DirectML", tests["det_dml_fixed"]))

	rec_cpu = create(MODEL_DIR / "rec.onnx", providers_cpu)
	rec_dml = create(MODEL_DIR / "rec.onnx", providers_dml)
	rec_cpu_input = rec_cpu.get_inputs()[0].name
	rec_dml_input = rec_dml.get_inputs()[0].name
	widths = (160, 320, 480, 640, 960)

	if want("recogniser"):
		print("\n== CTC recogniser, fixed width per run (steady state) ==")
		for width in widths:
			blob = np.random.rand(1, 3, REC_HEIGHT, width).astype(np.float32) * 2 - 1
			cpu = timed(lambda blob=blob: rec_cpu.run(None, {rec_cpu_input: blob}), args.repeat, args.warmup)
			dml = timed(lambda blob=blob: rec_dml.run(None, {rec_dml_input: blob}), args.repeat, args.warmup)
			print(f"width {width:4d}: " + format_result("CPU", cpu))
			print(f"            " + format_result("DirectML", dml))
			tests[f"rec_cpu_{width}"] = cpu
			tests[f"rec_dml_{width}"] = dml

	if want("shape"):
		print("\n== DirectML with changing widths (what the add-on did per line) ==")
		blobs = {
			width: np.random.rand(1, 3, REC_HEIGHT, width).astype(np.float32) * 2 - 1
			for width in widths
		}
		order = [widths[index % len(widths)] for index in range(args.repeat)]

		def varying():
			rec_dml.run(None, {rec_dml_input: blobs[order.pop(0)]})

		# Refill the order for each repeat because it is consumed in place.
		state = {"index": 0}

		def varying_fixed_order():
			width = widths[state["index"] % len(widths)]
			state["index"] += 1
			rec_dml.run(None, {rec_dml_input: blobs[width]})

		tests["rec_dml_varying"] = timed(varying_fixed_order, args.repeat, args.warmup)
		print(format_result("DirectML, varying widths", tests["rec_dml_varying"]))
		state["index"] = 0
		fixed = blobs[320]
		tests["rec_dml_fixed_width"] = timed(
			lambda: rec_dml.run(None, {rec_dml_input: fixed}), args.repeat, args.warmup,
		)
		print(format_result("DirectML, fixed width 320", tests["rec_dml_fixed_width"]))

	if want("batch"):
		print("\n== CTC recogniser batched (two lines per dispatch) ==")
		single = np.random.rand(1, 3, REC_HEIGHT, 640).astype(np.float32) * 2 - 1
		batch = np.random.rand(2, 3, REC_HEIGHT, 640).astype(np.float32) * 2 - 1
		tests["rec_cpu_single"] = timed(lambda: rec_cpu.run(None, {rec_cpu_input: single}), args.repeat, args.warmup)
		print(format_result("CPU, one line", tests["rec_cpu_single"]))
		tests["rec_cpu_batch2"] = timed(lambda: rec_cpu.run(None, {rec_cpu_input: batch}), args.repeat, args.warmup)
		print(format_result("CPU, batch of 2", tests["rec_cpu_batch2"]))
		tests["rec_dml_single"] = timed(lambda: rec_dml.run(None, {rec_dml_input: single}), args.repeat, args.warmup)
		print(format_result("DirectML, one line", tests["rec_dml_single"]))
		tests["rec_dml_batch2"] = timed(lambda: rec_dml.run(None, {rec_dml_input: batch}), args.repeat, args.warmup)
		print(format_result("DirectML, batch of 2", tests["rec_dml_batch2"]))

	if want("endtoend"):
		print("\n== End to end: detector + one recogniser call ==")
		width = 480
		rec_cpu_blob = np.random.rand(1, 3, REC_HEIGHT, width).astype(np.float32) * 2 - 1
		rec_dml_blob = rec_cpu_blob
		tests["e2e_cpu"] = timed(
			lambda: (
				det_cpu.run(None, {det_cpu_input: det_input}),
				rec_cpu.run(None, {rec_cpu_input: rec_cpu_blob}),
			),
			args.repeat,
			args.warmup,
		)
		print(format_result("CPU (det + rec)", tests["e2e_cpu"]))
		tests["e2e_dml"] = timed(
			lambda: (
				det_dml.run(None, {det_dml_input: det_input}),
				rec_dml.run(None, {rec_dml_input: rec_dml_blob}),
			),
			args.repeat,
			args.warmup,
		)
		print(format_result("DirectML (det + rec)", tests["e2e_dml"]))
		rec_dml_small = np.random.rand(1, 3, REC_HEIGHT, 240).astype(np.float32) * 2 - 1
		print("(recogniser at width 240 now added for the batched design)")

	return 0


if __name__ == "__main__":
	raise SystemExit(main())
