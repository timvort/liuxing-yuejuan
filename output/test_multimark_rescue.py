# -*- coding: utf-8 -*-
"""回归：墨量不均多涂救援（v2.2.0）。

锁定 2026-11-19 物理批 5 道「涂了两格但墨量不均被判空」的漏判修复。
逻辑在 app/omr.py::read_options_grid 的主导判定之后。
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app import omr
from app.image_prep import looks_color

DATA = os.path.join(ROOT, "dist", "流星阅卷", "data")
# 5 个锚点来自 2026-11-19 批（93 张，下标 10=王福奇）。2026-11-20 新批
# 102 张已覆盖 results.json，下标 10 变成孔思蕊——必须锁定旧备份，否则
# 按下标取卡会错位误报（不是识别回归）。
_OLD = os.path.join(DATA, "subjects", "物理", "results.json.bak-preRecheckFix")
RES = _OLD if os.path.exists(_OLD) else os.path.join(DATA, "subjects", "物理", "results.json")
TPL = os.path.join(DATA, "templates", "物理课时练习卡.json")
SETS = os.path.join(DATA, "subjects", "物理", "settings.json")

# (卡下标0基, 题号, 应得的多涂选项集合)
CASES = [
    (10, 7, {"A", "D"}),   # 王福奇 Q7
    (47, 8, {"B", "D"}),   # 武敬哲 Q8
    (49, 6, {"B", "C"}),   # 邹佳怡 Q6
    (57, 8, {"B", "D"}),   # 陶康 Q8
    (87, 6, {"B", "C"}),   # 李建森 Q6
]

PASS, FAIL = [], []


def check(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name + ((" | " + str(extra)) if extra else ""))


def main():
    if not (os.path.exists(RES) and os.path.exists(TPL)):
        print("SKIP 缺物理批数据")
        sys.exit(0)
    d = json.load(open(RES, encoding="utf-8"))
    tpl = json.load(open(TPL, encoding="utf-8"))
    ans = json.load(open(SETS, encoding="utf-8"))["answer_key"]
    seg = [(1, 10)]

    for idx, q, expect in CASES:
        r = d["omr_results"][idx]
        imgp = r.get("_img")
        if not imgp or not os.path.exists(imgp):
            print("SKIP 卡%d 缺原图" % (idx + 1))
            continue
        name = d["students"][idx].get("姓名")
        img = omr.load_image(imgp)
        dropout = looks_color(img)
        res = omr.recognize_card_autoflip(
            img, tpl, read_subjective=False, dropout=dropout,
            segments=seg, faint_fallback=True)
        amb = res.get("choice_ambiguous", {}).get(q)
        ch = res.get("choices", {}).get(q)
        got = set(amb) if amb else ({ch} if ch else set())
        check("卡%d %s Q%d 救回多涂 %s" % (idx + 1, name, q, sorted(expect)),
              got == expect, "got=%s 答案=%s" % (sorted(got), ans.get(str(q))))
        # 判分按 ambiguous 集合为准（choices 即使残留也不影响分数）
        if amb:
            from app import grading
            # 判分锚点同样取旧批：当前 settings 是 11-20 新卷答案（Q6=A/Q7=D），
            # 与 11-19 批答案不同，用新答案判旧卡会误得 0 分。
            old_stats = (d.get("report_stats") or {}).get("all") or {}
            old_ans = {}
            for row in (old_stats.get("qstats") or []):
                cell = str(row[0]) if row else ""
                digits = "".join(c for c in cell if c.isdigit())
                letters = "".join(c for c in cell if c.isalpha())
                if digits and letters:
                    old_ans[int(digits)] = letters
            ansq = old_ans.get(q)
            sm, ms, pm = grading.objective_from_segments(
                json.load(open(SETS, encoding="utf-8")).get("objective_segments") or [])
            _, detail = grading.objective_score(
                {q: ch} if ch else {}, old_ans, tpl,
                score_map=sm, ambiguous={q: amb}, multi_set=ms,
                partial_map=pm)
            check("卡%d Q%d 多涂判分>0" % (idx + 1, q),
                  detail.get(q, 0) > 0, "得分=%s 旧答案=%s" % (detail.get(q), ansq))

    print("\n结果: %d PASS, %d FAIL" % (len(PASS), len(FAIL)))
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
