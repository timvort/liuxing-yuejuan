# -*- coding: utf-8 -*-
"""为「通用课时练习卡」构建模板 v2：红色掩码 + 行列投影法。"""
import sys
import numpy as np
import cv2

sys.path.insert(0, r"C:\Users\Tim\Desktop\脚本\本地阅卷")
from app import omr, template as tmpl

IMG = r"C:\Users\Tim\Desktop\通用答题卡.jpg"
OUT = r"C:\Users\Tim\Desktop\脚本\本地阅卷\output"

img = omr.load_image(IMG)
H, W = img.shape[:2]
R = img[:, :, 2].astype(int); G = img[:, :, 1].astype(int); B = img[:, :, 0].astype(int)
red = ((R - G > 25) & (R - B > 25)).astype(np.uint8)
print(f"红色掩码占比 {red.mean()*100:.2f}%")
omr.save_image(OUT + "/diag_red_mask.png", red * 255)


def peaks(proj, min_h_ratio=0.22, min_gap=3):
    """投影峰：平滑→阈值→连续段→段中心。返回 [(center, width), ...]"""
    p = proj.astype(float)
    k = 3
    ker = np.ones(k) / k
    p = np.convolve(p, ker, mode="same")
    th = p.max() * min_h_ratio
    above = p > th
    segs = []
    i = 0
    n = len(above)
    while i < n:
        if above[i]:
            j = i
            while j + 1 < n and above[j + 1]:
                j += 1
            seg_w = j - i + 1
            c = i + seg_w / 2.0
            segs.append([c, seg_w])
            i = j + 1
        else:
            i += 1
    # 近距合并
    merged = []
    for c, w in segs:
        if merged and c - merged[-1][0] < min_gap:
            c0, w0 = merged[-1]
            merged[-1] = [(c0 * w0 + c * w) / (w0 + w), max(w0, w)]
        else:
            merged.append([c, w])
    return merged


def split_by_gap(centers, ratio=1.6):
    """按间距突变切组。"""
    if len(centers) < 2:
        return [centers]
    d = np.diff([c for c, _ in centers])
    med = np.median(d)
    breaks = np.where(d > med * ratio)[0]
    groups = np.split(np.array(centers, dtype=object), breaks + 1)
    return [list(g) for g in groups]


# ---------------- 考号区 ----------------
reg = red[150:500, 730:W]
yproj, xproj = reg.sum(axis=1), reg.sum(axis=0)
yrows = peaks(yproj)
xcols = peaks(xproj)
print(f"\n考号区: {len(yrows)} 行带, {len(xcols)} 列带")
print("  行带:", [(round(c + 150), w) for c, w in yrows])
print("  列带:", [(round(c + 730), w) for c, w in xcols])

# ---------------- 选择题区 ----------------
reg = red[150:600, 60:730]
yproj = reg.sum(axis=1)
yrows = peaks(yproj)
print(f"\n选择题区: {len(yrows)} 行带")
print("  行带 y:", [round(c + 150) for c, w in yrows])
d = np.diff([c for c, _ in yrows])
print("  行距:", [round(x, 1) for x in d])

# 第一条带内列投影
y0 = yrows[0][0] + 150
band = red[int(y0 - 10):int(y0 + 10), 60:730]
xcols = peaks(band.sum(axis=0))
print("  带1列带 x:", [(round(c + 60), w) for c, w in xcols])

# ---------------- 分数条 ----------------
for tag, (ya, yb) in (("strip1", (600, 790)), ("strip2", (1060, 1290))):
    reg = red[ya:yb, 40:W - 40]
    yproj = reg.sum(axis=1)
    yr = peaks(yproj)
    print(f"\n{tag}: {len(yr)} 行带", [(round(c + ya), w) for c, w in yr])
    if yr:
        y0 = yr[0][0] + ya
        band = red[int(y0 - 11):int(y0 + 11), 40:W - 40]
        xcols = peaks(band.sum(axis=0), min_h_ratio=0.15)
        print(f"  {tag}列带 {len(xcols)} 个:", [round(c + 40) for c, w in xcols])
        dd = np.diff([c for c, _ in xcols])
        print("  列距:", [round(x, 1) for x in dd])

# ---------------- 黑色答题区外框定位（essay 区域边界用） ----------------
dark = (omr.to_gray(img) < 110).astype(np.uint8)
rowsum = dark.sum(axis=1)
cand = [y for y in range(H) if rowsum[y] > W * 0.55]
print("\n黑色横线(贯穿>55%宽):", cand[:10], "...", cand[-10:] if len(cand) > 10 else "")
colsum = dark.sum(axis=0)
candc = [x for x in range(W) if colsum[x] > H * 0.45]
print("黑色竖线(贯穿>45%高):", candc[:10], "...", candc[-10:] if len(candc) > 10 else "")
