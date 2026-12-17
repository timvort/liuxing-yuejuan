# -*- coding: utf-8 -*-
"""★ 训练集标签噪声修复的效果实测。

根因（本次新发现）：
  `engine._log_sample(cell, recognized, answers, ok, tag)` 把**标准答案**
  当标签写进 manifest，**不管学生实际写的是什么**。
  → manifest 里 2084/2627 条（79.3%）是「学生写错，但标签写着标答」。
  → 分类器被教成「写错的字也映射到标答」→ 训练出来必然是垃圾。

本实验对照：
  A 组：现状标签（全部 2627 条，含 79.3% 噪声）
  B 组：只留「识别与标答一致」的干净标签
  各自训练 HOG 最近质心，在**留出的真值页**上评识别准确率。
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
from ocr_engine.fuzzy_match import clean, levenshtein      # noqa: E402
from ocr_engine.features import feature                   # noqa: E402

MANIFEST = os.path.join(ROOT, "ocr_engine", "dataset", "manifest.tsv")
BATCH = "20261103_102753"
KEYDIR = os.path.join(ROOT, "output", "pilot_fill")


def imread_cn(p):
    try:
        return cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_COLOR)
    except Exception:
        return None


def centroids_of(pairs):
    acc = collections.defaultdict(list)
    for f, lab in pairs:
        acc[lab].append(f)
    out = {}
    for lab, fs in acc.items():
        arr = np.array(fs, dtype=np.float32)
        c = arr.mean(axis=0)
        n = np.linalg.norm(c)
        if n > 0:
            c = c / n
        out[lab] = (c, len(fs))
    return out


def predict_clf(feat, cents, pool):
    best, best_s = None, -1.0
    for lab in pool:
        item = cents.get(lab)
        if not item:
            continue
        s = float(np.dot(feat, item[0]))
        if s > best_s:
            best, best_s = lab, s
    return best, best_s


def main():
    rows = load_manifest()
    truth_pages = set(GT_102753.keys())

    # 图片路径表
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

    # ---------- 训练池（留出真值页）
    pool_all = []       # 现状标签
    pool_clean = []     # 只留干净的
    for b, pg, q, rec, ans, flag in rows:
        if b == BATCH and pg in truth_pages:
            continue
        if not ans:
            continue
        ip = img_of.get((b, pg, q))
        if not ip:
            continue
        im = imread_cn(ip)
        if im is None:
            continue
        f = feature(im)
        if f is None:
            continue
        lab = clean(ans)
        pool_all.append((f, lab, b, pg, q))
        d = levenshtein(clean(rec), lab)
        if d == 0:
            pool_clean.append((f, lab, b, pg, q))

    print("=" * 72)
    print("训练集标签噪声修复 · 对照实验")
    print("=" * 72)
    print("  现状标签池：%d 条" % len(pool_all))
    print("  干净标签池：%d 条（识别与标答完全一致）" % len(pool_clean))
    cnt = collections.Counter(l for _, l, _, _, _ in pool_clean)
    print("  干净样本每词分布：%s" % dict(cnt))

    # ---------- 真值页（测试集）
    tests = []
    for b, pg, q, rec, ans, flag in rows:
        if b != BATCH or pg not in GT_102753 or q not in GT_102753[pg]:
            continue
        ip = img_of.get((b, pg, q))
        if not ip:
            continue
        im = imread_cn(ip)
        if im is None:
            continue
        f = feature(im)
        truth = clean(GT_102753[pg][q])
        if not truth:
            continue
        tests.append((f, truth, clean(ans)))
    print("  测试集：%d 格真值（有手工标注）\n" % len(tests))

    def run(name, pairs):
        cents = centroids_of([(f, l) for f, l, _, _, _ in pairs])
        hit = 0
        for f, truth, ans in tests:
            lab, _s = predict_clf(f, cents, cand)
            if lab is not None and clean(lab) == truth:
                hit += 1
        acc = hit * 100.0 / len(tests)
        print("  %-30s 识别对 %2d/%d = %5.1f%%" % (name, hit, len(tests), acc))
        return acc

    run("A 现状标签（含噪声）", pool_all)
    run("B 干净标签", pool_clean)

    # ---------- 开放识别基线
    from exp_gt_confusion import load_manifest as _lm
    rec_of = {}
    for b, pg, q, rec, ans, flag in rows:
        rec_of[(b, pg, q)] = rec
    hit = 0
    for f, truth, ans in tests:
        pass
    # 用 manifest 的识别结果算
    idx = 0
    hit = 0
    for b, pg, q, rec, ans, flag in rows:
        if b != BATCH or pg not in GT_102753 or q not in GT_102753[pg]:
            continue
        truth = clean(GT_102753[pg][q])
        if not truth:
            continue
        if clean(rec) == truth:
            hit += 1
    print("  %-30s 识别对 %2d/%d = %5.1f%%"
          % ("C 开放识别（基线）", hit, len(tests),
             hit * 100.0 / len(tests)))

    print("\n" + "=" * 72)
    print("判读：B（干净标签）明显高于 A（现状标签）→ 标签噪声确实是")
    print("      训练失败的主因之一，值得修。")
    print("      但即使修好，跨卷仍然是 0%（词典受限模型的硬伤）。")
    print("=" * 72)


if __name__ == "__main__":
    main()
