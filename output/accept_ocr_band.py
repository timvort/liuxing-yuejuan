# -*- coding: utf-8 -*-
"""验收：填空主观1 整行识别（用户方案：横切成上下两块，每块 5 题一把
识别，按印刷题号切分）vs 按格切（旧）——同 18 卡，自动给分代理口径。

用法：venv-TIM-WORK/Scripts/python.exe output/accept_ocr_band.py
"""
import os
import sys
import json
import time

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

FILL = os.path.join(ROOT, "output", "pilot_fill")
gt = json.load(open(os.path.join(FILL, "gt_manual.json"), encoding="utf-8"))
cell_rec = json.load(open(os.path.join(FILL, "accept_engine_word.json"),
                          encoding="utf-8"))

# 每题主答词（多数学生所写＝presumed 标答；写别的=本来就该判错）
ANS = {56: "placing", 57: "was recognized", 58: "which", 59: "to create",
       60: "as", 61: "a", 62: "techniques", 63: "and", 64: "significant",
       65: "ambitious"}

from ocr_engine import OcrEngine, normalize_word  # noqa: E402


def imread_cn(path):
    return cv2.imdecode(np.fromfile(path, dtype=np.uint8),
                        cv2.IMREAD_COLOR)


def norm(t):
    return normalize_word(t)


eng = OcrEngine(dataset_dir=os.path.join(FILL, "_accept_ds"))
CARDS = sorted({k.rsplit("-", 1)[0] for k in gt})
t0 = time.time()
band_res, strip_res = {}, {}
for card in CARDS:
    band = imread_cn(os.path.join(FILL, "bands", f"{card}.jpg"))
    H = band.shape[0]
    # (a) 整带一把过（内部行聚类分上下两行）
    for q, t in eng.band_answers(band, 56, 65).items():
        band_res[f"{card}-{q}"] = t
    # (b) 用户方案：横切两块（中缝留 6% 重叠防切笔画）
    top = band[:int(H * 0.53)]
    bot = band[int(H * 0.47):]
    for q, t in eng.band_answers(top, 56, 60).items():
        strip_res[f"{card}-{q}"] = t
    for q, t in eng.band_answers(bot, 61, 65).items():
        strip_res[f"{card}-{q}"] = t
dt = time.time() - t0


def score(res):
    total, per_q = 0, {q: [0, 0] for q in ANS}
    for k in gt:
        q = int(k.split("-")[1])
        per_q[q][1] += 1
        total += 1
        if norm(res.get(k, "")) == norm(ANS[q]):
            per_q[q][0] += 1
    hits = sum(v[0] for v in per_q.values())
    return hits, total, per_q


cell_per_q = {q: [0, 0] for q in ANS}
for k in gt:
    q = int(k.split("-")[1])
    cell_per_q[q][1] += 1
    if norm(cell_rec.get(k, "")) == norm(ANS[q]):
        cell_per_q[q][0] += 1
cell_hit = sum(v[0] for v in cell_per_q.values())

hb, nb, pqb = score(band_res)
hs, ns, pqs = score(strip_res)
print("自动给分代理（识别结果=主答词），18 卡 × 10 空 = 180：")
print(f"  按格切（旧）       : {cell_hit}/180 = {cell_hit/180:.1%}")
print(f"  整带一把过         : {hb}/180 = {hb/180:.1%}")
print(f"  横切两块（用户方案）: {hs}/180 = {hs/180:.1%}   "
      f"识别耗时 {dt:.1f}s（{dt/36:.2f}s/卡·两块）")
print()
print("题   主答词            按格  整带  两块")
for q in sorted(ANS):
    print(f"{q}   {ANS[q]:<16} {cell_per_q[q][0]:>3}   {pqb[q][0]:>3}   "
          f"{pqs[q][0]:>3}")
print()
print("两块切法样例（前 3 卡）:")
for card in CARDS[:3]:
    row = {q: strip_res.get(f"{card}-{q}", "") for q in range(56, 66)}
    print(" ", card, row)
