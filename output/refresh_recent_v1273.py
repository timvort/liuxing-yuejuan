# -*- coding: utf-8 -*-
"""v1.27.3 修复后重跑最近几次扫描（用户指令：最近几次扫描的都跑一遍）。

① 「物理」学科在册的 88 张卡（引用 20261028_154303 批原图）逐张用当前
   代码重新识别——参数与 GUI 完全同源（dropout=True、segments=[(1,3)]、
   faint_fallback=True、sub_ids=None、stripes_fix=True、前缀 00064 注入），
   人工补录的考号按「重新识别此卡」同款逻辑保留；重算 students +
   report_stats 并落盘（先备份 results.json）。
② 其余 4 批（081016/103003/105234/105316）不在学科数据里，只重放出
   报告（名单核对/异常旗标），供决定要不要导入。
"""
import os
import sys
import io
import json
import shutil
import datetime
from collections import Counter

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
import cv2
from app import omr, grading
from app import template as tmpl
from app.subjects import SubjectStore

DATA = os.path.join("dist", "流星阅卷", "data")
SCANS = os.path.join(DATA, "scans", "物理")


def rd(p):
    return cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_COLOR)


def roster_prefix(rows):
    nos = [n for n in rows if n.isdigit()]
    pre = os.path.commonprefix(nos) if len(nos) >= 5 else ""
    return pre if 2 <= len(pre) < max(len(n) for n in nos) else ""


def report_batch(tpl, batch, pages, roster):
    cnt = Counter()
    dups = Counter()
    flag_pages = Counter()
    for i in pages:
        pg = "page_%03d" % i
        p = os.path.join(SCANS, batch, pg + ".jpg")
        if not os.path.exists(p):
            cnt["缺图"] += 1
            continue
        img = rd(p)
        dropout_i = False            # 存档 JPG 已是去红底 R 通道图
        res = omr.recognize_card_autoflip(
            img, tpl, page_name=pg, read_subjective=True, dropout=True,
            segments=[(1, 3)], faint_fallback=True, sub_ids=None,
            stripes_fix=True)
        no = str(res.get("student_no", "") or "")
        if not no:
            cnt["空考号"] += 1
        elif no in roster:
            cnt["在名单"] += 1
        else:
            cnt["不在名单"] += 1
        dups[no] += 1
        for f in res.get("flags", []):
            if "骑线" in f:
                flag_pages["考号骑线/偏淡"] += 1
            elif "重涂" in f:
                flag_pages["考号重涂"] += 1
            elif "前缀" in f:
                flag_pages["前缀校验不符"] += 1
            elif "主观" in f and ("未识别" in f or "兜底" in f or "重涂" in f):
                flag_pages["主观分需核对"] += 1
    rep = {k: v for k, v in cnt.items()}
    rep["重复考号"] = sum(1 for n, c in dups.items() if c > 1 and n)
    rep.update(flag_pages)
    return rep


