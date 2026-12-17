# -*- coding: utf-8 -*-
"""v1.28.0 回归：单科成绩页版式调整。

用户要求：①「单科成绩」页底部说明框删掉、空间留给打印预览；②说明里
适合的内容挪到「标准答案」区（工作流/学科独立），其余进「使用说明书」；
③软件默认最大化打开。
"""
import os
import sys

import tkinter as tk
from tkinter import ttk

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app import gui as guimod  # noqa: E402

FAILS = []


def expect(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


root = tk.Tk()
root.withdraw()
app = guimod.MainApp.__new__(guimod.MainApp)
app.tab_report = ttk.Frame(root)
app.tab_report.pack(fill="both", expand=True)
app._build_report_tab()
root.update()

lfs = [w for w in app.tab_report.winfo_children()
       if isinstance(w, ttk.LabelFrame)]
texts = [str(lf.cget("text")) for lf in lfs]
expect("说明" not in texts, f"「说明」框已删（现存 LabelFrame：{texts}）")
expect(app.preview_stats.cget("text") == "",
       "preview_stats 默认空串（不占说明位）")
# 核对表/预览控件仍在（打印预览继续用）
expect(app.preview_tree is not None and app._prev_frm is not None,
       "核对表与预览容器健在")

# 使用说明书文件：挪进去的打印/版式/Excel 内容在
mpath = os.path.join(ROOT, "使用说明.txt")
expect(os.path.exists(mpath), "使用说明.txt 存在")
if os.path.exists(mpath):
    s = open(mpath, encoding="utf-8").read()
    for kw in ("页面设置", "一页四块", "Excel 成绩单", "打印预览"):
        expect(kw in s, f"使用说明书含「{kw}」")

# 源码级检查：工作流提示在标准答案区、启动 zoomed
src = open(os.path.join(ROOT, "app", "gui.py"), encoding="utf-8").read()
i_ans = src.find("def _build_answer_tab")
i_rep = src.find("def _build_report_tab")
i_wf = src.find("工作流（同阅卷精灵）：选学科")
expect(i_ans != -1 and i_ans < i_wf < i_rep,
       "工作流提示位于标准答案页构建函数内")
expect('self.root.state("zoomed")' in src, "启动默认最大化（zoomed）")
expect("使用说明.txt" in open(os.path.join(ROOT, "build_exe.py"),
                             encoding="utf-8").read(),
       "build_exe.py 会随包同步使用说明.txt")

root.destroy()
print("----")
if FAILS:
    print("FAIL %d 项" % len(FAILS))
    sys.exit(1)
print("全部通过")
