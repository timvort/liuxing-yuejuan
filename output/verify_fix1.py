# -*- coding: utf-8 -*-
"""v1.30.12 修复验证：满分计算链 + 分数段统一 + sub_cols 条件。

运行：python output/verify_fix1.py
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import grading

FAILS = []


def expect(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


TPL = json.load(open("templates/通用课时练习卡.json", encoding="utf-8"))
SCHEME = TPL["score_scheme"]
SUB_MAX = sum(float(v) for v in SCHEME["subjective_max"].values())

print("=" * 72)
print("修复 1：客观满分与 objective_score 判分同源")
print("=" * 72)
answer_key = {str(i): "A" for i in range(1, 46)}          # 45 题全有标答

# 情况 B：分段表为空（老师没配分段）→ 未分段题按 objective_per_question 兜底
obj_b = grading.objective_full_score(answer_key, TPL, {})
real_b = 45.0
expect(abs(obj_b - real_b) < 1e-9,
       f"情况B 分段为空：客观满分={obj_b}（真实 {real_b}）")

# 情况 C：1-10 各 5 分，其余 35 题按 1 分兜底
score_map_c = {i: 5.0 for i in range(1, 11)}
obj_c = grading.objective_full_score(answer_key, TPL, score_map_c)
real_c = 10 * 5 + 35 * 1.0
expect(abs(obj_c - real_c) < 1e-9,
       f"情况C 1-10各5分：客观满分={obj_c}（真实 {real_c}）")

# 旧口径（只累加 score_map）的对照
old_b = sum({}.values())
old_c = sum(score_map_c.values())
print(f"  旧口径对照：情况B={old_b}（漏 {real_b - old_b} 分） "
      f"情况C={old_c}（漏 {real_c - old_c} 分）")
expect(old_b == 0 and old_c == 50.0, "旧口径确实漏算（对照组成立）")

# 与 objective_score 真实判分交叉验证：全对时得分 == 满分
opts = {int(q): "A" for q in answer_key}
full_score_real, _ = grading.objective_score(opts, answer_key, TPL,
                                             score_map=score_map_c)
expect(abs(full_score_real - obj_c) < 1e-9,
       f"全对时 objective_score 实得 {full_score_real} == 客观满分 {obj_c}")

print()
print("=" * 72)
print("修复 2：主观满分与 compute_student 同口径（只认模板声明的大题）")
print("=" * 72)
sub_full = grading.subjective_full_score(TPL, {})
expect(abs(sub_full - SUB_MAX) < 1e-9,
       f"主观满分={sub_full}（模板 subjective_max 合计 {SUB_MAX}）")
sub_full_ovr = grading.subjective_full_score(TPL, {"主观1": 30.0})
expect(abs(sub_full_ovr - (SUB_MAX - float(SCHEME["subjective_max"]["主观1"]) + 30.0)) < 1e-9,
       f"界面覆盖生效：{sub_full_ovr}")

print()
print("=" * 72)
print("修复 3：class_stats 满分优先级（手动 > 传入 > 判不出）")
print("=" * 72)
students = [{
    "考号": "000641538", "姓名": "张三", "班级": "1班", "缺考": False,
    "客观分": 40.0, "主观分": 17.0, "总分": 57.0,
    "主观明细": {}, "客观答案": {}, "客观多涂": {},
}]
st = grading.class_stats(students, full_score=95.0,
                         stats_cfg={"full_score": 135.0})
expect(st["满分"] == 135.0,
       f"手动纠正优先：传入 95 / 手设 135 → 满分={st['满分']}")

st2 = grading.class_stats(students, full_score=95.0, stats_cfg={})
expect(st2["满分"] == 95.0, f"无手动设置时用传入值：满分={st2['满分']}")

st3 = grading.class_stats(students, full_score=None, stats_cfg={})
expect(st3["满分"] is None,
       f"判不出满分时不再拿最高分冒充满分：满分={st3['满分']}")
expect(st3["优秀率"] is None and st3["及格率"] is None
       and st3["低分率"] is None,
       f"判不出满分时三率显示「—」：{st3['优秀率']}/{st3['及格率']}/{st3['低分率']}")

st4 = grading.class_stats([{"考号": "1", "姓名": "a", "缺考": False,
                             "客观分": 60, "主观分": 0, "总分": 60},
                            {"考号": "2", "姓名": "b", "缺考": False,
                             "客观分": 50, "主观分": 0, "总分": 50},
                            {"考号": "3", "姓名": "c", "缺考": False,
                             "客观分": 40, "主观分": 0, "总分": 40}],
                           full_score=None, stats_cfg={})
expect(st4["满分"] is None,
       f"[60,50,40] 不再算成满分 60（实际 {st4['满分']}）")

print()
print("=" * 72)
print("修复 4：Excel / PDF 分数段同一份算法")
print("=" * 72)
scores = [135, 120, 118, 100, 95, 60]
bins_x = grading._score_bins(scores, 135)
segs_p = grading._score_segments(scores, 135)
print(f"  Excel _score_bins     = {bins_x}")
print(f"  PDF   _score_segments = {segs_p}")
pairs = [f"{k}:{v}人" for k, v in bins_x.items()]
expect(pairs == list(segs_p),
       "Excel 与 PDF 分数段逐段一致")

# 桶标签必须真的罩住该分数
segs = grading.score_segments([92.0], 95)
expect(len(segs) == 1 and segs[0]["lo"] < 92.0 <= segs[0]["hi"],
       f"92 分落在 {segs[0]['label']} 区间内（标签与分数对得上）")
segs95 = grading.score_segments([95.0], 95)
expect(segs95[0]["hi"] <= 100 and segs95[0]["hi"] >= 95,
       f"95 分落在 {segs95[0]['label']}，上界不越过段边界")

print()
print("=" * 72)
print("修复 5：_class_block 的 sub_cols（不批主观时必须为空）")
print("=" * 72)
blk = grading._class_block(students, {}, {}, {}, grade_subjective=False,
                           full_score=50, sub_cols=["主观1"])
expect(blk["sub_cols"] == [],
       f"不批主观时 sub_cols={blk['sub_cols']}（期望 []）")
expect(len(blk["rows"][0]) == 5, f"行宽 {len(blk['rows'][0])}（期望 5 列）")

blk2 = grading._class_block(students, {}, {}, {}, grade_subjective=True,
                            full_score=50, sub_cols=["主观1"])
expect(blk2["sub_cols"] == ["主观1"],
       f"批主观且单题时仍保留 sub_cols={blk2['sub_cols']}（供 PDF 缩列宽）")

blk3 = grading._class_block(students, {}, {}, {}, grade_subjective=True,
                            full_score=50, sub_cols=["主观1", "主观2"])
expect(blk3["sub_cols"] == ["主观1", "主观2"], "多题拆列仍认列")

print()
print("=" * 72)
print("修复 6：report_stats 的 layout 标记")
print("=" * 72)
stats = grading.compute_report_stats(students, {"1": "A"},
                                     grade_subjective=True, full_score=60.0,
                                     sub_cols=["主观1"])
expect(stats.get("layout", 0) >= 4, f"layout={stats.get('layout')}（期望 >= 4）")

print()
print("----")
if FAILS:
    print("FAIL %d 项" % len(FAILS))
    for f in FAILS:
        print("  - " + f)
    sys.exit(1)
print("全部通过")
