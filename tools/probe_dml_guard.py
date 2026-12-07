# -*- coding: utf-8 -*-
"""Throwaway probe: validate the planned DirectML session lifecycle.

Run with:
    $env:PYTHONPATH = "tools\\.pydeps_dml"
    tools\\.venv312\\Scripts\\python.exe tools\\probe_dml_guard.py <mode>
"""

from __future__ import annotations

import gc
import sys

import numpy as np
import onnxruntime as ort

MODELS = "tools/.cache/models/"
REC = MODELS + "v5_rec_mobile.onnx"
DET = MODELS + "v5_det_mobile.onnx"
DET_SHAPE = (1, 3, 128, 960)
REC_SHAPE = (1, 3, 48, 1600)


def step(message):
	print(message, flush=True)


def make(path, dml):
	options = ort.SessionOptions()
	options.intra_op_num_threads = 1 if dml else 4
	options.inter_op_num_threads = 1
	providers = ["DmlExecutionProvider", "CPUExecutionProvider"] if dml else ["CPUExecutionProvider"]
	return ort.InferenceSession(path, options, providers=providers)


def run(session, shape):
	name = session.get_inputs()[0].name
	return session.run(None, {name: np.zeros(shape, dtype=np.float32)})


def main():
	mode = sys.argv[1]
	step(f"mode={mode}")
	if mode == "neworder-cpu":
		# Calibration: only the recogniser exists while it is measured.  When
		# the CPU wins it is destroyed while it is the only DirectML session,
		# then the detector is created and used.
		rec = make(REC, True)
		run(rec, REC_SHAPE)
		step("  dml rec ran")
		rec = None
		step("  dml rec destroyed (only session)")
		gc.collect()
		det = make(DET, True)
		step("  dml det created")
		run(det, DET_SHAPE)
		step("  dml det ran")
		cpuRec = make(REC, False)
		run(cpuRec, REC_SHAPE)
		step("  cpu rec ran")
		run(det, DET_SHAPE)
		step("  dml det ran again")
	elif mode == "neworder-dml":
		rec = make(REC, True)
		run(rec, REC_SHAPE)
		step("  dml rec ran")
		det = make(DET, True)
		run(det, DET_SHAPE)
		step("  dml det ran")
		run(rec, REC_SHAPE)
		step("  dml rec ran again")
		det = None
		rec = None
		step("  both destroyed")
		gc.collect()
	elif mode == "retire-rebuild":
		# Rebuild: the old detector is retired (still alive) and a new one is
		# created; nothing is destroyed, so nothing can be poisoned.
		det1 = make(DET, True)
		run(det1, DET_SHAPE)
		rec = make(REC, True)
		run(rec, REC_SHAPE)
		step("  det1 + rec ran")
		det2 = make(DET, True)
		run(det2, (1, 3, 160, 960))
		step("  det2 created and ran")
		run(rec, REC_SHAPE)
		step("  rec ran after det2 creation")
		run(det1, DET_SHAPE)
		step("  det1 ran again")
		run(det2, (1, 3, 160, 960))
		step("  det2 ran again")
	elif mode == "retire-cross-engine":
		# Engine A alive; engine B is created and closed; A must keep working.
		# The guard keeps retired sessions alive (strong references) instead of
		# destroying them while another engine still owns DirectML sessions.
		aDet = make(DET, True)
		aRec = make(REC, True)
		run(aDet, DET_SHAPE)
		run(aRec, REC_SHAPE)
		step("  engine A ran")
		bDet = make(DET, True)
		bRec = make(REC, True)
		run(bDet, DET_SHAPE)
		run(bRec, REC_SHAPE)
		step("  engine B ran")
		pending = [bDet, bRec]
		bDet = None
		bRec = None
		step("  engine B sessions retired (guard holds them)")
		gc.collect()
		run(aDet, DET_SHAPE)
		run(aRec, REC_SHAPE)
		step("  engine A ran after B retired")
		aDet = None
		aRec = None
		step("  engine A sessions retired; last engine is gone")
		pending.clear()
		step("  pending sessions destroyed")
		gc.collect()
		step("  everything destroyed")
	elif mode == "destroy-three":
		first = make(DET, True)
		second = make(REC, True)
		third = make(REC, True)
		run(first, DET_SHAPE)
		run(second, REC_SHAPE)
		run(third, REC_SHAPE)
		step("  three sessions ran")
		first = None
		second = None
		third = None
		step("  all three dropped in creation order")
		gc.collect()
		step("  gc done")
	else:
		raise SystemExit(f"unknown mode {mode}")
	step("DONE")


if __name__ == "__main__":
	main()
