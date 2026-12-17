# -*- coding: utf-8 -*-
"""原型3：位置最大池化读分数条（不模糊画布）。

每格比例 = max over (dx,dy) 邻域的 _bubble_ratio。细笔道涂点对
上游 ±0.5 格的对位残差免疫；印刷文字本底取不到高值。
输出每卡 top4 与 峰/次差，验证能否单值定分。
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
g2 = tpl["sub_score_grids"]["主观2"]
labels = g3["value_labels"]
res_json = json.load(open(os.path.join(ROOT, "dist", "流星阅卷", "data",
                                       "subjects", "英语", "results.json"),
                          encoding="utf-8"))["omr_results"]

DYS = np.linspace(-0.9, 0.9, 5)     # × r
DXS = np.linspace(-0.45, 0.45, 5)   # × sx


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


def maxpool_read(gray, g):
    H, W = gray.shape
    ox, oy = g["origin_x"] * W, g["origin_y"] * H
    sx = g["step_x"] * W
    r = g.get("radius", 0.01) * min(W, H)
    n = int(g["cols"])
    out = []
    for i in range(n):
        cx = ox + i * sx
        best = 0.0
        for dy in DYS:
            for dx in DXS:
                v = omr._bubble_ratio(gray, cx + dx * sx, oy + dy * r, r)
                best = max(best, v)
        out.append(best)
    return np.array(out)


if __name__ == "__main__":
    sid = sys.argv[1] if len(sys.argv) > 1 else "主观3"
    g = g3 if sid == "主观3" else g2
    for idx, rj in enumerate(res_json, 1):
        p = os.path.join(
            BATCH, "page_%03d.jpg" % ((2 * idx) if sid == "主观3"
                                      else (2 * idx - 1)))
        if not os.path.exists(p):
            continue
        gray = omr.to_gray(back_canvas_unblurred(p))
        rr = maxpool_read(gray, g)
        order = np.argsort(-rr)[:4]
        gap = rr[order[0]] - rr[order[1]]
        print("card%-2d %s 存档%s=%-5s | %s  峰差=%.2f" % (
            idx, rj["student_no"], sid,
            (rj.get("sub_scores") or {}).get(sid),
            " ".join("%s:%.2f" % (g["value_labels"][i], rr[i])
                     for i in order), gap))
