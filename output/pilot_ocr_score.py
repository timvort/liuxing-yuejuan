# -*- coding: utf-8 -*-
"""试点三评分：人工转录真值（卡 001-018 × Q56-65，2026-11-01 视觉转录，
裁切格按可见字母记；混乱涂改格记 ??，两引擎都算不过）vs 两引擎输出。
匹配口径：去空格小写后整串相等（同 pilot 判分口径）。"""
import os
import json

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FILL = os.path.join(ROOT, "output", "pilot_fill")

GT = {
    ("page_001", 56): "placing", ("page_001", 57): "was recogni",
    ("page_001", 58): "which", ("page_001", 59): "to crea",
    ("page_001", 60): "as", ("page_001", 61): "a",
    ("page_001", 62): "techniques", ("page_001", 63): "and",
    ("page_001", 64): "signifi", ("page_001", 65): "ambitious",

    ("page_002", 56): "placing", ("page_002", 57): "recognit",
    ("page_002", 58): "which", ("page_002", 59): "to cre",
    ("page_002", 60): "as", ("page_002", 61): "a",
    ("page_002", 62): "technique", ("page_002", 63): "and",
    ("page_002", 64): "signific", ("page_002", 65): "ambitional",

    ("page_003", 56): "placed", ("page_003", 57): "was reco",
    ("page_003", 58): "that", ("page_003", 59): "creati",
    ("page_003", 60): "as", ("page_003", 61): "a",
    ("page_003", 62): "techniqu", ("page_003", 63): "and",
    ("page_003", 64): "signific", ("page_003", 65): "ambitious",

    ("page_004", 56): "placing", ("page_004", 57): "recognize",
    ("page_004", 58): "??", ("page_004", 59): "to create",
    ("page_004", 60): "as", ("page_004", 61): "a",
    ("page_004", 62): "techniqu", ("page_004", 63): "and",
    ("page_004", 64): "signifi", ("page_004", 65): "ambitious",

    ("page_005", 56): "placing", ("page_005", 57): "was recogniz",
    ("page_005", 58): "that", ("page_005", 59): "to cre",
    ("page_005", 60): "as", ("page_005", 61): "a",
    ("page_005", 62): "techniques", ("page_005", 63): "and",
    ("page_005", 64): "significa", ("page_005", 65): "ambitious",

    ("page_006", 56): "placeing", ("page_006", 57): "was re",
    ("page_006", 58): "ized wha", ("page_006", 59): "has c",
    ("page_006", 60): "as", ("page_006", 61): "a",
    ("page_006", 62): "techniq", ("page_006", 63): "and",
    ("page_006", 64): "signm", ("page_006", 65): "ambiti",

    ("page_007", 56): "placing", ("page_007", 57): "was reco",
    ("page_007", 58): "which", ("page_007", 59): "to cre",
    ("page_007", 60): "as", ("page_007", 61): "a",
    ("page_007", 62): "technique", ("page_007", 63): "with",
    ("page_007", 64): "signifi", ("page_007", 65): "ambitious",

    ("page_008", 56): "placed", ("page_008", 57): "as recoan",
    ("page_008", 58): "what", ("page_008", 59): "creatin",
    ("page_008", 60): "as", ("page_008", 61): "a",
    ("page_008", 62): "technique", ("page_008", 63): "and",
    ("page_008", 64): "signific", ("page_008", 65): "ambitious",

    ("page_009", 56): "lacing", ("page_009", 57): "recogniti",
    ("page_009", 58): "which", ("page_009", 59): "to cre",
    ("page_009", 60): "as", ("page_009", 61): "a",
    ("page_009", 62): "technique", ("page_009", 63): "and",
    ("page_009", 64): "signitic", ("page_009", 65): "ambitious",

    ("page_010", 56): "lacing", ("page_010", 57): "was recognize",
    ("page_010", 58): "that", ("page_010", 59): "create",
    ("page_010", 60): "as", ("page_010", 61): "a",
    ("page_010", 62): "techniques", ("page_010", 63): "and",
    ("page_010", 64): "significan", ("page_010", 65): "ambitious",

    ("page_011", 56): "placing", ("page_011", 57): "ad been",
    ("page_011", 58): "betwee", ("page_011", 59): "to cre",
    ("page_011", 60): "as", ("page_011", 61): "a",
    ("page_011", 62): "technique", ("page_011", 63): "that",
    ("page_011", 64): "signific", ("page_011", 65): "ambitious",

    ("page_012", 56): "placing", ("page_012", 57): "as been reco",
    ("page_012", 58): "that", ("page_012", 59): "to cre",
    ("page_012", 60): "as", ("page_012", 61): "the",
    ("page_012", 62): "techniques", ("page_012", 63): "to",
    ("page_012", 64): "significa", ("page_012", 65): "ambitional",

    ("page_013", 56): "placing", ("page_013", 57): "as been rec",
    ("page_013", 58): "that", ("page_013", 59): "to cre",
    ("page_013", 60): "as", ("page_013", 61): "a",
    ("page_013", 62): "technique", ("page_013", 63): "and",
    ("page_013", 64): "signific", ("page_013", 65): "ambitional",

    ("page_014", 56): "placing", ("page_014", 57): "was recog",
    ("page_014", 58): "that", ("page_014", 59): "to cre",
    ("page_014", 60): "as", ("page_014", 61): "a",
    ("page_014", 62): "technique", ("page_014", 63): "and",
    ("page_014", 64): "signific", ("page_014", 65): "ambitional",

    ("page_015", 56): "placing", ("page_015", 57): "was reco",
    ("page_015", 58): "which", ("page_015", 59): "to crea",
    ("page_015", 60): "as", ("page_015", 61): "a",
    ("page_015", 62): "techniques", ("page_015", 63): "and",
    ("page_015", 64): "significa", ("page_015", 65): "ambitious",

    ("page_016", 56): "placing", ("page_016", 57): "was reco",
    ("page_016", 58): "wh", ("page_016", 59): "create",
    ("page_016", 60): "as", ("page_016", 61): "a",
    ("page_016", 62): "techniq", ("page_016", 63): "and",
    ("page_016", 64): "sianit", ("page_016", 65): "ambitious",

    ("page_017", 56): "placing", ("page_017", 57): "was recogni",
    ("page_017", 58): "that", ("page_017", 59): "to cre",
    ("page_017", 60): "as", ("page_017", 61): "a",
    ("page_017", 62): "techniques", ("page_017", 63): "and",
    ("page_017", 64): "significo", ("page_017", 65): "ambitious",

    ("page_018", 56): "placing", ("page_018", 57): "was recogni",
    ("page_018", 58): "that", ("page_018", 59): "to cre",
    ("page_018", 60): "as", ("page_018", 61): "a",
    ("page_018", 62): "techniques", ("page_018", 63): "and",
    ("page_018", 64): "signific", ("page_018", 65): "ambitious",
}


