# -*- coding: utf-8 -*-
"""真条纹批（20261014_131156，每页约28条固定暗/亮带）清除演示：
逐页跑 fix_stripe_defects，量化清除前后纸面区残余偏离，导出前后对比图。"""
import os
import sys
import io
import glob

import numpy as np

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import cv2
from app.image_prep import fix_stripe_defects

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BATCH = os.path.join(ROOT, "build-F-GAME", "_data_backup", "scans",
                     "20261014_131156")
OUT = os.path.join(ROOT, "output")


def paper_dev_profile(g):
    """返回 (prof, base, dev)，仅纸面列（base>170）的 |dev| 汇总。"""
    H, W = g.shape
    prof = np.percentile(g[::4], 85, axis=0).astype(np.float32)
    u8 = np.clip(prof, 0, 255).astype(np.uint8)
    base = cv2.medianBlur(u8.reshape(1, -1), 97).ravel().astype(np.float32)
    dev = base - prof
    on = base > 170
    return prof, base, dev, on


def summary(g):
    _, _, dev, on = paper_dev_profile(g)
    dv = np.abs(dev[on])
    return float(dv.max()), float(np.mean(dv >= 10)), float(dv.mean())


pages = sorted(glob.glob(os.path.join(BATCH, "page_*.jpg")))
print("页 | 前:maxdev/超10列/均值 -> 后:maxdev/超10列/均值 | 校正列数")
best = None
for p in pages:
    img = cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        continue
    g0 = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    fixed, n = fix_stripe_defects(img)
    g1 = cv2.cvtColor(fixed, cv2.COLOR_BGR2GRAY)
    a0, b0, c0 = summary(g0)
    a1, b1, c1 = summary(g1)
    name = os.path.basename(p)
    print(f"{name}: {a0:.0f}/{b0:.3f}/{c0:.1f} -> {a1:.0f}/{b1:.3f}/{c1:.1f}"
          f" | {n}列")
    score = (c0 - c1) / max(c0, 0.001)     # 均值降幅
    if n > 100 and (best is None or score > best[0]):
        best = (score, name, img, fixed, n)

if best:
    score, name, img, fixed, n = best
    for tag, im in (("清除前", img), ("清除后", fixed)):
        out = os.path.join(ROOT, "Desktop_demo_" + tag + ".jpg")
        cv2.imencode(".jpg", im, [cv2.IMWRITE_JPEG_QUALITY, 92])[1].tofile(out)
    print(f"\n演示页: {name}（校正{n}列，纸面偏离均值降幅 {score*100:.0f}%）")
