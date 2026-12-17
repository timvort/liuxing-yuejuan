# -*- coding: utf-8 -*-
"""通用卡模板审计（2026-11-05）：3 张存档真扫 × 通用课时练习卡模板。
1) 对齐+叠图目检（残差）；2) 基线识别；3) 红印在救援口径(cap230)的幽灵探针。
输出 output/general_audit_20261105/。"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import cv2
import numpy as np
from app import omr, template as tmpl
from app.image_prep import ensure_paper_bright, fix_stripe_defects

OUT = os.path.join(ROOT, "output", "general_audit_20261105")
os.makedirs(OUT, exist_ok=True)
t = tmpl.load_template(os.path.join(ROOT, "templates", "通用课时练习卡.json"))
SCANS = ["学生卡实扫_1.png", "实卡扫描_1.png", "标准答案卡实扫.png"]


def prep(img):
    img = ensure_paper_bright(img)[0]
    img, n = fix_stripe_defects(img)
    hint = None
    if t.get("deskew_hint") and t.get("auto_align", True):
        _, hint = omr.deskew_rotate(img, estimate_only=True)
    if omr.DENOISE_SIGMA > 0:
        img = cv2.GaussianBlur(img, omr.DENOISE_KSIZE, omr.DENOISE_SIGMA)
    return img, hint


def overlay_and_zoom(name, aligned):
    H, W = aligned.shape[:2]
    vis = cv2.cvtColor(omr.to_gray(aligned), cv2.COLOR_GRAY2BGR)

    def draw(g, r_norm, color):
        ox, oy = g["origin_x"] * W, g["origin_y"] * H
        sx, sy = g["step_x"] * W, g["step_y"] * H
        r = r_norm * min(W, H)
        for i in range(g["rows"]):
            for j in range(g["cols"]):
                p = (int(round(ox + j * sx)), int(round(oy + i * sy)))
                cv2.circle(vis, p, int(round(r)), color, 2)
                cv2.drawMarker(vis, p, (0, 0, 255), cv2.MARKER_CROSS, 7, 1)

    draw(t["grids"]["student_no"], 0.00830, (0, 200, 0))
    for g in t["grids"]["choices"]:
        draw(g, 0.00664, (0, 200, 0))
    for g in t["sub_score_grids"].values():
        draw(g, 0.00719, (255, 120, 0))
    ok, buf = cv2.imencode(".png", cv2.resize(vis, (W // 3, H // 3)))
    buf.tofile(os.path.join(OUT, "%s_overlay.png" % name))
    zooms = {"no": (0.55, 0.09, 1.00, 0.30), "ch1": (0.05, 0.11, 0.30, 0.33),
             "bar1": (0.03, 0.34, 0.60, 0.40), "bar2": (0.03, 0.62, 0.60, 0.70)}
    for zname, (x1, y1, x2, y2) in zooms.items():
        c = vis[int(y1 * H):int(y2 * H), int(x1 * W):int(x2 * W)]
        s = min(1.6, 1800.0 / c.shape[1])
        c = cv2.resize(c, None, fx=s, fy=s, interpolation=cv2.INTER_CUBIC)
        ok, buf = cv2.imencode(".png", c)
        buf.tofile(os.path.join(OUT, "%s_%s.png" % (name, zname)))


for fn in SCANS:
    p = os.path.join(ROOT, "scans", fn)
    img = omr.load_image(p)
    name = os.path.splitext(fn)[0]
    print("=====", fn, img.shape)
    prepped, hint = prep(img)
    aligned, found, info = omr.align_card(prepped, return_info=True,
                                          angle_hint=hint)
    H, W = aligned.shape[:2]
    print("  align:", info, "frame aspect = %.4f (%dx%d)" % (H / W, W, H))
    overlay_and_zoom(name, aligned)
    res = omr.recognize_card(img, t)
    nch = len([q for q, a in res["choices"].items() if a])
    print("  识别: 考号=%r 客观作答=%d题 重涂=%d 主观=%s" % (
        res["student_no"], nch, len(res["choice_ambiguous"]),
        res["sub_scores"]))
    print("  flags:", res["flags"])

# 红印幽灵探针：标准答案卡每题只涂 1 个选项 → 空选项格 plenty
print("\n== 红印幽灵探针（标准答案卡空格） ==")
img = omr.load_image(os.path.join(ROOT, "scans", "标准答案卡实扫.png"))
prepped, hint = prep(img)
aligned, found, info = omr.align_card(prepped, return_info=True,
                                      angle_hint=hint)
H, W = aligned.shape[:2]
gray = omr.to_gray(aligned)
r_ch = 0.00664 * min(W, H)
r_bar = 0.00719 * min(W, H)
empty_ch, empty_bar = [], []
for g in t["grids"]["choices"]:
    marked = {}
    for i in range(g["rows"]):
        pass
for qi, g in enumerate(t["grids"]["choices"]):
    for i in range(g["rows"]):
        for j in range(g["cols"]):
            cx = g["origin_x"] * W + j * g["step_x"] * W
            cy = g["origin_y"] * H + i * g["step_y"] * H
            v170 = omr._bubble_ratio(gray, cx, cy, r_ch, cap=170)
            v230 = omr._bubble_ratio(gray, cx, cy, r_ch, cap=230)
            if v170 < 0.15:   # 未涂格
                empty_ch.append((v170, v230))
for sid, g in t["sub_score_grids"].items():
    for j in range(g["cols"]):
        cx = g["origin_x"] * W + j * g["step_x"] * W
        cy = g["origin_y"] * H
        v170 = omr._bubble_ratio(gray, cx, cy, r_bar, cap=170)
        v230 = omr._bubble_ratio(gray, cx, cy, r_bar, cap=230)
        if v170 < 0.15:
            empty_bar.append((v170, v230))
print("空选择格 %d 个: cap170 中位 %.3f | cap230 中位 %.3f max %.3f" % (
    len(empty_ch), float(np.median([a for a, _ in empty_ch])),
    float(np.median([b for _, b in empty_ch])),
    max(b for _, b in empty_ch)))
print("空分数条格 %d 个: cap170 中位 %.3f | cap230 中位 %.3f max %.3f" % (
    len(empty_bar), float(np.median([a for a, _ in empty_bar])),
    float(np.median([b for _, b in empty_bar])),
    max(b for _, b in empty_bar)))
