# -*- coding: utf-8 -*-
"""试点第二步：RapidOCR 逐格识别 语法填空(56-65) 手写单词。
用法：python output/pilot_ocr_run.py
输出：
  output/pilot_fill/ocr_results.json   每卡每格 {text, score, raw}
  output/pilot_fill/montage_ocr.png    标注识别结果的核对蒙太奇
  output/pilot_fill/ocr_stats.txt      逐题统计
"""
import os
import re
import json

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CELL_DIR = os.path.join(ROOT, "output", "pilot_fill", "cells")
OUT_DIR = os.path.join(ROOT, "output", "pilot_fill")


def read_gray(path):
    return cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)


def save_image(path, img):
    ok, buf = cv2.imencode(os.path.splitext(path)[1], img)
    if ok:
        buf.tofile(path)


def clean_text(text):
    """只留字母/撇号/连字符，去题号、下划线噪声；统一小写。"""
    t = text.lower()
    t = re.sub(r"[^a-z'\-]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def main():
    from rapidocr_onnxruntime import RapidOCR
    ocr = RapidOCR()
    cards = sorted(os.listdir(CELL_DIR))
    results = {}
    tile_w_max = 0
    rows_img = []
    cell_h = 96
    n_empty = {}
    n_ok = {}
    conf_sum = {}
    for card in cards:
        cdir = os.path.join(CELL_DIR, card)
        tiles = []
        row_res = {}
        for q in range(56, 66):
            tile = read_gray(os.path.join(cdir, f"{q}.png"))
            if tile is None:
                tile = np.full((cell_h, 200), 255, np.uint8)
            # 预处理：遮印刷题号区（左 12%）、去印刷下划线（长横线形态学）
            th, tw0 = tile.shape
            tile = tile.copy()
            tile[:, :int(tw0 * 0.12)] = 255
            binv = (tile < 200).astype(np.uint8) * 255
            hk = cv2.getStructuringElement(cv2.MORPH_RECT, (tw0 // 6, 1))
            hline = cv2.morphologyEx(binv, cv2.MORPH_OPEN, hk)
            tile[hline > 0] = 255
            # 放大 3 倍利于小字识别
            big = cv2.resize(tile, None, fx=3, fy=3,
                             interpolation=cv2.INTER_CUBIC)
            res, _ = ocr(cv2.cvtColor(big, cv2.COLOR_GRAY2BGR))
            texts = []
            if res:
                for box, text, score in res:
                    x_left = min(p[0] for p in box) / 3.0  # 回到原尺度
                    t = clean_text(text)
                    # 1-2 位纯数字 = 印刷题号，丢弃
                    if re.fullmatch(r"\d{1,2}", t.replace(" ", "")):
                        continue
                    if t:
                        texts.append((x_left, t, float(score)))
            # 多框按 x 顺序拼接（长答案被检测器拆成多段）
            texts.sort(key=lambda x: x[0])
            joined = " ".join(t for _, t, _ in texts).strip()
            conf = max((c for _, _, c in texts), default=0.0)
            best = (joined, conf)
            row_res[str(q)] = {"text": best[0], "score": round(best[1], 3)}
            qn = str(q)
            n_empty[qn] = n_empty.get(qn, 0) + (0 if best[0] else 1)
            if best[0]:
                n_ok[qn] = n_ok.get(qn, 0) + 1
                conf_sum[qn] = conf_sum.get(qn, 0.0) + best[1]
            # 拼 tile：上手写图，下识别文本
            scale = cell_h / tile.shape[0]
            tw = max(60, int(tile.shape[1] * scale))
            t2 = cv2.resize(tile, (tw, cell_h))
            t3 = cv2.cvtColor(t2, cv2.COLOR_GRAY2BGR)
            tag = np.full((34, tw, 3), 255, np.uint8)
            cv2.putText(tag, f"{best[0]} {best[1]:.2f}" if best[0] else "--",
                        (3, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.5,
                        (0, 120, 0) if best[0] else (0, 0, 255), 1)
            tiles.append(np.vstack([tag, t3]))
            tile_w_max = max(tile_w_max, tw)
        results[card] = row_res
        rows_img.append((card, tiles))
    # 对齐宽度拼蒙太奇
    label_w = 90
    canvas_rows = []
    for card, tiles in rows_img:
        fixed = []
        for t in tiles:
            if t.shape[1] < tile_w_max:
                pad = np.full((t.shape[0], tile_w_max - t.shape[1], 3),
                              255, np.uint8)
                t = np.hstack([t, pad])
            fixed.append(t)
        label = np.full((fixed[0].shape[0], label_w, 3), 255, np.uint8)
        cv2.putText(label, card.replace("page_", ""), (4, 70),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 0, 0), 2)
        canvas_rows.append(np.hstack([label] + fixed))
    W = max(r.shape[1] for r in canvas_rows)
    H = sum(r.shape[0] + 4 for r in canvas_rows)
    canvas = np.full((H, W, 3), 255, np.uint8)
    y = 0
    for r in canvas_rows:
        canvas[y:y + r.shape[0], :r.shape[1]] = r
        y += r.shape[0] + 4
    save_image(os.path.join(OUT_DIR, "montage_ocr.png"), canvas)
    with open(os.path.join(OUT_DIR, "ocr_results.json"), "w",
              encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=1)
    lines = ["q\t识别非空\t平均conf"]
    for q in map(str, range(56, 66)):
        lines.append(f"{q}\t{n_ok.get(q,0)}/41\t"
                     f"{(conf_sum.get(q,0)/max(1,n_ok.get(q,1))):.3f}")
    with open(os.path.join(OUT_DIR, "ocr_stats.txt"), "w",
              encoding="utf-8") as f:
        f.write("\n".join(lines))
    print("\n".join(lines))
    print("montage_ocr.png / ocr_results.json 已存")


if __name__ == "__main__":
    main()
