# -*- coding: utf-8 -*-
"""填空整行优先 + 逐格兜底回归（grade_band_hybrid）。

两条不变量：
  1. 选择识别路径只跟「整卷候选词表」比距离，绝不拿本题标答挑结果
     （否则循环论证，必然得到假的 100%）；
  2. 判分仍只有 fuzzy_match.judge 一个口径，本模块不改给分规则。
"""
import os
import sys
from types import SimpleNamespace
from unittest import mock

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from ocr_engine.engine import OcrEngine  # noqa: E402
from app import omr  # noqa: E402

FAILS = []


def expect(ok, msg):
    print(("PASS  " if ok else "FAIL  ") + msg)
    if not ok:
        FAILS.append(msg)


PAPER = ["by", "the", "addressed", "largest", "responsibility",
         "shared", "and", "To strengthen", "inviting", "its"]
ACCEPT = {56: ["by"], 57: ["the"], 58: ["addressed"], 63: ["To strengthen"],
          64: ["inviting"]}
ROWS = [[{"q": q, "fx0": 0.04 + 0.2 * i, "fx1": 0.18 + 0.2 * i,
          "fy0": 0.05, "fy1": 0.44} for i, q in enumerate((56, 57, 58))]]


class FakeEngine:
    """只实现混合方法依赖的三个识别入口，不加载任何模型。"""

    def __init__(self, band_texts, cell_texts):
        self.band_texts = band_texts
        self.cell_texts = cell_texts
        self.word_calls = []

    def band_answers(self, band, first_no, last_no, spans=None):
        return dict(self.band_texts)

    def band_cells(self, band, rows):
        return [(q, object()) for q in sorted(self.band_texts)]

    def word(self, cell):
        # band_cells 是按题号排序返回的，第 n 次调用对应第 n 个题号
        qs = sorted(self.band_texts)
        q = qs[len(self.word_calls)]
        self.word_calls.append(q)
        return self.cell_texts.get(q, "")


# ---- 1. 整行精确命中 → 不跑逐格 ----
fake = FakeEngine({56: "by"}, {})
out = OcrEngine.grade_band_hybrid(fake, np.zeros((10, 10), np.uint8), ROWS,
                                  {56: ACCEPT[56]}, paper_candidates=PAPER)
expect(out[56]["status"] == "correct" and out[56]["source"] == "row"
       and fake.word_calls == [],
       f"整行精确命中直接用、省掉逐格（{out[56]}）")

# ---- 2. 整行带邻格残字 → 逐格更近，改用逐格 ----
fake = FakeEngine({64: "hen inviting"}, {64: "inviting"})
out = OcrEngine.grade_band_hybrid(fake, np.zeros((10, 10), np.uint8), ROWS,
                                  {64: ACCEPT[64]}, paper_candidates=PAPER)
expect(out[64]["source"] == "cell" and out[64]["status"] == "correct",
       f"整行并进邻格残字时退回逐格（{out[64]}）")

# ---- 3. 整行截断、逐格也截断但更接近候选 → 用逐格，仍按阈值判错 ----
fake = FakeEngine({63: "To stren"}, {63: "To streng"})
out = OcrEngine.grade_band_hybrid(fake, np.zeros((10, 10), np.uint8), ROWS,
                                  {63: ACCEPT[63]}, paper_candidates=PAPER,
                                  on_low_conf="wrong")
expect(out[63]["source"] == "cell" and out[63]["low_confidence"],
       f"两边都不像时取较近者并保留低置信标记（{out[63]}）")

# ---- 4. 距离平手 → 用整行 ----
fake = FakeEngine({58: "adressed"}, {58: "addresed"})
out = OcrEngine.grade_band_hybrid(fake, np.zeros((10, 10), np.uint8), ROWS,
                                  {58: ACCEPT[58]}, paper_candidates=PAPER)
expect(out[58]["source"] == "row", f"平手用整行（{out[58]}）")

# ---- 5. 整行空白 → 逐格兜底，不把空白当成已作答 ----
fake = FakeEngine({56: ""}, {56: "by"})
out = OcrEngine.grade_band_hybrid(fake, np.zeros((10, 10), np.uint8), ROWS,
                                  {56: ACCEPT[56]}, paper_candidates=PAPER)
expect(out[56]["source"] == "cell" and out[56]["status"] == "correct",
       f"整行无字母时退回逐格（{out[56]}）")

# ---- 6. 正式识别链路确实调用混合方法（旧 grade_band 不再用） ----
tpl = {
    "essay_regions": {"主观1": {
        "rect": [0.0, 0.0, 1.0, 1.0], "page": "front", "grade": True,
        "max_score": 10.0, "answer": "by",
        "fill_geometry": {"rows": [[{"q": 56, "fx0": 0.04, "fx1": 0.18,
                                     "fy0": 0.05, "fy1": 0.44}]]},
    }},
    "score_scheme": {},
}
called = []


class StubEngine:
    def grade_band_hybrid(self, *a, **kw):
        called.append((a, kw))
        return {56: {"status": "correct", "text": "by", "matched": "by",
                     "distance": 0, "low_confidence": False,
                     "recognized": "by", "source": "row"}}

    def grade_band(self, *a, **kw):
        raise AssertionError("生产链路不应再直接调逐格 grade_band")


result = {"flags": [], "sub_scores": {}, "fill_detail": {}}
img = np.full((200, 800, 3), 255, np.uint8)
with mock.patch("app.local_ocr.get_engine", return_value=StubEngine()):
    omr._grade_fill_regions(result, img, None, tpl)
expect(len(called) == 1 and result["sub_scores"]["主观1"] == 10.0
       and result["fill_detail"]["主观1"]["对题数"] == 1,
       f"识别链路接上混合判分且算分口径不变（{result['sub_scores']}）")

print()
if FAILS:
    print("FAIL %d 项" % len(FAILS))
    for f in FAILS:
        print("  - " + f)
    sys.exit(1)
print("ALL PASS")
