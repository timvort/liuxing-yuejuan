# -*- coding: utf-8 -*-
"""v2.4.0 回归：彩色红卡「先对齐、后去红」。

2026-12-01 物理批 page_010（学号 2004）整卡丢失根因：调用方提前把彩色图
转成 R 通道——红色外框在 R 通道里消失，外框检测锁到「非选择题」黑框，
网格全部采样空白。修复后识别入口收到彩色原图 + dropout=True 时，先在外
框齐全的彩色图上对齐/几何归一，再转 R 通道读涂点。

用真实存档卡验证；存档过了保留期就 SKIP（退出码 0）。
另外验证旧路径（已是 R 通道的输入）不抛异常、行为不受影响。
"""
import io
import json
import os
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                              errors="replace")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app import omr
from app.image_prep import looks_color, dropout_red

data = os.path.join(ROOT, "dist", "流星阅卷", "data")
tpl_path = os.path.join(data, "templates", "通用课时练习卡.json")
img_path = os.path.join(data, "scans", "物理", "20261201_084114",
                        "page_010.jpg")
if not (os.path.exists(tpl_path) and os.path.exists(img_path)):
    print("SKIP  存档卡不在（保留期满已清理），跳过")
    sys.exit(0)

with open(tpl_path, encoding="utf-8") as f:
    tpl = json.load(f)
tpl["student_no_prefix"] = "00064"

img = omr.load_image(img_path)
assert looks_color(img), "存档卡应为彩色（红套印）图"

res = omr.recognize_card_autoflip(img, tpl, read_subjective=False,
                                  dropout=True)
no = res.get("student_no") or ""
n_choice = len(res.get("choices") or {}) + len(
    res.get("choice_ambiguous") or {})
assert no == "000642004", "考号应读出 000642004，实际 %r" % no
assert n_choice >= 10, "涂点应读出大半（实际 %d 题）" % n_choice
print("PASS  彩色原图+dropout=True 读出 %s，涂点 %d 题" % (no, n_choice))

# 旧路径兼容：已转换的 R 通道图不抛异常（读数可能为空，不作要求）
omr.recognize_card_autoflip(dropout_red(img), tpl, read_subjective=False,
                            dropout=True)
print("PASS  已转换 R 通道输入兼容不炸")
