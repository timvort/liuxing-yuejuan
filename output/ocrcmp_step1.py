import json, collections, re, os
d = json.load(open('dist/流星阅卷/data/subjects/英语/results.json', encoding='utf-8'))
omr = d['omr_results']
print('img sample:', repr(omr[0]['_img']))
parts = re.split(r'[\\/]', omr[0]['_img'])
print('parts:', parts)
batches = collections.Counter(re.split(r'[\\/]', c['_img'])[-2] for c in omr)
print('batches:', batches)
s1 = [c['sub_scores'].get('主观1') for c in omr]
have = [v for v in s1 if v is not None]
print('主观1 有分:', len(have), '缺分:', len(s1)-len(have))
print('分值分布:', sorted(collections.Counter(have).items()))
fl = collections.Counter()
for c in omr:
    fl[tuple(sorted(c.get('flags') or []))] += 1
print('flags:', fl.most_common(5))
print('essay_meta:', omr[0].get('essay_meta'))
print('essay_crops:', omr[0].get('essay_crops'))
