# -*- coding: utf-8 -*-
"""v1.32.0 实批验证：用今天识别最多（>100 张）的批次验证两项改动。

1) 正答率：分母 = 本题作答人数 → 单选 A+B+C+D 合计 100%；
   多选按「整集合与标答全等」算正答率，不是得分率。
2) 异常卡重读：重号 / 主班之外单张班 → 多偏移重读 → 本班缺考号。

批次动态挑选（今天、图片数最多且 >100），不钉死目录名。
"""
import datetime
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app import card_reread, grading, omr  # noqa: E402
from app.config import load_config  # noqa: E402

FAILS = []


def expect(ok, msg):
    if not ok:
        FAILS.append(msg)
    print(("PASS  " if ok else "FAIL  ") + msg)


cfg = load_config()
paths = cfg.get("paths", {})
tpl_dir = paths.get("templates_dir") or os.path.join(ROOT, "templates")
# 源码 config 指向 scans/，但用户实际大批次在便携版 data/scans/
# ——两处都扫，按图片数择优（不钉死批次目录名）。
scan_roots = [paths.get("scans_dir") or os.path.join(ROOT, "scans"),
              os.path.join(ROOT, "dist", "流星阅卷", "data", "scans")]
today = datetime.date.today().strftime("%Y%m%d")

# ---- 1. 挑批次：今天、图片最多、>100 张（不用最新的 45 张批）----
cands = []
for scans_dir in scan_roots:
    if not os.path.isdir(scans_dir):
        continue
    for sub in sorted(os.listdir(scans_dir)):
        d0 = os.path.join(scans_dir, sub)
        if not os.path.isdir(d0):
            continue
        for batch in sorted(os.listdir(d0)):
            d = os.path.join(d0, batch)
            if not os.path.isdir(d) or not batch.startswith(today):
                continue
            n = len([f for f in os.listdir(d)
                     if f.lower().endswith((".jpg", ".jpeg", ".png"))])
            if n > 100:
                cands.append((n, d))
cands.sort(reverse=True)
expect(bool(cands), f"找到今天的 >100 张批次（候选 {[x[0] for x in cands]}）")
if not cands:
    sys.exit(1)
n_img, batch_dir = cands[0]
# batch_dir = <data_root>/scans/<学科>/<批次>
data_root = os.path.dirname(os.path.dirname(os.path.dirname(batch_dir)))
subjects_dir = os.path.join(data_root, "subjects")
roster_path = paths.get("roster_path")
if roster_path and not os.path.exists(roster_path):
    roster_path = os.path.join(os.path.dirname(subjects_dir), "名单模板.csv")
print(f"使用批次：{batch_dir}（{n_img} 张图）")

subject = os.path.basename(os.path.dirname(batch_dir))
tpl_path = os.path.join(tpl_dir, "物理课时练习卡.json")
if not os.path.exists(tpl_path):
    tpl_path = os.path.join(ROOT, "templates", "物理课时练习卡.json")
with open(tpl_path, encoding="utf-8") as f:
    tpl = json.load(f)
with open(os.path.join(subjects_dir, subject, "settings.json"),
          encoding="utf-8") as f:
    settings = json.load(f)
answer_key = settings["answer_key"]


class Roster:
    def __init__(self, path):
        from app.grading import Roster as _R
        self.rows = {}
        if path and os.path.exists(path):
            r = _R()
            r.load(path)
            self.rows = r.rows


roster = Roster(roster_path)
expect(bool(roster.rows), f"名单已加载（{len(roster.rows)} 人）")

# ---- 2. 真实识别整批 ----
imgs = sorted(os.path.join(batch_dir, f) for f in os.listdir(batch_dir)
              if f.lower().endswith((".jpg", ".jpeg", ".png")))
_cache = os.path.join(os.path.dirname(__file__), "_bigbatch_results_v1320.json")


def _load_cache():
    if not os.path.exists(_cache):
        return None
    try:
        with open(_cache, encoding="utf-8") as f:
            cache = json.load(f)
        if len(cache) == len(imgs) and all(
                os.path.basename((r or {}).get("_img", "")) ==
                os.path.basename(p) for r, p in zip(cache, imgs)):
            return cache
    except Exception:
        pass
    return None


_done = [0]


def _one(p):
    from app.image_prep import looks_color, dropout_red
    img = omr.load_image(p)
    d = bool(looks_color(img))
    if d:
        img = dropout_red(img)
    try:
        res = omr.recognize_card_autoflip(
            img, tpl, page_name=os.path.basename(p), read_subjective=False,
            dropout=d)
    except Exception as e:
        return {"student_no": "", "choices": {}, "choice_ambiguous": {},
                "_img": p, "flags": ["识别异常: %s" % e]}
    res["_img"] = p
    _done[0] += 1
    if _done[0] % 25 == 0:
        print(f"  …已识别 {_done[0]}/{len(imgs)}", flush=True)
    return res


results = _load_cache()
if results is not None:
    print(f"复用已识别缓存 {len(results)} 张（{_cache}）", flush=True)
