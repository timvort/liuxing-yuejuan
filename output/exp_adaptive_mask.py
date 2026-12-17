# -*- coding: utf-8 -*-
"""遮题号到底该遮多宽？—— 自适应方案可行性实验。

问题（真实回归）：
  固定比例 0.18 会削掉学生手写的首字母。
  证据：output/pilot_fill/cells/page_017/62.png
        印刷题号「62」已被切到只剩一丝，手写 t 紧贴左边缘（约 8%），
        遮 18% → 'techniques' 变 'echniques'（判分仍是「对」，距离=1，
        但原始识别被削坏了）。

思路：**内容自适应**而不是固定比例。
  印刷下划线（答题横线）的左端 = 题号的右边界。
  → 遮罩宽度 = 下划线左端（再减一点余量），而不是格宽的固定百分比。

本脚本：
  1. 对若干真实格图，量出：下划线左端 x、手写词真值首字母位置、
     固定比例遮罩(0.12/0.18)会不会削到手写；
  2. 用「下划线左端」做自适应遮罩，看能不能同时做到
     「去掉题号」+「不削手写」。
"""
import io
import os
import sys

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "output"))

from exp_gt_confusion import GT_102753, load_manifest      # noqa: E402
from ocr_engine.fuzzy_match import clean, judge            # noqa: E402

MANIFEST = os.path.join(ROOT, "ocr_engine", "dataset", "manifest.tsv")
OUT = os.path.join(ROOT, "output", "_acc_check", "adaptive_mask_report.txt")
BATCH_A = "20261103_102753"
BATCH_B = "20261029_102756"

rep = []


def w(s=""):
    rep.append(str(s))


def imread_cn(p):
    try:
        return cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_COLOR)
    except Exception:
        return None


