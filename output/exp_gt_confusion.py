# -*- coding: utf-8 -*-
"""人工标注真值 → 算混淆矩阵。

为什么必须人工标注：
  manifest 里的第 4 列「判对」是**开放识别 vs 标准答案**的匹配结果，
  不是「学生答对没有」。用它当真值会把「识别错了」也算成「学生答错」，
  测出来的是识别器的准确率，不是判分系统的准确率。

  要判断「系统判的对不对」，必须知道**学生实际写了什么**。
  下面这份标注是我逐页看原图（output/_fuzzy_check/band_*.png）读出来的。

标注格式：GT[batch][page] = {题号: 学生实际写的词}
  '' 表示该格**完全空白**（没作答）
  None 表示该格**涂改**过、写了又划掉、最终状态不明（这类不参与统计）
"""
import os
import re
import sys
import collections

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

MANIFEST = os.path.join(ROOT, "ocr_engine", "dataset", "manifest.tsv")
KEYDIR = os.path.join(ROOT, "output", "pilot_fill")

# ============================================================ 人工真值
# 批次 20261103_102753（标答：56=without 57=spiritual 58=connects
#                       59=has been 60=caused 61=should take）
GT_102753 = {
    # 页 014：整页空白
    "014": {"56": "", "57": "", "58": "", "59": "", "60": "", "61": ""},
    # 页 040：56 写了被涂掉的圈+for；57 spiritual；58 空；59 Causing；60 空；61 空
    "040": {"56": "for", "57": "spiritual", "58": "", "59": "causing",
            "60": "", "61": ""},
    # 页 079：56 by；57 spiritual；58 connected；59 was+涂改causing；60 to take；61-65空
    "079": {"56": "by", "57": "spiritual", "58": "connected",
            "59": "causing", "60": "to take", "61": ""},
    # 页 118：56 in；57 spiritual✓；58 connects✓；59 has been✓；60 caused✓；61 taking
    "118": {"56": "in", "57": "spiritual", "58": "connects",
            "59": "has been", "60": "caused", "61": "taking"},
    # 页 157：56 and without(涂改and)→without✓；57 spiritual✓；58 connects✓；
    #         59 has been✓；60 caused✓；61 take
    "157": {"56": "without", "57": "spiritual", "58": "connects",
            "59": "has been", "60": "caused", "61": "take"},
    # 页 164：56 to；57 spiting(涂改)；58 涂改；59 has been✓；60 has beaused；
    #         61 took
    "164": {"56": "to", "57": "spiriting", "58": "", "59": "has been",
            "60": "has been", "61": "took"},
    # 页 196：整页空白
    "196": {"56": "", "57": "", "58": "", "59": "", "60": "", "61": ""},
    # 页 229：56 on al；57 涂改(spiting)；58 is connected；59 was comple(涂改)；
    #         60 have taken；61-65空
    "229": {"56": "on al", "57": "spiriting", "58": "is connected",
            "59": "was completed", "60": "have taken", "61": ""},
    # 页 002：56 without✓；57 spiritual✓；58 connects✓；59 has been✓；
    #         60 caused✓；61 have taken
    "002": {"56": "without", "57": "spiritual", "58": "connects",
            "59": "has been", "60": "caused", "61": "have taken"},
    # 页 030：56 to；57 spiritual✓；58 connects✓；59 has been✓；
    #         60 causing；61 take
    "030": {"56": "to", "57": "spiritual", "58": "connects",
            "59": "has been", "60": "causing", "61": "take"},
    # 页 088：56 Or；57 Spiritual✓；58 connects✓；59 has been✓；
    #         60 caused✓；61 take
    "088": {"56": "or", "57": "spiritual", "58": "connects",
            "59": "has been", "60": "caused", "61": "take"},
    # 页 116：56 without✓；57 spiritual✓；58 connects✓；59 has been✓；
    #         60 Caused✓；61 took
    "116": {"56": "without", "57": "spiritual", "58": "connects",
            "59": "has been", "60": "caused", "61": "took"},
    # 页 145：56 without✓；57 spiritual✓；58 connects✓；59 has been✓；
    #         60 caused✓；61 take
    "145": {"56": "without", "57": "spiritual", "58": "connects",
            "59": "has been", "60": "caused", "61": "take"},
    # 页 175：56 and；57 be spirited；58 Connecting；59 was；60 causing；61 take
    "175": {"56": "and", "57": "be spirited", "58": "connecting",
            "59": "was", "60": "causing", "61": "take"},
}

