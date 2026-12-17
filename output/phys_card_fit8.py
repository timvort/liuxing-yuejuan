# -*- coding: utf-8 -*-
"""物理卡网格拟合 v8：边沿对扫描线法。
每格沿列中心做垂直扫（框上下边）、沿行中心做水平扫（框左右边），
局部背景归一后取锐利凹点 → 框簇 → 等距游程拟合 → 多扫描线中位数。
输入先验用 v7 已锁定块 + 播种值。"""
import os
import itertools

import cv2
import numpy as np

CALIB = r"C:\Users\Tim\脚本\本地阅卷\output\phys_card_calib_20261104"
img = cv2.imdecode(np.fromfile(os.path.join(CALIB, "card_001.png"),
                               dtype=np.uint8), cv2.IMREAD_COLOR)
H, W = img.shape[:2]
gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

# 先验（px）：v7 锁定 + 播种修正
PRIOR = {
    "student_no": dict(ox=0.6110 * W, oy=0.1293 * H, sx=0.03918 * W,
                       sy=0.01332 * H, rows=10, cols=9),
    "bar1": dict(ox=0.0753 * W, oy=0.2960 * H, sx=0.03427 * W, sy=0.0,
                 rows=1, cols=26),
    "bar2": dict(ox=0.0761 * W, oy=0.6200 * H, sx=0.03429 * W, sy=0.0,
                 rows=1, cols=26),
    "choice_r1c1": dict(ox=0.1140 * W, oy=0.1311 * H, sx=0.02887 * W,
                        sy=32.0, rows=5, cols=4),
    "choice_r1c2": dict(ox=0.2928 * W, oy=0.1311 * H, sx=0.02887 * W,
                        sy=32.0, rows=5, cols=4),
    "choice_r1c3": dict(ox=0.4716 * W, oy=0.1311 * H, sx=0.02887 * W,
                        sy=32.0, rows=5, cols=4),
    "choice_r2c1": dict(ox=0.1117 * W, oy=0.2037 * H, sx=0.02867 * W,
                        sy=32.0, rows=5, cols=4),
    "choice_r2c2": dict(ox=0.2928 * W, oy=0.2037 * H, sx=0.02887 * W,
                        sy=32.0, rows=5, cols=4),
    "choice_r2c3": dict(ox=0.4716 * W, oy=0.2037 * H, sx=0.02887 * W,
                        sy=32.0, rows=5, cols=4),
}


def get_line(x, y1, y2, axis):
    """5px 宽最小值扫描线。axis='v': 垂直线; 'h': 水平线。"""
    if axis == "v":
        return gray[y1:y2, max(0, x - 2):x + 3].min(axis=1).astype(np.float32)
    return gray[max(0, y - 2):y + 3, x1:x2].min(axis=0).astype(np.float32)


def box_centers(line, pitch_px):
    """局部背景归一 → 凹点 → 框簇中心。"""
    bg = cv2.morphologyEx(line.reshape(1, -1), cv2.MORPH_CLOSE,
                          np.ones((1, 15), np.uint8)).ravel().astype(np.float32)
    below = line < bg - 14
    dips = []
    i, n = 0, len(line)
    while i < n:
        if below[i]:
            j = i
            while j < n and below[j]:
                j += 1
            if j - i <= 10:
                nxt = line[j:min(j + 6, n)]
                if len(nxt) == 0 or nxt.max() > bg[min(j, n - 1)] - 6:
                    w = bg[i:j] - line[i:j]
                    dips.append(float((np.arange(i, j) * w).sum() /
                                      max(w.sum(), 1e-6)))
            i = j
        else:
            i += 1
    # 聚簇成框：首尾=外边沿
    if not dips:
        return []
    groups = [[dips[0]]]
    for d in dips[1:]:
        if d - groups[-1][-1] < pitch_px * 0.5:
            groups[-1].append(d)
        else:
            groups.append([d])
    return [(g[0] + g[-1]) / 2.0 for g in groups
            if 0.35 * pitch_px <= g[-1] - g[0] <= 1.05 * pitch_px]


def equal_run(centers, n, pitch, tol=2.0):
    arr = np.array(sorted(centers))
    if len(arr) < n:
        return None
    best = None
    for combo in itertools.combinations(range(len(arr)), n):
        v = arr[list(combo)]
        p = (v[-1] - v[0]) / (n - 1)
        if not (0.7 * pitch <= p <= 1.35 * pitch):
            continue
        resid = np.abs(v - (v[0] + np.arange(n) * p)).max()
        if resid <= tol and (best is None or resid < best[0]):
            best = (resid, float(v[0]), float(p))
    return best


