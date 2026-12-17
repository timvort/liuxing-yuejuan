# -*- coding: utf-8 -*-
"""回归：启动后默认打开「标准答案」页。

跑法：
    venv-TIM-WORK/Scripts/python.exe output/test_default_tab.py
"""
import os
import sys
import tempfile
import tkinter as tk

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app import config as cfgmod  # noqa: E402
from app import gui as guimod  # noqa: E402

tmp = tempfile.mkdtemp(prefix="liuxing_default_tab_")
cfgmod.PROJECT_ROOT = tmp
cfgmod.DATA_ROOT = tmp

root = tk.Tk()
root.withdraw()
try:
    app = guimod.MainApp(root)
    labels = [app.nb.tab(t, "text") for t in app.nb.tabs()]
    current = app.nb.tab(app.nb.select(), "text")
    assert current == "标准答案", (
        "默认页签应为「标准答案」，实际 %r；全部页签=%r" % (current, labels))
    assert str(app.nb.select()) == str(app.tab_answer), (
        "nb.select() 应等于 tab_answer 控件")
    # 顺序不能被改动
    assert labels == ["答题卡模板", "标准答案", "试卷录入", "单科成绩",
                      "学情画像", "设置"], "页签顺序被改变：%r" % labels
    print("ALL PASS | 默认页签 =", current, "| 页签顺序 =", labels)
finally:
    root.destroy()
