# -*- coding: utf-8 -*-
"""★ 免训练改进：格图预处理参数扫描（遮题号区宽度 / 放大倍数）。

背景（本次实测发现）：
  - 格子里印着**印刷体题号**，紧贴学生手写词左边；
  - OCR 结果里 **39% 带数字**，如 '59 hasbe' / '3 connect' / 'i9 has be'；
  - 判分侧 `clean()` 能剥掉「数字+空格」前缀（26%），但**剥不掉粘连的**
    （'i9ishs' / 'i9 has be' → 判分吃亏）。

  → 与其训练模型，不如把**印刷题号从图上遮干净**。

本实验在**人工标注真值格**上扫参数：
  - 遮题号区宽度：left mask ratio
  - 放大倍数：upscale
用**字符级准确率 + 词级完全一致 + 判分准确率**三个指标一起看。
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

from exp_gt_confusion import GT_102753, load_manifest      # noqa: E402
from ocr_engine.fuzzy_match import (clean, judge,          # noqa: E402
                                     levenshtein)
from ocr_engine.engine import OcrEngine                   # noqa: E402

MANIFEST = os.path.join(ROOT, "ocr_engine", "dataset", "manifest.tsv")
BATCH = "20261103_102753"
KEYDIR = os.path.join(ROOT, "output", "pilot_fill")


def imread_cn(p):
    try:
        return cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_COLOR)
    except Exception:
        return None


def prep(img, mask_ratio, upscale, hk_div=6):
    """engine._prep_cell 的可调参版本（口径一致，只暴露参数）。"""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    gray = gray.copy()
    th, tw = gray.shape[:2]
    gray[:, :int(tw * mask_ratio)] = 255
    binv = (gray < 200).astype(np.uint8) * 255
    hk = cv2.getStructuringElement(cv2.MORPH_RECT,
                                   (max(6, tw // hk_div), 1))
    hline = cv2.morphologyEx(binv, cv2.MORPH_OPEN, hk)
    gray[hline > 0] = 255
    big = cv2.resize(gray, None, fx=upscale, fy=upscale,
                     interpolation=cv2.INTER_CUBIC)
    return cv2.cvtColor(big, cv2.COLOR_GRAY2BGR)


def align_char_acc(r, t):
    """字符级准确率（按位对齐，正确字符数 / 真值字符数）。"""
    lo, lt = len(r), len(t)
    if lt == 0:
        return 1.0
    dp = [[0] * (lt + 1) for _ in range(lo + 1)]
    bt = [[""] * (lt + 1) for _ in range(lo + 1)]
    for i in range(1, lo + 1):
        bt[i][0] = "d"
    for j in range(1, lt + 1):
        bt[0][j] = "i"
    for i in range(1, lo + 1):
        for j in range(1, lt + 1):
            c = dp[i - 1][j - 1] + (r[i - 1] != t[j - 1])
            op = "s"
            if dp[i - 1][j] + 1 < c:
                c, op = dp[i - 1][j] + 1, "d"
            if dp[i][j - 1] + 1 < c:
                c, op = dp[i][j - 1] + 1, "i"
            dp[i][j] = c
            bt[i][j] = op
    i, j, ok = lo, lt, 0
    while i > 0 or j > 0:
        op = bt[i][j] if (i > 0 and j > 0) else ("d" if i > 0 else "i")
        if op == "s":
            if r[i - 1] == t[j - 1]:
                ok += 1
            i -= 1
            j -= 1
        elif op == "d":
            i -= 1
        else:
            j -= 1
    return ok / float(lt)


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

    keys = json.load(io.open(os.path.join(KEYDIR, "key_%s.json" % BATCH),
                             encoding="utf-8"))
    cand = sorted({clean(v) for vs in keys.values()
                   for v in (vs if isinstance(vs, list) else [vs])})

    tests = []
    for b, pg, q, rec, ans, flag in rows:
        if b != BATCH or pg not in GT_102753 or q not in GT_102753[pg]:
            continue
        truth = clean(GT_102753[pg][q])
        if not truth:
            continue
        ip = img_of.get((b, pg, q))
        im = imread_cn(ip) if ip else None
        if im is None:
            continue
        k = keys.get(q)
        acc = [clean(a) for a in (k if isinstance(k, list) else [k])]
        tests.append({"img": im, "truth": truth, "acc": acc})
    print("真值测试格：%d\n" % len(tests))

    eng = OcrEngine()
    rec_fn = eng._v6_rec()

    def ocr_with(img, mask_ratio, upscale):
        big = prep(img, mask_ratio, upscale)
        if rec_fn is None:
            return ""
        try:
            r = rec_fn(big, use_det=False, use_cls=False, use_rec=True)
            txt = "".join(r.txts) if getattr(r, "txts", None) else ""
            return re.sub(r"\s+", " ", str(txt)).strip()
        except Exception:
            return ""

    print("%-26s %10s %10s %10s %8s"
          % ("参数（遮题号比例/放大）", "字符级", "词级完全", "带数字率", "判分准确"))
    print("-" * 72)

    results = []
    for mask_ratio in (0.12, 0.18, 0.25, 0.32):
        for upscale in (3, 4):
            tot = 0.0
            exact = 0
            n = 0
            withdig = 0
            dec = ok = fn = fp = 0
            for s in tests:
                rec = ocr_with(s["img"], mask_ratio, upscale)
                r = clean(rec)
                t = s["truth"]
                n += 1
                if re.search(r"\d", rec):
                    withdig += 1
                tot += align_char_acc(r, t)
                if r == t:
                    exact += 1
                j = judge(rec, s["acc"], paper_candidates=cand,
                          threshold=2, on_low_conf="wrong")
                if j["status"] == "blank":
                    continue
                dec += 1
                real = (t == s["acc"][0]) if s["acc"] else False
                if (j["status"] == "correct") == real:
                    ok += 1
                if real and j["status"] == "wrong":
                    fn += 1
                if (not real) and j["status"] == "correct":
                    fp += 1
            ca = tot * 100.0 / n
            we = exact * 100.0 / n
            dg = withdig * 100.0 / n
            ja = ok * 100.0 / dec if dec else 0
            print("%-26s %9.1f%% %9.1f%% %9.1f%% %7.1f%%"
                  % ("mask %.2f / x%d" % (mask_ratio, upscale),
                     ca, we, dg, ja))
            results.append((mask_ratio, upscale, ca, we, dg, ja, fn, fp))

    print("\n" + "=" * 72)
    print("现状口径 = mask 0.12 / x3（engine._prep_cell 默认）")
    base = [r for r in results if r[0] == 0.12 and r[1] == 3][0]
    print("  字符级 %.1f%%  词级 %.1f%%  带数字 %.1f%%  判分 %.1f%%（漏判 %d 误给分 %d）"
          % (base[2], base[3], base[4], base[5], base[6], base[7]))
    best = max(results, key=lambda r: r[5])
    print("  最优判分：mask %.2f / x%d → 判分 %.1f%%（漏判 %d 误给分 %d）"
          % (best[0], best[1], best[5], best[6], best[7]))
    bestc = max(results, key=lambda r: r[2])
    print("  最优字符级：mask %.2f / x%d → 字符级 %.1f%%  词级 %.1f%%"
          % (bestc[0], bestc[1], bestc[2], bestc[3]))
    print("=" * 72)


if __name__ == "__main__":
    main()
