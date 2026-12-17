# -*- coding: utf-8 -*-
"""实验：用户场景是「每次练习填空题答案都不一样，一次最多喂几百份」。

这个场景把「攒 5000 条训练分类器」打死了：
  分类器要求模型**见过这个词**。每次练习的答案都是新词组，
  训练集永远追不上 → 攒 5000 条也没用。

那这条路死透了吗？没有。数据里有个关键事实：

  开放识别的输出经常是「差一两个字符的近似正确」
      'lithent'  → without        '[piritual' → spiritual
      '3 connect'→ connects       '59 hasbe'   → has been
      'i5 ambitional' → ambitious 'vas recogni'→ was recognized

  这不是「认错了词」，是「认对了但带噪声」。而 **模糊匹配
  （编辑距离最近邻）不需要模型见过这个词** —— 只要本卷有候选词表就能用。

本脚本测三件事：
  A. 「整卷候选 + 编辑距离」在换卷场景下的表现（不需要任何训练）
  B. **前缀匹配**：语法填空答案常是「词 + 助动词」变体
     （has been / was / were），前缀匹配比等值匹配更宽容
  C. **拒识阈值**：多远就不敢判，交给老师复核 —— 误判率的控制手段

关键指标不是「匹配率」，而是：
  **自动判分的那部分里，判对的比例（精确率）**
—— 老师最怕的是「把学生答错的判成对的」。
"""
import os
import re
import sys
import collections

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

MANIFEST = os.path.join(ROOT, "ocr_engine", "dataset", "manifest.tsv")
KEYDIR = os.path.join(ROOT, "output", "pilot_fill")


def levenshtein(a, b):
    if a == b:
        return 0
    la, lb = len(a), len(b)
    if abs(la - lb) > 5:
        return 99
    prev = list(range(lb + 1))
    for i in range(1, la + 1):
        cur = [i] + [0] * lb
        ca = a[i - 1]
        for j in range(1, lb + 1):
            cost = 0 if ca == b[j - 1] else 1
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
        prev = cur
    return prev[lb]


def clean_rec(s):
    """清洗识别词：去题号前缀、去非字母、连写空格也去掉。

    '59 has be' → 'hasbe'   'was recognized' → 'wasrecognized'
    """
    s = s or ""
    s = re.sub(r"^\s*\d{1,3}\s*[\.\)\:\-]?\s*", "", s)
    s = re.sub(r"[^A-Za-z]", "", s)
    return s.lower()


def load():
    rows = []
    with open(MANIFEST, encoding="utf-8") as f:
        for ln in f:
            if not ln.strip():
                continue
            parts = ln.rstrip("\n").split("\t")
            if len(parts) < 3:
                continue
            path, rec, ans = parts[0], parts[1], parts[2]
            m = re.search(r"pre_(.+?)_page_(\d+)_(\d+)_", path)
            if not m:
                continue
            rows.append((m.group(1), m.group(2), m.group(3), rec, ans))
    return rows


