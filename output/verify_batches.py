# 三批次验证：细补偿（投影法）后 89/86/108 张识别对比
import sys, os, json, time, csv
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np, cv2
from concurrent.futures import ThreadPoolExecutor, as_completed
from app import omr

BASE = r'dist\流星阅卷\data'
tpl = json.load(open(os.path.join(BASE, r'templates\通用课时练习卡.json'), encoding='utf-8'))
roster = set()
with open(os.path.join(BASE, '名单模板.csv'), encoding='utf-8-sig') as f:
    for row in csv.DictReader(f):
        v = (row.get('学号') or '').strip()
        if v:
            roster.add(v)


def rd(p):
    return cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_COLOR)


def run_batch(folder):
    scan = os.path.join(BASE, r'scans\物理', folder)
    pages = sorted(f for f in os.listdir(scan) if f.endswith('.jpg'))

    def one(i):
        img = rd(os.path.join(scan, pages[i]))
        return i, omr.recognize_card_autoflip(
            img, tpl, page_name=pages[i], read_subjective=True,
            dropout=True, segments=set(range(1, 11)), faint_fallback=True)

    out = [None] * len(pages)
    with ThreadPoolExecutor(max_workers=3) as pool:
        for i, r in pool.map(one, range(len(pages))):
            out[i] = r
    return pages, out


for folder in ['20261028_154303', '20261028_081016', '20261028_103003']:
    t0 = time.time()
    pages, out = run_batch(folder)
    nos = [r['student_no'] for r in out]
    cnt = {}
    for n in nos:
        cnt[n] = cnt.get(n, 0) + 1
    dups = {k: v for k, v in cnt.items() if v > 1 and k}
    notin = [(pages[i], n) for i, n in enumerate(nos) if n not in roster]
    print('%s: %d张 %.0fs | 不在名单 %d | 重复 %s'
          % (folder, len(pages), time.time() - t0, len(notin), dups or '无'),
          flush=True)
    for p, n in notin:
        print('   ', p, repr(n))
    if folder == '20261028_081016':
        ref = json.load(open(r'dist/流星阅卷/data/subjects/物理/results.json',
                             encoding='utf-8'))['omr_results']
        oldmap = {os.path.basename(r['_img']): r['student_no'] for r in ref}
        diff = [(pages[i], oldmap.get(pages[i]), r['student_no'])
                for i, r in enumerate(out)
                if r['student_no'] != oldmap.get(pages[i])]
        print('  与上午入库差异 %d 处: %s' % (len(diff), diff))
    json.dump([{'page': p, 'no': r['student_no'], 'flags': r['flags'],
                'sub': r['sub_scores'], 'choices': r['choices']}
               for p, r in zip(pages, out)],
              open(r'output\fineproj_%s.json' % folder, 'w', encoding='utf-8'),
              ensure_ascii=False)
print('ALL DONE')