def hline_mask(gray):
    """与 features.prep_cell 同口径的长横线检测（1px 高、宽 tw/6 的核）。"""
    th, tw = gray.shape[:2]
    binv = (gray < 200).astype(np.uint8) * 255
    hk = cv2.getStructuringElement(cv2.MORPH_RECT, (max(6, tw // 6), 1))
    return cv2.morphologyEx(binv, cv2.MORPH_OPEN, hk)


def underline_left(gray):
    """下划线左端（比例）。取每行横线段左端的最小值（最靠左的下划线起点）。"""
    hl = hline_mask(gray)
    h, wd = hl.shape[:2]
    best = None
    for y in range(h):
        xs = np.where(hl[y] > 0)[0]
        if len(xs) == 0:
            continue
        # 连续段起点
        starts = xs[np.concatenate(([True], np.diff(xs) > 1))]
        for sx in starts:
            if best is None or sx < best:
                best = sx
    if best is None:
        return None
    return float(best) / wd


def prep_fixed(img, mask_ratio, upscale=3):
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    gray = gray.copy()
    th, tw = gray.shape[:2]
    gray[:, :int(tw * mask_ratio)] = 255
    hl = hline_mask(gray)
    gray[hl > 0] = 255
    big = cv2.resize(gray, None, fx=upscale, fy=upscale,
                     interpolation=cv2.INTER_CUBIC)
    return cv2.cvtColor(big, cv2.COLOR_GRAY2BGR)


def prep_adaptive(img, pad=0.02, upscale=3):
    """自适应遮罩：遮到「下划线左端 - 余量」为止。"""
    gray0 = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    gray = gray0.copy()
    th, tw = gray.shape[:2]
    ul = underline_left(gray)
    cut = int(tw * ul - tw * pad) if ul is not None else 0
    cut = max(0, min(cut, tw - 1))
    gray[:, :cut] = 255
    hl = hline_mask(gray)
    gray[hl > 0] = 255
    big = cv2.resize(gray, None, fx=upscale, fy=upscale,
                     interpolation=cv2.INTER_CUBIC)
    return cv2.cvtColor(big, cv2.COLOR_GRAY2BGR), cut / float(tw), ul


def ink_cols(gray):
    return (gray < 200).sum(axis=0)


def main():
    rows = load_manifest()
    img_of = {}
    with io.open(MANIFEST, encoding="utf-8") as f:
        for ln in f:
            p = ln.rstrip("\n").split("\t")
            if len(p) < 3:
                continue
            import re
            m = re.search(r"pre_(.+?)_page_(\d+)_(\d+)_", p[0])
            if not m:
                continue
            img_of[(m.group(1), m.group(2), m.group(3))] = os.path.join(
                ROOT, "ocr_engine", "dataset", p[0])

    # --- 1) 试点格 62.png 的解剖 -------------------------------------------
    p62 = os.path.join(ROOT, "output", "pilot_fill", "cells", "page_017", "62.png")
    im = imread_cn(p62)
    w("== 试点格 62.png（回归失败的那一格）==")
    if im is not None:
        g = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
        th, tw = g.shape[:2]
        w("  尺寸 %dx%d" % (tw, th))
        ul = underline_left(g)
        w("  下划线左端 = %s（比例）" % (None if ul is None else round(ul, 4)))
        cols = ink_cols(g)
        nz = np.where(cols > 0)[0]
        w("  有墨列范围 = [%d, %d]（比例 %.3f ~ %.3f）"
          % (nz[0], nz[-1], nz[0] / tw, nz[-1] / tw))
        # 逐列墨量，看左边那一坨（题号）与手写的分界
        w("  左 40%% 逐列墨量：")
        w("   " + " ".join("%d:%d" % (x, cols[x]) for x in range(0, int(tw * 0.4), 4)))
        for mr in (0.08, 0.10, 0.12, 0.15, 0.18):
            out = prep_fixed(im, mr)
            gg = cv2.cvtColor(out, cv2.COLOR_BGR2GRAY)
            nzz = np.where((gg < 200).sum(axis=0) > 0)[0]
            w("  固定遮罩 %.2f → 剩余墨迹起始列 = %s"
              % (mr, "无" if len(nzz) == 0 else nzz[0]))
        out, cut, ul2 = prep_adaptive(im)
        gg = cv2.cvtColor(out, cv2.COLOR_BGR2GRAY)
        nzz = np.where((gg < 200).sum(axis=0) > 0)[0]
        w("  自适应遮罩 → cut=%.4f 剩余墨迹起始列 = %s"
          % (cut, "无" if len(nzz) == 0 else nzz[0]))

    # --- 2) 统计：下划线左端 与 固定比例 的关系 ---------------------------
    w()
    w("== A 卷人工真值格：三种遮罩策略对比 ==")
    tests = []
    for b, pg, q, rec, ans, flag in rows:
        if b != BATCH_A or pg not in GT_102753 or q not in GT_102753[pg]:
            continue
        truth = clean(GT_102753[pg][q])
        if not truth:
            continue
        ip = img_of.get((b, pg, q))
        img = imread_cn(ip) if ip else None
        if img is None:
            continue
        tests.append({"img": img, "truth": truth})
    w("  可用真值格：%d" % len(tests))

    # 用「首字母是否被削」做代理指标：
    #   遮罩后墨迹起始列 vs 真值词首字母应处的列
    # 不好直接测，改为直接看「遮罩比例 vs 下划线左端」的一致性。
    uls = []
    for s in tests[:60]:
        g = cv2.cvtColor(s["img"], cv2.COLOR_BGR2GRAY)
        u = underline_left(g)
        if u is not None:
            uls.append(u)
    if uls:
        uls_a = np.array(uls)
        w("  下划线左端（比例）分布：min=%.3f p25=%.3f 中位=%.3f p75=%.3f max=%.3f"
          % (uls_a.min(), np.percentile(uls_a, 25), np.median(uls_a),
             np.percentile(uls_a, 75), uls_a.max()))
        w("  → 固定 0.18 会遮掉 %d/%d 格的下划线左端之后的手写区域（估算）"
          % (int((uls_a < 0.18).sum()), len(uls_a)))

    io.open(OUT, "w", encoding="utf-8", newline="\n").write("\n".join(rep))
    print("written ->", OUT)


if __name__ == "__main__":
    main()