# 批次 20261029_102756 —— 抽几页看
# （该批次未逐页目视，标注留空）

GT = {"20261103_102753": GT_102753}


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
    s = s or ""
    s = re.sub(r"^\s*\d{1,3}\s*[\.\)\:\-]?\s*", "", s)
    s = re.sub(r"[^A-Za-z]", "", s)
    return s.lower()


def norm(s):
    return re.sub(r"\s+", "", (s or "").strip().lower())


def load_manifest():
    rows = []
    with open(MANIFEST, encoding="utf-8") as f:
        for ln in f:
            if not ln.strip():
                continue
            p = ln.rstrip("\n").split("\t")
            if len(p) < 4:
                continue
            m = re.search(r"pre_(.+?)_page_(\d+)_(\d+)_", p[0])
            if not m:
                continue
            rows.append((m.group(1), m.group(2), m.group(3),
                         p[1], p[2], p[3]))
    return rows


def main():
    rows = load_manifest()
    # 标答
    keys = {}
    for b in GT:
        p = os.path.join(KEYDIR, "key_%s.json" % b)
        if os.path.exists(p):
            import json
            keys[b] = json.load(open(p, encoding="utf-8"))
    if not keys:
        print("SKIP: 找不到标答文件")
        sys.exit(0)

    cand = {}
    for b, k in keys.items():
        s = set()
        for q, v in k.items():
            for a in (v if isinstance(v, list) else [v]):
                s.add(norm(a))
        cand[b] = s

    # 组装有真值的样本
    samples = []
    for b, pg, q, rec, ans, okflag in rows:
        if b not in GT:
            continue
        if pg not in GT[b]:
            continue
        if q not in GT[b][pg]:
            continue
        truth = GT[b][pg][q]
        samples.append((b, pg, q, rec, ans, truth))
    if not samples:
        print("SKIP: 没有匹配到人工标注")
        sys.exit(0)

    print("人工标注样本 %d 格（来自 %d 页）" % (len(samples), len(set(
        (b, pg) for b, pg, _, _, _, _ in samples))))
    print()

    # 统计：真值答案正确 / 空白 / 答错
    n_blank = n_correct = n_wrong = 0
    for b, pg, q, rec, ans, truth in samples:
        key = keys[b].get(q)
        acc = [norm(a) for a in (key if isinstance(key, list) else [key])]
        if truth == "":
            n_blank += 1
        elif norm(truth) in acc:
            n_correct += 1
        else:
            n_wrong += 1
    print("真值分布：答对 %d / 答错 %d / 空白 %d"
          % (n_correct, n_wrong, n_blank))
    print()

    # ---------------- 系统判定 vs 真值
    print("=" * 74)
    print("混淆矩阵：系统判「对」 vs 学生实际答对")
    print("=" * 74)
    for thr in (0, 1, 2, 3):
        tp = fp = tn = fn = 0
        unreviewed = 0
        for b, pg, q, rec, ans, truth in samples:
            r = clean_rec(rec)
            key = keys[b].get(q)
            acc = [norm(a) for a in (key if isinstance(key, list) else [key])]
            # 空白：识别词清洗后为空 → 判「未作答」
            if r == "":
                pred_blank = True
            else:
                d = min(levenshtein(r, a) for a in acc) if acc else 99
                if d > thr:
                    unreviewed += 1
                    continue          # 拒识，交给老师复核，不计入混淆矩阵
                pred_blank = False
            real_blank = (truth == "")
            real_correct = (truth != "" and norm(truth) in acc)
            if pred_blank:
                if real_blank:
                    tn += 1
                elif real_correct:
                    fn += 1     # 学生答对了，系统说空白
                else:
                    tn += 1
            else:
                if real_correct:
                    tp += 1
                elif real_blank:
                    fp += 1     # 学生没答，系统判对
                else:
                    fp += 1     # 学生答错，系统判对（最严重）
        decided = tp + fp + tn + fn
        print("阈值 ≤%d：自动判 %d 格，留复核 %d 格" % (thr, decided, unreviewed))
        if decided:
            prec = tp / max(tp + fp, 1)
            rec_ = tp / max(tp + fn, 1)
            print("    判对 %d / 判错 %d（把学生答错的判成对 = %d，"
                  "把答对的判成错 = %d）"
                  % (tp, fp, fp, fn))
            print("    精确率 %.1f%%   召回率 %.1f%%   "
                  "准确率 %.1f%%"
                  % (prec * 100, rec_ * 100,
                     (tp + tn) * 100.0 / decided))
        print()

    # ---------------- 逐格明细
    print("=" * 74)
    print("逐格明细（阈值 ≤2）")
    print("=" * 74)
    print("%-6s %-5s %-16s %-14s %-10s %s"
          % ("页", "题", "识别词", "标准答案", "学生实际", "系统判"))
    for b, pg, q, rec, ans, truth in samples:
        r = clean_rec(rec)
        key = keys[b].get(q)
        acc = [norm(a) for a in (key if isinstance(key, list) else [key])]
        if r == "":
            d = None
        else:
            d = min(levenshtein(r, a) for a in acc) if acc else 99
        if d is not None and d > 2:
            verdict = "留复核(d=%d)" % d
        elif r == "":
            verdict = "空白"
        else:
            verdict = "对"
        print("%-6s %-5s %-16s %-14s %-10s %s"
              % (pg, q, r[:15], ",".join(acc)[:13], truth[:9] or "(空)", verdict))

    # ---------------- 新判分器（模糊匹配）的真实表现
    print()
    print("=" * 74)
    print("新判分器 fuzzy_match.judge 的真实表现（整卷候选 + 阈值 2）")
    print("=" * 74)
    from ocr_engine.fuzzy_match import judge
    paper = {b: sorted(cand[b]) for b in cand}
    for thr in (1, 2, 3):
        cm = {"correct": 0, "wrong": 0, "blank": 0, "review": 0}
        ok = 0
        tot = 0
        fp = fn = 0
        for b, pg, q, rec, ans, truth in samples:
            key = keys[b].get(q)
            acc = [norm(a) for a in (key if isinstance(key, list) else [key])]
            j = judge(rec, acc, paper_candidates=paper[b], threshold=thr)
            cm[j["status"]] += 1
            if j["status"] == "review":
                continue
            tot += 1
            real_correct = (truth != "" and norm(truth) in acc)
            real_blank = (truth == "")
            if j["status"] == "correct":
                if real_correct:
                    ok += 1
                else:
                    fp += 1          # 学生答错/空白，系统判对
            elif j["status"] == "blank":
                if real_blank:
                    ok += 1
                else:
                    fn += 1          # 学生答了，系统判空白
            else:                   # wrong
                if not real_correct and not real_blank:
                    ok += 1
                else:
                    fn += 1
        print("阈值 ≤%d：%s" % (thr, cm))
        print("    自动判 %d 格，正确 %d，判错 %d（把答错/空白判成对 %d，"
              "把答对判成错 %d）"
              % (tot, ok, tot - ok, fp, fn))
        if tot:
            print("    准确率 %.1f%%" % (ok * 100.0 / tot))
    print()
    print("对照：精确匹配口径（现有 grade_fill）在同一批真值上的表现")
    from ocr_engine.engine import normalize_word, match_answers
    ok2 = tot2 = fp2 = fn2 = 0
    for b, pg, q, rec, ans, truth in samples:
        key = keys[b].get(q)
        acc = [norm(a) for a in (key if isinstance(key, list) else [key])]
        rn = normalize_word(rec)
        pred_ok = match_answers(rn, acc)
        real_correct = (truth != "" and norm(truth) in acc)
        real_blank = (truth == "")
        if rn == "" and real_blank:
            ok2 += 1
            tot2 += 1
            continue
        if rn == "":
            fn2 += 1
            tot2 += 1
            continue
        tot2 += 1
        if pred_ok == real_correct:
            ok2 += 1
        else:
            fp2 += 1
    print("    自动判 %d 格，正确 %d，准确率 %.1f%%"
          % (tot2, ok2, ok2 * 100.0 / max(tot2, 1)))
    print("    （精确匹配把所有非精确的都判成错，不分「错」和「不敢判」——")
    print("      学生答对的漏判全算它的错）")


if __name__ == "__main__":
    main()
