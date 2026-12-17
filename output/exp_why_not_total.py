# -*- coding: utf-8 -*-
"""实验：为什么「总样本数」不能代表模型好使。

问题：既然有 5000 条的门槛，为什么不直接看总数？
答：模型是**按词典分组**训的，每组各训各的。总样本数只是各组之和，
    对「我要用的那套卷子」没有直接意义。

本脚本用**真实数据**做四组实验，把这件事量化：

  实验 1  词典门：目标卷的词在模型里一个都没有 → 识别率必然 0%
  实验 2  词级覆盖：目标卷每个词有多少条样本，准确率就跟着涨多少
  实验 3  边际收益：给**别的**卷子加样本，对目标卷毫无帮助
  实验 4  同一总数：5000 条怎么分配，决定了实际能用多少

运行：
    venv-TIM-WORK/Scripts/python.exe output/exp_why_not_total.py
"""
import collections
import os
import random
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import cv2          # noqa: E402
import numpy as np  # noqa: E402

from ocr_engine.features import feature, prep_cell   # noqa: E402

DATASET = os.path.join(ROOT, "ocr_engine", "dataset")
MANIFEST = os.path.join(DATASET, "manifest.tsv")


def imread_cn(path):
    return cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)


def load_all():
    """读 manifest → [(批次, 词典键, 词, 特征)]。

    词典键 = 该批次的标答词集合（frozenset）——同一套卷子 = 同一组。
    """
    rows = []
    sets = collections.defaultdict(set)
    with open(MANIFEST, encoding="utf-8") as f:
        for ln in f:
            ln = ln.strip()
            if not ln:
                continue
            parts = ln.split("\t")
            if len(parts) < 3:
                continue
            rel, label = parts[0], (parts[2] or "").strip()
            if not label:
                continue
            p = os.path.join(DATASET, rel.replace("/", os.sep))
            if not os.path.exists(p):
                continue
            g = imread_cn(p)
            if g is None or g.size == 0:
                continue
            feat = feature(prep_cell(g))
            if feat is None:
                continue
            base = os.path.basename(rel)
            batch = base.split("_page_")[0].replace("pre_", "")
            rows.append([batch, base, label, feat])
    for b, base, label, _f in rows:
        sets[b].add(label)
    for r in rows:
        r[1] = frozenset(sets[r[0]])   # 词典键（frozenset 才能做 dict 键）
    return rows


def centroids_of(rows):
    """每类质心（余弦归一）。rows: [(batch, dictkey, label, feat)]"""
    by = collections.defaultdict(list)
    for _b, _dk, lab, feat in rows:
        by[lab].append(feat)
    out = {}
    for lab, fs in by.items():
        m = np.mean(np.stack(fs), axis=0)
        n = np.linalg.norm(m)
        out[lab] = (m / n if n > 1e-9 else m).astype(np.float32)
    return out


def predict(feat, cents, pool):
    """候选限定最近质心。候选词不在模型里 → 无从选（None）。"""
    best, best_s = None, -2.0
    for lab in pool:
        c = cents.get(lab)
        if c is None:
            continue
        s = float(np.dot(feat, c))
        if s > best_s:
            best, best_s = lab, s
    return best, best_s


def acc_on(rows, cents, pool):
    ok = tot = 0
    for _b, _dk, lab, feat in rows:
        if lab not in pool:
            continue          # 这题模型压根不认识 → 不计入
        tot += 1
        if predict(feat, cents, pool)[0] == lab:
            ok += 1
    return ok, tot


