# -*- coding: utf-8 -*-
"""回归（2026-11-20）：选择题套准平移「逐行补读」。

背景：整块双读择优（v1.27.11）按 5 题聚合评分，块内个别题仍可能被
全局平移挪出涂点而静默判空——20261120 物理批 page_004 Q1 标称 0.495 /
平移 0.000，page_014 Q1 标称 0.534 / 平移 0。修复=最终读数该行判空、
另一侧有实质涂点时逐行补回，只补空行、不动已读出的行。

断言：
- page_004 Q1=C、page_014 Q1=D（补读救回）；
- 两页带「按标称坐标补读」旗标（不再静默）；
- page_007 Q8 仍读多涂 B/C/D（真多涂不被逐行补读误改）；
- 旧批 page_005（20261030）Q3=C（原整块双读择优未被破坏）。
缺 dist 批次数据时 SKIP。
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app import omr  # noqa: E402
from app.image_prep import looks_color, dropout_red  # noqa: E402

FAILS = []


def expect(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


BASE = os.path.join(ROOT, "dist", "流星阅卷", "data")
TPL_PATH = os.path.join(BASE, "templates", "物理课时练习卡.json")
BATCH = os.path.join(BASE, "scans", "物理", "20261120_082653")
SETTINGS = os.path.join(BASE, "subjects", "物理", "settings.json")
OLD_BATCH = os.path.join(BASE, "scans", "物理", "20261030_084737")
OLD_TPL = os.path.join(BASE, "templates", "通用课时练习卡.json")

if not (os.path.isdir(BATCH) and os.path.exists(TPL_PATH)):
    print("SKIP 逐行补读真实页断言（缺 dist 物理批存档）")
else:
    tpl = json.load(open(TPL_PATH, encoding="utf-8"))
    seg = json.load(open(SETTINGS, encoding="utf-8"))["objective_segments"]

    def run(path, template, segments):
        img = omr.load_image(path)
        drop = looks_color(img)
        if drop:
            img = dropout_red(img)
        return omr.recognize_card_autoflip(
            img, template, read_subjective=False, dropout=drop,
            segments=segments, faint_fallback=True, sub_ids=set(),
            stripes_fix=True)

    r4 = run(os.path.join(BATCH, "page_004.jpg"), tpl, seg)
    expect(r4["choices"].get(1) == "C", "page_004 Q1=C（逐行补读救回）")
    expect(any("按标称坐标补读" in f for f in r4["flags"]),
           "page_004 带「按标称坐标补读」旗标")

    r14 = run(os.path.join(BATCH, "page_014.jpg"), tpl, seg)
    expect(r14["choices"].get(1) == "D", "page_014 Q1=D（逐行补读救回）")
    expect(any("按标称坐标补读" in f for f in r14["flags"]),
           "page_014 带「按标称坐标补读」旗标")

    r7 = run(os.path.join(BATCH, "page_007.jpg"), tpl, seg)
    amb8 = r7["choice_ambiguous"].get(8) or []
    expect(set(amb8) == {"B", "C", "D"},
           "page_007 Q8 仍为 B/C/D 多涂（真多涂未被误改）：%s" % amb8)
    expect(set(r7["choice_ambiguous"].get(9) or []) == {"A", "D"},
           "page_007 Q9 仍为 A/D 多涂")

    if os.path.isdir(OLD_BATCH):
        old_tpl = json.load(open(OLD_TPL, encoding="utf-8"))
        old_seg = [{"start": 1, "end": 8, "type": "多选", "pts": 5.0, "partial": 3.0}]
        r5 = run(os.path.join(OLD_BATCH, "page_005.jpg"), old_tpl, old_seg)
        expect(r5["choices"].get(3) == "C",
               "旧批 page_005 Q3=C（原整块双读择优未被破坏）")
    else:
        print("SKIP 旧批双读择优断言（缺 20261030 批次）")

print("----")
if FAILS:
    print("FAIL %d 项" % len(FAILS))
    sys.exit(1)
print("全部通过")
