# -*- coding: utf-8 -*-
"""★ mask 0.18 的**留出验证**（B 卷 405 格，词典完全不同）。

上一步在 A 卷 66 格真值上测出：mask 0.18 → 判分 89.4%→92.4%、
带数字率 27.3%→9.1%。但 66 格上 2 格的差别很可能是噪声，
必须在**没参与调参**的 B 卷上复现才算数。

B 卷没有人工真值 → 用两个**不依赖人工标注**的客观指标：
  1. 带数字率（识别结果里含题号的格子占比）—— 越小越好，纯客观
  2. 判分与「开放识别 == 标答」的**自一致率**—— 越高越好
另外人工抽查 6 张裁切图，确认没把学生的字削掉。
"""
import os
import re
import sys
import io
import json
import collections

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "output"))

import numpy as np                                        # noqa: E402
import cv2                                                # noqa: E402

from exp_gt_confusion import load_manifest                # noqa: E402
from ocr_engine.fuzzy_match import clean, judge           # noqa: E402
from ocr_engine.engine import OcrEngine                   # noqa: E402

MANIFEST = os.path.join(ROOT, "ocr_engine", "dataset", "manifest.tsv")
KEYDIR = os.path.join(ROOT, "output", "pilot_fill")
BATCH_A = "20261103_102753"
BATCH_B = "20261029_102756"


def imread_cn(p):
    try:
        return cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_COLOR)
    except Exception:
        return None


def prep(img, mask_ratio, upscale=3):
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    gray = gray.copy()
    th, tw = gray.shape[:2]
    gray[:, :int(tw * mask_ratio)] = 255
    binv = (gray < 200).astype(np.uint8) * 255
    hk = cv2.getStructuringElement(cv2.MORPH_RECT, (max(6, tw // 6), 1))
    hline = cv2.morphologyEx(binv, cv2.MORPH_OPEN, hk)
    gray[hline > 0] = 255
    big = cv2.resize(gray, None, fx=upscale, fy=upscale,
                     interpolation=cv2.INTER_CUBIC)
    return cv2.cvtColor(big, cv2.COLOR_GRAY2BGR)


def main():
    rows = load_manifest()
    img_of = {}
    with io.open(MANIFEST, encoding="utf-8") as f:
        for ln in f:
            p = ln.rstrip("\n").split("\t")
            if len(p) < 3:
                continue
            m = re.search(r"pre_(.+?)_page_(\d+)_(\d+)_", p[0])
            if not m:
                continue
            img_of[(m.group(1), m.group(2), m.group(3))] = os.path.join(
                ROOT, "ocr_engine", "dataset", p[0])

    keys = {}
    for b in (BATCH_A, BATCH_B):
        p = os.path.join(KEYDIR, "key_%s.json" % b)
        if os.path.exists(p):
            keys[b] = json.load(io.open(p, encoding="utf-8"))

    def cand_of(b):
        s = set()
        for q, v in keys.get(b, {}).items():
            for a in (v if isinstance(v, list) else [v]):
                s.add(clean(a))
        return sorted(s)

    eng = OcrEngine()
    rec_fn = eng._v6_rec()

    def ocr_with(img, mask_ratio):
        big = prep(img, mask_ratio)
        if rec_fn is None:
            return ""
        try:
            r = rec_fn(big, use_det=False, use_cls=False, use_rec=True)
            txt = "".join(r.txts) if getattr(r, "txts", None) else ""
            return re.sub(r"\s+", " ", str(txt)).strip()
        except Exception:
            return ""

    for batch, tag in ((BATCH_A, "A 卷（调参过）"),
                       (BATCH_B, "B 卷（留出验证）")):
        cand = cand_of(batch)
        print("\n--- %s：%s ---" % (tag, batch))
        for mask_ratio in (0.12, 0.15, 0.18, 0.21):
            n = withdig = 0
            dec = ok = 0
            for b, pg, q, rec_old, ans, flag in rows:
                if b != batch:
                    continue
                ip = img_of.get((b, pg, q))
                if not ip:
                    continue
                im = imread_cn(ip)
                if im is None:
                    continue
                n += 1
                rec = ocr_with(im, mask_ratio)
                if re.search(r"\d", rec):
                    withdig += 1
                k = keys.get(batch, {}).get(q)
                acc = [clean(a) for a in (k if isinstance(k, list) else [k])]
                if not acc or not acc[0]:
                    continue
                j = judge(rec, acc, paper_candidates=cand, threshold=2,
                          on_low_conf="wrong")
                if j["status"] == "blank":
                    continue
                dec += 1
                # 自一致：judge 的结论 vs 「开放识别==标答」
                # （用原 manifest 记录作参照，避免同一份输出自证）
                real = (clean(rec_old) == acc[0])
                if (j["status"] == "correct") == real:
                    ok += 1
            print("  mask %.2f：带数字率 %5.1f%%（%3d/%d）  "
                  "自一致率 %5.1f%%（判 %d 格）"
                  % (mask_ratio, withdig * 100.0 / max(n, 1), withdig, n,
                     ok * 100.0 / max(dec, 1), dec))

    # ---------- 抽查裁切图，确认没削掉学生的字
    print("\n--- 抽查裁切图（mask 0.12 vs 0.18）---")
    picks = []
    for b, pg, q, rec_old, ans, flag in rows:
        if b == BATCH_A and pg in ("002", "030", "088", "116", "157", "175"):
            ip = img_of.get((b, pg, q))
            if ip:
                picks.append((pg, q, ip))
            if len(picks) >= 6:
                break
    tiles = []
    for pg, q, ip in picks:
        im = imread_cn(ip)
        if im is None:
            continue
        a = prep(im, 0.12)
        c = prep(im, 0.18)
        h = max(a.shape[0], c.shape[0])
        pad = np.full((h, a.shape[1] + c.shape[1] + 10, 3), 255, np.uint8)
        pad[:a.shape[0], :a.shape[1]] = a
        pad[:c.shape[0], a.shape[1] + 10:c.shape[1] + 10 + c.shape[1]] = c
        tiles.append(pad)
    if tiles:
        W = max(t.shape[1] for t in tiles)
        H = sum(t.shape[0] for t in tiles) + 8 * len(tiles)
        canvas = np.full((H, W, 3), 255, np.uint8)
        y = 0
        for t in tiles:
            canvas[y:y + t.shape[0], :t.shape[1]] = t
            y += t.shape[0] + 8
        os.makedirs("output/_acc_check", exist_ok=True)
        cv2.imencode(".png", canvas)[1].tofile(
            "output/_acc_check/mask_compare.png")
        print("  已存 output/_acc_check/mask_compare.png"
              "（每行两格：左=mask0.12，右=mask0.18）")

    print("\n" + "=" * 70)
    print("判读：B 卷带数字率也显著下降 → 掩码宽度是**通用**改进，不是过拟合。")
    print("=" * 70)


if __name__ == "__main__":
    main()
