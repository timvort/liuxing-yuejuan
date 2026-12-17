# -*- coding: utf-8 -*-
"""安全自适应方案 v2 的复核：
  1. B 卷带数字率 / 自一致率的**正确口径**（上次脚本 n 统计有 bug）
  2. 安全自适应在真值格上的**逐格明细**：跟真值对比，确认没削手写
  3. 遮罩切点分布 + 与「手写首列」的关系（证明不越界）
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
OUT = os.path.join(ROOT, "output", "_acc_check", "safe_mask_verify.txt")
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


def _main_left(gray):
    """手写主体左端（最长连续墨块的左端）—— 只用于校验，不改生产 API。"""
    col = (gray < 200).sum(axis=0)
    blocks, inside = [], False
    for x in range(len(col)):
        if col[x] > 0 and not inside:
            inside, start = True, x
        elif col[x] == 0 and inside:
            inside = False
            blocks.append((start, x - 1))
    if inside:
        blocks.append((start, len(col) - 1))
    cand = [b for b in blocks if (b[1] - b[0] + 1) >= len(col) * 0.03]
    return max(cand, key=lambda b: (b[1] - b[0]))[0] if cand else 0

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

    # ---------- A 卷：逐格明细 ----------
    w("== A 卷人工真值：安全自适应(兜底18%) 逐格明细 ==")
    w("  （cut=遮罩宽度px, main=手写主体左端px；cut>main 即削到手写）")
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
        tests.append({"img": img, "truth": truth, "acc": acc, "pg": pg, "q": q})

    clipped = 0
    n_cut = 0
    ratios = []
    for s in tests:
        g = cv2.cvtColor(s["img"], cv2.COLOR_BGR2GRAY)
        tw = g.shape[1]
        cut = qnum_mask_cut(g)
        main = _main_left(g)
        if cut:
            n_cut += 1
            ratios.append(cut / float(tw))
        if cut > main:
            clipped += 1
    w("  格数 %d，其中遮罩生效 %d，**削到手写（cut>main）%d**"
      % (len(tests), n_cut, clipped))
    if ratios:
        r = np.array(ratios)
        w("  遮罩宽度占格宽：min=%.4f 中位=%.4f p90=%.4f max=%.4f"
          % (r.min(), np.median(r), np.percentile(r, 90), r.max()))

    # 识别对比：固定 0.18 vs 安全自适应
    w()
    w("  %-8s %-14s %-14s %-14s" % ("页/题", "真值", "固定0.18识别", "安全自适应识别"))
    diffs = []
    for s in tests:
        g = cv2.cvtColor(s["img"], cv2.COLOR_BGR2GRAY)
        tw = g.shape[1]
        cut = qnum_mask_cut(g)
        main = _main_left(g)
        r_fixed = clean(ocr(s["img"], int(tw * 0.18)))
        r_safe = clean(ocr(s["img"], cut))
        if r_fixed != r_safe:
            diffs.append((s["pg"], s["q"], s["truth"], r_fixed, r_safe))
    w("  两种方案识别结果不同的格：%d / %d" % (len(diffs), len(tests)))
    for pg, q, t, rf, rs in diffs:
        flag = "← 安全更好" if rs == t else ("← 固定更好" if rf == t else "")
        w("    p%s q%s 真值=%-14s 固定=%-14s 安全=%-14s %s"
          % (pg, q, t, rf, rs, flag))

    # ---------- B 卷：正确口径 ----------
    w()
    w("== B 卷留出（正确口径）==")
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
    for name, cutmode in (("固定 0.12", "f12"), ("固定 0.18", "f18"),
                          ("安全自适应(18%)", "safe")):
        n = withdig = dec = ok = 0
        for s in btests:
            g = cv2.cvtColor(s["img"], cv2.COLOR_BGR2GRAY)
            tw = g.shape[1]
            if cutmode == "f12":
                cut = int(tw * 0.12)
            elif cutmode == "f18":
                cut = int(tw * 0.18)
            else:
                cut = qnum_mask_cut(g)
            r_txt = ocr(s["img"], cut)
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
        w("  %-20s 带数字率 %5.1f%% (%d/%d)   自一致率 %5.1f%% (%d/%d)"
          % (name, withdig * 100.0 / max(n, 1), withdig, n,
             ok * 100.0 / max(dec, 1), ok, dec))

    io.open(OUT, "w", encoding="utf-8", newline="\n").write("\n".join(rep))
    print("written ->", OUT)


if __name__ == "__main__":
    main()
