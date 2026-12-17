# -*- coding: utf-8 -*-
"""试点三c：RapidOCR 3.x + PP-OCRv5_server_rec ONNX rec-only 基准。
（官方 onnx 模型，零转换）输出 bench_reconly_v6small.json
用法：venv-paddle-test/Scripts/python.exe output/pilot_ocr_rapid3.py
"""
import os
import re
import sys
import json
import time

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FILL = os.path.join(ROOT, "output", "pilot_fill")
CELL_DIR = os.path.join(FILL, "cells")
CARDS = [f"page_{i:03d}" for i in range(1, 19)]
QS = list(range(56, 66))


def read_gray(path):
    return cv2.imdecode(np.fromfile(path, dtype=np.uint8),
                        cv2.IMREAD_GRAYSCALE)


def clean_text(text):
    t = str(text).lower()
    t = re.sub(r"[^a-z'\-]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def prep(tile):
    th, tw0 = tile.shape
    tile = tile.copy()
    tile[:, :int(tw0 * 0.12)] = 255
    binv = (tile < 200).astype(np.uint8) * 255
    hk = cv2.getStructuringElement(cv2.MORPH_RECT, (tw0 // 6, 1))
    hline = cv2.morphologyEx(binv, cv2.MORPH_OPEN, hk)
    tile[hline > 0] = 255
    return cv2.resize(tile, None, fx=3, fy=3,
                      interpolation=cv2.INTER_CUBIC)


def main():
    from rapidocr import RapidOCR, OCRVersion, ModelType
    ocr = RapidOCR(params={"Rec.ocr_version": OCRVersion.PPOCRV6})
    out, t_total = {}, 0.0
    for card in CARDS:
        for q in QS:
            tile = read_gray(os.path.join(CELL_DIR, card, f"{q}.png"))
            if tile is None:
                out[f"{card}-{q}"] = {"text": "", "conf": 0.0}
                continue
            big = prep(tile)
            rgb = cv2.cvtColor(big, cv2.COLOR_GRAY2RGB)
            t0 = time.time()
            try:
                r = ocr(rgb, use_det=False, use_cls=False, use_rec=True)
                txt = "".join(r.txts) if r.txts else ""
                conf = float(r.scores[0]) if r.scores else 0.0
                out[f"{card}-{q}"] = {"text": clean_text(txt),
                                      "conf": round(conf, 3)}
            except Exception as e:
                out[f"{card}-{q}"] = {"text": "", "conf": 0.0,
                                      "err": str(e)[:80]}
            t_total += time.time() - t0
        print(card, "done", flush=True)
    with open(os.path.join(FILL, "bench_reconly_v6small.json"), "w",
              encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(f"saved；总耗时 {t_total:.1f}s ({t_total/180:.2f}s/格)")


if __name__ == "__main__":
    main()
