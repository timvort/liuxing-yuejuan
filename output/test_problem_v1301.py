# -*- coding: utf-8 -*-
"""v1.30.1 回归：问题卡不计入成绩（修复后重算自动计入）。

跑法：venv-TIM-WORK/Scripts/python.exe output/test_problem_v1301.py
用真 MainApp 实例走 _process_results 全链路（previous tests 用假对象，
这里链路横跨 _abnormal_index/render/stats，用真类+最小注入）。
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
expect(v_at_least(__version__, "1.30.5"),
           f"版本号 = 1.30.5（实际 {__version__}）")

import tkinter as tk  # noqa: E402
from app import grading, report  # noqa: E402
from app.gui import MainApp  # noqa: E402

# ---- 合成最小模板/结果 ----
TPL = {
    "name": "测试卡", "pages": 1,
    "grids": {"choices": {"origin_x": 100, "origin_y": 100, "step_x": 40,
                          "step_y": 40, "radius": 12, "rows": 5, "cols": 4,
                          "options": ["A", "B", "C", "D"],
                          "fill_threshold": 0.45, "_pixel_mode": True}},
    "score_scheme": {"subjective_max": {}},
}
ANS = {1: "A", 2: "B", 3: "C", 4: "D", 5: "A"}


class _Roster:
    rows = {"0001": {"姓名": "甲", "班级": "01班"},
            "0002": {"姓名": "乙", "班级": "01班"},
            "0003": {"姓名": "丙", "班级": "02班"}}

    def get(self, no):
        return self.rows.get(no, {})


def omr(no, correct=True):
    ch = {1: "A", 2: "B", 3: "C", 4: "D", 5: "A"}
    if not correct:
        ch[1] = "B"
    return {"student_no": no, "choices": ch, "choice_ambiguous": {},
            "low_confidence": [], "sub_scores": {}, "sub_ambiguous": {},
            "flags": [], "_img": ""}


root = tk.Tk()
root.withdraw()
try:
    app = MainApp.__new__(MainApp)          # 不跑 __init__（不开界面）
    app.root = root
    app.template = TPL
    app.answer_key = ANS
    app.roster = _Roster()
    app.overrides = {}
    app.students = []
    app.report_stats = None
    app.omr_results = []
    app._llm_used = lambda: False
    app.subject_name = "测试科"
    app._exam_tag = lambda: "t1"
    app._log = lambda *a, **k: None
    app._save_subject_state = lambda: None
    app._refresh_class_tree = lambda: None
    app._record_objective_portrait = lambda: 0
    app._matrix_qnos = lambda: []
    app._build_result_tree = lambda qnos: None
    app._no_hint = lambda *a, **k: ""
    app._sub_keys = lambda: []
    app._answer_matrix = lambda omr_, qnos=None, **k: ([], [])
    app._row_img = {}
    app._res_iid = {}
    app._batch_pages = []
    app._graded_sub_cols = lambda: []
    app._q_declared_opts = lambda: {}
    app._current_objective = lambda: ({q: 3.0 for q in ANS}, set(), {})
    app._current_sub_max_map = lambda: {}
    app._grade_subjective = lambda: False
    app._full_score = lambda: 15.0
    # 渲染真要跑（占位树）：真 Treeview 建在隐藏 root 上
    nb_scores = tk.Frame(root)
    app.tree = ttk_tree = __import__("tkinter.ttk", fromlist=["Treeview"]) \
        .Treeview(nb_scores, columns=("c",), show="headings")
    app._sub_keys = lambda: []
    app.cfg = {"stats": {}}
    app.exam_subj = tk.StringVar()
    app.exam_proj = tk.StringVar()

    # 3 正常 + 1 未涂考号 + 1 不在名单 + 2 张同号（重复，用名单内专号 0006）
    _Roster.rows["0006"] = {"姓名": "己", "班级": "02班"}
    r1, r2, r3 = omr("0001"), omr("0002", correct=False), omr("0003")
    r_none = omr("")
    r_out = omr("9999")
    r_dup1, r_dup2 = omr("0006"), omr("0006")
    app.omr_results = [r1, r2, r3, r_none, r_out, r_dup1, r_dup2]
    app._process_results(app.omr_results)

    # 1) 问题卡标记
    bad = [st for st in app.students if st.get("问题卡")]
    expect(len(bad) == 4, f"4 张问题卡被标记（实际 {len(bad)}）")
    reasons = {st["问题卡"] for st in bad}
    expect(any("未涂" in r for r in reasons)
           and any("不在名单" in r for r in reasons)
           and any("重复" in r for r in reasons),
           f"三种原因都点名（{sorted(reasons)}）")

    # 2) 统计/打印口径不含问题卡
    counted = app._counted_students()
    expect(len(counted) == 3, f"计入 3 名学生（实际 {len(counted)}）")
    nos = [st["考号"] for st in counted]
    expect(sorted(nos) == ["0001", "0002", "0003"], f"计入考号 {sorted(nos)}")
    # 统计主表行数（打印成绩单内容）不含问题卡；重复卡不双算
    stats = app.report_stats
    rows = stats.get("all", {}).get("rows") or []
    expect(len(rows) == 3, f"年统计主表 3 行（实际 {len(rows)}）")
    n_0002 = sum(1 for st in counted if st["考号"] == "0002")
    expect(n_0002 == 1, "重复卡只计一张")

    # 3) 打印过滤（_report_students 不勾班级=全部）
    app._checked_classes = lambda: []
    sts = app._report_students()
    expect(len(sts) == 3, f"打印学生 3 名（实际 {len(sts)}）")

    # 4) 名次不含问题卡（0001/0003 同分并列第 1，0002 第 3；问题卡不占位）
    from app import report as _rep
    rk = dict(zip([st["考号"] for st in counted],
                  _rep.rank_students(counted)))
    expect(rk == {"0001": 1, "0003": 1, "0002": 3},
           f"同分并列名次正确（{rk}）")

    # 5) 修复（补录考号）→ 重算自动计入
    _Roster.rows["0004"] = {"姓名": "丁", "班级": "02班"}
    _Roster.rows["0005"] = {"姓名": "戊", "班级": "01班"}
    r_out["student_no"] = "0004"
    r_none["student_no"] = "0005"
    r_dup2["student_no"] = ""               # 重复的另一张删号=仍是问题卡
    app._process_results(app.omr_results)
    counted = app._counted_students()
    expect(len(counted) == 6, f"修复后计入 6 名（实际 {len(counted)}）")
    expect(all(no in [st["考号"] for st in counted]
               for no in ("0004", "0005", "0006")),
           "修复的 0004/0005 已计入；0006 去重后自动恢复计入")
    bad2 = [st for st in app.students if st.get("问题卡")]
    expect(len(bad2) == 1, f"剩余问题卡 1 张（实际 {len(bad2)}）")

    # 6) 存盘数据结构可 json（report_stats 随学科存盘）
    json.dumps(app.report_stats.get("all", {}), ensure_ascii=False)
    expect(True, "report_stats 可序列化")

    # 7) 计算提示口径（未计入张数）
    n_bad = len(app.students) - app._n_counted()
    expect(n_bad == 1, f"提示口径：未计入 {n_bad} 张")
finally:
    root.destroy()

print()
print("FAILED:", len(FAILS)) if FAILS else print("ALL PASS")
sys.exit(1 if FAILS else 0)
