# -*- coding: utf-8 -*-
"""物理课时答题卡标定扫描：TWAIN 桥接出图（与批量扫描同一快速通道），
page_cb 收处理后图存 output/phys_card_calib_20261104/。"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import cv2
from app.scanner import find_bridge_exe, scan_images_bridge

OUT = os.path.join(ROOT, "output", "phys_card_calib_20261104")
os.makedirs(OUT, exist_ok=True)

exe = find_bridge_exe()
print("bridge exe:", exe)
if not exe:
    sys.exit("未找到 twain_bridge.exe")

got = []

def _on_page(no, img):
    p = os.path.join(OUT, "card_%03d.png" % no)
    ok, buf = cv2.imencode(".png", img)
    buf.tofile(p)
    got.append(p)
    print("第 %d 页 -> %s  shape=%s" % (no, p, img.shape))

n = scan_images_bridge("DR-G2090", out_dir=os.path.join(OUT, "raw"),
                       dpi=300, gray=True, max_pages=5, page_cb=_on_page)
print("扫描完成：%d 页" % n)
for p in got:
    print("  ", p)
