# -*- coding: utf-8 -*-
"""Developer probe: replay the user's OCR log through the new deduper."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location(
    "subtitleocr_dedup",
    ROOT / "addon" / "globalPlugins" / "subtitleOCR" / "dedup.py",
)
dedup = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = dedup
SPEC.loader.exec_module(dedup)

# Actual OCR output from a session, in order, roughly one line per 400 ms.
LINES = [
    "丿什么厌哪天哪这里真的有钱",
    "丿什公 \\ 天哪天驸这里真的有钱",
    "声什公天哪天轾这里真的有钱",
    "· 什公 ： 天哪天哪 1 这里真的有钱",
    "一我知道",
    "、知道",
    "、怪女孩尔在干嘛啊 ／",
    "怪女孩 7 你在干嘛啊 》",
    "另于我要送给亻尔溅不想要",
    "别我要送给亻尔我不想要",
    "别俄要送给你一我不想要",
    "别我要送给亻尔 ； 我不想要",
    "别我要送给你一我不想要",
    "俄得 、 送点东西给你 》",
    "不以我俘送点东西给亻",
    "不 、 我得 、 送点东西给你",
    "不没关系你不用",
    "不没 0 的 《",
    "一你不用",
    "不没关系思你不用",
    "你要我的锡纸帽吗",
    "你要我的锡厩帽卩",
    "不你需要它",
    "不亻尔亡",
    "不用了谢谢",
    "不用了寸一",
    "不用了 0",
    "不用了谢谢",
    "求伽了让我表示一下吧",
    "、 · 求你了让我表示一下电",
    "求亻尔了 ‰ 让我表示一下卩巴",
    "好这和吧",
    "好这样 ～",
    "你请我喝汽水我们就扯平女刊马",
    "你请我喝汽水我们就扯平了 》 好吗",
    "一好吧",
]


def main() -> int:
    verbose = "--verbose" in sys.argv
    globals()["VERBOSE"] = verbose
    stable = 3 if "--stable3" in sys.argv else 2
    threshold = 40 if "--threshold40" in sys.argv else 30
    deduper = dedup.SubtitleDeduper(changeThresholdPct=threshold, stableFrames=stable)
    now = 100.0
    spoken = 0
    for index, line in enumerate(LINES):
        decision = deduper.evaluate(line, score=0.8, now=now)
        marker = "SPEAK" if decision.shouldSpeak else "     "
        if decision.shouldSpeak:
            spoken += 1
            print(f"{index:02d} {marker} {decision.text!r}  <- {line!r}")
        if VERBOSE:
            print(
                f"   {index:02d} {decision.reason:10s} n={decision.count} "
                f"{deduper.describeState()}",
            )
        now += 0.4
    print(f"\nspoken {spoken} of {len(LINES)} observations")
    return 0


if __name__ == "__main__":
    sys.exit(main())
