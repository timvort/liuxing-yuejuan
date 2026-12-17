# -*- coding: utf-8 -*-
"""从已采集样本反推各批次的填空格标答（多数票 + 人工校正）。

为什么要按批次分别反推：
  同一张卡版式（56-65 十空）被**不同卷子**复用——20261029 批是十题
  全作答，20261103 两批只有 56-61 六题（62-65 印了空下划线没人写）。
  用一套标答给两批打标 → 后两批 62-65 的标签全错（把「没作答」当成
  「答错了 techniques」），训练集被污染。

用法：
    venv-TIM-WORK/Scripts/python.exe output/derive_fill_keys.py
产出：
    output/pilot_fill/key_<批次>.json   如 key_20261029_102756.json
"""
import collections
import io
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

DATASET = os.path.join(ROOT, "ocr_engine", "dataset")
OUT_DIR = os.path.join(ROOT, "output", "pilot_fill")

# 人工校正表：OCR 误读（题号粘连、字母错认）导致多数票不可信时，
# 直接写正确的标答。键 = 批次名，值 = {题号: 标答}。
MANUAL = {
    "20261029_102756": {
        "56": "placing", "57": "was recognized", "58": "which",
        "59": "to create", "60": "as", "61": "a", "62": "techniques",
        "63": "and", "64": "significantly", "65": "ambitious",
    },
    "20261103_102753": {
        "56": "without", "57": "spiritual", "58": "connects",
        "59": "has been", "60": "caused", "61": "should take",
        # 62-65 这两批没人作答（卡上印了空下划线）——**不给标答**，
        # 采集时这些格会跳过，不会混进「学生答错了」的假负样本。
    },
    "20261103_120247": {
        "56": "without", "57": "spiritual", "58": "connects",
        "59": "has been", "60": "caused", "61": "should take",
    },
}


def norm(s):
    return re.sub(r"[^a-z]", "", str(s).lower())


def vote_by_batch():
    """读 manifest.tsv → {批次: {题号: Counter(识别词)}}"""
    mf = os.path.join(DATASET, "manifest.tsv")
    if not os.path.exists(mf):
        print("没有样本：%s 不存在" % mf)
        return {}
    votes = collections.defaultdict(lambda: collections.defaultdict(
        collections.Counter))
    with open(mf, encoding="utf-8") as f:
        for ln in f:
            ln = ln.strip()
            if not ln:
                continue
            parts = ln.split("\t")
            if len(parts) < 2:
                continue
            m = re.search(r"pre_(\d{8}_\d+)_page_\d+_(\d{2})_\d+\.png$",
                          parts[0])
            if not m:
                continue
            batch, q = m.group(1), int(m.group(2))
            w = norm(parts[1])
            if w:
                votes[batch][q][w] += 1
    return votes


def main():
    votes = vote_by_batch()
    os.makedirs(OUT_DIR, exist_ok=True)
    # 没有样本时也要能出标答——人工校正表本身就是最终答案（seed）。
    # （样本只是用来验证多数票与人工校正是否一致）
    batches = sorted(votes) or sorted(MANUAL)
    if not votes:
        print("没有样本，只按人工校正表生成（seed 模式）\n")
    for batch in batches:
        manual = MANUAL.get(batch, {})
        key = {}
        print("=== %s ===" % batch)
        for q in sorted(votes.get(batch, {})):
            c = votes[batch][q]
            tot = sum(c.values())
            top = c.most_common(1)[0]
            if str(q) in manual:
                # 人工校正优先：多数票被 OCR 误读污染时用它
                key[str(q)] = [manual[str(q)]]
                mark = "（人工校正；多数票 %r×%d）" % (top[0], top[1])
            elif batch in MANUAL:
                # 该批次在人工校正表里、但这题没列 → 这套卷子这题
                # 没人作答（卡上印了空下划线）→ **不给标答**，
                # 采集时跳过，避免混进「学生答错了」的假负样本。
                print("  Q%-3d n=%-4d → 跳过（本卷此题无人作答）" % (q, tot))
                continue
            else:
                key[str(q)] = [top[0]]
                mark = ""
            print("  Q%-3d n=%-4d → %-16r%s"
                  % (q, tot, key[str(q)][0], mark))
        # seed 模式下补齐人工校正表里没被样本覆盖的题
        for q, v in manual.items():
            key.setdefault(str(q), [v])
        p = os.path.join(OUT_DIR, "key_%s.json" % batch)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(key, f, ensure_ascii=False, indent=1)
        print("  已存 %s（%d 题）\n" % (os.path.basename(p), len(key)))


if __name__ == "__main__":
    main()
