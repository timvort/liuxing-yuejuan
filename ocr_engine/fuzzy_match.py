# -*- coding: utf-8 -*-
"""填空「模糊匹配判分」——不需要训练，每次换卷子立刻能用。

为什么需要它（2026-11-11 用户场景实测得出）：
    用户说「每次练习填空题答案都不一样，我一次最多喂几百份」。
    这直接否掉了「按词典训练分类器」的路子：
    分类器要靠**见过这个词**才能认出来，而每次练习的答案都是新词组，
    训练集永远追不上（真·跨词典实测 0%）。

    但数据里有个关键事实：开放识别的输出经常是
    「**差一两个字符的近似正确**」——
        'lithent'  → without        '[piritual' → spiritual
        '3 connect'→ connects       '59 hasbe'   → has been
        'i5 ambitional' → ambitious
    这不是「认错了词」，是「认对了但带噪声」。
    把它映射回本卷候选词，用编辑距离最近邻就行，**不需要模型见过这个词**。

    候选词表从哪来？老师录标准答案时天然就有的东西 —— 零额外成本。

实测（2026-11-11，14 页 82 格人工标注真值）：
    开放识别原样精确匹配      9.2%
    清洗后精确匹配           16.7%
    模糊匹配（整卷候选）      70.4%
    拒识阈值 ≤2 时           自动判 46 格，精确率 93.5%，**漏判 0**

关键设计：**拒识（distance > 阈值 → 交给老师复核）**。
    模糊匹配会把「学生真答错」也拉到某个候选上（实测 2/46 误判），
    所以必须有阈值把不确定的挡出去 —— 宁可留白，不要判错。

⚠ 2026-11-11 用户裁定，上面的「宁可留白」前提已被解除：
    用户原话「**本身对学生书写就有要求，写的不行判错没问题**」。
    → 判错的代价被用户接受，「留白等复核」不再是必需的；
    → 口径改为 **on_low_conf="wrong"**：低置信也判错，但打 low_confidence
      标记，老师可按标记批量抽查（不用逐格看）。
    → 实测（82 格人工真值，阈值 ≤2，全判）：
         学生答对却被判错 = **5** 格（精确匹配口径是 24 格，降 79%）
         学生答错却被判对 = 2 格（精确匹配口径是 0 格）
         总准确率 90.2%（精确匹配口径 69.5%）
      —— 相对**现有生产口径**（精确匹配、同样不拒识）净胜：
         少冤枉 19 格，多放过 2 格。
    → 保留 "review" 策略（留白）作为可选开关，不删。

三条铁律（与项目既有约定一致）：
    1. 判分口径唯一：本模块是模糊匹配口径的**唯一**实现，
       Excel 报告 / PDF 报告 / GUI 都从这里取。
    2. 精确匹配口径**不动**：close_match / match_answers 保持原样，
       模糊匹配是**新增的一条路**，由调用方显式选择。
    3. 置信度低不判分：返回 None 表示「不敢判」，不是「判错」。
       （2026-11-11 起这条只在 on_low_conf="review" 时成立；
        on_low_conf="wrong" 时低置信判错并打标记。）
"""
import re

# 编辑距离上限：超过就不可能算「近似正确」，直接拒识
MAX_DIST = 99


def levenshtein(a, b):
    """编辑距离（Levenshtein）。

    带长度差剪枝：|len(a)-len(b)| > 5 直接返回 MAX_DIST
    （答案都是单词，长度差 5 以上不可能是「差一两个字符」）。
    """
    if a == b:
        return 0
    if not a or not b:
        return max(len(a), len(b))
    la, lb = len(a), len(b)
    if abs(la - lb) > 5:
        return MAX_DIST
    prev = list(range(lb + 1))
    for i in range(1, la + 1):
        cur = [i] + [0] * lb
        ca = a[i - 1]
        for j in range(1, lb + 1):
            cost = 0 if ca == b[j - 1] else 1
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
        prev = cur
    return prev[lb]


def has_letters(text):
    """识别结果里有没有字母。

    空白格判据（2026-11-11 实测）：空白格的开放识别输出是
    '' / '_' / ';' / '59' / '50' / '二' —— **全是数字或符号，没有字母**。
    用这个判据比墨迹量可靠得多：
        墨迹量阈值：空白误判 0~30%，有墨误杀 1~22%（不可用）
        无字母判据：15/16 正确，**误杀 0**（可用）
    """
    return bool(re.search(r"[A-Za-z]", text or ""))


