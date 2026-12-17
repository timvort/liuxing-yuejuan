# -*- coding: utf-8 -*-
"""用户裁定：「本身对学生书写就有要求，写的不行判错没问题」

→ 原来的「拒识留白」策略（距离超阈值就留白等老师复核）的前提被解除。
   本实验量化「取消拒识、全部自动判」的**真实代价**，
   重点是：**学生答对却被判错**（漏判）会多出多少。

三条口径对照（同一批 82 格人工标注真值）：
    A. 精确匹配（现有 grade_fill）：识别不出 → 直接判错
    B. 模糊匹配 + 拒识（≤阈值才判，其余留白）
    C. 模糊匹配 + 全判（取消拒识；低置信也判错，但打标记）

背景数据（exp_gt_confusion.py）：
    真值分布：答对 34 / 答错 32 / 空白 16
    模糊匹配阈值≤2：自动判 47 格，准确率 95.7%，漏判 0

用法：venv-TIM-WORK/Scripts/python.exe output/exp_no_reject.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import importlib.util  # noqa: E402

from ocr_engine.fuzzy_match import clean, judge  # noqa: E402

spec = importlib.util.spec_from_file_location(
    "gt", os.path.join(ROOT, "output", "exp_gt_confusion.py"))
gt = importlib.util.module_from_spec(spec)
try:
    spec.loader.exec_module(gt)
except SystemExit:
    pass

KEYDIR = os.path.join(ROOT, "output", "pilot_fill")


def load_samples():
    """把人工标注真值 + 标准答案 + 整卷候选装起来。"""
    import json
    keys, cand = {}, {}
    for b in gt.GT:
        p = os.path.join(KEYDIR, "key_%s.json" % b)
        if os.path.exists(p):
            keys[b] = json.load(open(p, encoding="utf-8"))
            s = set()
            for q, v in keys[b].items():
                for a in (v if isinstance(v, list) else [v]):
                    s.add(clean(a))
            cand[b] = sorted(s)
    rows = gt.load_manifest()
    out = []
    for b, pg, q, rec, ans, okflag in rows:
        if b not in gt.GT or pg not in gt.GT[b] or q not in gt.GT[b][pg]:
            continue
        k = keys[b].get(q)
        acc = [clean(a) for a in (k if isinstance(k, list) else [k])]
        out.append({
            "batch": b, "page": pg, "q": q, "rec": rec,
            "acc": acc, "truth": gt.GT[b][pg][q],
        })
    return out


def truth_class(s):
    """真实类别：correct / wrong / blank。"""
    t = s["truth"]
    if t == "":
        return "blank"
    if clean(t) in s["acc"]:
        return "correct"
    return "wrong"


def matrix(samples, predict):
    """predict(sample) -> 'correct' / 'wrong' / 'blank' / 'review'

    返回统计字典。口径：
        FN = 学生答对，系统判成错（学生吃亏，最严重）
        FP = 学生答错/空白，系统判成对（老师吃亏）
        ACC = 系统判定 == 真实类别
    """
    cm = {"correct": 0, "wrong": 0, "blank": 0, "review": 0}
    fn = fp = ok = decided = 0
    for s in samples:
        pred = predict(s)
        cm[pred] += 1
        if pred == "review":
            continue
        decided += 1
        real = truth_class(s)
        if pred == real:
            ok += 1
        if real == "correct" and pred == "wrong":
            fn += 1
        if real in ("wrong", "blank") and pred == "correct":
            fp += 1
    return {"cm": cm, "fn": fn, "fp": fp, "ok": ok, "decided": decided,
            "total": len(samples),
            "acc": (ok * 100.0 / decided) if decided else 0.0}


def main():
    samples = load_samples()
    if not samples:
        print("SKIP: 没有匹配到人工标注")
        sys.exit(0)

    print("=" * 78)
    print("人工标注真值样本 %d 格" % len(samples))
    print("=" * 78)
    dist = {"correct": 0, "wrong": 0, "blank": 0}
    for s in samples:
        dist[truth_class(s)] += 1
    print("真值分布：答对 %d / 答错 %d / 空白 %d"
          % (dist["correct"], dist["wrong"], dist["blank"]))
    print()

    # ---------------- 口径 A：现有精确匹配 ----------------
    from ocr_engine.engine import normalize_word, match_answers

    def pred_exact(s):
        rn = normalize_word(s["rec"])
        if not rn:
            return "blank"
        return "correct" if match_answers(rn, s["acc"]) else "wrong"

    # ---------------- 口径 B / C：模糊匹配 ----------------
    def make_fuzzy(thr, on_low_conf):
        def _p(s):
            j = judge(s["rec"], s["acc"],
                      paper_candidates=cand_all.get(s["batch"]),
                      threshold=thr, on_low_conf=on_low_conf)
            return j["status"]
        return _p

    cand_all = {}
    for b in gt.GT:
        p = os.path.join(KEYDIR, "key_%s.json" % b)
        if os.path.exists(p):
            import json
            k = json.load(open(p, encoding="utf-8"))
            s = set()
            for q, v in k.items():
                for a in (v if isinstance(v, list) else [v]):
                    s.add(clean(a))
            cand_all[b] = sorted(s)

    print("=" * 78)
    print("口径 A · 现有精确匹配（grade_fill / match_answers）")
    print("=" * 78)
    r = matrix(samples, pred_exact)
    print("    状态分布 %s" % r["cm"])
    print("    全判 %d 格，准确率 %.1f%%" % (r["decided"], r["acc"]))
    print("    学生答对被判成错 = %d   学生答错/空白被判成对 = %d"
          % (r["fn"], r["fp"]))
    print()

    for thr in (1, 2, 3):
        print("=" * 78)
        print("口径 B · 模糊匹配 + 拒识（阈值 ≤%d）" % thr)
        print("=" * 78)
        r = matrix(samples, make_fuzzy(thr, "review"))
        print("    状态分布 %s" % r["cm"])
        print("    自动判 %d 格，准确率 %.1f%%（留白 %d 格不算错）"
              % (r["decided"], r["acc"], r["cm"]["review"]))
        print("    学生答对被判成错 = %d   学生答错/空白被判成对 = %d"
              % (r["fn"], r["fp"]))
        print()

        print("-" * 78)
        print("口径 C · 模糊匹配 + 全判（阈值 ≤%d，取消拒识，低置信判错）" % thr)
        print("-" * 78)
        r2 = matrix(samples, make_fuzzy(thr, "wrong"))
        print("    状态分布 %s" % r2["cm"])
        print("    全判 %d 格，准确率 %.1f%%" % (r2["decided"], r2["acc"]))
        print("    学生答对被判成错 = %d   学生答错/空白被判成对 = %d"
              % (r2["fn"], r2["fp"]))
        # 与口径 A 比：取消拒识是否让漏判变多？
        ra = matrix(samples, pred_exact)
        delta_fn = r2["fn"] - ra["fn"]
        delta_fp = r2["fp"] - ra["fp"]
        print("    vs 口径A：漏判 %+d，误给分 %+d"
              % (delta_fn, delta_fp))
        print()

    # ---------------- 逐格明细：拒识格子里到底有没有答对的 ----------------
    print("=" * 78)
    print("关键明细：原来「留白」的格子，真实情况是什么（阈值 ≤2）")
    print("=" * 78)
    rev = []
    for s in samples:
        j = judge(s["rec"], s["acc"],
                  paper_candidates=cand_all.get(s["batch"]),
                  threshold=2, on_low_conf="review")
        if j["status"] == "review":
            rev.append((s, truth_class(s), j))
    cnt = {"correct": 0, "wrong": 0, "blank": 0}
    for s, t, j in rev:
        cnt[t] += 1
    print("留白 %d 格：其中真·答对 %d、真·答错 %d、真·空白 %d"
          % (len(rev), cnt["correct"], cnt["wrong"], cnt["blank"]))
    print()
    print("→ 取消拒识 = 把这 %d 格全部按「错」处理" % len(rev))
    print("   其中 %d 格学生其实**写对了**（识别没认出来）→ 这就是代价"
          % cnt["correct"])
    print("   %d 格学生本来就写错了（写的不行判错没问题）→ 这不是代价"
          % cnt["wrong"])
    print()
    print("%-6s %-4s %-18s %-14s %-10s %s"
          % ("页", "题", "识别词", "标准答案", "学生实际", "距离"))
    for s, t, j in rev[:40]:
        print("%-6s %-4s %-18s %-14s %-10s d=%d"
              % (s["page"], s["q"], j["text"][:17],
                 ",".join(s["acc"])[:13], (s["truth"] or "(空)")[:9],
                 j["distance"]))


if __name__ == "__main__":
    main()
