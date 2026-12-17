# -*- coding: utf-8 -*-
"""v2.4.0 回归：标答表选项小方块，点方块即选（画布版）。

用户要求：「ABCD 是一个个的小选项块，选中之后效果也很明显」。
测试：最小化构建 → 4 列方块 → 真实鼠标事件点 A 取消、点 C 录入、
点 B 多选（方块填充青绿=选中/白=未选）→ 标答含 E 自动扩 5 列可点。
"""
import os
import sys

import tkinter as tk
from tkinter import ttk

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app import gui as guimod  # noqa: E402
from app import theme  # noqa: E402

FAILS = []


def expect(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


root = tk.Tk()
root.title("test")
root.geometry("900x400+10+10")
app = guimod.MainApp.__new__(guimod.MainApp)      # 不跑完整 __init__
app.answer_key = {1: "A", 2: "BD", 3: "C", 4: "A"}
app.template = None                                # _ans_nopts 兜底 A-D
app.roster = None
app._ans_opt_cols = []
app._ans_rows = []
app.ans_canvas = None
app.ans_head = None
app._ans_chip_rects = {}
app.root = root
app._log = lambda msg: None
app._save_answer_key = lambda: None
app._current_objective = lambda: ({1: 1.0, 2: 1.0, 3: 1.0, 4: 1.0},
                                  {2}, {})
app.ans_frm = ttk.Frame(root)
app.ans_frm.pack(fill="both", expand=True)

app._refresh_answer_table()
root.deiconify()
root.update()

n = len(app._ans_opt_cols)
expect(n == 4, f"默认 4 个选项列（实际 {n}）")


def fill(q, L):
    rect = app._ans_chip_rects[(q, L)]
    return app.ans_canvas.itemcget(rect, "fill")


expect(fill(1, "A") == theme.ACCENT and fill(1, "B") == theme.BG,
       "第 1 题 A 方块选中（青绿）、B 未选（白底）")
expect(fill(2, "B") == theme.ACCENT and fill(2, "D") == theme.ACCENT
       and fill(2, "A") == theme.BG and fill(2, "C") == theme.BG,
       "第 2 题多选 BD 两方块高亮")
expect(app._ans_rows[1][1] == "BD", f"第 2 题标答列显示 BD（{app._ans_rows[1]}）")


def click(q, L):
    rect = app._ans_chip_rects[(q, L)]
    b = app.ans_canvas.bbox(rect)
    assert b, "找不到方块 %s%s" % (q, L)
    app.ans_canvas.event_generate(
        "<Button-1>", x=(b[0] + b[2]) // 2, y=(b[1] + b[3]) // 2)
    root.update()


# 第 1 题：点 A（已选）取消 → 空；再点 C → C；再点 B → BC
click(1, "A")
expect(app.answer_key.get(1) is None,
       f"点击已选方块取消 → 标答清空（{app.answer_key.get(1)!r}）")
click(1, "C")
expect(app.answer_key.get(1) == "C", "点 C 方块录入 → C")
click(1, "B")
expect(app.answer_key.get(1) == "BC", "多选点多个 → BC")
expect(fill(1, "B") == theme.ACCENT and fill(1, "C") == theme.ACCENT
       and fill(1, "A") == theme.BG,
       "多选时两方块同步高亮")
expect(app._ans_rows[0][1] == "BC", f"标答列同步 BC（{app._ans_rows[0]}）")

# 标答出现 E → 表格扩到 5 列，E 方块可点
app.answer_key[5] = "E"
app._refresh_answer_table()
root.update()
expect(len(app._ans_opt_cols) == 5, "标答含 E 扩到 5 列")
expect(fill(5, "E") == theme.ACCENT, "第 5 题 E 方块高亮")
click(5, "E")
expect(app.answer_key.get(5) is None, "点 E 方块取消 → 第 5 题清空")

root.destroy()
print("----")
if FAILS:
    print("FAIL %d 项" % len(FAILS))
    sys.exit(1)
print("全部通过")
