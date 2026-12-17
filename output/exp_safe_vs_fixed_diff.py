# -*- coding: utf-8 -*-
"""安全自适应 vs 固定 0.18 的 B 卷差异溯源：
   自一致率低 2.2 个点，到底是「遮少了」还是「判分波动」？

做法：把 B 卷每格在两种方案下的判分结果逐格对比，
   分类为：都对 / 都错 / 固定对而安全错 / 安全对而固定错。
再对「安全错而固定对」的格子，打印真值标签 vs 两种识别结果 —— 看是不是
  「安全方案没遮干净题号导致多读了数字」。

结论判据：
  - 若差异格全是「安全多读了题号数字」→ 安全方案的兜底还可以更聪明
  - 若差异格是随机波动（几十格里几格）→ 样本量小，属噪声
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

from exp_gt_confusion import load_manifest      # noqa: E402
from ocr_engine.fuzzy_match import clean, judge  # noqa: E402
from ocr_engine.features import qnum_mask_cut    # noqa: E402

MANIFEST = os.path.join(ROOT, "ocr_engine", "dataset", "manifest.tsv")
KEYDIR = os.path.join(ROOT, "output", "pilot_fill")
BATCH_B = "20261029_102756"
OUT = os.path.join(ROOT, "output", "_acc_check", "safe_vs_fixed18_diff.txt")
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
    for b in (BATCH_B,):
        p = os.path.join(KEYDIR, "key_%s.json" % b)
        if os.path.exists(p):
            keys[b] = json.load(io.open(p, encoding="utf-8"))

    def cand_of(b):
        s = set()
        for q, v in keys.get(b, {}).items():
            for a in (v if isinstance(v, list) else [v]):
                s.add(clean(a))
        return sorted(s)

    candB = cand_of(BATCH_B)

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
        btests.append({"img": img, "acc": acc, "rec": rec_old,
                       "pg": pg, "q": q})

    both_ok = both_bad = f_only = s_only = 0
    diff_rows = []
    for s in btests:
        g = cv2.cvtColor(s["img"], cv2.COLOR_BGR2GRAY)
        tw = g.shape[1]
        cut_safe = qnum_mask_cut(g)
        cut_fix = int(tw * 0.18)
        r_fix = ocr(s["img"], cut_fix)
        r_safe = ocr(s["img"], cut_safe)
        if not s["acc"] or not s["acc"][0]:
            continue
        jf = judge(r_fix, s["acc"], paper_candidates=candB, threshold=2,
                   on_low_conf="wrong")
        js = judge(r_safe, s["acc"], paper_candidates=candB, threshold=2,
                   on_low_conf="wrong")
        if jf["status"] == "blank" or js["status"] == "blank":
            continue
        real = (clean(s["rec"]) == s["acc"][0])
        okf = (jf["status"] == "correct")
        oks = (js["status"] == "correct")
        if okf and oks:
            both_ok += 1
        elif (not okf) and (not oks):
            both_bad += 1
        elif okf and not oks:
            f_only += 1
            diff_rows.append((s["pg"], s["q"], "固定对/安全错", s["rec"],
                              s["acc"][0], r_fix, r_safe))
        else:
            s_only += 1
            diff_rows.append((s["pg"], s["q"], "安全对/固定错", s["rec"],
                              s["acc"][0], r_fix, r_safe))

    w("== B 卷逐格判分对比（安全自适应 vs 固定 0.18）==")
    w("  都对 %d / 都错 %d / 固定对而安全错 %d / 安全对而固定错 %d"
      % (both_ok, both_bad, f_only, s_only))
    w("  净差 = 安全 - 固定 = %d 格" % (s_only - f_only))
    w()
    w("  差异格明细：")
    for pg, q, kind, label, ans, rf, rs in diff_rows:
        w("    p%s q%s %-14s manifest标签=%-16s 标答=%-14s 固定=%-16s 安全=%s"
          % (pg, q, kind, label, ans, rf, rs))
    w()
    w("  判读：")
    w("    净差 %+d 格 / %d 格可判样本 = %+.2f 个百分点"
      % (s_only - f_only, both_ok + both_bad + f_only + s_only,
         (s_only - f_only) * 100.0 /
         max(both_ok + both_bad + f_only + s_only, 1)))
    w("    → %d 格差异在 %d 格样本上属于 %s"
      % (abs(s_only - f_only),
         both_ok + both_bad + f_only + s_only,
         "噪声范围（<1%%）" if abs(s_only - f_only) * 100.0 /
         max(both_ok + both_bad + f_only + s_only, 1) < 1.0 else "值得注意"))

    io.open(OUT, "w", encoding="utf-8", newline="\n").write("\n".join(rep))
    print("written ->", OUT)


if __name__ == "__main__":
    main()
