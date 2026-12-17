# -*- coding: utf-8 -*-
"""检查各 dist-data-backup-1025* 备份里 物理/results.json 的演变（排障用）。"""
import json
import os
import datetime
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def brief(path):
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except Exception as e:
        mt = datetime.datetime.fromtimestamp(os.path.getmtime(path))
        return f"PARSE FAIL({e}) mtime={mt:%m-%d %H:%M:%S}"
    omr = d.get("omr_results", [])
    nos = [str(r.get("student_no", "") or "") for r in omr]
    c = Counter(x for x in nos if x)
    dup = sum(v - 1 for v in c.values())
    batches = sorted({os.path.basename(os.path.dirname(r.get("_img") or "x\\y"))
                      for r in omr})
    mt = datetime.datetime.fromtimestamp(os.path.getmtime(path))
    subs = sum(1 for r in omr
               if any(v is not None for v in (r.get("sub_scores") or {}).values()))
    return (f"{len(omr)}条 students={len(d.get('students', []))} "
            f"dup={dup} 有主观分={subs} mtime={mt:%m-%d %H:%M:%S} "
            f"batches={batches}")


def main():
    cur = os.path.join(ROOT, "dist", "流星阅卷", "data", "subjects", "物理",
                       "results.json")
    if os.path.exists(cur):
        print(f"{'[current dist]':28s} {brief(cur)}")
    for name in sorted(os.listdir(ROOT)):
        if not name.startswith("dist-data-backup-1025"):
            continue
        p = os.path.join(ROOT, name, "subjects", "物理", "results.json")
        if os.path.exists(p):
            print(f"{name:28s} {brief(p)}")
        else:
            print(f"{name:28s} (无 物理/results.json)")


if __name__ == "__main__":
    main()
