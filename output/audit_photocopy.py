# -*- coding: utf-8 -*-
"""黑白复印场景模拟：把通用卡的红印（灰度 205-245）压到黑印水平
（175-200，同物理卡实测），保留纸面/铅笔涂点，跑通用模板识别。
关注：空白题/空白块是否出幽灵、是否静默（无旗标的错读）。"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import cv2
import numpy as np
from app import omr, template as tmpl

t = tmpl.load_template(os.path.join(ROOT, "templates", "通用课时练习卡.json"))
img = omr.load_image(os.path.join(ROOT, "scans", "学生卡实扫_1.png"))
gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)
print("原图灰度分位:", np.percentile(gray, [5, 25, 50, 75, 95, 99]).round(0))

# 黑印化：205-245（红印区）→ 线性压到 172-205（黑印区）；纸面 245+ 不动，铅笔(<150)不动
mask = (gray >= 205) & (gray <= 245)
sim = gray.copy()
sim[mask] = 172 + (gray[mask] - 205) / 40.0 * 33.0
sim8 = np.clip(sim, 0, 255).astype(np.uint8)
img_sim = cv2.cvtColor(sim8, cv2.COLOR_GRAY2BGR)
print("黑印化像素数: %d (%.1f%%)" % (int(mask.sum()), 100.0 * mask.mean()))

r0 = omr.recognize_card(img, t)
r1 = omr.recognize_card(img_sim, t)


def summarize(tag, r):
    nch = len([q for q, a in r["choices"].items() if a])
    print("%-12s 考号=%r 客观=%d题 重涂=%d 低置信=%d 主观=%s" % (
        tag, r["student_no"], nch, len(r["choice_ambiguous"]),
        len(r.get("low_confidence") or []), r["sub_scores"]))
    return r


summarize("原版红印", r0)
summarize("黑白复印", r1)

# 逐题对比：复印后与原版答案的差异分类
diffs = []
for q in range(1, 46):
    a0, a1 = r0["choices"].get(q), r1["choices"].get(q)
    amb0 = r0["choice_ambiguous"].get(q)
    amb1 = r1["choice_ambiguous"].get(q)
    if a0 != a1 or amb0 != amb1:
        diffs.append((q, a0, a1, sorted(amb0 or []), sorted(amb1 or [])))
print("\n差异题 %d 个:" % len(diffs))
silent = []
for q, a0, a1, amb0, amb1 in diffs:
    lc = q in (r1.get("low_confidence") or [])
    tag = "低置信" if lc else ("重涂" if amb1 else "**静默**")
    if tag == "**静默**":
        silent.append(q)
    print("  Q%-2d 原:%s%s → 复印:%s%s [%s]" % (
        q, a0, amb0 or "", a1, amb1 or "", tag))
print("静默差异（无任何旗标）: %s" % (silent or "无"))
print("\n复印版 flags:", r1["flags"])
