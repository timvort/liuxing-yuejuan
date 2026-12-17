# -*- coding: utf-8 -*-
"""物理卡网格拟合 v7（最终）：锚点播种 + 逐格墨迹质心有界精修 +
成对步距中位数。输出 fit_grids.json + 叠图 + 分区放大目检图。"""
import os
import itertools

import cv2
import numpy as np

CALIB = r"C:\Users\Tim\脚本\本地阅卷\output\phys_card_calib_20261104"
img = cv2.imdecode(np.fromfile(os.path.join(CALIB, "card_001.png"),
                               dtype=np.uint8), cv2.IMREAD_COLOR)
H, W = img.shape[:2]
grayf = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)
blur = cv2.GaussianBlur(grayf, (0, 0), 8)
ink = np.clip(grayf - blur - 12, 0, None)

# 播种（实测锚点：块1首行框顶 326.8px、块2首行框顶 ~518px、中心≈顶+14px；
# 选择列组 A x≈0.114，组距 0.1788；分数条 v2 实测）
SX_CH, SY_CH = 0.02887 * W, 32.0
BLOCK_OY = [(326.8 + 14) / H, (518.0 + 14) / H]
CH_OX = [0.1140, 0.1140 + 0.1788, 0.1140 + 2 * 0.1788]
GRIDS = {
    "student_no": dict(ox=0.6117 * W, oy=0.1290 * H, sx=0.03898 * W,
                       sy=0.0135 * H, rows=10, cols=9),
    "bar1": dict(ox=0.0761 * W, oy=0.2965 * H, sx=0.03429 * W, sy=0.0,
                 rows=1, cols=26),
    "bar2": dict(ox=0.0761 * W, oy=0.6200 * H, sx=0.03429 * W, sy=0.0,
                 rows=1, cols=26),
}
for bi, boy in enumerate(BLOCK_OY):
    for ci, cox in enumerate(CH_OX):
        GRIDS["choice_r%dc%d" % (bi + 1, ci + 1)] = dict(
            ox=cox * W, oy=boy * H, sx=SX_CH, sy=SY_CH, rows=5, cols=4)


def refine(g, guard=0.32):
    """逐格质心精修（有界，掉外点），2 轮；步距=成对斜率中位数。"""
    for rnd in range(2):
        gd = guard if rnd == 0 else guard * 0.75
        lim_x, lim_y = gd * g["sx"], gd * (g["sy"] if g["sy"] else 18.0)
        cells = []
        for i in range(g["rows"]):
            for j in range(g["cols"]):
                cx = g["ox"] + j * g["sx"]
                cy = g["oy"] + i * g["sy"]
                hx = 0.42 * g["sx"]
                hy = 0.42 * (g["sy"] if g["sy"] else 18.0)
                a, b = int(cx - hx), int(cx + hx)
                c, d = int(cy - hy), int(cy + hy)
                if a < 0 or c < 0 or b > W or d > H:
                    continue
                patch = ink[c:d, a:b]
                ys, xs = np.nonzero(patch)
                if len(xs) < 8:
                    continue
                mx, my = a + xs.mean(), c + ys.mean()
                if abs(mx - cx) > lim_x or abs(my - cy) > lim_y:
                    continue
                cells.append((i, j, mx, my))
        if len(cells) < 0.6 * g["rows"] * g["cols"]:
            return False, len(cells)
        g["ox"] += float(np.median([mx - (g["ox"] + j * g["sx"])
                                    for _, j, mx, _ in cells]))
        g["oy"] += float(np.median([my - (g["oy"] + i * g["sy"])
                                    for i, _, _, my in cells]))
        slopes_x = [((mb - ma) / (jb - ja))
                    for (_, ja, ma, _), (_, jb, mb, _) in itertools.combinations(cells, 2)
                    if jb > ja]
        g["sx"] = float(np.median(slopes_x))
        if g["sy"]:
            slopes_y = [((mb - ma) / (ib - ia))
                        for ((ia, _, _, ma), (ib, _, _, mb)) in itertools.combinations(cells, 2)
                        if ib > ia]
            g["sy"] = float(np.median(slopes_y))
    return True, len(cells)


results = {}
for name, g0 in sorted(GRIDS.items()):
    g = dict(g0)
    ok, ncell = refine(g)
    if not ok:
        print("%-12s FAIL 有效格心不足 (%d)" % (name, ncell))
        continue
    results[name] = dict(origin_x=g["ox"] / W, origin_y=g["oy"] / H,
                         step_x=g["sx"] / W, step_y=g["sy"] / H,
                         rows=g["rows"], cols=g["cols"])
    print("%-12s ox=%.4f oy=%.4f sx=%.5f sy=%.5f (%d 格)"
          % (name, g["ox"] / W, g["oy"] / H, g["sx"] / W,
             (g["sy"] / H) if g["sy"] else 0.0, ncell))

import json
with open(os.path.join(CALIB, "fit_grids.json"), "w", encoding="utf-8") as fh:
    json.dump(results, fh, ensure_ascii=False, indent=1)

# 叠图（半径沿用通用模板制作口径：考号 0.00830 / 选择 0.00664 / 条 0.00719）
vis = cv2.cvtColor(grayf.astype(np.uint8), cv2.COLOR_GRAY2BGR)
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
print("saved %d grids; overlay+zooms written" % len(results))
