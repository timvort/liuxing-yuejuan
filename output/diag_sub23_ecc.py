# -*- coding: utf-8 -*-
"""ECC 亚像素配准实验：验证符号约定 + 量化收益（3 张已知真值卡 + 全批间隙）。

锁的三种：none（模板原点）/ phase（现行 reg_ref）/ phase+ECC。
真值参照：card1=21、card8=20（未模糊帧 0.53@20）、card17=15。
指标：真值格比例、区内 top1-top2 间隙。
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
ref = g3["reg_ref"]
img_ref = cv2.imdecode(np.frombuffer(
    __import__("base64").b64decode(ref["png"]), np.uint8),
    cv2.IMREAD_GRAYSCALE)
STRIP = tuple(ref["rect"]); RW, RH = ref["w"], ref["h"]
TRUTH = {1: ("21", 4), 8: ("20", 5), 17: ("15", 10)}   # card→(真值,格index=25-分值)
ZONE = g3["static_zone"]


def canvas(path):
    img = omr.load_image(path)
    img, _ = fix_stripe_defects(img)
    al, f, _ = omr.align_card(img, return_info=True)
    if tpl.get("aligned_aspect") and f:
        al = normalize_paper_to_aspect(
            al, tpl["aligned_aspect"],
            tol=float(tpl.get("aligned_aspect_tol", 0.05)))
    al2, _, _ = omr.align_card(al, return_info=True)
    return al2


def strip_full(gray):
    H, W = gray.shape
    x1, y1, x2, y2 = STRIP
    return gray[int(y1 * H):int(y2 * H), int(x1 * W):int(x2 * W)]


def ecc_refine(roi, dx_px, dy_px, sign):
    """ECC 以相位粗位移为初值细化；sign=+1 warp直接用 / -1 取反试错。"""
    ref_f = cv2.resize(img_ref, (roi.shape[1], roi.shape[0]),
                       interpolation=cv2.INTER_CUBIC).astype(np.float32)
    roi_f = roi.astype(np.float32)
    warp = np.float32([[1, 0, sign * dx_px], [0, 1, sign * dy_px]])
    crit = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 60, 1e-5)
    try:
        cc, w = cv2.findTransformECC(ref_f, roi_f, warp,
                                     cv2.MOTION_TRANSLATION, crit,
                                     None, 5)
        return cc, w
    except cv2.error:
        return 0.0, warp


def ratios_at(gray, ox, oy):
    H, W = gray.shape
    sx = g3["step_x"] * W
    r = g3["radius"] * min(W, H)
    return [omr._bubble_ratio(gray, ox + i * sx, oy, r) for i in range(26)]


cards = None   # 仅占位：本实验按卡号直取页面，不需要卡片清单
print("card 真值 | 方案      真值格   区内top1-2间隙")
for card_no, (truth_label, truth_idx) in TRUTH.items():
    fp = os.path.join(BATCH, "page_%03d.jpg" % (2 * card_no - 1))
    bp = os.path.join(BATCH, "page_%03d.jpg" % (2 * card_no))
    gray = omr.to_gray(canvas(bp))
    H, W = gray.shape
    ox0, oy0 = g3["origin_x"] * W, g3["origin_y"] * H
    sx = g3["step_x"] * W
    roi = strip_full(gray)
    s = cv2.resize(roi, (RW, RH), interpolation=cv2.INTER_AREA).astype(np.float32)
    (dx, dy), resp = cv2.phaseCorrelate(s, img_ref.astype(np.float32))
    # 相位位移换算到全分辨率 strip 像素
    sx_full = (STRIP[2] - STRIP[0]) * W / RW
    sy_full = (STRIP[3] - STRIP[1]) * H / RH
    dx_px, dy_px = dx * sx_full, dy * sy_full
    row = {}
    def zone_cells():
        return [i for i in range(26)
                if ZONE[0] <= g3["origin_x"] + i * g3["step_x"] <= ZONE[1]]
    for name, ox, oy in (
            ("none ", ox0, oy0),
            ("phase", ox0 + dx / RW * (STRIP[2] - STRIP[0]),
             oy0 + dy / RH * (STRIP[3] - STRIP[1]))):
        rr = ratios_at(gray, ox, oy)
        zsorted = sorted(zone_cells(), key=lambda i: -rr[i])
        row[name] = (rr[truth_idx], rr[zsorted[0]] - rr[zsorted[1]],
                     labels[zsorted[0]])
    # ECC 两种符号
    for sign in (1, -1):
        cc, w = ecc_refine(roi, dx_px, dy_px, sign)
        dnx = w[0, 2] / roi.shape[1] * (STRIP[2] - STRIP[0])
        dny = w[1, 2] / roi.shape[0] * (STRIP[3] - STRIP[1])
        rr = ratios_at(gray, ox0 + dnx, oy0 + dny)
        zsorted = sorted(zone_cells(), key=lambda i: -rr[i])
        row["ecc%+d" % sign] = (rr[truth_idx], rr[zsorted[0]] - rr[zsorted[1]],
                                labels[zsorted[0]], cc)
    print("card%-2d %s" % (card_no, truth_label))
    for name, v in row.items():
        extra = " cc=%.2f" % v[3] if len(v) > 3 else ""
        print("   %-6s 真值格=%.2f  区内间隙=%.3f(top=%s)%s"
              % (name, v[0], v[1], v[2], extra))
