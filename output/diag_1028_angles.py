# -*- coding: utf-8 -*-
"""对比每页：清晰图估角 vs 模糊图估角，找出估角器异常页。"""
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

BASE = os.path.join(r"dist\流星阅卷\data\scans\物理\20261028_154303")


def rd(p):
    return cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_COLOR)


for name in ("page_013", "page_041", "page_069", "page_088", "page_044",
             "page_060", "page_001"):
    img = ensure_paper_bright(rd(os.path.join(BASE, name + ".jpg")))[0]
    _, a_sharp = omr.deskew_rotate(img, estimate_only=True)
    blurred = cv2.GaussianBlur(img, omr.DENOISE_KSIZE, omr.DENOISE_SIGMA)
    _, a_blur = omr.deskew_rotate(blurred, estimate_only=True)
    print(f"{name}: 清晰角={a_sharp:+.2f}°  模糊角={a_blur:+.2f}°")
