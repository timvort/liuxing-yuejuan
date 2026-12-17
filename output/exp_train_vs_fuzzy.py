# -*- coding: utf-8 -*-
"""★ 训练到底能提高多少？—— 识别层与判分层分开测。

上一版把「分类器输出」直接当判分结果，得到 46.3% / 误给分 35 的假象。
根因：**分类器是强制选择**（永远输出词典里的某个词，编辑距离恒为 0），
      所以它永远说「对」→ 学生答错的格子全被误判成答对。

这一版把两件事分开测：
  ① **识别层**：OCR/分类器读出的词 vs 学生真写的词（GT）—— 谁的字认得更准
  ② **判分层**：读出的词 → fuzzy_match.judge → 对不对

并测试「相似度阈值」修正：分类器相似度太低时退回开放识别。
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

from exp_gt_confusion import GT_102753                    # noqa: E402
from ocr_engine.fuzzy_match import (judge, clean,         # noqa: E402
                                     levenshtein)
from ocr_engine.features import feature                   # noqa: E402

KEYDIR = os.path.join(ROOT, "output", "pilot_fill")
MANIFEST = os.path.join(ROOT, "ocr_engine", "dataset", "manifest.tsv")
BATCH = "20261103_102753"
BATCH2 = "20261029_102756"


def load_keys():
    keys = {}
    for b in (BATCH, BATCH2):
        p = os.path.join(KEYDIR, "key_%s.json" % b)
        if os.path.exists(p):
            keys[b] = json.load(io.open(p, encoding="utf-8"))
    return keys


def manifest_rows():
    rows = []
    with io.open(MANIFEST, encoding="utf-8") as f:
        for ln in f:
            p = ln.rstrip("\n").split("\t")
            if len(p) < 3:
                continue
            m = re.search(r"pre_(.+?)_page_(\d+)_(\d+)_", p[0])
            if not m:
                continue
            img = os.path.join(ROOT, "ocr_engine", "dataset", p[0])
            rows.append((m.group(1), m.group(2), m.group(3), img,
                         p[1].strip(), p[2].strip()))
    return rows


def imread_cn(path):
    try:
        return cv2.imdecode(np.fromfile(path, dtype=np.uint8),
                             cv2.IMREAD_COLOR)
    except Exception:
        return None


def truth_class(truth, ans):
    if not (truth or "").strip():
        return "blank"
    return "correct" if clean(truth) == clean(ans) else "wrong"


def centroids_of(rows):
    acc = collections.defaultdict(list)
    for f, lab in rows:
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
    keys = load_keys()
    rows = manifest_rows()
    truth_pages = set(GT_102753.keys())

    samples = []
    for b, pg, q, img, rec, ans in rows:
        if b != BATCH or pg not in GT_102753 or q not in GT_102753[pg]:
            continue
        if not ans:
            ans = str((keys.get(BATCH) or {}).get(q, ""))
        samples.append({"page": pg, "q": q, "truth": GT_102753[pg][q],
                        "rec": rec, "ans": ans, "path": img})

    cand = sorted({clean(v) for k, vs in keys.get(BATCH, {}).items()
                   for v in (vs if isinstance(vs, list) else [vs])})

    print("真值样本 %d 格；抽特征..." % len(samples))
    for s in samples:
        img = imread_cn(s["path"])
        s["feat"] = feature(img) if img is not None else None

    pool = []
    for b, pg, q, img, rec, ans in rows:
        if b == BATCH and pg in truth_pages:
            continue
        if not ans:
            continue
        im = imread_cn(img)
        if im is None:
            continue
        f = feature(im)
        if f is not None:
            pool.append((f, clean(ans), b))
    print("训练池 %d 条" % len(pool))
    cents = centroids_of([(f, l) for f, l, _ in pool])

    # ================================================== ① 识别层
    print("\n" + "=" * 78)
    print("【① 识别层】读出的词 vs 学生真写的词（GT）")
    print("=" * 78)

    nw = 0
    open_exact = clf_exact = both = 0
    open_near = clf_near = 0
    for s in samples:
        t = clean(s["truth"])
        if not t:
            continue
        nw += 1
        o = clean(s["rec"])
        lab, sim = (predict_clf(s["feat"], cents, cand)
                    if s["feat"] is not None else (None, 0.0))
        if o == t:
            open_exact += 1
        if lab is not None and clean(lab) == t:
            clf_exact += 1
        if o and lab is not None and clean(lab) == t and o == t:
            both += 1
        if o and levenshtein(o, t) <= 2:
            open_near += 1
        if lab is not None and levenshtein(clean(lab), t) <= 2:
            clf_near += 1

    print("  非空白真值格：%d" % nw)
    print("  开放识别   词级完全一致 %2d/%d = %5.1f%%   差≤2字符 %2d = %5.1f%%"
          % (open_exact, nw, open_exact * 100.0 / nw,
             open_near, open_near * 100.0 / nw))
    print("  训练分类器 词级完全一致 %2d/%d = %5.1f%%   差≤2字符 %2d = %5.1f%%"
          % (clf_exact, nw, clf_exact * 100.0 / nw,
             clf_near, clf_near * 100.0 / nw))
    print("  （两者都对：%d 格）" % both)

    # ================================================== ② 判分层
    print("\n" + "=" * 78)
    print("【② 判分层】读出的词 → fuzzy_match.judge → 判分对不对")
    print("=" * 78)

    def evaluate(predict_fn, name):
        fn = fp = ok = dec = 0
        cm = collections.Counter()
        for s in samples:
            st, _m = predict_fn(s)
            cm[st] += 1
            if st == "blank":
                continue
            dec += 1
            real = truth_class(s["truth"], s["ans"])
            if st == real:
                ok += 1
            if real == "correct" and st == "wrong":
                fn += 1
            if real in ("wrong", "blank") and st == "correct":
                fp += 1
        acc = ok * 100.0 / dec if dec else 0
        print("  %-40s 判 %3d 格  准确率 %5.1f%%  漏判 %2d  误给分 %2d"
              % (name, dec, acc, fn, fp))
        return {"acc": acc, "fn": fn, "fp": fp, "dec": dec}

    def judge_rec(rec, ans):
        j = judge(rec, [clean(ans)], paper_candidates=cand,
                  threshold=2, on_low_conf="wrong")
        return j["status"], j.get("matched")

    res_open = evaluate(lambda s: judge_rec(s["rec"], s["ans"]),
                        "① 开放识别 + 模糊匹配（现状）")

    print("\n  —— 分类器相似度阈值扫描（太低则退回开放识别）——")
    best = None
    for thr in (0.0, 0.30, 0.40, 0.50, 0.55, 0.60, 0.65, 0.70, 0.75, 0.80):
        def pred(s, thr=thr):
            if s["feat"] is None:
                return judge_rec(s["rec"], s["ans"])
            lab, sim = predict_clf(s["feat"], cents, cand)
            if lab is None or sim < thr:
                return judge_rec(s["rec"], s["ans"])
            return judge_rec(lab, s["ans"])
        r = evaluate(pred, "   阈值 %.2f" % thr)
        if best is None or r["acc"] > best[1]["acc"]:
            best = (thr, r)
    print("\n  ★ 最佳阈值：%.2f → 准确率 %.1f%%" % (best[0], best[1]["acc"]))

    # ================================================== ③ 跨卷
    print("\n" + "=" * 78)
    print("【③ 跨卷泛化】换一套卷子（词典完全不同）")
    print("=" * 78)
    cand2 = sorted({clean(v) for k, vs in keys.get(BATCH2, {}).items()
                    for v in (vs if isinstance(vs, list) else [vs])})
    print("  A 卷词典 %d 词 / B 卷词典 %d 词 / 重叠 %s"
          % (len(cand), len(cand2), sorted(set(cand) & set(cand2)) or "无"))

    centsA = centroids_of([(f, l) for f, l, b in pool if b == BATCH])
    hit = tot = 0
    for b, pg, q, img, rec, ans in rows:
        if b != BATCH2 or not ans:
            continue
        im = imread_cn(img)
        if im is None:
            continue
        f = feature(im)
        if f is None:
            continue
        tot += 1
        lab, sim = predict_clf(f, centsA, cand2)
        if lab is not None and clean(lab) == clean(ans):
            hit += 1
    print("  只见过 A 卷词的模型 → 认 B 卷格子：%d / %d" % (hit, tot))

    hit2 = tot2 = 0
    for b, pg, q, img, rec, ans in rows:
        if b != BATCH2 or not ans:
            continue
        j = judge(rec, [clean(ans)], paper_candidates=cand2,
                  threshold=2, on_low_conf="wrong")
        if j["status"] == "blank":
            continue
        tot2 += 1
        if j["status"] == "correct":
            hit2 += 1
    print("  开放识别 + 模糊匹配 → 同一批 B 卷格子：%d / %d = %.1f%%"
          % (hit2, tot2, hit2 * 100.0 / max(tot2, 1)))

    # ================================================== 结论
    print("\n" + "=" * 78)
    print("结论")
    print("=" * 78)
    print("  现状（开放识别+模糊匹配）  准确率 %5.1f%%  漏判 %d  误给分 %d"
          % (res_open["acc"], res_open["fn"], res_open["fp"]))
    print("  训练分类器最佳阈值 %.2f     准确率 %5.1f%%  漏判 %d  误给分 %d"
          % (best[0], best[1]["acc"], best[1]["fn"], best[1]["fp"]))
    print("=" * 78)


if __name__ == "__main__":
    main()
