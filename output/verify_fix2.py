# -*- coding: utf-8 -*-
"""v1.30.12 修复验证（二）：storage 成绩表误清 + 识别路径覆盖语义。

运行：python output/verify_fix2.py
"""
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import storage
from app.gui import MainApp

FAILS = []


def expect(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


# ---------------------------------------------------------------- storage
print("=" * 72)
print("修复 7：storage 清理过期批次时只删对应行，不清空整份成绩表")
print("=" * 72)
root = tempfile.mkdtemp(prefix="lv_storage_")
scans = os.path.join(root, "scans")
subjects = os.path.join(root, "subjects")
subj_dir = os.path.join(subjects, "物理")
os.makedirs(subj_dir)

# 4 个扫描日，days=3 → 最早的一天（20260101）过期
batches = ["20260101_080000", "20260102_080000",
           "20260103_080000", "20260110_080000"]
omr, students = [], []
for i, b in enumerate(batches, 1):
    d = os.path.join(scans, "物理", b)
    os.makedirs(d)
    img = os.path.join(d, f"page_{i:03d}.jpg")
    open(img, "wb").write(b"x")
    omr.append({"student_no": f"2026010{i}", "_img": img,
                "choices": {"1": "A"}})
    students.append({"考号": f"2026010{i}", "姓名": f"生{i}", "班级": "1班",
                     "缺考": False, "客观分": 40, "主观分": 10, "总分": 50,
                     "客观答案": {}, "主观明细": {}})

rp = os.path.join(subj_dir, "results.json")
with open(rp, "w", encoding="utf-8") as f:
    json.dump({"omr_results": omr, "overrides": {"20260101": {"客观分": 40}},
               "students": students, "report_stats": {"layout": 3}}, f,
              ensure_ascii=False)

res = storage.cleanup_storage(scans, subjects_dir=subjects, days=3,
                              keep_english=True)
print(f"  清理统计：{ {k: v for k, v in res.items() if k != 'kept_dates'} }")
with open(rp, encoding="utf-8") as f:
    d = json.load(f)
print(f"  保留的录入记录数 = {len(d['omr_results'])}（期望 3）")
print(f"  保留的成绩表人数 = {len(d['students'])}（期望 3）")
print(f"  保留的考号 = {[s['考号'] for s in d['students']]}")
expect(len(d["omr_results"]) == 3, "录入记录保留 3 条")
expect(len(d["students"]) == 3,
       f"成绩表保留 3 人（旧写法会清成 0 人）")
expect([s["考号"] for s in d["students"]]
       == ["20260102", "20260103", "20260104"],
       "保留的正是未被删批次对应的 3 人")
expect(d["report_stats"] is None, "统计作废待重算")
expect("20260101" not in (d.get("overrides") or {}),
       "被删卡片的 overrides 一并清掉")

# 位置对应关系：录入 2 条（1 条过期 + 1 条保留），成绩表同序 2 人
omr2 = [omr[0], omr[1]]                       # 20260101 过期、20260102 保留
stus2 = [dict(students[0]), dict(students[1])]
with open(rp, "w", encoding="utf-8") as f:
    json.dump({"omr_results": omr2, "overrides": {},
               "students": stus2}, f, ensure_ascii=False)
storage.cleanup_storage(scans, subjects_dir=subjects, days=3)
with open(rp, encoding="utf-8") as f:
    d = json.load(f)
expect(len(d["students"]) == 1 and d["students"][0]["考号"] == "20260102",
       f"只删过期那行，保留行不动（剩 {len(d['students'])} 人）")

print()
print("=" * 72)
print("修复 7b：落盘改为「临时文件 + 原子替换」，失败不截断原文件")
print("=" * 72)


class _Boom:
    def __repr__(self):
        raise RuntimeError("boom")


p2 = os.path.join(root, "atomic.json")
with open(p2, "w", encoding="utf-8") as f:
    json.dump({"a": 1}, f)
try:
    storage._write_json_atomic(p2, {"a": _Boom()})
except Exception:
    pass
with open(p2, encoding="utf-8") as f:
    ok = json.load(f)
expect(ok == {"a": 1}, "写失败时原文件完好（未截断）")
expect(not os.path.exists(p2 + ".tmp"), "临时文件已清理")

shutil.rmtree(root, ignore_errors=True)

# ---------------------------------------------------------------- gui 合并
print()
print("=" * 72)
print("修复 8：「识别已保存图片」不再整体覆盖既有录入数据")
print("=" * 72)


class Stub:
    omr_results = []


stub = Stub()
stub.omr_results = [
    {"student_no": "001", "_img": "D:/scans/物理/b1/page_001.jpg",
     "choices": {"1": "A"}},
    {"student_no": "002", "_img": "D:/scans/物理/b2/page_001.jpg",
     "choices": {"1": "B"}},
]
new = [
    {"student_no": "001", "_img": "D:/scans/物理/b1/page_001.jpg",
     "choices": {"1": "C"}},      # 同一张原图重新识别 → 就地替换
    {"student_no": "003", "_img": "D:/scans/物理/b3/page_001.jpg",
     "choices": {"1": "A"}},      # 新原图 → 追加
]
merged, n_new, n_rep = MainApp._merge_results(stub, new)
print(f"  合并结果：共 {len(merged)} 条（新增 {n_new}、替换 {n_rep}）")
print(f"  考号序列 = {[r['student_no'] for r in merged]}")
expect(len(merged) == 3, "既有 2 条 + 新图 1 条 = 3 条（旧的会被抹成 1 条）")
expect([r["student_no"] for r in merged] == ["001", "002", "003"],
       "原顺序保留，新图追加在后")
expect(merged[0]["choices"]["1"] == "C",
       "同一张原图重新识别 → 就地替换（不产生重复行）")
expect(n_new == 1 and n_rep == 1, f"计数正确：新增 {n_new}、替换 {n_rep}")

# 空录入时也要能并入
stub.omr_results = []
merged2, n_new2, n_rep2 = MainApp._merge_results(stub, new)
expect(len(merged2) == 2 and n_new2 == 2,
       "空录入时全部作为新增并入")

print()
print("----")
if FAILS:
    print("FAIL %d 项" % len(FAILS))
    for f in FAILS:
        print("  - " + f)
    sys.exit(1)
print("全部通过")
