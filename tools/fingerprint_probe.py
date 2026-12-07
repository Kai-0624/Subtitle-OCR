# -*- coding: utf-8 -*-
"""Developer probe: tune the subtitle fingerprint on synthetic video frames."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
import test_module_load as harness  # noqa: E402

WIDTH, HEIGHT = 1920, 270


def background(kind: str, seed: int, shift: int = 0) -> Image.Image:
    rng = np.random.default_rng(seed)
    if kind == "dark":
        base = rng.integers(8, 55, size=(HEIGHT // 8, WIDTH // 8, 3), dtype=np.uint8)
    elif kind == "mid":
        base = rng.integers(35, 120, size=(HEIGHT // 8, WIDTH // 8, 3), dtype=np.uint8)
    elif kind == "bright":
        base = rng.integers(150, 235, size=(HEIGHT // 8, WIDTH // 8, 3), dtype=np.uint8)
    else:
        base = rng.integers(10, 70, size=(HEIGHT // 8, WIDTH // 8, 3), dtype=np.uint8)
        base[::3, ::4] = rng.integers(180, 250, size=(base[::3, ::4].shape), dtype=np.uint8)
    image = Image.fromarray(base).resize((WIDTH, HEIGHT), Image.BICUBIC)
    if shift:
        image = Image.fromarray(np.roll(np.asarray(image), shift, axis=1))
    noise = rng.normal(0, 4, size=(HEIGHT, WIDTH, 3))
    array = np.clip(np.asarray(image, dtype=np.float32) + noise, 0, 255).astype(np.uint8)
    return Image.fromarray(array)


def render(
    text: str | None,
    kind: str = "dark",
    seed: int = 0,
    shift: int = 0,
    size: int = 34,
    colour: tuple[int, int, int] = (255, 255, 255),
    seedText: int = 0,
) -> Image.Image:
    image = background(kind, seed, shift)
    if text:
        draw = ImageDraw.Draw(image)
        font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", size)
        bbox = draw.textbbox((0, 0), text, font=font, stroke_width=2)
        x = max(8, (WIDTH - (bbox[2] - bbox[0])) // 2)
        y = (HEIGHT - (bbox[3] - bbox[1])) // 2 - bbox[1]
        draw.text((x, y), text, font=font, fill=colour, stroke_width=2, stroke_fill=(0, 0, 0))
    return image


def grid(image: Image.Image):
    array = np.asarray(image.convert("RGB"), dtype=np.uint8)
    bgra = np.dstack(
        [array[:, :, 2], array[:, :, 1], array[:, :, 0], np.full(array.shape[:2], 255, np.uint8)],
    )
    return harness  # noqa: F841


def main() -> int:
    harness.installStubs(Path("C:/Temp/fingerprint-config"))
    harness.loadPackage()
    from subtitleOCR import capture
    from subtitleOCR import fingerprint

    def make(image: Image.Image):
        array = np.asarray(image.convert("RGB"), dtype=np.uint8)
        bgra = np.dstack(
            [array[:, :, 2], array[:, :, 1], array[:, :, 0], np.full(array.shape[:2], 255, np.uint8)],
        )
        return fingerprint.build(
            capture._toPixelGrid(bgra.tobytes(), WIDTH, HEIGHT),
            WIDTH,
            HEIGHT,
        )

    texts = [
        "什么？天哪天哪，这里真的有钱",
        "我知道",
        "怪女孩，你在干嘛啊",
        "别，我要送给你，我不想要",
        "不，我得送点东西给你",
        "不，没关系，你不用",
        "你要我的锡纸帽吗",
        "不用了，谢谢",
        "求你了，让我表示一下吧",
        "好，这样吧",
    ]
    base = make(render(texts[0], "dark", 1))
    print("same subtitle, background moved by 1..40 px / brightness / noise:")
    for shift in (1, 4, 10, 25, 40):
        other = make(render(texts[0], "dark", 1, shift=shift))
        print(
            f"  shift={shift:02d}  bright={base.brightChange(other):.3f} "
            f"ink={base.inkChange(other):.3f} same={base.isSameSubtitle(other)}",
        )
    for kind in ("mid", "bright", "busy"):
        other = make(render(texts[0], kind, 2))
        print(
            f"  kind={kind:6s} bright={base.brightChange(other):.3f} "
            f"ink={base.inkChange(other):.3f} same={base.isSameSubtitle(other)}",
        )

    print("\ndifferent subtitle, same background:")
    for text in texts[1:]:
        other = make(render(text, "dark", 1))
        print(
            f"  {text[:12]:12s} bright={base.brightChange(other):.3f} "
            f"ink={base.inkChange(other):.3f} same={base.isSameSubtitle(other)}",
        )

    print("\ndifferent subtitle, different background:")
    for text in texts[1:6]:
        other = make(render(text, "busy", 3, shift=12))
        print(
            f"  {text[:12]:12s} bright={base.brightChange(other):.3f} "
            f"ink={base.inkChange(other):.3f} same={base.isSameSubtitle(other)}",
        )

    print("\nsubtitle disappears:")
    empty = make(render(None, "dark", 1))
    print(f"  bright={base.brightChange(empty):.3f} ink={base.inkChange(empty):.3f} same={base.isSameSubtitle(empty)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
