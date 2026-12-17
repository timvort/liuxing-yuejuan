# -*- coding: utf-8 -*-
"""标尺目检：关键区域裁出 + 画归一化坐标标尺，直接读框位置。"""
import os
import sys

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CALIB = os.path.join(ROOT, "output", "phys_card_calib_20261104")
img = cv2.imdecode(np.fromfile(os.path.join(CALIB, "card_001.png"),
                               dtype=np.uint8), cv2.IMREAD_COLOR)
H, W = img.shape[:2]


def ruler_crop(name, x1n, y1n, x2n, y2n, scale=3.0, axis="x"):
    x1, y1, x2, y2 = int(x1n * W), int(y1n * H), int(x2n * W), int(y2n * H)
    crop = img[y1:y2, x1:x2]
    ch, cw = crop.shape[:2]
    # 标尺：每 0.01 一根小刻度，每 0.05 一根大刻度+标签（沿 axis）
    if axis == "x":
        bar = np.full((46, cw, 3), 255, np.uint8)
        for k in range(int(x1n * 100), int(x2n * 100) + 1):
            xn = k / 100.0
            px = int((xn - x1n) * W)
            if 0 <= px < cw:
                major = k % 5 == 0
                cv2.line(bar, (px, 46 - (14 if major else 7)), (px, 46),
                         (0, 0, 255 if major else 160), 1)
                if major:
                    cv2.putText(bar, "%.2f" % xn, (px - 22, 12),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.36, (0, 0, 255), 1)
        crop = np.vstack([crop, bar])
    else:
        bar = np.full((ch, 64, 3), 255, np.uint8)
        for k in range(int(y1n * 100), int(y2n * 100) + 1):
            yn = k / 100.0
            py = int((yn - y1n) * H)
            if 0 <= py < ch:
                major = k % 5 == 0
                cv2.line(bar, (64 - (14 if major else 7), py), (64, py),
                         (0, 0, 255 if major else 160), 1)
                if major:
                    cv2.putText(bar, "%.2f" % yn, (2, py + 4),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.36, (0, 0, 255), 1)
        crop = np.hstack([bar, crop])
    ok, buf = cv2.imencode(".png", cv2.resize(
        crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC))
    buf.tofile(os.path.join(CALIB, name + ".png"))
    print(name, "saved")


# 选择题块1/块2 行中线水平条（读 A-D 列位置）
ruler_crop("ruler_r1", 0.05, 0.130, 0.24, 0.142, axis="x")
ruler_crop("ruler_r2", 0.05, 0.198, 0.24, 0.210, axis="x")
# 考号一行（读 9 列位置）
ruler_crop("ruler_no_row", 0.58, 0.150, 0.97, 0.162, axis="x")
# 考号一列（读 10 行位置）
ruler_crop("ruler_no_col", 0.735, 0.10, 0.755, 0.27, scale=2.2, axis="y")
# bar1 / bar2 条中线
ruler_crop("ruler_bar1", 0.05, 0.288, 0.35, 0.306, axis="x")
ruler_crop("ruler_bar2", 0.05, 0.612, 0.35, 0.630, axis="x")
