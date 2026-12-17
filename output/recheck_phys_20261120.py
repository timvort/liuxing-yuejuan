# -*- coding: utf-8 -*-
"""2026-11-20 物理批「逐行补读」全批重识别。

只采纳客观分提高的记录（绝对安全，不引入降分），重算 students 与
report_stats 后原子写回。原始 results.json 先备份。
"""
import json
import os
import shutil
import sys
import time

ROOT = "C:/liuxing-yuejuan"
sys.path.insert(0, ROOT)
from app import grading, omr  # noqa: E402
from app.image_prep import looks_color, dropout_red  # noqa: E402

BASE = os.path.join(ROOT, "dist", "流星阅卷", "data")
SUBJ = os.path.join(BASE, "subjects", "物理")
RES = os.path.join(SUBJ, "results.json")
BAK = RES + ".bak-preRowRescue-20261120"
TPL_PATH = os.path.join(BASE, "templates", "物理课时练习卡.json")
SET_PATH = os.path.join(SUBJ, "settings.json")


def ikeys(d):
    return {int(k): v for k, v in (d or {}).items()}


def main():
    if not os.path.exists(BAK):
        shutil.copy2(RES, BAK)
        print("备份 →", BAK)
    else:
        print("备份已存在，不覆盖 →", BAK)

    # 始终以备份为原始基准：RES 可能已被上一次失败的重算写过。
    SRC = BAK if os.path.exists(BAK) else RES
    data = json.load(open(SRC, encoding="utf-8"))
    saved = data["omr_results"]
    students_old = data.get("students", [])
    stats_old = data.get("report_stats") or {}
    tpl = json.load(open(TPL_PATH, encoding="utf-8"))
    settings = json.load(open(SET_PATH, encoding="utf-8"))
    answer_key = ikeys(settings["answer_key"])
    segs = settings["objective_segments"]
    score_map = {q: float(sg["pts"])
                 for sg in segs for q in range(int(sg["start"]), int(sg["end"]) + 1)}
    multi_set = {q for sg in segs if sg.get("type") == "多选"
                 for q in range(int(sg["start"]), int(sg["end"]) + 1)}
    partial_map = {q: float(sg.get("partial", 0.0))
                   for sg in segs if sg.get("type") == "多选"
                   for q in range(int(sg["start"]), int(sg["end"]) + 1)}
    roster = {st["考号"]: {"姓名": st.get("姓名", ""), "班级": st.get("班级", "")}
              for st in students_old}
    roster_obj = grading.Roster()
    roster_obj.rows = roster

    def obj_score(r):
        return grading.objective_score(
            ikeys(r.get("choices")), answer_key, tpl,
            score_map=score_map, ambiguous=ikeys(r.get("choice_ambiguous")),
            multi_set=multi_set, partial_map=partial_map)[0]

    CACHE = RES + ".adopted_cache.json"
    if os.path.exists(CACHE):
        cached = json.load(open(CACHE, encoding="utf-8"))
        adopted, gains, unchanged = (cached["adopted"], cached["gains"],
                                     cached["unchanged"])
        print("复用上次识别缓存：%d 张，采纳提分 %d" % (len(adopted), len(gains)))
        t0 = time.time()
    else:
        adopted, gains, unchanged = [], [], 0
        t0 = time.time()
        for i, old in enumerate(saved):
            path = old.get("_img")
            if not path or not os.path.exists(path):
                adopted.append(old)
                unchanged += 1
                continue
            img = omr.load_image(path)
            drop = looks_color(img)
            if drop:
                img = dropout_red(img)
            fresh = omr.recognize_card_autoflip(
                img, tpl, page_name=os.path.basename(path),
                read_subjective=False, dropout=drop, segments=segs,
                faint_fallback=True, sub_ids=set(), stripes_fix=True)
            fresh["_img"] = path
            old_s, new_s = obj_score(old), obj_score(fresh)
            if new_s > old_s:
                adopted.append(fresh)
                gains.append((old.get("student_no"), old_s, new_s,
                              sorted(set(fresh.get("flags", []))
                                     - set(old.get("flags", [])))))
            else:
                adopted.append(old)
                unchanged += 1
            if (i + 1) % 20 == 0:
                print("  已识别 %d/%d，采纳提分 %d，用时 %.0fs" %
                      (i + 1, len(saved), len(gains), time.time() - t0), flush=True)
        with open(CACHE, "w", encoding="utf-8") as f:
            json.dump({"adopted": adopted, "gains": gains,
                       "unchanged": unchanged}, f, ensure_ascii=False, default=str)
        print("识别缓存已写入 →", CACHE)

    # 老坑：JSON 存档的 choices/choice_ambiguous 是字符串题号键，
    # compute_all 按 int 键取值 → 全取空、客观分暴跌。必须先归一化。
    from app.subjects import _normalize_results
    adopted = _normalize_results(adopted)

    overrides = data.get("overrides", {})
    students, _ = grading.compute_all(
        adopted, tpl, answer_key, roster=roster_obj, grade_subjective=True,
        score_map=score_map, multi_set=multi_set, partial_map=partial_map)
    # 与界面一致：人工覆盖优先生效
    for st in students:
        ov = overrides.get(st["考号"])
        if ov:
            if "客观分" in ov:
                st["客观分"] = ov["客观分"]
            if "主观分" in ov:
                st["主观分"] = ov["主观分"]
            st["总分"] = round(st["客观分"] + st["主观分"], 1)

    # 自检：students 客观分必须与逐生 obj_score 完全一致（老坑防回归）
    bad = [(st["考号"], st["客观分"], obj_score(adopted[i]))
           for i, st in enumerate(students)
           if abs(st["客观分"] - obj_score(adopted[i])) > 0.01]
    if bad:
        raise RuntimeError("算分口径不一致，前 3 例：%s" % bad[:3])
    print("算分自检通过：%d 名学生客观分与逐生判分一致" % len(students))

    counted = [s for s in students if not s.get("缺考")]
    stats = grading.compute_report_stats(
        counted, answer_key, grade_subjective=True,
        full_score=stats_old.get("full_score"),
        roster=roster_obj,
        sub_cols=(stats_old.get("all") or {}).get("sub_cols"),
        q_opts=None)
    stats["layout"] = 4

    out = {"omr_results": adopted, "overrides": overrides,
           "students": students, "report_stats": stats}
    tmp = RES + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, default=str)
    os.replace(tmp, RES)

    print("\n=== 重算结果 ===")
    print("总卡数 %d，采纳提分 %d，保持原读数 %d" %
          (len(saved), len(gains), unchanged))
    for no, a, b, flags in gains:
        print("  %s 客观分 %s → %s | 新增旗标: %s" %
              (no, a, b, "; ".join(f[:30] for f in flags[:2])))
    old_avg = sum(s["客观分"] for s in students_old) / max(1, len(students_old))
    new_avg = sum(s["客观分"] for s in students) / max(1, len(students))
    print("客观分均分 %.2f → %.2f" % (old_avg, new_avg))
    print("用时 %.0fs，结果已写入 %s" % (time.time() - t0, RES))


if __name__ == "__main__":
    main()