results = {}
report = {}
for name, pr in PRIOR.items():
    sxp, syp = pr["sx"], pr["sy"]
    # --- 垂直扫：过每列中心 → 行 (c0, pitch) ---
    vf = []
    for j in range(pr["cols"]):
        x = int(round(pr["ox"] + j * sxp))
        y1 = int(pr["oy"] - (2.2 * (syp if syp else 24)))
        y2 = int(pr["oy"] + (pr["rows"] - 1) * (syp if syp else 24) + 2.2 * (syp if syp else 24))
        if y1 < 0 or y2 > H:
            continue
        line = gray[y1:y2, max(0, x - 2):x + 3].min(axis=1).astype(np.float32)
        cs = box_centers(line, syp if syp else 24)
        r = equal_run(cs, pr["rows"], syp if syp else sxp)
        if r:
            vf.append(r)
    # --- 水平扫：过每行中心 → 列 (c0, pitch) ---
    hf = []
    for i in range(pr["rows"]):
        y = int(round(pr["oy"] + i * syp))
        x1 = int(pr["ox"] - 1.6 * sxp)
        x2 = int(pr["ox"] + (pr["cols"] - 1) * sxp + 1.6 * sxp)
        if x1 < 0 or x2 > W:
            continue
        line = gray[max(0, y - 2):y + 3, x1:x2].min(axis=0).astype(np.float32)
        cs = box_centers(line, sxp)
        r = equal_run(cs, pr["cols"], sxp)
        if r:
            hf.append(r)
    if not vf or not hf:
        print("%-12s FAIL v扫%d h扫%d" % (name, len(vf), len(hf)))
        continue
    oy = float(np.median([r[1] for r in vf])) + y1_off if False else None
    # vf/hf 的 c0 是相对扫描窗起点的，换算回绝对坐标
    oy_abs, sy_fit = [], []
    for j in range(pr["cols"]):
        pass
    # 重算（带窗口偏移）
    vf2, hf2 = [], []
    for j in range(pr["cols"]):
        x = int(round(pr["ox"] + j * sxp))
        y1 = int(max(0, pr["oy"] - 2.2 * (syp if syp else 24)))
        y2 = int(min(H, pr["oy"] + (pr["rows"] - 1) * (syp if syp else 24) + 2.2 * (syp if syp else 24)))
        line = gray[y1:y2, max(0, x - 2):x + 3].min(axis=1).astype(np.float32)
        r = equal_run(box_centers(line, syp if syp else 24), pr["rows"],
                      syp if syp else sxp)
        if r:
            vf2.append((y1 + r[1], r[2], r[0]))
    for i in range(pr["rows"]):
        y = int(round(pr["oy"] + i * syp))
        x1 = int(max(0, pr["ox"] - 1.6 * sxp))
        x2 = int(min(W, pr["ox"] + (pr["cols"] - 1) * sxp + 1.6 * sxp))
        line = gray[max(0, y - 2):y + 3, x1:x2].min(axis=0).astype(np.float32)
        r = equal_run(box_centers(line, sxp), pr["cols"], sxp)
        if r:
            hf2.append((x1 + r[1], r[2], r[0]))
    oy = float(np.median([v[0] for v in vf2]))
    sy = float(np.median([v[1] for v in vf2]))
    ox = float(np.median([h[0] for h in hf2]))
    sx = float(np.median([h[1] for h in hf2]))
    results[name] = dict(origin_x=ox / W, origin_y=oy / H,
                         step_x=sx / W, step_y=sy / H,
                         rows=pr["rows"], cols=pr["cols"])
    report[name] = (vf2, hf2)
    print("%-12s ox=%.4f oy=%.4f sx=%.5f sy=%.5f | v扫%s h扫%s"
          % (name, ox / W, oy / H, sx / W, sy / H,
             [f"Δ{v[0]-pr['oy']:.1f}/残{v[2]:.1f}" for v in vf2],
             [f"Δ{h[0]-pr['ox']:.1f}/残{h[2]:.1f}" for h in hf2]))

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
            p = (int(round(ox + j * sx)), int(round(oy + i * sy)))
            cv2.circle(vis, p, int(round(r)), (0, 180, 0), 2)
            cv2.drawMarker(vis, p, (0, 0, 255), cv2.MARKER_CROSS, 5, 1)
okf, buf = cv2.imencode(".png", vis)
buf.tofile(os.path.join(CALIB, "fit_overlay.png"))

zooms = {"fit_choices": (0.06, 0.095, 0.60, 0.245),
         "fit_no": (0.57, 0.10, 0.98, 0.27),
         "fit_bar1": (0.04, 0.27, 0.60, 0.32),
         "fit_bar2": (0.04, 0.60, 0.60, 0.65)}
for zname, (x1, y1, x2, y2) in zooms.items():
    c = vis[int(y1 * H):int(y2 * H), int(x1 * W):int(x2 * W)]
    s = min(2.0, 1800.0 / c.shape[1])
    c = cv2.resize(c, None, fx=s, fy=s, interpolation=cv2.INTER_CUBIC)
    okf, buf = cv2.imencode(".png", c)
    buf.tofile(os.path.join(CALIB, zname + ".png"))
print("saved %d grids" % len(results))
