# -*- coding: utf-8 -*-
"""v1.32.0 正答率口径回归：分母 = 本题作答人数（空白不进分母）。

用户裁定（2026-11-17）：成绩单「题号|正答率|A|B|C|D」表里，单选题的
选项百分比加起来必须是 100%。旧口径拿全体考试人数作分母，45 人批第 4 题
5 人未涂 → A+B+C+D 只有 89%，看着像算错。新口径空白不进分母，正答率
等于标答那一列的百分比；多选题仍按「整集合与标答全等」算正答率，不是
得分率（部分给分不算答对）。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import grading  # noqa: E402

FAILS = []


def expect(ok, msg):
    if not ok:
        FAILS.append(msg)
    print(("PASS  " if ok else "FAIL  ") + msg)


def stu(no, answers=None, ambiguous=None, absent=False):
    return {
        "考号": no, "姓名": no, "班级": "20班", "缺考": absent,
        "客观答案": answers or {}, "客观多涂": ambiguous or {},
        "总分": 0, "客观分": 0, "主观分": 0, "主观明细": {},
    }


print("=" * 72)
print("v1.32.0 正答率/选项比例分母 = 本题作答人数")
print("=" * 72)

# ---- 1. 单选题：空白不进分母，A+B+C+D=100%，正答率=标答列 ----
students = [
    stu("01", {"1": "A"}), stu("02", {"1": "A"}), stu("03", {"1": "A"}),
    stu("04", {"1": "B"}), stu("05", {}),          # 未涂
    stu("06", {}, absent=True),                    # 缺考：双重排除
]
qs = grading.per_question_stats(students, {"1": "A"}, [1])
q1 = qs[1]
expect(q1["正答率"] == 75.0, f"单选正答率 3/4=75%（实得 {q1['正答率']}，旧口径会算 60%）")
expect(q1["A"] == 75.0 and q1["B"] == 25.0,
       f"单选选项 A=75/B=25（实得 {q1['A']}/{q1['B']}）")
expect(abs(sum(q1[o] for o in "ABCD") - 100.0) < 1e-9,
       f"单选题 A+B+C+D 合计 =100%（实得 {sum(q1[o] for o in 'ABCD')}）")
expect(q1["正答率"] == q1["A"], "单选题正答率 == 标答列百分比")

# ---- 2. 多选题：分母同样是作答人数，但正答率是全等而非部分得分 ----
students2 = [
    stu("01", ambiguous={"2": ["B", "D"]}),        # 全对
    stu("02", ambiguous={"2": ["B"]}),             # 只涂 B：部分给分不算答对
    stu("03", ambiguous={"2": ["D"]}),             # 只涂 D
    stu("04", {}),                                  # 未涂
]
q2 = grading.per_question_stats(students2, {"2": "BD"}, [2])[2]
expect(q2["正答率"] == round(100.0 / 3, 1),
       f"多选正答率=全等 1/3=33.3%，不是得分率（实得 {q2['正答率']}）")
expect(q2["B"] == round(200.0 / 3, 1) and q2["D"] == round(200.0 / 3, 1),
       f"多选选项按涂点分别计（B={q2['B']}, D={q2['D']}）")
expect(q2["B"] + q2["D"] > 100.0,
       "多选题各选项相加 >100% 属正常（一人可涂多个），只核验正答率口径")

# ---- 3. 整题无人作答：不除零，各列全 0 ----
q3 = grading.per_question_stats([stu("01", {})], {"3": "C"}, [3])[3]
expect(q3["正答率"] == 0 and all(q3[o] == 0 for o in "ABCD"),
       f"整题未作答全 0（{q3}）")

# ---- 3.5 单选有人多涂：每个涂点都进选项列，合计可略超 100% ----
students_m = [
    stu("01", {"1": "A"}), stu("02", {"1": "A"}),
    stu("03", ambiguous={"1": ["A", "C"]}),   # 单选多涂：0 分，但 A/C 各记 1 人次
    stu("04", {"1": "B"}),
]
q1m = grading.per_question_stats(students_m, {"1": "A"}, [1])[1]
expect(sum(q1m[o] for o in "ABCD") > 100.0,
       f"单选多涂时选项合计 >100% 属正常（实得 {sum(q1m[o] for o in 'ABCD')}）")
expect(q1m["正答率"] < q1m["A"],
       f"多涂按错，正答率低于标答列（{q1m['正答率']} < {q1m['A']}）")

# ---- 4. 存盘统计：layout 抬到 4，qstats 用新口径 ----
stats = grading.compute_report_stats(
    students, {"1": "A"}, grade_subjective=False, full_score=1.0)
expect(stats.get("layout") == 4, f"report_stats.layout=4（实得 {stats.get('layout')}）")
row = stats["all"]["qstats"][0]
expect(row[1] == "75%", f"qstats 第 1 题正答率 75%（实得 {row[1]}）")
expect(abs(sum(float(v.rstrip('%')) for v in row[2:]) - 100.0) < 1e-9,
       f"qstats 单选选项合计 100%（{row}）")

print()
if FAILS:
    print("FAIL %d 项" % len(FAILS))
    for f in FAILS:
        print("  - " + f)
    sys.exit(1)
print("ALL PASS")
