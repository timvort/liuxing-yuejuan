# -*- coding: utf-8 -*-
"""old-pc 存档批逐页普查：按 fix_stripe_defects 完整判据（窄带+纸面+边距守卫）
找出"单一干净竖条纹"的页。"""
import os
import sys
import io
import glob

import numpy as np

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import cv2
from app.image_prep import fix_stripe_defects


def analyze(img, min_dev=10.0, max_band=48):
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    H, W = g.shape
    prof = np.percentile(g[::4], 85, axis=0).astype(np.float32)
    u8 = np.clip(prof, 0, 255).astype(np.uint8)
    base = cv2.medianBlur(u8.reshape(1, -1), 97).ravel().astype(np.float32)
    dev = base - prof
    on = base > 170
    xs = np.where(on & (np.abs(dev) >= min_dev))[0]
    if not len(xs):
        return []
    runs, s, p0 = [], xs[0], xs[0]
    for x in xs[1:]:
        if x != p0 + 1:
            runs.append((s, p0 + 1))
            s = x
        p0 = x
    runs.append((s, p0 + 1))
    my = max(4, int(H * 0.06))
    mt_all = np.percentile(g[:my:2], 85, axis=0).astype(np.float32)
    mb_all = np.percentile(g[H - my::2], 85, axis=0).astype(np.float32)
    out = []
    for x0, x1 in runs:
        if x1 - x0 > max_band:
            out.append((x0, x1, float(dev[x0:x1].mean()), "过宽"))
            continue
        lo, hi = max(0, x0 - 68), min(W, x1 + 68)
        ev = []
        if x0 - lo >= 8:
            ev.append(float(np.median(mt_all[lo:x0])))
        if hi - x1 >= 8:
            ev.append(float(np.median(mt_all[x1:hi])))
        ref_t = min(ev) if ev else None
        ev = []
        if x0 - lo >= 8:
            ev.append(float(np.median(mb_all[lo:x0])))
        if hi - x1 >= 8:
            ev.append(float(np.median(mb_all[x1:hi])))
        ref_b = min(ev) if ev else None
        mt = float(np.median(mt_all[x0:x1]))
        mb = float(np.median(mb_all[x0:x1]))
        sig = 1 if dev[x0:x1].mean() > 0 else -1
        hit = ((ref_t is not None and abs(ref_t - mt) >= 5
                and np.sign(ref_t - mt) == sig)
               or (ref_b is not None and abs(ref_b - mb) >= 5
                   and np.sign(ref_b - mb) == sig))
        out.append((x0, x1, float(dev[x0:x1].mean()),
                    f"边距{'✓' if hit else '✗'}(上{'' if ref_t is None else round(ref_t - mt)},"
                    f"下{'' if ref_b is None else round(ref_b - mb)})"))
    return out


batches = ("20261014_125924", "20261014_131156", "20261014_224620",
           "20261014_225358", "20261014_224755", "20261014_232133")
ROOT = os.path.join("build-old-pc", "_data_backup", "scans")
for b in batches:
    print(f"== {b} ==")
    for p in sorted(glob.glob(os.path.join(ROOT, b, "page_*.jpg"))):
        img = cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            continue
        runs = analyze(img)
        good = [r for r in runs if r[3] != "过宽" and "✓" in r[3]
                and abs(r[2]) >= 15]
        if good:
            name = os.path.basename(p)
            desc = "; ".join(f"x{r[0]}-{r[1]} 宽{r[1]-r[0]}px dev{r[2]:+.0f} {r[3]}"
                             for r in good)
            print(f"  {name}: {desc}")
