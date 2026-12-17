# -*- coding: utf-8 -*-
"""v1.27.11 回归：印刷套准平移双读择优（_shift_template_grids 的 _reg_nom
快照 + _options_read_quality 证据量 + recognize_card 逐块双读）。

背景（2026-10-30 物理批 87 卡诊断）：相位相关套准给整页测单一平移，
纸张纵向拉伸页上「全页平均位移」对顶部题块不成立——page_005 印刷框在
标称位、全局 dy=-10px 把采样圈挪出涂点，Q3 读成 0.000 静默空白；同批
page_080 印刷真下移 21px，平移是救（退回标称反而丢 Q4）。修复=带套准
平移的选择题块按「标称」再读一遍，用识别器自己的证据量择优（差≥0.5
才改用标称并打旗标）；平移正确/无涂点时恒走平移（现状不变）。
中途否掉的两版聚合评分（格线均值/干净格计数）都被涂块大小与再分布
绑架，无法同时满足 page_081（5v4 该退）与 page_058 块1（5v3 该留），
勿回退到聚合指标方案。

测试项：
1. _shift_template_grids 打 _reg_nom 快照、原模板不被修改（合成模板）。
2. _options_read_quality 证据量：读出行多/峰值高者得分高，空块 0 分。
3. 真实问题页（需要 dist 批次数据，缺数据时跳过）：
   - page_005 第 3 题读出 C，且带「按标称坐标读数」旗标；
   - page_081 第 2 题读出 A；
   - page_080（真漂移页）1-8 题全读出、无改用标称旗标——双读不误杀
     真漂移页；
   - page_058 块1 保持平移读数（Q7='D'）——双读不误杀「标称伪优」页。
不含学生考号/姓名（题号与选项字母不属隐私）。
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app import omr  # noqa: E402

FAILS = []


def expect(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


# ---- 1) _reg_nom 快照（合成模板） ----
tpl = {
    "grids": {
        "choices": [
            {"origin_x": 0.10, "origin_y": 0.13, "step_x": 0.03,
             "step_y": 0.012, "radius": 0.006, "rows": 5, "cols": 4},
        ],
        "student_no": {"origin_x": 0.60, "origin_y": 0.13, "step_x": 0.038,
                       "step_y": 0.0135, "radius": 0.008, "rows": 10,
                       "cols": 9},
    },
    "sub_score_grids": {},
}
out = omr._shift_template_grids(tpl, 0.001, -0.002)
g = out["grids"]["choices"][0]
expect(abs(g["origin_y"] - (0.13 - 0.002)) < 1e-12, "平移后原点含 dy")
expect(g.get("_reg_nom") == {"origin_x": 0.10, "origin_y": 0.13},
       "_reg_nom 记录标称原点快照")
expect(tpl["grids"]["choices"][0].get("_reg_nom") is None,
       "原模板不带 _reg_nom、不被原地修改")

# ---- 2) 证据量 ----
def _row(best, ratio, filled):
    return {"best": best, "ratio": ratio, "filled": filled}

q_blank = omr._options_read_quality([_row(None, 0.0, [])])
q_one = omr._options_read_quality([_row(2, 0.89, [2])])
q_weak = omr._options_read_quality([_row(2, 0.45, [2])])
q_ambig = omr._options_read_quality([_row(None, 0.0, [1, 3])])
expect(q_blank == 0.0, "空行证据量 0")
expect(q_one > q_weak, "同一行峰值更高证据量更大")
expect(q_ambig > q_blank, "多涂行（无主导）仍计部分证据")

# ---- 3) 真实问题页（缺 dist 批次数据时跳过） ----
BASE = os.path.join(ROOT, "dist", "流星阅卷", "data")
BATCH = os.path.join(BASE, "scans", "物理", "20261030_084737")
SEG = [{"start": 1, "end": 8, "type": "多选", "pts": 5.0, "partial": 3.0}]
if not os.path.isdir(BATCH):
    print("SKIP 真实页断言（缺 dist 物理批存档）")
else:
    TPL = json.load(open(os.path.join(BASE, "templates", "通用课时练习卡.json"),
                         encoding="utf-8"))

    def run(page):
        img = omr.load_image(os.path.join(BATCH, page))
        return omr.recognize_card_autoflip(
            img, TPL, read_subjective=False, segments=SEG,
            faint_fallback=True)

    def blank_qs(res):
        have = set(int(k) for k, v in res["choices"].items() if v)
        have |= set(int(k) for k in res["choice_ambiguous"])
        return sorted(q for q in range(1, 9) if q not in have)

    r5 = run("page_005.jpg")
    expect(blank_qs(r5) == [], "page_005 八题全读出（原缺 Q3）")
    expect(r5["choices"].get(3) == "C", "page_005 Q3=C（双读择优救回）")
    expect(any("按标称坐标读数" in f for f in r5["flags"]),
           "page_005 带「按标称坐标读数」旗标（不再静默）")

    r81 = run("page_081.jpg")
    expect(blank_qs(r81) == [] and r81["choices"].get(2) == "A",
           "page_081 八题全读出且 Q2=A（原缺 Q2）")

    r80 = run("page_080.jpg")
    expect(blank_qs(r80) == [], "page_080 八题全读出（真漂移页未被误杀）")
    expect(not any("按标称坐标读数" in f for f in r80["flags"]),
           "page_080 无改用标称旗标（平移对真漂移页照常应用）")

    r58 = run("page_058.jpg")
    expect(r58["choices"].get(7) == "D",
           "page_058 Q7=D（标称伪优页保持平移读数）")

print("----")
if FAILS:
    print("FAIL %d 项" % len(FAILS))
    sys.exit(1)
print("全部通过")
