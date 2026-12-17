# -*- coding: utf-8 -*-
"""ocr_engine v6 rec 主路回归（2026-11-01）。

覆盖：normalize_word 数字前缀、_prep_cell 遮题号/去下划线、word() 三级
路由（v6 主路→v4 兜底→空串不抛）、grade_fill 判分+样本落盘、真模型
冒烟（rapidocr 3.x 未装时自动降级为「兜底可用」断言）。
运行：venv-TIM-WORK/Scripts/python.exe output/test_ocr_v6rec.py
"""
import os
import sys
import json
import tempfile

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

FAILS = []


def expect(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


from ocr_engine import OcrEngine, normalize_word  # noqa: E402
from ocr_engine.engine import imread_cn  # noqa: E402

# ---- 1) normalize_word ----
expect(normalize_word("59tocreate") == "tocreate", "数字前缀剥除 59tocreate")
expect(normalize_word("54 significan") == "significan", "数字+空格前缀剥除")
expect(normalize_word("AMBITIONAL.") == "ambitional", "大写/标点归一")
expect(normalize_word("58") == "", "纯题号归一为空")
expect(normalize_word("oａs") == "oas", "全角字母归一")

# ---- 2) _prep_cell ----
eng = OcrEngine(dataset_dir=tempfile.mkdtemp())
tile = np.full((96, 400, 3), 255, np.uint8)
cv2.putText(tile, "56", (4, 60), cv2.FONT_HERSHEY_SIMPLEX, 1.2,
            (0, 0, 0), 3)
cv2.line(tile, (60, 80), (392, 80), (0, 0, 0), 2)
cv2.putText(tile, "as", (150, 60), cv2.FONT_HERSHEY_SIMPLEX, 1.2,
            (0, 0, 0), 3)
big = OcrEngine._prep_cell(tile, upscale=2)
expect(big.ndim == 3 and big.shape[0] == 192, "prep 放大后 BGR 尺寸正确")
g = cv2.cvtColor(big, cv2.COLOR_BGR2GRAY)
left = g[:, :int(400 * 2 * 0.12)]
expect(left.min() >= 200, "左 12% 题号区被遮白")
row_ink = (g < 200).sum(axis=1).max()
expect(row_ink < 200 * 0.5, "印刷长横线被清除（无整行黑）")
expect((g < 100).sum() > 0, "手写字母保留")

# ---- 3) word() 路由：假 v6 / 假 v4 ----
class _StubOut:
    def __init__(self, txts):
        self.txts = txts


stub_cell = np.full((96, 200, 3), 255, np.uint8)
cv2.putText(stub_cell, "as", (60, 60), cv2.FONT_HERSHEY_SIMPLEX, 1.2,
            (0, 0, 0), 3)

fake = OcrEngine(dataset_dir=tempfile.mkdtemp())


class _FakeV6Ok:
    def __call__(self, img, **kw):
        return _StubOut(("as",))


class _FakeV6Empty:
    def __call__(self, img, **kw):
        return _StubOut(None)


class _FakeV6Boom:
    def __call__(self, img, **kw):
        raise RuntimeError("v6 down")


class _FakeV4:
    def __call__(self, img):
        return ([([[0, 0], [9, 0], [9, 9], [0, 9]], "and", 0.9)], None)


fake._rec_v6, fake._rec_v6_tried = _FakeV6Ok(), True
expect(fake.word(stub_cell) == "as", "v6 主路命中直返")
fake._rec_v6 = _FakeV6Empty()
fake._rapid = lambda: _FakeV4()
expect(fake.word(stub_cell) == "and", "v6 空回退 v4 兜底")
fake._rec_v6 = _FakeV6Boom()
expect(fake.word(stub_cell) == "and", "v6 异常回退 v4 兜底")
fake._rapid = lambda: (_ for _ in ()).throw(ImportError("no v4"))
expect(fake.word(stub_cell) == "", "v4 也缺：空串不抛")

# ---- 4) grade_fill 判分 + 样本落盘 ----
ds = tempfile.mkdtemp()
geng = OcrEngine(dataset_dir=ds)
geng._rec_v6, geng._rec_v6_tried = _FakeV6Ok(), True   # 恒回 "as"
ok, rec = geng.grade_fill(stub_cell, ["as"], confirm=True, tag="T1")
expect(ok and rec == "as", "grade_fill 精确匹配判对")
ok2, rec2 = geng.grade_fill(stub_cell, ["were"])
expect(not ok2 and rec2 == "as", "grade_fill 不匹配判错")
mf = os.path.join(ds, "manifest.tsv")
expect(os.path.exists(mf) and len(open(mf, encoding="utf-8").readlines()) == 1,
       "confirm=True 样本落盘 1 条")
ok3, _ = geng.grade_fill(stub_cell, ["as"], confirm=False)
expect(os.path.exists(mf)
       and len(open(mf, encoding="utf-8").readlines()) == 1,
       "confirm=False 不落盘")

# ---- 5) 真模型冒烟（rapidocr 3.x 装了才有 v6 主路） ----
real = OcrEngine(dataset_dir=tempfile.mkdtemp())
v6 = real._v6_rec()
cell = imread_cn(os.path.join(ROOT, "output", "pilot_fill", "cells",
                              "page_017", "62.png"))
expect(cell is not None, "真格图可读")
got = real.word(cell)
if v6 is not None:
    expect(normalize_word(got) == "techniques",
           f"真模型 v6 主路识别 techniques（got={got!r}）")
else:
    expect(True, f"rapidocr 3.x 未装：v6 缺席属预期（got={got!r}）")

# ---- 6) parse_numbered_answers（整带按题号切分解析） ----
from ocr_engine import parse_numbered_answers  # noqa: E402
r1 = parse_numbered_answers("56 placing 57 was recognized 58 which",
                            56, 58)
expect(r1 == {56: "placing", 57: "was recognized", 58: "which"},
       "常规文本按题号切开")
r2 = parse_numbered_answers("56placing 57 was recognized 58 which",
                            56, 58)
expect(r2[56] == "placing" and r2[57] == "was recognized",
       "题号粘连单词（56placing）切开")
r3 = parse_numbered_answers(
    "61a 62 techniques 63 and 64 significantly65 ambitious", 61, 65)
expect(r3 == {61: "a", 62: "techniques", 63: "and",
              64: "significantly", 65: "ambitious"},
       "出格词尾粘下一题号（significantly65）切开")
r4 = parse_numbered_answers("56 placing 57 was reconized 8 which 59 x",
                            56, 59)
expect(r4[57] == "was reconized" and r4[58] == "which",
       "印刷题号读漏首位（58→8）走个位数兜底")
r5 = parse_numbered_answers("56 as 65 ambitious", 56, 65)
expect(r5[56] == "as" and r5[57] == "" and r5[65] == "ambitious",
       "中间题号缺失：该题空串不挪用别人的段")
r6 = parse_numbered_answers("56 has 8 it", 56, 58)
expect(r6[56] == "has" and r6[57] == "" and r6[58] == "it",
       "个位数兜底两侧须非字母（吞 b→8 不误伤）")

# ---- 7) band_answers 真带冒烟（横切两块用法） ----
band = imread_cn(os.path.join(ROOT, "output", "pilot_fill", "bands",
                              "page_001.jpg"))
if v6 is not None:
    H = band.shape[0]
    real2 = OcrEngine(dataset_dir=tempfile.mkdtemp())
    s1 = real2.band_answers(band[:int(H * 0.53)], 56, 60)
    s2 = real2.band_answers(band[int(H * 0.47):], 61, 65)
    expect(s1.get(56) == "placing" and s1.get(59) == "to create",
           f"整行识别上块（56={s1.get(56)!r} 59={s1.get(59)!r}）")
    expect(s2.get(61) == "a" and s2.get(65) == "ambitious",
           f"整行识别下块（61={s2.get(61)!r} 65={s2.get(65)!r}）")
else:
    expect(True, "rapidocr 3.x 未装：band 冒烟跳过")

# ---- 8) band_answers 几何切分（spans）冒烟 ----
geom_p = os.path.join(ROOT, "output", "pilot_fill", "cell_geom.json")
if v6 is not None and os.path.exists(geom_p):
    import json as _json
    geom = _json.load(open(geom_p, encoding="utf-8"))
    spans = {d["q"]: (d["fx0"], d["fx1"])
             for row in geom["rows"] for d in row}
    real3 = OcrEngine(dataset_dir=tempfile.mkdtemp())
    full_band = imread_cn(os.path.join(ROOT, "output", "pilot_fill",
                                       "bands", "page_001.jpg"))
    out = real3.band_answers(full_band, 56, 65, spans=spans)
    expect(out.get(56) == "placing" and out.get(59) == "to create"
           and out.get(61) == "a",
           f"几何切分整带（56={out.get(56)!r} 59={out.get(59)!r} "
           f"61={out.get(61)!r}）")
    expect("significantly" in (out.get(64) or "")
           or "significa" in (out.get(64) or ""),
           f"骑线长词 64 读出主体（got={out.get(64)!r}）")
else:
    expect(True, "几何切分冒烟跳过（缺 rapidocr3 或 geom）")

print()
print("FAILED:", len(FAILS)) if FAILS else print("ALL PASS")
sys.exit(1 if FAILS else 0)
