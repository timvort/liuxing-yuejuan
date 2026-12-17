# -*- coding: utf-8 -*-
"""v1.26.1 录入可靠性测试（用户 10-25 晚实测反馈三问题）。

1) 主观分实时回填：_llm_grade_done 找行改按 结果dict→行iid 映射
   （旧写法实时行是自动 iid + 批内局部下标错位，Z 列从不更新）；
2) 扫描实时行当场显示客观分（纯查表，不排名不算统计）；
3) 「清除录入数据」可靠化：确认框显示真实条数（重启后结果表为空也
   不再显示"0 条"）、存档删不掉时覆写空档、成功有弹窗反馈；
4) 开始扫描时已有数据 → 问清 追加/清除后录入/取消（防重复录入）；
5) subjects.clear_results 删除失败回退覆写空结构。

用法：python output/test_v1261.py
"""
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.subjects import SubjectStore  # noqa: E402


def expect(cond, msg):
    if not cond:
        raise AssertionError(msg)
    print("  ✓", msg)


def test_clear_results_robust():
    print("-- clear_results 删不掉时覆写空档 --")
    tmp = tempfile.mkdtemp(prefix="v1261_store_")
    try:
        s = SubjectStore(tmp)
        s.save_results("物理",
                       [{"student_no": "001", "choices": {1: "A"},
                         "flags": []}], {})
        p = s.results_path("物理")
        expect(os.path.exists(p), "先存一份录入数据")
        s.clear_results("物理")
        expect(not os.path.exists(p), "正常删除：文件移除")
        # 模拟文件被占用删不掉：os.remove 抛 PermissionError
        s.save_results("物理",
                       [{"student_no": "001", "choices": {1: "A"},
                         "flags": []}], {})
        import app.subjects as subjmod
        orig_remove = subjmod.os.remove
        state = {"first": True}

        def fake_remove(path):
            if state["first"]:
                state["first"] = False
                raise PermissionError(f"模拟文件被占用: {path}")
            return orig_remove(path)

        subjmod.os.remove = fake_remove
        try:
            s.clear_results("物理")
        finally:
            subjmod.os.remove = orig_remove
        expect(os.path.exists(p), "删除失败时文件仍在（覆写兜底路径）")
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        expect(d.get("omr_results") == [] and d.get("overrides") == {},
               "覆写为空结构（旧数据不再能复活）")
        r, ov, _st, _rs = s.load_results("物理")
        expect(r == [] and ov == {}, "覆写后读盘为空")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_gui():
    print("-- GUI 端到端（隔离数据目录）--")
    tmp = tempfile.mkdtemp(prefix="v1261_gui_")
    import app.config as cfgmod
    old_root = cfgmod.PROJECT_ROOT
    cfgmod.PROJECT_ROOT = tmp
    with open(os.path.join(tmp, "config.json"), "w", encoding="utf-8") as f:
        json.dump({"scan": {"objective_segments": [
            {"start": 1, "end": 10, "type": "多选", "pts": 5.0,
             "partial": 3.0}]}}, f, ensure_ascii=True)
    import tkinter as tk
    from app import gui as guimod
    calls = {"log": []}

    def fake_log(self, msg):
        calls["log"].append(msg)

    mb_backup = {}
    mb_calls = {}
    for fn in ("askyesno", "askyesnocancel", "showinfo", "showwarning",
               "showerror"):
        mb_backup[fn] = getattr(guimod.messagebox, fn)

        def mk(fname):
            def _f(*a, **k):
                mb_calls.setdefault(fname, []).append((a, k))
                return mb_returns.get(fname, True)
            return _f
        setattr(guimod.messagebox, fn, mk(fn))
    mb_returns = {}

    old_log = guimod.MainApp._log
    guimod.MainApp._log = fake_log
    root = tk.Tk()
    root.withdraw()
    app = None
    try:
        app = guimod.MainApp(root)
        # 最小模板：1 道主观题（Z1 列），客观题分段 1-10 已从配置载入
        app.template = {"grids": {"choices": []},
                        "sub_score_grids": {"主观1": {}},
                        "score_scheme": {}}
        app.answer_key = {1: "A"}
        # --- 3) 清除录入数据：重启后（表空）也显示真实条数且真清除 ---
        app.omr_results = [
            {"student_no": "000641901", "choices": {1: "A"}, "flags": [],
             "_img": "x:\\nope1.jpg"},
            {"student_no": "000641902", "choices": {1: "B"}, "flags": [],
             "_img": "x:\\nope2.jpg"}]
        app._save_subject_state()
        rj = os.path.join(tmp, "subjects", "未分科", "results.json")
        expect(os.path.exists(rj), "录入数据已存盘")
        app.clear_scan_data()
        ask_args = [a for a, _k in mb_calls.get("askyesno", [])]
        expect(ask_args and "2 条" in ask_args[0][1],
               f"确认框显示真实条数（表空时也一样）：{ask_args[0][1][:40]}…")
        expect(app.omr_results == [] and app.students == [],
               "内存录入数据已清空")
        gone = (not os.path.exists(rj)) or (
            json.load(open(rj, encoding="utf-8")).get("omr_results") == [])
        expect(gone, "学科存档已清除（删除或覆写为空）")
        expect(any("已清除" in str(a[1]) for a, _k in
                   mb_calls.get("showinfo", [])),
               "清除成功有弹窗反馈")
        # 重启模拟：新实例读不到旧数据（不会复活）
        app._on_close()
        root2 = tk.Tk()
        root2.withdraw()
        app2 = guimod.MainApp(root2)
        expect(app2.omr_results == [], "重启后旧数据不复活")
        app2.template = app.template
        app2.answer_key = {1: "A"}
        app = app2
        root = root2

        # --- 2) 实时行当场显示客观分 ---
        res = {"student_no": "000641901", "choices": {1: "A", 2: "B"},
               "choice_ambiguous": {}, "flags": [], "_img": "x:\\a1.jpg",
               "sub_scores": {"主观1": None}}
        app._insert_live_row(res, 1)
        iid = app._res_iid.get(id(res))
        expect(iid and app.tree.exists(iid), "实时行已登记 行映射")
        vals = app.tree.item(iid, "values")
        expect(str(vals[3]) == "5.0",
               f"客观分列当场显示 5.0（实际 {vals[3]}）")
        zk = f"Z{app._sub_keys().index('主观1') + 1}"
        expect(str(app.tree.set(iid, zk)) == "—", "批改前 Z 列显示 —")

        # --- 1) 主观分批改完成实时回填 Z 列 ---
        app._llm_batches[1] = {"total": 1, "done": 0,
                               "subject": app.subject_name, "list": [res],
                               "cards": [], "results": [res], "tokens": 0,
                               "failed": 0, "t0": 0, "ts": "00:00:00"}
        item = {"kind": "grade", "batch": 1, "subject": app.subject_name,
                "results_list": [res], "res": res,
                "items": [{"sid": "主观1", "path": "x:\\crop.jpg",
                           "q_text": "主观1", "max": 25, "rubric": ""}],
                "secs": 1.0, "tokens": 10, "model": "mock"}
        app._llm_grade_done(item, [{"score": 18, "comment": "不错"}])
        expect(str(app.tree.set(iid, zk)) == "18",
               f"批改完成 Z 列实时变 18（实际 {app.tree.set(iid, zk)}）")
        expect(res["sub_scores"]["主观1"] == 18, "分数写进识别结果")

        # 旧数据在前时下标错位也找得到行（回归保护：走 fallback 分支）
        app.omr_results = [{"student_no": "OLD", "flags": []}, res]
        app._llm_grade_done(item, [{"score": 19, "comment": "再批"}])
        expect(str(app.tree.set(iid, zk)) == "19",
               "批改行查找不再依赖批内局部下标")

        # --- 4) 开始扫描时已有数据 → 追加/清除后录入/取消 ---
        started = []
        old_thread = guimod.threading.Thread

        class _FakeThread:
            def __init__(self, target=None, args=(), daemon=False, name=None):
                started.append(target)

            def start(self):
                pass

        guimod.threading.Thread = _FakeThread
        try:
            def _reset():
                app._scanning = False      # 假线程不清标志，手动复位

            mb_returns["askyesnocancel"] = None      # 取消
            _reset()
            app.scan_and_recognize()
            expect(not started, "选「取消」不启动扫描")
            mb_returns["askyesnocancel"] = True      # 清除后录入
            app.omr_results = [{"student_no": "OLD", "flags": []}]
            _reset()
            app.scan_and_recognize()
            expect(app.omr_results == [],
                   "选「是」= 清除旧数据后再扫（防重复录入）")
            mb_returns["askyesnocancel"] = False     # 追加
            app.omr_results = [{"student_no": "OLD", "flags": []}]
            _reset()
            app.scan_and_recognize()
            expect(len(app.omr_results) == 1 and started,
                   "选「否」= 保留旧数据，扫描照常启动")
            # 没有旧数据时不弹三选一，直接扫
            app.omr_results = []
            n_before = len(mb_calls.get("askyesnocancel", []))
            _reset()
            app.scan_and_recognize()
            expect(len(mb_calls.get("askyesnocancel", [])) == n_before,
                   "无旧数据时不弹「已有录入数据」框")
        finally:
            guimod.threading.Thread = old_thread

        # --- 5) 智能阅失分分析指路提示（v1.27.1：功能 v1.22.0 已有，
        #        在计算完成弹窗里提示入口，用户才发现不了）---
        old_proc = app._process_results
        app._process_results = lambda results: None
        app.omr_results = [{"student_no": "1", "flags": []}]
        app.students = [{"考号": "1", "姓名": "甲", "班级": "19班",
                         "客观分": 5, "主观分": 6, "总分": 11, "flags": [],
                         "主观评语": {"主观1": "评语"}}]
        app.cfg.pop("print", None)
        app.calculate_scores()
        info_texts = [a[1] for a, _k in mb_calls.get("showinfo", [])]
        expect(any("失分点" in t and "页面设置" in t for t in info_texts),
               "用了智能阅且开关未开 → 计算完成提示里指路失分分析")
        app.cfg["print"] = {"llm_advice": True}
        n_before = len(mb_calls.get("showinfo", []))
        app.calculate_scores()
        new_texts = [a[1] for a, _k in mb_calls.get("showinfo", [])][n_before:]
        expect(all("失分分析" not in t for t in new_texts),
               "开关已开 → 不重复提示")
        app.cfg["print"] = {"llm_advice": False}
        app.students = [{"考号": "2", "姓名": "乙", "班级": "19班",
                         "客观分": 5, "主观分": 0, "总分": 5, "flags": [],
                         "主观评语": {}}]
        n_before = len(mb_calls.get("showinfo", []))
        app.calculate_scores()
        new_texts = [a[1] for a, _k in mb_calls.get("showinfo", [])][n_before:]
        expect(all("失分分析" not in t for t in new_texts),
               "没用智能阅 → 不提示")
        app._process_results = old_proc

        # --- 6) 单实例互斥（fail-open：首次拿到返回 True）---
        expect(guimod._acquire_single_instance() in (True, False),
               "单实例互斥函数可调用（不阻塞启动）")
        print("✅ v1.26.1 全部通过")
    finally:
        try:
            app._on_close()
        except Exception:
            pass
        try:
            root.destroy()
        except Exception:
            pass
        guimod.MainApp._log = old_log
        for fn, fbak in mb_backup.items():
            setattr(guimod.messagebox, fn, fbak)
        cfgmod.PROJECT_ROOT = old_root
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    test_clear_results_robust()
    test_gui()
