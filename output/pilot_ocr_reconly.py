# -*- coding: utf-8 -*-
"""试点三b：rec-only（单行识别，跳过检测——填空格本就是单行裁切，生产的
合理拓扑）× {PP-OCRv6_mobile_rec, PP-OCRv6_medium_rec}，同预处理同 GT 评分，
并计时。用法：venv-paddle-test/Scripts/python.exe output/pilot_ocr_reconly.py
输出 bench_reconly_{mobile,medium}.json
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
    from paddleocr import TextRecognition
    variant = sys.argv[1] if len(sys.argv) > 1 else "medium"
    model = {"medium": "PP-OCRv6_medium_rec",
             "mobile": "PP-OCRv5_mobile_rec",
             "server": "PP-OCRv5_server_rec"}[variant]
    ocr = TextRecognition(model_name=model, device="cpu")
    out, t_total = {}, 0.0
    tmp = os.path.join(FILL, "_rec_tmp.png")
    for card in CARDS:
        for q in QS:
            tile = read_gray(os.path.join(CELL_DIR, card, f"{q}.png"))
            if tile is None:
                out[f"{card}-{q}"] = {"text": "", "conf": 0.0}
                continue
            big = prep(tile)
            cv2.imencode(".png", big)[1].tofile(tmp)
            t0 = time.time()
            try:
                r = ocr.predict(tmp)
                t = s = ""
                conf = 0.0
                for rr in r:
                    t = rr.get("rec_text", "")
                    s = rr.get("rec_score", 0.0)
                out[f"{card}-{q}"] = {"text": clean_text(t),
                                      "conf": round(float(conf if conf else s or 0), 3)}
            except Exception as e:
                out[f"{card}-{q}"] = {"text": "", "conf": 0.0,
                                      "err": str(e)[:80]}
            t_total += time.time() - t0
        print(card, "done", flush=True)
    with open(os.path.join(FILL, f"bench_reconly_{variant}.json"), "w",
              encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(f"saved bench_reconly_{variant}.json；总识别耗时 {t_total:.1f}s "
          f"({t_total/180:.2f}s/格)")


if __name__ == "__main__":
    main()
