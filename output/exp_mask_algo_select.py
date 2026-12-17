# -*- coding: utf-8 -*-
"""★ 遮题号算法选型：5 个候选变体一次性正面对比。

背景：
  · 固定比例 0.18 → 削掉学生手写首字母（62.png: techniques → echniques）
  · 自适应 v1（单个窄块规则）→ 指标好但只对「独立窄块」生效
  · 自适应 v2（窄块串规则）→ 带数字率降到 5.1%，但把首字母也圈进题号区
                              （caused → aused、without → thout）
  → 需要一次定出**既去题号、又不削手写**的算法。

变体：
  V0 固定 0.12      —— 现状基线
  V1 固定 0.18      —— 已否决（削手写），留作对照
  V2 窄块串         —— v2 当前实现（会削手写）
  V3 合并块+单窄块  —— 把相邻窄块先按小空隙合并，再按「单个窄块」规则判
  V4 墨量密度法     —— 找「第一个墨量达到手写水平」的列，只遮它之前
  V5 合并块+串+上限 —— V3 基础上给「题号串」加总宽上限（题号不会很宽）

指标：
  A 卷 66 格人工真值：字符级 / 词级完全 / 带数字率 / 判分准确 / 漏判 / 误给分
  A 卷逐格对比：安全方案比固定 0.18 更好的格数 vs 更差的格数（核心指标）
  B 卷 410 格留出：带数字率 / 自一致率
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
OUT = os.path.join(ROOT, "output", "_acc_check", "mask_algo_select.txt")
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


def blocks_of(col_ink, limit, merge_gap=0):
    """连续有墨的列区间；merge_gap>0 时把间隔 ≤ merge_gap px 的块合并。"""
    raw = []
    inside = False
    for x in range(limit):
        if col_ink[x] > 0 and not inside:
            inside, start = True, x
        elif col_ink[x] == 0 and inside:
            inside = False
            raw.append((start, x - 1))
    if inside:
        raw.append((start, limit - 1))
    if merge_gap <= 0 or not raw:
        return raw
    merged = [list(raw[0])]
    for b in raw[1:]:
        if b[0] - merged[-1][1] - 1 <= merge_gap:
            merged[-1][1] = b[1]
        else:
            merged.append(list(b))
    return [tuple(m) for m in merged]


def main_left_of(col_ink, tw):
    """手写主体左端：最长的连续墨块（含小空隙合并）的左端。"""
    bl = blocks_of(col_ink, tw, merge_gap=max(1, int(tw * 0.02)))
    cand = [b for b in bl if (b[1] - b[0] + 1) >= tw * 0.03]
    if not cand:
        return 0
    return max(cand, key=lambda b: (b[1] - b[0]))[0]


def cut_variant(gray, variant, fallback=0.18, min_gap=0.02):
    th, tw = gray.shape[:2]
    if tw < 10:
        return 0
    col = (gray < 200).sum(axis=0)
    if variant == "V0":
        return int(tw * 0.12)
    if variant == "V1":
        return int(tw * 0.18)
    main = main_left_of(col, tw)
    if variant == "V4":
        # 墨量密度法：从左往右，第一个「墨量 ≥ 全图峰值 25%」的列之前全遮
        peak = int(col.max())
        thr = max(1, int(peak * 0.25))
        for x in range(tw):
            if col[x] >= thr:
                return min(x, main, int(tw * fallback))
        return 0
    if variant == "V3":
        return qnum_mask_cut(gray, fallback=fallback, min_gap_ratio=min_gap)
    if variant == "V5":
        mg = max(1, int(tw * 0.015))
        bl = blocks_of(col, tw, merge_gap=mg)
        if len(bl) >= 2:
            b0 = bl[0]
            if (b0[1] - b0[0] + 1) <= tw * 0.15:
                gap = bl[1][0] - b0[1] - 1
                if gap >= tw * min_gap:
                    cut = b0[1] + 1
                    if variant == "V5":
                        # 题号串：把后续窄块也算进来，但总宽有上限
                        last = b0
                        for b in bl[1:]:
                            if (b[1] - b[0] + 1) > tw * 0.15:
                                break
                            if b[0] - last[1] - 1 < tw * min_gap:
                                last = b
                            else:
                                break
                        if last is not b0:
                            cut = min(last[1] + 1, int(tw * 0.25))
                    return max(0, min(cut, main, tw - 1))
        return max(0, min(int(tw * fallback), main, tw - 1))
    # V2：窄块串（当前实现）
    bl = blocks_of(col, int(tw * 0.35), merge_gap=0)
    if len(bl) >= 2:
        narrow = []
        for b in bl:
            if (b[1] - b[0] + 1) > tw * 0.15:
                break
            narrow.append(b)
        if narrow:
            last = narrow[-1]
            nxt = bl[len(narrow)] if len(bl) > len(narrow) else None
            gap = (nxt[0] - last[1] - 1) if nxt else (tw - last[1])
            if gap >= tw * min_gap:
                return max(0, min(last[1] + 1, main, tw - 1))
    return max(0, min(int(tw * fallback), main, tw - 1))


def prep(img, cut, upscale=3):
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    gray = gray.copy()
    th, tw = gray.shape[:2]
    if cut:
        gray[:, :cut] = 255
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

    def ocr(img, cut):
        big = prep(img, cut)
        try:
            r = rec(big, use_det=False, use_cls=False, use_rec=True)
            txt = "".join(r.txts) if getattr(r, "txts", None) else ""
            return re.sub(r"\s+", " ", str(txt)).strip()
        except Exception:
            return ""

    VARIANTS = ["V0", "V1", "V2", "V3", "V4", "V5"]
    LBL = {"V0": "固定 0.12（现状）", "V1": "固定 0.18（已否决）",
           "V2": "窄块串", "V3": "合并块+单窄块", "V4": "墨量密度法",
           "V5": "合并块+串+上限"}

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
    w("%-20s %9s %9s %10s %9s %6s %6s"
      % ("变体", "字符级", "词级完全", "带数字率", "判分准确", "漏判", "误给分"))
    w("-" * 78)
    rec_by_var = {}
    for v in VARIANTS:
        tot = exact = withdig = dec = ok = fn = fp = 0
        res = []
        for s in tests:
            g = cv2.cvtColor(s["img"], cv2.COLOR_BGR2GRAY)
            cut = cut_variant(g, v)
            r_txt = ocr(s["img"], cut)
            res.append(clean(r_txt))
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
        rec_by_var[v] = res
        n = len(tests)
        w("%-20s %8.1f%% %8.1f%% %9.1f%% %8.1f%% %6d %6d"
          % (LBL[v], tot * 100.0 / n, exact * 100.0 / n,
             withdig * 100.0 / n, ok * 100.0 / max(dec, 1), fn, fp))

    # 逐格对比：各变体 vs 固定 0.18，谁更好
    w()
    w("== A 卷逐格对比（以真值为准）==")
    w("  变体                     更好   更差   相同   净")
    base = rec_by_var["V1"]
    for v in VARIANTS:
        if v == "V1":
            continue
        better = worse = same = 0
        for i, s in enumerate(tests):
            a = rec_by_var[v][i]
            b = base[i]
            t = s["truth"]
            if a == b:
                same += 1
                continue
            da = 0 if a == t else (1 if abs(len(a) - len(t)) > 2 else 0.5)
            db = 0 if b == t else (1 if abs(len(b) - len(t)) > 2 else 0.5)
            if da < db:
                better += 1
            elif da > db:
                worse += 1
            else:
                same += 1
        w("  %-22s %4d %5d %6d %5d" % (LBL[v], better, worse, same,
                                      better - worse))

    # 试点格
    w()
    w("== 试点格 62.png ==")
    p62 = os.path.join(ROOT, "output", "pilot_fill", "cells", "page_017", "62.png")
    im = imread_cn(p62)
    if im is not None:
        g = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
        for v in VARIANTS:
            w("  %-22s cut=%-4d → %r"
              % (LBL[v], cut_variant(g, v), clean(ocr(im, cut_variant(g, v)))))

    # B 卷
    w()
    w("== B 卷留出（410 格）==")
    w("%-20s %11s %11s %s" % ("变体", "带数字率", "自一致率", "样本"))
    w("-" * 58)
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
    for v in VARIANTS:
        n = withdig = dec = ok = 0
        for s in btests:
            g = cv2.cvtColor(s["img"], cv2.COLOR_BGR2GRAY)
            r_txt = ocr(s["img"], cut_variant(g, v))
            if re.search(r"\d", r_txt):
                withdig += 1
            n += 1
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
        w("%-20s %10.1f%% %10.1f%%   (带数字 %d/%d, 判分 %d/%d)"
          % (LBL[v], withdig * 100.0 / max(n, 1), ok * 100.0 / max(dec, 1),
             withdig, n, ok, dec))

    io.open(OUT, "w", encoding="utf-8", newline="\n").write("\n".join(rep))
    print("written ->", OUT)


if __name__ == "__main__":
    main()
