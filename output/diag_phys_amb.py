# -*- coding: utf-8 -*-
"""抽查被判 choice_ambiguous 的物理卡，核对原始墨量。"""
import json
import os
import sys

import cv2
import numpy as np

ROOT = "C:/liuxing-yuejuan"
sys.path.insert(0, ROOT)
from app.omr import read_options_grid  # noqa: E402

DATA = os.path.join(ROOT, "dist", "流星阅卷", "data")
results = json.load(open(os.path.join(DATA, "subjects", "物理", "results.json"), encoding="utf-8"))["omr_results"]
tpl = json.load(open(os.path.join(DATA, "templates", "物理课时练习卡.json"), encoding="utf-8"))
grids = tpl["grids"]["choices"]

picks = []
for r in results:
    amb = r.get("choice_ambiguous") or {}
    if "8" in amb and "9" in amb and len(picks) < 6:
        picks.append(r)

for r in picks:
    path = r["_img"]
    img = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        print("MISSING", path)
        continue
    red = img[:, :, 2]
    print("\n--- %s %s (saved amb 8=%s 9=%s 10=%s 11=%s) ---" % (
        r.get("student_no"), os.path.basename(path),
        r.get("choice_ambiguous", {}).get("8"),
        r.get("choice_ambiguous", {}).get("9"),
        r.get("choice_ambiguous", {}).get("10"),
        r.get("choice_ambiguous", {}).get("11")))
    for gi, g in enumerate(grids):
        out, _ = read_options_grid(red, g, faint_fallback=True)
        for i, res in enumerate(out):
            q = gi * g["rows"] + i + 1
            if q < 8 or q > 11:
                continue
            print("Q%-2d %s | filled=%s best=%s" % (
                q, " ".join("%.3f" % v for v in res["ratios"]),
                res["filled"], res["best"]))
