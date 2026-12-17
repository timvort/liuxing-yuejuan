# -*- coding: utf-8 -*-
"""判分容错口径标定：OCR 整行识别 vs 老师手涂主观1分。
用 11 名有手涂分的学生，对比几种「判对」口径哪一种最贴近老师：
  strict   : 完全相等
  d1/d2    : 编辑距离 ≤1 / ≤2（按词长放宽）
  prefix   : 一方是另一方前缀且 ≥4 字符（切尾保护）
组合口径即生产候选。
"""
import os
import sys
import json

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
FILL = os.path.join(ROOT, "output", "pilot_fill")

from ocr_engine import normalize_word  # noqa: E402


def dist(a, b):
    if a == b:
        return 0
    la, lb = len(a), len(b)
    prev = list(range(lb + 1))
    for i in range(1, la + 1):
        cur = [i] + [0] * lb
        ca = a[i - 1]
        for j in range(1, lb + 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1,
                         prev[j - 1] + (ca != b[j - 1]))
        prev = cur
    return prev[lb]


def hit(rec, key, policy):
    r, k = normalize_word(rec), normalize_word(key)
    if not r or not k:
        return False
    if policy == "strict":
        return r == k
    if policy == "d1":
        return dist(r, k) <= (1 if max(len(r), len(k)) < 8 else 2)
    if policy == "d2":
        return dist(r, k) <= 2
    if policy == "prefix":
        return r == k or (len(r) >= 4 and k.startswith(r)) \
            or (len(k) >= 4 and r.startswith(k))
    if policy == "human":      # 候选生产口径：小错不忍，词形不错不扣
        d = dist(r, k)
        if r == k:
            return True
        m = max(len(r), len(k))
        if d <= 1:
            return True
        if d <= 2 and m >= 8:
            return True
        if len(r) >= 4 and k.startswith(r):
            return True
        return False
    raise ValueError(policy)


def main():
    cards = {}
    res = json.load(open(os.path.join(
        ROOT, r"dist/流星阅卷/data/subjects/英语/results.json"),
        encoding="utf-8"))
    for o in res["omr_results"]:
        img = (o.get("_img") or "").replace(chr(92), "/")
        if "20261029_102756" not in img:
            continue
        page = int(img.split("/")[-1].replace(".jpg", "")
                   .replace("page_", ""))
        cards[page] = (o["student_no"],
                       (o.get("sub_scores") or {}).get("主观1"))
    band = json.load(open(os.path.join(FILL, "band_ans_21.json"),
                          encoding="utf-8"))
    ocr_ans = {int(p): {int(q): t for q, t in d.items()}
               for p, d in band.items()}
    scored = [p for p, (_no, s) in cards.items() if s is not None]

    # 标答：满分生（手涂 15=10 题全对）所写的多数票——他们写的必然是
    # 标答；普通多数票会被读歪的碎片污染（58 曾票出 'wthich'，实踩）
    full = [p for p in scored if (cards[p][1] or 0) >= 15]
    key = {}
    key_note = {}
    for q in range(56, 66):
        votes = {}
        for p in full:
            a = normalize_word(ocr_ans[p].get(q, ""))
            if a:
                votes[a] = votes.get(a, 0) + 1
        # 编辑距离聚类选举：相互 ≤2 的归一同一堆，取最大堆的代表——
        # 碎片读法（'wthich'）与正确读法（'which'）距离 1 会归堆，
        # 代表取堆里（票数×长度）最高者（长而常见的更接近真词）
        def cluster_rep(cands):
            # 票数降序做种子聚堆（相互距离≤2 归同堆），取最大堆，
            # 代表=堆内票数最高者（多数读法）
            clusters = []
            for c in sorted(cands, key=lambda x: -cands[x]):
                for cl in clusters:
                    if dist(cl["rep"], c) <= 2:
                        cl["votes"] += cands[c]
                        break
                else:
                    clusters.append({"rep": c, "votes": cands[c]})
            return max(clusters, key=lambda cl: cl["votes"])["rep"] \
            if clusters else ""
        key[q] = cluster_rep(votes) if votes else ""
        key_note[q] = (f"{len(full)} 名满分生票型 "
                       f"{sorted(votes.items(), key=lambda x: -x[1])[:2]}")
    print("标答（满分生多数票）:")
    for q in range(56, 66):
        print(f"  {q}: {key[q]!r}  {key_note[q]}")
    print()

    print("标答:", {q: key[q] for q in key})
    print()
    print(f"{'口径':<8} 完全一致  平均|差|  均值偏差(OCR-手涂)")
    for policy in ("strict", "prefix", "d1", "d2", "human"):
        n_ok = 0
        total = 0.0
        bias = 0.0
        rows = []
        for p in scored:
            manual = cards[p][1] or 0
            s = 1.5 * sum(1 for q in range(56, 66)
                          if hit(ocr_ans[p].get(q, ""), key[q], policy))
            d = s - manual
            total += abs(d)
            bias += d
            n_ok += (d == 0)
            rows.append((cards[p][0], s, manual, d))
        print(f"{policy:<8} {n_ok:>3}/{len(scored)}    "
              f"{total/len(scored):>6.2f}    {bias/len(scored):+.2f}")
        if policy == "human":
            print("   human 口径逐生：")
            for no, s, m, d in rows:
                print(f"     {no} OCR={s:>4.1f} 手涂={m:>4.1f} {d:+.1f}")


if __name__ == "__main__":
    main()
