# -*- coding: utf-8 -*-
"""v2.4.0 回归：选择题「标称/平移双读」的涂点格数闸门。

2026-12-02 物理批（108 页）根因：印刷套准平移后，标称网格常偏半行，
读歪的一侧会把上一行涂点的墨摊到下一行、冒出幽灵格，总证据量反而
超过正确的平移读数，旧「证据量+0.5 择优」被骗，第 2 题整题读成
第 1 题内容（page_025 实为 AD/BC，旧规则读成第 2 题 ABD）。
修复后：只有标称读数涂点总格数严格更少、且证据量不弱时才翻盘，
其余（含打平）保持平移读数。

用真实存档卡验证；存档过了保留期就 SKIP（退出码 0）。
"""
import io
import json
import os
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                              errors="replace")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app import omr

data = os.path.join(ROOT, "dist", "流星阅卷", "data")
tpl_path = os.path.join(data, "templates", "通用课时练习卡.json")
img_path = os.path.join(data, "scans", "物理", "20261202_103847",
                        "page_025.jpg")
if not (os.path.exists(tpl_path) and os.path.exists(img_path)):
    print("SKIP  存档卡不在（保留期满已清理），跳过")
    sys.exit(0)

with open(tpl_path, encoding="utf-8") as f:
    tpl = json.load(f)

img = omr.load_image(img_path)
res = omr.recognize_card_autoflip(img, tpl, read_subjective=False,
                                  dropout=True)


def letters(q):
    s = set()
    amb = (res.get("choice_ambiguous") or {}).get(q) or []
    if isinstance(amb, str):
        amb = list(amb)
    s |= set(amb)
    ch = (res.get("choices") or {}).get(q)
    if ch:
        s.add(ch if isinstance(ch, str) else ch[0])
    return s


q1, q2 = letters(1), letters(2)
assert q1 == {"A", "D"}, "第1题应为 AD，实际 %s" % "".join(sorted(q1))
assert q2 == {"B", "C"}, ("第2题应为 BC（旧规则错读成 ABD 的幽灵格"
                          "场景），实际 %s" % "".join(sorted(q2)))
print("PASS  双读闸门：page_025 第1题 AD、第2题 BC（未被错位读数顶替）")
