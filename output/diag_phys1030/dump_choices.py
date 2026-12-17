# -*- coding: utf-8 -*-
"""诊断 20261030 物理批空白选择题：跑 recognize_card，吐出选择题块逐格比例。"""
import sys, os, json
sys.path.insert(0, r"C:\Users\Tim\脚本\本地阅卷")

import numpy as np
import cv2
from app import omr

BASE = r"C:\Users\Tim\脚本\本地阅卷\dist\流星阅卷\data"
TPL_PATH = os.path.join(BASE, "templates", "通用课时练习卡.json")
BATCH = os.path.join(BASE, "scans", "物理", "20261030_084737")
CFG = json.load(open(os.path.join(BASE, "config.json"), encoding="utf-8"))

template = json.load(open(TPL_PATH, encoding="utf-8"))
segments = CFG["scan"]["objective_segments"]

# 复现 GUI 流程：recognize_card_pair(omr) —— front 对齐 + 内层识别
pages = {
    "page_001.jpg": "good(对照)",
    "page_005.jpg": "card4 缺3",
    "page_030.jpg": "card29 缺2",
    "page_062.jpg": "card61 缺1",
    "page_069.jpg": "card68 缺1,2,4",
    "page_080.jpg": "card79 缺1",
    "page_081.jpg": "card80 缺2",
    "page_086.jpg": "card85 缺1,5",
}

def load(p):
    return omr.load_image(os.path.join(BATCH, p))

for pg, tag in pages.items():
    img = load(pg)
    res = omr.recognize_card_pair(
        img, None, template, mode="omr", read_subjective=False,
        segments=segments, faint_fallback=True)
    print("=" * 70)
    print(pg, tag)
    print("  student_no =", res.get("student_no"))
    print("  choices    =", res.get("choices"))
    print("  ambiguous  =", res.get("choice_ambiguous"))
    print("  low_conf   =", res.get("low_confidence"))
    print("  flags      =", res.get("flags"))
