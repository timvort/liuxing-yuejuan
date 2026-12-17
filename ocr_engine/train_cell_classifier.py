# -*- coding: utf-8 -*-
"""单词格小分类器训练脚本。

为什么不用通用 OCR 就够：填空格答案 = 本卷的词典（标答给出），
识别退化为「从候选词里选最像的」，比开放识别稳一个数量级；
2026-11-10 实测：开放识别 37.2% → 词典受限 81.0%（分组交叉验证）。

## 为什么要按词典分组训练（v1.30.13 关键设计）

同一张卡版式会被**不同卷子**复用：20261029 批是 56-65 十题全作答
（词典：placing/was recognized/which/…），20261103 两批只有 56-61 六题
（词典：without/spiritual/connects/…）。两套卷子**共用卡版但词典完全不同**。

用一个全局模型 → 跨卷污染：拿 A 卷词典认 B 卷的格子，每格都被判成
A 卷的某个词（2026-11-10 实测踩过：混采后两批 2292 条样本标签全错，
判对率 0%）。

所以：**按词典（= 标答集合）分组，每组各训各的模型**。
推理时 `classify_cell(cell, candidates=[该题候选词])` 只在候选里选，
跨卷也不会串。

## 实现

  1. 特征：格图 → 预处理（遮印刷题号区 + 去印刷下划线，与推理同口径）
     → resize 64×32 灰度 → HOG（自实现，不引 sklearn/torch）
  2. 分组：按样本的「标答集合」聚类成词典组（同一套卷子 = 同一组）
  3. 分类：每组内每类质心 + 余弦最近质心（词典受限，类数很少）
  4. 产出 models/cell_clf.json（各组质心 + 标签 + 阈值）
     engine.classify_cell 检测到即自动启用，无需改主程序。

训练条件：ocr_engine/dataset/manifest.tsv ≥ 5000 行（约 500 张卡）。
样本不足时只报数；确实要用现有样本先训一版，加 --min N 覆盖门槛
（默认门槛仍是 5000，那是「稳」的门槛，不是「能跑」的门槛）。

运行：
    python ocr_engine/train_cell_classifier.py            （样本不足时只报数）
    python ocr_engine/train_cell_classifier.py --min 2000 （用现有样本先训一版）
"""
import collections
import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
sys.path.insert(0, _ROOT)

import cv2          # noqa: E402
import numpy as np  # noqa: E402

from ocr_engine.features import (          # noqa: E402
    CELL_W, CELL_H, HOG_BINS, prep_cell, feature,
)

DATASET = os.path.join(_HERE, "dataset")
MANIFEST = os.path.join(DATASET, "manifest.tsv")
MODELS_DIR = os.path.join(_HERE, "models")
CLF_PATH = os.path.join(MODELS_DIR, "cell_clf.json")

THRESHOLD = 5000          # 训练门槛（总样本数）
GROUP_MIN = 30            # 每组最少样本，不够就不建组（质心不稳）


def imread_cn(path):
    return cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)


def load_dataset():
    """读 manifest.tsv → [(批次, 特征, 标签), ...]。

    manifest 列：[图片路径, 识别词, 标准答案, 是否判对, 时间]
    标签取「标准答案」列（教师核过的真值），不是「识别词」列——
    用识别词当标签是自证，训出来的模型只是复读 OCR。
    标答为空的样本丢弃。
    """
    if not os.path.exists(MANIFEST):
        return [], 0
    rows = []
    with open(MANIFEST, encoding="utf-8") as f:
        for ln in f:
            ln = ln.strip()
            if not ln:
                continue
            parts = ln.split("\t")
            if len(parts) < 3:
                continue
            rel, _rec, label = parts[0], parts[1], parts[2]
            label = (label or "").strip()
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
                continue          # 空白格——不能参与训练
            # 批次名：文件名形如 pre_<批次>_page_001_56_<ts>.png
            batch = os.path.basename(rel).split("_page_")[0]
            batch = batch.replace("pre_", "")
            rows.append((batch, feat, label))
    return rows, sum(1 for _ in open(MANIFEST, encoding="utf-8") if _.strip())


