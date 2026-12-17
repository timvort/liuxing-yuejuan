# -*- coding: utf-8 -*-
"""英语卡主观分读数全链路诊断/回归基座。

以 recognize_card_pair 为黑盒（含去噪/对齐/归一/锚点/印刷套准全链路），
monkeypatch omr.read_digits_grid 抓取主观条每次采样的比例矩阵与判定，
输出每卡主观1/2/3 的读数、阈值、逐格比例。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np

import app.omr as omr

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BATCH = os.path.join(ROOT, "dist", "流星阅卷", "data", "scans",
                     "英语", "20261029_102756")
OUT = os.path.join(ROOT, "output", "diag_sub23")

_tpl = json.load(open(os.path.join(ROOT, "templates", "英语答题卡.json"),
                      encoding="utf-8"))
_sub_defs = {k: {kk: vv for kk, vv in v.items()}
             for k, v in _tpl["sub_score_grids"].items()}
CAPTURES = []          # [{sid, ratios[list], block_thr, out}]

_orig = omr.read_digits_grid


def _wrapped(gray, grid_def, *a, **kw):
    res, mat = _orig(gray, grid_def, *a, **kw)
    hit = None
    for sid, d in _sub_defs.items():
        # 印刷套准会平移 origin，改按签名（格数+标签）匹配
        if (d.get("cols") == grid_def.get("cols")
                and d.get("rows") == grid_def.get("rows")
                and d.get("page") == grid_def.get("page")
                and (d.get("value_labels") or [])[0]
                == (grid_def.get("value_labels") or ["?"])[0]):
            hit = sid
            break
    if hit:
        CAPTURES.append({"sid": hit,
                         "ratios": [list(map(float, r)) for r in
                                    np.atleast_2d(mat).reshape(
                                        int(grid_def.get("rows", 1)), -1)],
                         "out": res})
    return res, mat


def run_card(idx):
    """跑第 idx 张卡（1 基），返回 (结果dict, 抓取列表)。"""
    fp = os.path.join(BATCH, "page_%03d.jpg" % (2 * idx - 1))
    bp = os.path.join(BATCH, "page_%03d.jpg" % (2 * idx))
    front = omr.load_image(fp)
    back = omr.load_image(bp) if os.path.exists(bp) else None
    CAPTURES.clear()
    omr.read_digits_grid = _wrapped
    try:
        res = omr.recognize_card_pair(front, back, _tpl, mode="omr")
    finally:
        omr.read_digits_grid = _orig
    return res, list(CAPTURES)


if __name__ == "__main__":
    res_json = json.load(open(os.path.join(
        ROOT, "dist", "流星阅卷", "data", "subjects", "英语",
        "results.json"), encoding="utf-8"))["omr_results"]
    if len(sys.argv) > 1 and sys.argv[1] == "dump":
        out = []
        for i in range(1, len(res_json) + 1):
            res, caps = run_card(i)
            out.append({"card": i, "stu": res.get("student_no"),
                        "sub": res.get("sub_scores"), "flags": res.get("flags"),
                        "caps": caps})
            print(i, res.get("student_no"), res.get("sub_scores"),
                  res.get("flags"), flush=True)
        json.dump(out, open(os.path.join(OUT, "captures.json"), "w",
                            encoding="utf-8"), ensure_ascii=False)
        print("saved", os.path.join(OUT, "captures.json"))
        sys.exit(0)
    idxs = [int(x) for x in sys.argv[1:]] or list(
        range(1, len(res_json) + 1))
    for i in idxs:
        res, caps = run_card(i)
        ss = res.get("sub_scores") or {}
        print("card%-2d %s 存档=%s 复算=%s flags=%s" % (
            i, res.get("student_no"),
            {k: (res_json[i-1].get("sub_scores") or {}).get(k)
             for k in ("主观1", "主观2", "主观3")},
            {k: ss.get(k) for k in ("主观1", "主观2", "主观3")},
            res.get("flags")))
        for c in caps:
            rat = c["ratios"][0] if c["ratios"] else []
            labels = _sub_defs[c["sid"]]["value_labels"]
            tops = sorted(range(len(rat)), key=lambda j: -rat[j])[:4]
            print("    %s 顶格: %s" % (
                c["sid"],
                " ".join("%s=%.2f" % (labels[j] if j < len(labels) else j,
                                      rat[j]) for j in tops if rat[j] > 0.04)))
