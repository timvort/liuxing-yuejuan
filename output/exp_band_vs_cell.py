# -*- coding: utf-8 -*-
"""实验：整带识别（band_answers）比逐格识别（word）准多少？

背景：用户场景是「每次练习填空题答案都不一样」——
    分类器路线作废，只能走「开放识别 + 模糊匹配」。
    但实测模糊匹配的覆盖率只有 45~70%（阈值≤1/2），
    瓶颈不在匹配算法（编辑距离 vs LCS 比，差异只有 1~2 个点），
    **而在识别质量本身**。

    逐格识别的问题：每个格子只有几十像素高、宽度有限，
    词写出格就被切掉（'has be' 少了 'en'、'should take' 成了 'take'）。

    整带识别（band_answers）：把整条横带给检测器+识别器，
    每个手写词有自己的框，再按几何切分归到各题。
    → 词不会被格子边界切掉。

本脚本对同一批页，用两种方式各识别一遍，比：
    ① 命中标准答案的比例
    ② 模糊匹配后能自动判分的比例
"""
import os
import re
import sys
import json
import collections

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import cv2
import numpy as np

from ocr_engine import OcrEngine
from ocr_engine.fuzzy_match import clean, judge

KD = os.path.join(ROOT, "output", "pilot_fill")
BATCH = "20261103_102753"
BDIR = os.path.join(ROOT, "dist", "流星阅卷", "data", "scans",
                    "英语", BATCH)

# 该批次的题号与接受答案
KEY = json.load(open(os.path.join(KD, "key_%s.json" % BATCH),
                     encoding="utf-8"))
PAPER = sorted({clean(a) for v in KEY.values()
                for a in (v if isinstance(v, list) else [v])})

# 几何：2 行 × 5 格
GEOM = json.load(open(os.path.join(ROOT, "output", "pilot_fill",
                                   "cell_geom.json"), encoding="utf-8"))
ROWS = GEOM["rows"]


def imread_cn(p):
    try:
        return cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_COLOR)
    except Exception:
        return None


def build_spans():
    """rows → {题号: (fx0, fx1)}（每行 5 列，列跨度取并集）。"""
    spans = {}
    for row in ROWS:
        for cell in row:
            q = cell.get("q")
            if q is None:
                continue
            x0, x1 = cell.get("fx0", cell.get("x0")), cell.get("fx1",
                                                                 cell.get("x1"))
            if x0 is None or x1 is None:
                continue
            spans[int(q)] = (float(x0), float(x1))
    return spans


def main():
    eng = OcrEngine()
    files = sorted(f for f in os.listdir(BDIR)
                   if f.lower().endswith((".jpg", ".png"))
                   and f.startswith("page_"))
    print("批次 %s，%d 页；候选词 %d 个" % (BATCH, len(files), len(PAPER)))
    print()

    spans = build_spans()
    print("几何题号:", sorted(spans))
    print()

    n_page = 0
    stat = {"cell": collections.Counter(), "band": collections.Counter()}
    examples = []

    for fn in files[:40]:              # 抽 40 页，够看出趋势
        gray = eng.__class__ and None
        img = imread_cn(os.path.join(BDIR, fn))
        if img is None:
            continue
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        # 走采集脚本同款对齐+切带
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "cf", os.path.join(ROOT, "ocr_engine", "collect_fill_samples.py"))
        cf = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cf)
        tpl = cf.load_template(cf.TPL_DEFAULT)
        band = cf.band_of(gray, tpl)
        if band is None:
            continue
        n_page += 1
        band_ans = eng.band_answers(band, first_no=56, last_no=61,
                                     spans=spans)
        H, W = band.shape[:2]
        for cell_geom in ROWS[0]:
            q = int(cell_geom["q"])
            if str(q) not in KEY:
                continue
            fx0, fx1 = cell_geom["fx0"], cell_geom["fx1"]
            fy0, fy1 = cell_geom["fy0"], cell_geom["fy1"]
            x1_, x2_ = int(fx0 * W), int(fx1 * W)
            y1_, y2_ = int(fy0 * H), int(fy1 * H)
            cell = band[y1_:y2_, x1_:x2_]
            if cell.size == 0:
                continue
            # 逐格
            rec_c = eng.word(cell)
            jc = judge(rec_c, KEY[str(q)], paper_candidates=PAPER, threshold=2)
            stat["cell"][jc["status"]] += 1
            # 整带
            rec_b = band_ans.get(q, "")
            jb = judge(rec_b, KEY[str(q)], paper_candidates=PAPER, threshold=2)
            stat["band"][jb["status"]] += 1
            if jc["status"] != "correct" and jb["status"] == "correct":
                if len(examples) < 15:
                    examples.append((fn, q, rec_c, rec_b, KEY[str(q)]))

    if not n_page:
        print("SKIP: 没读到页")
        sys.exit(0)

    n = n_page * 6
    print("=" * 70)
    print("逐格 vs 整带（%d 页 × 6 题 = %d 格）" % (n_page, n))
    print("=" * 70)
    print("%-10s %14s %14s" % ("判定", "逐格 word()", "整带 band_answers"))
    for st in ("correct", "wrong", "blank", "review"):
        a = stat["cell"][st]
        b = stat["band"][st]
        print("%-10s %6d %6.1f%% %6d %6.1f%%"
              % (st, a, a * 100.0 / n, b, b * 100.0 / n))
    ca = stat["cell"]["correct"] + stat["cell"]["wrong"] + stat["cell"]["blank"]
    cb = stat["band"]["correct"] + stat["band"]["wrong"] + stat["band"]["blank"]
    print()
    print("自动判分覆盖率：逐格 %.1f%%   整带 %.1f%%"
          % (ca * 100.0 / n, cb * 100.0 / n))
    print()
    print("整带救回来的例子（逐格判不出、整带判对了）：")
    for fn, q, rc, rb, key in examples:
        print("   %s q%d  逐格=%-16r 整带=%-18r 答案=%s"
              % (fn[-7:], q, rc[:15], rb[:17], key))


if __name__ == "__main__":
    main()