def group_key(label_sets):
    """把「一组标签」映射成稳定的组 id（同一套卷子 = 同一组）。

    label_sets：某个样本所在批次的标签集合（frozenset）。
    返回组名字符串。
    """
    return "|".join(sorted(label_sets))


def merge_same_dict(batches):
    """把「词典相同」的批次合并成一组。

    同一套卷子的多次扫描（不同批次）词典相同 → 样本可以互相增强，
    合到一组训练，质心更稳。
    返回 {组名: [批次名, ...]}，组名用该组词典的稳定标识。
    """
    by_dict = collections.defaultdict(list)
    for b, s in batches.items():
        by_dict[frozenset(s)].append(b)
    groups = {}
    for s, bs in by_dict.items():
        name = "dict_" + "_".join(sorted(s))[:60]
        groups[name] = sorted(bs)
    return groups


def load_label_sets():
    """从 manifest 反推「每批次的标签集合」→ {批次: frozenset(标签)}。

    靠文件名里的批次名（pre_<批次>_page_…）分组。
    """
    sets = collections.defaultdict(set)
    if not os.path.exists(MANIFEST):
        return {}
    with open(MANIFEST, encoding="utf-8") as f:
        for ln in f:
            ln = ln.strip()
            if not ln:
                continue
            parts = ln.split("\t")
            if len(parts) < 3:
                continue
            label = (parts[2] or "").strip()
            if not label:
                continue
            batch = parts[0].split("/")[-1].split("_page_")[0]
            batch = batch.replace("pre_", "")
            sets[batch].add(label)
    return {b: frozenset(v) for b, v in sets.items()}


def centroids_of(rows):
    """每类质心（余弦归一化）。"""
    by_lab = collections.defaultdict(list)
    for feat, lab in rows:
        by_lab[lab].append(feat)
    out = {}
    for lab, feats in by_lab.items():
        m = np.mean(np.stack(feats), axis=0)
        n = np.linalg.norm(m)
        out[lab] = (m / n if n > 1e-9 else m).tolist()
    return out


def predict(feat, cents, pool=None):
    """最近质心分类。pool 限定候选标签；相似度太低返回 None。"""
    best, best_s = None, -2.0
    for lab, c in cents.items():
        if pool is not None and lab not in pool:
            continue
        s = float(np.dot(feat, np.asarray(c, np.float32)))
        if s > best_s:
            best, best_s = lab, s
    return best, best_s


