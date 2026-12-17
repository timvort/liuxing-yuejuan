# -*- coding: utf-8 -*-
"""全批 21 张背页主观3条逐格比例 → 验证「标题静态污染 + 真涂点可分」假设。

输出：每页比例行 + 全批逐格 30 分位（静态本底）+ 扣除本底后的峰值。
"""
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
res = json.load(open(os.path.join(ROOT, "dist", "流星阅卷", "data",
                                  "subjects", "英语", "results.json"),
                     encoding="utf-8"))["omr_results"]


def back_canvas(path):
    img = omr.load_image(path)
    img, _ = fix_stripe_defects(img)
    al, found, _ = omr.align_card(img, return_info=True)
    if tpl.get("aligned_aspect") and found:
        al = normalize_paper_to_aspect(
            al, tpl["aligned_aspect"],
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


all_rows = []
for idx, r in enumerate(res, 1):
    bp = os.path.join(BATCH, "page_%03d.jpg" % (2 * idx))
    if not os.path.exists(bp):
        print(idx, r["student_no"], "缺背面")
        continue
    gray = omr.to_gray(back_canvas(bp))
    rr = np.array(ratios(gray, g3))
    all_rows.append(rr)
    peak = int(np.argmax(rr))
    print("%s 存档主3=%s | 峰值格=%s(%.2f) 次高=%s(%.2f)" % (
        r["student_no"], (r.get("sub_scores") or {}).get("主观3"),
        g3["value_labels"][peak], rr[peak],
        g3["value_labels"][int(np.argsort(rr)[-2])], np.sort(rr)[-2]))

M = np.array(all_rows)
base = np.percentile(M, 30, axis=0)
print("\n静态本底(30分位):", " ".join(
    "%s:%.2f" % (g3["value_labels"][i], v)
    for i, v in enumerate(base) if v > 0.02))
print("\n扣除本底后各页峰值:")
for row, r in zip(all_rows, res):
    resid = np.clip(row - base, 0, None)
    peak = int(np.argmax(resid))
    print("%s 存档=%s → 残差峰=%s(%.2f) 次高=%.2f" % (
        r["student_no"], (r.get("sub_scores") or {}).get("主观3"),
        g3["value_labels"][peak], resid[peak], np.sort(resid)[-2]))
