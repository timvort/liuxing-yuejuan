# -*- coding: utf-8 -*-
"""看双读择优在漏读页上到底选了哪边。"""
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

orig_q = omr._options_read_quality
orig_sig = omr._options_rows_sig
seq = {"n": 0}

def wq(rows):
    seq["n"] += 1
    score = orig_q(rows)
    print("  quality#%d = %.3f | Q1-5: %s" % (
        seq["n"], score,
        [(r["filled"], round(r["ratio"], 3), r["best"]) for r in rows[:5]]))
    return score

def ws(rows):
    return orig_sig(rows)

omr._options_read_quality = wq
omr._options_rows_sig = ws

for name in ("page_004.jpg", "page_014.jpg"):
    print("\n===", name, "===")
    seq["n"] = 0
    path = os.path.join(DATA, "scans", "物理", "20261120_082653", name)
    img = omr.load_image(path)
    drop = looks_color(img)
    if drop:
        img = dropout_red(img)
    res = omr.recognize_card(img, tpl, page_name=name, read_subjective=False,
                             dropout=drop, segments=settings["objective_segments"],
                             faint_fallback=True, sub_ids=set(), stripes_fix=True)
    print("  RESULT Q1-5:", {k: v for k, v in sorted(res["choices"].items()) if k <= 5})
    print("  FLAGS:", [f[:40] for f in res["flags"]])