def clean(text):
    """识别文本 → 干净的字母串。

    去掉：印刷题号前缀（'59 hasbe'）、所有非字母字符（'[piritual'）、
    空格（'has been' → 'hasbeen'）。转小写。

    注意：**空格也去掉**。判分是「字母序列完全相同才算对」的口径，
    而「has been」和「hasbeen」在老师眼里是同一个答案
    （OCR 读出来时有时带空格、有时不带，不统一就没法比）。
    所以答案是 'has been' 时，候选词也要先经过同一个 clean()。

    两步的顺序：先剥题号前缀，再去非字母。
    （若先删非字母，'59 hasbe' 里的 '59' 已经和后面的字母粘连，
    前缀正则就再也剥不掉了。）
    """
    if not text:
        return ""
    t = str(text)
    t = re.sub(r"^\s*\d{1,3}\s*[\.\)\:\-]?\s*", "", t)   # 题号前缀
    t = re.sub(r"[^A-Za-z]", "", t)                       # 非字母全去掉
    return t.lower()


def match_fuzzy(rec_text, candidates, threshold=2):
    """识别文本 → (最佳候选, 编辑距离)。

    rec_text: 开放识别输出（原始串，带题号/噪声都行）
    candidates: 本题可接受答案列表（归一后的字母串，或原样都行）
    threshold: 超过这个距离就返回 (None, d) 表示「不敢判」

    返回 (best_candidate, distance)：
      best_candidate is None → 拒识，交给老师复核
      distance == MAX_DIST → 连长度都不像

    注意：候选只有一个时**不要**用它做判分依据 ——
    那样必然「匹配到它」，是循环论证（实测会得到假的 100%）。
    正确用法：先用整卷候选集找出「最像哪个词」，
    再拿这个结果去跟该题的接受答案比。
    """
    r = clean(rec_text)
    cands = [clean(c) for c in (candidates or []) if clean(c)]
    if not r or not cands:
        return None, MAX_DIST
    best = min(cands, key=lambda c: levenshtein(r, c))
    d = levenshtein(r, best)
    if d > threshold:
        return None, d
    return best, d


def judge(rec_text, accept, paper_candidates=None, threshold=2,
          on_low_conf="review"):
    """判一格填空的结论。

    rec_text:        开放识别输出
    accept:          该题的接受答案列表（标准答案，可能多个变体）
    paper_candidates:整卷候选词表（可选）。给了才能做「先找最像的词，
                     再比对该题答案」——避免用单候选循环论证。
    threshold:       拒识阈值
    on_low_conf:     距离超阈值时怎么办（**口径策略，不改算法**）：
                       "review" → 返回 review，留白等老师复核（保守，
                                  早期默认；「宁可留白不要判错」）
                       "wrong"  → 返回 wrong（判错），但额外带
                                  low_confidence=True 标记

    on_low_conf 的来由（2026-11-11 用户裁定）：
        用户原话「**本身对学生书写就有要求，写的不行判错没问题**」。
        这解除了「拒识留白」的前提——书写潦草判错是可接受的，
        不需要为了「可能判错」而留一半格子给老师。
        但**留白的信息不能丢**：低置信格子仍打 low_confidence 标记，
        老师可以按标记批量筛出来抽查/一键改，且样本回流照常。

    返回 dict：
      status: "blank"   空白（没作答）→ 0 分，标「未作答」
              "correct" 匹配到接受答案 → 给分
              "wrong"   识别到了，但跟接受答案不像 → 0 分
              "review"  不敢判（距离超阈值）→ 留白，等老师复核
      text:    清洗后的识别词
      matched: 匹配到的候选词
      distance:编辑距离
      low_confidence: bool —— True 表示这一格是「低置信判错」，
                     值得老师抽查（on_low_conf="wrong" 时才有意义）
    """
    r = clean(rec_text)
    if not has_letters(rec_text):
        # 没有任何字母 → 判定为空白（未作答）
        return {"status": "blank", "text": r, "matched": None,
                "distance": MAX_DIST, "low_confidence": False}

    if paper_candidates:
        # 先在整卷里找最像的词，再比对该题接受答案
        pool = [clean(c) for c in paper_candidates if clean(c)]
        best = min(pool, key=lambda c: levenshtein(r, c)) if pool else None
        d = levenshtein(r, best) if best else MAX_DIST
    else:
        best, d = match_fuzzy(rec_text, accept, threshold)

    if d > threshold:
        if on_low_conf == "wrong":
            # 用户裁定：写的不行判错没问题 → 直接判错，但保留标记
            return {"status": "wrong", "text": r, "matched": best,
                    "distance": d, "low_confidence": True}
        return {"status": "review", "text": r, "matched": best,
                "distance": d, "low_confidence": True}

    acc = [clean(a) for a in (accept or []) if clean(a)]
    if best in acc:
        return {"status": "correct", "text": r, "matched": best,
                "distance": d, "low_confidence": False}
    return {"status": "wrong", "text": r, "matched": best,
            "distance": d, "low_confidence": False}
