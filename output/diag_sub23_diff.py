# -*- coding: utf-8 -*-
"""原型6：差分读数——卡条带配准到批内静态层后逐像素相减，残墨即笔迹。

输出：每卡逐格残墨比例 + 峰/次差；附 card2 的差分 ASCII 位图
（# = 卡比静态层暗 ≥30 的像素，直观看到笔迹落点）。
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

strips = [strip_of(g).astype(np.float32) for _, _, g in cards]
static = np.median(np.stack(strips), axis=0)


def reg_strip(s):
    (dx, dy), resp = cv2.phaseCorrelate(s, static)
    M = np.float32([[1, 0, -dx], [0, 1, -dy]])
    return cv2.warpAffine(s, M, (TW, TH), flags=cv2.INTER_LINEAR,
                          borderMode=cv2.BORDER_REPLICATE), resp, (dx, dy)


# 差分读数：TW×TH 帧上第 i 格圆内「卡比静态层暗≥30」的像素比例
def cell_boxes():
    # 条带归一 x → 卡片 x 的近似映射：线性（strip x 覆盖 STRIP[0..2]）
    H, W = cards[0][2].shape
    ox = g3["origin_x"] * W
    sx = g3["step_x"] * W
    r = g3["radius"] * min(W, H)
    n = int(g3["cols"])
    boxes = []
    for i in range(n):
        cxn = (ox + i * sx) / W          # 归一 x
        fx = (cxn - STRIP[0]) / (STRIP[2] - STRIP[0]) * TW
        boxes.append((fx, r / W / (STRIP[2] - STRIP[0]) * TW))
    return boxes


BOXES = cell_boxes()
RB = max(4, int(min(b[1] for b in BOXES)))


def diff_read(s):
    reg, resp, (dx, dy) = reg_strip(s)
    resid = np.clip(static - reg, 0, None)
    out = []
    for fx, _ in BOXES:
        x0 = int(fx - RB); x1 = int(fx + RB)
        roi = resid[:, max(0, x0):x1]
        if roi.size == 0:
            out.append(0.0)
            continue
        # 圆形掩码
        yy, xx = np.mgrid[0:roi.shape[0], 0:roi.shape[1]]
        c = (roi.shape[1] - 1) / 2.0
        cy = TH / 2.0 - (dy if False else 0)
        m = ((xx - c) ** 2 + (yy - cy) ** 2) <= RB ** 2
        out.append(float((roi[m] >= 30).mean()))
    return np.array(out), resp, (dx, dy)


if __name__ == "__main__":
    show = [i for i, a in enumerate(sys.argv[1:], 0)] if len(sys.argv) > 1 else None
    for (idx, rj, gray), s in zip(cards, strips):
        rr, resp, (dx, dy) = diff_read(s)
        order = np.argsort(-rr)[:4]
        print("card%-2d %s 存档主3=%-5s resp=%.2f d=(%+.0f,%+.0f) | %s" % (
            idx, rj["student_no"], (rj.get("sub_scores") or {}).get("主观3"),
            resp, dx, dy,
            " ".join("%s:%.2f" % (labels[i], rr[i]) for i in order
                     if rr[i] > 0.02)))
    # card2 差分 ASCII（格 8~18）
    if show is None:
        s = strips[1]
        reg, resp, _ = reg_strip(s)
        resid = np.clip(static - reg, 0, None)
        x0 = int(BOXES[8][0] - RB * 2); x1 = int(BOXES[18][0] + RB * 2)
        sub = resid[:, x0:x1]
        cell = 6
        print("\ncard2 差分 ASCII（# 残墨重 + 轻，列≈格边界）：")
        for y in range(0, TH, cell // 2):
            row = ""
            for x in range(0, sub.shape[1], cell):
                blk = sub[y:y + cell // 2, x:x + cell]
                v = blk.mean() if blk.size else 0
                row += "#" if v > 60 else ("+" if v > 25 else
                                           ("." if v > 8 else " "))
            print(row)
        # 标尺：格心位置
        ruler = [" "] * (sub.shape[1] // cell + 1)
        for i in range(8, 19):
            pos = int((BOXES[i][0] - x0) / cell)
            if 0 <= pos < len(ruler):
                ruler[pos] = labels[i][0] if len(labels[i]) == 1 else "?"
        print("".join(ruler))
        print("格心标尺(两位数格只标?, 从左到右应为 17 16 15 14 13 12 11 10 9 8 ...)")
