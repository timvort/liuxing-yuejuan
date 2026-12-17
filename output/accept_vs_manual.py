# -*- coding: utf-8 -*-
"""对照验收：OCR 整行识别判分 vs 老师手涂的主观1分（20261029 英语批）。

标答没存档（老师手涂分条），用「多数学生所写 + 手涂分一致性」反推标答，
再逐生对比 OCR 分（1.5×判对题数）与手涂分。
用法：venv-TIM-WORK/Scripts/python.exe output/accept_vs_manual.py
"""
import os
import sys
import json

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

FILL = os.path.join(ROOT, "output", "pilot_fill")
from ocr_engine import OcrEngine, normalize_word  # noqa: E402

# ---- 1) 页→考号→手涂分 ----
res = json.load(open(os.path.join(
    ROOT, r"dist/流星阅卷/data/subjects/英语/results.json"),
    encoding="utf-8"))
cards = {}                       # page -> (考号, 手涂主观1)
for o in res["omr_results"]:
    img = (o.get("_img") or "").replace(chr(92), "/")
    if "20261029_102756" not in img:
        continue
    page = int(img.split("/")[-1].replace(".jpg", "").replace("page_", ""))
    cards[page] = (o["student_no"],
                   (o.get("sub_scores") or {}).get("主观1"))
print(f"本批映射 {len(cards)} 卡，有手涂分 "
      f"{sum(1 for _, s in cards.values() if s is not None)} 卡")

# ---- 2) 整行识别（几何切分：模板列跨度 spans） ----
eng = OcrEngine(dataset_dir=os.path.join(FILL, "_accept_ds"))
geom = json.load(open(os.path.join(FILL, "cell_geom.json"),
                      encoding="utf-8"))
spans = {d["q"]: (d["fx0"], d["fx1"]) for row in geom["rows"]
         for d in row}
ocr_ans = {}                     # page -> {q: text}
for page in sorted(cards):
    band = cv2.imdecode(np.fromfile(
        os.path.join(FILL, "bands", f"page_{page:03d}.jpg"),
        dtype=np.uint8), cv2.IMREAD_COLOR)
    ocr_ans[page] = eng.band_answers(band, 56, 65, spans=spans)
print("整行识别完成（几何切分）")
json.dump({str(p): ocr_ans[p] for p in ocr_ans},
          open(os.path.join(FILL, "band_ans_21.json"), "w",
               encoding="utf-8"), ensure_ascii=False, indent=1)

# ---- 3) 反推标答：每题取有手涂分学生的 OCR 答案多数票 ----
scored = [p for p, (_no, s) in cards.items() if s is not None]
key = {}
key_basis = {}
for q in range(56, 66):
    votes = {}
    for p in scored:
        a = normalize_word(ocr_ans[p].get(q, ""))
        if a:
            votes[a] = votes.get(a, 0) + 1
    best = sorted(votes.items(), key=lambda x: -x[1])
    key[q] = best[0][0] if best else ""
    key_basis[q] = best[:2]
print()
print("反推标答（多数票，括号=票型）:")
for q in range(56, 66):
    print(f"  {q}: {key[q]!r}  {key_basis[q]}")

# ---- 4) 逐生对比 ----
print()
print("考号        OCR分  手涂分  差  逐题（✓=判对 ×=不符 ·=OCR空）")
n_ok = diffs = n = 0
detail_rows = []
for p in scored:
    no, manual = cards[p]
    ocr_score = 0.0
    marks = []
    for q in range(56, 66):
        a = normalize_word(ocr_ans[p].get(q, ""))
        if not a:
            marks.append("·")
        elif a == key[q]:
            marks.append("✓")
            ocr_score += 1.5
        else:
            marks.append("×")
    d = ocr_score - (manual or 0)
    n += 1
    diffs += abs(d)
    n_ok += (d == 0)
    detail_rows.append((no, ocr_score, manual, d, "".join(marks)))
    print(f"{no}  {ocr_score:>5.1f}  {manual or 0:>5.1f}  {d:+.1f}  "
          f"{''.join(marks)}")
print()
print(f"{n} 名有手涂分学生：分完全一致 {n_ok}，平均|差| {diffs/n:.2f} 分"
      f"（满分 15）")

# ---- 5) 无手涂分卡也顺手看 OCR 分（老师还没涂的） ----
unscored = [p for p in sorted(cards) if cards[p][1] is None]
if unscored:
    print()
    print("（另有", len(unscored), "张卡手涂分空：OCR 侧可先行给出参考分，"
          "样例）")
    for p in unscored[:3]:
        ocr_score = 1.5 * sum(
            1 for q in range(56, 66)
            if normalize_word(ocr_ans[p].get(q, "")) == key[q])
        print(f"  page_{p:03d} {cards[p][0]} OCR参考分 {ocr_score:.1f}")
