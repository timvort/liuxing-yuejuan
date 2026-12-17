# -*- coding: utf-8 -*-
"""放大渲染问题区域：画标称格心（绿）与 reg 平移后格心（红）+ 原图墨迹。"""
import sys, os, json
sys.path.insert(0, r"C:\Users\Tim\脚本\本地阅卷")
import numpy as np
import cv2
from app import omr

BASE = r"C:\Users\Tim\脚本\本地阅卷\dist\流星阅卷\data"
TPL_PATH = os.path.join(BASE, "templates", "通用课时练习卡.json")
BATCH = os.path.join(BASE, "scans", "物理", "20261030_084737")
OUT = r"C:\Users\Tim\脚本\本地阅卷\output\diag_phys1030"
template = json.load(open(TPL_PATH, encoding="utf-8"))

CASES = [
    ("page_005.jpg", "card4", (7.5, -10.3), (0, 4), (150, 500)),   # y rows0-4, x范围
    ("page_081.jpg", "card80", (3.0, -5.6), (0, 2), (150, 500)),
]
for f, tag, (dx, dy), (r0, r1), (x0, x1) in CASES:
    img = omr.load_image(os.path.join(BATCH, f))
    from app.image_prep import ensure_paper_bright, fix_stripe_defects
    img, _ = ensure_paper_bright(img); img, _ = fix_stripe_defects(img)
    aligned, _, _ = omr.align_card(img, return_info=True)
    H, W = aligned.shape[:2]
    g = omr._sort_blocks_yx(template["grids"]["choices"])[0]
    ox, oy = g["origin_x"] * W, g["origin_y"] * H
    sx, sy = g["step_x"] * W, g["step_y"] * H
    r = g["radius"] * min(W, H)
    canvas = cv2.cvtColor(aligned, cv2.COLOR_GRAY2BGR) if aligned.ndim == 2 else aligned.copy()
    for i in range(r0, r1):
        for j in range(4):
            nx, ny = ox + j * sx, oy + i * sy
            cv2.circle(canvas, (int(nx), int(ny)), int(r), (0, 180, 0), 1)       # 绿=标称
            cv2.circle(canvas, (int(nx + dx), int(ny + dy)), int(r), (0, 0, 255), 1)  # 红=reg平移后
    y0px = int(oy + r0 * sy - 3 * r); y1px = int(oy + (r1 - 1) * sy + 3 * r)
    crop = canvas[y0px:y1px, x0:x1]
    crop = cv2.resize(crop, (crop.shape[1] * 3, crop.shape[0] * 3),
                      interpolation=cv2.INTER_NEAREST)
    cv2.imencode(".png", crop)[1].tofile(os.path.join(OUT, f"zoom_{tag}.png"))
    print("saved", f"zoom_{tag}.png", "绿=标称 红=reg平移后")
