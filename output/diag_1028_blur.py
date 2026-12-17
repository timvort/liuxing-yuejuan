# -*- coding: utf-8 -*-
"""对比：完整 recognize_card 预处理（ensure_paper_bright + blur）vs 不预处理，
对齐角/套准/读数各差多少。锁定误读引入点。"""
import json
import io
import sys
import os

import numpy as np

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import cv2  # noqa: E402
from app import omr  # noqa: E402
from app.image_prep import ensure_paper_bright  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
tpl = json.load(open(os.path.join(
    ROOT, "dist", "流星阅卷", "data", "templates", "通用课时练习卡.json"),
    encoding="utf-8"))
BASE = os.path.join(ROOT, "dist", "流星阅卷", "data", "scans", "物理",
                    "20261028_154303")


def rd(p):
    return cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_COLOR)


def pipeline(img, tag):
    img = ensure_paper_bright(img)[0]
    img = cv2.GaussianBlur(img, omr.DENOISE_KSIZE, omr.DENOISE_SIGMA)
    aligned, found, info = omr.align_card(img, return_info=True)
    gray = omr.to_gray(aligned)
    H, W = gray.shape
    reg = omr._register_by_print(gray, tpl)
    t = tpl
    if reg is not None:
        t = omr._shift_template_grids(tpl, reg[0] / W, reg[1] / H)
    sn = t["grids"]["student_no"]
    cols_res2, _ = omr.read_digits_grid(gray, sn, cap=210.0)
    no = "".join(c["value"] or "_" for c in cols_res2)
    subs = {}
    for sid in ("主观1", "主观2"):
        g = t["sub_score_grids"][sid]
        cr, _ = omr.read_digits_grid(gray, g, cap=210.0)
        dg = "".join(c["value"] for c in cr if c["value"] is not None)
        subs[sid] = dg if dg else "空"
    print(f"  [{tag}] angle={info['angle']:+.2f}° found={found} "
          f"reg={None if reg is None else (round(reg[0],1), round(reg[1],1))} "
          f"考号={no} 主观={subs}")


for name in ("page_060", "page_064", "page_080"):
    img = rd(os.path.join(BASE, name + ".jpg"))
    print(f"== {name} ==")
    pipeline(img.copy(), "含预处理")
