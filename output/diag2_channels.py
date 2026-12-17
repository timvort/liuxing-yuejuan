# -*- coding: utf-8 -*-
"""诊断2：外框检测失败原因 + 红色退出色（R通道）对网格检测的影响"""
import sys
import numpy as np
import cv2

sys.path.insert(0, r"C:\Users\Tim\Desktop\脚本\本地阅卷")
from app import omr, template as tmpl

IMG = r"C:\Users\Tim\Desktop\通用答题卡.jpg"
OUT = r"C:\Users\Tim\Desktop\脚本\本地阅卷\output"

img = omr.load_image(IMG)
H, W = img.shape[:2]
gray = omr.to_gray(img)

# ---- 1. 为什么 _find_card_quad 失败 ----
print("=== 外框检测调试 ===")
scale = 1600.0 / max(H, W)
work = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
h, w = work.shape
_, th_inv = cv2.threshold(work, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
cnts, _ = cv2.findContours(th_inv, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
cnts = sorted(cnts, key=cv2.contourArea, reverse=True)[:6]
for i, c in enumerate(cnts):
    area = cv2.contourArea(c)
    x, y, bw, bh = cv2.boundingRect(c)
    peri = cv2.arcLength(c, True)
    quad = cv2.approxPolyDP(c, 0.02 * peri, True)
    print(f"  轮廓{i}: area={area:.0f} ({area/(w*h)*100:.1f}%) bbox=({x},{y},{bw},{bh}) "
          f"bbox占比={bw*bh/(w*h)*100:.1f}% quad顶点={len(quad)}")
print("  （代码逻辑：bbox占比>=99.5% 且 quad=4 才整图通过；>=98% 直接跳过；"
      "<98% 且 quad=4 进候选，再要求框外前景<1.2%）")

# ---- 2. R 通道（红色退出）重新检测 ----
def run_detect(g, tag):
    bubbles = omr.find_bubbles(g)
    kept = tmpl._filter_bubbles_by_radius(bubbles)
    grids = tmpl.auto_detect_grids(g)
    print(f"\n=== {tag} ===")
    print(f"气泡: {len(bubbles)} -> 过滤后 {len(kept)}")
    for i, gg in enumerate(grids):
        ox, oy = gg["origin"]; sx, sy = gg["step"]
        print(f"  G{i}: {gg['rows']}行x{gg['cols']}列 origin=({ox:.0f},{oy:.0f}) "
              f"step=({sx:.1f},{sy:.1f})")
    vis = cv2.cvtColor(g, cv2.COLOR_GRAY2BGR)
    for b in kept:
        cv2.circle(vis, (int(b[0]), int(b[1])), 3, (0, 0, 255), -1)
    for i, gg in enumerate(grids):
        ox, oy = gg["origin"]; sx, sy = gg["step"]
        x0 = int(ox - sx * 0.5); y0 = int(oy - sy * 0.5)
        x1 = int(ox + (gg["cols"] - 1) * sx + sx * 0.5)
        y1 = int(oy + (gg["rows"] - 1) * sy + sy * 0.5)
        cv2.rectangle(vis, (x0, y0), (x1, y1), (0, 255, 0), 2)
        cv2.putText(vis, f"G{i}:{gg['rows']}x{gg['cols']}", (x0, max(12, y0 - 6)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 0, 0), 2)
    omr.save_image(f"{OUT}/diag2_{tag}.png", vis)
    return kept, grids

run_detect(gray, "gray原样")

# R 通道：红色印刷反射红光 → R 通道里红色印刷接近白色（退出色效果）
r_chan = img[:, :, 2]
print(f"\nR通道灰度: red印像素中位={np.median(r_chan[(img[:,:,2].astype(int)-img[:,:,0].astype(int)>40)])}")
run_detect(r_chan, "R通道")

# G 通道对照（红色印刷在 G 通道最黑）
g_chan = img[:, :, 1]
run_detect(g_chan, "G通道对照")
