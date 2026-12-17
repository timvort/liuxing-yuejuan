# -*- coding: utf-8 -*-
"""物理课时练习卡模板生成 + 合成涂点端到端验证。
网格值 = 多方法实测收敛值（边沿梳/包络/1px剖面/分隔线链）。
输出 templates/物理课时练习卡.json + 叠图 + 合成卡识别结果。"""
import os
import sys
import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import cv2
import numpy as np
from app import omr, template as tmpl

CALIB = os.path.join(ROOT, "output", "phys_card_calib_20261104")
img = cv2.imdecode(np.fromfile(os.path.join(CALIB, "card_001.png"),
                               dtype=np.uint8), cv2.IMREAD_COLOR)
H, W = img.shape[:2]
gray = omr.to_gray(img)

# ---------- 实测网格（归一化） ----------
NO = dict(origin_x=0.6119, origin_y=0.1285, step_x=0.03923, step_y=0.01318)
CH_SY = 32.0 / H
CH = {  # 每块: (ox, oy)——origin 已含采样左移，真实框心 = origin - CH_DX
    "r1c1": (0.11405 - 6.0 / W, 357.6 / H), "r1c2": (0.29155 - 6.0 / W, 357.6 / H),
    "r1c3": (0.47240 - 6.0 / W, 357.6 / H),
    "r2c1": (0.11230 - 6.0 / W, 529.2 / H), "r2c2": (0.29130 - 6.0 / W, 529.2 / H),
    "r2c3": (0.47121 - 6.0 / W, 529.2 / H),
}
CH_SX = 0.02893
CH_DX = -6.0 / W   # 采样点左移6px：躲字母（幽灵实测 0.18，实涂 0.83+）
BAR = dict(origin_x=145.6 / W + 15.0 / W, step_x=62.86 / W)  # 采样点右移15px躲印刷数字（主判幽灵0.17-0.19，实涂0.96+）
BAR1_OY, BAR2_OY = 791.5 / H, 1612.5 / H  # 格心：x=500 竖扫实测（bar1 曾误锁标题文字）

def grid(g, rows, cols, r, **extra):
    d = dict(origin_x=round(g["origin_x"], 6), origin_y=round(g["origin_y"], 6),
             step_x=round(g["step_x"], 6),
             step_y=round(g.get("step_y", 0.0), 6),
             radius=r, rows=rows, cols=cols, page="front")
    d.update(extra)
    return d

t = tmpl.new_template("物理课时练习卡")
t["dpi"] = 300
t["auto_align"] = True
t["deskew_hint"] = True          # 外框常检不出（同通用卡），旋转兜底需要角提示
t["aligned_aspect"] = 1.4139     # v1.30.7：标定帧比例（1839x2600 原始桥接帧）。
# 两个用途：① dropout 通道外框误检时识别链按声明值回退（omr 外框误检守卫）；
# ② 真纸边纠偏后画布比例漂移（v1.26.0 机制）重采样回标定几何。
t["pages"] = ["front"]
t["grids"]["student_no"] = grid(NO, 10, 9, 0.00830,
                                value_axis="rows",
                                value_labels=["0", "1", "2", "3", "4", "5",
                                              "6", "7", "8", "9"])
t["grids"]["choices"] = [
    grid(dict(origin_x=ox, origin_y=oy, step_x=CH_SX, step_y=CH_SY),
         5, 4, 0.00450, options=["A", "B", "C", "D"],
         value_labels=["A", "B", "C", "D"],
         no_faint_rescue=True)  # v1.30.6：黑印卡关淡印救援（印刷在放宽阈值下必成墨且与真淡涂不可分）
    for key in ("r1c1", "r1c2", "r1c3", "r2c1", "r2c2", "r2c3")
    for ox, oy in (CH[key],)
]
for sid, oy in (("主观1", BAR1_OY), ("主观2", BAR2_OY)):
    t["sub_score_grids"][sid] = grid(
        dict(origin_x=BAR["origin_x"], origin_y=oy, step_x=BAR["step_x"]),
        1, 26, 0.00719, value_axis="cols",
        value_labels=["25", "24", "23", "22", "21", "20", "19", "18",
                      "17", "16", "15", "14", "13", "12", "11", "10",
                      "9", "8", "7", "6", "5", "4", "3", "2", "1", "0"])
# 作文区：上条底边(813)+5px 到 下条顶边(1590)-5px；下区到页底
t["essay_regions"]["主观1"] = dict(
    rect=[0.0591, round((813.0 + 5) / H, 4), 0.9526, round((1590.0 - 5) / H, 4)],
    page="front", max_score=25, answer="", problem="", rubric="", grade=True)
t["essay_regions"]["主观2"] = dict(
    rect=[0.0591, round((1635.0 + 5) / H, 4), 0.9526, 0.94],
    page="front", max_score=25, answer="", problem="", rubric="", grade=False)
