# -*- coding: utf-8 -*-
"""验证 2026-11-20 物理批重算结果：读盘链路 + 判分一致性 + 缺题改善。"""
import json
import os
import sys
from collections import Counter

ROOT = "C:/liuxing-yuejuan"
sys.path.insert(0, ROOT)
from app import grading  # noqa: E402
from app.subjects import SubjectStore  # noqa: E402

BASE = os.path.join(ROOT, "dist", "流星阅卷", "data")
RES = os.path.join(BASE, "subjects", "物理", "results.json")
BAK = RES + ".bak-preRowRescue-20261120"

FAILS = []
def expect(cond, msg, extra=""):
    print(("PASS " if cond else "FAIL ") + msg + ((" | " + str(extra)) if extra else ""))
    if not cond:
        FAILS.append(msg)

store = SubjectStore(BASE)
omrs, overrides, students, stats = store.load_results("物理")   # 界面同款读盘链路
expect(len(omrs) == 102, "读盘 omr_results = 102", len(omrs))
expect(len(students) == 102, "读盘 students = 102", len(students))
expect(stats and stats.get("layout") == 4, "report_stats layout=4",
       None if not stats else stats.get("layout"))

tpl = json.load(open(os.path.join(BASE, "templates", "物理课时练习卡.json"), encoding="utf-8"))
settings = json.load(open(os.path.join(BASE, "subjects", "物理", "settings.json"), encoding="utf-8"))
ak = {int(k): v for k, v in settings["answer_key"].items()}
segs = settings["objective_segments"]
smap = {q: float(sg["pts"]) for sg in segs
        for q in range(int(sg["start"]), int(sg["end"]) + 1)}
multi = {q for sg in segs if sg.get("type") == "多选"
         for q in range(int(sg["start"]), int(sg["end"]) + 1)}
pmap = {q: float(sg.get("partial", 0.0)) for sg in segs if sg.get("type") == "多选"
        for q in range(int(sg["start"]), int(sg["end"]) + 1)}

def obj(r):
    return grading.objective_score(r["choices"], ak, tpl, score_map=smap,
                                   ambiguous=r.get("choice_ambiguous"),
                                   multi_set=multi, partial_map=pmap)[0]

bad = [(st["考号"], st["客观分"], obj(omrs[i]))
       for i, st in enumerate(students)
       if abs(st["客观分"] - obj(omrs[i])) > 0.01]
expect(not bad, "102 名学生客观分与识别结果逐人一致", bad[:3])

old = json.load(open(BAK, encoding="utf-8"))["omr_results"]
def blanks(rows):
    c = Counter()
    for r in rows:
        # JSON 存档题号是字符串键，先归一，否则整列假"全缺"
        ch = {int(k): v for k, v in (r.get("choices") or {}).items()}
        am = {int(k): v for k, v in (r.get("choice_ambiguous") or {}).items()}
        for q in range(1, 12):
            if q not in ch and q not in am:
                c[q] += 1
    return c
b_old, b_new = blanks(old), blanks(omrs)
print("缺题数 改前:", dict(sorted(b_old.items())))
print("缺题数 改后:", dict(sorted(b_new.items())))
expect(sum(b_new.values()) < sum(b_old.values()),
       "总缺题数下降", "%d → %d" % (sum(b_old.values()), sum(b_new.values())))

rows = stats["all"]["rows"]
expect(len(rows) == len(students), "统计表行数 = 学生数", (len(rows), len(students)))
expect(not any(s["客观分"] < 0 or s["总分"] > 94 for s in students),
       "无异常分数（0 ≤ 客观分，总分 ≤ 满分 94）")
print("----")
print("FAIL %d 项" % len(FAILS) if FAILS else "全部通过")
sys.exit(1 if FAILS else 0)
