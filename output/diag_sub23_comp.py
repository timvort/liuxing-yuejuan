# -*- coding: utf-8 -*-
"""原型7：连通域大组件法读分数条。

条带 ±1.6r 带内二值化 → 连通域 → 面积 ≥ 0.10×格面积 的大组件
（笔迹记号：涂点/画圈/打勾；标题文字笔画是小组件被滤掉）→
质心 x 归属格子。对每卡输出各格累计大组件面积（归一）。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
import cv2

import app.omr as omr
from app.image_prep import fix_stripe_defects, normalize_paper_to_aspect

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BATCH = os.path.join(ROOT, "dist", "流星阅卷", "data", "scans",
                     "英语", "20261029_102756")
tpl = json.load(open(os.path.join(ROOT, "templates", "英语答题卡.json"),
                     encoding="utf-8"))
g3 = tpl["sub_score_grids"]["主观3"]
labels = g3["value_labels"]
res_json = json.load(open(os.path.join(ROOT, "dist", "流星阅卷", "data",
                                       "subjects", "英语", "results.json"),
                          encoding="utf-8"))["omr_results"]


def back_canvas_unblurred(path):
    img = omr.load_image(path)
    img, _ = fix_stripe_defects(img)
    al, found, _ = omr.align_card(img, return_info=True)
    if tpl.get("aligned_aspect") and found:
        al = normalize_paper_to_aspect(
            al, tpl["aligned_aspect"],
            tol=float(tpl.get("aligned_aspect_tol", 0.05)))
    al2, found2, _ = omr.align_card(al, return_info=True)
    return al2 if found2 else al


def comp_read(gray, g, area_frac=0.10, band=1.6, debug=None):
    H, W = gray.shape
    ox, oy = g["origin_x"] * W, g["origin_y"] * H
    sx = g["step_x"] * W
    r = g.get("radius", 0.01) * min(W, H)
    n = int(g["cols"])
    y0 = int(max(0, oy - band * r)); y1 = int(min(H, oy + band * r))
    x0 = int(max(0, ox - 1.2 * r)); x1 = int(min(W, ox + (n - 1) * sx + 1.2 * r))
    roi = gray[y0:y1, x0:x1]
    paper = float(np.percentile(roi, 85))
    thr = min(170.0, max(paper * 0.6, paper - 40.0))
    binv = (roi < thr).astype(np.uint8)
    binv = cv2.morphologyEx(binv, cv2.MORPH_CLOSE, np.ones((2, 2), np.uint8))
    ncomp, lab, stats, cent = cv2.connectedComponentsWithStats(binv, 8)
    cell_area = np.pi * r * r
    per_cell = np.zeros(n)
    comps = []
    for k in range(1, ncomp):
        x, y, w, h, area = stats[k]
        if area < area_frac * cell_area:
            continue
        cx = cent[k][0] + x0
        if w > 3.0 * sx:                 # 跨 3 格以上的横划：不可靠
            comps.append(("WIDE", area, cx))
            continue
        i = int(round((cx - ox) / sx))
        if 0 <= i < n:
            per_cell[i] += area / cell_area
            comps.append((labels[i], area, cx))
    if debug:
        print("   大组件:", comps[:8])
    return per_cell


if __name__ == "__main__":
    for idx, rj in enumerate(res_json, 1):
        bp = os.path.join(BATCH, "page_%03d.jpg" % (2 * idx))
        if not os.path.exists(bp):
            continue
        gray = omr.to_gray(back_canvas_unblurred(bp))
        rr = comp_read(gray, g3, debug=(idx == 2))
        order = np.argsort(-rr)[:4]
        nz = [i for i in order if rr[i] > 0.02]
        print("card%-2d %s 存档主3=%-5s | %s" % (
            idx, rj["student_no"], (rj.get("sub_scores") or {}).get("主观3"),
            " ".join("%s:%.2f" % (labels[i], rr[i]) for i in nz) or "(无大组件)"))
