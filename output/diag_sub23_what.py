# -*- coding: utf-8 -*-
"""背页顶部区域 OCR + 宽上下文 ASCII：识别主观3条上 10-15 格的污染源。"""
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
er3 = tpl["essay_regions"]["主观3"]
print("essay 主观3 rect:", er3.get("rect"), "page:", er3.get("page"))


def back_canvas(path):
    img = omr.load_image(path)
    img, _ = fix_stripe_defects(img)
    al, found, _ = omr.align_card(img, return_info=True)
    if tpl.get("aligned_aspect") and found:
        al = normalize_paper_to_aspect(al, tpl["aligned_aspect"],
                                       tol=float(tpl.get("aligned_aspect_tol", 0.05)))
    al2, found2, _ = omr.align_card(al, return_info=True)
    return al2 if found2 else al


page = sys.argv[1] if len(sys.argv) > 1 else "4"
cv = back_canvas(os.path.join(BATCH, "page_%03d.jpg" % int(page)))
gray = omr.to_gray(cv)
H, W = gray.shape
ox, oy = g3["origin_x"] * W, g3["origin_y"] * H
sx = g3["step_x"] * W
r = g3.get("radius", 0.01) * min(W, H)

# OCR 顶部区域（y 0~oy+6r，全宽）
y0 = 0
y1 = int(oy + 6 * r)
x0 = int(ox - 2 * r)
x1 = int(ox + 25 * sx + 2 * r)
crop = gray[y0:y1, x0:x1]
crop_bgr = cv2.cvtColor(crop, cv2.COLOR_GRAY2BGR)
fn = os.path.join(ROOT, "output", "diag_sub23", "top_%s.png" % page)
ok, buf = cv2.imencode(".png", crop_bgr)
open(fn, "wb").write(buf.tobytes())

from rapidocr_onnxruntime import RapidOCR
ocr = RapidOCR()
res, _ = ocr(fn)
print("== 顶部区域 OCR:", fn)
if res:
    for box, txt, conf in res:
        # box 相对 crop 的坐标 → 换回整页归一化
        bx = (box[0][0] + x0) / W
        by = (box[0][1] + y0) / H
        print("  [%.3f,%.3f] %r conf=%.2f" % (bx, by, txt, conf))
else:
    print("  (无识别结果)")

# 宽上下文 ASCII：y from oy-10r 到 oy+16r
yy0 = int(max(0, oy - 10 * r)); yy1 = int(min(H, oy + 16 * r))
xx0 = int(max(0, ox - 2 * r)); xx1 = int(min(W, ox + 25 * sx + 2 * r))
roi = gray[yy0:yy1, xx0:xx1]
paper = float(np.percentile(roi, 85))
thr = min(170.0, max(paper * 0.6, paper - 40.0))
binv = (roi < thr)
cell = max(2, int(r / 2))
print("== 上下文 ASCII (每格=%dpx, 条行oy=%d, r=%d):" % (cell, oy, r))
for yy in range(0, roi.shape[0], cell):
    row = ""
    for xx in range(0, roi.shape[1], cell * 2):
        blk = binv[yy:yy + cell, xx:xx + cell * 2]
        frac = blk.mean() if blk.size else 0
        row += "#" if frac > 0.45 else ("+" if frac > 0.15 else ".")
    mark = " <== 条行" if abs(yy0 + yy - oy) < cell else ""
    print(row + mark)
