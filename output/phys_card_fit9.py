# -*- coding: utf-8 -*-
"""物理卡网格拟合 v9（定稿）：水平扫包络（框左右边，与字形无关）测 ox/sx；
oy/sy 用 1px 剖面实测的框顶边锚点（块1顶326.9 块2顶520，pitch 32，中心=顶+15）。
考号/分数条用垂扫+平扫双边沿。输出 fit_grids.json + 叠图 + 目检放大图。"""
import os
import itertools

import cv2
import numpy as np

CALIB = r"C:\Users\Tim\脚本\本地阅卷\output\phys_card_calib_20261104"
img = cv2.imdecode(np.fromfile(os.path.join(CALIB, "card_001.png"),
                               dtype=np.uint8), cv2.IMREAD_COLOR)
H, W = img.shape[:2]
gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)


def line_h(y, x1, x2):
    return gray[max(0, int(y) - 2):int(y) + 3, int(x1):int(x2)].min(axis=0).astype(np.float32)


def line_v(x, y1, y2):
    return gray[int(y1):int(y2), max(0, int(x) - 2):int(x) + 3].min(axis=1).astype(np.float32)


def dips_local(line, depth=13):
    bg = cv2.morphologyEx(line.reshape(1, -1), cv2.MORPH_CLOSE,
                          np.ones((1, 15), np.uint8)).ravel().astype(np.float32)
    below = line < bg - depth
    out = []
    i, n = 0, len(line)
    while i < n:
        if below[i]:
            j = i
            while j < n and below[j]:
                j += 1
            if j - i <= 12:
                nxt = line[j:min(j + 6, n)]
                if len(nxt) == 0 or nxt.max() > bg[min(j, n - 1)] - 6:
                    w = bg[i:j] - line[i:j]
                    out.append(float((np.arange(i, j) * w).sum() /
                                     max(w.sum(), 1e-6)))
            i = j
        else:
            i += 1
    return out, bg


def comb_fit(dips, n, c0_seed, pitch_seed, hw_lo=12.0, hw_hi=21.0):
    """边沿梳拟合：框边沿=两条等差序列（c0±hw + k*pitch）。
    返回 (首列中心 c0, pitch, 平均偏差) 或 None。"""
    if len(dips) < n:
        return None
    d = np.array(sorted(dips))
    ks = np.arange(n)

    def score_at(hw, p, c0, hw_s, p_s, c0_s):
        edges = np.concatenate([c0 - hw + ks * p, c0 + hw + ks * p])
        dd = np.abs(np.subtract.outer(d, edges)).min(axis=1)
        return dd.mean() + 2.0 * float((dd > 6).sum()) / len(d), float(dd.mean())

    # 粗->细两级网格
    best = None
    for hw in np.arange(hw_lo, hw_hi + 0.01, 1.0):
        for p in np.arange(pitch_seed * 0.93, pitch_seed * 1.07, 0.1):
            for c0 in np.arange(c0_seed - 7.0, c0_seed + 7.01, 1.0):
                s, m = score_at(hw, p, c0, 0, 0, 0)
                if best is None or s < best[0]:
                    best = (s, hw, p, c0, m)
    _, bhw, bp, bc0, _ = best
    for hw in np.arange(bhw - 1.0, bhw + 1.01, 0.5):
        for p in np.arange(bp - 0.1, bp + 0.101, 0.02):
            for c0 in np.arange(bc0 - 1.0, bc0 + 1.01, 0.25):
                s, m = score_at(hw, p, c0, 0, 0, 0)
                if s < best[0]:
                    best = (s, hw, p, c0, m)
    if best[4] > 5.0:
        return None
    return best[3], best[2], best[4]


GRIDS = {}
# 选择题 2 块 × 3 列组：oy/sy 实测锚点，ox/sx 待平扫
CH_TOP = {1: 326.9, 2: 520.0}
SY_CH = 32.0
for b in (1, 2):
    oy = CH_TOP[b] + 15.0
    for c in range(3):
        GRIDS["choice_r%dc%d" % (b, c + 1)] = dict(
            ox=(0.1140 + c * 0.1788) * W, oy=oy, sx=0.02887 * W, sy=SY_CH,
            rows=5, cols=4)
# 考号（v7 双向锁定，此处平扫/垂扫复核）
GRIDS["student_no"] = dict(ox=0.6110 * W, oy=0.1293 * H, sx=0.03918 * W,
                           sy=0.01332 * H, rows=10, cols=9)
# 分数条
GRIDS["bar1"] = dict(ox=0.0753 * W, oy=0.2960 * H, sx=0.03427 * W, sy=0.0,
                     rows=1, cols=26)
GRIDS["bar2"] = dict(ox=0.0761 * W, oy=0.6200 * H, sx=0.03429 * W, sy=0.0,
                     rows=1, cols=26)

results = {}
for name, g in sorted(GRIDS.items()):
    syp = g["sy"] if g["sy"] else 20.0
    hfits, vfits = [], []
    for i in range(g["rows"]):
        y = g["oy"] + i * syp
        x1, x2 = g["ox"] - 1.7 * g["sx"], g["ox"] + (g["cols"] - 1) * g["sx"] + 1.7 * g["sx"]
        if x1 < 2 or x2 > W - 2:
            continue
        d, _ = dips_local(line_h(y, x1, x2))
        r = comb_fit(d, g["cols"], g["ox"] - x1, g["sx"])
        if r:
            hfits.append((x1 + r[0], r[1], r[2]))
    for j in range(g["cols"]):
        x = g["ox"] + j * g["sx"]
        y1, y2 = g["oy"] - 2.0 * syp, g["oy"] + (g["rows"] - 1) * syp + 2.0 * syp
        if y1 < 2 or y2 > H - 2:
            continue
        d, _ = dips_local(line_v(x, y1, y2))
        r = comb_fit(d, g["rows"], g["oy"] - y1, syp if g["sy"] else g["sx"])
        if r:
            vfits.append((y1 + r[0], r[1], r[2]))
    ox = float(np.median([h[0] for h in hfits])) if hfits else g["ox"]
    sx = float(np.median([h[1] for h in hfits])) if hfits else g["sx"]
    if vfits and g["sy"]:
        oy = float(np.median([v[0] for v in vfits]))
        sy = float(np.median([v[1] for v in vfits]))
    else:
        oy, sy = g["oy"], g["sy"]
    results[name] = dict(origin_x=ox / W, origin_y=oy / H,
                         step_x=sx / W, step_y=(sy / H if sy else 0.0),
                         rows=g["rows"], cols=g["cols"])
    print("%-12s ox=%.4f oy=%.4f sx=%.5f sy=%.5f | 平扫%d 垂扫%d %s"
          % (name, ox / W, oy / H, sx / W, (sy / H if sy else 0.0),
             len(hfits), len(vfits),
             "" if not hfits else "平扫残差%s" % [round(h[2], 1) for h in hfits]))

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
