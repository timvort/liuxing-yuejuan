# -*- coding: utf-8 -*-
"""v1.27.4 回归：标答表按客观题分段列出全部题目（应用设置即出题，点选录答案）。

此前 _refresh_answer_table 只渲染已填答案的题——新卷配好分段点「应用设置」
后表格仍空白，只能先手输/扫描。修复后应立即列出分段内全部题号。
v2.4.0：表格由 Treeview 改为画布小方块，行数据看 _ans_rows，选项状态看
_ans_chip_rects 里的方块填充色。

运行：python output/test_ans_table_v1274.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tkinter as tk
from tkinter import ttk

from app import theme
from app.gui import MainApp as App


def make_stub(segments, answer_key):
    """不跑 App.__init__（会枚举扫描仪/加载数据），只挂标答表用到的方法与属性。"""
    root = tk.Tk()
    root.withdraw()
    s = App.__new__(App)
    s.root = root
    s.ans_frm = ttk.Frame(root)
    s.ans_frm.pack()
    s.ans_canvas = None
    s.ans_head = None
    s._ans_chip_rects = {}
    s._ans_rows = []
    s._ans_opt_cols = []
    s.template = None
    s.answer_key = dict(answer_key)
    s.obj_segments = list(segments)
    s._log = lambda *_a: None
    s._save_answer_key = lambda: None
    return s


def rows_of(s):
    return list(s._ans_rows)


def chip_fill(s, q, letter):
    rect = s._ans_chip_rects[(q, letter)]
    return s.ans_canvas.itemcget(rect, "fill")


def test_segments_list_all_questions():
    """配好分段（1-11 多选 4 分部分 2）+ 无答案 → 应用后立即列出 11 行。"""
    s = make_stub([{"start": 1, "end": 11, "type": "多选",
                    "pts": 4.0, "partial": 2.0}], {})
    s._refresh_answer_table()
    rows = rows_of(s)
    assert len(rows) == 11, "应列出分段内全部 11 题，实际 %d" % len(rows)
    assert [r[0] for r in rows] == list(range(1, 12))
    for q, ans, pts, typ in rows:
        assert typ == "多选" and pts == "4" and ans == "", (q, ans, pts, typ)
    # 4 个选项方块都在，且全部未选中（白底）
    for L in "ABCD":
        assert chip_fill(s, 1, L) == theme.BG, L
    print("PASS  分段应用后立即列出全部题目")


def test_toggle_chips_updates_row():
    """点选逻辑：_ans_toggle(1,'A')、_ans_toggle(1,'C') → 标答 AC，两方块高亮。"""
    s = make_stub([{"start": 1, "end": 11, "type": "多选",
                    "pts": 4.0, "partial": 2.0}], {})
    s._refresh_answer_table()
    s._ans_toggle(1, "A")
    s._ans_toggle(1, "C")
    assert s.answer_key.get(1) == "AC", s.answer_key
    assert rows_of(s)[0][1] == "AC"
    assert chip_fill(s, 1, "A") == theme.ACCENT
    assert chip_fill(s, 1, "C") == theme.ACCENT
    assert chip_fill(s, 1, "B") == theme.BG
    assert chip_fill(s, 1, "D") == theme.BG
    # 取消 C：回到单选 A，C 方块恢复白底
    s._ans_toggle(1, "C")
    assert s.answer_key.get(1) == "A"
    assert rows_of(s)[0][1] == "A"
    assert chip_fill(s, 1, "C") == theme.BG
    print("PASS  点选/取消在未填行生效（方块高亮同步）")


def test_union_with_existing_answers():
    """分段 1-5 + 已有散答案 8、3 → 列出 1-8 并集且有序。"""
    s = make_stub([{"start": 1, "end": 5, "type": "单选",
                    "pts": 3.0, "partial": 0}], {8: "B", 3: "A"})
    s._refresh_answer_table()
    qs = [r[0] for r in rows_of(s)]
    assert qs == [1, 2, 3, 4, 5, 8], qs
    print("PASS  分段与已有答案取并集")


def test_empty_segments_old_behavior():
    """无分段、无答案 → 空表（与旧版一致，不炸）。"""
    s = make_stub([], {})
    s._refresh_answer_table()
    assert len(rows_of(s)) == 0
    print("PASS  无分段时保持旧行为")


def main():
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
    print("\n%d/%d passed" % (len(fns), len(fns)))


if __name__ == "__main__":
    main()