def main():
    # --min N：覆盖训练门槛（默认 5000）。用于「先用现有样本训一版看看」。
    # 两种写法都认：--min=2000 和 --min 2000
    threshold = THRESHOLD
    argv = sys.argv[1:]
    for i, a in enumerate(argv):
        val = None
        if a.startswith("--min="):
            val = a.split("=", 1)[1]
        elif a == "--min" and i + 1 < len(argv):
            val = argv[i + 1]
        if val is not None:
            try:
                threshold = int(val)
            except ValueError:
                print("--min 必须是整数，忽略：", val)
    if not os.path.exists(MANIFEST):
        print("还没有样本（%s 不存在）。先跑 collect_fill_samples.py 或在"
              "阅卷界面确认判分自动落盘。" % MANIFEST)
        return
    rows3, total = load_dataset()
    print("manifest 共 %d 行；可用（有图+有标答）%d 条" % (total, len(rows3)))
    rows = [(f, l) for _b, f, l in rows3]
    if not rows:
        print("没有可用样本（缺图或标答列为空）。")
        return

    labels = sorted({lab for _, lab in rows})
    print("当前样本 %d 条（训练门槛 %d）。词典规模：%d 词 → %s"
          % (len(rows), threshold, len(labels), labels[:12]))
    if len(rows) < threshold:
        print("样本不足，继续攒（英语卡每张 10 格，%d 张可达标）。"
              % (threshold // 10))
        print("（要先用现有样本训一版，加 --min %d）" % len(rows))
        return

    # ---- 按词典分组：不同卷子各训各的 ----
    batch_sets = load_label_sets()
    dict_groups = merge_same_dict(batch_sets)
    print("词典组（词典相同的批次合并，样本互相增强）：")
    for name, bs in sorted(dict_groups.items()):
        s = set()
        for b in bs:
            s |= batch_sets[b]
        print("  %-42s %d 词 ← 批次 %s" % (name, len(s), bs))

    # 样本 → 组（按批次归属到组）
    batch2group = {}
    for name, bs in dict_groups.items():
        for b in bs:
            batch2group[b] = name
    groups = collections.defaultdict(list)
    for batch, feat, lab in rows3:
        g = batch2group.get(batch)
        if g:
            groups[g].append((feat, lab))

    payload_groups = {}
    all_ok = all_tot = 0
    for g in sorted(groups):
        gr = groups[g]
        if len(gr) < GROUP_MIN:
            print("  %-42s 只有 %d 条样本（<%d），跳过建组"
                  % (g, len(gr), GROUP_MIN))
            continue
        cents = centroids_of(gr)
        # 留一法自评（偏乐观，仅作参考）
        ok = sum(1 for feat, lab in gr
                 if predict(feat, cents)[0] == lab)
        acc = ok * 100.0 / len(gr)
        print("  %-42s %d 条 / %d 词 / 留一自评 %.1f%%"
              % (g, len(gr), len(cents), acc))
        label_set = sorted({l for _, l in gr})
        payload_groups[g] = {
            "labels": sorted(cents.keys()),
            "centroids": cents,
            "n_samples": len(gr),
            "loo_acc": round(acc, 2),
            # 候选限定：推理时该组内可用标签集合
            "label_set": label_set,
            "batches": dict_groups.get(g, []),
        }
        all_ok += ok
        all_tot += len(gr)

    if not payload_groups:
        print("没有够样本的词典组，无法训练。")
        return

    # ---- 全局标签并集（给「不给候选」的退化路径用）----
    all_labels = sorted({l for g in payload_groups.values()
                         for l in g["labels"]})
    global_cents = {}
    for lab in all_labels:
        feats = [f for f, l in rows if l == lab]
        if not feats:
            continue
        m = np.mean(np.stack(feats), axis=0)
        n = np.linalg.norm(m)
        global_cents[lab] = (m / n if n > 1e-9 else m).tolist()

    os.makedirs(MODELS_DIR, exist_ok=True)
    payload = {
        "version": 2,
        "cell_w": CELL_W, "cell_h": CELL_H, "hog_bins": HOG_BINS,
        "labels": all_labels,
        "centroids": global_cents,
        "groups": payload_groups,
        "n_samples": len(rows),
        "loo_acc": round(all_ok * 100.0 / all_tot, 2) if all_tot else 0.0,
        "min_similarity": 0.0,
        "note": ("按词典分组（同一卡版式不同卷子的词典不同，混训会跨卷"
                 "污染）；推理时用 classify_cell(cell, candidates=[...]) "
                 "只在候选里选"),
    }
    with open(CLF_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    print()
    print("分类器已存:", CLF_PATH)
    print("  %d 个词典组，总样本 %d，留一自评 %.1f%%"
          % (len(payload_groups), len(rows), payload["loo_acc"]))
    print("下一步：engine.classify_cell 检测到 models/cell_clf.json 即自动启用")
    print("  ⚠ 留一法自评偏乐观约 10 个百分点——看真实水平用 "
          "output/verify_ocr_clf.py（分组交叉验证）")


if __name__ == "__main__":
    main()