else:
    print(f"识别 {len(imgs)} 张图（3 线程）…", flush=True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(_one, imgs))
    # 缓存只留需要的字段——recognize_card 结果里有整张网格的 ratios ndarray，
    # 全量落盘会写出 600MB 的 JSON（实测），既慢又没用。
    slim = [{k: r.get(k) for k in ("student_no", "choices",
                                   "choice_ambiguous", "flags", "_img")}
            for r in results]
    with open(_cache, "w", encoding="utf-8") as f:
        json.dump(slim, f, ensure_ascii=False)
n_with_no = sum(1 for r in results if r.get("student_no"))
print(f"识别完成：{n_with_no}/{len(results)} 张读出考号", flush=True)
expect(n_with_no > 100, f"这批确实 >100 张有效卡（读出考号 {n_with_no} 张）")

# ---- 3. 异常卡重读（真实图像）----
info = card_reread.analyze_targets(results, roster)
bad_before = sum(1 for r in results if r.get("student_no")
                 and r["student_no"] not in roster.rows)
print(f"主要班级={info['main_class'] or '(无班级)'}, "
      f"缺考 {len(info['absent'])} 人, 待核查 {len(info['targets'])} 张: "
      f"{ {i: info['targets'][i] for i in sorted(info['targets'])[:8]} }",
      flush=True)
# 优先挑学号「接近缺考号」的卡（最可能真读错），严格重读每张要跑
# 27 次网格采样 + 一次整卡识别，抽 12 张即可验证机制
def _dist(a, b):
    if len(a) != len(b):
        return 99
    return sum(x != y for x, y in zip(a, b))


ranked = sorted(
    info["targets"],
    key=lambda i: min([_dist(str(results[i].get("student_no") or ""), no)
                       for no in info["absent"]] or [99]))
chosen = ranked[:12]
print(f"抽样重读：{[results[i].get('student_no') for i in chosen]}",
      flush=True)
info2, changes, notes = card_reread.rerecognize_abnormal(
    results, roster, tpl, target_idxs=chosen)
print(f"重读结果：自动修正 {len(changes)} 张，人工提示 {len(notes)} 条",
      flush=True)
for c in changes:
    print(f"  第{c['idx']+1}张 {c['old'] or '空'} → {c['new']} "
          f"({c['reason']}), 证据 {c['debug'].get('orig_score')}→"
          f"{c['debug'].get('best_score')}")
n_bad = sum(1 for r in results if r.get("student_no")
            and r["student_no"] not in roster.rows)
expect(n_bad <= bad_before,
       f"名单外考号未增加（重读前 {bad_before} → 后 {n_bad}）")
expect(all(c["new"] in info["absent"] for c in changes),
       "所有自动改号都落在缺考号集合内")
dup = {}
for r in results:
    n = r.get("student_no")
    if n:
        dup[n] = dup.get(n, 0) + 1
new_ids = [c["new"] for c in changes]
expect(len(new_ids) == len(set(new_ids)),
       f"自动改号未引入新重号（{new_ids}）")

# ---- 4. 正答率核验（基于本批真实作答）----
students = []
for r in results:
    no = r.get("student_no")
    info_r = roster.rows.get(no) or {}
    students.append({
        "考号": no, "姓名": info_r.get("姓名", ""),
        "班级": info_r.get("班级", ""), "缺考": not no,
        "客观答案": r.get("choices") or {},
        "客观多涂": r.get("choice_ambiguous") or {},
        "总分": 0, "客观分": 0, "主观分": 0, "主观明细": {},
    })
qs = grading.per_question_stats([s for s in students if not s["缺考"]],
                                answer_key, sorted(int(q) for q in answer_key))
def _by_q(d, q):
    """题号键 int/str 兼容（存盘 JSON 会把 int 键变字符串）。"""
    if not d:
        return None
    v = d.get(q)
    return d.get(str(q)) if v is None else v


multi = [int(q) for q, a in answer_key.items() if len(str(a)) > 1]
single = [int(q) for q, a in answer_key.items() if len(str(a)) == 1]
print("逐题正答率：", {q: qs[q]["正答率"] for q in sorted(qs)})
for q in sorted(qs):
    exp = set(str(answer_key[str(q)]))
    answered = correct = 0
    for st in students:
        if st["缺考"]:
            continue
        amb = _by_q(st["客观多涂"], q)
        picked = set(map(str, amb)) if amb is not None else set(
            str(x) for x in str(_by_q(st["客观答案"], q) or "") if x)
        if not picked:
            continue
        answered += 1
        correct += (picked == exp)      # 整集合全等；部分给分不算答对
    want = round(100.0 * correct / answered, 1) if answered else 0.0
    expect(abs(qs[q]["正答率"] - want) < 0.11,
           f"第{q}题{'多选' if q in multi else '单选'}正答率=全等"
           f"{answered}人中{correct}人={want}%"
           f"（实得 {qs[q]['正答率']}%，不是得分率）")
for q in single:
    opt_keys = [k for k in qs[q] if k not in ("正答率", "答案")]
    s = sum(qs[q][o] for o in opt_keys)
    # 单选一题多涂的学生每个涂点都进选项列（判分按错），合计可能略超 100%
    expect(abs(s - 100.0) <= 1.5,
           f"单选第{q}题选项合计≈100%（实得 {round(s,1)}%）")

print()
if FAILS:
    print("FAIL %d 项" % len(FAILS))
    for f in FAILS:
        print("  - " + f)
    sys.exit(1)
print("ALL PASS（大批次实批验证）")
