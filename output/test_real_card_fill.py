# -*- coding: utf-8 -*-
"""离线端到端：在旧机器留下的真实扫描图(scans/模板扫描_test.png)上
按模板坐标程序化涂点（模拟学生用笔涂卡），再走完整识别链路验证。
无需扫描仪、无需实体答题卡。

模板 JSON 里存的是归一化坐标(0~1)，识别时乘以图宽高；涂点同理。
"""
import os
import sys
import numpy as np
import cv2

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app import omr, template as tmpl

IMG = os.path.join(ROOT, "scans", "模板扫描_test.png")
TPL = os.path.join(ROOT, "templates", "存档", "通用课时练习卡.json")

img = omr.load_image(IMG)
t = tmpl.load_template(TPL)
H, W = img.shape[:2]


def fill(grid, row, col):
    cx = (grid["origin_x"] + col * grid["step_x"]) * W
    cy = (grid["origin_y"] + row * grid["step_y"]) * H
    r = max(3, int(grid["radius"] * min(W, H) * 0.85))
    cv2.circle(img, (int(round(cx)), int(round(cy))), r, (40, 40, 40), -1)


# ---- 构造"涂好的卡"：考号 20260001，第1/2题涂A、第3题涂C，主观1=12 分 ----
no = t["grids"]["student_no"]
for col_i, ch in enumerate("20260001"):
    fill(no, int(ch), col_i)          # value_axis=rows：行=数字

ch_blocks = t["grids"]["choices"]
opt_row = {"A": 0, "B": 1, "C": 2, "D": 3}
plan = {1: "A", 2: "A", 3: "C"}       # 每块 5 题竖排
for q, ans in plan.items():
    blk, row_in = divmod(q - 1, 5)
    fill(ch_blocks[blk], row_in, opt_row[ans])

fill(t["sub_score_grids"]["主观1"], 0, 12)  # 分数条横条：第12格=12分

out_img = os.path.join(ROOT, "output", "selftest", "real_card_filled.png")
omr.save_image(out_img, img)

res = omr.recognize_card(omr.load_image(out_img), t, page_name="real_filled")
print("考号:", repr(res["student_no"]), "(期望 20260001)")
for q, ans in plan.items():
    print(f"第{q}题: {res['choices'].get(q)} (期望 {ans})")
print("主观1:", res["sub_scores"].get("主观1"), "(期望 12)")

ok = (res["student_no"] == "20260001"
      and all(res["choices"].get(q) == a for q, a in plan.items())
      and res["sub_scores"].get("主观1") == 12)
print("✅ 真实扫描图离线端到端通过" if ok else "❌ 有识别错误")
