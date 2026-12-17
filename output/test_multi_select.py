# -*- coding: utf-8 -*-
"""多选题支持测试（阅卷精灵式按段配置）：解析、评分规则、真实卡端到端算分。"""
import os
import sys
import json

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app import grading, omr

ok_all = True

# ---- parse_objective_config（阅卷精灵式按段）----
cfg_text = "1-40 单选 1\n41-45 多选 5 部分3"
sm, ms, pm = grading.parse_objective_config(cfg_text)
assert sm[1] == 1.0 and sm[40] == 1.0 and sm[41] == 5.0 and sm[45] == 5.0
assert ms == set(range(41, 46)) and pm == {q: 3.0 for q in range(41, 46)}
print("✅ 两段配置解析：单选1-40每题1分 + 多选41-45每题5分部分3")
sm, ms, pm = grading.parse_objective_config("8 多选 5 3")
assert sm == {8: 5.0} and ms == {8} and pm == {8: 3.0}
print("✅ 单题段解析：8 多选 5 部分3")
sm, ms, pm = grading.parse_objective_config("")
assert (sm, ms, pm) == ({}, set(), {})
print("✅ 空配置")
for bad in ["1-40 1", "1-40 判断 5", "41-45 多选 五", "41-45 多选 5 部分3 单选"]:
    try:
        grading.parse_objective_config(bad)
        print(f"❌ 非法配置未拦截: {bad!r}")
        ok_all = False
    except ValueError as e:
        print(f"✅ 非法配置拦截: {bad!r} → {e}")

# ---- 评分规则（每题 5 分，Q8 多选部分 3，答案 BD）----
T = {"score_scheme": {"objective_per_question": 5.0}}
KEY = {8: "BD"}
MS, PM = {8}, {8: 3.0}
cases = [
    ({8: "B"}, {8: ["B", "D"]}, 5.0, "全对 BD"),
    ({8: "B"}, None, 3.0, "只涂B=漏选 → 部分分"),
    ({8: "D"}, None, 3.0, "只涂D=漏选 → 部分分"),
    ({8: "C"}, None, 0.0, "涂C=错选 → 0"),
    ({8: "BCD"}, {8: ["B", "C", "D"]}, 0.0, "BCD 含错选C → 0"),
    ({}, None, 0.0, "未涂 → 0"),
]
for choices, amb, expect, desc in cases:
    s, _ = grading.objective_score(choices, KEY, T, ambiguous=amb,
                                   multi_set=MS, partial_map=PM)
    ok = s == expect
    ok_all &= ok
    print(f"{'✅' if ok else '❌'} {desc}: {s} 分（期望 {expect}）")

s, _ = grading.objective_score({1: "D"}, {1: "D"}, T, ambiguous={1: ["C", "D"]},
                               multi_set=set(), partial_map={})
print(f"{'✅' if s == 0 else '❌'} 单选题多涂 CD → {s} 分（期望 0）")
ok_all &= (s == 0)

# ---- 真实卡端到端：邹佳怡卡 vs 答案卡（前10题），按段配置 ----
img = omr.load_image(os.path.join(ROOT, "scans", "学生卡实扫_1.png"))
t = json.load(open(os.path.join(ROOT, "templates", "通用课时练习卡.json"),
                   encoding="utf-8"))
res = omr.recognize_card(img, t, page_name="多选评分测试")
key = json.load(open(os.path.join(ROOT, "output", "标准答案_key.json"),
                     encoding="utf-8"))
sm, ms, pm = grading.parse_objective_config("1-6 单选 5\n7-10 多选 5 部分3")
stu = grading.compute_student(res, t, key, score_map=sm,
                              multi_set=ms, partial_map=pm)
# 预期：Q6 A vs B ✗；Q7 A vs C ✗；Q8 C vs BD 错选 ✗；Q9 A✓5；Q10 C vs B ✗；
# Q4 CD 单选多涂 0 → 只有 Q9 对 = 5 分
print(f"\n邹佳怡(000642043) 客观分 = {stu['客观分']} "
      f"(期望 5 = 仅 Q9 对，每题 5 分；Q8 涂 C 错选、Q4 单选多涂均 0 分)")
print("得分明细:", {k: v for k, v in stu["答案明细"].items() if v})
ok_all &= (stu["客观分"] == 5.0)

print("\n" + ("✅ 多选题支持全部测试通过" if ok_all else "❌ 有失败项"))
sys.exit(0 if ok_all else 1)
