# -*- coding: utf-8 -*-
"""量涂点真实位置 vs 模板标称位置 vs reg 平移：
对问题卡的选择块，找每个涂点团的质心，与标称格心比较。"""
import sys, os, json
sys.path.insert(0, r"C:\Users\Tim\脚本\本地阅卷")
import numpy as np
import cv2
from app import omr

BASE = r"C:\Users\Tim\脚本\本地阅卷\dist\流星阅卷\data"
TPL_PATH = os.path.join(BASE, "templates", "通用课时练习卡.json")
BATCH = os.path.join(BASE, "scans", "物理", "20261030_084737")
template = json.load(open(TPL_PATH, encoding="utf-8"))

CASES = [
    ("page_005.jpg", "card4", (7.5, -10.3), [(1, 0), (3, 2), (5, 1)]),   # (row, col) 块内
    ("page_081.jpg", "card80", (3.0, -5.6), [(1, 0), (0, 0), (4, 1)]),
    ("page_001.jpg", "good", (8.5, 2.8), [(0, 0), (2, 3), (4, 1)]),
]

for f, tag, reg, cells in CASES:
    img = omr.load_image(os.path.join(BATCH, f))
    from app.image_prep import ensure_paper_bright, fix_stripe_defects
    img, _ = ensure_paper_bright(img); img, _ = fix_stripe_defects(img)
    aligned, _, _ = omr.align_card(img, return_info=True)
    gray = omr.to_gray(aligned)
    H, W = gray.shape
    g = omr._sort_blocks_yx(template["grids"]["choices"])[0]  # 顶部块
    ox, oy = g["origin_x"] * W, g["origin_y"] * H
    sx, sy = g["step_x"] * W, g["step_y"] * H
    r = g["radius"] * min(W, H)
    print("=" * 72)
    print(f, tag, "reg_shift=", reg, " r=%.1f" % r)
    for (row, col) in cells:
        nx, ny = ox + col * sx, oy + row * sy          # 标称格心
        x0, x1 = int(nx - 3 * r), int(nx + 3 * r)
        y0, y1 = int(ny - 2.2 * r), int(ny + 2.2 * r)
        roi = gray[max(0, y0):y1, max(0, x0):x1]
        _, b = cv2.threshold(roi, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
        b = cv2.morphologyEx(b, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        cnts, _ = cv2.findContours(b, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if not cnts:
            print("  (row%d,col%d) 标称(%.0f,%.0f) 附近无墨团" % (row, col, nx, ny))
            continue
        c = max(cnts, key=cv2.contourArea)
        M = cv2.moments(c)
        if M["m00"] < 30:
            print("  (row%d,col%d) 标称(%.0f,%.0f) 墨团过小 area=%.0f" % (row, col, nx, ny, M["m00"]))
            continue
        cx = M["m10"] / M["m00"] + x0
        cy = M["m01"] / M["m00"] + y0
        # 墨团外接矩形（判断涂块大小）
        bx, by, bw, bh = cv2.boundingRect(c)
        print("  (row%d,col%d) 标称=(%6.1f,%6.1f) 墨质心=(%6.1f,%6.1f) 偏差=(%+5.1f,%+5.1f) 涂块 %dx%d"
              % (row, col, nx, ny, cx, cy, cx - nx, cy - ny, bw, bh))
