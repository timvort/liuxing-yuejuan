# -*- coding: utf-8 -*-
"""物理卡网格拟合 v6：扫描线凹点检测（标尺目检校正后的坐标）。
垂直/水平交叉扫描 → 等距游程拟合 → origin/step。"""
import os
import sys
import itertools

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CALIB = os.path.join(ROOT, "output", "phys_card_calib_20261104")
img = cv2.imdecode(np.fromfile(os.path.join(CALIB, "card_001.png"),
                               dtype=np.uint8), cv2.IMREAD_COLOR)
H, W = img.shape[:2]
gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)


def sharp_dips(line, dip_depth=16, max_width=9):
    """局部背景 = 沿线形态学闭运算（15px 宽窗），凹点=低于背景-dip_depth
    且 ≤max_width 内恢复到背景-6。对底色阴影带/发灰区鲁棒。"""
    l2 = line.reshape(1, -1)
    k = np.ones((1, 15), np.uint8)
    bg = cv2.morphologyEx(l2, cv2.MORPH_CLOSE, k).ravel().astype(np.float32)
    lo = bg - dip_depth
    below = line < lo
    dips = []
    i, n = 0, len(line)
    while i < n:
        if below[i]:
            j = i
            while j < n and below[j]:
                j += 1
            if j - i <= max_width:
                rec = line[j:j + 6]
                thr_rec = bg[min(j, n - 1):min(j + 6, n)]
                if len(rec) == 0 or (thr_rec.max() if len(thr_rec) else 0) > (bg[min(j, n - 1)] - 6):
                    seg = line[i:j]
                    w = bg[i:j] - seg
                    c = float((np.arange(i, j) * w).sum() / max(w.sum(), 1e-6))
                    dips.append(c)
            i = j
        else:
            i += 1
    return dips, bg


def cluster_boxes(dips, pitch_px):
    if not dips:
        return []
    groups = [[dips[0]]]
    for d in dips[1:]:
        if d - groups[-1][-1] < pitch_px * 0.55:
            groups[-1].append(d)
        else:
            groups.append([d])
    return [(g[0] + g[-1]) / 2.0 for g in groups
            if 0.30 * pitch_px <= g[-1] - g[0] <= 1.15 * pitch_px]


def scan_v(xn, y1n, y2n, pitch_px):
    xi = int(round(xn * W))
    y1, y2 = int(y1n * H), int(y2n * H)
    line = gray[y1:y2, max(0, xi - 1):xi + 2].min(axis=1).astype(np.float32)
    dips, _ = sharp_dips(line)
    return [c + y1 for c in cluster_boxes(dips, pitch_px)]


def scan_h(yn, x1n, x2n, pitch_px):
    yi = int(round(yn * H))
    x1, x2 = int(x1n * W), int(x2n * W)
    line = gray[max(0, yi - 1):yi + 2, x1:x2].min(axis=0).astype(np.float32)
    dips, _ = sharp_dips(line)
    return [c + x1 for c in cluster_boxes(dips, pitch_px)]


def fit_centers(centers, n, pitch_px, label):
    arr = np.array(sorted(centers))
    if len(arr) < n:
        print("  %-22s 仅 %d/%d 框: %s" % (label, len(arr), n,
                                          [round(c, 1) for c in arr]))
        return None
    best = None
    for combo in itertools.combinations(range(len(arr)), n):
        v = arr[list(combo)]
        p = (v[-1] - v[0]) / (n - 1)
        if not (0.75 * pitch_px <= p <= 1.3 * pitch_px):
            continue
        resid = np.abs(v - (v[0] + np.arange(n) * p)).max()
        if resid <= 2.5 and (best is None or resid < best[0]):
            best = (resid, float(v[0]), float(p))
    if best is None:
        print("  %-22s 无等距游程: %s" % (label, [round(c, 1) for c in arr]))
        return None
    resid, c0, p = best
    return {"c0": c0, "pitch": p, "resid": resid, "label": label}


# 先验（标尺目检）
NO_OX, NO_OY, NO_SX, NO_SY = 0.6117, 0.1301, 0.03898, 0.013506
CH_OX = [0.1140, 0.2912, 0.4716]          # 3 列组 A 位置
CH_OY = [0.1337, 0.2008]                  # 2 行块首行
CH_SX, CH_SY = 0.02887, 0.01252
BAR_SX = 0.03429

results = {}

print("== 考号 ==")
col_fits, row_fits = [], []
for j in (1, 4, 7):
    cs = scan_v(NO_OX + j * NO_SX, 0.105, 0.275, NO_SY * H)
    f = fit_centers(cs, 10, NO_SY * H, "no_v_col%d" % j)
    if f:
        col_fits.append(f)
