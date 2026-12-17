# -*- coding: utf-8 -*-
"""完整管线内部追踪：monkeypatch read_options_grid，看套准平移/模糊后的比例。"""
import sys, os, json
sys.path.insert(0, r"C:\Users\Tim\脚本\本地阅卷")
import numpy as np
from app import omr

BASE = r"C:\Users\Tim\脚本\本地阅卷\dist\流星阅卷\data"
TPL_PATH = os.path.join(BASE, "templates", "通用课时练习卡.json")
BATCH = os.path.join(BASE, "scans", "物理", "20261030_084737")
template = json.load(open(TPL_PATH, encoding="utf-8"))

orig_rog = omr.read_options_grid
TRACE_Q = {3, 2}   # card4 缺 3, card80 缺 2

def spy_rog(gray, grid_def, *a, **kw):
    rows_res, mat = orig_rog(gray, grid_def, *a, **kw)
    for i, row in enumerate(rows_res):
        print("    block oy=%.4f row%d best=%s filled=%s ratios=%s thr=%s" % (
            grid_def["origin_y"], i, row["best"], row["filled"],
            " ".join("%.3f" % v for v in row["ratios"]),
            "%.3f" % row["block_thr"] if row.get("block_thr") else None))
    return rows_res, mat

omr.read_options_grid = spy_rog

# 同时追踪套准平移量
orig_reg = omr._register_by_print
def spy_reg(gray, tpl):
    r = orig_reg(gray, tpl)
    print("    [reg_patch] shift =", r)
    return r
omr._register_by_print = spy_reg

CASES = [("page_005.jpg", "card4"), ("page_081.jpg", "card80"),
         ("page_001.jpg", "good")]
for pg, tag in CASES:
    print("=" * 76)
    print(pg, tag)
    img = omr.load_image(os.path.join(BATCH, pg))
    res = omr.recognize_card_pair(
        img, None, template, mode="omr", read_subjective=False,
        segments=[{"start": 1, "end": 8, "type": "多选", "pts": 5.0, "partial": 3.0}],
        faint_fallback=True)
    print("  => choices:", res.get("choices"))
    print("  => flags:", res.get("flags"))
