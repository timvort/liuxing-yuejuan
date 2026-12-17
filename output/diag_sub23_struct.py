# -*- coding: utf-8 -*-
"""复刻英语卡背页识别管线，输出主观3分数条区域的 ASCII 结构图。

管线（与 recognize_card_pair 一致）：fix_stripe_defects → align_card →
normalize_paper_to_aspect → 内层再 align_card（背面双次对齐）。
然后在最终画布上按模板坐标裁分数条带，输出：
  1) 每个气泡格的圆内暗比例（read_digits_grid 同口径）
  2) 条带二值化 ASCII 图（# 暗 . 亮），列对齐气泡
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


def back_canvas(path):
    img = omr.load_image(path)
    img, _ = fix_stripe_defects(img)
    al, found, _ = omr.align_card(img, return_info=True)
    if tpl.get("aligned_aspect") and found:
        al = normalize_paper_to_aspect(al, tpl["aligned_aspect"],
                                       tol=float(tpl.get("aligned_aspect_tol", 0.05)))
    # 内层二次对齐（背面恒定走）
    al2, found2, info = omr.align_card(al, return_info=True)
    return al2 if found2 else al


def ascii_strip(gray, g, cols_w=3):
    H, W = gray.shape
    ox, oy = g["origin_x"] * W, g["origin_y"] * H
    sx = g["step_x"] * W
    r = g.get("radius", 0.01) * min(W, H)
    n = int(g["cols"])
    y0 = int(max(0, oy - 2.6 * r)); y1 = int(min(H, oy + 2.6 * r))
    x0 = int(max(0, ox - 1.6 * r)); x1 = int(min(W, ox + (n - 1) * sx + 1.6 * r))
    roi = gray[y0:y1, x0:x1]
    # 阈值：纸面 85 分位 -40
    paper = float(np.percentile(roi, 85))
    thr = min(170.0, max(paper * 0.6, paper - 40.0))
    binv = (roi < thr)
    # 纵向每 r/3 一行、横向压到每格 3 字符
    step_y = max(1, int(r / 3))
    out = []
    hdr = "纸面=%d 阈=%d r=%d sx=%d 条y[%d,%d]" % (paper, thr, r, sx, y0, y1)
    for yy in range(0, roi.shape[0], step_y):
        row = ""
        for xx in range(0, roi.shape[1], max(1, int(sx / cols_w))):
            blk = binv[yy:yy + step_y, xx:xx + max(1, int(sx / cols_w))]
            frac = blk.mean() if blk.size else 0
            row += "#" if frac > 0.5 else ("+" if frac > 0.2 else ".")
        out.append(row)
    # 气泡圆心比例行
    ratios = []
    for i in range(n):
        ratios.append(omr._bubble_ratio(gray, ox + i * sx, oy, r))
    rat_row = "".join(("%X" % min(15, int(v * 16))) for v in ratios)
    lab_row = "".join((g["value_labels"][i][0] if i < len(g["value_labels"])
                       else "?")[:1] for i in range(n))
    print(hdr)
    for line in out:
        print(line)
    print("气泡圆内暗比例(十六进制,0=F):", rat_row)
    print("标签首字符:", lab_row)


def ratios_line(gray, g):
    H, W = gray.shape
    ox, oy = g["origin_x"] * W, g["origin_y"] * H
    sx = g["step_x"] * W
    r = g.get("radius", 0.01) * min(W, H)
    n = int(g["cols"])
    return [omr._bubble_ratio(gray, ox + i * sx, oy, r) for i in range(n)]


pages = sys.argv[1:] or ["4"]
g3 = tpl["sub_score_grids"]["主观3"]
g2 = tpl["sub_score_grids"]["主观2"]
for p in pages:
    fp = os.path.join(BATCH, "page_%03d.jpg" % int(p))
    cv = back_canvas(fp)
    gray = omr.to_gray(cv)
    print("=" * 70)
    print("page_%s  尺寸=%s  主观3圆内比例:" % (p, gray.shape))
    print(" ".join("%s=%.2f" % (g3["value_labels"][i], v)
                   for i, v in enumerate(ratios_line(gray, g3))))
    ascii_strip(gray, g3)
