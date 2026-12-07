# -*- coding: utf-8 -*-
"""Developer probe: load each installed model pack through the real registry."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
import test_module_load as harness  # noqa: E402

TEXTS = [
    "什么？天哪天哪，这里真的有钱",
    "别，我要送给你，我不想要",
    "不，我得送点东西给你",
    "不，没关系，你不用",
    "你要我的锡纸帽吗",
    "不用了，谢谢",
    "求你了，让我表示一下吧",
    "你请我喝汽水，我们就扯平了，好吗",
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


def render(text: str, seed: int) -> Image.Image:
    width, height = 1920, 270
    rng = np.random.default_rng(seed)
    base = rng.integers(10, 80, size=(height // 8, width // 8, 3), dtype=np.uint8)
    image = Image.fromarray(base).resize((width, height), Image.BICUBIC)
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 34)
    bbox = draw.textbbox((0, 0), text, font=font, stroke_width=2)
    x = max(8, (width - (bbox[2] - bbox[0])) // 2)
    y = (height - (bbox[3] - bbox[1])) // 2 - bbox[1]
    draw.text((x, y), text, font=font, fill=(255, 255, 255), stroke_width=2, stroke_fill=(0, 0, 0))
    return image


def main() -> int:
    harness.installStubs(Path(tempfile.mkdtemp(prefix="subtitleocr-pack-")))
    harness.loadPackage()
    import onnxruntime as ort

    from subtitleOCR import capture, engines, modelPacks

    engines.onnx_ppocr.vendor.importNumpy = lambda: np
    engines.onnx_ppocr.vendor.importOrt = lambda: ort

    images = [render(text, index) for index, text in enumerate(TEXTS)]
    for pack in modelPacks.MODELS:
        if not pack.isOnnx:
            continue
        directory = modelPacks.directory(pack.id, "")
        print(f"{pack.id}: {directory} ({pack.label})")
        if directory is None:
            print("  MISSING")
            continue
        engine = engines.onnx_ppocr.OnnxPpocrEngine()
        engine.configure(
            {
                "detLimitSide": 960,
                "modelPack": pack.id,
                "customModelDir": "",
            },
        )
        usable, reason = engine.isAvailable()
        if not usable:
            print(f"  unavailable: {reason}")
            continue
        engine.prepare()
        total = 0
        exact = 0
        for text, image in zip(TEXTS, images):
            array = np.asarray(image.convert("RGB"), dtype=np.uint8)
            bgra = np.dstack(
                [array[:, :, 2], array[:, :, 1], array[:, :, 0], np.full(array.shape[:2], 255, np.uint8)],
            )
            grid = capture._toPixelGrid(bgra.tobytes(), image.width, image.height)
            info = sys.modules["contentRecog"].RecogImageInfo(0, 0, image.width, image.height, 1)
            result = engine.recognize(grid, info)
            actual = result.joinText("none")
            distance = edit_distance(text, actual)
            total += distance / len(text)
            exact += distance == 0
            if distance:
                print(f"  {text!r} -> {actual!r}")
        engine.close()
        print(f"  CER={total / len(TEXTS):.3f} exact={exact}/{len(TEXTS)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
