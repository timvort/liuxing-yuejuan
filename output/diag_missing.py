# -*- coding: utf-8 -*-
"""抽查 Q1 判空的卡：是真没涂，还是识别漏读。"""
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
    return r

omr._register_by_print = wrapped

for name in ("page_004.jpg", "page_008.jpg", "page_014.jpg"):
    print("\n===", name, "===")
    path = os.path.join(DATA, "scans", "物理", "20261120_082653", name)
    img = omr.load_image(path)
    drop = looks_color(img)
    if drop:
        img = dropout_red(img)
    res = omr.recognize_card(img, tpl, page_name=name, read_subjective=False,
                             dropout=drop, segments=settings["objective_segments"],
                             faint_fallback=True, sub_ids=set(), stripes_fix=True,
                             return_aligned=True)
    gray = res["_aligned_gray"]
    reg = state["reg"]
    print("  saved Q1:", res["choices"].get(1), "amb:", res["choice_ambiguous"].get(1),
          "low:", res.get("low_confidence"), "reg:", reg)
    if not reg:
        continue
    H, W = gray.shape
    for tag, g0 in (("nominal", tpl["grids"]["choices"][0]),):
        for label, dx, dy in (("nominal", 0, 0), ("shifted", reg[0], reg[1])):
            g = dict(g0)
            g["origin_x"] += dx / W
            g["origin_y"] += dy / H
            out, _ = omr.read_options_grid(gray, g, cap=210.0 if drop else 170.0,
                                           faint_fallback=True)
            r1 = out[0]
            print("  %-8s Q1 %s filled=%s best=%s" % (
                label, " ".join("%.3f" % v for v in r1["ratios"]),
                r1["filled"], r1["best"]))
    # 导出 q1 区域原图（标称圈 + 平移圈）
    vis = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
    g0 = tpl["grids"]["choices"][0]
    ox, oy = g0["origin_x"] * W, g0["origin_y"] * H
    sx, sy = g0["step_x"] * W, g0["step_y"] * H
    rr = g0["radius"] * min(W, H)
    for j in range(g0["cols"]):
        cv2.circle(vis, (int(ox + j * sx), int(oy)), int(rr), (0, 0, 255), 2)
        cv2.circle(vis, (int(ox + j * sx + reg[0]), int(oy + reg[1])),
                   int(rr), (255, 0, 0), 2)
    outp = "C:/liuxing-yuejuan/output/dbg_q1_" + name.replace(".jpg", ".png")
    cv2.imencode(".png", vis[int(oy - 60):int(oy + 60), int(ox - 40):int(ox + 4 * sx + 60)])[1].tofile(outp)
    print("  debug:", outp)
