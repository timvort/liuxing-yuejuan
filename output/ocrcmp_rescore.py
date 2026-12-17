# -*- coding: utf-8 -*-
"""离线重判分（v1.30.5 二级容错）：用 ocrcmp_results.json 里已存的逐空
转录按新口径 match_answers 重判，对比旧精确口径的统计——不重跑 OCR。
跑法：venv-TIM-WORK/Scripts/python.exe -I output/ocrcmp_rescore.py
"""
import json
import os
import sys
import statistics

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from ocr_engine import normalize_word, match_answers  # noqa: E402

ANSWERS = {
    56: ["without"], 57: ["spiritual"], 58: ["connects"],
    59: ["has been"], 60: ["caused"],
    61: ["should take", "took", "take"],
}
PER = 1.5

data = json.load(open(os.path.join(ROOT, "output/ocrcmp_results.json"),
                      encoding="utf-8"))
rows = [r for r in data if r.get("per_q")]
pairs = []
for r in rows:
    score = 0.0
    for q in range(56, 62):
        item = r["per_q"].get(str(q)) or {}
        cands = [normalize_word(a) for a in ANSWERS[q] if normalize_word(a)]
        if match_answers(normalize_word(item.get("raw", "")), cands):
            score += PER
    if r.get("manual") is not None:
        pairs.append((score, r["manual"]))

diffs = [a - b for a, b in pairs]
n = len(pairs)
print(f"卡数 {n}（有涂卡分）")
print(f"完全一致 {sum(1 for d in diffs if d == 0)}/{n} = "
      f"{100 * sum(1 for d in diffs if d == 0) / n:.1f}%")
print(f"±1.5 内 {sum(1 for d in diffs if abs(d) <= 1.51)}/{n} = "
      f"{100 * sum(1 for d in diffs if abs(d) <= 1.51) / n:.1f}%")
print(f"平均差 {statistics.mean(diffs):+.2f}  中位 {statistics.median(diffs):+.2f}")
for q in range(56, 62):
    hit = sum(1 for r in rows if (r["per_q"].get(str(q)) or {}).get("_"))
    # 逐空判对率按新口径重算
    ok = 0
    for r in rows:
        item = r["per_q"].get(str(q)) or {}
        cands = [normalize_word(a) for a in ANSWERS[q] if normalize_word(a)]
        if match_answers(normalize_word(item.get("raw", "")), cands):
            ok += 1
    print(f"  {q} 判对 {ok}/{len(rows)} = {100 * ok / len(rows):.1f}%")
