# -*- coding: utf-8 -*-
"""Throwaway probe: isolate the DirectML session teardown crash.

Run with:
    $env:PYTHONPATH = "tools\\.pydeps_dml"
    tools\\.venv312\\Scripts\\python.exe tools\\probe_dml_teardown.py <mode>

Modes: rec, rec-norun, det, two, cpu-only.
Each run happens in its own process; the last line printed shows the crash point.
"""

from __future__ import annotations

import gc
import sys

import numpy as np
import onnxruntime as ort

MODELS = "tools/.cache/models/"
REC = MODELS + "v5_rec_mobile.onnx"
DET = MODELS + "v5_det_mobile.onnx"


def step(message):
	print(message, flush=True)


def options(dml):
	o = ort.SessionOptions()
	o.intra_op_num_threads = 1 if dml else 4
	o.inter_op_num_threads = 1
	o.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
	return o


def make(path, dml):
	providers = ["DmlExecutionProvider", "CPUExecutionProvider"] if dml else ["CPUExecutionProvider"]
	return ort.InferenceSession(path, options(dml), providers=providers)


def run(session, shape):
	blob = np.zeros(shape, dtype=np.float32)
	name = session.get_inputs()[0].name
	return session.run(None, {name: blob})


def main():
	mode = sys.argv[1]
	step(f"mode={mode}")
	if mode == "rec":
		session = make(REC, True)
		step("  created dml rec")
		run(session, (1, 3, 48, 1600))
		step("  ran dml rec")
		session = None
		step("  released dml rec (no gc)")
		gc.collect()
		step("  gc done")
	elif mode == "rec-norun":
		session = make(REC, True)
		step("  created dml rec")
		session = None
		step("  released dml rec without running")
	elif mode == "det":
		session = make(DET, True)
		step("  created dml det")
		run(session, (1, 3, 128, 960))
		step("  ran dml det")
		session = None
		gc.collect()
		step("  released dml det")
	elif mode == "two":
		rec = make(REC, True)
		step("  created dml rec")
		run(rec, (1, 3, 48, 1600))
		step("  ran dml rec")
		cpu = make(REC, False)
		step("  created cpu rec")
		run(cpu, (1, 3, 48, 1600))
		step("  ran cpu rec")
		rec = None
		step("  released dml rec while cpu alive")
		gc.collect()
		step("  gc done")
		cpu = None
		step("  released cpu rec")
	elif mode == "cpu-only":
		session = make(REC, False)
		step("  created cpu rec")
		run(session, (1, 3, 48, 1600))
		step("  ran cpu rec")
		session = None
		gc.collect()
		step("  released cpu rec")
	else:
		raise SystemExit(f"unknown mode {mode}")
	step("DONE")


if __name__ == "__main__":
	main()
