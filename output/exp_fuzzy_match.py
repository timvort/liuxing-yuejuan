# -*- coding: utf-8 -*-
"""实验：每次练习答案都不同 → 「攒样本训练分类器」这条路走不通，
那还有哪条路能走？

核心洞察（来自真实数据）：
  开放识别的输出经常是「差一两个字符的近似正确」
      'lithent'  → without
      '[piritual'→ spiritual
      '3 connect'→ connects
      '59 hasbe' → hasbeen
  这些不是「认错了词」，而是「认对了但带了噪声」。

  → 词典受限分类器（质心最近邻）要求模型**见过这个词**，
    新卷子必然没见过 → 0%。
  → 但「开放识别 + 模糊匹配到本卷候选词」**不需要模型见过词**，
    只要本卷有候选词表就能用 —— 而候选词表是老师录入标准答案时
    天然就有的东西。

本脚本用现有 2627 条真实样本实测这条路能到多少。

输出：
  【1】基线：开放识别原样精确匹配
  【2】清洗后精确匹配（去题号前缀/空格/标点）
  【3】模糊匹配（编辑距离最近邻，候选集=本卷全部答案词）
  【4】分层：按编辑距离分层，看「自动判分安全区」的精确率
  【5】每题独立候选 vs 整卷候选 的差别
"""
import os
import re
import sys
import collections

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

MANIFEST = os.path.join(ROOT, "ocr_engine", "dataset", "manifest.tsv")


# ---------------------------------------------------------------- 工具
def levenshtein(a, b):
    """编辑距离（带长度上限剪枝）。"""
    if a == b:
        return 0
    la, lb = len(a), len(b)
    if abs(la - lb) > 4:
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
    """清洗识别词：去掉题号前缀、空白、标点、常见噪声字符。

    实测噪声形态：
      '59 hasbe'  → 题号前缀 + 空格
      '3 connect' → 题号前缀 + 空格
      '[piritual' → 印刷残留符号
    """
    s = s or ""
    # 去题号前缀：开头的数字 + 可选分隔符
    s = re.sub(r"^\s*\d{1,3}\s*[\.\)\:\-]?\s*", "", s)
    # 只保留字母（去掉括号、引号、标点、空白）
    s = re.sub(r"[^A-Za-z]", "", s)
    return s.lower()


def load():
    """读 manifest → [(batch, q, rec, ans)]"""
    if not os.path.exists(MANIFEST):
        print("SKIP: 没有 manifest")
        sys.exit(0)
    rows = []
    with open(MANIFEST, encoding="utf-8") as f:
        for ln in f:
            ln = ln.rstrip("\n")
            if not ln.strip():
                continue
            parts = ln.split("\t")
            if len(parts) < 3:
                continue
            path, rec, ans = parts[0], parts[1], parts[2]
            m = re.search(r"pre_(.+?)_page_(\d+)_(\d+)_", path)
            if not m:
                continue
            batch, q = m.group(1), m.group(3)
            rows.append((batch, q, rec, ans))
    return rows


