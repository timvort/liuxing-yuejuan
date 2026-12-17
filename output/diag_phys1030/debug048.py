# -*- coding: utf-8 -*-
"""解剖误杀页：page_048 等页逐块 标称/平移 评分、skip 决策、三种读法对比。"""
import sys, os, json
sys.path.insert(0, r"C:\Users\Tim\脚本\本地阅卷")
import copy
import numpy as np
from app import omr

BASE = r"C:\Users\Tim\脚本\本地阅卷\dist\流星阅卷\data"
TPL = json.load(open(os.path.join(BASE, "templates", "通用课时练习卡.json"),
                     encoding="utf-8"))
BATCH = os.path.join(BASE, "scans", "物理", "20261030_084737")
SEG = [{"start": 1, "end": 8, "type": "多选", "pts": 5.0, "partial": 3.0}]

for page in ("page_048.jpg", "page_058.jpg", "page_022.jpg"):
    img = omr.load_image(os.path.join(BATCH, page))
    from app.image_prep import ensure_paper_bright, fix_stripe_defects
    img, _ = ensure_paper_bright(img); img, _ = fix_stripe_defects(img)
    aligned, _, info = omr.align_card(img, return_info=True)
    gray = omr.to_gray(aligned)
    H, W = gray.shape
    reg = omr._register_by_print(gray, TPL)
    print("=" * 76)
    print(page, "reg=", None if reg is None else (round(reg[0], 1), round(reg[1], 1)))
    if reg is None:
        continue
    dxn, dyn = reg[0] / W, reg[1] / H
    skip, notes = omr._reg_shift_skip_grids(gray, TPL, reg[0], reg[1])
    print("  skip=", sorted(skip))
    for n in notes:
        print("   note:", n[:38])
    # 逐块评分
    blocks = omr._sort_blocks_yx(TPL["grids"]["choices"])
    qno = 1
    for i, gd in enumerate(blocks):
        nom = omr._grid_cell_ink_score(gray, gd)
        shf = omr._grid_cell_ink_score(gray, gd, dxn, dyn)
        print("   块%d(Q%d-%d) oy=%.4f 标称=%.3f 平移=%.3f 比=%.2f %s"
              % (i, qno, qno + gd["rows"] - 1, gd["origin_y"], nom, shf,
                 nom / max(shf, 1e-6), "SKIP" if ("choices", i) in skip else ""))
        qno += gd["rows"]
    # 三种读法
    for tag, sk in (("全平移", set()), ("实际skip", skip), ("全标称", None)):
        t2 = omr._shift_template_grids(
            TPL, dxn, dyn, set() if sk is None else sk) if sk is not None else copy.deepcopy(TPL)
        r = omr.recognize_card_autoflip(aligned, t2, read_subjective=False,
                                        segments=SEG, faint_fallback=True,
                                        skip_align=True)
        print("   [%s] choices=%s" % (tag, r["choices"]))
