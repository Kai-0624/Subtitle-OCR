# -*- coding: utf-8 -*-
"""Throwaway: dump ONNX ops and IO shapes for the shipped packs."""

from __future__ import annotations

import collections
import os

import onnx

PATHS = [
    "tools/.cache/models/v4_det_mobile.onnx",
    "tools/.cache/models/v4_rec_mobile.onnx",
    "tools/.cache/models/v5_det_mobile.onnx",
    "tools/.cache/models/v5_rec_mobile.onnx",
    "tools/.cache/models/v6_det_small.onnx",
    "tools/.cache/models/v6_rec_small.onnx",
]


def shape_of(value_info):
    result = []
    for dim in value_info.type.tensor_type.shape.dim:
        if dim.HasField("dim_value"):
            result.append(dim.dim_value)
        else:
            result.append(dim.dim_param or "?")
    return result


def main() -> None:
    for path in PATHS:
        model = onnx.load(path)
        ops = collections.Counter(node.op_type for node in model.graph.node)
        print(os.path.basename(path), "opset", [(item.domain, item.version) for item in model.opset_import])
        print("  inputs ", [(item.name, shape_of(item)) for item in model.graph.input])
        print("  outputs", [(item.name, shape_of(item)) for item in model.graph.output])
        print("  ops    ", dict(ops))
        print()


if __name__ == "__main__":
    main()
