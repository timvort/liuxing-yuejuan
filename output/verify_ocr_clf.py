# -*- coding: utf-8 -*-
"""英语填空 OCR 分类器效果验证（严格分组交叉验证）。

两种切分都要看，含义不同：

  A. 组内交叉验证（按页分组）——**上线后能指望的水平**。
     同一套卷子的不同页留出，训练/测试零重叠。真实场景就是
     「见过的卷子、没见过的学生」。

  B. 跨批次留出（整套卷子都不在训练集里）——**换一套卷子时的水平**。
     这里必须看**明细**：留出一批时，若另一批共用同一套词典
     （同一套卷子扫两次），词典其实还在训练集里 → 准确率当然高。
     把这种「同词典换批次」和「真·跨词典」混在一起求平均，
     会把换卷子的水平吹得虚高。

另外留一法自评会虚高约 10 个百分点，**别用它的数字对外报**。

用法：
    venv-TIM-WORK/Scripts/python.exe output/verify_ocr_clf.py
"""
import collections
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import cv2          # noqa: E402
import numpy as np   # noqa: E402

from ocr_engine.features import feature, prep_cell   # noqa: E402

DATASET = os.path.join(ROOT, "ocr_engine", "dataset")
MANIFEST = os.path.join(DATASET, "manifest.tsv")

FAILS = []


def expect(cond, msg):
    if cond:
        print("  [OK]   %s" % msg)
    else:
        print("  [FAIL] %s" % msg)
        FAILS.append(msg)


def load():
    """→ [(批次, 页, 特征, 标签, 识别词, 是否判对)]"""
    if not os.path.exists(MANIFEST):
        print("没有样本：%s 不存在。先跑 collect_fill_samples.py。" % MANIFEST)
        return []
    out = []
    with open(MANIFEST, encoding="utf-8") as f:
        for ln in f:
            ln = ln.strip()
            if not ln:
                continue
            parts = ln.split("\t")
            if len(parts) < 3:
                continue
            rel, rec, label = parts[0], parts[1], parts[2]
            label = (label or "").strip()
            if not label:
                continue
            p = os.path.join(DATASET, rel.replace("/", os.sep))
            if not os.path.exists(p):
                continue
            g = cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
            if g is None or g.size == 0:
                continue
            m = re.search(r"pre_(.+?)_(page_\d+)_", rel)
            batch = m.group(1) if m else "?"
            page = m.group(2) if m else rel
            out.append((batch, page, feature(prep_cell(g)), label, rec,
                        parts[3] if len(parts) > 3 else ""))
    return out


def centroids(rows):
    """rows: [(feat, label)] → {label: 归一化质心}"""
    by = collections.defaultdict(list)
    for feat, lab in rows:
        by[lab].append(feat)
    out = {}
    for lab, feats in by.items():
        m = np.mean(np.stack(feats), axis=0)
        n = np.linalg.norm(m)
        out[lab] = m / n if n > 1e-9 else m
    return out


def predict(feat, cents, pool=None):
    best, bs = None, -2.0
    for lab, c in cents.items():
        if pool is not None and lab not in pool:
            continue
        s = float(np.dot(feat, c))
        if s > bs:
            best, bs = lab, s
    return best, bs


def cv_within(data, K=5):
    """A. 组内交叉验证：按页留出，训练/测试零重叠。

    只在**同一词典组**内做——混着做等于让模型见到测试卷的词典。
    """
    by_batch = collections.defaultdict(list)
    for d in data:
        by_batch[d[0]].append(d)
    all_ok = all_tot = 0
    per_batch = {}
    for batch, rows in sorted(by_batch.items()):
        pages = sorted({d[1] for d in rows})
        if len(pages) < K:
            K2 = max(2, len(pages))
        else:
            K2 = K
        ok = tot = 0
        for k in range(K2):
            test_pages = {p for j, p in enumerate(pages) if j % K2 == k}
            tr = [(d[2], d[3]) for d in rows if d[1] not in test_pages]
            te = [d for d in rows if d[1] in test_pages]
            if not tr or not te:
                continue
            cents = centroids(tr)
            pool = set(cents.keys())
            for d in te:
                pred, _ = predict(d[2], cents, pool)
                tot += 1
                if pred == d[3]:
                    ok += 1
        if tot:
            per_batch[batch] = (ok, tot)
            all_ok += ok
            all_tot += tot
    return all_ok, all_tot, per_batch


