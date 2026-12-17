# -*- coding: utf-8 -*-
"""测量物理卡的印刷配准位移，并用位移后的网格采样，解释多涂判定。"""
import json
import os
import sys

import cv2
import numpy as np

ROOT = "C:/liuxing-yuejuan"
sys.path.insert(0, ROOT)
from app import omr  # noqa: E402
from app.image_prep import looks_color, dropout_red  # noqa: E402

DATA = os.path.join(ROOT, "dist", "流星阅卷", "data")
tpl = json.load(open(os.path.join(DATA, "templates", "物理课时练习卡.json"), encoding="utf-8"))
settings = json.load(open(os.path.join(DATA, "subjects", "物理", "settings.json"), encoding="utf-8"))

orig_reg = omr._register_by_print
state = {"reg": None}

def wrapped(gray, template):
    r = orig_reg(gray, template)
    state["reg"] = r
    print("  _register_by_print ->", r)
    return r

omr._register_by_print = wrapped

for name in ("page_007.jpg",):
    print("\n===", name, "===")
    path = os.path.join(DATA, "scans", "物理", "20261120_082653", name)
    img = omr.load_image(path)
    drop = looks_color(img)
    if drop:
        img = dropout_red(img)
    state["reg"] = None
    res = omr.recognize_card(img, tpl, page_name=name, read_subjective=False,
                             dropout=drop, segments=settings["objective_segments"],
                             faint_fallback=True, sub_ids=set(), stripes_fix=True,
                             return_aligned=True)
    gray = res["_aligned_gray"]
    reg = state["reg"]
    print("  amb:", {k: v for k, v in sorted(res["choice_ambiguous"].items())})
    if not reg:
        print("  no reg; skip shifted sampling")
        continue
    H, W = gray.shape
    dx, dy = reg[0] / W, reg[1] / H
    for gi, g0 in enumerate(tpl["grids"]["choices"]):
        g = dict(g0)
        g["origin_x"] += dx
        g["origin_y"] += dy
        out, _ = omr.read_options_grid(gray, g, cap=210.0 if drop else 170.0,
                                       faint_fallback=True)
        for i, r in enumerate(out):
            q = gi * g["rows"] + i + 1
            if 8 <= q <= 11:
                print("  Q%-2d %s | filled=%s best=%s" % (
                    q, " ".join("%.3f" % v for v in r["ratios"]),
                    r["filled"], r["best"]))
    # 画一张带采样圈的调试图（Q8-Q11 所在的两个网格块）
    dbg = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
    for gi, g0 in enumerate(tpl["grids"]["choices"][1:3], start=1):
        g = dict(g0)
        g["origin_x"] += dx
        g["origin_y"] += dy
        ox, oy = g["origin_x"] * W, g["origin_y"] * H
        sx, sy = g["step_x"] * W, g["step_y"] * H
        rr = g.get("radius", 0.01) * min(W, H)
        for i in range(g["rows"]):
            q = gi * g["rows"] + i + 1
            if not (8 <= q <= 11):
                continue
            for j in range(g["cols"]):
                cv2.circle(dbg, (int(ox + j * sx), int(oy + i * sy)),
                           int(rr), (0, 0, 255) if gi == 1 else (255, 0, 0), 2)
            cv2.putText(dbg, "Q%d" % q, (int(ox - 60), int(oy + i * sy)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2)
    outp = "C:/liuxing-yuejuan/output/dbg_" + name.replace(".jpg", ".png")
    cv2.imencode(".png", dbg[300:1050, 500:1550])[1].tofile(outp)
    print("  debug image:", outp)