def main():
    rows = load()
    if not rows:
        print("SKIP: 没有可用样本")
        sys.exit(0)
    n = len(rows)

    # 每套卷子的候选词表（= 老师录的标准答案里的全部词）
    cand_by_batch = collections.defaultdict(set)
    for b, q, rec, ans in rows:
        for a in (ans.split("|") if "|" in ans else [ans]):
            a = a.strip()
            if a:
                cand_by_batch[b].add(a.lower())

    # 每题候选（只该题自己的答案）
    cand_by_q = {}
    for b, q, rec, ans in rows:
        cand_by_q[(b, q)] = (ans.split("|") if "|" in ans else [ans])

    print("样本 %d 条 / %d 套卷子" % (n, len(cand_by_batch)))
    for b in sorted(cand_by_batch):
        print("   %-20s 候选词 %d 个" % (b, len(cand_by_batch[b])))
    print()

    # ---------------------------------------------------- 1. 基线
    ok_raw = sum(1 for b, q, rec, ans in rows
                 if rec.strip().lower() == ans.strip().lower())
    print("=" * 70)
    print("【1】基线：开放识别原样精确匹配")
    print("=" * 70)
    print("   %d/%d → %.1f%%" % (ok_raw, n, ok_raw * 100.0 / n))
    print()

    # ---------------------------------------------------- 2. 清洗后
    ok_clean = 0
    for b, q, rec, ans in rows:
        if clean_rec(rec) == ans.strip().lower().replace(" ", ""):
            ok_clean += 1
    print("=" * 70)
    print("【2】清洗后精确匹配（去题号前缀/空白/标点）")
    print("=" * 70)
    print("   %d/%d → %.1f%%" % (ok_clean, n, ok_clean * 100.0 / n))
    print("   相对基线提升 %+.1f 个百分点"
          % ((ok_clean - ok_raw) * 100.0 / n))
    print()

    # ---------------------------------------------------- 3. 模糊匹配
    ok_fuzzy = 0
    ok_fuzzy_q = 0
    dist_hist = collections.Counter()
    dist_hit = collections.Counter()      # dist -> 命中正确答案的次数
    for b, q, rec, ans in rows:
        r = clean_rec(rec)
        target = ans.strip().lower().replace(" ", "")
        # 整卷候选
        best = min(cand_by_batch[b], key=lambda c: levenshtein(r, c))
        d = levenshtein(r, best)
        dist_hist[d] += 1
        if best == target:
            ok_fuzzy += 1
            dist_hit[d] += 1
        # 每题独立候选（只有该题自己的答案）
        qc = [x.strip().lower().replace(" ", "")
              for x in cand_by_q[(b, q)]]
        bestq = min(qc, key=lambda c: levenshtein(r, c))
        if bestq == target:
            ok_fuzzy_q += 1
    print("=" * 70)
    print("【3】模糊匹配（编辑距离最近邻 → 候选词）")
    print("=" * 70)
    print("   候选集 = 整卷答案词：%d/%d → %.1f%%"
          % (ok_fuzzy, n, ok_fuzzy * 100.0 / n))
    print("   候选集 = 该题答案  ：%d/%d → %.1f%%"
          % (ok_fuzzy_q, n, ok_fuzzy_q * 100.0 / n))
    print("   相对基线提升 %+.1f 个百分点"
          % ((ok_fuzzy - ok_raw) * 100.0 / n))
    print()

    # ---------------------------------------------------- 4. 分层
    print("=" * 70)
    print("【4】按编辑距离分层 —— 「自动判分安全区」有多宽")
    print("=" * 70)
    print("%-8s %10s %12s %12s" % ("距离", "格数", "占比", "命中正确答案"))
    print("-" * 48)
    cum_cells = 0
    cum_hit = 0
    for d in sorted(dist_hist):
        cells = dist_hist[d]
        hit = dist_hit.get(d, 0)
        cum_cells += cells
        cum_hit += hit
        print("%-8s %10d %11.1f%% %12d  (该层精确率 %.1f%%)"
              % ("<=%d" % d if d == 0 else "=%d" % d,
                 cells, cells * 100.0 / n, hit,
                 hit * 100.0 / cells if cells else 0))
    print()
    for thr in (1, 2, 3):
        cells = sum(v for k, v in dist_hist.items() if k <= thr)
        hit = sum(v for k, v in dist_hit.items() if k <= thr)
        if cells:
            print("   距离 ≤%d：覆盖 %d 格 (%.1f%%)，其中 %.1f%% 匹配到正确答案"
                  % (thr, cells, cells * 100.0 / n, hit * 100.0 / cells))
    print()

    # ---------------------------------------------------- 5. 结论
    print("=" * 70)
    print("结论")
    print("=" * 70)
    print("① 「攒 5000 条训练分类器」对「每次答案都不一样」的场景**不成立**：")
    print("   模型必须见过这个词，新卷子的词它必然没见过。")
    print()
    print("② 「开放识别 + 模糊匹配」**每套新卷子立刻可用**，不需要攒样本：")
    print("   候选词表 = 老师录标准答案时天然就有的东西。")
    print("   %.1f%%（整卷候选） vs 开放识别原样 %.1f%%。"
          % (ok_fuzzy * 100.0 / n, ok_raw * 100.0 / n))
    print()
    print("③ 代价：模糊匹配会把「学生真答错」也拉近到某个候选上。")
    print("   所以必须靠编辑距离分层 —— 距离小的自动判分，")
    print("   距离大的留给老师复核（宁可留白不要判错）。")
    print()
    print("④ 「每题独立候选」比「整卷候选」更准（%.1f%% vs %.1f%%），"
          % (ok_fuzzy_q * 100.0 / n, ok_fuzzy * 100.0 / n))
    print("   但每题独立候选**要求老师按题给候选词**，录入成本更高。")
    print("   折中：按题给「标准答案 + 该题可能的干扰项」。")


if __name__ == "__main__":
    main()
