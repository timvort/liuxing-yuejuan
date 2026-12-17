# -*- coding: utf-8 -*-
"""诊断：红印原版在 v1.30.5（守卫关）与 v1.30.6（守卫开）下的逐块差异，
dump 触发守卫的块的救援矩阵。"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import cv2
import numpy as np
from app import omr, template as tmpl

t = tmpl.load_template(os.path.join(ROOT, "templates", "通用课时练习卡.json"))
img = omr.load_image(os.path.join(ROOT, "scans", "学生卡实扫_1.png"))

# 收集守卫命中记录：包一层
hits = []
_orig = omr._print_signature


def spy(mat, tol=omr.PRINT_SIG_TOL):
    r = _orig(mat, tol)
    if r:
        hits.append(np.array(mat, dtype=float).round(3).tolist())
    return r


omr._print_signature = spy
r_on = omr.recognize_card(img, t)
omr._print_signature = _orig

# v1.30.5 行为：守卫恒 False
omr._print_signature = lambda mat, tol=omr.PRINT_SIG_TOL: False
r_off = omr.recognize_card(img, t)
omr._print_signature = _orig


def summary(tag, r):
    ch = sorted(q for q, a in r["choices"].items() if a)
    amb = sorted(r["choice_ambiguous"].keys())
    print("%s 客观%d题%s 重涂%s 低置信%s" % (
        tag, len(ch), ch, amb, sorted(r.get("low_confidence") or [])))


summary("守卫关(v1.30.5):", r_off)
summary("守卫开(v1.30.6):", r_on)

lost = []
for q in sorted(set(r_off["choices"]) | set(r_off["choice_ambiguous"])):
    if q not in r_on["choices"] and q not in r_on["choice_ambiguous"]:
        lost.append(q)
gained = [q for q in set(r_on["choices"]) | set(r_on["choice_ambiguous"])
          if q not in r_off["choices"] and q not in r_off["choice_ambiguous"]]
print("丢失:", lost, " 新增:", gained)
print("\n守卫命中 %d 次，命中块矩阵:" % len(hits))
for h in hits:
    for row in h:
        print("  ", row)
    print("  ---")
