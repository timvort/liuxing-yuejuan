# -*- coding: utf-8 -*-
"""v1.30.5 回归：填空判分二级容错 close_match/match_answers。

跑法：venv-TIM-WORK/Scripts/python.exe output/test_ocr_v1305.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

FAILS = []


def expect(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


from ocr_engine import normalize_word, close_match, match_answers  # noqa: E402

# 词尾 s 容错（双向，短词不放宽）
expect(close_match("connect", "connects"), "connect↔connects 词尾 s 放宽")
expect(close_match("connectss", "connects"), "OCR 读重 connectss→connects")
expect(close_match("connects", "connect"), "反向 connects→connect")
expect(not close_match("is", "i"), "短词（<3）不放宽")
expect(not close_match("has", "ha"), "has↔ha 不放宽（长度保护）")

# has/have been 互通
expect(close_match("hasbeen", "havebeen"), "has/have been 互通")
expect(close_match(normalize_word("has been"), normalize_word("have been")),
       "归一后 has been↔have been 互通（空格已去）")

# 不放宽：真错不放进来
expect(not close_match("shouldtak", "shouldtake"), "截断 shouldtak 不给分")
expect(not close_match("spirituall", "spiritual"), "读重 spirituall 不给分")
expect(not close_match("cithont", "without"), "乱读不给分")
expect(not close_match("", "without") and not close_match("without", ""),
       "空串不给分")

# match_answers 组合口径
cands = [normalize_word(a) for a in ["should take", "took", "take"]
         if normalize_word(a)]
expect(match_answers("shouldtake", cands), "match_answers 精确命中")
expect(match_answers("shouldtakes", cands), "match_answers 词尾 s 容错")
expect(not match_answers("shouldtak", cands), "match_answers 截断不给分")
expect(not match_answers("", cands), "match_answers 空识别不给分")

# grade_fill 全链路（真引擎、白图路径不需要模型——classify/word 走兜底空串）
from ocr_engine import OcrEngine  # noqa: E402
import numpy as np  # noqa: E402
eng = OcrEngine()
blank = np.full((40, 160), 255, np.uint8)
ok, rec = eng.grade_fill(blank, ["without"])
expect(ok is False and rec == "", f"空白格判 False 不抛（rec={rec!r}）")

print()
if FAILS:
    print(f"FAILED {len(FAILS)} 项")
    sys.exit(1)
print("ALL PASS")
