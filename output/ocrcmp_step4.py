# -*- coding: utf-8 -*-
"""差 -1.5 卡的单空归因 + 供报告的补充统计。"""
import json, collections
d = json.load(open('output/ocrcmp_results.json', encoding='utf-8'))
c1 = [r for r in d if r['ocr_score'] - (r['manual'] or 0) == -1.5]
print('差 -1.5 卡:', len(c1))
cnt = collections.Counter()
for r in c1:
    for q in range(56, 62):
        c = r['per_q'][str(q)]
        if not c['ok'] and c['norm']:
            cnt[q] += 1
        elif not c['ok'] and not c['norm']:
            cnt[('empty', q)] += 1
print('错空分布:', cnt.most_common())
# 教师口径样本：OCR 全对但涂<9
for r in d:
    if all(r['per_q'][str(q)]['ok'] for q in range(56, 62)) and r['manual'] != 9:
        print('全对但涂', r['manual'], r['student_no'], r['img'])
# per-card diff list for report
import statistics
diffs = [r['ocr_score'] - (r['manual'] or 0) for r in d]
print('平均差 %.2f 中位 %.2f' % (statistics.mean(diffs), statistics.median(diffs)))
