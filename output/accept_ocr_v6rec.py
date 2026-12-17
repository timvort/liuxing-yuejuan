# -*- coding: utf-8 -*-
"""验收：ocr_engine.OcrEngine.word() 真实路径跑 180 格（18 卡 × Q56-65），
对照人工真值出精确匹配率。用法：venv-TIM-WORK/Scripts/python.exe
output/accept_ocr_v6rec.py"""
import os
import sys
import json
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

FILL = os.path.join(ROOT, "output", "pilot_fill")
gt = json.load(open(os.path.join(FILL, "gt_manual.json"), encoding="utf-8"))

from ocr_engine import OcrEngine, normalize_word  # noqa: E402

eng = OcrEngine(dataset_dir=os.path.join(FILL, "_accept_ds"))
t0 = time.time()
out = {}
for key, g in gt.items():
    card, q = key.rsplit("-", 1)
    path = os.path.join(FILL, "cells", card, f"{q}.png")
    out[key] = eng.word(path)
dt = time.time() - t0

ok = cov = 0
miss = []
for key, g in gt.items():
    if g == "??":
        continue
    rec = normalize_word(out[key])
    g_n = normalize_word(g)
    if rec:
        cov += 1
    if rec == g_n:
        ok += 1
    else:
        miss.append((key, g, out[key]))
with open(os.path.join(FILL, "accept_engine_word.json"), "w",
          encoding="utf-8") as f:
    json.dump(out, f, ensure_ascii=False, indent=1)
n_gt = sum(1 for v in gt.values() if v != "??")
print(f"word() 真实路径 180 格：精确 {ok}/{n_gt} = {ok/n_gt:.1%}  "
      f"非空 {cov}/180  总耗时 {dt:.1f}s ({dt/180:.2f}s/格)")
for row in miss[:12]:
    print("  miss", row)
