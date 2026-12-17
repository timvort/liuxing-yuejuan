# -*- coding: utf-8 -*-
"""对照统计：本地 OCR 分 vs 涂卡分（ocrcmp_results.json）。"""
import json, collections, statistics, os

d = json.load(open('output/ocrcmp_results.json', encoding='utf-8'))
rows = [r for r in d if 'error' not in r]
err = [r for r in d if 'error' in r]
print('cards:', len(rows), 'errors:', len(err))
for r in err[:5]:
    print('ERR', r)

diffs, exact, within = [], 0, 0
for r in rows:
    dv = r['ocr_score'] - (r['manual'] or 0)
    diffs.append(dv)
    if dv == 0:
        exact += 1
    if abs(dv) <= 1.5:
        within += 1
print('均值差 %.2f  中位差 %.2f  完全一致 %d/%d (%.1f%%)  ±1.5内 %d (%.1f%%)' % (
    statistics.mean(diffs), statistics.median(diffs), exact, len(rows),
    100*exact/len(rows), within, 100*within/len(rows)))
print('差值分布:', sorted(collections.Counter(diffs).items()))

# 逐空错误率
for q in range(56, 62):
    tot = ok = nonempty = matchpos = 0
    for r in rows:
        c = r['per_q'][str(q)]
        tot += 1
        if c['ok']:
            ok += 1
        if c['norm']:
            nonempty += 1
    print('Q%d: 判对 %d/%d (%.1f%%)  非空识别 %d (%.1f%%)' % (
        q, ok, tot, 100*ok/tot, nonempty, 100*nonempty/tot))

# 每卡判对空数 vs 涂卡分/1.5
mism = [r for r in rows if r['ocr_score'] != r['manual']]
print('\n不一致卡数:', len(mism))
mism.sort(key=lambda r: abs(r['ocr_score'] - r['manual']), reverse=True)
for r in mism[:12]:
    qs = ' '.join(f"{q}:{r['per_q'][str(q)]['raw']}{'√' if r['per_q'][str(q)]['ok'] else '×'}"
                  for q in range(56, 62))
    print(f"  {r['student_no']} OCR={r['ocr_score']} 涂={r['manual']}  {qs}")
    print(f"    {r['img']}")

# 典型误读：判错的格里 norm 与标答对比
print('\n判错格典型转录（前 40）：')
ANS = {56: 'without', 57: 'spiritual', 58: 'connects', 59: 'has been',
       60: 'caused', 61: 'shouldtake/took/take'}
n = 0
cnt = collections.Counter()
for r in rows:
    for q in range(56, 62):
        c = r['per_q'][str(q)]
        if not c['ok']:
            cnt[(q, c['norm'][:25] or '（空）')] += 1
for (q, norm), k in cnt.most_common(40):
    print(f"  Q{q} [{norm}] ×{k}  标答={ANS[q]}")
