# -*- coding: utf-8 -*-
"""「通用课时练习卡」模板最终构建 + 端到端验证。

全部坐标来自对空白卡照片(1267x1753)的实测（红色掩码投影/连通域/字形格点拟合）：
  考号   9列x10行  列 c0=773.3 step=49.07 | 行 r0=237 step=23.44（0在上, 红字, 粉底2/4/6/8列）
  选择题 45题 = 3横带 x 3竖块 x 5题 x 4选项(ABCD 红字红括号)
         带行 y0=251/368/487 step≈21.7 | 块选项 x0=150.3/375.8/602.2 step≈36.1
  分数条 2条 全卡宽 26格 0左→25右 数字印格内
         strip1 y=654 c0=91.9 step=43.42 | strip2 y=1163 c0=101.3 step=42.97
  主观1 答题区 y 682-858 (分数条1下方)  | 主观2 答题区 y 918-1692 (含分数条2)
"""
import sys
import numpy as np
import cv2

sys.path.insert(0, r"C:\Users\Tim\Desktop\脚本\本地阅卷")
from app import omr, template as tmpl

IMG = r"C:\Users\Tim\Desktop\通用答题卡.jpg"
OUT = r"C:\Users\Tim\Desktop\脚本\本地阅卷\output"
TPL_JSON = r"C:\Users\Tim\Desktop\脚本\本地阅卷\templates\通用课时练习卡.json"

img = omr.load_image(IMG)
H, W = img.shape[:2]

# ---------------- 考号 ----------------
NO = {
    "origin_x": 773.3, "origin_y": 237.0,
    "step_x": 49.07, "step_y": 23.44,
    "radius": 8.0, "rows": 10, "cols": 9,
    "value_axis": "rows", "value_labels": [str(i) for i in range(10)],
    "page": "front", "_pixel_mode": True,
}

# ---------------- 选择题 ----------------
BANDS = [(251.0, 21.75), (368.0, 21.75), (487.0, 21.5)]   # (y0, dy)
BLOCKS = [(150.3, 36.13), (375.8, 36.07), (602.2, 36.23)]  # (xA, dx)
choice_blocks = []
for y0, dy in BANDS:
    for x0, dx in BLOCKS:
        choice_blocks.append({
            "origin_x": x0, "origin_y": y0,
            "step_x": dx, "step_y": dy,
            "radius": 6.5, "rows": 5, "cols": 4,
            "options": ["A", "B", "C", "D"],
            "value_labels": ["A", "B", "C", "D"],
            "page": "front", "_pixel_mode": True,
        })
choice_blocks.sort(key=lambda g: (g["origin_y"], g["origin_x"]))

# ---------------- 分数条 ----------------
STRIP1 = {
    "origin_x": 91.9, "origin_y": 654.0,
    "step_x": 43.42, "step_y": 0.0,
    "radius": 7.0, "rows": 1, "cols": 26,
    "value_axis": "cols", "value_labels": [str(i) for i in range(26)],
    "page": "front", "_pixel_mode": True,
}
STRIP2 = {
    "origin_x": 101.3, "origin_y": 1163.0,
    "step_x": 42.97, "step_y": 0.0,
    "radius": 7.0, "rows": 1, "cols": 26,
    "value_axis": "cols", "value_labels": [str(i) for i in range(26)],
    "page": "front", "_pixel_mode": True,
}

# ---------------- 组装 ----------------
t = tmpl.new_template("通用课时练习卡")
t["dpi"] = 300
t["pages"] = ["front"]
t["grids"]["student_no"] = NO
t["grids"]["choices"] = choice_blocks
t["sub_score_grids"]["主观1"] = STRIP1
t["sub_score_grids"]["主观2"] = STRIP2
t["essay_regions"]["主观1"] = {
    "rect": [70.0, 682.0, 1230.0, 858.0], "max_score": 25,
    "answer": "", "page": "front", "_pixel_mode": True}
t["essay_regions"]["主观2"] = {
    "rect": [70.0, 918.0, 1230.0, 1692.0], "max_score": 25,
    "answer": "", "page": "front", "_pixel_mode": True}
t["score_scheme"]["subjective_mode"] = "llm"
t["score_scheme"]["subjective_max"] = {"主观1": 25, "主观2": 25}
t["score_scheme"]["objective_per_question"] = 1.0

tmpl.normalize_pixel_grids(t, W, H)
tmpl.save_template(t, TPL_JSON)
print(f"模板已保存: {TPL_JSON}")

