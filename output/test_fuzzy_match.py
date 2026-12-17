# -*- coding: utf-8 -*-
"""v1.30.15 英语填空「模糊匹配判分」回归。

背景（2026-11-11 用户实况）：「每次练习填空题答案都不一样，一次最多喂几百份」
→ 按词典训练的分类器路线作废，改走「开放识别 + 模糊匹配 + 拒识阈值」。

⚠ 2026-11-11 用户裁定「本身对学生书写就有要求，写的不行判错没问题」
→ 「宁可留白不要判错」的前提被解除。拒识从**唯一口径**降级为**可选策略**
   （on_low_conf="review" 保留），主线路径用 on_low_conf="wrong"：
   低置信也判错，但打 low_confidence 标记供老师抽查。

本文件守住的不变量：
  1. 模糊匹配口径**唯一**（ocr_engine/fuzzy_match.py::judge 是唯一入口）；
  2. 空白判据是「识别结果无字母」而不是墨迹量（实测墨迹量误杀 1~22%）；
  3. on_low_conf 只影响**策略**（review / wrong），不改算法；
     低置信格子必须带 low_confidence=True 标记（信息不能丢）；
  4. 答对的**不能**被漏判（实测阈值≤2 漏判 0）；
  5. 精确匹配口径 close_match / match_answers **保持原样不动**。

用法：venv-TIM-WORK/Scripts/python.exe output/test_fuzzy_match.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

FAILS = []


def expect(cond, msg):
    if cond:
        print("  [OK]   %s" % msg)
    else:
        print("  [FAIL] %s" % msg)
        FAILS.append(msg)


print("=== v1.30.15 英语填空模糊匹配判分回归 ===")
print()

# ---------- 1. 空白判据 ----------
print("【1】空白判据：识别结果无字母 → 空白")
from ocr_engine.fuzzy_match import has_letters, clean   # noqa: E402

for s, want in [("", False), ("_", False), (";", False), ("59", False),
                ("50", False), ("二", False), ("0", False),
                ("without", True), ("lithent", True), ("3 connect", True),
                ("59 has be", True)]:
    expect(has_letters(s) is want,
           "has_letters(%r) == %r（实际 %r）" % (s, want, has_letters(s)))

# 清洗规则
expect(clean("59 has be") == "hasbe", "清洗去题号前缀 + 空格")
expect(clean("[spiritual") == "spiritual", "清洗去印刷残留符号")
expect(clean("[piritual") == "piritual",
       "OCR 漏读 s 的 '[piritual' → 'piritual'（再与 spiritual 比，距离 1）")
expect(clean("3 connect") == "connect", "清洗去题号前缀")
expect(clean("has been") == "hasbeen", "清洗去空格（'has been'='hasbeen'）")
expect(clean("") == "", "清洗空串不抛")

# ---------- 2. 判分口径 ----------
print()
print("【2】判分口径：judge 返回四态，拒识不是判错")
from ocr_engine.fuzzy_match import judge   # noqa: E402

PAPER = ["without", "spiritual", "connects", "hasbeen", "caused",
         "shouldtake"]

j = judge("without", ["without"], paper_candidates=PAPER, threshold=2)
expect(j["status"] == "correct", "完全匹配 → correct")

j = judge("", ["without"], paper_candidates=PAPER, threshold=2)
expect(j["status"] == "blank", "无字母 → blank（未作答，不是答错）")

j = judge("59", ["without"], paper_candidates=PAPER, threshold=2)
expect(j["status"] == "blank", "只读到印刷题号 → blank")

j = judge("by", ["without"], paper_candidates=PAPER, threshold=2)
expect(j["status"] in ("wrong", "review"),
       "明显答错（by vs without）→ wrong 或 review（实际 %s）" % j["status"])
expect(j["status"] != "correct", "明显答错绝不能判成 correct")

j = judge("lithent", ["without"], paper_candidates=PAPER, threshold=2)
expect(j["status"] == "review",
       "距离超阈值 → review（不敢判），实际 %s d=%d"
       % (j["status"], j["distance"]))

j = judge("has be", ["has been"], paper_candidates=PAPER, threshold=2)
expect(j["status"] == "correct",
       "清洗后命中 → correct（实际 %s）" % j["status"])

# 阈值收窄时，更多格进 review（不是判错）
n2 = sum(1 for r in ["lithent", "has be", "3 connect", "without", "spiritual"]
         if judge(r, ["without", "spiritual", "connects"], threshold=2
                  )["status"] == "review")
n1 = sum(1 for r in ["lithent", "has be", "3 connect", "without", "spiritual"]
         if judge(r, ["without", "spiritual", "connects"], threshold=1
                  )["status"] == "review")
expect(n1 >= n2, "阈值更严 → 进 review 的格数不减少（%d ≥ %d）" % (n1, n2))

# ---------- 3. on_low_conf 策略（2026-11-11 用户裁定） ----------
print()
print("【3】on_low_conf 策略：review 保留，wrong 带标记")
# 同一段输入，两种策略
j_rev = judge("lithent", ["without"], paper_candidates=PAPER, threshold=2,
              on_low_conf="review")
j_wro = judge("lithent", ["without"], paper_candidates=PAPER, threshold=2,
              on_low_conf="wrong")
expect(j_rev["status"] == "review",
       "on_low_conf='review' → review（留白等复核，能力保留）")
expect(j_wro["status"] == "wrong",
       "on_low_conf='wrong' → wrong（写的不行判错没问题，用户裁定）")
expect(j_rev["distance"] == j_wro["distance"],
       "两种策略**距离相同**（策略不改算法，只改结论）")
expect(j_wro["low_confidence"] is True,
       "低置信判错必须带 low_confidence=True（信息不能丢）")
expect(j_rev["low_confidence"] is True,
       "review 也带 low_confidence=True")
expect(j_wro["matched"] == j_rev["matched"],
       "两种策略匹配到的候选词一致")

# 非低置信的格子：low_confidence 必须是 False
# （注意：'by' 离 'without' 距离 6 > 阈值 2，**属于**低置信判错，
#   低置信的语义是「距离超阈值、没把握」，不是「答错」本身）
for r, want, want_low in [("without", "correct", False),
                          ("", "blank", False),
                          ("connect", "wrong", False),
                          ("by", "wrong", True)]:
    jj = judge(r, ["without"], paper_candidates=PAPER, threshold=2,
               on_low_conf="wrong")
    expect(jj["status"] == want,
           "on_low_conf='wrong' 下 %r → %s（实际 %s）" % (r, want, jj["status"]))
    expect(jj["low_confidence"] is want_low,
           "on_low_conf='wrong' 下 %r low_confidence=%r（实际 %r）"
           % (r, want_low, jj["low_confidence"]))

# 默认值仍是 review（保守口径不静默改变）
import inspect  # noqa: E402
_sig = inspect.signature(judge)
expect(_sig.parameters["on_low_conf"].default == "review",
       "judge() 默认 on_low_conf='review'（默认不静默改成判错）")
expect("on_low_conf" in _sig.parameters,
       "judge() 有 on_low_conf 参数（策略可显式选）")

# ---------- 4. 引擎接口 ----------
print()
print("【4】引擎接口：judge_fill / has_answer_text")
from ocr_engine import OcrEngine   # noqa: E402

expect(hasattr(OcrEngine, "judge_fill"), "引擎有 judge_fill（模糊匹配口径）")
expect(hasattr(OcrEngine, "has_answer_text"), "引擎有 has_answer_text")
expect(hasattr(OcrEngine, "is_blank_cell"), "引擎有 is_blank_cell")
expect(hasattr(OcrEngine, "band_cells"), "引擎有 band_cells（按比例切格）")
expect(hasattr(OcrEngine, "grade_band"), "引擎有 grade_band（逐格判分）")

eng = OcrEngine()
expect(eng.has_answer_text("without") is True, "has_answer_text('without')")
expect(eng.has_answer_text("59") is False, "has_answer_text('59')")
expect("on_low_conf" in inspect.signature(eng.judge_fill).parameters,
       "judge_fill 有 on_low_conf 参数（透传策略）")
expect("on_low_conf" in inspect.signature(eng.grade_band).parameters,
       "grade_band 有 on_low_conf 参数（透传策略）")

# ---------- 5. 精确匹配口径没被改坏 ----------
print()
print("【5】精确匹配口径保持原样（close_match / match_answers）")
from ocr_engine.engine import close_match, match_answers, normalize_word  # noqa: E402

expect(close_match("connects", "connect"), "close_match: 三单漏读 s 放宽")
expect(close_match("connect", "connects"), "close_match: 多读 s 放宽")
expect(close_match("hasbeen", "havebeen"), "close_match: has/have been 互通")
expect(not close_match("connect", "without"), "close_match: 无关词不放宽")
expect(not close_match("a", "as"), "close_match: 短词（<3）不放宽")
expect(match_answers("without", ["without"]), "match_answers: 精确命中")
expect(not match_answers("", ["without"]), "match_answers: 空串不命中")

# ---------- 6. 人工真值回归（混淆矩阵的核心断言） ----------
print()
print("【6】人工标注真值（82 格）上的关键指标")
gt_path = os.path.join(ROOT, "output", "exp_gt_confusion.py")
expect(os.path.exists(gt_path), "人工真值脚本存在")

if os.path.exists(gt_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("gt", gt_path)
    gt = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(gt)
    except SystemExit:
        pass
    # 抽真值重算：阈值≤2 时「答对的不能被漏判」
    import json
    import re
    from ocr_engine.fuzzy_match import judge as _judge
    from ocr_engine.fuzzy_match import clean as _clean

    KD = os.path.join(ROOT, "output", "pilot_fill")
    keys = {}
    cand = {}
    for b in gt.GT:
        p = os.path.join(KD, "key_%s.json" % b)
        if os.path.exists(p):
            keys[b] = json.load(open(p, encoding="utf-8"))
            s = set()
            for q, v in keys[b].items():
                for a in (v if isinstance(v, list) else [v]):
                    s.add(_clean(a))
            cand[b] = sorted(s)

    rows = gt.load_manifest()
    samples = []
    for b, pg, q, rec, ans, okflag in rows:
        if b not in gt.GT or pg not in gt.GT[b] or q not in gt.GT[b][pg]:
            continue
        samples.append((b, pg, q, rec, ans, gt.GT[b][pg][q]))

    if samples:
        ok = tot = fp = fn = 0
        for b, pg, q, rec, ans, truth in samples:
            k = keys[b].get(q)
            acc = [_clean(a) for a in (k if isinstance(k, list) else [k])]
            j = _judge(rec, acc, paper_candidates=cand[b], threshold=2)
            if j["status"] == "review":
                continue
            tot += 1
            real_correct = (truth != "" and _clean(truth) in acc)
            real_blank = (truth == "")
            if j["status"] == "correct":
                if real_correct:
                    ok += 1
                else:
                    fp += 1
            elif j["status"] == "blank":
                if real_blank:
                    ok += 1
                else:
                    fn += 1
            else:
                if not real_correct and not real_blank:
                    ok += 1
                else:
                    fn += 1
        expect(len(samples) >= 80,
               "人工真值样本 ≥80 格（实际 %d）" % len(samples))
        expect(fn == 0,
               "答对的**不能**被漏判（实测漏判 %d 次）" % fn)
        expect(fp <= 3,
               "误判（答错/空白判成对）≤3 次（实际 %d）" % fp)
        if tot:
            expect(ok * 100.0 / tot >= 93.0,
                   "自动判分的准确率 ≥93%%（实际 %.1f%%，%d/%d）"
                   % (ok * 100.0 / tot, ok, tot))
    else:
        expect(False, "人工真值样本为空")

    # ---------- 6b. 取消拒识口径（用户裁定 on_low_conf="wrong"） ----------
    print()
    print("【6b】取消拒识口径：相对现有生产口径必须净胜")
    if samples:
        from ocr_engine.engine import normalize_word, match_answers

        def _truth_class(truth, acc):
            if truth == "":
                return "blank"
            if _clean(truth) in acc:
                return "correct"
            return "wrong"

        def _run(predict):
            fn = fp = ok = dec = 0
            cm = {"correct": 0, "wrong": 0, "blank": 0, "review": 0}
            for b, pg, q, rec, ans, truth in samples:
                pred = predict(b, q, rec)
                cm[pred] += 1
                if pred == "review":
                    continue
                dec += 1
                acc = [_clean(a) for a in
                       (keys[b].get(q) if isinstance(keys[b].get(q), list)
                        else [keys[b].get(q)])]
                real = _truth_class(truth, acc)
                if pred == real:
                    ok += 1
                if real == "correct" and pred == "wrong":
                    fn += 1
                if real in ("wrong", "blank") and pred == "correct":
                    fp += 1
            return {"cm": cm, "fn": fn, "fp": fp, "ok": ok,
                    "decided": dec, "acc": ok * 100.0 / dec if dec else 0.0}

        def _acc_of(b, q):
            v = keys[b].get(q)
            return [_clean(a) for a in (v if isinstance(v, list) else [v])]

        def _pred_exact(b, q, rec):
            rn = normalize_word(rec)
            if not rn:
                return "blank"
            return "correct" if match_answers(rn, _acc_of(b, q)) else "wrong"

        def _make_fuzzy(thr, on_low_conf):
            def _p(b, q, rec):
                return _judge(rec, _acc_of(b, q),
                              paper_candidates=cand.get(b),
                              threshold=thr,
                              on_low_conf=on_low_conf)["status"]
            return _p

        ra = _run(_pred_exact)          # 口径 A：现有生产（精确匹配，不拒识）
        rc = _run(_make_fuzzy(2, "wrong"))   # 口径 C：模糊匹配 + 全判
        print("  口径A 精确匹配：漏判 %d / 误给分 %d / 准确率 %.1f%%"
              % (ra["fn"], ra["fp"], ra["acc"]))
        print("  口径C 模糊全判：漏判 %d / 误给分 %d / 准确率 %.1f%%"
              % (rc["fn"], rc["fp"], rc["acc"]))
        expect(rc["decided"] == len(samples),
               "口径C 全判：每格都出结论（%d/%d，无留白）"
               % (rc["decided"], len(samples)))
        expect(rc["cm"]["review"] == 0, "口径C 不再产生 review")
        expect(rc["fn"] <= 8,
               "口径C：答对被判错 ≤8 格（实测 %d）" % rc["fn"])
        expect(rc["fp"] <= 3,
               "口径C：误给分 ≤3 格（实测 %d）" % rc["fp"])
        expect(rc["acc"] >= 88.0,
               "口径C 准确率 ≥88%%（实测 %.1f%%）" % rc["acc"])
        # 关键：相对现有生产口径是**净胜**，不是变差
        expect(rc["fn"] < ra["fn"],
               "口径C 比现有生产口径少冤枉（漏判 %d < %d）"
               % (rc["fn"], ra["fn"]))
        expect(rc["acc"] > ra["acc"],
               "口径C 准确率高于现有生产口径（%.1f%% > %.1f%%）"
               % (rc["acc"], ra["acc"]))

# ---------- 7. 口径唯一性 ----------
print()
print("【7】判分口径唯一来源")
fuzzy_src = open(os.path.join(ROOT, "ocr_engine", "fuzzy_match.py"),
                  encoding="utf-8").read()
expect("def judge(" in fuzzy_src, "fuzzy_match.py 有 judge() 入口")
expect("def match_fuzzy(" in fuzzy_src, "fuzzy_match.py 有 match_fuzzy()")

eng_src = open(os.path.join(ROOT, "ocr_engine", "engine.py"),
                encoding="utf-8").read()
expect("from ocr_engine.fuzzy_match import judge" in eng_src,
       "engine.judge_fill 复用 fuzzy_match.judge（不另写一份口径）")
expect("def levenshtein(" not in eng_src,
       "engine.py 不自己实现编辑距离（口径唯一）")

collect_src = open(os.path.join(ROOT, "ocr_engine",
                                 "collect_fill_samples.py"),
                    encoding="utf-8").read()
expect("has_answer_text" in collect_src,
       "采集脚本用「识别结果有字母」跳空白格（不是墨迹量）")

print()
print("FAILED: %d" % len(FAILS) if FAILS else "ALL PASS")
sys.exit(1 if FAILS else 0)
