# -*- coding: utf-8 -*-
"""诊断 2026-11-20 物理卡第 8~11 题大面积判多涂的原因。"""
import json
import os
import sys

import cv2
import numpy as np

ROOT = "C:/liuxing-yuejuan"
sys.path.insert(0, ROOT)
from app.omr import read_options_grid  # noqa: E402

DATA = os.path.join(ROOT, "dist", "流星阅卷", "data")
TPL = os.path.join(DATA, "templates", "物理课时练习卡.json")
PAGE = os.path.join(DATA, "scans", "物理", "20261120_082653", "page_001.jpg")

tpl = json.load(open(TPL, encoding="utf-8"))
img = cv2.imdecode(np.fromfile(PAGE, dtype=np.uint8), cv2.IMREAD_COLOR)
print("image", img.shape if img is not None else "MISSING")
gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
red = img[:, :, 2]  # dropout_red 取 R 通道

grids = tpl["grids"]["choices"]
print("choice grids:", len(grids))
for gi, g in enumerate(grids):
    print("grid", gi, "x=", g["origin_x"], "rows=", g["rows"], "cols=", g["cols"])

for name, mat in (("gray", gray), ("red", red)):
    print("\n=== channel:", name, "===")
    for gi, g in enumerate(grids):
        out, _ = read_options_grid(mat, g, faint_fallback=True)
        for i, res in enumerate(out):
            q = gi * g["rows"] + i + 1
            if q > 11:
                continue
            vals = " ".join("%.3f" % v for v in res["ratios"])
            print("Q%-2d  %s | filled=%s best=%s low=%s" %
                  (q, vals, res["filled"], res["best"], res["low_confidence"]))
