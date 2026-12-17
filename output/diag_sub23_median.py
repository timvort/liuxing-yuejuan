# -*- coding: utf-8 -*-
"""原型5：批内中位数印刷层自标定 → 每卡相位相关配准 → 读主观3。

1) 20 张实卡背页条带重采样对齐帧后逐像素取中位 → 静态印刷层参考
   （涂点每卡一格、中位数滤除）；
2) 每卡条带 vs 参考相位相关求位移，网格原点平移后无模糊采样。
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

STRIP = (0.005, 0.002, 0.985, 0.050)
TW, TH = 1600, 80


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


def strip_of(gray):
    H, W = gray.shape
    x1, y1, x2, y2 = STRIP
    roi = gray[int(y1 * H):int(y2 * H), int(x1 * W):int(x2 * W)]
    return cv2.resize(roi, (TW, TH), interpolation=cv2.INTER_AREA)


cards = []
for idx, rj in enumerate(res_json, 1):
    bp = os.path.join(BATCH, "page_%03d.jpg" % (2 * idx))
    if os.path.exists(bp):
        cards.append((idx, rj, omr.to_gray(back_canvas_unblurred(bp))))

strips = np.median(np.stack([strip_of(g).astype(np.float32)
                             for _, _, g in cards]), axis=0)
ref = strips.astype(np.float32)

for idx, rj, gray in cards:
    s = strip_of(gray).astype(np.float32)
    (dx, dy), resp = cv2.phaseCorrelate(s, ref)
    sx_px = dx * (STRIP[2] - STRIP[0]) * gray.shape[1] / TW
    sy_px = dy * (STRIP[3] - STRIP[1]) * gray.shape[0] / TH
    H, W = gray.shape
    ox = g3["origin_x"] * W + sx_px
    oy = g3["origin_y"] * H + sy_px
    sx = g3["step_x"] * W
    r = g3["radius"] * min(W, H)
    rr = np.array([omr._bubble_ratio(gray, ox + i * sx, oy, r)
                   for i in range(int(g3["cols"]))])
    order = np.argsort(-rr)[:4]
    print("card%-2d %s 存档主3=%-5s 位移=(%+.1f,%+.1f)px 响应=%.2f | %s" % (
        idx, rj["student_no"], (rj.get("sub_scores") or {}).get("主观3"),
        sx_px, sy_px, resp,
        " ".join("%s:%.2f" % (labels[i], rr[i]) for i in order)))
