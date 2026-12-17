# -*- coding: utf-8 -*-
"""本地 OCR 识别准确率实测 + 「训练能不能提高」的量化拆解。

回答两个问题：
  Q1: 现在本地 OCR 的识别准确率到底多少？（分层：字符级 / 词级 / 判分级）
  Q2: 训练能把准确率提到多高？（算 oracle 上界 + 混淆构成 + 训练样本现状）

数据源：
  - 人工标注真值：**唯一来源** output/exp_gt_confusion.py 的 GT_102753
    （直接 import 复用，不抄第二份 —— 抄两份必然漂移）
  - 开放识别结果：ocr_engine/dataset/manifest.tsv 第 2 列
  - 标准答案：output/pilot_fill/key_*.json

口径说明（重要）：
  manifest 第 2 列是「OCR 把学生写的字读成了什么」，第 3 列是「标准答案」，
  两者不等**不等于**学生写错了 —— 可能是 OCR 读错，也可能学生真写错。
  所以「识别准确率」必须用人工真值当基准。

⚠ 判定「学生答对没有」必须**完全相等**：
  学生写 'take'、标准答案 'should take' → 学生**没答对**（漏了 should）。
  用子串包含判断会把这种「答错」误算成「答对」，凭空造出假漏判。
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

MANIFEST = os.path.join(ROOT, "ocr_engine", "dataset", "manifest.tsv")
KEYDIR = os.path.join(ROOT, "output", "pilot_fill")

# ============================================================ 人工真值
try:
    from exp_gt_confusion import GT_102753 as _GT_SRC
except Exception:                                    # pragma: no cover
    _GT_SRC = None

BATCH_GT = {"20261103_102753": _GT_SRC or {}}


# ============================================================ 工具
def norm(s):
    s = (s or "").strip().lower()
    keep = [c for c in s if c.isalpha() or c.isspace()]
    return " ".join("".join(keep).split())


def is_correct(truth, ans):
    """学生写的 == 标准答案？必须**完全相等**，不能用子串包含。

    ⚠ 口径必须与判分链路一致：用 fuzzy_match.clean（去题号前缀、去所有
    非字母、去空格、转小写），**不能**自己另写一套归一化。
      - 用子串包含：学生写 'take'、答案 'should take' → 误判成「答对」
        （凭空造出假漏判）。
      - 留空格：'has been' vs 'hasbeen' → 8 格真·答对被误判成答错。
    """
    from ocr_engine.fuzzy_match import clean as _clean
    t = _clean(truth)
    a = _clean(ans)
    if not t:
        return False
    return t == a


def lev(a, b):
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1,
                           prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def align_ops(a, b):
    """对齐 a(识别) 与 b(真值) → (正确字符数, 混淆对列表, 漏字, 多字)"""
    n, m = len(a), len(b)
    dp = [[0] * (m + 1) for _ in range(n + 1)]
    bt = [[""] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        bt[i][0] = "del"
    for j in range(1, m + 1):
        bt[0][j] = "ins"
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            cost = dp[i - 1][j - 1] + (a[i - 1] != b[j - 1])
            op = "sub"
            if dp[i - 1][j] + 1 < cost:
                cost, op = dp[i - 1][j] + 1, "del"
            if dp[i][j - 1] + 1 < cost:
                cost, op = dp[i][j - 1] + 1, "ins"
            dp[i][j] = cost
            bt[i][j] = op
    i, j = n, m
    ok = 0
    conf = []
    dele = ins = 0
    while i > 0 or j > 0:
        op = bt[i][j] if (i > 0 and j > 0) else ("del" if i > 0 else "ins")
        if op == "sub":
            if a[i - 1] == b[j - 1]:
                ok += 1
            else:
                conf.append((b[j - 1], a[i - 1]))   # (真值字符, 识别成)
            i -= 1
            j -= 1
        elif op == "del":
            dele += 1
            i -= 1
        else:
            ins += 1
            j -= 1
    return ok, conf, dele, ins


def load_keys():
    keys = {}
    for b in BATCH_GT:
        p = os.path.join(KEYDIR, "key_%s.json" % b)
        if not os.path.exists(p):
            continue
        d = json.load(io.open(p, encoding="utf-8"))
        keys[b] = d.get("answers", d)
    return keys


def load_manifest():
    """返回 {(batch, page, q): (rec, ans)}"""
    out = {}
    with io.open(MANIFEST, encoding="utf-8") as f:
        for ln in f:
            p = ln.rstrip("\n").split("\t")
            if len(p) < 3:
                continue
            m = re.search(r"pre_(.+?)_page_(\d+)_(\d+)_", p[0])
            if not m:
                continue
            out[(m.group(1), m.group(2), m.group(3))] = (p[1].strip(),
                                                        p[2].strip())
    return out


def main():
    keys = load_keys()
    man = load_manifest()

    print("=" * 74)
    print("本地 OCR 识别准确率实测（基准：人工标注真值）")
    print("=" * 74)

    samples = []
    for batch, gt in BATCH_GT.items():
        for page, qs in gt.items():
            for q, truth in qs.items():
                rec, ans = man.get((batch, page, q), ("", ""))
                if not ans:
                    ans = str((keys.get(batch) or {}).get(q, ""))
                samples.append((batch, page, q, rec, ans, truth))

    n = len(samples)
    print("\n有真值样本：%d 格" % n)

    dist = collections.Counter()
    for b, pg, q, rec, ans, truth in samples:
        if not norm(truth):
            dist["空白"] += 1
        elif is_correct(truth, ans):
            dist["答对"] += 1
        else:
            dist["答错"] += 1
    print("真值分布：答对 %d / 答错 %d / 空白 %d"
          % (dist["答对"], dist["答错"], dist["空白"]))

    # ================= 分层 1：字符级识别准确率
    print("\n" + "-" * 74)
    print("【分层1】字符级识别准确率（OCR 读出的字 vs 学生真写的字）")
    print("-" * 74)

    tot_chars = tot_ok = 0
    conf_counter = collections.Counter()
    word_exact = word_near = n_words = 0

    for b, pg, q, rec, ans, truth in samples:
        r = norm(rec)
        t = norm(truth)
        if not t:
            continue
        ok, conf, dele, ins = align_ops(r, t)
        tot_ok += ok
        tot_chars += len(t)
        n_words += 1
        for c in conf:
            conf_counter[(c[0], c[1])] += 1
        if r == t:
            word_exact += 1
        elif lev(r, t) <= 2:
            word_near += 1

    print("非空白真值：%d 格 / %d 个字符" % (n_words, tot_chars))
    print("字符级准确率：%.1f%%  （%d / %d）"
          % (tot_ok * 100.0 / tot_chars, tot_ok, tot_chars))
    print("词级完全一致：%d / %d = %.1f%%"
          % (word_exact, n_words, word_exact * 100.0 / n_words))
    print("词级差 ≤2 字符：%d / %d = %.1f%%"
          % (word_near, n_words, word_near * 100.0 / n_words))

    print("\n字符混淆 Top 20（真值字符 → 被识别成）：")
    for (a, b), c in conf_counter.most_common(20):
        print("    %s → %s   ×%d" % (a, b, c))
    print("总混淆字符数：%d" % sum(conf_counter.values()))

    # ================= 分层 2：判分口径准确率（模糊匹配）
    print("\n" + "-" * 74)
    print("【分层2】判分口径准确率（模糊匹配 + 候选词典，阈值扫描）")
    print("-" * 74)

    from ocr_engine.fuzzy_match import judge

    def paper_cands(batch):
        cand = []
        for q, a in (keys.get(batch) or {}).items():
            for w in str(a).replace(";", " ").replace(",", " ").split():
                if w and w not in cand:
                    cand.append(w)
        return cand

    print("%-8s %8s %8s %8s %8s %8s"
          % ("阈值", "自动判", "覆盖率", "判对", "判错", "准确率"))
    for thr in (0, 1, 2, 3):
        dec = ok = fn = fp = 0
        for b, pg, q, rec, ans, truth in samples:
            acc = [norm(ans)] if norm(ans) else []
            res = judge(rec, acc, paper_candidates=paper_cands(b),
                        threshold=thr, on_low_conf="wrong")
            st = res["status"]
            if st == "blank":
                continue
            dec += 1
            real_correct = is_correct(truth, ans)
            if (st == "correct") == real_correct:
                ok += 1
            if real_correct and st == "wrong":
                fn += 1
            if (not real_correct) and st == "correct":
                fp += 1
        cov = dec * 100.0 / n
        acc = ok * 100.0 / dec if dec else 0
        print("%-9s %6d %8.1f%% %8d %8d %8.1f%%"
              % ("≤%d" % thr, dec, cov, ok, dec - ok, acc))
        print("          答对被判错 %d / 答错被判对 %d" % (fn, fp))

    # ================= 分层 3：Oracle 上界
    print("\n" + "-" * 74)
    print("【分层3】Oracle 上界：假如 OCR 认字 100% 准，判分能到多少？")
    print("-" * 74)
    dec = ok = 0
    for b, pg, q, rec, ans, truth in samples:
        t = norm(truth)
        if not t:
            continue
        acc = [norm(ans)] if norm(ans) else []
        # oracle：识别完美 → 读出来的就是学生写的
        res = judge(t, acc, paper_candidates=paper_cands(b),
                    threshold=2, on_low_conf="wrong")
        if res["status"] == "blank":
            continue
        dec += 1
        real_correct = is_correct(truth, ans)
        judged_correct = (res["status"] == "correct")
        if judged_correct == real_correct:
            ok += 1
    print("识别完美 + 同一套判分口径：准确率 %.1f%%（%d / %d 非空白格）"
          % (ok * 100.0 / dec, ok, dec))
    print("→ 这就是「把识别率练到满分」的收益上界")

    # ================= 分层 3b：题号混入
    print("\n" + "-" * 74)
    print("【分层3b】★ 裁剪问题：格子里的印刷题号被一起读进来了")
    print("-" * 74)
    num_lead = 0
    tot_rec = 0
    for b, pg, q, rec, ans, truth in samples:
        if not rec:
            continue
        tot_rec += 1
        if re.match(r"^\s*\d{1,3}\s", rec):
            num_lead += 1
    print("  真值样本里，识别结果开头带印刷题号：%d / %d" % (num_lead, tot_rec))

    def strip_qnum(s):
        return re.sub(r"^\s*\d{1,3}\s*", "", (s or "")).strip()

    for label, fn in (("现状（判分侧已剥题号）", lambda s: s),
                      ("（手动再剥一次）", strip_qnum)):
        tot_chars = tot_ok = 0
        wex = nw = 0
        for b, pg, q, rec, ans, truth in samples:
            r = norm(fn(rec))
            t = norm(truth)
            if not t:
                continue
            okc, conf, dele, ins = align_ops(r, t)
            tot_ok += okc
            tot_chars += len(t)
            nw += 1
            if r == t:
                wex += 1
        print("  %-22s 字符级 %.1f%%   词级完全一致 %.1f%% (%d/%d)"
              % (label, tot_ok * 100.0 / max(tot_chars, 1),
                 wex * 100.0 / max(nw, 1), wex, nw))

    # ================= 分层 4：训练可行性拆解
    print("\n" + "-" * 74)
    print("【分层4】训练能不能提高？——拆解错误的成因")
    print("-" * 74)

    ocr_fault = student_fault = 0
    for b, pg, q, rec, ans, truth in samples:
        r = norm(rec)
        t = norm(truth)
        if not t:
            continue
        ok, conf, dele, ins = align_ops(r, t)
        if ok == len(t):
            continue
        if is_correct(truth, ans):
            ocr_fault += 1
        else:
            student_fault += 1
    print("非空白格中「识别没读全对」的：")
    print("    学生本来就写对（OCR 的锅，可靠训练改善）：%d 格" % ocr_fault)
    print("    学生本来就写错（学生的锅，训练无用）：%d 格" % student_fault)
    if (ocr_fault + student_fault):
        print("    靠提升识别能改善的上限：%d 格（%.1f%%）"
              % (ocr_fault, ocr_fault * 100.0 / (ocr_fault + student_fault)))

    print("\n训练样本现状（ocr_engine/dataset/manifest.tsv）：")
    print("    总样本：%d 条" % len(man))
    batches = collections.Counter(k[0] for k in man)
    for b, c in batches.most_common():
        print("      批次 %s：%d 条" % (b, c))
    words = collections.Counter()
    for k, (rec, ans) in man.items():
        words[ans] += 1
    print("    覆盖的不同标准答案：%d 个" % len(words))
    print("    每个词的样本量：%s"
          % ", ".join("%s=%d" % (w, c) for w, c in words.most_common(12)))

    print("\n" + "=" * 74)


if __name__ == "__main__":
    main()
