# -*- coding: utf-8 -*-
"""标答录入纠错回归：第 64 题 `invting` → `inviting`（2026-11-17）。

`invting` 不是英文单词，是老师录标答时的手误。学生写对 `inviting`
时 OCR 常读成 `invitir` / `4inviti`：跟错标答距离 3（>阈值2 判错）、
跟正标答距离 2（阈值内判对）。全批 55 张里这 5 格被冤枉。

本测试锁两件事：
  1. 运行时模板里的标答已是 inviting，不是 invting；
  2. 修标答只多救回「写对的学生」，不会把写错的（如 Strengthening）
     拉进来——这是本次否决「放宽长词阈值」的判据。
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from ocr_engine.fuzzy_match import judge  # noqa: E402
from app.local_ocr import parse_fill_answers  # noqa: E402

FAILS = []


def expect(ok, msg):
    print(("PASS  " if ok else "FAIL  ") + msg)
    if not ok:
        FAILS.append(msg)


TPL = os.path.join(ROOT, "dist", "流星阅卷", "data", "templates",
                   "英语答题卡.json")
with open(TPL, encoding="utf-8") as f:
    tpl = json.load(f)
answers = parse_fill_answers(
    tpl["essay_regions"]["主观1"].get("answer") or "")
paper = sorted(set(a for a in answers if a))

expect(answers[8] == "inviting",
       f"第 64 题标答 = inviting（实得 {answers[8]!r}）")
expect("invting" not in paper,
       f"整卷候选词表里没有错拼 invting（{paper}）")

# 写对的学生：invitir / 4inviti → 阈值2 应判对
for rec in ("invitir", "4 inviti", "4invitir"):
    j = judge(rec, ["inviting"], paper_candidates=paper,
              threshold=2, on_low_conf="wrong")
    expect(j["status"] == "correct",
           f"{rec!r} 在阈值2下判对（实得 {j['status']}, d={j['distance']}）")

# 旧错标答确实会把写对的学生判错——证明这次改动不是多此一举
old_paper = sorted(set(paper + ["invting"]))
j_old = judge("invitir", ["invting"], paper_candidates=old_paper,
              threshold=2, on_low_conf="wrong")
expect(j_old["status"] != "correct",
       f"旧错标答下 invitir 判错（证明纠错有意义，实得 {j_old['status']}）")

# 写错的形态不能因为纠错被一起放过
for rec in ("addressing", "Strengthening", "invited"):
    accept = ["addressed"] if "address" in rec.lower() else (
        ["To strengthen"] if "strength" in rec.lower() else ["inviting"])
    j = judge(rec, accept, paper_candidates=paper,
              threshold=2, on_low_conf="wrong")
    expect(j["status"] != "correct",
           f"写错形态 {rec!r} 仍判错（实得 {j['status']}, d={j['distance']}）")

print()
if FAILS:
    print("FAIL %d 项" % len(FAILS))
    for f in FAILS:
        print("  - " + f)
    sys.exit(1)
print("ALL PASS")
