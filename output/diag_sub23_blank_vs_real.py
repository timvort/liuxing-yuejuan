# -*- coding: utf-8 -*-
"""空白标准卡 vs 实扫卡：主观3条同一位置逐格比例对比（判定污染源）。"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np

import app.omr as omr
from app.image_prep import fix_stripe_defects, normalize_paper_to_aspect

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BATCH = os.path.join(ROOT, "dist", "流星阅卷", "data", "scans",
                     "英语", "20261029_102756")
tpl = json.load(open(os.path.join(ROOT, "templates", "英语答题卡.json"),
                     encoding="utf-8"))
g3 = tpl["sub_score_grids"]["主观3"]


def back_canvas(path):
    img = omr.load_image(path)
    img, _ = fix_stripe_defects(img)
    al, found, _ = omr.align_card(img, return_info=True)
    if tpl.get("aligned_aspect") and found:
        al = normalize_paper_to_aspect(al, tpl["aligned_aspect"],
                                       tol=float(tpl.get("aligned_aspect_tol", 0.05)))
    al2, found2, _ = omr.align_card(al, return_info=True)
    return al2 if found2 else al


def ratios(gray, g):
    H, W = gray.shape
    ox, oy = g["origin_x"] * W, g["origin_y"] * H
    sx = g["step_x"] * W
    r = g.get("radius", 0.01) * min(W, H)
    return [omr._bubble_ratio(gray, ox + i * sx, oy, r)
            for i in range(int(g["cols"]))]


targets = [
    ("空白卡side2", os.path.join(ROOT, "scans", "英语模板", "side2_aligned.jpg")),
    ("空白卡side2原图", os.path.join(ROOT, "scans", "英语模板", "side2", "page_001.jpg")),
]
for p in sys.argv[1:]:
    targets.append(("page_%s" % p, os.path.join(BATCH, "page_%03d.jpg" % int(p))))

for name, path in targets:
    if not os.path.exists(path):
        print(name, "缺文件", path)
        continue
    gray = omr.to_gray(back_canvas(path))
    rr = ratios(gray, g3)
    print("%-14s" % name, " ".join(
        "%s:%.2f" % (g3["value_labels"][i], v) for i, v in enumerate(rr)
        if v > 0.02 or int(g3["value_labels"][i]) % 5 == 0))
