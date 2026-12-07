# -*- coding: utf-8 -*-
"""Developer benchmark: compare the bundled ONNX model packs on synthetic subtitles.

The harness reuses the real engine pipeline outside NVDA, so the numbers reflect
what the add-on actually does (DBNet detection plus CTC recognition).
"""

from __future__ import annotations

import os
import random
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
PLUGIN_DIR = ROOT / "addon" / "globalPlugins" / "subtitleOCR"
CACHE = ROOT / "tools" / ".cache" / "models"

sys.path.insert(0, str(ROOT / "tests"))
import test_module_load as harness  # noqa: E402


TEXTS = [
    "什么？天哪天哪，这里真的有钱",
    "我知道",
    "怪女孩，你在干嘛啊",
    "别，我要送给你，我不想要",
    "不，我得送点东西给你",
    "不，没关系，你不用",
    "你要我的锡纸帽吗",
    "不，你需要它",
    "不用了，谢谢",
    "求你了，让我表示一下吧",
    "好，这样吧",
    "你请我喝汽水，我们就扯平了，好吗",
    "好吧",
    "我是说真的",
    "你听见了吗",
]


def edit_distance(first: str, second: str) -> int:
    if len(first) < len(second):
        first, second = second, first
    previous = list(range(len(second) + 1))
    for i, a in enumerate(first, 1):
        current = [i]
        for j, b in enumerate(second, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (a != b)))
        previous = current
    return previous[-1]


def cer(expected: str, actual: str) -> float:
    if not expected:
        return 0.0 if not actual else 1.0
    return edit_distance(expected, actual) / len(expected)


