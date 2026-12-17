# -*- coding: utf-8 -*-
"""原型：主观3条带每卡局部重定位 + 无模糊采样。

对每张背页（外层对齐画布，同 recognize_card_pair 传入内层的图）：
  1. 复刻内层第二次 align_card（无模糊）
  2. 在条带附近搜索偏移 (dy,dx) 使「top1-中位数」分离度最大
  3. 用最佳偏移输出逐格比例
验证标记能否从标题文字本底中分出来。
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
    # 内层二次对齐（无模糊版——内层真实路径先 blur 再 align，
    # 这里验证「不模糊」的信号质量）
    al2, found2, _ = omr.align_card(al, return_info=True)
    return al2 if found2 else al


def row_at(gray, ox, oy, sx, r, n):
    return [omr._bubble_ratio(gray, ox + i * sx, oy, r) for i in range(n)]


def search_read(gray, g):
    H, W = gray.shape
    ox, oy = g["origin_x"] * W, g["origin_y"] * H
    sx = g["step_x"] * W
    r = g.get("radius", 0.01) * min(W, H)
    n = int(g["cols"])
    best = None
    for dy in np.linspace(-r * 0.6, r * 0.6, 5):
        for dx in np.linspace(-sx * 0.35, sx * 0.35, 5):
            rr = np.array(row_at(gray, ox + dx, oy + dy, sx, r, n))
            sep = rr.max() - np.median(rr)
            if best is None or sep > best[0]:
                best = (sep, dx, dy, rr)
    return best


for idx, rj in enumerate(res_json, 1):
    bp = os.path.join(BATCH, "page_%03d.jpg" % (2 * idx))
    if not os.path.exists(bp):
        continue
    gray = omr.to_gray(back_canvas_unblurred(bp))
    sep, dx, dy, rr = search_read(gray, g3)
    order = np.argsort(-rr)[:4]
    print("card%-2d %s 存档主3=%-5s 偏移(dx=%+.0f,dy=%+.0f r=%d) 分离=%.2f | %s" % (
        idx, rj["student_no"], (rj.get("sub_scores") or {}).get("主观3"),
        dx, dy, int(g3.get("radius", 0.01) * min(gray.shape)), sep,
        " ".join("%s:%.2f" % (labels[i], rr[i]) for i in order)))