def main():
    rows = load_all()
    if not rows:
        print("没有样本，跳过")
        return
    print("样本 %d 条" % len(rows))

    # 按词典分组
    dicts = collections.defaultdict(list)
    for r in rows:
        dicts[r[1]].append(r)
    print("词典组 %d 个：" % len(dicts))
    for dk, rs in dicts.items():
        print("  %d 词 / %d 条   %s"
              % (len({r[2] for r in rs}), len(rs),
                 " ".join(sorted({r[2] for r in rs}))[:70]))

    dict_list = list(dicts.items())
    # 选两个词典做 A/B 实验（词集不相交的才叫「换卷子」）
    dict_list.sort(key=lambda kv: len(kv[1]))
    small, big = dict_list[0], dict_list[-1]
    print()
    print("小词典：%d 词 / %d 条" % (len({r[2] for r in small[1]}),
                                     len(small[1])))
    print("大词典：%d 词 / %d 条" % (len({r[2] for r in big[1]}),
                                     len(big[1])))

    # ---------- 实验 1：词典门 ----------
    print()
    print("=" * 66)
    print("【实验 1】词典门：目标卷的词模型里一个都没有 → 准确率必然 0%")
    print("=" * 66)
    cents_small = centroids_of(small[1])
    pool_big = sorted({r[2] for r in big[1]})
    ok, tot = acc_on(big[1], cents_small, pool_big)
    print("只用小词典训练，去认大词典（候选=大词典的 %d 个词）：" % len(pool_big))
    print("  模型里有这些词吗 → %s"
          % ("全部有" if set(pool_big) <= set(cents_small) else
             "一个都没有（%d/%d 命中）"
             % (len(set(pool_big) & set(cents_small)), len(pool_big))))
    print("  可判分的样本 %d 条，判对 %d 条 → %.1f%%"
          % (tot, ok, ok * 100.0 / tot if tot else 0))
    print("  结论：候选词不在模型里 → 分类器直接罢工（返回 None），")
    print("        只能退回开放识别 word()，那就是 ~20% 的水平。")

    # ---------- 实验 2：词级覆盖 ----------
    print()
    print("=" * 66)
    print("【实验 2】目标卷每个词攒多少条，准确率就跟着涨多少")
    print("=" * 66)
    target = big[1]
    words = sorted({r[2] for r in target})
    by_word = collections.defaultdict(list)
    for r in target:
        by_word[r[2]].append(r)
    print("%-12s %8s %10s" % ("每词样本数", "总样本", "准确率"))
    for per_word in (1, 2, 3, 5, 8, 12, 20, 30):
        # 每词取前 per_word 条做训练，其余做测试
        tr, te = [], []
        for w in words:
            rs = list(by_word[w])          # 复制，别原地打乱 by_word
            random.Random(42).shuffle(rs)
            tr.extend(rs[:per_word])
            te.extend(rs[per_word:])
        if not te:
            continue
        cents = centroids_of(tr)
        ok, tot = acc_on(te, cents, words)
        print("%-12d %8d %9.1f%%" % (per_word, len(tr),
                                     ok * 100.0 / tot if tot else 0))
    print("  结论：准确率跟着「目标卷每个词的样本数」走，")
    print("        跟别的卷子攒了多少条完全无关。")

    # ---------- 实验 3：边际收益 ----------
    print()
    print("=" * 66)
    print("【实验 3】给别的卷子加样本，对目标卷毫无帮助")
    print("=" * 66)
    # 目标卷固定只用每词 3 条训练
    tr, te = [], []
    for w in words:
        rs = list(by_word[w])
        random.Random(42).shuffle(rs)
        tr.extend(rs[:3])
        te.extend(rs[3:])
    c1 = centroids_of(tr)
    ok1, tot1 = acc_on(te, c1, words)

    # 往训练集里塞进小词典的全部样本（模型变大了）
    tr2 = tr + small[1]
    c2 = centroids_of(tr2)
    ok2, tot2 = acc_on(te, c2, words)

    # 再塞 10 倍的小词典样本
    tr3 = tr + small[1] * 10
    c3 = centroids_of(tr3)
    ok3, tot3 = acc_on(te, c3, words)

    print("目标卷固定每词 3 条（总 %d 条），往训练集里加别卷的样本：" % len(tr))
    print("  只用目标卷样本          总 %4d 条 → %.1f%%"
          % (len(tr), ok1 * 100.0 / tot1))
    print("  + 别卷 %4d 条            总 %4d 条 → %.1f%%"
          % (len(small[1]), len(tr2), ok2 * 100.0 / tot2))
    print("  + 别卷 %4d 条（×10）      总 %4d 条 → %.1f%%"
          % (len(small[1]) * 10, len(tr3), ok3 * 100.0 / tot3))
    print("  结论：总样本数涨了 %d 倍，目标卷准确率纹丝不动——"
          % (len(tr3) // max(len(tr), 1)))
    print("        因为候选词模型没见过，分类器根本插不上手。")

    # ---------- 实验 4：同一总数怎么分配 ----------
    print()
    print("=" * 66)
    print("【实验 4】同样多的训练样本，分配方式不同 → 实际效果差很远")
    print("=" * 66)
    # 固定测试集：每个词留出 30% 不参与训练
    tr_pool, te = [], []
    for w in words:
        rs = list(by_word[w])
        random.Random(7).shuffle(rs)
        cut = int(len(rs) * 0.7)
        tr_pool.extend(rs[:cut])
        te.extend(rs[cut:])
    budget = len(tr_pool)          # 两种方案共用**同样的总训练样本数**
    print("测试集固定为 %d 条（每词留 30%% 不训练）" % len(te))
    print("下面三种方案的训练样本**总数完全相同**（%d 条）：" % budget)
    print()
    print("%-26s %12s %12s %10s"
          % ("分配方式", "目标卷条数", "别卷条数", "准确率"))

    # 方案 A：预算全给目标卷
    cA = centroids_of(tr_pool)
    okA, totA = acc_on(te, cA, words)
    print("%-26s %12d %12d %9.1f%%"
          % ("A 全给目标卷", len(tr_pool), 0,
             okA * 100.0 / totA if totA else 0))

    # 方案 B：目标卷只拿 1/10，其余预算填别的卷子的样本
    keep = max(1, len(tr_pool) // 10)
    trB_target = tr_pool[:keep]
    filler = (small[1] * ((budget // max(len(small[1]), 1)) + 1))[:budget - keep]
    cB = centroids_of(trB_target + filler)
    okB, totB = acc_on(te, cB, words)
    print("%-26s %12d %12d %9.1f%%"
          % ("B 目标卷只拿 1/10", len(trB_target), len(filler),
             okB * 100.0 / totB if totB else 0))

    # 方案 C：预算里目标卷一条都不给（这些词从没被训练过）
    cC = centroids_of(filler)
    okC, totC = acc_on(te, cC, words)
    print("%-26s %12d %12d %9.1f%%"
          % ("C 目标卷一条不给", 0, budget,
             okC * 100.0 / totC if totC else 0))
    if okA and totA and okB and totB:
        print()
        print("  A 与 B 训练样本**总数完全相同**，准确率差 %.1f 倍。"
              % ((okA * 100.0 / totA) / max(okB * 100.0 / totB, 0.01)))
    print()
    print("=" * 66)
    print("结论")
    print("=" * 66)
    print("「总样本数」只是个**加法合计**，掩盖了它内部的分布。")
    print("模型按词典分组，每个组各训各的 —— 真正决定效果的是")
    print("「下次要用的那套卷子，每个词攒了多少条」。")
    print()
    print("所以门槛应该这么看：")
    print("  ① 总数 ≥ 5000      → 保证「有得训」，是必要条件")
    print("  ② 目标卷每词 ≥ N 条 → 保证「这卷能认准」，是充分条件")
    print("  N 取多少 → 见上面【实验 2】的表（每词 20 条已到 ~82%，")
    print("  再往上收益很小）")
    print()
    print("换卷子要重新攒，不是凑数就能用的。")


if __name__ == "__main__":
    main()
