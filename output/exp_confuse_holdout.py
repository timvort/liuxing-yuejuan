# -*- coding: utf-8 -*-
"""★ 混淆感知距离的**留出验证**（防过拟合到 82 格真值上）。

背景：output/exp_ocr_final.py 在 82 格人工真值上测出
      「字符混淆感知距离 + 阈值 2.5」比普通编辑距离 + 阈值 2 高 1.4 个点。
      但 82 格样本很小，可能是**调参过拟合**。

这里用**另一套卷子**（20261029 批，词典完全不同，405 个非空格）做留出验证：
  - 没有人工真值 → 用「开放识别结果 == 标准答案」当弱真值
    （口径与 manifest 第4列一致：判对=识别结果与标答匹配）
  - 对比：普通编辑距离 vs 混淆感知距离，各自扫阈值
判据：改进必须在**两套卷子上都成立**，否则就是过拟合。
"""
import os
import re
import sys
import io
import json
import collections

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from ocr_engine.fuzzy_match import clean, levenshtein   # noqa: E402

KEYDIR = os.path.join(ROOT, "output", "pilot_fill")
MANIFEST = os.path.join(ROOT, "ocr_engine", "dataset", "manifest.tsv")
BATCH_A = "20261103_102753"
BATCH_B = "20261029_102756"

# 实测得到的手写体形近字混淆（output/exp_ocr_final.py 的字符混淆表）
CONFUSE = {
    ("i", "a"), ("a", "n"), ("n", "u"), ("u", "v"), ("u", "i"),
    ("t", "n"), ("t", "l"), ("r", "n"), ("r", "b"), ("e", "c"),
    ("e", "a"), ("e", "s"), ("g", "a"), ("g", "q"), ("g", "u"),
    ("p", "d"), ("d", "b"), ("b", "i"), ("i", "s"), ("i", "t"),
    ("i", "c"), ("l", "d"), ("m", "n"), ("c", "e"), ("s", "n"),
    ("v", "w"), ("w", "v"), ("o", "a"), ("y", "g"),
}


def confuse_dist(a, b, half=0.5):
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
                sub = half
            else:
                sub = 1.0
            dp[i][j] = min(dp[i - 1][j] + 1.0, dp[i][j - 1] + 1.0,
                           dp[i - 1][j - 1] + sub)
    return dp[n][m]


def load_rows():
    rows = []
    with io.open(MANIFEST, encoding="utf-8") as f:
        for ln in f:
            p = ln.rstrip("\n").split("\t")
            if len(p) < 3:
                continue
            m = re.search(r"pre_(.+?)_page_(\d+)_(\d+)_", p[0])
            if not m:
                continue
            rows.append((m.group(1), m.group(2), m.group(3),
                         p[1].strip(), p[2].strip()))
    return rows


def load_cand(batch):
    p = os.path.join(KEYDIR, "key_%s.json" % batch)
    if not os.path.exists(p):
        return []
    k = json.load(io.open(p, encoding="utf-8"))
    s = set()
    for q, v in k.items():
        for a in (v if isinstance(v, list) else [v]):
            s.add(clean(a))
    return sorted(s)


def evaluate(rows, batch, cand, distfn, thr):
    """弱真值：识别结果 == 标准答案 → 判对；否则判错。"""
    dec = ok = 0
    for b, pg, q, rec, ans in rows:
        if b != batch:
            continue
        r = clean(rec)
        a = clean(ans)
        if not r or not a:
            continue                      # 空白格不参与
        # 候选里最近的那个
        best, bd = None, 1e9
        for c in cand:
            d = distfn(r, c)
            if d < bd:
                best, bd = c, d
        if best is None:
            continue
        if bd > thr:
            continue                      # 拒识（不判）
        dec += 1
        # 弱真值：学生写的其实是不是标答？用「开放识别 == 标答」近似
        real_correct = (r == a)
        judged_correct = (best == a)
        if judged_correct == real_correct:
            ok += 1
    return dec, ok


def main():
    rows = load_rows()
    print("=" * 72)
    print("混淆感知距离 · 留出验证（两套卷子，词典完全不同）")
    print("=" * 72)

    for batch, tag in ((BATCH_A, "A 卷（调参用的）"),
                       (BATCH_B, "B 卷（留出验证）")):
        cand = load_cand(batch)
        print("\n--- %s：%s，候选 %d 词 ---"
              % (tag, batch, len(cand)))
        print("  普通编辑距离：")
        best_plain = None
        for thr in (1.0, 1.5, 2.0, 2.5, 3.0):
            dec, ok = evaluate(rows, batch, cand, levenshtein, thr)
            acc = ok * 100.0 / dec if dec else 0
            print("    阈值 %.1f  判 %3d 格  准确率 %5.1f%%" % (thr, dec, acc))
            if best_plain is None or acc > best_plain[1]:
                best_plain = (thr, acc)
        print("  混淆感知距离：")
        best_conf = None
        for thr in (1.0, 1.5, 2.0, 2.5, 3.0):
            dec, ok = evaluate(rows, batch, cand, confuse_dist, thr)
            acc = ok * 100.0 / dec if dec else 0
            print("    阈值 %.1f  判 %3d 格  准确率 %5.1f%%" % (thr, dec, acc))
            if best_conf is None or acc > best_conf[1]:
                best_conf = (thr, acc)
        print("  ★ 普通最优 阈值%.1f → %.1f%%  |  混淆最优 阈值%.1f → %.1f%%"
              "  |  增益 %+.1f 个百分点"
              % (best_plain[0], best_plain[1],
                 best_conf[0], best_conf[1],
                 best_conf[1] - best_plain[1]))

    print("\n" + "=" * 72)
    print("判读：增益在**两套卷子上都为正** → 不是过拟合，可以上；")
    print("      若 B 卷为负 → 只是 82 格上的调参假象，不能上。")
    print("=" * 72)


if __name__ == "__main__":
    main()
