# -*- coding: utf-8 -*-
"""按「阅卷精灵」口径的全流程预演：模拟 24 人班级 → 算分 → 成绩单 Excel → PDF。
用合成识别结果（识别准确率已在自检/离线回归中验证），重点验证算分口径与成绩单版式。
"""
import os
import sys
import json
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app import template as tmpl, grading, report

rng = np.random.default_rng(2026)

# 名单：24 人（含 2 人同分构造、1 人缺考留空考号）
NAMES = ["陈子涵", "王雨桐", "李嘉豪", "刘欣怡", "张浩然", "赵思颖",
         "黄志强", "周美玲", "吴俊杰", "郑晓芬", "孙立军", "钱雅静",
         "冯天宇", "褚诗涵", "卫东升", "蒋文博", "沈梦琪", "韩明轩",
         "杨若曦", "朱建军", "秦岚", "尤佳琪", "许志远", "何静姝"]
NOS = [str(20260001 + i) for i in range(len(NAMES))]

tpl = tmpl.load_template(os.path.join(ROOT, "templates", "流星练习测试卡.json"))

# 标准答案（真实场景来自扫答案卡，这里用固定随机）
opts = ["A", "B", "C", "D"]
answer_key = {q: str(rng.choice(opts)) for q in range(1, 46)}

# 题目难度（用于生成有区分度的正答率分布）
difficulty = rng.uniform(0.45, 0.95, 45)

roster = grading.Roster()
roster.rows = {no: {"姓名": nm, "班级": "初三(2)班"} for no, nm in zip(NOS, NAMES)}

omrs = []
for i, (no, nm) in enumerate(zip(NOS, NAMES)):
    if i == 23:                       # 最后一名缺考：没涂考号
        omrs.append({"student_no": "", "choices": {}, "sub_scores": {}})
        continue
    ability = rng.uniform(0.45, 0.97)
    choices = {}
    for q in range(1, 46):
        if ability < 0.55 and q in (7, 23) and i == 3:   # 1 个学生漏涂 2 题
            continue
        if rng.random() < ability * difficulty[q - 1] + 0.08:
            choices[q] = answer_key[q]
        else:
            choices[q] = str(rng.choice([o for o in opts if o != answer_key[q]]))
    base = int(ability * 18)
    sub = {"主观1": min(20, base + int(rng.integers(0, 3))),
           "主观2": min(20, base + int(rng.integers(0, 3)))}
    omrs.append({"student_no": no, "choices": choices, "sub_scores": sub})

# 构造一对同分（同答案同主观 → 竞争排名应同名次）
omrs[20]["choices"] = dict(omrs[19]["choices"])
omrs[20]["sub_scores"] = dict(omrs[19]["sub_scores"])

# 算分：分值划定 1-40 题 1 分、41-45 题 2 分（阅卷精灵常用段位分）
score_map, err = grading.parse_score_map("1-40:1, 41-45:2")
assert err is None
students, absent = grading.compute_all(omrs, tpl, answer_key, roster=roster,
                                       score_map=score_map)
full = 40 + 5 * 2 + 40  # 客观 50 + 主观 40 = 90

out_xlsx = os.path.join(ROOT, "output", "成绩单_阅卷精灵式预演.xlsx")
info = {"班级": "初三(2)班", "科目": "数学", "项目": "[预演]26/10/13 课时练"}
report.generate_excel(students, tpl, answer_key, out_xlsx, exam_info=info,
                      full_score=full)
print("成绩单:", out_xlsx, os.path.getsize(out_xlsx), "bytes")

ranks = report.rank_students(students)
for st in students:
    st["名次"] = ranks.pop(0)

top = sorted(students, key=lambda s: -s["总分"])[:6]
print("\n前 6 名：")
for st in top:
    print(f"  {st['名次']:>2}  {st['考号']} {st['姓名']:<4} 客观{st['客观分']:>5} "
          f"主观{st['主观分']:>4} 总分{st['总分']:>5}")

# 同分同名次验证
s19, s20 = students[19], students[20]
print(f"\n同分同名次: {s19['姓名']}与{s20['姓名']} 均 {s19['总分']} 分 → 名次 "
      f"{s19['名次']}/{s20['名次']} {'✅' if s19['名次'] == s20['名次'] else '❌'}")
ab = [s for s in students if s["缺考"]]
print(f"缺考: {[s['姓名'] for s in ab]} → 名次 {ab[0]['名次']}")

# ---- Excel COM 打开并导出 PDF（与 print_excel 同一 COM 通道；导 PDF 供预览） ----
import pythoncom
import win32com.client
pythoncom.CoInitialize()
excel = win32com.client.Dispatch("Excel.Application")
excel.Visible = False
excel.DisplayAlerts = False
wb = excel.Workbooks.Open(os.path.abspath(out_xlsx))
pdf = os.path.join(ROOT, "output", "成绩单_阅卷精灵式预演.pdf")
wb.ExportAsFixedFormat(0, os.path.abspath(pdf))   # 0 = xlTypePDF，整簿含附页
wb.Close(False)
excel.Quit()
print("PDF 预览:", pdf, os.path.getsize(pdf), "bytes")
print("✅ 阅卷精灵式成绩单生成成功（Excel COM 通道正常 = 打印依赖可用）")
