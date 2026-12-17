# -*- coding: utf-8 -*-
"""调试：主观分数条在对齐后图上的逐格 ratio。"""
import sys
import numpy as np
import cv2

sys.path.insert(0, r"C:\Users\Tim\Desktop\脚本\本地阅卷")
from app import omr, template as tmpl

IMG = r"C:\Users\Tim\Desktop\通用答题卡.jpg"
OUT = r"C:\Users\Tim\Desktop\脚本\本地阅卷\output"
TPL_JSON = r"C:\Users\Tim\Desktop\脚本\本地阅卷\templates\通用课时练习卡.json"

t = tmpl.load_template(TPL_JSON)
img = omr.load_image(IMG)
H, W = img.shape[:2]
scale = min(W, H)

TEST_STU = "123456789"
TEST_SUB = {"主观1": 12, "主观2": 25}

test = img.copy()
def fill(x, y, r):
    cv2.circle(test, (int(x), int(y)), int(r * 0.8), (55, 55, 55), -1)

g = t["grids"]["student_no"]
for col, ch in enumerate(TEST_STU):
    fill(g["origin_x"]*W + col*g["step_x"]*W,
         g["origin_y"]*H + int(ch)*g["step_y"]*H, g["radius"]*scale)
for sid, score in TEST_SUB.items():
    s = t["sub_score_grids"][sid]
    j = s["value_labels"].index(str(score))
    fill(s["origin_x"]*W + j*s["step_x"]*W, s["origin_y"]*H, s["radius"]*scale)

aligned, ok, info = omr.align_card(test, return_info=True)
print("align info:", info)
omr.save_image(OUT + "/dbg_aligned.png", aligned)
aH, aW = aligned.shape[:2]
print("aligned size:", aW, "x", aH)

gray = omr.to_gray(aligned) if hasattr(omr, "to_gray") else cv2.cvtColor(aligned, cv2.COLOR_BGR2GRAY)

for sid in ("主观1", "主观2"):
    s = t["sub_score_grids"][sid]
    ox, oy = s["origin_x"]*aW, s["origin_y"]*aH
    sx = s["step_x"]*aW
    r = s["radius"]*min(aW, aH)
    print(f"\n{sid}: origin=({ox:.1f},{oy:.1f}) step_x={sx:.2f} r={r:.2f}")
    ratios = [omr._bubble_ratio(gray, ox + j*sx, oy, r) for j in range(s["cols"])]
    tops = sorted(range(s["cols"]), key=lambda j: -ratios[j])[:5]
    print("  top5:", [(j, str(round(ratios[j], 3))) for j in tops])
    for j in (12, 25):
        print(f"  col {j}: ratio={ratios[j]:.3f}")
