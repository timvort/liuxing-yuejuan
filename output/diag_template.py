# -*- coding: utf-8 -*-
"""诊断：在空白答题卡上跑 calib_gui.load_image 的同款流程，看模板建立卡在哪。"""
import sys
import numpy as np
import cv2

sys.path.insert(0, r"C:\Users\Tim\Desktop\脚本\本地阅卷")
from app import omr, template as tmpl

IMG = r"C:\Users\Tim\Desktop\通用答题卡.jpg"
OUT = r"C:\Users\Tim\Desktop\脚本\本地阅卷\output"

img = omr.load_image(IMG)
H, W = img.shape[:2]
print(f"原图尺寸: {W}x{H}")

# ---- 1. 外框检测/对齐 ----
aligned, found, info = omr.align_card(img, return_info=True)
print(f"align_card: found={found}, method={info['method']}, angle={info['angle']}")
omr.save_image(OUT + "/diag_aligned.png", aligned)

gray = omr.to_gray(aligned)

# ---- 2. 气泡检测明细 ----
bubbles = omr.find_bubbles(gray)
print(f"\nfind_bubbles: {len(bubbles)} 个气泡")
radii = sorted(b[2] for b in bubbles)
if radii:
    r_arr = np.array(radii)
    print(f"  半径: min={r_arr.min():.1f} p25={np.percentile(r_arr,25):.1f} "
          f"中位={np.median(r_arr):.1f} p75={np.percentile(r_arr,75):.1f} max={r_arr.max():.1f}")

kept = tmpl._filter_bubbles_by_radius(bubbles)
print(f"  半径过滤后保留: {len(kept)}")
ys = np.array([b[1] for b in kept]); xs = np.array([b[0] for b in kept])
print(f"  x 范围 [{xs.min():.0f},{xs.max():.0f}]  y 范围 [{ys.min():.0f},{ys.max():.0f}]")

# y 分布直方图（每 100px 桶），看气泡在版面上的分布
hist, edges = np.histogram(ys, bins=max(1, H // 100))
print("  y 分布(每100px):", " ".join(f"{int(e)}:{n}" for e, n in zip(edges[:-1], hist) if n))

# ---- 3. 网格聚类 ----
grids = tmpl.auto_detect_grids(gray)
print(f"\nauto_detect_grids: {len(grids)} 个网格")
for i, g in enumerate(grids):
    ox, oy = g["origin"]; sx, sy = g["step"]
    print(f"  G{i}: {g['rows']}行x{g['cols']}列 origin=({ox:.0f},{oy:.0f}) "
          f"step=({sx:.1f},{sy:.1f}) r={g['radius']:.1f} points={len(g['points'])}")

# ---- 4. 可视化：气泡点 + 网格框 ----
vis = aligned.copy()
for b in kept:
    cv2.circle(vis, (int(b[0]), int(b[1])), 3, (0, 0, 255), -1)
for i, g in enumerate(grids):
    ox, oy = g["origin"]; sx, sy = g["step"]
    x0 = int(ox - sx * 0.5); y0 = int(oy - sy * 0.5)
    x1 = int(ox + (g["cols"] - 1) * sx + sx * 0.5)
    y1 = int(oy + (g["rows"] - 1) * sy + sy * 0.5)
    cv2.rectangle(vis, (x0, y0), (x1, y1), (0, 255, 0), 2)
    cv2.putText(vis, f"G{i}:{g['rows']}x{g['cols']}", (x0, max(12, y0 - 6)),
                cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 0, 0), 2)
omr.save_image(OUT + "/diag_bubbles_grids.png", vis)

# ---- 5. 红色通道检查：这张卡红/粉印刷是否会被灰度扫描保留 ----
bgr = aligned
red_diff = (bgr[:, :, 2].astype(int) - bgr[:, :, 0].astype(int))  # R-B
pink_mask = (red_diff > 40).astype(np.uint8) * 255
print(f"\n偏红像素占比: {pink_mask.mean() / 255 * 100:.2f}%（>0 说明卡上有红色印刷，灰度扫描会留下中灰色痕迹）")
omr.save_image(OUT + "/diag_pink_mask.png", pink_mask)

# 灰度图上红色印刷的灰度值分布
gvals = gray[pink_mask > 0]
if gvals.size:
    print(f"  红色印刷在灰度图的值: 中位={np.median(gvals):.0f} "
          f"p25={np.percentile(gvals,25):.0f} p75={np.percentile(gvals,75):.0f}")

# ---- 6. 二值化全景（看 OTSU 之后前景长什么样）----
_, th = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
print(f"\nOTSU 阈值={cv2.threshold(gray,0,255,cv2.THRESH_BINARY_INV+cv2.THRESH_OTSU)[0]}，前景占比 {th.mean()/255*100:.1f}%")
omr.save_image(OUT + "/diag_otsu.png", th)
print("\n诊断图已保存到 output/diag_*.png")
