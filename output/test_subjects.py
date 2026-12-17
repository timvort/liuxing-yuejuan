# -*- coding: utf-8 -*-
"""学科功能测试（阅卷精灵式按科目独立保存）。

1) SubjectStore 单元测试（设置/录入数据读写、按学科清除、目录枚举）；
2) GUI 端到端：隔离数据目录里启动主界面 → 旧答案迁移 → 切换学科
   （答案/设置/录入数据各自独立）→ 重启恢复 → 「清除录入数据」只清当前学科。

用法：python output/test_subjects.py
"""
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.subjects import SubjectStore, SUBJECT_PRESETS, safe_name  # noqa: E402


def expect(cond, msg):
    if not cond:
        raise AssertionError(msg)
    print("  ✓", msg)


def test_store():
    print("-- SubjectStore 单元 --")
    tmp = tempfile.mkdtemp(prefix="subj_store_")
    try:
        s = SubjectStore(tmp)
        expect(not s.names(), "初始无学科目录")
        s.save_settings("物理", {"answer_key": {"1": "A"}, "objective_segments": [
            {"start": 1, "end": 10, "type": "多选", "pts": 5.0, "partial": 3.0}]})
        s.save_results("物理",
                       [{"student_no": "123", "choices": {1: "A"}, "flags": []}],
                       {"123": {"客观分": 5, "主观分": 0}})
        s.save_settings("数学", {"answer_key": {"1": "C"}})
        expect(sorted(s.names()) == ["数学", "物理"], "names() 列出已建学科")
        st = s.load_settings("物理")
        expect(st["answer_key"] == {"1": "A"} and st["objective_segments"][0]["pts"] == 5.0,
               "设置读写一致")
        r, ov, stu, _rs = s.load_results("物理")
        expect(r[0]["student_no"] == "123" and ov["123"]["客观分"] == 5,
               "录入数据（结果+人工修正）读写一致")
        expect(r[0]["choices"].get(1) == "A" and isinstance(r[0]["choices"], dict),
               "读盘后题号键归一为 int（v1.16.0 打印全 0 根因修复）")
        s.clear_results("物理")
        r2, ov2, _, _rs2 = s.load_results("物理")
        expect(r2 == [] and ov2 == {}, "clear_results 只清录入数据")
        expect(s.load_settings("物理").get("answer_key") == {"1": "A"},
               "清除后设置保留")
        expect(s.load_results("数学") == ([], {}, [], None), "其他学科不受影响")
        expect(safe_name('a/b\\c:d*e?f"g<h>i|j') == "a_b_c_d_e_f_g_h_i_j",
               "safe_name 过滤非法路径字符")
        expect(SUBJECT_PRESETS[0] == "未分科" and "物理" in SUBJECT_PRESETS,
               "学科预设含未分科/物理")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_gui():
    print("-- GUI 端到端（隔离数据目录）--")
    tmp = tempfile.mkdtemp(prefix="subj_gui_")
    # 隔离：把 config.PROJECT_ROOT 指到临时目录（gui 的学科根/配置/数据都随之隔离）
    import app.config as cfgmod
    old_root = cfgmod.PROJECT_ROOT
    cfgmod.PROJECT_ROOT = tmp
    # 模拟旧版配置（顶层答案 + 客观题分段），验证一次性迁移
    with open(os.path.join(tmp, "config.json"), "w", encoding="utf-8") as f:
        json.dump({"answer_key": {"1": "A", "2": "BD"},
                   "scan": {"objective_segments": [
                       {"start": 1, "end": 10, "type": "多选",
                        "pts": 5.0, "partial": 3.0}]}}, f, ensure_ascii=True)
    import tkinter as tk
    from app import gui as guimod
    # 弹窗自动确认（清数据确认框）
    mb_backup = {}
    for fn in ("askyesno", "showinfo", "showwarning", "showerror"):
        mb_backup[fn] = getattr(guimod.messagebox, fn)
        setattr(guimod.messagebox, fn, lambda *a, **k: True)
    root = tk.Tk()
    root.withdraw()
    app = None
    try:
        app = guimod.MainApp(root)
        expect(app.subject_name == "未分科", "启动进入默认学科「未分科」")
        expect(app.answer_key == {1: "A", 2: "BD"},
               "旧版顶层答案已迁移到「未分科」")
        expect(len(app.obj_segments) == 1 and app.obj_segments[0]["pts"] == 5.0,
               "旧版客观题分段已迁移")
        expect("物理" in app.ans_subj_combo["values"], "学科下拉含预设学科")
        app.answer_key = {1: "B"}
        app.omr_results = [
            {"student_no": "006420001", "choices": {1: "B"}, "flags": [],
             "choice_ambiguous": {}, "aligned": "NOT-JSONABLE"}]
        app.overrides = {"006420001": {"客观分": 5, "主观分": 2}}
        app._save_subject_state()
        p = os.path.join(tmp, "subjects", "未分科", "results.json")
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        expect("aligned" not in d["omr_results"][0], "存盘时剔除 aligned 图像字段")
        expect(d["overrides"]["006420001"]["客观分"] == 5, "人工修正随学科存盘")

        # 切到物理：应是一套全新空数据
        app.subject_var.set("物理")
        app._on_subject_selected()
        expect(app.subject_name == "物理", "切换到「物理」")
        expect(app.answer_key == {} and app.omr_results == [],
               "新学科答案/录入数据独立为空")
        expect(app.exam_subj.get() == "物理", "成绩单「科目」栏联动学科")
        # 物理录入两条 + 未分科一条，两科互不串
        app.answer_key = {1: "C"}
        app.omr_results = [
            {"student_no": "006420009", "choices": {1: "C"}, "flags": []},
            {"student_no": "006420010", "choices": {1: "A"}, "flags": []}]
        app._save_subject_state()

        app.subject_var.set("未分科")
        app._on_subject_selected()
        expect(app.answer_key == {1: "B"} and len(app.omr_results) == 1,
               "切回「未分科」恢复其答案与录入数据")

        app.subject_var.set("物理")
        app._on_subject_selected()
        expect(len(app.omr_results) == 2 and app.answer_key == {1: "C"},
               "再切「物理」恢复物理的两条录入数据")

        # 清除录入数据：只清当前学科（物理），未分科不动
        app.clear_scan_data()
        expect(app.omr_results == [] and not os.path.exists(
            os.path.join(tmp, "subjects", "物理", "results.json")),
            "清除只删当前学科（物理）的录入数据")
        _, ov2, _, _ = app.subjects.load_results("未分科")
        expect(ov2.get("006420001", {}).get("客观分") == 5,
               "其他学科（未分科）录入数据不受影响")

        # 重启恢复：新实例应回到上次学科（物理）且数据为清后状态
        app._on_close()
        root2 = tk.Tk()
        root2.withdraw()
        app2 = guimod.MainApp(root2)
        expect(app2.subject_name == "物理",
               "重启回到上次使用的学科（物理）")
        expect(app2.answer_key == {1: "C"} and app2.omr_results == [],
               "重启恢复该学科答案；录入数据保持已清空")
        app2._on_close()
        print("✅ 学科功能测试全部通过")
    finally:
        try:
            if app is not None and root.winfo_exists():
                root.destroy()
        except Exception:
            pass
        try:
            root.destroy()
        except Exception:
            pass
        for fn, fbak in mb_backup.items():
            setattr(guimod.messagebox, fn, fbak)
        cfgmod.PROJECT_ROOT = old_root
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    test_store()
    test_gui()
