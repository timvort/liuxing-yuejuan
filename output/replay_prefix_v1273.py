# -*- coding: utf-8 -*-
"""考号前缀免识别（student_no_prefix）重放验证：
注入前缀 00064 后重跑问题页 + 正常页，核对名单。"""
import json
import os
import sys
import io

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
import cv2
from app import omr

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
tpl = json.load(open(os.path.join(
    ROOT, "dist", "流星阅卷", "data", "templates", "通用课时练习卡.json"),
    encoding="utf-8"))
BASE = os.path.join(ROOT, "dist", "流星阅卷", "data", "scans", "物理",
                    "20261028_154303")

roster = {}
with open(os.path.join(ROOT, "dist", "流星阅卷", "data", "名单模板.csv"),
          encoding="utf-8-sig") as f:
    import csv
    for r in csv.reader(f):
        if r and r[0].strip().isdigit():
            roster[r[0].strip()] = r[1].strip() if len(r) > 1 else ""


def rd(p):
    return cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_COLOR)


# 无前缀 vs 有前缀 对照
pages = ["page_001", "page_007", "page_008", "page_041", "page_048",
         "page_060", "page_077", "page_084", "page_044", "page_064",
         "page_080"]
for tag, t in (("无前缀", dict(tpl)), ("前缀00064", {**tpl, "student_no_prefix": "00064"})):
    print(f"== {tag} ==")
    for pg in pages:
        res = omr.recognize_card_autoflip(
            rd(os.path.join(BASE, pg + ".jpg")), t, page_name=pg,
            read_subjective=True, dropout=True,
            segments=set(range(1, 11)), faint_fallback=True)
        no = res.get("student_no", "")
        pf = [f for f in res.get("flags", []) if "前缀" in f]
        print(f"  {pg}: {no!r}"
              + (f" ({roster.get(no, '??不在名单')})" if no else "")
              + ("  [前缀校验旗标!]" if pf else ""))
