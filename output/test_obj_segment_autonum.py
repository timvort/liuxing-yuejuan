# -*- coding: utf-8 -*-
"""客观题分段「开始题号自动接续」测试（2026-11-26 用户要求）。

老师添加分段时，开始题号自动接在已有分段最大结束题号之后：
无分段 → 1；已有 1-8 → 9。结束题号由界面层自行保证不低于开始题号，
这里只钉纯逻辑 grading.next_segment_start()。

用法：python output/test_obj_segment_autonum.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app import grading                                       # noqa: E402


def expect(cond, msg):
    if not cond:
        raise AssertionError(msg)
    print("  ✓", msg)


def seg(a, b, typ="单选", pts=1.0, partial=0.0):
    return {"start": a, "end": b, "type": typ, "pts": pts, "partial": partial}


def main():
    print("-- 1) 没有题目 → 开始题号 1 --")
    for empty in (None, [], ()):
        expect(grading.next_segment_start(empty) == 1,
               f"segments={empty!r} → 1")

    print("-- 2) 已有分段接续到最大结束题号之后 --")
    expect(grading.next_segment_start([seg(1, 8)]) == 9, "1-8 → 9")
    expect(grading.next_segment_start([seg(1, 8), seg(9, 12)]) == 13,
           "1-8 + 9-12 → 13")
    expect(grading.next_segment_start([seg(9, 12), seg(1, 8)]) == 13,
           "乱序添加同样按最大结束题号 → 13")
    expect(grading.next_segment_start([seg(8, 8)]) == 9, "单题段 8 → 9")

    print("-- 3) 坏数据容错：跳过读不出的段，全坏 → 1 --")
    bad = [{"start": 1, "end": "abc"}, {"start": 2}, None, seg(1, 5)]
    expect(grading.next_segment_start(bad) == 6,
           "坏段被跳过（1-5 有效 → 6）")
    expect(grading.next_segment_start([{"end": None}, {"end": "x"}]) == 1,
           "全坏 → 1")

    print("-- 4) 与实际添加流程一致：逐段添加题号连起来不重叠 --")
    segs = []
    for a, b in ((1, 8), (9, 15), (16, 16)):
        nxt = grading.next_segment_start(segs)
        expect(nxt == a, f"第 {len(segs) + 1} 段建议起点 {nxt} == {a}")
        segs.append(seg(a, b))
    score_map, _, _ = grading.objective_from_segments(segs)
    expect(sorted(score_map) == list(range(1, 17)),
           "最终覆盖 1-16 且无重叠（objective_from_segments 口径）")

    print("✅ 开始题号自动接续测试全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())