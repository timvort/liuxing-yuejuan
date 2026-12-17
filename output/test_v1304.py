# -*- coding: utf-8 -*-
"""v1.30.4 回归：扫描识别并行化 + 主观题逐题改分 + 补录考号前缀兜底。

跑法：venv-TIM-WORK/Scripts/python.exe output/test_v1304.py
真 MainApp 链路（同 test_problem_v1301 的最小注入法）：
  1) _apply_score_fix 各题分写回 sub_scores → 求和/总分/Z 列口径；
  2) 各题分改动清旧「主观总分」覆盖；只改总分仍走 overrides（旧口径）；
  3) 改完 subjects.save_results → load_results 重启口径不丢；
  4) _NoFixDialog 前缀兜底预填（00064）。
"""
import os
import sys
import json
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

FAILS = []


def expect(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


from vutil import v_at_least  # noqa: E402
from app import __version__  # noqa: E402
expect(v_at_least(__version__, "1.30.11"),
           f"版本号 = 1.30.11（实际 {__version__}）")

import tkinter as tk  # noqa: E402
from tkinter import ttk  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from app import grading  # noqa: E402
from app.gui import MainApp, _NoFixDialog, _FixDialog  # noqa: E402
from app.subjects import SubjectStore  # noqa: E402

# ---- 合成最小模板/结果：两道主观题（涂卡分数条口径）----
TPL = {
    "name": "测试卡", "pages": 1,
    "grids": {"choices": {"origin_x": 100, "origin_y": 100, "step_x": 40,
                          "step_y": 40, "radius": 12, "rows": 5, "cols": 4,
                          "options": ["A", "B", "C", "D"],
                          "fill_threshold": 0.45, "_pixel_mode": True}},
    "score_scheme": {"subjective_max": {"主观1": 10, "主观2": 10}},
}
ANS = {1: "A", 2: "B", 3: "C", 4: "D", 5: "A"}


class _Roster:
    rows = {"0001": {"姓名": "甲", "班级": "01班"}}

    def get(self, no):
        return self.rows.get(no, {})


def omr(no):
    return {"student_no": no,
            "choices": {1: "A", 2: "B", 3: "C", 4: "D", 5: "A"},
            "choice_ambiguous": {}, "low_confidence": [],
            "sub_scores": {"主观1": 6}, "sub_ambiguous": {}, "flags": [],
            "_img": ""}


root = tk.Tk()
root.withdraw()
try:
    app = MainApp.__new__(MainApp)
    app.root = root
    app.template = TPL
    app.answer_key = ANS
    app.roster = _Roster()
    app.overrides = {}
    app.students = []
    app.report_stats = None
    app.omr_results = []
    app._llm_used = lambda: False
    app.subjective_mode = tk.StringVar(value="omr")
    app.subject_name = "测试科"
    app._exam_tag = lambda: "t1"
    app._log = lambda *a, **k: None
    app._save_subject_state = lambda: None
    app._refresh_class_tree = lambda: None
    app._record_objective_portrait = lambda: 0
    app._matrix_qnos = lambda: []
    app._build_result_tree = lambda qnos: None
    app._no_hint = lambda *a, **k: ""
    app._answer_matrix = lambda omr_, qnos=None, **k: ([], [])
    app._row_img = {}
    app._res_iid = {}
    app._batch_pages = []
    app._graded_sub_cols = lambda: []
    app._q_declared_opts = lambda: {}
    app._current_objective = lambda: ({q: 3.0 for q in ANS}, set(), {})
    app._current_sub_max_map = lambda: {}
    app._full_score = lambda: 30.0
    nb_scores = tk.Frame(root)
    app.tree = ttk.Treeview(nb_scores, columns=("c",), show="headings")
    app.cfg = {"stats": {}}
    app.exam_subj = tk.StringVar()
    app.exam_proj = tk.StringVar()
    app._sub_keys = lambda: ["主观1", "主观2"]

    res = omr("0001")
    app.omr_results = [res]
    app._process_results(app.omr_results)
    st = app.students[0]
    expect(st["主观分"] == 6.0,
           f"初始 主观1=6 主观2=未识别 → 主观分 6（实际 {st['主观分']}）")

    # 1) 逐题改分：主观1=8、主观2=9 → 求和 17，覆盖表里不留主观总分
    dlg = SimpleNamespace(obj=st["客观分"], sub_vals={"主观1": 8.0, "主观2": 9.0},
                          sub_total=None, sub=17.0)
    app._apply_score_fix("0001", res, dlg)
    st = app.students[0]
    expect(res.get("sub_scores") == {"主观1": 8.0, "主观2": 9.0},
           f"各题分写回 sub_scores（实际 {res.get('sub_scores')}）")
    expect(st["主观分"] == 17.0 and st["总分"] == round(st["客观分"] + 17.0, 1),
           f"主观分按各题求和 17（实际 {st['主观分']}）、总分联动")
    expect("主观分" not in (app.overrides.get("0001") or {}),
           f"改各题分后旧「主观总分」覆盖被清（overrides={app.overrides}）")

    # 2) 清除一题分（空框）→ sub_scores 移除、求和回落
    dlg = SimpleNamespace(obj=st["客观分"], sub_vals={"主观1": None, "主观2": 9.0},
                          sub_total=None, sub=9.0)
    app._apply_score_fix("0001", res, dlg)
    expect(res.get("sub_scores") == {"主观2": 9.0},
           f"空框清除主观1（实际 {res.get('sub_scores')}）")
    expect(app.students[0]["主观分"] == 9.0,
           f"主观分回落 9（实际 {app.students[0]['主观分']}）")

    # 3) 只改主观总分、各题框保持预填值（不动各题）→ 走 overrides（旧口径）
    dlg = SimpleNamespace(obj=st["客观分"], sub_vals={"主观1": None, "主观2": 9.0},
                          sub_total=13.5, sub=13.5)
    app._apply_score_fix("0001", res, dlg)
    st = app.students[0]
    expect(app.overrides.get("0001", {}).get("主观分") == 13.5,
           f"只改总分 → overrides 主观分 13.5（实际 {app.overrides}）")
    expect((res.get("sub_scores") or {}) == {"主观2": 9.0},
           f"总分框不动各题 sub_scores（实际 {res.get('sub_scores')}）")
    expect(st["主观分"] == 13.5, f"主观分显示 13.5（实际 {st['主观分']}）")

    # 3b) 空框=清除该题分：主观2 清空且总分框没填 → 按各题分优先
    dlg = SimpleNamespace(obj=st["客观分"], sub_vals={"主观1": None, "主观2": None},
                          sub_total=None, sub=0.0)
    app._apply_score_fix("0001", res, dlg)
    expect((res.get("sub_scores") or {}) == {} and
           app.students[0]["主观分"] == 0.0,
           f"空框清除主观2、求和回落 0（实际 {res.get('sub_scores')}，"
           f"{app.students[0]['主观分']}）")

    # 4) 改回各题分 → 总分覆盖被清，求和重新生效
    dlg = SimpleNamespace(obj=st["客观分"], sub_vals={"主观1": 4.0, "主观2": 5.0},
                          sub_total=None, sub=9.0)
    app._apply_score_fix("0001", res, dlg)
    expect("主观分" not in app.overrides.get("0001", {}),
           "此前总分覆盖被清（各题求和重新生效）")
    expect(app.students[0]["主观分"] == 9.0,
           f"主观分=4+5=9（实际 {app.students[0]['主观分']}）")

    # 5) 重启口径：save_results → load_results，各题分/覆盖原样
    with tempfile.TemporaryDirectory() as td:
        store = SubjectStore(td)
        from app.gui import MainApp as _M
        jres = _M._jsonable_results([res])
        jstu = _M._jsonable_students(app.students)
        store.save_results("测试科", jres, app.overrides,
                           students=jstu, report_stats=None)
        r2, ov2, stu2, _ = store.load_results("测试科")
        expect((r2[0].get("sub_scores") or {}) == {"主观1": 4.0, "主观2": 5.0},
               f"重启后各题分还在（实际 {r2[0].get('sub_scores')}）")
        expect(ov2 == app.overrides,
               f"重启后 overrides 一致（{ov2} vs {app.overrides}）")
        r2[0]["_omr"] = r2[0]
        st2 = grading.compute_student(r2[0], TPL, ANS, _Roster(),
                                      grade_subjective=True,
                                      score_map={q: 3.0 for q in ANS})
        expect(st2["主观分"] == 9.0,
               f"重启重算主观分仍 9（实际 {st2['主观分']}）")

    # 6) _NoFixDialog 前缀兜底预填：old 空 + 前缀 00064 → 输入框 00064 且尾段全选
    try:
        dlg = _NoFixDialog(root, "", None, None, _Roster(), 9, "00064", taken={})
        expect(dlg.var.get() == "00064",
               f"补录框预填前缀 00064（实际 「{dlg.var.get()}」）")
        dlg.destroy()
    except Exception as e:
        expect(False, f"_NoFixDialog 前缀预填异常：{e}")

    # 7) _FixDialog 逐题框装配（不点确定，只看结构）
    try:
        d2 = _FixDialog(root, "0001", 15.0, 6.0,
                        sub_items=[("主观1", 6), ("主观2", None)])
        expect(len(d2.sub_entries) == 2, "_FixDialog 出主观1/主观2 两个逐题框")
        expect(d2.sub_entries[0][1].get() == "6"
               and d2.sub_entries[1][1].get() == "",
               "逐题框预填：主观1=6、主观2 空（未识别）")
        d2.destroy()
    except Exception as e:
        expect(False, f"_FixDialog 装配异常：{e}")

    # 8) 识别提速（v1.30.4）：_pctl85 与 np.percentile 等价（同线性插值）
    import numpy as np  # noqa: E402
    from app import omr as _omr  # noqa: E402
    rng = np.random.default_rng(7)
    worst = max(abs(_omr._pctl85(v) - float(np.percentile(v, 85)))
                for v in (rng.uniform(0, 255, size=int(n))
                          for n in rng.integers(2, 400, size=500)))
    expect(worst < 1e-9, f"_pctl85 ≡ np.percentile（最大差 {worst:.1e}）")
    g = np.full((60, 60), 220, np.uint8)
    g[25:35, 25:35] = 60   # 模拟一个涂点
    r1 = _omr._bubble_ratio(g, 30, 30, 10)
    expect(0.3 < r1 <= 1.0, f"_bubble_ratio 涂点比例合理（{r1:.2f}）")
    _omr._RING_MASK_CACHE.clear()
    r2 = _omr._bubble_ratio(g, 30, 30, 10)
    expect(r1 == r2, "掩膜缓存前后结果一致")
finally:
    root.destroy()

print()
if FAILS:
    print(f"FAILED {len(FAILS)} 项")
    sys.exit(1)
print("ALL PASS")
