# -*- coding: utf-8 -*-
"""Throwaway probe: step through the CPU-fallback prepare path with prints.

Run with:
    $env:PYTHONPATH = "tools\\.pydeps_dml"
    tools\\.venv312\\Scripts\\python.exe tools\\probe_switch_steps.py <pack>
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
import test_module_load as harness  # noqa: E402

import numpy as np  # noqa: E402
import onnxruntime as ort  # noqa: E402

config_directory = Path(tempfile.mkdtemp(prefix="probe-config-"))
harness.installStubs(config_directory)
harness.loadPackage()
from subtitleOCR import config as cfg  # noqa: E402
from subtitleOCR import engines  # noqa: E402

vendor = engines.onnx_ppocr.vendor
vendor.importNumpy = lambda: np
vendor.importOrt = lambda: ort
vendor.availableProviders = lambda: list(ort.get_available_providers())


def step(message):
	print(message, flush=True)


def main():
	pack = sys.argv[1] if len(sys.argv) > 1 else "ppocr_v4"
	cfg.setValue("gpuMode", cfg.GPU_ON)
	engine = engines.onnx_ppocr.OnnxPpocrEngine()
	engine.configure({"detLimitSide": 960, "modelPack": pack, "customModelDir": ""})
	engine.setCaptureSize(900, 260)
	step(f"pack={pack} usable={engine.isAvailable()}")
	engine._numpy = np
	engine._ort = ort
	engine._modelDir = vendor.modelDirectory(pack, "")
	engine._loadDictionary(engine._modelDir / "dict.txt")
	step("dictionary loaded")

	dml = ["DmlExecutionProvider", "CPUExecutionProvider"]
	engine._det = engine._makeSession("det.onnx", dml, True)
	engine._detDml = True
	engine._detShape = None
	step("det dml session created")
	engine._rec = engine._makeSession("rec.onnx", dml, True)
	engine._recDml = True
	engine._recFixed = True
	step("rec dml session created")
	engine._warmRecogniser()
	step("rec warmed")
	dmlMs = engine._measureRecognition(engine._rec, 3)
	step(f"dml measured {dmlMs:.1f} ms")
	cpu = engine._makeSession("rec.onnx", ["CPUExecutionProvider"], False)
	step("cpu rec created")
	engine._measureRecognition(cpu, 1)
	step("cpu rec warmed")
	cpuMs = engine._measureRecognition(cpu, 3)
	step(f"cpu measured {cpuMs:.1f} ms")
	cpu = None
	step("cpu rec released")
	engine._rec = None
	step("dml rec released")
	engine._recDml = False
	engine._recFixed = False
	engine._rec = engine._makeSession("rec.onnx", ["CPUExecutionProvider"], False)
	step("new cpu rec created")
	engine._warmDetectorFromHint()
	step("detector warmed")
	engine.close()
	step("closed")


if __name__ == "__main__":
	main()
