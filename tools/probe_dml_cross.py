# -*- coding: utf-8 -*-
"""Throwaway probe: minimal DirectML cross-session teardown crash.

Run with:
    $env:PYTHONPATH = "tools\\.pydeps_dml"
    tools\\.venv312\\Scripts\\python.exe tools\\probe_dml_cross.py <mode>

Each mode runs in its own process because the crash is native.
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


def options(dml, tune=True):
	o = ort.SessionOptions()
	o.intra_op_num_threads = 1 if dml else 4
	o.inter_op_num_threads = 1
	o.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
	if tune:
		for key, value in (
			("session.intra_op.allow_spinning", "0"),
			("session.use_ort_model_bytes_directly", "1"),
		):
			try:
				o.add_session_config_entry(key, value)
			except Exception:
				pass
	return o


def make(path, dml, tune=True):
	providers = ["DmlExecutionProvider", "CPUExecutionProvider"] if dml else ["CPUExecutionProvider"]
	return ort.InferenceSession(path, options(dml, tune), providers=providers)


def run(session, shape):
	name = session.get_inputs()[0].name
	return session.run(None, {name: np.zeros(shape, dtype=np.float32)})


def main():
	mode = sys.argv[1]
	step(f"mode={mode}")
	tune = mode not in ("noopts",)
	detShape = (1, 3, 128, 960)
	if mode == "min":
		det = make(DET, True)
		step("  det created")
		run(det, detShape)
		step("  det ran")
		rec = make(REC, True)
		step("  rec created")
		run(rec, (1, 3, 48, 1600))
		step("  rec ran")
		rec = None
		step("  rec released")
		gc.collect()
		run(det, detShape)
		step("  det ran after rec release")
	elif mode == "min-norun-rec":
		det = make(DET, True)
		run(det, detShape)
		step("  det ran")
		rec = make(REC, True)
		step("  rec created (never run)")
		rec = None
		step("  rec released")
		run(det, detShape)
		step("  det ran after rec release")
	elif mode == "min-recreate":
		det = make(DET, True)
		run(det, detShape)
		rec = make(REC, True)
		run(rec, (1, 3, 48, 1600))
		rec = None
		step("  rec released")
		det = None
		step("  det released")
		det = make(DET, True)
		step("  det recreated")
		run(det, detShape)
		step("  new det ran")
	elif mode == "min-reverse":
		rec = make(REC, True)
		run(rec, (1, 3, 48, 1600))
		step("  rec ran")
		det = make(DET, True)
		run(det, detShape)
		step("  det ran")
		det = None
		step("  det released")
		gc.collect()
		run(rec, (1, 3, 48, 1600))
		step("  rec ran after det release")
	elif mode == "min-cpu-rec":
		det = make(DET, True)
		run(det, detShape)
		step("  det ran")
		rec = make(REC, False)
		run(rec, (1, 3, 48, 1600))
		step("  cpu rec ran")
		rec = None
		step("  cpu rec released")
		run(det, detShape)
		step("  det ran after cpu rec release")
	elif mode == "det-then-recv":
		det = make(DET, True)
		run(det, detShape)
		step("  det ran")
		rec = make(REC, True)
		run(rec, (1, 3, 48, 1600))
		step("  rec ran")
		det = None
		step("  det released")
		gc.collect()
		run(rec, (1, 3, 48, 1600))
		step("  rec ran after det release")
	elif mode == "three-middle":
		first = make(DET, True)
		run(first, detShape)
		step("  first det ran")
		second = make(REC, True)
		run(second, (1, 3, 48, 1600))
		step("  second rec ran")
		third = make(REC, True)
		run(third, (1, 3, 48, 1600))
		step("  third rec ran")
		second = None
		step("  second released")
		gc.collect()
		run(first, detShape)
		step("  first ran after second release")
		run(third, (1, 3, 48, 1600))
		step("  third ran after second release")
	elif mode == "three-first":
		first = make(DET, True)
		run(first, detShape)
		step("  first det ran")
		second = make(REC, True)
		run(second, (1, 3, 48, 1600))
		step("  second rec ran")
		third = make(REC, True)
		run(third, (1, 3, 48, 1600))
		step("  third rec ran")
		first = None
		step("  first released")
		gc.collect()
		run(second, (1, 3, 48, 1600))
		step("  second ran after first release")
		run(third, (1, 3, 48, 1600))
		step("  third ran after first release")
	elif mode == "rebuild-while-other":
		det = make(DET, True)
		run(det, detShape)
		step("  det ran")
		rec = make(REC, True)
		run(rec, (1, 3, 48, 1600))
		step("  rec ran")
		det = None
		step("  det released")
		det = make(DET, True)
		run(det, (1, 3, 160, 960))
		step("  new det ran")
		run(rec, (1, 3, 48, 1600))
		step("  old rec ran after det rebuild")
	elif mode == "newest-destroy-poison":
		det1 = make(DET, True)
		run(det1, detShape)
		rec1 = make(REC, True)
		run(rec1, (1, 3, 48, 1600))
		det2 = make(DET, True)
		run(det2, (1, 3, 160, 960))
		step("  three sessions created")
		det2 = None
		step("  newest released")
		run(rec1, (1, 3, 48, 1600))
		step("  middle ran after newest release")
		run(det1, detShape)
		step("  oldest ran after newest release")
	elif mode == "oldest-destroy":
		det1 = make(DET, True)
		run(det1, detShape)
		rec1 = make(REC, True)
		run(rec1, (1, 3, 48, 1600))
		det2 = make(DET, True)
		run(det2, (1, 3, 160, 960))
		step("  three sessions created")
		det1 = None
		step("  oldest released")
		run(rec1, (1, 3, 48, 1600))
		step("  middle ran after oldest release")
		run(det2, (1, 3, 160, 960))
		step("  newest ran after oldest release")
	elif mode == "poison-permanent":
		det1 = make(DET, True)
		run(det1, detShape)
		rec1 = make(REC, True)
		run(rec1, (1, 3, 48, 1600))
		rec1 = None
		step("  newest rec released")
		rec2 = make(REC, True)
		run(rec2, (1, 3, 48, 1600))
		step("  fresh rec ran")
		run(det1, detShape)
		step("  poisoned det ran")
	elif mode == "noopts":
		det = make(DET, True, tune=False)
		run(det, detShape)
		step("  det ran")
		rec = make(REC, True, tune=False)
		run(rec, (1, 3, 48, 1600))
		step("  rec ran")
		rec = None
		step("  rec released")
		gc.collect()
		run(det, detShape)
		step("  det ran after rec release")
	else:
		raise SystemExit(f"unknown mode {mode}")
	step("DONE")


if __name__ == "__main__":
	main()
