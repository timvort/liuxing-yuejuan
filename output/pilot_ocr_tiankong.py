# -*- coding: utf-8 -*-
"""试点：英语卡 语法填空(56-65) 本地 OCR 可行性测量。
用法：
  python output/pilot_ocr_tiankong.py measure   # 空白标定图上量 10 格比例坐标，存叠加图
  python output/pilot_ocr_tiankong.py align     # 批量对齐实扫页，切出主观1横带
  python output/pilot_ocr_tiankong.py cells     # 横带 → 每卡 10 个小格
  python output/pilot_ocr_tiankong.py montage   # 拼每卡核对图（10 格横排）
几何存的是「占横带宽高的比例」，标定图与实扫同一对齐帧，直接换算。
"""
import os
import sys
import json

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.omr import align_card, crop_region, save_image


def read_gray(path):
    return cv2.imdecode(np.fromfile(path, dtype=np.uint8),
                        cv2.IMREAD_GRAYSCALE)
from app.image_prep import normalize_paper_to_aspect

TPL_PATH = os.path.join(ROOT, "templates", "英语答题卡.json")
SCAN_DIR = os.path.join(ROOT, "dist", "流星阅卷", "data", "scans", "英语",
                        "20261029_102756")
OUT_DIR = os.path.join(ROOT, "output", "pilot_fill")
BAND_DIR = os.path.join(OUT_DIR, "bands")
CELL_DIR = os.path.join(OUT_DIR, "cells")
GEOM_PATH = os.path.join(OUT_DIR, "cell_geom.json")


def load_template():
    with open(TPL_PATH, encoding="utf-8") as f:
        return json.load(f)


def align_front(gray, tpl):
    aligned, found, _ = align_card(gray, return_info=True)
    if not found:
        return None
    aspect = tpl.get("aligned_aspect")
    if aspect:
        aligned = normalize_paper_to_aspect(
            aligned, aspect, float(tpl.get("aligned_aspect_tol", 0.05)))
    return aligned


