# -*- coding: utf-8 -*-
"""客观题分段过滤测试（v1.13.0，任务单改动 A）。

用户要求：识别只保留客观题分段内的题（考试只有 10 题，学生涂的第 11
题不应出现在结果里）。识别仍全块采样（自适应门坎依赖整块分布），
仅在结果层过滤；"涂点过少"判定按分段内涂点数统计。

用法：python output/test_segments.py
"""
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app import omr                                        # noqa: E402
from app.selftest import build_synthetic_template          # noqa: E402

NO = "0060040112"
CHOICES = {i + 1: "ABCD"[(i * 7 + 3) % 4] for i in range(15)}   # 涂前 15 题


def expect(cond, msg):
    if not cond:
        raise AssertionError(msg)
    print("  ✓", msg)


def main():
    t = build_synthetic_template()
    t["auto_align"] = False
    card = omr.make_synthetic_card(student_no=NO, choices=CHOICES,
                                   sub_scores={})
    H, W = card.shape[:2]
    from app import template as tmpl_mod
    tmpl_mod.normalize_pixel_grids(t, W, H)

    print("-- 1) segments=[(1,10)]：15 题只留 1-10 --")
    res = omr.recognize_card(card, t, segments=[(1, 10)])
    qs = set(res["choices"])
    expect(qs == set(range(1, 11)), f"choices 恰为 1-10（实际 {sorted(qs)}）")
    expect(not (set(res["choice_ambiguous"]) - set(range(1, 11))),
           "choice_ambiguous 同样限分段内")
    expect(all(res["choices"][q] == CHOICES[q] for q in range(1, 11)),
           "分段内读数逐题正确")

    print("-- 2) segments=None / 空：不过滤，15 题全读 --")
    for seg in (None, [], [()]):
        res = omr.recognize_card(card, t, segments=seg)
        expect(len(res["choices"]) == 15,
               f"segments={seg!r} 15 题全读（实际 {len(res['choices'])}）")

    print("-- 3) 分段外涂点不影响空白卡判定 --")
    # 只涂 11-15（分段外 5 题）：过滤后分段内 0 涂点 → 应标记"涂点过少"
    only_outer = omr.make_synthetic_card(
        student_no=NO,
        choices={q: a for q, a in CHOICES.items() if q >= 11},
        sub_scores={})
    r_out = omr.recognize_card(only_outer, t, segments=[(1, 10)])
    expect(not r_out["choices"], "分段外涂点不进结果")
    expect(any("涂点过少" in f for f in r_out["flags"]),
           f"空白卡判定按分段内统计（flags={r_out['flags'][:2]}）")
    r_out_none = omr.recognize_card(only_outer, t)
    expect(not any("涂点过少" in f for f in r_out_none["flags"]),
           "不过滤时 5 涂点 >2 不标记（旧行为不变）")

    print("-- 4) set 形式 + recognize_card_pair 透传 --")
    res_set = omr.recognize_card(card, t, segments={1, 2, 3, 10})
    expect(set(res_set["choices"]) == {1, 2, 3, 10},
           f"set 形式生效（实际 {sorted(res_set['choices'])}）")
    pair = omr.recognize_card_pair(card, None, t, mode="omr",
                                   read_subjective=False, segments=[(1, 10)])
    expect(set(pair["choices"]) == set(range(1, 11)),
           "recognize_card_pair 透传过滤")

    print("✅ 分段过滤测试全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
