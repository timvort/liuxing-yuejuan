# -*- coding: utf-8 -*-
"""★ 遮题号方案 v2：安全自适应（自适应 + 固定兜底 + 绝不削手写）。

已实测的三个事实：
  1. 固定 0.18 → 削掉学生手写首字母（62.png: techniques → echniques）
  2. 纯自适应 → 只在 5% 格子生效，题号与手写多数粘连 → 带数字率没降
  3. 判分层用**模糊匹配**，掉 1 个首字母其实还判得对（距离=1 ≤ 阈值2）
     → 「削首字母」在判分层代价小，但在**识别层**代价大（用户要看原始识别）

设计：mask_cut = min(固定兜底宽度, 手写首列)  —— 只遮到「手写开始之前」
  - 若能分辨出独立的题号墨块 → 遮到该块末尾（精确）
  - 否则 → 用固定兜底宽度，但**不超过手写首列**
  - 永远不遮到手写

「手写首列」怎么定？用**墨块的连通性**：从右往左看，连续墨块；或用列墨量
的「从左往右第一个进入密集区的位置」。更稳的做法：
  - 找**最长连续墨块**（那一定是手写词）
  - 遮罩上界 = 该块的左端 − 小余量
  - 这样即使题号与手写粘连，也只会遮掉粘连处左侧的那一点点（其实是题号）

本脚本对 4 个方案做 A 卷真值 + B 卷留出 + 62.png 单点复现。
"""
import io
import json
import os
import re
import sys

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "output"))

from exp_gt_confusion import GT_102753, load_manifest      # noqa: E402
from ocr_engine.fuzzy_match import clean, judge            # noqa: E402
from ocr_engine.features import qnum_mask_cut              # noqa: E402

MANIFEST = os.path.join(ROOT, "ocr_engine", "dataset", "manifest.tsv")
KEYDIR = os.path.join(ROOT, "output", "pilot_fill")
BATCH_A = "20261103_102753"
BATCH_B = "20261029_102756"
OUT = os.path.join(ROOT, "output", "_acc_check", "mask_strategies2.txt")

rep = []


def w(s=""):
    rep.append(str(s))


def imread_cn(p):
    try:
        return cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_COLOR)
    except Exception:
        return None


