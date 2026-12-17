# -*- coding: utf-8 -*-
"""精确复现内部读取：对齐→套准→平移→read_digits_grid，
打主观2分数条 26 格比例、考号逐位 10 格比例。"""
import json
import io
import sys
import os

import numpy as np

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import cv2  # noqa: E402
from app import omr  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
tpl = json.load(open(os.path.join(
    ROOT, "dist", "流星阅卷", "data", "templates", "通用课时练习卡.json"),
    encoding="utf-8"))
BASE = os.path.join(ROOT, "dist", "流星阅卷", "data", "scans", "物理",
                    "20261028_154303")


def rd(p):
    return cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_COLOR)


for name in ("page_064", "page_080", "page_060"):
    img = rd(os.path.join(BASE, name + ".jpg"))
    # 与 recognize_card 相同路径
    aligned, found, info = omr.align_card(img, return_info=True)
    print(f"\n== {name}: angle={info['angle']:.2f} method={info['method']} found={found}")
    gray = omr.to_gray(aligned)
    H, W = gray.shape
    reg = omr._register_by_print(gray, tpl)
    print(f"   reg={None if reg is None else (round(reg[0],1), round(reg[1],1))}")
    t = tpl
    if reg is not None:
        t = omr._shift_template_grids(tpl, reg[0] / W, reg[1] / H)

    # 主观2 分数条
    g2 = t["sub_score_grids"]["主观2"]
    cols_res, mat = omr.read_digits_grid(gray, g2, cap=210.0)
    labs = g2["value_labels"]
    print("   主观2 各格比例:")
    print("   " + " ".join(f"{l:>4}" for l in labs[:13]))
    print("   " + " ".join(f"{v:4.2f}" for v in mat[0][:13]))
    print("   " + " ".join(f"{l:>4}" for l in labs[13:]))
    print("   " + " ".join(f"{v:4.2f}" for v in mat[0][13:]))
    print(f"   主观2 读出: {[c['value'] for c in cols_res]}")

    # 考号逐位比例
    sn = t["grids"]["student_no"]
    cols_res2, mat2 = omr.read_digits_grid(gray, sn, cap=210.0)
    print("   考号逐位（行0-9，* = filled）:")
    for i in range(10):
        print(f"     {i}: " + "".join(
            "*" if v >= 0.15 else ("o" if v >= 0.08 else ".")
            for v in mat2[i]))
    print(f"   考号读出: {[c['value'] for c in cols_res2]}")
