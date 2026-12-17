# -*- coding: utf-8 -*-
"""为 PaddleOCR 对比试点建「干净真值蒙太奇」：只放手写（轻预处理遮题号/
去印刷下划线），带 card/q 标签，供人工（视觉模型）转录真值。"""
import os
import re
import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CELL_DIR = os.path.join(ROOT, "output", "pilot_fill", "cells")
OUT_DIR = os.path.join(ROOT, "output", "pilot_fill", "gt_pages")
os.makedirs(OUT_DIR, exist_ok=True)

CARDS = sorted(os.listdir(CELL_DIR))
QS = list(range(56, 66))
TH = 110                      # 统一行高


def read_gray(path):
    return cv2.imdecode(np.fromfile(path, dtype=np.uint8),
                        cv2.IMREAD_GRAYSCALE)


def prep(tile):
    if tile is None:
        tile = np.full((TH, 300), 255, np.uint8)
    th, tw0 = tile.shape
    tile = tile.copy()
    tile[:, :int(tw0 * 0.12)] = 255          # 遮印刷题号
    binv = (tile < 200).astype(np.uint8) * 255
    hk = cv2.getStructuringElement(cv2.MORPH_RECT, (tw0 // 6, 1))
    hline = cv2.morphologyEx(binv, cv2.MORPH_OPEN, hk)
    tile[hline > 0] = 255                    # 去印刷下划线
    scale = TH / tile.shape[0]
    tw = int(tile.shape[1] * scale)
    return cv2.resize(tile, (tw, TH),
                      interpolation=cv2.INTER_CUBIC)


def main():
    # 布局：每页 4 列卡 × 5 行题 = 20 格；2x 放大便于读
    ZOOM = 2.0
    COLS, ROWS = 4, 5
    TAG_H, TAG_W = 30, 9999
    cells = [(c, q) for c in CARDS for q in QS]
    per_page = COLS * ROWS
    page_no = 0
    for i in range(0, len(cells), per_page):
        chunk = cells[i:i + per_page]
        grid = []
        W_COL = 0
        rows_imgs = []
        for r in range(ROWS):
            row = []
            for c in range(COLS):
                idx = r * COLS + c
                if idx >= len(chunk):
                    break
                card, q = chunk[idx]
                tile = prep(read_gray(os.path.join(
                    CELL_DIR, card, f"{q}.png")))
                tile = cv2.resize(tile, None, fx=ZOOM, fy=ZOOM,
                                  interpolation=cv2.INTER_CUBIC)
                tag = np.full((TAG_H, tile.shape[1], 3), 30, np.uint8)
                cv2.putText(tag, f"{card.replace('page_', '')}-{q}",
                            (4, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.62,
                            (255, 255, 80), 2)
                row.append(np.vstack([tag,
                                      cv2.cvtColor(tile,
                                                   cv2.COLOR_GRAY2BGR)]))
            if not row:
                continue
            w = max(x.shape[1] for x in row)
            fixed = []
            for x in row:
                if x.shape[1] < w:
                    pad = np.full((x.shape[0], w - x.shape[1], 3),
                                  255, np.uint8)
                    x = np.hstack([x, pad])
                fixed.append(x)
            W_COL = max(W_COL, w)
            rows_imgs.append(np.hstack([np.full(
                (fixed[0].shape[0], 6, 3), 90, np.uint8)] + fixed))
        W = max(x.shape[1] for x in rows_imgs)
        H = sum(x.shape[0] + 6 for x in rows_imgs)
        canvas = np.full((H, W, 3), 255, np.uint8)
        yoff = 0
        for x in rows_imgs:
            if x.shape[1] < W:
                pad = np.full((x.shape[0], W - x.shape[1], 3),
                              255, np.uint8)
                x = np.hstack([x, pad])
            canvas[yoff:yoff + x.shape[0]] = x
            yoff += x.shape[0] + 6
        page_no += 1
        out = os.path.join(OUT_DIR, f"gt_{page_no:02d}.png")
        cv2.imencode(".png", canvas)[1].tofile(out)
        print(out, canvas.shape)


if __name__ == "__main__":
    main()
