# -*- coding: utf-8 -*-
"""诊断 2026-10-28 物理批（20261028_154303）识别偏移：
考号 044→155（逐位+1）、主观2空涂出分（尾号2035=24、2013=21）。
量化：图像宽高比 / 对齐方式 / 套准位移 / 网格采样矩阵 / 偏移扫描。
"""
import json
import io
import sys
import os

import numpy as np

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import cv2  # noqa: E402
from app import omr  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
tpl = json.load(open(os.path.join(
    ROOT, "dist", "流星阅卷", "data", "templates", "通用课时练习卡.json"),
    encoding="utf-8"))
BASE = os.path.join(ROOT, "dist", "流星阅卷", "data", "scans", "物理",
                    "20261028_154303")


def rd(p):
    return cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_COLOR)


def ratio(gray, cx, cy, r, cap=210.0):
    return omr._bubble_ratio(gray, int(cx), int(cy), r, cap=cap)


def grid_matrix(gray, g, dx_px=0.0, dy_px=0.0, cap=210.0):
    """返回 rows×cols 的采样比例矩阵（按模板网格 + 像素偏移）。"""
    H, W = gray.shape
    ox, oy = g["origin_x"] * W + dx_px, g["origin_y"] * H + dy_px
    sx, sy = g["step_x"] * W, g["step_y"] * H
    r = g["radius"] * min(W, H)
    rows, cols = g["rows"], g["cols"]
    m = np.zeros((rows, cols))
    for i in range(rows):
        for j in range(cols):
            if g.get("value_axis") == "rows":     # 行=值，列=位（考号）
                cx, cy = ox + j * sx, oy + i * sy
            else:                                  # 列=值（分数条）
                cx, cy = ox + j * sx, oy + i * sy
            m[i, j] = ratio(gray, cx, cy, r, cap)
    return m


for name, why in (("page_060", "考号044→155?"), ("page_064", "2035主观2=24"),
                  ("page_080", "2013主观2=21"), ("page_044", "对照(无异常)")):
    img = rd(os.path.join(BASE, name + ".jpg"))
    h, w = img.shape[:2]
    aligned, found, info = omr.align_card(img, return_info=True)
    ha, wa = aligned.shape[:2]
    gray = omr.to_gray(aligned)
    reg = omr._register_by_print(gray, tpl)
    print(f"\n===== {name}（{why}）=====")
    print(f"原图 {w}x{h} 比 {h/w:.3f} | 对齐 {wa}x{ha} 比 {ha/wa:.3f} "
          f"| 外框={found} method={info['method']} angle={info['angle']:.2f}° "
          f"| reg={None if reg is None else (round(reg[0],1), round(reg[1],1))}")

    # 考号网格：模板位置（0 偏移）采样矩阵，看暗格在哪
    sn = tpl["grids"]["student_no"]
    if reg is not None:
        t2 = omr._shift_template_grids(tpl, reg[0] / wa, reg[1] / ha)
        sn = t2["grids"]["student_no"]
    m = grid_matrix(gray, sn)
    print("考号采样矩阵（行0-9=数字0-9，列=位1-9，值≥0.45 标*）：")
    for i in range(10):
        row = "".join("*" if v >= 0.45 else ("o" if v >= 0.28 else ".")
                      for v in m[i])
        print(f"  {i}: {row}")

    # 主观2 分数条采样：找暗格
    for sid in ("主观1", "主观2"):
        g = tpl["sub_score_grids"][sid]
        if reg is not None:
            g = omr._shift_template_grids(tpl, reg[0] / wa, reg[1] / ha)[
                "sub_score_grids"][sid]
        m2 = grid_matrix(gray, g)[0]
        labs = g["value_labels"]
        dark = [(labs[j], round(float(m2[j]), 2)) for j in range(len(labs))
                if m2[j] >= 0.28]
        print(f"{sid} 暗格(≥0.28): {dark}")

    # 偏移扫描：主观2 条在什么偏移下出现"恰好一列暗"或全空
    g2 = tpl["sub_score_grids"]["主观2"]
    best = None
    for dy in np.arange(-2.0, 2.01, 0.5):
        rowr = []
        for dx in np.arange(-2.0, 2.01, 0.5):
            mm = grid_matrix(gray, g2, dx * g2["step_x"] * wa,
                             dy * g2["step_y"] * ha if g2["step_y"] else
                             dy * 0.01 * ha)[0]
            n = int((mm >= 0.45).sum())
            rowr.append(n)
        print(f"  主观2 dy={dy:+.1f}行 各dx下暗格数: {rowr}")
EOF
    # dy 扫描对分数条无行距概念，用 1% 高度步进