def measure():
    """几何测量：全部实扫横带做中值叠加（手写被滤掉、印刷浮现），
    找两条下划线行 → 每行按列连续段取 5 条线段即 5 个书写格。
    单元格 x=线段范围，y=线上方 70px(比例 0.28) 到线下 +8px。"""
    os.makedirs(OUT_DIR, exist_ok=True)
    tpl = load_template()
    files = sorted(f for f in os.listdir(BAND_DIR) if f.startswith("page_"))
    if len(files) < 3:
        raise SystemExit("先跑 align 生成横带")
    stack = []
    for f in files:
        im = read_gray(os.path.join(BAND_DIR, f))
        stack.append(im)
    from collections import Counter
    modal = Counter(im.shape for im in stack).most_common(1)[0][0]
    stack = [im if im.shape == modal
             else cv2.resize(im, (modal[1], modal[0])) for im in stack]
    med = np.median(np.stack(stack), axis=0).astype(np.uint8)
    h, w = med.shape[:2]
    print(f"中值带 {w}x{h}（{len(stack)} 张）")
    paper = float(np.percentile(med, 85))
    ink = med < paper - 25
    rf = ink.mean(axis=1)
    line_rows = [y for y in range(h) if rf[y] > 0.10]
    groups, cur = [], [line_rows[0]]
    for y in line_rows[1:]:
        if y - cur[-1] <= 4:
            cur.append(y)
        else:
            groups.append(cur)
            cur = [y]
    groups.append(cur)
    print("下划线行分组:", [(g[0], g[-1]) for g in groups])
    geom = {"band_rect": tpl["essay_regions"]["主观1"]["rect"],
            "band_wh": [w, h], "rows": []}
    vis = cv2.cvtColor(med, cv2.COLOR_GRAY2BGR)
    q = 56
    for g in groups[:2]:
        ly = g[len(g) // 2]
        colmask = ink[max(0, ly - 2):ly + 3].any(axis=0)
        segs, inside, start = [], False, 0
        for x, v in enumerate(colmask):
            if not inside and v:
                inside, start = True, x
            elif inside and not v:
                segs.append([start, x])
                inside = False
        if inside:
            segs.append([start, w])
        merged = []
        for sg in segs:
            if merged and sg[0] - merged[-1][1] < 15:
                merged[-1][1] = sg[1]
            else:
                merged.append(sg)
        segs = [sg for sg in merged if sg[1] - sg[0] >= w * 0.06]
        print(f"  线 y={ly} 段数 {len(segs)}:", segs)
        y0 = max(0, ly - int(h * 0.28))
        y1 = min(h, ly + 8)
        row_geom = []
        for i, (sx0, sx1) in enumerate(segs[:5]):
            row_geom.append({"q": q + i, "fx0": sx0 / w, "fx1": sx1 / w,
                             "fy0": y0 / h, "fy1": y1 / h})
            cv2.rectangle(vis, (sx0, y0), (sx1, y1), (0, 200, 0), 1)
        geom["rows"].append(row_geom)
        q += 5
    with open(GEOM_PATH, "w", encoding="utf-8") as f:
        json.dump(geom, f, ensure_ascii=False, indent=1)
    save_image(os.path.join(OUT_DIR, "geom_overlay.png"), vis)
    print("几何已存:", GEOM_PATH)


def align():
    os.makedirs(BAND_DIR, exist_ok=True)
    tpl = load_template()
    rect = tpl["essay_regions"]["主观1"]["rect"]
    pages = sorted(p for p in os.listdir(SCAN_DIR) if p.startswith("page_"))
    n_ok = 0
    for p in pages:
        gray = read_gray(os.path.join(SCAN_DIR, p))
        if gray is None:
            print("读图失败:", p)
            continue
        aligned = align_front(gray, tpl)
        if aligned is None:
            print("对齐失败:", p)
            save_image(os.path.join(BAND_DIR, p.replace(".jpg", "_FAIL.png")),
                         gray)
            continue
        band = crop_region(aligned, rect)
        save_image(os.path.join(BAND_DIR, p), band)
        n_ok += 1
    print(f"完成：{n_ok}/{len(pages)} 页已切主观1横带 → {BAND_DIR}")


def cells():
    with open(GEOM_PATH, encoding="utf-8") as f:
        geom = json.load(f)
    os.makedirs(CELL_DIR, exist_ok=True)
    bands = sorted(p for p in os.listdir(BAND_DIR) if p.startswith("page_"))
    for p in bands:
        band = read_gray(os.path.join(BAND_DIR, p))
        h, w = band.shape[:2]
        cdir = os.path.join(CELL_DIR, os.path.splitext(p)[0])
        os.makedirs(cdir, exist_ok=True)
        for row in geom["rows"]:
            for c in row:
                x0, x1 = int(c["fx0"] * w), int(c["fx1"] * w)
                y0, y1 = int(c["fy0"] * h), int(c["fy1"] * h)
                save_image(os.path.join(cdir, f"{c['q']}.png"),
                             band[y0:y1, x0:x1])
    print(f"完成：{len(bands)} 卡 ×10 格 → {CELL_DIR}")


def montage():
    """每卡一行核对图：10 格等高横排，格间画分隔线，卡名标在行首。"""
    cards = sorted(os.listdir(CELL_DIR))
    rows_img = []
    cell_h = 90
    for card in cards:
        cdir = os.path.join(CELL_DIR, card)
        tiles = []
        for q in range(56, 66):
            tile = read_gray(os.path.join(cdir, f"{q}.png"))
            if tile is None:
                tile = np.full((cell_h, 120), 255, np.uint8)
            scale = cell_h / tile.shape[0]
            tile = cv2.resize(tile, (max(1, int(tile.shape[1] * scale)), cell_h))
            cv2.rectangle(tile, (0, 0), (tile.shape[1] - 1, cell_h - 1),
                          (0, 0, 0), 1)
            tiles.append(tile)
        row = np.hstack(tiles)
        label = np.full((cell_h, 90), 255, np.uint8)
        cv2.putText(label, card.replace("page_", ""), (4, 60),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 0, 0), 2)
        rows_img.append(np.hstack([label, row]))
    wmax = max(r.shape[1] for r in rows_img)
    canvas = np.full((sum(r.shape[0] + 4 for r in rows_img), wmax), 255, np.uint8)
    y = 0
    for r in rows_img:
        canvas[y:y + r.shape[0], :r.shape[1]] = r
        y += r.shape[0] + 4
    out = os.path.join(OUT_DIR, "montage_all.png")
    save_image(out, canvas)
    print("蒙太奇已存:", out, canvas.shape)


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else "measure"
    {"measure": measure, "align": align, "cells": cells,
     "montage": montage}[action]()