def norm(t):
    return (t or "").lower().replace(" ", "").replace("'", "")


def main():
    rapid = json.load(open(os.path.join(FILL, "bench_rapid.json"),
                           encoding="utf-8"))
    paddle = json.load(open(os.path.join(FILL, "bench_paddle.json"),
                            encoding="utf-8"))
    both_fail_gt = []      # 两引擎都不过 且 互相不同 → 疑似我 GT 错，需复核
    stats = {"rapid": 0, "paddle": 0}
    cov = {"rapid": 0, "paddle": 0}
    per_q = {q: {"rapid": 0, "paddle": 0, "n": 0} for q in range(56, 66)}
    for (card, q), gt in GT.items():
        key = f"{card}-{q}"
        g = norm(gt)
        per_q[q]["n"] += 1
        outs = {}
        for eng, src in (("rapid", rapid), ("paddle", paddle)):
            t = norm(src[key]["text"])
            outs[eng] = t
            if t:
                cov[eng] += 1
            if g != "??" and t == g:
                stats[eng] += 1
                per_q[q][eng] += 1
        if g != "??" and outs["rapid"] != outs["paddle"] \
                and outs["rapid"] != g and outs["paddle"] != g:
            both_fail_gt.append((key, gt, outs["rapid"], outs["paddle"]))
    n = len(GT)
    n_gt = sum(1 for v in GT.values() if v != "??")
    print(f"格子 {n}（有效真值 {n_gt}，涂改不可读 {n - n_gt}）")
    print(f"整格精确匹配: RapidOCR {stats['rapid']}/{n_gt} = "
          f"{stats['rapid']/n_gt:.1%}   PaddleOCR-v6 {stats['paddle']}/{n_gt} = "
          f"{stats['paddle']/n_gt:.1%}")
    print(f"非空率:       RapidOCR {cov['rapid']}/{n} = "
          f"{cov['rapid']/n:.1%}   PaddleOCR-v6 {cov['paddle']}/{n} = "
          f"{cov['paddle']/n:.1%}")
    print()
    print("Q   n   Rapid  Paddle")
    for q in range(56, 66):
        d = per_q[q]
        print(f"{q}  {d['n']:>2}  {d['rapid']:>3}   {d['paddle']:>3}")
    print()
    print("疑似我 GT 错（两引擎互不一致且都≠GT，需单独复核）:",
          len(both_fail_gt))
    for row in both_fail_gt:
        print("  ", row)
    json.dump({f"{c}-{q}": GT[(c, q)] for (c, q) in GT},
              open(os.path.join(FILL, "gt_manual.json"), "w",
                   encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