# ---------------- 叠加验证图 ----------------
vis = img.copy()
scale = min(W, H)
g = t["grids"]["student_no"]
for j in range(g["cols"]):
    for i in range(g["rows"]):
        cv2.circle(vis, (int(g["origin_x"]*W + j*g["step_x"]*W),
                         int(g["origin_y"]*H + i*g["step_y"]*H)),
                   int(g["radius"]*scale)+3, (255, 0, 0), 1)
for blk in t["grids"]["choices"]:
    for i in range(blk["rows"]):
        for j in range(blk["cols"]):
            cv2.circle(vis, (int(blk["origin_x"]*W + j*blk["step_x"]*W),
                             int(blk["origin_y"]*H + i*blk["step_y"]*H)),
                       int(blk["radius"]*scale)+3, (0, 180, 0), 1)
for sid in ("主观1", "主观2"):
    s = t["sub_score_grids"][sid]
    for j in range(s["cols"]):
        cv2.circle(vis, (int(s["origin_x"]*W + j*s["step_x"]*W),
                         int(s["origin_y"]*H)),
                   int(s["radius"]*scale)+3, (0, 0, 255), 1)
for sid, reg_ in t["essay_regions"].items():
    x1, y1, x2, y2 = reg_["rect"]
    cv2.rectangle(vis, (int(x1*W), int(y1*H)), (int(x2*W), int(y2*H)),
                  (255, 0, 255), 2)
    cv2.putText(vis, sid, (int(x1*W)+4, int(y1*H)+26),
                cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255, 0, 255), 2)
omr.save_image(OUT + "/tpl_overlay.png", vis)
print(f"叠加验证图: {OUT}\\tpl_overlay.png")

# ---------------- 合成涂卡 + 生产路径识别（recognize_card 全链路） ----------------
TEST_STU = "123456789"
TEST_CHOICES = {1: "A", 2: "B", 7: "C", 15: "D", 16: "A", 22: "B",
                30: "D", 31: "A", 38: "C", 45: "D"}
TEST_SUB = {"主观1": 12, "主观2": 25}

test = img.copy()
def fill(x, y, r):
    cv2.circle(test, (int(x), int(y)), int(r * 0.8), (55, 55, 55), -1)

g = t["grids"]["student_no"]
for col, ch in enumerate(TEST_STU):
    fill(g["origin_x"]*W + col*g["step_x"]*W,
         g["origin_y"]*H + int(ch)*g["step_y"]*H, g["radius"]*scale)
qno = 0
for blk in choice_blocks:
    for i in range(5):
        qno += 1
        opt = TEST_CHOICES.get(qno)
        if opt:
            j = "ABCD".index(opt)
            fill(blk["origin_x"]*W + j*blk["step_x"]*W,
                 blk["origin_y"]*H + i*blk["step_y"]*H, blk["radius"]*scale)
for sid, score in TEST_SUB.items():
    s = t["sub_score_grids"][sid]
    j = s["value_labels"].index(str(score))
    fill(s["origin_x"]*W + j*s["step_x"]*W, s["origin_y"]*H, s["radius"]*scale)
omr.save_image(OUT + "/tpl_test_filled.png", test)

result = omr.recognize_card(test, t, debug_dir=None)  # 生产同款路径（含自动对齐）
got_stu = result["student_no"]
got_choices = result["choices"]
got_sub = {k: v for k, v in result["sub_scores"].items() if v is not None}

print("\n===== 端到端识别验证（omr.recognize_card 生产路径）=====")
ok1 = got_stu == TEST_STU
print(f"考号:   期望 {TEST_STU}  识别 {got_stu!r}  {'✓' if ok1 else '✗'}")
miss = {q: o for q, o in TEST_CHOICES.items() if got_choices.get(q) != o}
extra = {q: o for q, o in got_choices.items() if TEST_CHOICES.get(q) != o}
ok2 = not miss and not extra
print(f"选择题: 期望 {len(TEST_CHOICES)} 题正确  识别 {len(got_choices)} 题  "
      f"{'✓' if ok2 else '✗'}")
if miss:
    print(f"   漏/错: {miss}")
if extra:
    print(f"   多出: {extra}")
ok3 = got_sub == TEST_SUB
print(f"主观分: 期望 {TEST_SUB}  识别 {got_sub}  {'✓' if ok3 else '✗'}")
print(f"flags: {result['flags']}")
print("\n总结:", "全部通过 ✓" if (ok1 and ok2 and ok3) else "存在失败项 ✗")
