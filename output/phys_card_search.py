# -*- coding: utf-8 -*-
"""采样几何参数搜索：半径×偏移 网格下量
A) 空白格幽灵比例（cap 230 淡印救援口径）——要低
B) 合成涂点比例（实笔 fill 170/230 双口径）——要高
对 choices 与 bars 分别搜。"""
import os
import sys

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import omr, template as tmpl

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CALIB = os.path.join(ROOT, "output", "phys_card_calib_20261104")
img = cv2.imdecode(np.fromfile(os.path.join(CALIB, "card_001.png"),
                               dtype=np.uint8), cv2.IMREAD_COLOR)
gray = omr.to_gray(img)
H, W = gray.shape
t = tmpl.load_template(os.path.join(ROOT, "templates", "物理课时练习卡.json"))

rng = np.random.RandomState(3)


def blank_ratio(cx, cy, r, cap):
    return omr._bubble_ratio(gray, cx, cy, r, cap=cap)


def filled_ratio(gray_work, cx, cy, r, cap, rng):
    """在灰度图上画实笔涂块（椭圆 rx=11,ry=7 + 抖动±2px）后测比例。
    画在灰度拷贝上（值 ~55）。"""
    g2 = gray_work.copy()
    cv2.ellipse(g2, (int(round(cx + rng.randint(-2, 3))),
                     int(round(cy + rng.randint(-2, 3)))),
                (11, 7), 0, 0, 360, 55, -1)
    return omr._bubble_ratio(g2, cx, cy, r, cap=cap)


print("== choices：搜索 r × (dx,dy) ==")
cells = []
for g in t["grids"]["choices"]:
    for i in range(5):
        for j in range(4):
            cells.append((g["origin_x"] * W + j * g["step_x"] * W,
                          g["origin_y"] * H + i * g["step_y"] * H))
for r_norm in (0.0030, 0.0035, 0.0040, 0.0045, 0.0050, 0.0055):
    r = r_norm * min(H, W)
    for dx in (-6, -4, -2, 0):
        for dy in (-3, 0, 3):
            ghosts230 = [blank_ratio(cx + dx, cy + dy, r, 230) for cx, cy in cells]
            fills = [filled_ratio(gray, cx + dx, cy + dy, r, 170, rng)
                     for cx, cy in cells[:40]]
            gmax = max(ghosts230)
            gsecond = sorted(ghosts230)[-8]
            fmin = min(fills)
            print("r=%.4f(%4.1fpx) dx=%+d dy=%+d | 幽灵230: max=%.2f p90=%.2f | "
                  "实涂170: min=%.2f %s"
                  % (r_norm, r, dx, dy, gmax, gsecond, fmin,
                     "OK" if gmax < 0.24 and fmin > 0.45 else ""))

print()
print("== bars：搜索 dx（dy=0, r=0.0055 与小半径） ==")
barcells = []
g1 = t["sub_score_grids"]["主观1"]
for j in range(26):
    barcells.append((g1["origin_x"] * W + j * g1["step_x"] * W,
                     g1["origin_y"] * H))
g2 = t["sub_score_grids"]["主观2"]
for j in range(26):
    barcells.append((g2["origin_x"] * W + j * g2["step_x"] * W,
                     g2["origin_y"] * H))
for r_norm in (0.0040, 0.0055):
    r = r_norm * min(H, W)
    for dx in (-22, -20, -18, -16, -14, 0, 14, 16, 18, 20, 22):
        ghosts = [blank_ratio(cx + dx, cy, r, 230) for cx, cy in barcells]
        fills = [filled_ratio(gray, cx + dx, cy, r, 170, rng)
                 for cx, cy in barcells[:30]]
        print("r=%.4f(%4.1fpx) dx=%+d | 幽灵230: max=%.2f p90=%.2f | "
              "实涂170: min=%.2f %s"
              % (r_norm, r, dx, max(ghosts), sorted(ghosts)[int(len(ghosts)*0.9)],
                 min(fills), "OK" if max(ghosts) < 0.24 and min(fills) > 0.45 else ""))
