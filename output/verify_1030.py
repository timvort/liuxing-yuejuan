# 复核 10:30 批（20261028_103003，108 页）识别质量：用当前代码重放
import sys, os, json, time, csv
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np, cv2
from concurrent.futures import ThreadPoolExecutor, as_completed
from app import omr

BASE = r'dist\流星阅卷\data'
SCAN = os.path.join(BASE, r'scans\物理\20261028_103003')
tpl = json.load(open(os.path.join(BASE, r'templates\通用课时练习卡.json'), encoding='utf-8'))

roster = set()
with open(os.path.join(BASE, '名单模板.csv'), encoding='utf-8-sig') as f:
    for row in csv.DictReader(f):
        v = (row.get('学号') or '').strip()
        if v:
            roster.add(v)


def rd(p):
    return cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_COLOR)


pages = sorted(f for f in os.listdir(SCAN) if f.endswith('.jpg'))
print('pages:', len(pages), flush=True)


def one(i):
    fp = os.path.join(SCAN, pages[i])
    img = rd(fp)
    res = omr.recognize_card_autoflip(
        img, tpl, page_name=pages[i], read_subjective=True,
        dropout=True, segments=set(range(1, 11)), faint_fallback=True)
    return i, res


out = []
t0 = time.time()
with ThreadPoolExecutor(max_workers=3) as pool:
    futs = [pool.submit(one, i) for i in range(len(pages))]
    for k, fut in enumerate(as_completed(futs), 1):
        i, res = fut.result()
        out.append((i, res))
        if k % 20 == 0:
            print('  %d/%d %.0fs' % (k, len(pages), time.time() - t0), flush=True)
out.sort()
json.dump([{'page': pages[i], 'no': r.get('student_no', ''),
            'flags': r.get('flags', []),
            'sub': r.get('sub_scores'),
            'choices': r.get('choices')} for i, r in out],
          open(r'output\verify_1030.json', 'w', encoding='utf-8'),
          ensure_ascii=False)

recs = [r for _, r in out]
n9 = sum(1 for r in recs if len(r.get('student_no', '')) == 9)
nmatch = sum(1 for r in recs if r.get('student_no', '') in roster)
nflag = sum(1 for r in recs if r.get('flags'))
print('=== 汇总 ===')
print('总页数 %d | 9位考号 %d | 在名单 %d | 未在名单/空 %d | 带旗标 %d'
      % (len(recs), n9, nmatch, len(recs) - nmatch, nflag))
print('=== 问题卡明细 ===')
for i, r in out:
    no = r.get('student_no', '')
    bad = (not no) or (no not in roster) or r.get('flags')
    if bad:
        print(pages[i], repr(no), 'roster' if no in roster else 'NOT-IN',
              r.get('flags'))
