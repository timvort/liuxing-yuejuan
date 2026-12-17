# -*- coding: utf-8 -*-
"""标定 _reg_shift_skip_grids 门槛：打印各页顶部块/考号区 标称 vs 平移后评分。"""
import sys, os, json, glob
sys.path.insert(0, r"C:\Users\Tim\脚本\本地阅卷")
import numpy as np
from app import omr

BASE = r"C:\Users\Tim\脚本\本地阅卷\dist\流星阅卷\data"
TPL = json.load(open(os.path.join(BASE, "templates", "通用课时练习卡.json"),
                     encoding="utf-8"))
BATCH = os.path.join(BASE, "scans", "物理", "20261030_084737")

pages = ["page_001.jpg", "page_005.jpg", "page_008.jpg", "page_012.jpg",
         "page_020.jpg", "page_030.jpg", "page_041.jpg", "page_054.jpg",
         "page_062.jpg", "page_069.jpg", "page_080.jpg", "page_081.jpg",
         "page_086.jpg", "page_087.jpg"]
print("%-14s %-22s %-22s %s" % ("page", "top块 标称/平移", "考号区 标称/平移", "reg"))
for f in pages:
    p = os.path.join(BATCH, f)
    if not os.path.exists(p):
        continue
    img = omr.load_image(p)
    from app.image_prep import ensure_paper_bright, fix_stripe_defects
    img, _ = ensure_paper_bright(img); img, _ = fix_stripe_defects(img)
    aligned, _, info = omr.align_card(img, return_info=True)
    gray = omr.to_gray(aligned)
    reg = omr._register_by_print(gray, TPL)
    if reg is None:
        print("%-14s reg=None" % f)
        continue
    dx, dy = reg
    blocks = omr._sort_blocks_yx(TPL["grids"]["choices"])
    b1 = blocks[0]
    nom_b = omr._grid_cell_ink_score(gray, b1)
    shf_b = omr._grid_cell_ink_score(gray, b1, dx / gray.shape[1], dy / gray.shape[0])
    sn = TPL["grids"]["student_no"]
    nom_s = omr._grid_cell_ink_score(gray, sn)
    shf_s = omr._grid_cell_ink_score(gray, sn, dx / gray.shape[1], dy / gray.shape[0])
    print("%-14s %.3f / %.3f (%.2fx)  %.3f / %.3f (%.2fx)  (%+.1f,%+.1f) %s"
          % (f, nom_b, shf_b, nom_b / max(shf_b, 1e-6),
             nom_s, shf_s, nom_s / max(shf_s, 1e-6), dx, dy, info["method"]))
