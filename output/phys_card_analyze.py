# -*- coding: utf-8 -*-
"""物理卡标定分析：align_card 对齐 → auto_detect_grids 检测 →
与通用课时练习卡模板网格逐块对比（归一化坐标差）。"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import cv2
import numpy as np
from app import omr, template as tmpl

CALIB = os.path.join(ROOT, "output", "phys_card_calib_20261104")
img = omr.load_image(os.path.join(CALIB, "card_001.png"))

aligned, found, info = omr.align_card(img, return_info=True)
print("align:", info)
H, W = aligned.shape[:2]
print("aligned size: %dx%d" % (W, H))
cv2.imwrite(os.path.join(CALIB, "aligned.png"), aligned)

gray = omr.to_gray(aligned)
grids = tmpl.auto_detect_grids(gray)
print("auto-detected %d grids:" % len(grids))
for i, g in enumerate(grids):
    n = tmpl.grid_to_normalized(g, W, H)
    print("  G%-2d %2dr x %dc  ox=%.4f oy=%.4f sx=%.5f sy=%.5f r=%.5f"
          % (i, n["rows"], n["cols"], n["origin_x"], n["origin_y"],
             n["step_x"], n["step_y"], n["radius"]))

# 通用模板对照
gen = tmpl.load_template(os.path.join(ROOT, "templates", "通用课时练习卡.json"))
print("\n通用模板 grids:")
print("  student_no: oy=%.4f ox=%.4f %dr x %dc sx=%.5f sy=%.5f r=%.5f"
      % (gen["grids"]["student_no"]["origin_y"], gen["grids"]["student_no"]["origin_x"],
         gen["grids"]["student_no"]["rows"], gen["grids"]["student_no"]["cols"],
         gen["grids"]["student_no"]["step_x"], gen["grids"]["student_no"]["step_y"],
         gen["grids"]["student_no"]["radius"]))
for j, g in enumerate(gen["grids"]["choices"]):
    print("  choices[%d] ox=%.4f oy=%.4f %dr x %dc sx=%.5f sy=%.5f r=%.5f"
          % (j, g["origin_x"], g["origin_y"], g["rows"], g["cols"],
             g["step_x"], g["step_y"], g["radius"]))
for sid, g in gen["sub_score_grids"].items():
    print("  %s ox=%.4f oy=%.4f %dc sx=%.5f r=%.5f"
          % (sid, g["origin_x"], g["origin_y"], g["cols"], g["step_x"], g["radius"]))
