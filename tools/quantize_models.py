# -*- coding: utf-8 -*-
"""Developer helper: dynamic int8 quantization for the bundled OCR models."""

from __future__ import annotations

import sys
from pathlib import Path

from onnxruntime.quantization import QuantType, quantize_dynamic


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--dir", default="")
    parser.add_argument("models", nargs="+")
    args = parser.parse_args()
    cache = Path(args.dir) if args.dir else Path(__file__).resolve().parent / ".cache" / "models"
    for name in args.models:
        source = cache / name
        target = cache / (source.stem + ".int8.onnx")
        if target.is_file() and target.stat().st_size > 1000:
            print(f"cached {target.name} ({target.stat().st_size / 1048576:.2f} MB)")
            continue
        print(f"quantize {source.name} ...", flush=True)
        quantize_dynamic(str(source), str(target), weight_type=QuantType.QInt8)
        print(f"  -> {target.name} ({target.stat().st_size / 1048576:.2f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
