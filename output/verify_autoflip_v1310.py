# -*- coding: utf-8 -*-
"""v1.31.0 倒卡自动翻身触发条件回归（不依赖扫描仪/真实批次）。

背景：旧 autoflip 要求「考号空 AND 涂点过少」同时成立才翻转——倒着交
的卡只要涂了 3 题以上就不算少涂，永远不翻身。v1.31.0 改成「考号空 OR
涂点过少」即尝试翻转，且只在翻转后读出考号时采纳（倒卡确定证据），
避免误伤少涂卡/空白卡。

这里用 monkeypatch 替换 recognize_card，精确构造四种输入，验证分支。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import numpy as np
from app import omr


def expect(cond, msg):
    if not cond:
        raise AssertionError(msg)
    print("  ✓", msg)


orig = omr.recognize_card
img = np.zeros((10, 10), dtype=np.uint8)   # 内容无所谓，recognize_card 被替换

# 计数器 + 按「第几次调用」返回结果
state = {"n": 0, "seq": []}


def fake(no_flags, no, nmarks=0):
    def _f(im, tpl, **kw):
        state["n"] += 1
        idx = state["n"]
        flags = list(no_flags)
        if "no" in no:
            flags.append(omr._WASTE_NO_MARK)
        if "few" in no:
            flags.append(omr._WASTE_FEW_MARK)
        return {"student_no": no if isinstance(no, str) else "",
                "choices": {q: "A" for q in range(1, nmarks + 1)},
                "choice_ambiguous": {}, "flags": flags}
    return _f


def run(fake_recognize):
    state["n"] = 0
    omr.recognize_card = fake_recognize
    try:
        return omr.recognize_card_autoflip(img, {}, page_name="t")
    finally:
        omr.recognize_card = orig


print("-- v1.31.0 autoflip 触发条件 --")

# 场景1：正常卡（有考号、涂点多）→ 只调 1 次，不翻
r = run(fake([], "000642001", nmarks=10))
expect(state["n"] == 1 and r["student_no"] == "000642001",
       "正常卡：不触发翻转（识别 1 次）")

# 场景2：★倒卡涂点多（考号空、涂点多）——旧版永不翻，新版必须翻并采纳
# 第一次：考号空 + 涂点多(8题) → 只有 no 信号；第二次翻转后读出考号
seq_calls = {"n": 0}


def fake_flip_many(im, tpl, **kw):
    seq_calls["n"] += 1
    if seq_calls["n"] == 1:
        return {"student_no": "", "choices": {q: "A" for q in range(1, 9)},
                "choice_ambiguous": {},
                "flags": [omr._WASTE_NO_MARK]}   # has_no=True, has_few=False
    return {"student_no": "000642043", "choices": {}, "choice_ambiguous": {},
            "flags": []}


state["n"] = 0
omr.recognize_card = fake_flip_many
try:
    r = omr.recognize_card_autoflip(img, {}, page_name="t")
finally:
    omr.recognize_card = orig
expect(r["student_no"] == "000642043" and r.get("_autoflipped") is True,
       "★倒卡涂点多：翻 180° 后采纳读出的考号（旧版会漏）")

# 场景3：少涂但有考号 → 跳过翻转（避免把少涂真卡翻成背面）
r = run(fake(["few"], "000642002", nmarks=1))
expect(state["n"] == 1 and not r.get("_autoflipped"),
       "少涂但有考号：不翻转")

# 场景4：空白卡（考号空+涂点少）翻转后仍读不出 → 保持原判
def fake_blank(im, tpl, **kw):
    return {"student_no": "", "choices": {}, "choice_ambiguous": {},
            "flags": [omr._WASTE_NO_MARK, omr._WASTE_FEW_MARK]}


r = run(fake_blank)
expect(not r.get("_autoflipped") and not r["student_no"],
       "空白卡：翻转后仍读不出 → 保持废卡原判")

# 场景5：倒卡翻转后仍无考号（背面朝上）→ 保持原判，不因 choices 非空误采纳
def fake_back(im, tpl, **kw):
    return {"student_no": "", "choices": {1: "A", 2: "B"},
            "choice_ambiguous": {},
            "flags": [omr._WASTE_NO_MARK, omr._WASTE_FEW_MARK]}


r = run(fake_back)
expect(not r.get("_autoflipped") and not r["student_no"],
       "背面朝上：翻转后虽有涂点但无考号 → 不误采纳（旧版会误采纳）")

print("✅ v1.31.0 autoflip 触发条件回归全部通过")