def _hline_mask(gray):
    th, tw = gray.shape[:2]
    binv = (gray < 200).astype(np.uint8) * 255
    hk = cv2.getStructuringElement(cv2.MORPH_RECT, (max(6, tw // 6), 1))
    return cv2.morphologyEx(binv, cv2.MORPH_OPEN, hk)


def _blocks(col_ink, limit):
    blocks = []
    inb = False
    for x in range(limit):
        if col_ink[x] > 0 and not inb:
            inb, start = True, x
        elif col_ink[x] == 0 and inb:
            inb = False
            blocks.append((start, x - 1))
    if inb:
        blocks.append((start, limit - 1))
    return blocks


def prep(img, mode, upscale=3):
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    gray = gray.copy()
    th, tw = gray.shape[:2]
    if mode == "fixed12":
        gray[:, :int(tw * 0.12)] = 255
    elif mode == "fixed18":
        gray[:, :int(tw * 0.18)] = 255
    elif mode == "safe12":
        c = qnum_mask_cut(gray, fallback=0.12)
        if c:
            gray[:, :c] = 255
    elif mode == "safe18":
        c = qnum_mask_cut(gray, fallback=0.18)
        if c:
            gray[:, :c] = 255
    hl = _hline_mask(gray)
    gray[hl > 0] = 255
    big = cv2.resize(gray, None, fx=upscale, fy=upscale,
                     interpolation=cv2.INTER_CUBIC)
    return cv2.cvtColor(big, cv2.COLOR_GRAY2BGR)


def align_char_acc(r, t):
    lo, lt = len(r), len(t)
    if lt == 0:
        return 1.0
    dp = [[0] * (lt + 1) for _ in range(lo + 1)]
    for i in range(1, lo + 1):
        dp[i][0] = i
    for j in range(1, lt + 1):
        dp[0][j] = j
    for i in range(1, lo + 1):
        for j in range(1, lt + 1):
            c = dp[i - 1][j - 1] + (r[i - 1] != t[j - 1])
            c = min(c, dp[i - 1][j] + 1, dp[i][j - 1] + 1)
            dp[i][j] = c
    return (lt - dp[lo][lt]) / float(lt)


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

    candA, candB = cand_of(BATCH_A), cand_of(BATCH_B)

    from rapidocr import OCRVersion, RapidOCR
    import onnxruntime as ort
    so = ort.SessionOptions()
    so.enable_cpu_mem_arena = False
    so.intra_op_num_threads = 2
    so.inter_op_num_threads = 1
    ort.set_default_logger_severity(3)
    rec = RapidOCR(params={"Rec.ocr_version": OCRVersion.PPOCRV6})
    rec(np.full((48, 320, 3), 255, np.uint8), use_det=False, use_cls=False,
        use_rec=True)

    def ocr(img, mode):
        big = prep(img, mode)
        try:
            r = rec(big, use_det=False, use_cls=False, use_rec=True)
            txt = "".join(r.txts) if getattr(r, "txts", None) else ""
            return re.sub(r"\s+", " ", str(txt)).strip()
        except Exception:
            return ""

    MODES = ["fixed12", "fixed18", "safe12", "safe18"]
    LBL = {"fixed12": "固定 0.12（旧）", "fixed18": "固定 0.18",
           "safe12": "安全自适应(兜底12%)", "safe18": "安全自适应(兜底18%)"}

    tests = []
    for b, pg, q, rec_old, ans, flag in rows:
        if b != BATCH_A or pg not in GT_102753 or q not in GT_102753[pg]:
            continue
        truth = clean(GT_102753[pg][q])
        if not truth:
            continue
        ip = img_of.get((b, pg, q))
        img = imread_cn(ip) if ip else None
        if img is None:
            continue
        k = keys.get(BATCH_A, {}).get(q)
        acc = [clean(a) for a in (k if isinstance(k, list) else [k])]
        tests.append({"img": img, "truth": truth, "acc": acc})

    w("== A 卷人工真值（%d 格）==" % len(tests))
    w("%-22s %9s %9s %10s %9s %6s %6s"
      % ("方案", "字符级", "词级完全", "带数字率", "判分准确", "漏判", "误给分"))
    w("-" * 80)
    for mode in MODES:
        tot = exact = withdig = dec = ok = fn = fp = 0
        for s in tests:
            r_txt = ocr(s["img"], mode)
            r = clean(r_txt)
            t = s["truth"]
            tot += align_char_acc(r, t)
            if r == t:
                exact += 1
            if re.search(r"\d", r_txt):
                withdig += 1
            j = judge(r_txt, s["acc"], paper_candidates=candA, threshold=2,
                      on_low_conf="wrong")
            if j["status"] == "blank":
                continue
            dec += 1
            real = (t == s["acc"][0]) if s["acc"] else False
            got_right = (j["status"] == "correct")
            if got_right == real:
                ok += 1
            if real and not got_right:
                fn += 1
            if (not real) and got_right:
                fp += 1
        n = len(tests)
        w("%-22s %8.1f%% %8.1f%% %9.1f%% %8.1f%% %6d %6d"
          % (LBL[mode], tot * 100.0 / n, exact * 100.0 / n,
             withdig * 100.0 / n, ok * 100.0 / max(dec, 1), fn, fp))

    w()
    w("== B 卷留出 ==")
    w("%-22s %11s %11s %s" % ("方案", "带数字率", "自一致率", "样本"))
    w("-" * 60)
    btests = []
    for b, pg, q, rec_old, ans, flag in rows:
        if b != BATCH_B:
            continue
        ip = img_of.get((b, pg, q))
        if not ip:
            continue
        img = imread_cn(ip)
        if img is None:
            continue
        k = keys.get(BATCH_B, {}).get(q)
        acc = [clean(a) for a in (k if isinstance(k, list) else [k])]
        btests.append({"img": img, "acc": acc, "rec": rec_old})
    for mode in MODES:
        n = withdig = dec = ok = 0
        for s in btests:
            r_txt = ocr(s["img"], mode)
            if re.search(r"\d", r_txt):
                withdig += 1
            if not s["acc"] or not s["acc"][0]:
                continue
            j = judge(r_txt, s["acc"], paper_candidates=candB, threshold=2,
                      on_low_conf="wrong")
            if j["status"] == "blank":
                continue
            dec += 1
            real = (clean(s["rec"]) == s["acc"][0])
            if (j["status"] == "correct") == real:
                ok += 1
        w("%-22s %10.1f%% %10.1f%%   (带数字 %d/%d, 判分 %d)"
          % (LBL[mode], withdig * 100.0 / max(n, 1), ok * 100.0 / max(dec, 1),
             withdig, n, dec))

    w()
    w("== 试点格 62.png（回归失败的那一格）==")
    p62 = os.path.join(ROOT, "output", "pilot_fill", "cells", "page_017", "62.png")
    im = imread_cn(p62)
    if im is not None:
        g = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
        th, tw = g.shape[:2]
        for mode in MODES:
            w("  %-22s → %r" % (LBL[mode], clean(ocr(im, mode))))
        w("  安全自适应切点(兜底12%%)=%d px  (兜底18%%)=%d px  格宽=%d"
          % (qnum_mask_cut(g, fallback=0.12), qnum_mask_cut(g, fallback=0.18), tw))

    io.open(OUT, "w", encoding="utf-8", newline="\n").write("\n".join(rep))
    print("written ->", OUT)


if __name__ == "__main__":
    main()
