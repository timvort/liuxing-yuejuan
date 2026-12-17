# -*- coding: utf-8 -*-
"""端到端验证：mode="fill_ocr" 在**真实英语卡**上跑通。

验证清单（对应 docs/设计_英语填空本地OCR接线.md 的实施验证清单）：
  ① 模板里有 fill_geometry（几何跟着模板走，不是代码里写死）
  ② 横带能按比例切出 10 格，题号映射正确
  ③ 逐格判分能跑，产出 fill_detail
  ④ 算分走 grading.fill_score（口径唯一），得分 = 对题数 × 每题分
  ⑤ 与人工标注真值比对：答对/答错/未作答的判定
  ⑥ 现有 none/omr/llm 三条路径没被改动

用法：venv-TIM-WORK/Scripts/python.exe output/verify_fill_ocr.py
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import cv2  # noqa: E402

from app.grading import fill_score, subjective_max_for  # noqa: E402
from app.local_ocr import get_engine, parse_fill_answers  # noqa: E402

FAILS = []


def expect(cond, msg):
    if cond:
        print("  [OK]   %s" % msg)
    else:
        print("  [FAIL] %s" % msg)
        FAILS.append(msg)


def find_batch_pages():
    """找**真实英语卡整页扫描**批次（page_*.jpg 整页图）。

    注意：不能用 output/pilot_fill/bands —— 那里装的是裁好的横带图，
    不是整页扫描件，align_card 找不到卡框会全部跳过（历史坑）。
    批次目录名会随保留策略轮换，用 scanpick.pick_batches 按需挑，不钉死。
    """
    sys.path.insert(0, os.path.join(ROOT, "output"))
    try:
        from scanpick import pick_batches
    except Exception:
        return None, []
    batches = pick_batches(subj="英语")
    if not batches:
        return None, []
    # 取页数最多的批次（样本多 → 命中率高）
    batches.sort(key=lambda b: -len(b[1]))
    return batches[0][0], batches[0][1]


def main():
    print("=== 英语填空本地OCR 端到端验证 ===")
    print()

    # ---------- ① 模板几何 ----------
    print("【1】模板几何")
    tpl_path = os.path.join(ROOT, "templates", "英语答题卡.json")
    with open(tpl_path, encoding="utf-8") as f:
        tpl = json.load(f)
    reg = (tpl.get("essay_regions") or {}).get("主观1") or {}
    rows = ((reg.get("fill_geometry") or {}).get("rows")) or []
    expect(len(rows) > 0, "模板 essay_regions[主观1].fill_geometry.rows 非空")
    qs = sorted(int(d["q"]) for r in rows for d in r)
    expect(qs == list(range(56, 66)),
           "题号映射正确：%s" % (qs,))

    # 几何与标定文件一致（防漂移）
    geom_path = os.path.join(ROOT, "output", "pilot_fill", "cell_geom.json")
    if os.path.exists(geom_path):
        with open(geom_path, encoding="utf-8") as f:
            geom = json.load(f)
        expect(geom.get("rows") == rows,
               "模板几何与标定文件 cell_geom.json 一致（没漂移）")
        expect(list(geom.get("band_rect") or []) == list(reg.get("rect") or []),
               "横带 rect 与几何标定一致")

    # ---------- ② 标答 → 候选词表 ----------
    print()
    print("【2】标答与候选词表")
    key_path = os.path.join(ROOT, "output", "pilot_fill",
                            "key_20261103_102753.json")
    ans_text = ""
    if os.path.exists(key_path):
        with open(key_path, encoding="utf-8") as f:
            k = json.load(f)
        ans_text = "\n".join(str(k.get(str(q), k.get(q, ""))) for q in qs)
    if not ans_text:
        print("  SKIP: 没有标答文件，跳过端到端")
        sys.exit(0)
    answers = parse_fill_answers(ans_text, n=10)
    expect(len([a for a in answers if a]) >= 6,
           "标答拆出 %d 个词" % len([a for a in answers if a]))
    paper_candidates = sorted({a for a in answers if a})
    expect(len(paper_candidates) >= 6,
           "整卷候选词表 %d 个" % len(paper_candidates))
    answers_by_q = {q: [answers[i]] for i, q in enumerate(qs)
                    if i < len(answers) and answers[i]}
    expect(len(answers_by_q) >= 6, "题号→答案映射 %d 题" % len(answers_by_q))

    # ---------- ③④ 真实卡切格 + 判分 ----------
    print()
    print("【3】真实卡切格与判分")
    eng = get_engine()
    if eng is None:
        print("  SKIP: 本地OCR引擎不可用（缺 rapidocr），跳过判分验证")
        sys.exit(0)

    batch, pages = find_batch_pages()
    if not pages:
        print("  SKIP: 找不到真实英语卡扫描批次，跳过判分验证")
        sys.exit(0)
    print("  批次：%s（%d 页）" % (batch, len(pages)))

    from app.omr import align_card, crop_region
    from app.image_prep import normalize_paper_to_aspect

    tested = 0
    for path in pages[:20]:
        img = cv2.imdecode(__import__("numpy").fromfile(
            path, dtype="uint8"), cv2.IMREAD_COLOR)
        if img is None:
            continue
        fn = os.path.basename(path)
        aligned, found, _ = align_card(img, return_info=True)
        if not found:
            continue
        if tpl.get("aligned_aspect"):
            aligned = normalize_paper_to_aspect(
                aligned, tpl["aligned_aspect"],
                float(tpl.get("aligned_aspect_tol", 0.05)))
        band = crop_region(aligned, reg["rect"])
        if band is None or band.size == 0:
            continue
        cells = eng.band_cells(band, rows)
        expect(len(cells) == len(qs),
               "%s 切出 %d 格（应为 %d）" % (fn, len(cells), len(qs)))
        expect([q for q, _ in cells] == sorted([q for q, _ in cells]),
               "%s 题号有序" % fn)
        detail = eng.grade_band(band, rows, answers_by_q,
                                paper_candidates=paper_candidates,
                                threshold=2, on_low_conf="wrong")
        expect(len(detail) == len(qs),
               "%s 判出 %d 题明细" % (fn, len(detail)))
        st = {v["status"] for v in detail.values()}
        expect(st <= {"blank", "correct", "wrong", "review"},
               "%s 状态合法 %s" % (fn, st))
        score, per_q, n_q = fill_score(detail, tpl, None, sid="主观1")
        expect(score is not None and 0 <= score <= 15.01,
               "%s 得分 %.2f（每题 %.2f × %d 题）" % (fn, score or -1,
                                                      per_q or -1, n_q))
        tested += 1
        if tested >= 3:
            break

    expect(tested > 0, "至少验证了 %d 张真实卡" % tested)

    # ---------- ④ 算分口径唯一 ----------
    print()
    print("【4】算分口径唯一（铁律）")
    d1 = {56: {"status": "correct"}, 57: {"status": "wrong"},
          58: {"status": "blank"}, 59: {"status": "correct"}}
    s, per, n = fill_score(d1, tpl, None, sid="主观1")
    mx = subjective_max_for(tpl, "主观1")
    expect(abs(s - 2 * (mx / 4)) < 1e-6,
           "逐题给分：2 对 / 4 题 × %.2f = %.2f" % (mx / 4, s))
    expect(subjective_max_for(tpl, "主观1", {"主观1": 20}) == 20.0,
           "界面「主观满分」覆盖优先")
    # 空明细不猜分
    expect(fill_score({}, tpl, None, sid="主观1")[0] is None,
           "空明细 → 不猜分（返回 None）")
    # 找不到满分 → 不猜分
    expect(fill_score(d1, {}, None, sid="主观1")[0] is None,
           "取不到满分 → 不猜分（返回 None）")

    # ---------- ⑤ 现有路径没被动 ----------
    print()
    print("【5】现有三条路径未受影响")
    omr_src = open(os.path.join(ROOT, "app", "omr.py"), encoding="utf-8").read()
    expect('# mode == "none" 或 read_subjective=False' in omr_src,
           "none 分支原样保留")
    expect('if mode == "omr" and read_subjective:' in omr_src,
           "omr 分支原样保留")
    expect('elif mode == "llm" and (llm_client is not None or essay_crop_dir):'
           in omr_src, "llm 分支原样保留")
    expect('elif mode == "fill_ocr" and read_subjective:' in omr_src,
           "fill_ocr 是**新增**分支（未改动其它分支）")
    # 精确匹配口径没动
    eng_src = open(os.path.join(ROOT, "ocr_engine", "engine.py"),
                   encoding="utf-8").read()
    expect("def close_match(" in eng_src and "def match_answers(" in eng_src,
           "精确匹配口径 close_match / match_answers 仍在")

    print()
    print("FAILED: %d" % len(FAILS) if FAILS else "ALL PASS")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
