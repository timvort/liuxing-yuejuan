# -*- coding: utf-8 -*-
"""诊断主观2/主观3分数条读不出的问题（2026-10-29 英语批 21 张实扫）。

用法：venv-TIM-WORK/Scripts/python.exe output/diag_sub23_v1278.py [考号 ...]
不带参数则跑全部 21 张，对每张打印主观2/3 的逐格涂黑比例与判定结果，
并把分数条区域裁大图存 output/diag_sub23/ 便于人眼对照。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import cv2
import numpy as np

import app.omr as omr

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BATCH = os.path.join(ROOT, "dist", "流星阅卷", "data", "scans",
                     "英语", "20261029_102756")
OUT = os.path.join(ROOT, "output", "diag_sub23")
os.makedirs(OUT, exist_ok=True)

tpl = json.load(open(os.path.join(ROOT, "templates", "英语答题卡.json"),
                     encoding="utf-8"))
res = json.load(open(os.path.join(ROOT, "dist", "流星阅卷", "data",
                                  "subjects", "英语", "results.json"),
                     encoding="utf-8"))["omr_results"]


def bar_strip(gray, g, pad=2.2):
    """按 grid_def 裁分数条附近区域（含上下文），供人眼对照。"""
    H, W = gray.shape
    ox, oy = g["origin_x"] * W, g["origin_y"] * H
    sx, sy = g["step_x"] * W, g.get("step_y", 0) * H
    r = g.get("radius", 0.01) * min(W, H)
    cols = int(g["cols"])
    x1 = int(max(0, ox - sx * 1.2))
    x2 = int(min(W, ox + sx * (cols - 1) + r * pad + sx * 1.2))
    y1 = int(max(0, oy - r * pad * 2.2))
    y2 = int(min(H, oy + r * pad * 2.2))
    return gray[y1:y2, x1:x2].copy()


def dump(sid_txt, card_no, front_path, back_path, only=None):
    sub_scores_cfg = tpl["sub_score_grids"]
    line = [f"--- {sid_txt} card{card_no} {os.path.basename(front_path)}"]
    for name in ("主观1", "主观2", "主观3"):
        if only and name not in only:
            continue
        g = sub_scores_cfg[name]
        page = g.get("page", "front")
        img = omr.load_image(front_path if page == "front" else back_path)
        if img is None:
            line.append(f"{name}: 无页面图")
            continue
        gray = omr.to_gray(img)
        # 与 recognize_card 相同的定位：直接用模板归一化坐标（诊断用，
        # 不做对位重测——先看坐标本身对不对）
        cols_res, _ = omr.read_digits_grid(gray, g)
        for c in cols_res:
            rat = c.get("ratios") or []
            top = sorted(range(len(rat)), key=lambda i: -rat[i])[:5]
            tops = " ".join(f"{(g['value_labels'][i] if i < len(g['value_labels']) else i)}"
                            f"={rat[i]:.2f}" for i in top if rat[i] > 0.05)
            line.append(f"{name}: value={c['value']} amb={c['ambiguous']} "
                        f"filled={c['filled']} | top格: {tops}")
        tag = {"主观1": "s1", "主观2": "s2", "主观3": "s3"}[name]
        fn = os.path.join(OUT, f"{sid_txt}_{tag}.png")
        ok, buf = cv2.imencode(".png", bar_strip(gray, g))
        if ok:
            open(fn, "wb").write(buf.tobytes())
        line.append(f"    条图: {fn}")
    print("\n".join(line), flush=True)


want = sys.argv[1:] or None
for idx, r in enumerate(res, 1):
    sid = r["student_no"]
    if want and sid not in want:
        continue
    fp = os.path.join(BATCH, f"page_{2*idx-1:03d}.jpg")
    bp = os.path.join(BATCH, f"page_{2*idx:03d}.jpg")
    dump(sid, idx, fp, bp if os.path.exists(bp) else None,
         only=("主观2", "主观3"))
