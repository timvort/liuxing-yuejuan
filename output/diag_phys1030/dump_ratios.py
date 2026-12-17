# -*- coding: utf-8 -*-
"""解剖空白题：对复现的 card4-Q3 / card80-Q2 吐逐格涂点比例与判定链。"""
import sys, os, json
sys.path.insert(0, r"C:\Users\Tim\脚本\本地阅卷")
import numpy as np
from app import omr

BASE = r"C:\Users\Tim\脚本\本地阅卷\dist\流星阅卷\data"
TPL_PATH = os.path.join(BASE, "templates", "通用课时练习卡.json")
BATCH = os.path.join(BASE, "scans", "物理", "20261030_084737")
template = json.load(open(TPL_PATH, encoding="utf-8"))

CASES = [("page_005.jpg", "card4", 3), ("page_081.jpg", "card80", 2),
         ("page_001.jpg", "good", None)]

for pg, tag, qmiss in CASES:
    img = omr.load_image(os.path.join(BATCH, pg))
    # 复刻 recognize_card 的预处理（不二次对齐，照 pair 流程）
    from app.image_prep import ensure_paper_bright, fix_stripe_defects
    img, _ = ensure_paper_bright(img)
    img, nstr = fix_stripe_defects(img)
    from app.omr import align_card
    aligned, found, info = align_card(img, return_info=True)
    print("=" * 76)
    print(pg, tag, "| align found=", found, info, "| stripes fixed=", nstr)
    gray = omr.to_gray(aligned)
    blocks = omr._sort_blocks_yx(template["grids"]["choices"])
    qno = 1
    for g in blocks:
        rows_res, mat = omr.read_options_grid(gray, g, faint_fallback=True)
        for i, row in enumerate(rows_res):
            cur = qno + i
            if qmiss is not None and cur != qmiss and tag != "good":
                continue
            if tag == "good" and cur > 8:
                break
            print("  Q%-2d best=%-4s filled=%-10s ratio=%.3f lowconf=%s thr=%s" % (
                cur, row["best"], row["filled"], row["ratio"],
                row.get("low_confidence"),
                "%.3f" % row["block_thr"] if row.get("block_thr") else None))
            print("      ratios=", " ".join("%.3f" % v for v in row["ratios"]))
        qno += len(rows_res)