def background(width: int, height: int, seed: int) -> Image.Image:
    rng = np.random.default_rng(seed)
    base = rng.integers(10, 90, size=(height // 8, width // 8, 3), dtype=np.uint8)
    image = Image.fromarray(base).resize((width, height), Image.BICUBIC)
    noise = rng.normal(0, 4, size=(height, width, 3))
    array = np.clip(np.asarray(image, dtype=np.float32) + noise, 0, 255).astype(np.uint8)
    return Image.fromarray(array)


def render(text: str, size: int, stroke: int, seed: int) -> Image.Image:
    width, height = 1920, 270
    image = background(width, height, seed)
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", size)
    bbox = draw.textbbox((0, 0), text, font=font, stroke_width=stroke)
    text_width = bbox[2] - bbox[0]
    x = max(8, (width - text_width) // 2)
    y = (height - (bbox[3] - bbox[1])) // 2 - bbox[1]
    draw.text((x, y), text, font=font, fill=(255, 255, 255), stroke_width=stroke, stroke_fill=(0, 0, 0))
    return image


def pack_directory(name: str, det: Path, rec: Path, dictionary: Path) -> Path:
    target = ROOT / "tools" / ".cache" / "bench" / name
    target.mkdir(parents=True, exist_ok=True)
    for source, filename in ((det, "det.onnx"), (rec, "rec.onnx"), (dictionary, "dict.txt")):
        destination = target / filename
        if destination.exists():
            destination.unlink()
        os.link(source, destination)
    return target


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--provider", default="cpu", choices=("cpu", "dml", "auto"))
    parser.add_argument("--det", type=int, default=1280)
    parser.add_argument("--packs", default="")
    args = parser.parse_args()

    config_directory = Path(tempfile.mkdtemp(prefix="subtitleocr-bench-config-"))
    harness.installStubs(config_directory)
    harness.loadPackage()
    from subtitleOCR import capture
    from subtitleOCR import config as configModule
    from subtitleOCR import engines
    # The GPU preference is a global setting now.
    configModule.setValue("gpuMode", {"dml": "on", "cpu": "off", "auto": "auto"}[args.provider])

    # The bundled runtime targets NVDA's CPython 3.13; the developer venv uses
    # the interpreter that is available locally, so inject its numpy/onnxruntime.
    import onnxruntime as ort

    engines.onnx_ppocr.vendor.importNumpy = lambda: np
    engines.onnx_ppocr.vendor.importOrt = lambda: ort

    packs = {
        "v3": (
            CACHE / "v3_det.onnx",
            CACHE / "v3_rec.onnx",
            CACHE / "ppocr_keys_v1.txt",
        ),
        "v4 mobile": (
            CACHE / "v4_det_mobile.onnx",
            CACHE / "v4_rec_mobile.onnx",
            CACHE / "ppocr_keys_v1.txt",
        ),
        "v4 server": (
            CACHE / "v4_det_mobile.onnx",
            CACHE / "v4_rec_server.onnx",
            CACHE / "ppocr_keys_v1.txt",
        ),
        "v5 mobile": (
            CACHE / "v5_det_mobile.onnx",
            CACHE / "v5_rec_mobile.onnx",
            CACHE / "ppocrv5_dict.txt",
        ),
        "v5 server": (
            CACHE / "v5_det_mobile.onnx",
            CACHE / "v5_rec_server.onnx",
            CACHE / "ppocrv5_dict.txt",
        ),
        "v5 mobile int8": (
            CACHE / "v5_det_mobile.onnx",
            CACHE / "v5_rec_mobile.int8.onnx",
            CACHE / "ppocrv5_dict.txt",
        ),
        "v5 server int8": (
            CACHE / "v5_det_mobile.onnx",
            CACHE / "v5_rec_server.int8.onnx",
            CACHE / "ppocrv5_dict.txt",
        ),
        "v6 small": (
            CACHE / "v6_det_small.onnx",
            CACHE / "v6_rec_small.onnx",
            CACHE / "ppocrv6_dict.txt",
        ),
    }
    variants = []
    for text in TEXTS:
        for size, stroke in ((28, 2), (34, 2), (42, 3)):
            variants.append((text, render(text, size, stroke, seed=hash((text, size)) & 0xFFFF)))

    selected = packs
    if args.packs:
        wanted = {item.strip() for item in args.packs.split(",") if item.strip()}
        selected = {label: value for label, value in packs.items() if label in wanted}

    print(f"cases: {len(variants)}  provider={args.provider}  det={args.det}")
    for label, (det, rec, dictionary) in selected.items():
        directory = pack_directory(label.replace(" ", "-"), det, rec, dictionary)
        engine = engines.onnx_ppocr.OnnxPpocrEngine()
        engine.configure(
            {
                "detLimitSide": args.det,
                "modelPack": "custom",
                "customModelDir": str(directory),
            }
        )
        usable, reason = engine.isAvailable()
        if not usable:
            print(f"{label}: unavailable ({reason})")
            continue
        engine.prepare()
        total_cer = 0.0
        exact = 0
        durations = []
        failures = []
        for text, image in variants:
            array = np.asarray(image.convert("RGB"), dtype=np.uint8)
            bgra = np.dstack(
                [array[:, :, 2], array[:, :, 1], array[:, :, 0], np.full(array.shape[:2], 255, np.uint8)],
            )
            grid = capture._toPixelGrid(bgra.tobytes(), image.width, image.height)
            info = sys.modules["contentRecog"].RecogImageInfo(0, 0, image.width, image.height, 1)
            result = engine.recognize(grid, info)
            actual = result.joinText("none")
            score = cer(text, actual)
            total_cer += score
            durations.append(result.durationMs)
            if score == 0:
                exact += 1
            elif score > 0.25:
                failures.append((text, actual, round(score, 2)))
        engine.close()
        average = total_cer / len(variants)
        steady = durations[2:] or durations
        print(
            f"{label:12s}  CER={average:.3f}  exact={exact}/{len(variants)}  "
            f"avg={sum(steady) / len(steady):.0f} ms  "
            f"p90={sorted(steady)[int(len(steady) * 0.9)]:.0f} ms",
        )
        for text, actual, score in failures[:4]:
            print(f"    {score:.2f} {text!r} -> {actual!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
