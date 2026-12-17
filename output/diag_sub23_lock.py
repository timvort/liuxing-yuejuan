# -*- coding: utf-8 -*-
"""原型2：用「印刷圆环」锁定分数条位置。

目标函数：候选 (dx,dy) 处，26 格圆环(0.7r~1.05r)墨量的中位数——
圆圈行对所有格都亮(印刷)，标题文字只亮 6 格，中位数不受其影响。
输出每卡锁定的偏移 + 锁定后的涂点比例行。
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


def ring_dark(gray, cx, cy, r, ring=(0.7, 1.05)):
    x0, x1 = max(0, int(cx - r * 1.1)), min(gray.shape[1], int(cx + r * 1.1) + 1)
    y0, y1 = max(0, int(cy - r * 1.1)), min(gray.shape[0], int(cy + r * 1.1) + 1)
    roi = gray[y0:y1, x0:x1]
    if roi.size == 0:
        return 0.0
    yy, xx = np.mgrid[0:roi.shape[0], 0:roi.shape[1]]
    d2 = (xx - (cx - x0)) ** 2 + (yy - (cy - y0)) ** 2
    m = (d2 >= (r * ring[0]) ** 2) & (d2 <= (r * ring[1]) ** 2)
    if not m.any():
        return 0.0
    paper = float(np.percentile(roi, 90))
    thr = min(170.0, max(paper * 0.6, paper - 40.0))
    return float(np.mean(roi[m] < thr))


def lock_and_read(gray, g):
    H, W = gray.shape
    ox, oy = g["origin_x"] * W, g["origin_y"] * H
    sx = g["step_x"] * W
    r = g.get("radius", 0.01) * min(W, H)
    n = int(g["cols"])
    best = None
    for dy in np.linspace(-1.2 * r, 1.2 * r, 13):
        for dx in np.linspace(-0.5 * sx, 0.5 * sx, 13):
            vals = [ring_dark(gray, ox + i * sx + dx, oy + dy, r)
                    for i in range(n)]
            score = float(np.median(vals))
            if best is None or score > best[0]:
                best = (score, dx, dy)
    _, dx, dy = best
    rr = [omr._bubble_ratio(gray, ox + i * sx + dx, oy + dy, r)
          for i in range(n)]
    return best, np.array(rr)


def run(path, name, expect=None):
    gray = omr.to_gray(back_canvas_unblurred(path))
    (score, dx, dy), rr = lock_and_read(gray, g3)
    order = np.argsort(-rr)[:4]
    print("%-12s 锁定环墨中位=%.2f (dx=%+.0f,dy=%+.0f) r=%d | %s" % (
        name, score, dx, dy, int(g3.get("radius", .01) * min(gray.shape)),
        " ".join("%s:%.2f" % (labels[i], rr[i]) for i in order)))


if __name__ == "__main__":
    run(os.path.join(ROOT, "scans", "英语模板", "side2", "page_001.jpg"),
        "空白卡")
    for idx, rj in enumerate(res_json, 1):
        bp = os.path.join(BATCH, "page_%03d.jpg" % (2 * idx))
        if not os.path.exists(bp):
            continue
        run(bp, "card%d" % idx,
            (rj.get("sub_scores") or {}).get("主观3"))