def main():
    store = SubjectStore(DATA)
    name = "物理"
    st = store.load_settings(name)
    results_path = store.results_path(name)

    # ---- 备份 ----
    bak = results_path + ".bak-" + datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    shutil.copy2(results_path, bak)
    print(f"已备份: {bak}")

    d = json.load(open(results_path, encoding="utf-8"))
    omr_results = d["omr_results"]
    overrides = d.get("overrides") or {}

    tpl = tmpl.load_template(os.path.join(DATA, "templates",
                                          st.get("template", "通用课时练习卡.json")))
    roster = grading.Roster()
    roster.load(os.path.join(DATA, "名单模板.csv"))
    prefix = roster_prefix(roster.rows)
    tpl["student_no_prefix"] = prefix
    print(f"前缀免识别: {prefix!r}（名单公共前缀）")

    ak = {int(k): v for k, v in (st.get("answer_key") or {}).items()}
    score_map, multi_set, partial_map = grading.objective_from_segments(
        st.get("objective_segments") or [])
    full_score = sum(score_map.values()) + sum(
        float(v) for v in (tpl.get("score_scheme", {})
                           .get("subjective_max", {}) or {}).values())
    print(f"标答 {len(ak)} 题 | 满分 {full_score}")

    # ---- ① 在册 88 张逐张重识别（与 GUI「重新识别此卡」同款保补录逻辑）----
    changed_no, changed_sub = [], []
    for idx, res in enumerate(omr_results):
        img_path = res.get("_img", "")
        img = rd(img_path)
        new = omr.recognize_card_autoflip(
            img, tpl, page_name=os.path.basename(img_path)[:-4],
            read_subjective=True, dropout=True, segments=[(1, 3)],
            faint_fallback=True, sub_ids=None, stripes_fix=True)
        manual = [f for f in res.get("flags", []) if "人工补录" in f]
        if manual and new.get("student_no") != res.get("student_no"):
            new["student_no"] = res["student_no"]
            new["flags"] = [f for f in new.get("flags", [])
                            if "考号未涂" not in f] + manual
        new["_img"] = img_path
        old_no = str(res.get("student_no", "") or "")
        new_no = str(new.get("student_no", "") or "")
        if old_no != new_no:
            changed_no.append((idx, old_no, new_no))
        so, sn = res.get("sub_scores") or {}, new.get("sub_scores") or {}
        for sid in set(so) | set(sn):
            if so.get(sid) != sn.get(sid):
                changed_sub.append((idx, os.path.basename(img_path), sid,
                                    so.get(sid), sn.get(sid)))
        omr_results[idx] = new

    students, _detail = grading.compute_all(
        omr_results, tpl, ak, roster, grade_subjective=True,
        score_map=score_map, sub_max_map={}, multi_set=multi_set,
        partial_map=partial_map)
    for s in students:
        ov = overrides.get(s["考号"])
        if ov:
            if "客观分" in ov:
                s["客观分"] = ov["客观分"]
            if "主观分" in ov:
                s["主观分"] = ov["主观分"]
            s["总分"] = round(s["客观分"] + s["主观分"], 1)
    report_stats = grading.compute_report_stats(
        students, ak, grade_subjective=True, full_score=full_score,
        roster=roster)

    # 落盘（students 剔 _omr，与 GUI _sanitize 一致）
    saved_students = [{k: v for k, v in s.items() if k != "_omr"}
                      for s in students]
    saved_omr = [{k: v for k, v in r.items() if k != "_omr"}
                 for r in omr_results]
    store.save_results(name, saved_omr, overrides, saved_students,
                       report_stats)
    print(f"已落盘: {results_path}（{len(saved_omr)} 条）")

    print(f"\n== 在册数据重识别变化 ==")
    print(f"考号变化 {len(changed_no)} 处:")
    for idx, o, n in changed_no:
        print(f"  #{idx + 1}: {o!r}({roster.rows.get(o, {}).get('姓名', '?') if o else '?'})"
              f" -> {n!r}({roster.rows.get(n, {}).get('姓名', '?') if n else '?'})")
    print(f"主观分变化 {len(changed_sub)} 处:")
    for idx, pg, sid, a, b in changed_sub:
        print(f"  {pg} {sid}: {a} -> {b}")
    qs = report_stats["all"]["qstats"]
    print(f"正答率（随盘统计）: {qs}")

    # ---- ② 其余批次重放报告 ----
    print(f"\n== 其余批次重放报告（不导入学科，仅识别统计）==")
    for batch, n in (("20261028_081016", 86), ("20261028_103003", 108),
                     ("20261028_105234", 3), ("20261028_105316", 26)):
        rep = report_batch(tpl, batch, range(1, n + 1), roster.rows)
        print(f"  {batch}: " + " | ".join(f"{k}={v}" for k, v in rep.items()))


if __name__ == "__main__":
    main()
