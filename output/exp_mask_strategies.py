# -*- coding: utf-8 -*-
"""★ 自适应遮题号 vs 固定比例遮题号 —— 三方案正面对比。

背景（真实回归）：
  固定比例 0.18 会削掉学生手写的首字母。
  证据 A：output/pilot_fill/cells/page_017/62.png
          印刷题号「62」已被切到只剩一丝（列 0-7），
          手写 t 从列 ~24 开始 → 遮 18%（55 列）把 t 削掉 → 'echniques'。
  证据 B：A 卷 66 格真值实测
          0.12 → 字符级 80.3% 带数字 27.3% 判分 89.4%
          0.18 → 字符级 77.2% 带数字  9.1% 判分 92.4%
          —— 去掉数字噪声本该让字符级**上升**，却**下降 3.1 点**，
          说明 0.18 削到了手写；判分层的 +3.0 点只是抵消了识别层的 −3.1，
          **不是净收益**。

本脚本测三种方案：
  固定0.12 / 固定0.18 / 自适应（按「左侧独立墨块」切，只遮题号那一小块）

自适应算法（保守版，宁可少遮不可削手写）：
  1. 灰度 → 二值 → 逐列墨量
  2. 取左边 35% 范围，把连续有墨的列聚成「墨块」
  3. 只有当 墨块0 很窄（< 格宽 15%）且 墨块0 与 墨块1 之间有空隙
     （>= 格宽 3%）时，才判定 墨块0 = 印刷题号，遮到它末尾
  4. 遮完必须还有墨，否则放弃（说明判断错了）
  → 粘连情况（题号与手写连成一块）→ 不遮，绝不削手写

指标：A 卷 66 格人工真值（字符级/词级/带数字率/判分准确/漏判/误给分）
      B 卷 410 格留出（带数字率/自一致率）
"""
import io
import os
import re
import sys

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "output"))

from exp_gt_confusion import GT_102753, load_manifest      # noqa: E402
from ocr_engine.fuzzy_match import clean, judge           # noqa: E402

MANIFEST = os.path.join(ROOT, "ocr_engine", "dataset", "manifest.tsv")
KEYDIR = os.path.join(ROOT, "output", "pilot_fill")
BATCH_A = "20261103_102753"
BATCH_B = "20261029_102756"
OUT = os.path.join(ROOT, "output", "_acc_check", "mask_strategies.txt")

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


def adaptive_cut(gray):
    """返回自适应遮罩宽度（像素）。判断不了就返回 0。"""
    th, tw = gray.shape[:2]
    if tw < 10:
        return 0
    col_ink = (gray < 200).sum(axis=0)
    limit = int(tw * 0.35)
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
    if len(blocks) < 2:
        return 0
    b0 = blocks[0]
    if (b0[1] - b0[0] + 1) > tw * 0.15:
        return 0
    gap = blocks[1][0] - b0[1] - 1
    if gap < tw * 0.03:
        return 0
    cut = b0[1] + 1
    if int((gray[:, cut:] < 200).sum()) < 20:
        return 0
    return cut


def prep(img, mode, upscale=3):
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    gray = gray.copy()
    th, tw = gray.shape[:2]
    if mode == "fixed12":
        gray[:, :int(tw * 0.12)] = 255
    elif mode == "fixed18":
        gray[:, :int(tw * 0.18)] = 255
    elif mode == "adaptive":
        c = adaptive_cut(gray)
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

    import json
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

    MODES = ["fixed12", "fixed18", "adaptive"]
    LBL = {"fixed12": "固定 0.12（旧）", "fixed18": "固定 0.18",
           "adaptive": "自适应（只遮题号块）"}

    # ---------------- A 卷人工真值 ----------------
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
    w("%-22s %9s %9s %9s %9s %6s %6s"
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
        w("%-22s %8.1f%% %8.1f%% %8.1f%% %8.1f%% %6d %6d"
          % (LBL[mode], tot * 100.0 / n, exact * 100.0 / n,
             withdig * 100.0 / n, ok * 100.0 / max(dec, 1), fn, fp))

    # ---------------- B 卷留出 ----------------
    w()
    w("== B 卷留出（410 格，无人工真值）==")
    w("%-22s %11s %11s" % ("方案", "带数字率", "自一致率"))
    w("-" * 46)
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
        w("%-22s %10.1f%% %10.1f%%   (带数字 %d/%d, 判分样本 %d)"
          % (LBL[mode], withdig * 100.0 / max(n, 1), ok * 100.0 / max(dec, 1),
             withdig, n, dec))

    # ---------------- 试点格 62.png 单点复现 ----------------
    w()
    w("== 试点格 62.png（回归失败的那一格）==")
    p62 = os.path.join(ROOT, "output", "pilot_fill", "cells", "page_017", "62.png")
    im = imread_cn(p62)
    if im is not None:
        g = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
        th, tw = g.shape[:2]
        w("  格宽 %d px；自适应判定切点 = %d px（比例 %.4f）"
          % (tw, adaptive_cut(g), adaptive_cut(g) / float(tw)))
        for mode in MODES:
            w("  %-22s → %r" % (LBL[mode], clean(ocr(im, mode))))

    io.open(OUT, "w", encoding="utf-8", newline="\n").write("\n".join(rep))
    print("written ->", OUT)


if __name__ == "__main__":
    main()
