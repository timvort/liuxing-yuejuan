# -*- coding: utf-8 -*-
"""终验：7 张问题卡去掉 reg_patch 平移后重识别（复刻 GUI autoflip 单面流程）。"""
import sys, os, json, copy
sys.path.insert(0, r"C:\Users\Tim\脚本\本地阅卷")
from app import omr

BASE = r"C:\Users\Tim\脚本\本地阅卷\dist\流星阅卷\data"
TPL_PATH = os.path.join(BASE, "templates", "通用课时练习卡.json")
BATCH = os.path.join(BASE, "scans", "物理", "20261030_084737")
template = json.load(open(TPL_PATH, encoding="utf-8"))
segments = [{"start": 1, "end": 8, "type": "多选", "pts": 5.0, "partial": 3.0}]

PROD = {  # 生产记录里的空白题
    "page_005.jpg": [3], "page_030.jpg": [2], "page_062.jpg": [1],
    "page_069.jpg": [1, 2, 4], "page_080.jpg": [1], "page_081.jpg": [2],
    "page_086.jpg": [1, 5],
}

tpl_noreg = copy.deepcopy(template)
tpl_noreg.pop("reg_patch")

for f, blank in sorted(PROD.items()):
    img = omr.load_image(os.path.join(BATCH, f))
    r1 = omr.recognize_card_autoflip(img, template, read_subjective=False,
                                     segments=segments, faint_fallback=True)
    r2 = omr.recognize_card_autoflip(img, tpl_noreg, read_subjective=False,
                                     segments=segments, faint_fallback=True)
    b1 = sorted(q for q in range(1, 9) if q not in r1["choices"]
                and q not in r1["choice_ambiguous"])
    b2 = sorted(q for q in range(1, 9) if q not in r2["choices"]
                and q not in r2["choice_ambiguous"])
    print("%s 生产空白=%s | 带套准重跑空白=%s | 无套准=%s" % (f, blank, b1, b2))
    print("   无套准 choices=%s flags=%s" % (r2["choices"], r2["flags"]))
