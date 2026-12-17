# -*- coding: utf-8 -*-
"""v1.32.0 异常卡重读回归：重号/单张班 → 多偏移重读 → 本班缺考号。"""
import json
import os
import sys

import numpy as np
import cv2

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app import card_reread, grading, omr  # noqa: E402

FAILS = []


def expect(ok, msg):
    if not ok:
        FAILS.append(msg)
    print(("PASS  " if ok else "FAIL  ") + msg)


class Roster:
    def __init__(self, rows):
        self.rows = rows


def r(no, cls, name=None):
    return {no: {"姓名": name or no, "班级": cls}}


print("=" * 72)
print("v1.32.0 异常卡重读")
print("=" * 72)

# ---- 1. 主要班级 / 缺考号 / 异常目标识别 ----
roster = Roster({})
for n, c in [("000642001", "20班"), ("000642002", "20班"),
             ("000642003", "20班"), ("000642021", "21班")]:
    roster.rows.update(r(n, c))
results = [
    {"student_no": "000642001", "_img": "a"},
    {"student_no": "000642001", "_img": "b"},   # 重号（其中一张多半读错）
    {"student_no": "000642021", "_img": "c"},   # 21班只有 1 张
]
info = card_reread.analyze_targets(results, roster)
expect(info["main_class"] == "20班", f"主要班级=20班（实得 {info['main_class']}）")
expect(info["absent"] == ["000642002", "000642003"],
       f"缺考号=[002,003]（实得 {info['absent']}）")
expect(set(info["targets"]) == {0, 1, 2},
       f"重号两张 + 单张班一张都进待核查（实得 {sorted(info['targets'])}）")
expect("重复" in info["targets"][1] and "仅1张" in info["targets"][2],
       f"触发原因正确（{info['targets']}）")

# ---- 2. 自动改号：只改一张，另一张重号卡不动；新号需是缺考号 ----
def fake_reader_auto(img, tpl, expected, old):
    return {"ok": True, "auto_no": "000642003" if img == "b" else "",
            "near": [], "read_no": old, "debug": {"orig_score": 1.0,
                                                   "best_score": 3.4}}


info, changes, notes = card_reread.rerecognize_abnormal(
    results, roster, {"grids": {}}, do_read=fake_reader_auto)
expect(len(changes) == 1 and changes[0]["idx"] == 1,
       f"只自动改第 2 张卡（changes={changes}）")
expect(results[1]["student_no"] == "000642003", "第 2 张卡已改为缺考号")
expect(results[0]["student_no"] == "000642001", "重号的另一张卡保持原号")
expect("异常卡重读" in "".join(results[1]["flags"]), "改号卡带核对旗标")

# ---- 3. 只接近缺考号：绝不自动改，只提示人工 ----
results2 = [{"student_no": "000642001", "_img": "x"},
            {"student_no": "000642001", "_img": "y"}]   # 重号 → 进核查
roster2 = Roster(dict(roster.rows))
roster2.rows["000642003"] = {"姓名": "缺考", "班级": "20班"}


def fake_reader_near(img, tpl, expected, old):
    return {"ok": True, "auto_no": "", "near": [("000642003", 1)],
            "read_no": old, "debug": {}}


info2, ch2, nt2 = card_reread.rerecognize_abnormal(
    results2, roster2, {"grids": {}}, do_read=fake_reader_near)
expect(not ch2 and len(nt2) >= 1, f"接近缺考号不自动改，只提示（{nt2}）")
expect(all(r["student_no"] == "000642001" for r in results2), "两张卡学号均未被改动")
expect(any("请人工核对" in f for r in results2 for f in r.get("flags", [])),
       "带人工核对旗标")

# ---- 4. 真实图像：多偏移重读能把错号纠正到缺考号 ----
tpl_path = os.path.join(ROOT, "templates", "物理课时练习卡.json")
with open(tpl_path, encoding="utf-8") as f:
    tpl = json.load(f)
tpl["student_no_prefix"] = "00064"
grid = tpl["grids"]["student_no"]
W, H = 2100, 2970
img = np.full((H, W, 3), 255, dtype=np.uint8)
true_no = "000642046"
for col, ch in enumerate(true_no):
    if col < len(tpl["student_no_prefix"]):
        continue                         # 前缀免识别位不涂也无妨
    cx = int(grid["origin_x"] * W + col * grid["step_x"] * W)
    cy = int(grid["origin_y"] * H + int(ch) * grid["step_y"] * H)
    rr = int(grid["radius"] * min(W, H)) - 4
    cv2.circle(img, (cx, cy), rr, (0, 0, 0), -1)
base = omr.recognize_card(img, tpl, skip_align=True, read_subjective=False,
                          return_aligned=True)
gray = base.pop("_aligned_gray")
auto, near, dbg = card_reread.strict_candidates(
    gray, tpl, ["000642046", "000642047"], original_no="000642045")
expect(auto == "000642046", f"严格重读命中缺考号（auto={auto}, {dbg}）")
expect(dbg["readings"] == 27, f"确实跑了 9行×3列=27 次多偏移读数（{dbg['readings']}）")

print()
if FAILS:
    print("FAIL %d 项" % len(FAILS))
    for f in FAILS:
        print("  - " + f)
    sys.exit(1)
print("ALL PASS")