t["score_scheme"] = {
    "objective_per_question": 1.0, "objective_points": {},
    "subjective_max": {"主观1": 25, "主观2": 25},
    "full_score": 30 * 1.0 + 25 + 25, "subjective_mode": "omr",
}

# reg_patch：本卡印刷参考块（考号+选择区+主观1条，同通用卡口径）
ok = omr.embed_reg_patch(t, gray, rect=[0.05, 0.09, 0.99, 0.32])
print("reg_patch 嵌入:", ok)

out = os.path.join(ROOT, "templates", "物理课时练习卡.json")
tmpl.save_template(t, out)
print("模板已保存:", out, "大小 %.1f KB" % (os.path.getsize(out) / 1024))

# ---------- 叠图 ----------
vis = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
def draw(g, r_norm, color=(0, 180, 0)):
    ox, oy = g["origin_x"] * W, g["origin_y"] * H
    sx, sy = g["step_x"] * W, g["step_y"] * H
    r = r_norm * min(W, H)
    rows, cols = g["rows"], g["cols"]
    for i in range(rows):
        for j in range(cols):
            p = (int(round(ox + j * sx)), int(round(oy + i * sy)))
            cv2.circle(vis, p, int(round(r)), color, 2)
            cv2.drawMarker(vis, p, (0, 0, 255), cv2.MARKER_CROSS, 5, 1)
draw(t["grids"]["student_no"], 0.00830)
for g in t["grids"]["choices"]:
    draw(g, 0.00450)
for g in t["sub_score_grids"].values():
    draw(g, 0.00719, color=(255, 120, 0))
zooms = {"fit_choices": (0.06, 0.125, 0.60, 0.27),
         "fit_no": (0.57, 0.10, 0.98, 0.27),
         "fit_bar1": (0.04, 0.27, 0.60, 0.32),
         "fit_bar2": (0.04, 0.60, 0.60, 0.65)}
for zname, (x1, y1, x2, y2) in zooms.items():
    c = vis[int(y1 * H):int(y2 * H), int(x1 * W):int(x2 * W)]
    s = min(2.0, 1800.0 / c.shape[1])
    c = cv2.resize(c, None, fx=s, fy=s, interpolation=cv2.INTER_CUBIC)
    okf, buf = cv2.imencode(".png", c)
    buf.tofile(os.path.join(CALIB, zname + ".png"))
okf, buf = cv2.imencode(".png", vis)
buf.tofile(os.path.join(CALIB, "final_overlay.png"))
print("叠图/放大图已写")

# ---------- 合成涂点卡 + 端到端识别 ----------
syn = img.copy()

def fill(cx, cy, rx, ry):
    cv2.ellipse(syn, (int(round(cx)), int(round(cy))),
                (int(rx), int(ry)), 0, 0, 360, (40, 40, 40), -1)

rng = np.random.RandomState(7)
# 考号 0130209126（左对齐 9 位）
no = "013020912"
g = t["grids"]["student_no"]
for j, ch in enumerate(no):
    i = int(ch)
    fill(g["origin_x"] * W + j * g["step_x"] * W,
         g["origin_y"] * H + i * g["step_y"] * H, 11, 9)
# 选择题：1-30 循环 ABCD；Q7 涂 A+C（多选→ambiguous）
opts = ["A", "B", "C", "D"]
answers = {q: opts[(q - 1) % 4] for q in range(1, 31)}
answers[7] = "AC"
for bi, g in enumerate(t["grids"]["choices"]):
    for i in range(5):
        q = bi * 5 + i + 1
        for j, opt in enumerate(opts):
            if opt in answers[q]:
                cx = (g["origin_x"] - CH_DX) * W + j * g["step_x"] * W
                cy = g["origin_y"] * H + i * g["step_y"] * H
                fill(cx + rng.randint(-2, 3), cy + rng.randint(-2, 3), 12, 8)
# 主观分：主观1=18，主观2=5
for sid, val in (("主观1", 18), ("主观2", 5)):
    g = t["sub_score_grids"][sid]
    j = g["value_labels"].index(str(val))
    fill(g["origin_x"] * W - 15.0 + j * g["step_x"] * W,
         g["origin_y"] * H, 18, 13)

okf, buf = cv2.imencode(".png", syn)
buf.tofile(os.path.join(CALIB, "synthetic_filled.png"))

res = omr.recognize_card(syn, t)
print("\n== 合成卡识别 ==")
print("考号:", repr(res["student_no"]), " 期望:", no)
got = res["choices"]
bad = [q for q in range(1, 31)
       if got.get(q) != (answers[q] if len(answers[q]) == 1 else None)]
print("选择题: %d/30 正确; 误读: %s" % (30 - len(bad), bad))
print("Q7(多涂AC):", got.get(7), "ambiguous:", res["choice_ambiguous"].get(7))
print("主观分:", res["sub_scores"], " ambiguous:", res.get("sub_ambiguous"))
print("flags:", res["flags"])
