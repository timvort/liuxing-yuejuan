# -*- coding: utf-8 -*-
"""★ 本地 OCR 准确率 & 「训练能不能提高」的最终实测（单一口径）。

口径统一（之前几版脚本各写各的，这次全部对齐到**唯一口径**）：
  - 真值唯一来源：output/exp_gt_confusion.py 的 GT_102753（直接 import）
  - 样本集合：**以 manifest 为准**（与 exp_no_reject.py / exp_gt_confusion.py
    一致 —— 只统计 manifest 里真实存在的格，不拿 GT 里没采到样的格凑数）
  - 归一化：fuzzy_match.clean（去题号前缀、去非字母、去空格、转小写）
  - 判分：fuzzy_match.judge（唯一口径），阈值 ≤2、on_low_conf="wrong"

分层输出：
  【1】识别层：OCR 读出的词 vs 学生真写的词
  【2】判分层：读出的词 → judge → 判分对不对（阈值扫描）
  【3】Oracle：识别完美时判分能到多少（训练收益的硬上界）
  【4】训练路线实测：词典受限分类器（同卷 / 跨卷）+ 标签噪声
  【5】免训练改进尝试：字符混淆感知距离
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


def imread_cn(path):
    try:
        return cv2.imdecode(np.fromfile(path, dtype=np.uint8),
                             cv2.IMREAD_COLOR)
    except Exception:
        return None


def truth_class(truth, ans):
    """学生答对没有（clean 后完全相等）。"""
    if not (truth or "").strip():
        return "blank"
    return "correct" if clean(truth) == clean(ans) else "wrong"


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


# ---------------------------------------------------------------- 混淆表
# 手写体形近字混淆（实测得到，见【1】）。半价 = 只扣 0.5 分。
CONFUSE = {
    ("i", "a"), ("a", "n"), ("n", "u"), ("u", "v"), ("u", "i"),
    ("t", "n"), ("t", "l"), ("r", "n"), ("r", "b"), ("e", "c"),
    ("e", "a"), ("e", "s"), ("g", "a"), ("g", "q"), ("g", "u"),
    ("p", "d"), ("d", "b"), ("b", "i"), ("i", "s"), ("i", "t"),
    ("i", "c"), ("l", "d"), ("m", "n"), ("c", "e"), ("s", "n"),
    ("v", "w"), ("w", "v"), ("o", "a"), ("y", "g"),
}


def confuse_dist(a, b):
    """字符混淆感知距离：形近字算半价。返回 float。"""
    if a == b:
        return 0.0
    n, m = len(a), len(b)
    dp = [[0.0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        dp[i][0] = float(i)
    for j in range(1, m + 1):
        dp[0][j] = float(j)
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            ca, cb = a[i - 1], b[j - 1]
            if ca == cb:
                sub = 0.0
            elif (ca, cb) in CONFUSE or (cb, ca) in CONFUSE:
                sub = 0.5
            else:
                sub = 1.0
            dp[i][j] = min(dp[i - 1][j] + 1.0, dp[i][j - 1] + 1.0,
                           dp[i - 1][j - 1] + sub)
    return dp[n][m]


def main():
    keys = load_keys()
    rows = load_manifest()      # [(batch,page,q,rec,ans,flag)]

    # ---------------- 组装真值样本（以 manifest 为准）
    samples = []
    for b, pg, q, rec, ans, _flag in rows:
        # GT_102753 是**按页**索引的（'002' → {题号: 真值}），
        # 只有批次 20261103_102753 有真值（见 exp_gt_confusion.GT）
        if b != BATCH:
            continue
        if pg not in GT_102753 or q not in GT_102753[pg]:
            continue
        k = keys.get(b, {}).get(q)
        acc = [clean(a) for a in (k if isinstance(k, list) else [k])]
        samples.append({"batch": b, "page": pg, "q": q, "rec": rec,
                        "ans": acc[0] if acc else "", "acc": acc,
                        "truth": GT_102753[pg][q]})
    n = len(samples)
    print("=" * 76)
    print("本地 OCR 准确率 & 训练可行性实测（单一口径，%d 格真值样本）" % n)
    print("=" * 76)

    dist = collections.Counter(truth_class(s["truth"], s["ans"])
                                for s in samples)
    print("真值分布：答对 %d / 答错 %d / 空白 %d"
          % (dist["correct"], dist["wrong"], dist["blank"]))

    # 整卷候选词表
    cand_by_batch = {}
    for b in (BATCH, BATCH2):
        s = set()
        for q, v in keys.get(b, {}).items():
            for a in (v if isinstance(v, list) else [v]):
                s.add(clean(a))
        cand_by_batch[b] = sorted(s)
    cand = cand_by_batch[BATCH]

    # ================================================== 【1】识别层
    print("\n" + "-" * 76)
    print("【1】识别层：OCR 读出的词 vs 学生真写的词")
    print("-" * 76)
    nw = 0
    open_exact = open_near = 0
    conf_counter = collections.Counter()
    tot_chars = tot_ok = 0
    for s in samples:
        t = clean(s["truth"])
        if not t:
            continue
        nw += 1
        o = clean(s["rec"])
        if o == t:
            open_exact += 1
        if o and levenshtein(o, t) <= 2:
            open_near += 1
        tot_chars += len(t)
        # 字符级：逐位对齐算正确率
        lo, lt = len(o), len(t)
        dp = [[0] * (lt + 1) for _ in range(lo + 1)]
        bt = [[""] * (lt + 1) for _ in range(lo + 1)]
        for i in range(1, lo + 1):
            bt[i][0] = "d"
        for j in range(1, lt + 1):
            bt[0][j] = "i"
        for i in range(1, lo + 1):
            for j in range(1, lt + 1):
                c = dp[i - 1][j - 1] + (o[i - 1] != t[j - 1])
                op = "s"
                if dp[i - 1][j] + 1 < c:
                    c, op = dp[i - 1][j] + 1, "d"
                if dp[i][j - 1] + 1 < c:
                    c, op = dp[i][j - 1] + 1, "i"
                dp[i][j] = c
                bt[i][j] = op
        i, j = lo, lt
        while i > 0 or j > 0:
            op = bt[i][j] if (i > 0 and j > 0) else ("d" if i > 0 else "i")
            if op == "s":
                if o[i - 1] == t[j - 1]:
                    tot_ok += 1
                else:
                    conf_counter[(t[j - 1], o[i - 1])] += 1
                i -= 1
                j -= 1
            elif op == "d":
                i -= 1
            else:
                j -= 1
    print("  非空白真值格：%d（含 %d 个字符）" % (nw, tot_chars))
    print("  字符级准确率      ：%5.1f%%  (%d/%d)"
          % (tot_ok * 100.0 / tot_chars, tot_ok, tot_chars))
    print("  词级完全一致      ：%5.1f%%  (%d/%d)"
          % (open_exact * 100.0 / nw, open_exact, nw))
    print("  词级差 ≤2 字符    ：%5.1f%%  (%d/%d)"
          % (open_near * 100.0 / nw, open_near, nw))
    print("  字符混淆 Top 10：")
    for (a, b), c in conf_counter.most_common(10):
        print("      %s → %s  ×%d" % (a, b, c))

    # ================================================== 【2】判分层
    print("\n" + "-" * 76)
    print("【2】判分层：读出的词 → judge → 判分对不对")
    print("-" * 76)
    print("  %-8s %6s %8s %8s %8s %8s"
          % ("阈值", "自动判", "覆盖率", "判对", "判错", "准确率"))
    rows_out = []
    for thr in (0, 1, 2, 3):
        dec = ok = fn = fp = 0
        for s in samples:
            j = judge(s["rec"], s["acc"],
                      paper_candidates=cand_by_batch[s["batch"]],
                      threshold=thr, on_low_conf="wrong")
            st = j["status"]
            if st == "blank":
                continue
            dec += 1
            real = truth_class(s["truth"], s["ans"])
            if (st == "correct") == (real == "correct"):
                ok += 1
            if real == "correct" and st == "wrong":
                fn += 1
            if real != "correct" and st == "correct":
                fp += 1
        print("  ≤%-7d %6d %7.1f%% %8d %8d %7.1f%%   漏判 %d 误给分 %d"
              % (thr, dec, dec * 100.0 / n, ok, dec - ok,
                 ok * 100.0 / dec if dec else 0, fn, fp))
        rows_out.append((thr, dec, ok * 100.0 / dec if dec else 0, fn, fp))

    # ================================================== 【3】Oracle
    print("\n" + "-" * 76)
    print("【3】Oracle：识别完美时判分能到多少（= 训练的硬上界）")
    print("-" * 76)
    dec = ok = 0
    for s in samples:
        t = clean(s["truth"])
        if not t:
            continue
        j = judge(t, s["acc"], paper_candidates=cand_by_batch[s["batch"]],
                  threshold=2, on_low_conf="wrong")
        if j["status"] == "blank":
            continue
        dec += 1
        real = truth_class(s["truth"], s["ans"])
        if (j["status"] == "correct") == (real == "correct"):
            ok += 1
    print("  识别完美 + 同一判分口径：准确率 %.1f%%（%d/%d）"
          % (ok * 100.0 / dec, ok, dec))
    cur = [r for r in rows_out if r[0] == 2][0]
    print("  现状（阈值≤2）：准确率 %.1f%%" % cur[2])
    print("  → 训练能吃到的上限：约 %.1f 个百分点"
          % (ok * 100.0 / dec - cur[2]))

    # ================================================== 【4】训练路线
    print("\n" + "-" * 76)
    print("【4】训练路线实测")
    print("-" * 76)

    # 4a 标签噪声
    n_all = 0
    exact = near = far = 0
    for b, pg, q, rec, ans, _f in rows:
        r, a = clean(rec), clean(ans)
        if not r:
            continue
        n_all += 1
        d = levenshtein(r, a)
        if d == 0:
            exact += 1
        elif d <= 2:
            near += 1
        else:
            far += 1
    print("  4a 训练集标签质量（manifest %d 条，标签=标答，OCR=读出的词）："
          % len(rows))
    print("      识别与标签完全一致 %d (%.1f%%) / 距离≤2 %d (%.1f%%) / "
          "距离>2 标签可疑 %d (%.1f%%)"
          % (exact, exact * 100.0 / max(n_all, 1),
             near, near * 100.0 / max(n_all, 1),
             far, far * 100.0 / max(n_all, 1)))

    # 4b 词典受限分类器：同卷（留出真值页）vs 跨卷
    truth_pages = set(GT_102753.keys())
    pool = []
    for b, pg, q, rec, ans, _f in rows:
        if b == BATCH and pg in truth_pages:
            continue
        if not ans:
            continue
        p = os.path.join(ROOT, "ocr_engine", "dataset",
                          "%s" % "")     # 占位，下面按 manifest 顺序取
        pool.append((b, pg, q, ans))
    # 重新读 manifest 拿图片路径
    img_of = {}
    with io.open(MANIFEST, encoding="utf-8") as f:
        for ln in f:
            pp = ln.rstrip("\n").split("\t")
            if len(pp) < 3:
                continue
            m = re.search(r"pre_(.+?)_page_(\d+)_(\d+)_", pp[0])
            if not m:
                continue
            img_of[(m.group(1), m.group(2), m.group(3))] = os.path.join(
                ROOT, "ocr_engine", "dataset", pp[0])

    pairs = []
    for b, pg, q, ans in pool:
        ip = img_of.get((b, pg, q))
        if not ip:
            continue
        im = imread_cn(ip)
        if im is None:
            continue
        f = feature(im)
        if f is not None:
            pairs.append((f, clean(ans), b))
    cents = centroids_of([(f, l) for f, l, _ in pairs])
    centsA = centroids_of([(f, l) for f, l, b in pairs if b == BATCH])
    print("  4b 词典受限分类器（HOG 64×32 + 最近质心）")
    print("      训练池 %d 条" % len(pairs))

    # 识别层：同卷（留出真值页）
    hit = tot = 0
    for s in samples:
        t = clean(s["truth"])
        if not t:
            continue
        ip = img_of.get((s["batch"], s["page"], s["q"]))
        im = imread_cn(ip) if ip else None
        if im is None:
            continue
        f = feature(im)
        if f is None:
            continue
        tot += 1
        lab, _sim = predict_clf(f, cents, cand)
        if lab is not None and clean(lab) == t:
            hit += 1
    print("      同卷（留出真值页）识别对的：%d/%d = %.1f%%"
          % (hit, tot, hit * 100.0 / max(tot, 1)))

    # 跨卷
    hit2 = tot2 = 0
    for b, pg, q, rec, ans, _f in rows:
        if b != BATCH2 or not ans:
            continue
        ip = img_of.get((b, pg, q))
        im = imread_cn(ip) if ip else None
        if im is None:
            continue
        f = feature(im)
        if f is None:
            continue
        tot2 += 1
        lab, _sim = predict_clf(f, centsA, cand_by_batch[BATCH2])
        if lab is not None and clean(lab) == clean(ans):
            hit2 += 1
    print("      ★跨卷（换一套卷子）识别对的：%d/%d" % (hit2, tot2))

    # 4c 分类器直接拿去判分的后果（强制选择 → 永远说「对」）
    def ev(pred, name):
        dec = ok = fn = fp = 0
        for s in samples:
            st = pred(s)
            if st == "blank":
                continue
            dec += 1
            real = truth_class(s["truth"], s["ans"])
            if (st == "correct") == (real == "correct"):
                ok += 1
            if real == "correct" and st == "wrong":
                fn += 1
            if real != "correct" and st == "correct":
                fp += 1
        print("      %-34s 准确率 %5.1f%%  漏判 %d  误给分 %d"
              % (name, ok * 100.0 / max(dec, 1), fn, fp))
        return ok * 100.0 / max(dec, 1)

    print("  4c 把分类器输出直接当判分结果的后果：")

    def clf_pred(s):
        ip = img_of.get((s["batch"], s["page"], s["q"]))
        im = imread_cn(ip) if ip else None
        if im is None:
            return "blank"
        f = feature(im)
        if f is None:
            return "blank"
        lab, _sim = predict_clf(f, cents, cand)
        if lab is None:
            return "blank"
        j = judge(lab, s["acc"], paper_candidates=cand, threshold=2,
                  on_low_conf="wrong")
        return j["status"]

    ev(clf_pred, "分类器直接判（强制选择）")

    # ================================================== 【5】免训练改进
    print("\n" + "-" * 76)
    print("【5】免训练改进尝试：字符混淆感知距离（形近字算半价）")
    print("-" * 76)

    def judge_confuse(rec, acc, pool, thr):
        r = clean(rec)
        if not r:
            return "blank"
        best, bd = None, 99.0
        for a in pool:
            d = confuse_dist(r, clean(a))
            if d < bd:
                best, bd = a, d
        if best is None:
            return "blank"
        if bd > thr:
            return "wrong"
        return "correct" if clean(best) in [clean(a) for a in acc] else "wrong"

    for thr in (1.0, 1.5, 2.0, 2.5, 3.0):
        dec = ok = fn = fp = 0
        for s in samples:
            st = judge_confuse(s["rec"], s["acc"],
                               cand_by_batch[s["batch"]], thr)
            if st == "blank":
                continue
            dec += 1
            real = truth_class(s["truth"], s["ans"])
            if (st == "correct") == (real == "correct"):
                ok += 1
            if real == "correct" and st == "wrong":
                fn += 1
            if real != "correct" and st == "correct":
                fp += 1
        print("  阈值 %.1f  判 %2d 格  准确率 %5.1f%%  漏判 %d  误给分 %d"
              % (thr, dec, ok * 100.0 / max(dec, 1), fn, fp))

    print("\n" + "=" * 76)


if __name__ == "__main__":
    main()
