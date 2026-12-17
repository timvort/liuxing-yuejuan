# -*- coding: utf-8 -*-
"""对比两引擎结果 → 生成人工裁决蒙太奇（分歧格 + 随机抽样一致格），
并输出待裁决清单。格图旁不标引擎输出（防先入为主），输出在对照清单里。"""
import os
import json
import random

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FILL = os.path.join(ROOT, "output", "pilot_fill")
CELL_DIR = os.path.join(FILL, "cells")

random.seed(42)


def read_gray(path):
    return cv2.imdecode(np.fromfile(path, dtype=np.uint8),
                        cv2.IMREAD_GRAYSCALE)


def prep(tile, th=110):
    th0, tw0 = tile.shape
    tile = tile.copy()
    tile[:, :int(tw0 * 0.12)] = 255
    binv = (tile < 200).astype(np.uint8) * 255
    hk = cv2.getStructuringElement(cv2.MORPH_RECT, (tw0 // 6, 1))
    hline = cv2.morphologyEx(binv, cv2.MORPH_OPEN, hk)
    tile[hline > 0] = 255
    scale = th / th0
    return cv2.resize(tile, (int(tw0 * scale), th),
                      interpolation=cv2.INTER_CUBIC)


def main():
    rapid = json.load(open(os.path.join(FILL, "bench_rapid.json"),
                           encoding="utf-8"))
    paddle = json.load(open(os.path.join(FILL, "bench_paddle.json"),
                            encoding="utf-8"))
    keys = sorted(rapid.keys())
    rows = []
    for k in keys:
        rt = rapid[k]["text"]
        pt = paddle[k]["text"]
        agree = (rt == pt)
        rows.append({"key": k, "rapid": rt, "paddle": pt, "agree": agree})
    dis = [r for r in rows if not r["agree"]]
    agr = [r for r in rows if r["agree"]]
    sample_agr = random.sample(agr, min(40, len(agr)))
    adjud = dis + sample_agr
    random.shuffle(adjud)

    # 蒙太奇：每页 20 格（4x5），格图上方只标 key
    Z = 2.0
    TH = 110
    per_page, COLS = 20, 4
    pages = []
    for i in range(0, len(adjud), per_page):
        chunk = adjud[i:i + per_page]
        rows_imgs = []
        W = 0
        for r0 in range(0, len(chunk), COLS):
            row = []
            for c in range(COLS):
                if r0 + c >= len(chunk):
                    break
                item = chunk[r0 + c]
                card, q = item["key"].split("-")
                tile = prep(read_gray(os.path.join(
                    CELL_DIR, card, f"{q}.png")))
                tile = cv2.resize(tile, None, fx=Z, fy=Z,
                                  interpolation=cv2.INTER_CUBIC)
                tag = np.full((30, tile.shape[1], 3), 30, np.uint8)
                cv2.putText(tag, item["key"], (4, 22),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.6,
                            (255, 255, 80), 2)
                row.append(np.vstack([tag,
                                      cv2.cvtColor(tile,
                                                   cv2.COLOR_GRAY2BGR)]))
            w = max(x.shape[1] for x in row)
            fixed = []
            for x in row:
                if x.shape[1] < w:
                    pad = np.full((x.shape[0], w - x.shape[1], 3),
                                  255, np.uint8)
                    x = np.hstack([x, pad])
                fixed.append(x)
            rows_imgs.append(np.hstack(
                [np.full((fixed[0].shape[0], 6, 3), 90, np.uint8)]
                + fixed))
        W = max(x.shape[1] for x in rows_imgs)
        H = sum(x.shape[0] + 6 for x in rows_imgs)
        canvas = np.full((H, W, 3), 255, np.uint8)
        y = 0
        for x in rows_imgs:
            if x.shape[1] < W:
                pad = np.full((x.shape[0], W - x.shape[1], 3),
                              255, np.uint8)
                x = np.hstack([x, pad])
            canvas[y:y + x.shape[0]] = x
            y += x.shape[0] + 6
        pno = i // per_page + 1
        out = os.path.join(FILL, f"adj_{pno:02d}.png")
        cv2.imencode(".png", canvas)[1].tofile(out)
        pages.append(out)
        print(out, canvas.shape)

    with open(os.path.join(FILL, "adjudication_list.json"), "w",
              encoding="utf-8") as f:
        json.dump({"items": adjud, "pages": pages,
                   "n_disagree": len(dis), "n_agree": len(agr)},
                  f, ensure_ascii=False, indent=1)
    print(f"分歧 {len(dis)} / 一致 {len(agr)}；裁决格 {len(adjud)}")


if __name__ == "__main__":
    main()
