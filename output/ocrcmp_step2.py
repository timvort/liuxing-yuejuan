import json, re, os, collections, glob
d = json.load(open('dist/流星阅卷/data/subjects/英语/results.json', encoding='utf-8'))
cnt = collections.Counter()
for c in d['omr_results']:
    p = c['_img']
    parts = re.split(r'[\\/]', p)
    b = parts[-2]
    m = re.search(r'page_(\d+)\.jpg$', p)
    crop = os.path.join(os.path.dirname(p), 'sub_crops', 'card_%s_主观1.jpg' % m.group(1))
    cnt[(b, os.path.exists(crop))] += 1
print(cnt)
for bd in ['20261103_102753', '20261103_120247']:
    fs = glob.glob('dist/流星阅卷/data/scans/英语/%s/sub_crops/*.jpg' % bd)
    print(bd, collections.Counter(f.rsplit('_', 1)[-1].replace('.jpg', '') for f in fs))
