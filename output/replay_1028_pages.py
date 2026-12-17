# -*- coding: utf-8 -*-
"""用当前代码重放 20261028_154303 批的问题页，对照存盘结果。
参数与 GUI 批处理一致（dropout=True 打包版配置）。
"""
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

d = json.load(open(os.path.join(
    ROOT, "dist", "流星阅卷", "data", "subjects", "物理", "results.json"),
    encoding="utf-8"))
omrs = d["omr_results"]


def rd(p):
    return cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_COLOR)


for idx in (59, 63, 79):
    r = omrs[idx]
    img = rd(r["_img"])
    res = omr.recognize_card_autoflip(
        img, tpl, page_name=f"page_{idx+1:03d}", read_subjective=True,
        dropout=True, segments=set(range(1, 11)), faint_fallback=True,
        sub_ids=None)
    print(f"\n== idx {idx} {os.path.basename(r['_img'])} ==")
    print("  存盘: 考号", r.get("student_no"), "sub", r.get("sub_scores"))
    print("  重放: 考号", res.get("student_no"), "sub", res.get("sub_scores"))
    print("  重放 flags:", res.get("flags"))
