# -*- coding: utf-8 -*-
"""按界面真实链路复现物理卡识别，对照存档结果。"""
import json
import os
import sys

ROOT = "C:/liuxing-yuejuan"
sys.path.insert(0, ROOT)
from app import omr  # noqa: E402
from app.image_prep import looks_color, dropout_red  # noqa: E402

DATA = os.path.join(ROOT, "dist", "流星阅卷", "data")
saved = {r["_img"]: r for r in json.load(
    open(os.path.join(DATA, "subjects", "物理", "results.json"), encoding="utf-8"))["omr_results"]}
tpl = json.load(open(os.path.join(DATA, "templates", "物理课时练习卡.json"), encoding="utf-8"))
settings = json.load(open(os.path.join(DATA, "subjects", "物理", "settings.json"), encoding="utf-8"))
segments = settings["objective_segments"]

names = ["page_001.jpg", "page_005.jpg", "page_007.jpg", "page_017.jpg", "page_018.jpg"]
for name in names:
    path = os.path.join(DATA, "scans", "物理", "20261120_082653", name)
    img = omr.load_image(path)
    drop = looks_color(img)
    if drop:
        img = dropout_red(img)
    res = omr.recognize_card_autoflip(
        img, tpl, page_name=name, read_subjective=False,
        dropout=drop, segments=segments, faint_fallback=True,
        sub_ids=set(), stripes_fix=True)
    old = saved.get(path) or saved.get(path.replace("/", "\\")) or {}
    print("\n===", name, "dropout=", drop, "===")
    print("saved choices:", {k: old.get("choices", {}).get(k) for k in map(str, range(1, 12))})
    print("fresh choices:", {k: res.get("choices", {}).get(k) for k in map(str, range(1, 12))})
    print("saved amb:", {k: v for k, v in (old.get("choice_ambiguous") or {}).items()})
    print("fresh amb:", {k: v for k, v in (res.get("choice_ambiguous") or {}).items()})
