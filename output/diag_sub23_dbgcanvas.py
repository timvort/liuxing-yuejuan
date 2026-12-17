# -*- coding: utf-8 -*-
"""用真实运行存的 debug 背面画布重算主观3比例，与我的复刻管线对比。"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np

import app.omr as omr

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DBG = os.path.join(ROOT, "dist", "流星阅卷", "data", "output", "debug",
                   "20261029_102756")
tpl = json.load(open(os.path.join(ROOT, "templates", "英语答题卡.json"),
                     encoding="utf-8"))
g3 = tpl["sub_score_grids"]["主观3"]


def ratios(gray, g):
    H, W = gray.shape
    ox, oy = g["origin_x"] * W, g["origin_y"] * H
    sx = g["step_x"] * W
    r = g.get("radius", 0.01) * min(W, H)
    return [omr._bubble_ratio(gray, ox + i * sx, oy, r)
            for i in range(int(g["cols"]))]


for card in sys.argv[1:]:
    p = os.path.join(DBG, "card_%03d_back.png" % int(card))
    if not os.path.exists(p):
        print(card, "缺", p)
        continue
    gray = omr.to_gray(omr.load_image(p))
    rr = ratios(gray, g3)
    print("card%s 尺寸=%s:" % (card, gray.shape))
    print("  ", " ".join("%s:%.2f" % (g3["value_labels"][i], v)
                         for i, v in enumerate(rr) if v > 0.05))
