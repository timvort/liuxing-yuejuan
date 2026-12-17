# -*- coding: utf-8 -*-
"""试点三：RapidOCR(PP-OCRv4, 生产 venv) vs PaddleOCR(PP-OCRv5, 测试 venv)
同一批格子、同一套预处理（pilot_ocr_run.py 的口径），输出逐格识别结果供
对比与人工裁决。

用法：
  生产 venv:  venv-TIM-WORK/Scripts/python.exe output/pilot_ocr_v5_bench.py rapid
  测试 venv:  venv-paddle-test/Scripts/python.exe output/pilot_ocr_v5_bench.py paddle
输出：output/pilot_fill/bench_<rapid|paddle>.json
"""
import os
import re
import sys
import json

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CELL_DIR = os.path.join(ROOT, "output", "pilot_fill", "cells")
OUT_DIR = os.path.join(ROOT, "output", "pilot_fill")
CARDS = [f"page_{i:03d}" for i in range(1, 19)]     # 与人工真值一致的 18 卡
QS = list(range(56, 66))


def read_gray(path):
    return cv2.imdecode(np.fromfile(path, dtype=np.uint8),
                        cv2.IMREAD_GRAYSCALE)


def clean_text(text):
    """同 pilot_ocr_run.py：只留字母/撇号/连字符，小写。"""
    t = str(text).lower()
    t = re.sub(r"[^a-z'\-]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def prep(tile):
    """与 pilot_ocr_run.py 相同：遮题号区、去印刷下划线、3 倍放大。"""
    th, tw0 = tile.shape
    tile = tile.copy()
    tile[:, :int(tw0 * 0.12)] = 255
    binv = (tile < 200).astype(np.uint8) * 255
    hk = cv2.getStructuringElement(cv2.MORPH_RECT, (tw0 // 6, 1))
    hline = cv2.morphologyEx(binv, cv2.MORPH_OPEN, hk)
    tile[hline > 0] = 255
    return cv2.resize(tile, None, fx=3, fy=3,
                      interpolation=cv2.INTER_CUBIC)


def run_rapid():
    from rapidocr_onnxruntime import RapidOCR
    ocr = RapidOCR()
    out = {}
    for card in CARDS:
        for q in QS:
            tile = read_gray(os.path.join(CELL_DIR, card, f"{q}.png"))
            if tile is None:
                out[f"{card}-{q}"] = {"text": "", "conf": 0.0}
                continue
            big = prep(tile)
            res, _ = ocr(cv2.cvtColor(big, cv2.COLOR_GRAY2BGR))
            texts = []
            if res:
                for box, text, score in res:
                    x_left = min(p[0] for p in box) / 3.0
                    t = clean_text(text)
                    if re.fullmatch(r"\d{1,2}", t.replace(" ", "")):
                        continue
                    if t:
                        texts.append((x_left, t, float(score)))
            texts.sort(key=lambda x: x[0])
            joined = " ".join(t for _, t, _ in texts).strip()
            conf = max((c for _, _, c in texts), default=0.0)
            out[f"{card}-{q}"] = {"text": joined, "conf": round(conf, 3)}
    return out


def run_paddle():
    from paddleocr import PaddleOCR
    try:
        ocr = PaddleOCR(use_doc_orientation_classify=False,
                        use_doc_unwarping=False,
                        use_textline_orientation=False,
                        enable_mkldnn=False,       # 3.3.x Windows CPU oneDNN bug
                        lang="en")
    except TypeError:
        ocr = PaddleOCR(use_doc_orientation_classify=False,
                        use_doc_unwarping=False,
                        use_textline_orientation=False,
                        lang="en")
    out = {}
    for card in CARDS:
        for q in QS:
            tile = read_gray(os.path.join(CELL_DIR, card, f"{q}.png"))
            if tile is None:
                out[f"{card}-{q}"] = {"text": "", "conf": 0.0}
                continue
            big = prep(tile)
            tmp = os.path.join(OUT_DIR, "_bench_tmp.png")
            cv2.imencode(".png", big)[1].tofile(tmp)
            try:
                res = ocr.predict(tmp)
                texts = []
                for r in res:
                    t_list = list(r.get("rec_texts", []) or [])
                    s_list = list(r.get("rec_scores", []) or [])
                    boxes = r.get("rec_boxes", None)
                    if boxes is None:
                        boxes = r.get("dt_polys", None)
                    if boxes is None:
                        b_list = [None] * len(t_list)
                    else:
                        boxes = np.asarray(boxes)
                        b_list = [boxes[i] for i in range(len(t_list))]
                    for bx, t, s in zip(b_list, t_list, s_list):
                        if bx is None:
                            x_left = 0.0
                        else:
                            arr = np.asarray(bx)
                            if arr.ndim == 1:      # [x1,y1,x2,y2]
                                x_left = float(arr[0]) / 3.0
                            else:                  # 多点多行
                                x_left = float(arr[:, 0].min()) / 3.0
                        texts.append((x_left, clean_text(t), float(s)))
            finally:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
            texts = [x for x in texts
                     if not re.fullmatch(r"\d{1,2}", x[1].replace(" ", ""))]
            texts.sort(key=lambda x: x[0])
            joined = " ".join(t for _, t, _ in texts).strip()
            conf = max((c for _, _, c in texts), default=0.0)
            out[f"{card}-{q}"] = {"text": joined, "conf": round(conf, 3)}
        print(card, "done", flush=True)
    return out


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "rapid"
    res = run_rapid() if mode == "rapid" else run_paddle()
    with open(os.path.join(OUT_DIR, f"bench_{mode}.json"), "w",
              encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    print("saved", f"bench_{mode}.json", len(res), "cells")