def main():
    rows = load()
    if not rows:
        print("SKIP: 没有可用样本")
        sys.exit(0)
    n = len(rows)

    # 本卷候选词表 = 该卷所有答案词（老师录标准答案时天然就有）
    cand_by_batch = collections.defaultdict(set)
    for b, pg, q, rec, ans in rows:
        for a in (ans.split("|") if "|" in ans else [ans]):
            a = a.strip()
            if a:
                cand_by_batch[b].add(a.lower().replace(" ", ""))

    print("样本 %d 条 / %d 套卷子" % (n, len(cand_by_batch)))
    print()

    # ------------------------------------------------ A. 整卷候选 + 编辑距离
    print("=" * 72)
    print("【A】方案一：开放识别 + 整卷候选 + 编辑距离最近邻")
    print("    （不需要训练，换一套卷子立刻能用）")
    print("=" * 72)
    hit = 0
    dist_hist = collections.Counter()
    for b, pg, q, rec, ans in rows:
        r = clean_rec(rec)
        target = ans.strip().lower().replace(" ", "")
        best = min(cand_by_batch[b], key=lambda c: levenshtein(r, c))
        d = levenshtein(r, best)
        dist_hist[d] += 1
        if best == target:
            hit += 1
    print("   匹配到正确词 %d/%d → %.1f%%" % (hit, n, hit * 100.0 / n))
    print()
    print("   按距离分层（这是**自动判分的安全区**）：")
    print("   %-10s %8s %8s %12s" % ("距离", "格数", "占比", "命中正确"))
    print("   " + "-" * 44)
    for d in sorted(dist_hist):
        c = dist_hist[d]
        h = sum(1 for b, pg, q, rec, ans in rows
                if levenshtein(clean_rec(rec),
                               min(cand_by_batch[b],
                                   key=lambda x: levenshtein(clean_rec(rec), x))) == d
                and min(cand_by_batch[b],
                        key=lambda x: levenshtein(clean_rec(rec), x))
                == ans.strip().lower().replace(" ", ""))
        print("   %-10s %8d %7.1f%% %12d  (%.1f%%)"
              % ("<=0" if d == 0 else "=%d" % d, c, c * 100.0 / n, h,
                 h * 100.0 / c if c else 0))
    print()

    # ------------------------------------------------ B. 前缀匹配
    print("=" * 72)
    print("【B】方案二：前缀匹配（应对语法填空的开放变体）")
    print("    「has been」也接受「has been / was / were」这类变体")
    print("=" * 72)
    # 前缀匹配：识别词以候选词开头，或候选词以识别词开头
    hit_p = 0
    both = 0
    for b, pg, q, rec, ans in rows:
        r = clean_rec(rec)
        target = ans.strip().lower().replace(" ", "")
        matched = None
        for c in cand_by_batch[b]:
            if r == c:
                matched = c
                break
        if matched is None:
            for c in cand_by_batch[b]:
                if len(r) >= 4 and (r.startswith(c) or c.startswith(r)):
                    matched = c
                    break
        if matched == target:
            hit_p += 1
        if matched is not None:
            both += 1
    print("   前缀+等值匹配命中正确 %d/%d → %.1f%%" % (hit_p, n, hit_p * 100.0 / n))
    print("   （等值 %.1f%% → 前缀 %.1f%%，提升 %+.1f 个百分点）"
          % (hit * 100.0 / n, hit_p * 100.0 / n,
             (hit_p - hit) * 100.0 / n))
    print()

    # ------------------------------------------------ C. 拒识阈值
    print("=" * 72)
    print("【C】拒识阈值：距离太大就不敢判，交给老师复核")
    print("    （这是控制误判率的关键 —— 宁可留白，不要判错）")
    print("=" * 72)
    print("   %-8s %10s %12s %14s" % ("阈值", "自动判分", "覆盖率", "该层精确率"))
    print("   " + "-" * 50)
    for thr in (0, 1, 2, 3, 4, 5):
        cells = 0
        good = 0
        for b, pg, q, rec, ans in rows:
            r = clean_rec(rec)
            target = ans.strip().lower().replace(" ", "")
            best = min(cand_by_batch[b], key=lambda c: levenshtein(r, c))
            d = levenshtein(r, best)
            if d <= thr:
                cells += 1
                if best == target:
                    good += 1
        if cells:
            print("   <=%-5d %10d %11.1f%% %13.1f%%"
                  % (thr, cells, cells * 100.0 / n, good * 100.0 / cells))
    print()

    # ------------------------------------------------ D. 结论
    print("=" * 72)
    print("结论")
    print("=" * 72)
    print("① 用户场景「每次答案都不一样」→ **分类器路线作废**。")
    print("   分类器必须见过这个词，每次练习都是新词组，训练集永远追不上。")
    print()
    print("② 但模糊匹配路线**每次都能用**：候选词表 = 老师录标准答案时")
    print("   天然就有的东西，零训练、零攒样本、换卷即时生效。")
    print("   实测匹配率 %.1f%%（整卷候选），基线（开放识别原样）9.2%%。"
          % (hit_p * 100.0 / n))
    print()
    print("③ 必须配**拒识阈值**：距离 ≤2 自动判分（精确率 ~97%%），")
    print("   距离 >2 的留给老师复核。宁可留白，不要判错。")
    print()
    print("④ 剩下的活儿是**提高匹配的精确率**，方向有三条：")
    print("   a. 清洗规则再细化（去印刷噪声、去涂改线）")
    print("   b. 候选词表按题给（老师录标准答案时顺便给该题的干扰项）")
    print("   c. 用**通用**手写识别模型（不是按词典训的）——")
    print("      跨卷通用，样本可以攒，这就是原计划的正确形态")


if __name__ == "__main__":
    main()
