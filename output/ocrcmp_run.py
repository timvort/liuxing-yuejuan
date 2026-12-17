# -*- coding: utf-8 -*-
"""全批本地 OCR 判分 vs 涂卡分 对照（20261103 英语批次）。
只读 dist 数据；结果写 output/ocrcmp_results.json。零网络。"""
import json, re, os, sys, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import cv2  # noqa: E402
import numpy as np  # noqa: E402
from ocr_engine import OcrEngine, normalize_word, match_answers  # noqa: E402

ANSWERS = {
    56: ["without"],
    57: ["spiritual"],
    58: ["connects"],
    59: ["has been"],
    60: ["caused"],
    61: ["should take", "took", "take"],
}
PER = 1.5
SPANS_R1 = {q: (0.2 * i, 0.2 * i + 0.185) for i, q in enumerate(range(56, 61))}
SPANS_R2 = {q: (0.2 * i, 0.2 * i + 0.185) for i, q in enumerate(range(61, 66))}
BATCHES = {"20261103_102753", "20261103_120247"}

d = json.load(open(os.path.join(ROOT, 'dist/流星阅卷/data/subjects/英语/results.json'),
                   encoding='utf-8'))
eng = OcrEngine()
out = []
t0 = time.time()
for i, c in enumerate(d['omr_results']):
    p = c['_img']
    parts = re.split(r'[\\/]', p)
    batch = parts[-2]
    if batch not in BATCHES:
        continue
    m = re.search(r'page_(\d+)\.jpg$', p)
    n = int(m.group(1))
    cands = [m.group(1)]
    cands.append('%03d' % ((n + 1) // 2 if n % 2 else n // 2))
    crop = None
    for cand in cands:
        cr = os.path.join(os.path.dirname(p), 'sub_crops',
                          'card_%s_主观1.jpg' % cand)
        if os.path.exists(cr):
            crop = cr
            break
    if not crop:
        out.append({"i": i, "student_no": c['student_no'], "img": p,
                    "error": "no_crop"})
        continue
    try:
        # 模板固定 2 行（56-60 / 61-65）：整带行聚类偶发两行合并（实踩），
        # 改按 y=55% 硬切两行分别识别
        img = eng._to_img(crop)
        H = img.shape[0]
        ans = {}
        ans.update(eng.band_answers(img[:int(H * 0.55)], 56, 60,
                                    spans=SPANS_R1))
        ans.update(eng.band_answers(img[int(H * 0.50):], 61, 65,
                                    spans=SPANS_R2))
    except Exception as e:
        out.append({"i": i, "student_no": c['student_no'], "img": crop,
                    "error": str(e)})
        continue
    per_q, ocr_score = {}, 0.0
    for q in range(56, 62):
        txt = ans.get(q, "")
        norm = normalize_word(txt)
        cands = [normalize_word(a) for a in ANSWERS[q] if normalize_word(a)]
        ok = match_answers(norm, cands)   # v1.30.5 二级容错同口径
        per_q[str(q)] = {"raw": txt, "norm": norm, "ok": ok}
        if ok:
            ocr_score += PER
    manual = c['sub_scores'].get('主观1')
    out.append({"i": i, "student_no": c['student_no'], "img": crop,
                "per_q": per_q, "ocr_score": ocr_score, "manual": manual,
                "flags": c.get('flags')})
    if (len(out) % 20) == 0:
        print("%d done, %.0fs" % (len(out), time.time() - t0), flush=True)

json.dump(out, open(os.path.join(ROOT, 'output/ocrcmp_results.json'), 'w',
                    encoding='utf-8'), ensure_ascii=False, indent=1)
print("ALL", len(out), "%.0fs" % (time.time() - t0))