for i in (0, 4, 9):
    cs = scan_h(NO_OY + i * NO_SY, 0.575, 0.975, NO_SX * W)
    f = fit_centers(cs, 9, NO_SX * W, "no_h_row%d" % i)
    if f:
        row_fits.append(f)
if col_fits and row_fits:
    oy = float(np.median([f["c0"] for f in col_fits]))
    sy = float(np.median([f["pitch"] for f in col_fits]))
    ox = float(np.median([f["c0"] for f in row_fits]))
    sx = float(np.median([f["pitch"] for f in row_fits]))
    results["student_no"] = dict(origin_x=ox / W, origin_y=oy / H,
                                 step_x=sx / W, step_y=sy / H,
                                 rows=10, cols=9)
    print("  student_no: ox=%.4f oy=%.4f sx=%.5f sy=%.5f (v残差 %s h残差 %s)"
          % (ox / W, oy / H, sx / W, sy / H,
             [round(f["resid"], 1) for f in col_fits],
             [round(f["resid"], 1) for f in row_fits]))

print("== 选择题 6 块 ==")
for bi, boy in enumerate(CH_OY):
    for ci, cox in enumerate(CH_OX):
        name = "choice_r%dc%d" % (bi + 1, ci + 1)
        v_fits, h_fits = [], []
        for jj in (1, 2):   # B/C 列垂直扫
            cs = scan_v(cox + jj * CH_SX, boy - 0.015, boy + 5 * CH_SY + 0.015,
                        CH_SY * H)
            f = fit_centers(cs, 5, CH_SY * H, "%s_v%d" % (name, jj))
            if f:
                v_fits.append(f)
        for ii in (1, 2, 3):  # 行 2/3/4 水平扫（避开首末行边框）
            cs = scan_h(boy + ii * CH_SY, cox - 0.012, cox + 4 * CH_SX + 0.012,
                        CH_SX * W)
            f = fit_centers(cs, 4, CH_SX * W, "%s_h%d" % (name, ii))
            if f:
                h_fits.append(f)
        if v_fits and h_fits:
            oy = float(np.median([f["c0"] for f in v_fits]))
            sy = float(np.median([f["pitch"] for f in v_fits]))
            ox = float(np.median([f["c0"] for f in h_fits]))
            sx = float(np.median([f["pitch"] for f in h_fits]))
            results[name] = dict(origin_x=ox / W, origin_y=oy / H,
                                 step_x=sx / W, step_y=sy / H, rows=5, cols=4)
            print("  %s: ox=%.4f oy=%.4f sx=%.5f sy=%.5f (残差 v%s h%s)"
                  % (name, ox / W, oy / H, sx / W, sy / H,
                     [round(f["resid"], 1) for f in v_fits],
                     [round(f["resid"], 1) for f in h_fits]))

print("== 分数条 ==")
for name, byn in (("bar1", 0.2965), ("bar2", 0.6205)):
    cs = scan_h(byn, 0.05, 0.97, BAR_SX * W)
    f = fit_centers(cs, 26, BAR_SX * W, name + "_h")
    if f:
        v_fits = []
        for jfrac, tag in ((f["c0"] / W, "c0"), ((f["c0"] + 25 * f["pitch"]) / W, "c25")):
            vcs = scan_v(jfrac, byn - 0.02, byn + 0.02, 20)
            if vcs:
                v_fits.append(vcs[0])
        results[name] = dict(origin_x=f["c0"] / W,
                             origin_y=(float(np.median(v_fits)) / H) if v_fits else byn,
                             step_x=f["pitch"] / W, step_y=0.0, rows=1, cols=26)
        print("  %s: ox=%.4f oy=%.4f sx=%.5f (残差 %.1f, v=%s)"
              % (name, f["c0"] / W, results[name]["origin_y"],
                 f["pitch"] / W, f["resid"],
                 [round(v, 1) for v in v_fits]))

import json
with open(os.path.join(CALIB, "fit_grids.json"), "w", encoding="utf-8") as fh:
    json.dump(results, fh, ensure_ascii=False, indent=1)

vis = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
for name, g in results.items():
    r_norm = 0.00830 if name == "student_no" else (
        0.00719 if name.startswith("bar") else 0.00664)
    ox, oy = g["origin_x"] * W, g["origin_y"] * H
    sx, sy = g["step_x"] * W, g["step_y"] * H
    r = r_norm * min(W, H)
    for i in range(g["rows"]):
        for j in range(g["cols"]):
            cv2.circle(vis, (int(round(ox + j * sx)), int(round(oy + i * sy))),
                       int(round(r)), (0, 180, 0), 2)
okf, buf = cv2.imencode(".png", vis)
buf.tofile(os.path.join(CALIB, "fit_overlay.png"))
print("saved %d grids, overlay -> fit_overlay.png" % len(results))