def cv_cross_dict(data, K=5):
    """B. 跨批次留出（整套卷子都不在训练集里）。

    返回 (汇总ok, 汇总tot, 明细{batch: (ok, tot, shared_dict)})。
    **明细必须看**：留出一批时，若另一批**共用同一套词典**（同一套卷子
    扫两次），那批的词典其实还在训练集里 → 准确率当然高。把它和
    「真·跨词典」（该批次的词典在别的批次里根本没有）的批次混在一起
    求平均，会把跨词典水平吹得虚高。
    """
    batches = sorted({d[0] for d in data})
    if len(batches) < 2:
        return None
    # 每批次的词典（标签集合）
    dict_of = {}
    for d in data:
        dict_of.setdefault(d[0], set()).add(d[3])

    ok = tot = 0
    detail = {}
    for k in range(min(K, len(batches))):
        test_b = {b for j, b in enumerate(batches)
                  if j % min(K, len(batches)) == k}
        tr = [(d[2], d[3]) for d in data if d[0] not in test_b]
        te = [d for d in data if d[0] in test_b]
        if not tr or not te:
            continue
        cents = centroids(tr)
        for b in sorted(test_b):
            b_ok = b_tot = 0
            for d in te:
                if d[0] != b:
                    continue
                # 换卷子 → 候选词不在模型里 → 分类器必须让位给开放识别
                pred, _ = predict(d[2], cents)
                b_tot += 1
                if pred == d[3]:
                    b_ok += 1
            # 该批次的词典是否被别的批次共享？
            shared = any(dict_of[o] == dict_of[b] for o in batches
                         if o not in test_b)
            detail[b] = (b_ok, b_tot, shared)
            ok += b_ok
            tot += b_tot
    return ok, tot, detail


def main():
    data = load()
    if not data:
        print("SKIP: 没有可用样本")
        sys.exit(0)

    total = len(data)
    batches = sorted({d[0] for d in data})
    words = sorted({d[3] for d in data})
    ocr_ok = sum(1 for d in data if d[5] == "1")
    print("样本 %d 条 / %d 批次 / 词典 %d 词" % (total, len(batches), len(words)))
    print("开放识别（RapidOCR）基线准确率：%.1f%% (%d/%d)"
          % (ocr_ok * 100.0 / total, ocr_ok, total))
    print()

    print("【A】组内交叉验证（按页留出，训练/测试零重叠）——上线可指望的水平")
    ok, tot, per = cv_within(data)
    for b, (o, t) in per.items():
        print("    %-18s %4d 条 → %.1f%%" % (b, t, o * 100.0 / t))
    within = ok * 100.0 / tot if tot else 0.0
    print("    合计：%d/%d → %.1f%%" % (ok, tot, within))
    print()

    print("【B】跨批次留出（整套卷子都不在训练集里）")
    cross = cv_cross_dict(data)
    true_ok = true_tot = 0
    if cross:
        o, t, detail = cross
        for b, (bo, bt, shared) in sorted(detail.items()):
            tag = ("同词典（别的批次有同套词，词典没真跨）" if shared
                   else "★真跨词典（词典在别处根本没有）")
            print("    %-18s %4d 条 → %5.1f%%   %s"
                  % (b, bt, bo * 100.0 / bt if bt else 0.0, tag))
            if not shared:
                true_ok += bo
                true_tot += bt
        print("    合计：%d/%d → %.1f%%（混合口径，看上面明细）"
              % (o, t, o * 100.0 / t if t else 0.0))
        if true_tot:
            print("    ★只统计真跨词典批次：%d/%d → %.1f%%"
                  % (true_ok, true_tot, true_ok * 100.0 / true_tot))
            print("      （这才是「换一套卷子、词典全不认识」的真实水平；"
                  "分类器在这种场景必须让位给开放识别 word()）")
    print()

    print("结论：")
    print("  组内（同一套卷子）%.1f%% vs 开放识别 %.1f%% → 提升 %.2f 倍"
          % (within, ocr_ok * 100.0 / total,
             (within / (ocr_ok * 100.0 / total)) if ocr_ok else 0.0))
    if true_tot:
        print("  真跨词典（换卷子）%.1f%% → 换卷子必须重新攒样本重训"
              % (true_ok * 100.0 / true_tot))
    print()

    # 不变量
    expect(within > ocr_ok * 100.0 / total,
           "组内准确率高于开放识别基线（%.1f%% > %.1f%%）"
           % (within, ocr_ok * 100.0 / total))
    expect(within >= 60.0, "组内绝对准确率 ≥ 60%%（实测 %.1f%%）" % within)
    expect(len({d[1] for d in data}) >= 100,
           "不同页数 ≥ 100（实测 %d，交叉验证才可靠）"
           % len({d[1] for d in data}))
    if true_tot:
        # 真跨词典时词典词根本不在模型里 → 分类器必须主动让位
        expect(true_ok * 100.0 / true_tot < within,
               "真跨词典准确率低于组内（%.1f%% < %.1f%%，符合词典受限前提）"
               % (true_ok * 100.0 / true_tot, within))

    print()
    print("FAILED: %d" % len(FAILS) if FAILS else "ALL PASS")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
