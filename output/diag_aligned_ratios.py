# -*- coding: utf-8 -*-
"""拿识别流程对齐后的灰度图，打印 Q8~Q11 各格墨量。"""
import json
import os
import sys

ROOT = "C:/liuxing-yuejuan"
sys.path.insert(0, ROOT)
from app import omr  # noqa: E402
from app.image_prep import looks_color, dropout_red  # noqa: E402

DATA = os.path.join(ROOT, "dist", "流星阅卷", "data")
tpl = json.load(open(os.path.join(DATA, "templates", "物理课时练习卡.json"), encoding="utf-8"))
settings = json.load(open(os.path.join(DATA, "subjects", "物理", "settings.json"), encoding="utf-8"))

for name in ("page_001.jpg", "page_005.jpg", "page_007.jpg"):
    path = os.path.join(DATA, "scans", "物理", "20261120_082653", name)
    img = omr.load_image(path)
    drop = looks_color(img)
    if drop:
        img = dropout_red(img)
    res = omr.recognize_card(img, tpl, page_name=name, read_subjective=False,
                             dropout=drop, segments=settings["objective_segments"],
                             faint_fallback=True, sub_ids=set(), stripes_fix=True,
                             return_aligned=True)
    gray = res.get("_aligned_gray")
    print("\n===", name, "aligned", None if gray is None else gray.shape, "===")
    print("choices:", {k: v for k, v in sorted(res.get("choices", {}).items())})
    print("amb:", {k: v for k, v in sorted(res.get("choice_ambiguous", {}).items())})
    if gray is None:
        continue
    for gi, g in enumerate(tpl["grids"]["choices"]):
        out, _ = omr.read_options_grid(gray, g, faint_fallback=True)
        for i, r in enumerate(out):
            q = gi * g["rows"] + i + 1
            if 8 <= q <= 11:
                print("Q%-2d %s | filled=%s best=%s" % (
                    q, " ".join("%.3f" % v for v in r["ratios"]),
                    r["filled"], r["best"]))
