# -*- coding: utf-8 -*-
"""Developer probe: report ONNX input/output signatures for model packs."""

from __future__ import annotations

import os
import sys

import onnxruntime as ort


def main() -> int:
    root = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".cache", "models")
    for name in sorted(os.listdir(root)):
        if not name.endswith(".onnx"):
            continue
        path = os.path.join(root, name)
        try:
            session = ort.InferenceSession(path, providers=["CPUExecutionProvider"])
        except Exception as error:  # noqa: BLE001
            print(f"{name}: ERROR {error}")
            continue
        inputs = [(item.name, item.shape, item.type) for item in session.get_inputs()]
        outputs = [(item.name, item.shape) for item in session.get_outputs()]
        print(f"{name}  {os.path.getsize(path) / 1048576:.2f} MB")
        print(f"  in : {inputs}")
        print(f"  out: {outputs}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
