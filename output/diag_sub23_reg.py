# -*- coding: utf-8 -*-
"""原型4：空白标定卡相位相关配准条带 → 按每卡位移读主观3。

条带区域（含标题+圆圈+标签，全为印刷、每卡相同）与空白标定帧做
phaseCorrelate 求本卡印刷位移 (dx,dy)，网格原点平移后无模糊采样。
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

STRIP = (0.005, 0.002, 0.985, 0.050)   # x1,y1,x2,y2 条带邻域（归一）
TW, TH = 1600, 80                       # 配准用重采样尺寸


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


blank = omr.to_gray(back_canvas_unblurred(
    os.path.join(ROOT, "scans", "英语模板", "side2", "page_001.jpg")))
blank_strip = strip_of(blank).astype(np.float32)
bH, bW = blank.shape


def read_card(path):
    gray = omr.to_gray(back_canvas_unblurred(path))
    s = strip_of(gray).astype(np.float32)
    (dx, dy), resp = cv2.phaseCorrelate(s, blank_strip)
    # 像素位移换回本卡比例（条带重采样到 TW×TH）
    sx_px = dx * (STRIP[2] - STRIP[0]) * gray.shape[1] / TW
    sy_px = dy * (STRIP[3] - STRIP[1]) * gray.shape[0] / TH
    H, W = gray.shape
    ox = g3["origin_x"] * W + sx_px
    oy = g3["origin_y"] * H + sy_px
    sx = g3["step_x"] * W
    r = g3["radius"] * min(W, H)
    rr = [omr._bubble_ratio(gray, ox + i * sx, oy, r)
          for i in range(int(g3["cols"]))]
    return (sx_px, sy_px, resp), np.array(rr)


if __name__ == "__main__":
    print("空白条带尺寸:", blank_strip.shape)
    for idx, rj in enumerate(res_json, 1):
        bp = os.path.join(BATCH, "page_%03d.jpg" % (2 * idx))
        if not os.path.exists(bp):
            continue
        (sxp, syp, resp), rr = read_card(bp)
        order = np.argsort(-rr)[:4]
        print("card%-2d %s 存档主3=%-5s 位移=(%+.1f,%+.1f)px 响应=%.2f | %s" % (
            idx, rj["student_no"], (rj.get("sub_scores") or {}).get("主观3"),
            sxp, syp, resp,
            " ".join("%s:%.2f" % (labels[i], rr[i]) for i in order)))
