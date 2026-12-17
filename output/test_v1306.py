# -*- coding: utf-8 -*-
"""v1.30.6 回归：黑印卡模板可声明 no_faint_rescue 关掉淡印救援。

背景（2026-11-05 通用卡模板审计）：淡印救援的放宽阈值（cap 212/230）在
黑印卡上必然读到印刷字母/数字——物理卡空白真扫出 2 个幽灵 best、通用卡
黑白化模拟空块出 15 题幽灵重涂。且印刷行向量与「真淡涂同选项连答」
不可分（学生卡 Q21-25/36-40 连答 B 行向量彼此差 <0.04，救援是真答案的
唯一来源）→ 行均匀守卫方案否决，改为模板级开关：黑印模板声明
no_faint_rescue，红印卡默认不变。

跑法：venv-TIM-WORK/Scripts/python.exe output/test_v1306.py
  1) 黑白化真卡：普通模板空块出幽灵（有效性与审计一致），
     no_faint_rescue 模板零新增幽灵（开关在真实数据上生效）；
  2) 红印卡救援保留：全白卡单行真淡涂 / 同选项连答 5 行淡涂都救出
     （v1.30.5 行为不变，含被否决守卫曾误杀的连答场景）；
  3) 真扫回归：学生卡实扫_1（红印）读数与 v1.30.5 基线一致；
     黑白化模拟卡无静默差异（差异全部带重涂/低置信旗标，接受不变）；
  4) 物理卡（已声明开关）回归：空白真扫零幽灵 + 合成涂点全对。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import cv2
import numpy as np

FAILS = []


def expect(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


from vutil import v_at_least  # noqa: E402
from app import __version__  # noqa: E402
expect(v_at_least(__version__, "1.30.11"),
           f"版本号 = 1.30.11（实际 {__version__}）")

from app import omr, template as tmpl  # noqa: E402

t_gen = tmpl.load_template(os.path.join(ROOT, "templates", "通用课时练习卡.json"))
W, H = 3614, 4992
FAINT_GRAY = 195    # 真淡涂：cap170 阈值外、救援 cap230 内


def with_opt_out(t):
    import copy
    t2 = copy.deepcopy(t)
    for gd in t2["grids"]["choices"]:
        gd["no_faint_rescue"] = True
    return t2


def cell_xy(gd, i, j):
    return (int(gd["origin_x"] * W + j * gd["step_x"] * W),
            int(gd["origin_y"] * H + i * gd["step_y"] * H))


# ---- 1) 黑白化真卡：普通模板 vs 开关模板 ----
img_red = omr.load_image(os.path.join(ROOT, "scans", "学生卡实扫_1.png"))
r_red = omr.recognize_card(img_red, t_gen)
gray = cv2.cvtColor(img_red, cv2.COLOR_BGR2GRAY).astype(np.float32)
mask = (gray >= 205) & (gray <= 245)
sim = gray.copy()
sim[mask] = 172 + (gray[mask] - 205) / 40.0 * 33.0
img_blk = cv2.cvtColor(np.clip(sim, 0, 255).astype(np.uint8),
                       cv2.COLOR_GRAY2BGR)
r_blk = omr.recognize_card(img_blk, t_gen)
r_blk_opt = omr.recognize_card(img_blk, with_opt_out(t_gen))


def new_ghosts(r_base, r_cmp):
    return [q for q in range(16, 46)
            if (q in r_cmp["choices"] and q not in r_base["choices"])
            or (q in r_cmp["choice_ambiguous"]
                and q not in r_base["choice_ambiguous"])]


g_plain = new_ghosts(r_red, r_blk)
g_opt = new_ghosts(r_red, r_blk_opt)
expect(len(g_plain) >= 5,
       f"黑白化普通模板空块出幽灵（{len(g_plain)} 个：审计基线 15）")
expect(not g_opt,
       f"no_faint_rescue 模板零新增幽灵（开关生效，普通模板 {len(g_plain)} 个）")
expect(r_blk_opt["student_no"] == r_red["student_no"], "开关模板考号不变")

# ---- 2) 红印卡救援保留（白卡无印刷）----
g41 = t_gen["grids"]["choices"][8]          # 第 9 块 = Q41-45
img = np.full((H, W, 3), 245, dtype=np.uint8)
g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
cx, cy = cell_xy(g41, 0, 0)
cv2.ellipse(g, (cx, cy), (18, 12), 0, 0, 360, FAINT_GRAY, -1)
r = omr.recognize_card(cv2.cvtColor(g, cv2.COLOR_GRAY2BGR), t_gen)
expect(r["choices"].get(41) == "A",
       f"单行真淡涂仍救出（Q41={r['choices'].get(41)}，105819 口径）")

img = np.full((H, W, 3), 245, dtype=np.uint8)
g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
rng = np.random.RandomState(5)
for i in range(5):                           # Q41-45 连答 B（诊断实测场景）
    cx, cy = cell_xy(g41, i, 1)
    cv2.ellipse(g, (cx + rng.randint(-2, 3), cy + rng.randint(-2, 3)),
                (18, 12), 0, 0, 360, FAINT_GRAY + rng.randint(-2, 2), -1)
r = omr.recognize_card(cv2.cvtColor(g, cv2.COLOR_GRAY2BGR), t_gen)
got = [q for q in range(41, 46) if r["choices"].get(q) == "B"]
expect(len(got) == 5,
       f"同选项连答 5 行淡涂全救出（{got}，被否决守卫曾误杀此场景）")

# ---- 3) 真扫回归 ----
nch = len([q for q, a in r_red["choices"].items() if a])
expect(r_red["student_no"] == "000642043", f"考号 = {r_red['student_no']}")
expect(nch == 21, f"客观作答 {nch} 题（v1.30.5 基线 21）")
expect(len(r_red["choice_ambiguous"]) == 8,
       f"重涂 {len(r_red['choice_ambiguous'])} 题（基线 8）")
expect(r_red["sub_scores"] == {"主观1": 2, "主观2": None},
       f"主观 = {r_red['sub_scores']}")

# 黑白化（普通模板）：无静默差异（所有差异题都带重涂或低置信旗标）
silent = []
for q in set(r_red["choices"]) | set(r_blk["choices"]):
    if r_red["choices"].get(q) != r_blk["choices"].get(q):
        if q not in r_blk["choice_ambiguous"] \
                and q not in (r_blk.get("low_confidence") or []):
            silent.append(q)
expect(not silent, f"黑白化无静默差异（幽灵全部带旗标；静默 {silent}）")

# ---- 4) 物理卡（已声明 no_faint_rescue）回归 ----
t_phy = tmpl.load_template(os.path.join(ROOT, "templates", "物理课时练习卡.json"))
expect(all(gd.get("no_faint_rescue") for gd in t_phy["grids"]["choices"]),
       "物理模板 6 个选择块均声明 no_faint_rescue")
CALIB = os.path.join(ROOT, "output", "phys_card_calib_20261104")
img_phy = cv2.imdecode(np.fromfile(os.path.join(CALIB, "card_001.png"),
                                   dtype=np.uint8), cv2.IMREAD_COLOR)
r_blank = omr.recognize_card(img_phy, t_phy)
expect(not r_blank["choices"] and not r_blank["choice_ambiguous"],
       "物理卡空白真扫零幽灵（v1.30.5 有 2 个）")
expect(r_blank["sub_scores"] == {"主观1": None, "主观2": None},
       f"物理卡空白主观全空（{r_blank['sub_scores']}）")

# 合成涂点：考号 + 30 题 + 主观 18/5（真实框心，非偏移后的采样点）
rng = np.random.RandomState(7)
syn = img_phy.copy()


def fill(cx, cy, rx, ry):
    cv2.ellipse(syn, (int(round(cx)), int(round(cy))),
                (int(rx), int(ry)), 0, 0, 360, (40, 40, 40), -1)


no = "013020912"
g_no = t_phy["grids"]["student_no"]
H2, W2 = syn.shape[:2]
for j, ch in enumerate(no):
    fill(g_no["origin_x"] * W2 + j * g_no["step_x"] * W2,
         g_no["origin_y"] * H2 + int(ch) * g_no["step_y"] * H2, 11, 9)
opts = ["A", "B", "C", "D"]
answers = {q: opts[(q - 1) % 4] for q in range(1, 31)}
answers[7] = "AC"
CH_DX = 6.0 / W2          # 物理模板采样点左移 6px，真实框心 = origin + 6px
for bi, gg in enumerate(t_phy["grids"]["choices"]):
    for i in range(5):
        q = bi * 5 + i + 1
        for j, opt in enumerate(opts):
            if opt in answers[q]:
                fill((gg["origin_x"] + CH_DX) * W2 + j * gg["step_x"] * W2
                     + rng.randint(-2, 3),
                     gg["origin_y"] * H2 + i * gg["step_y"] * H2
                     + rng.randint(-2, 3), 12, 8)
for sid, val in (("主观1", 18), ("主观2", 5)):
    gg = t_phy["sub_score_grids"][sid]
    j = gg["value_labels"].index(str(val))
    fill(gg["origin_x"] * W2 - 15.0 + j * gg["step_x"] * W2,
         gg["origin_y"] * H2, 18, 13)
r_syn = omr.recognize_card(syn, t_phy)
expect(r_syn["student_no"] == no, f"物理合成考号 = {r_syn['student_no']}")
bad = [q for q in range(1, 31)
       if r_syn["choices"].get(q) != (answers[q] if len(answers[q]) == 1
                                      else None)]
expect(not bad, f"物理合成选择题 30/30（误读 {bad}）")
expect(r_syn["choice_ambiguous"].get(7) == ["A", "C"],
       f"Q7 多涂进重涂（{r_syn['choice_ambiguous'].get(7)}）")
expect(r_syn["sub_scores"] == {"主观1": 18, "主观2": 5},
       f"物理合成主观 = {r_syn['sub_scores']}")

print()
if FAILS:
    print("FAIL %d 项:" % len(FAILS))
    for f in FAILS:
        print("  -", f)
    sys.exit(1)
print("ALL PASS")
