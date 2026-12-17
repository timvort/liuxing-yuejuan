# -*- coding: utf-8 -*-
import json, collections
d = json.load(open('output/ocrcmp_results.json', encoding='utf-8'))
blank_hi, ocr_gt, ocr_lt, ocr_eq = [], [], [], []
for r in d:
    nonempty = sum(1 for q in range(56, 62) if r['per_q'][str(q)]['norm'])
    dv = r['ocr_score'] - (r['manual'] or 0)
    if dv == 0:
        ocr_eq.append(r)
    elif nonempty == 0 and dv < 0:
        blank_hi.append(r)
    elif dv > 0:
        ocr_gt.append(r)
    else:
        ocr_lt.append(r)
print('完全一致 %d；空白卡但涂高分 %d；OCR>涂 %d；OCR<涂(有字) %d' % (
    len(ocr_eq), len(blank_hi), len(ocr_gt), len(ocr_lt)))
print('空白卡涂分分布:', sorted(collections.Counter(
    r['manual'] for r in blank_hi).items()))
print('OCR>涂 卡的涂分分布:', sorted(collections.Counter(
    r['manual'] for r in ocr_gt).items()))
# 涂分中不在分数条标签上的异常值（8.0 等）
odd = [r for r in d if r['manual'] not in
       (15, 13.5, 12, 10.5, 9, 7.5, 6, 4.5, 3, 1.5, 0, None)]
print('涂分非法值卡:', [(r['student_no'], r['manual']) for r in odd])
