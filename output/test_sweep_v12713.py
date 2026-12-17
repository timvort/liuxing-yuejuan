# -*- coding: utf-8 -*-
"""v1.27.13 回归：选项区横杠连涂（一笔涂 AB/ABC）救援。

背景（用户反馈）：选项区连涂很常见——选 AB/ABC 直接一笔涂过去，墨量
在相邻格上几乎相等。既有链路两处容不下等墨连涂：行底噪会抬相对差门坎、
单格淡涂兜底（v1.14.0）要求 best 明显压过 second → 整题静默空白。
修复 = 空行连涂签名救援（>=2 相邻格各 >=0.10、两两比 <=1.8；圆采样认不
出再按整格矩形重采，下限 0.12），救出多格进 choice_ambiguous 走多选判
分并标 low_confidence。

测法：monkeypatch _bubble_ratio / _rect_ink_ratio 直接喂构造的格心比例
（图像合成调参不可控），精确验证救援分支与护栏；真实页对照需 dist 数据。
"""
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app import omr  # noqa: E402

FAILS = []


def expect(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


GD = {"origin_x": 0.1, "origin_y": 0.1, "step_x": 0.1, "step_y": 0.05,
      "radius": 0.02, "rows": 3, "cols": 4}
GRAY = np.full((200, 400), 230, np.uint8)


def _with_ratios(circ, rect=None, faint=True):
    """monkeypatch 采样函数跑 read_options_grid；circ/rect: {row: [4 值]}。"""
    orig_b, orig_r = omr._bubble_ratio, omr._rect_ink_ratio

    def fake_bubble(gray, cx, cy, r, inner=0.85, cap=170.0):
        row = int(round((cy / GRAY.shape[0] - GD["origin_y"]) / GD["step_y"]))
        col = int(round((cx / GRAY.shape[1] - GD["origin_x"]) / GD["step_x"]))
        vals = circ.get(row)
        return vals[col] if vals and 0 <= col < len(vals) else 0.0

    def fake_rect(gray, cx, cy, hw, hh, cap=170.0):
        if rect is None:
            return fake_bubble(gray, cx, cy, hw)
        row = int(round((cy / GRAY.shape[0] - GD["origin_y"]) / GD["step_y"]))
        col = int(round((cx / GRAY.shape[1] - GD["origin_x"]) / GD["step_x"]))
        vals = rect.get(row)
        return vals[col] if vals and 0 <= col < len(vals) else 0.0

    omr._bubble_ratio, omr._rect_ink_ratio = fake_bubble, fake_rect
    try:
        rows, _ = omr.read_options_grid(GRAY, GD, faint_fallback=faint)
    finally:
        omr._bubble_ratio, omr._rect_ink_ratio = orig_b, orig_r
    return rows


# 空行上等墨相邻双格（细杠圆采样各 0.09 够不着 0.10，矩形重采 0.16）→ 救 [A,B]
rows = _with_ratios({0: [0.09, 0.085, 0.01, 0.02]},
                    {0: [0.16, 0.15, 0.03, 0.04]})
expect(rows[0]["filled"] == [0, 1] and rows[0]["low_confidence"],
       "细杠 AB（圆不够、矩形够）-> %s low_conf=%s"
       % (rows[0]["filled"], rows[0]["low_confidence"]))
# 真实卡主场景：块内有强涂行把相对差门坎抬到 0.22，等墨双格 0.12/0.11
# 过不了正常路径（v1.14.0 也因 best≈second 拒救）→ 连涂签名救援 [A,B]
rows = _with_ratios({0: [0.12, 0.11, 0.02, 0.02],
                     1: [0.70, 0.02, 0.02, 0.02]})
expect(rows[0]["filled"] == [0, 1] and rows[0]["low_confidence"],
       "强行压门坎下的等墨双格 -> %s low_conf=%s"
       % (rows[0]["filled"], rows[0]["low_confidence"]))
# 圆采样可见的等墨双格：门坎宽松时正常路径直接读出（无旗标，读数正确）
rows = _with_ratios({0: [0.14, 0.13, 0.02, 0.02]})
expect(rows[0]["filled"] == [0, 1] and not rows[0]["low_confidence"],
       "等墨双格（门坎宽松）-> %s（正常路径，对照）" % rows[0]["filled"])
# 一笔涂 ABC（门坎宽松时同样正常路径读出）
rows = _with_ratios({0: [0.13, 0.14, 0.12, 0.02]})
expect(rows[0]["filled"] == [0, 1, 2] and not rows[0]["low_confidence"],
       "等墨三格 ABC -> %s（正常路径，对照）" % rows[0]["filled"])
# 全选项等墨（ABCD 全亮）= 错位帧/污渍伪签名，不救
rows = _with_ratios({0: [0.13, 0.12, 0.14, 0.11],
                     1: [0.70, 0.02, 0.02, 0.02]})
expect(rows[0]["filled"] == [] and not rows[0]["low_confidence"],
       "全选项等墨 -> 不救（伪签名护栏）")
# 相邻但墨量悬殊（2.5 倍）不算连涂：正常路径两格都过线 → [A] 进 choices
# + [A,B] 进 ambiguous（B 有墨是事实）
rows = _with_ratios({0: [0.30, 0.12, 0.01, 0.01]})
expect(rows[0]["best"] == 0 and 1 in rows[0]["filled"],
       "悬殊相邻格 -> best=A、B 入 filled（正常路径）")
# 空行（全 <0.10，矩形也 <0.12）不误救
rows = _with_ratios({0: [0.05, 0.04, 0.03, 0.02]}, {0: [0.06, 0.05, 0.04, 0.03]})
expect(rows[0]["filled"] == [] and rows[0]["best"] is None
       and not rows[0]["low_confidence"], "空行不误救")
# 正常强读多格（厚杠/正常多涂）不走救援、无 low_conf
rows = _with_ratios({0: [0.7, 0.65, 0.02, 0.02]})
expect(rows[0]["filled"] == [0, 1] and not rows[0]["low_confidence"],
       "强读双格 -> %s（正常路径，对照）" % rows[0]["filled"])

# ---- 真实页（缺 dist 批次数据时跳过）----
BASE = os.path.join(ROOT, "dist", "流星阅卷", "data")
BATCH = os.path.join(BASE, "scans", "物理", "20261030_084737")
if os.path.isdir(BATCH):
    import json
    TPL = json.load(open(os.path.join(BASE, "templates",
                                      "通用课时练习卡.json"), encoding="utf-8"))
    from app import omr as _omr
    img = _omr.load_image(os.path.join(BATCH, "page_001.jpg"))
    r = _omr.recognize_card_autoflip(img, TPL, read_subjective=False,
                                     faint_fallback=True)
    have = (set(int(k) for k, v in r["choices"].items() if v)
            | set(int(k) for k in r["choice_ambiguous"]))
    expect(have == set(range(1, 9)), "page_001 八题全覆盖（对照页无回归）")
else:
    print("SKIP 真实页断言（缺 dist 物理批存档）")

print("----")
if FAILS:
    print("FAIL %d 项" % len(FAILS))
    sys.exit(1)
print("全部通过")
