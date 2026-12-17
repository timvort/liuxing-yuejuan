# -*- coding: utf-8 -*-
"""全盘存档批条纹普查：找真正带竖条纹的历史扫描批。"""
import os
import sys
import io
import glob

import numpy as np

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import cv2


def stripe_metric(img):
    """最大窄带 dev（与 fix_stripe_defects 同款检测）"""
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    H, W = g.shape
    if W < 400 or H < 400:
        return 0.0, 0
    prof = np.percentile(g[::4], 85, axis=0).astype(np.float32)
    u8 = np.clip(prof, 0, 255).astype(np.uint8)
    base = cv2.medianBlur(u8.reshape(1, -1), 97).ravel().astype(np.float32)
    dev = base - prof
    on = base > 170
    m = on & (np.abs(dev) >= 10)
    if not m.any():
        return 0.0, 0
    best, cur = 0, 0
    for v in m:
        cur = cur + 1 if v else 0
        best = max(best, cur)
    return float(np.abs(dev[m]).max()), best


batches = set()
for pat in ("build-F-GAME/_data_backup/scans/*",
            "build-TIM-WORK/_data_backup/scans/*",
            "dist-data-backup-*/scans/*"):
    for d in glob.glob(pat):
        if os.path.isdir(d):
            batches.add(os.path.normpath(d))

rows = []
for b in sorted(batches):
    pages = sorted(glob.glob(os.path.join(b, "page_*.jpg")))
    if not pages:
        continue
    worst_dev, worst_w, worst_pg = 0.0, 0, None
    for p in pages[::3]:
        img = cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            continue
        dv, w = stripe_metric(img)
        if dv > worst_dev:
            worst_dev, worst_w, worst_pg = dv, w, os.path.basename(p)
    rows.append((worst_dev, worst_w, b, len(pages), worst_pg))

rows.sort(reverse=True)
print("各批最大窄带条纹强度（dev, 宽px, 批, 页数, 最脏页）:")
for dv, w, b, n, pg in rows[:15]:
    mark = "  <-- 真条纹" if dv >= 15 and 1 <= w <= 60 else ""
    print(f"  dev={dv:5.1f} 宽={w:3d}px {b} ({n}页) {pg}{mark}")
