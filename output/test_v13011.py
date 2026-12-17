# -*- coding: utf-8 -*-
"""v1.30.11 回归：试卷录入界面三项改进。

  1) 扫描设置行新增「计算成绩」按钮——与「单科成绩」页同一 calculate_scores
     链路（wiring 断言 + 完成提示语不再写死「下方」）。
  2) 结果表点列头排序：升序、同列再点反向、数值列「—」视为最小、
     字符串列按文本排、列头箭头、_batch_pages 按新顺序重建、
     _reset_sort_indicator 复位箭头（行 iid=row<i> 不变，定位不受影响）。
  3) 客观分格就地改分：_apply_obj_only_fix 写 overrides["客观分"]、
     v=None 清覆盖恢复识别值、零改动返回 False、无考号拒绝。

跑法：venv-TIM-WORK/Scripts/python.exe -X utf8 output/test_v13011.py
"""
import inspect
import os
import sys
import tempfile
from types import SimpleNamespace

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

from app import gui as guimod  # noqa: E402

# ---- 1) 扫描页「计算成绩」按钮 wiring ----
src = inspect.getsource(guimod.MainApp._build_scan_tab)
expect("text=\"计算成绩\"" in src.replace("'", '"')
       and "command=self.calculate_scores" in src,
       "扫描设置行有「计算成绩」按钮且接到 calculate_scores")
src_calc = inspect.getsource(guimod.MainApp.calculate_scores)
expect("「单科成绩」页" in src_calc and "可在下方" not in src_calc,
       "完成提示语指向「单科成绩」页（两页入口都成立）")

# ---- 2) 点列头排序 ----
import tkinter as tk
from tkinter import ttk  # noqa: E402
root = tk.Tk()
root.withdraw()

cols = ("考号", "姓名", "班级", "客观分", "Z1", "总分", "名次", "标记")
tree = ttk.Treeview(root, columns=cols, show="headings")
for c in cols:
    tree.heading(c, text=c,
                 command=lambda _c=c: guimod.MainApp._sort_results_by(_c))
rows = [
    ("row0", ("000641001", "张三", "1", 18, "—", 33, 3, "骑线旗标")),
    ("row1", ("000641002", "李四", "1", 20, 8, 40, 1, "")),
    ("row2", ("000641003", "王五", "2", "—", "—", 12, 5, "倒放180°")),
    ("row3", ("000641000", "赵六", "2", 15.5, 6, 27.5, 4, "")),
]
for iid, vals in rows:
    tree.insert("", "end", iid=iid, values=vals)

tmpd = tempfile.mkdtemp(prefix="lx_sort_")
imgs = {"row0": None,
        "row1": os.path.join(tmpd, "a.jpg"),
        "row2": os.path.join(tmpd, "b.jpg"),
        "row3": None}
for p in imgs.values():
    if p:
        open(p, "wb").write(b"jpg")

app = SimpleNamespace(
    tree=tree, _zcols=("Z1",), _sort_col=None, _sort_desc=False,
    _row_img={iid: p for iid, p in imgs.items() if p},
    _batch_pages=[],
)

# 2a) 客观分升序：「—」最小置顶，其余数值升序
guimod.MainApp._sort_results_by(app, "客观分")
order = [tree.set(i, "考号") for i in tree.get_children()]
expect(order == ["000641003", "000641000", "000641001", "000641002"],
       f"客观分升序（—最小置顶）: {order}")
expect(tree.heading("客观分")["text"] == "客观分 ▲"
       and tree.heading("考号")["text"] == "考号",
       "列头箭头：当前列 ▲、其余列无箭头")
# 行 iid 不变（定位链不受排序影响）
expect(tree.item("row2", "values")[0] == "000641003",
       "行 iid 不随排序改变（row2 仍是原卡）")

# 2b) 同列再点 → 降序
guimod.MainApp._sort_results_by(app, "客观分")
order = [tree.set(i, "客观分") for i in tree.get_children()]
expect(order == ["20", "18", "15.5", "—"],
       f"同列再点反向（降序，—殿后）: {order}")
expect(tree.heading("客观分")["text"] == "客观分 ▼", "降序箭头 ▼")

# 2c) 考号字符串列排序（与数值列不同路径）
guimod.MainApp._sort_results_by(app, "考号")
order = [tree.set(i, "考号") for i in tree.get_children()]
expect(order == sorted(order), f"考号按字符串升序: {order}")

# 2d) 排序后 _batch_pages 按新显示顺序重建（文件不在的行不进翻页）
guimod.MainApp._sort_results_by(app, "客观分")        # 回到升序
guimod.MainApp._sort_results_by(app, "客观分")        # 再降序 → row1,row0,row3,row2
order = [tree.set(i, "考号") for i in tree.get_children()]
expect(app._batch_pages == [imgs["row1"], imgs["row2"]],
       f"翻页列表按新顺序重建且跳过无图行: {order} → {app._batch_pages}")

# 2e) 复位箭头（重渲染共用）
guimod.MainApp._reset_sort_indicator(app)
expect(tree.heading("客观分")["text"] == "客观分"
       and app._sort_col is None, "复位：箭头清除、排序状态清空")

tree.destroy()

# ---- 3) 客观分就地改分落库 ----
calls = {"process": 0, "save": 0, "log": []}
app2 = SimpleNamespace(
    omr_results=[{"student_no": "000641943", "sub_scores": {}},
                 {"student_no": "000641944", "sub_scores": {}},
                 {"student_no": "", "sub_scores": {}}],
    overrides={},
    _process_results=lambda rs: calls.__setitem__(
        "process", calls["process"] + 1),
    _save_subject_state=lambda: calls.__setitem__("save", calls["save"] + 1),
    _log=lambda m: calls["log"].append(m),
)
ok = guimod.MainApp._apply_obj_only_fix(app2, 0, 19)
expect(ok and app2.overrides["000641943"]["客观分"] == 19,
       "客观分改分写入 overrides")
expect(calls["process"] == 1 and calls["save"] == 1, "重算+落盘各一次")

ok_same = guimod.MainApp._apply_obj_only_fix(app2, 0, 19)
expect(ok_same is False, "改成分=现值 → 返回 False（零改动）")

ok2 = guimod.MainApp._apply_obj_only_fix(app2, 0, None)
expect(ok2 and "客观分" not in app2.overrides.get("000641943", {}),
       "空白清覆盖 → 恢复识别计算值")

ok3 = guimod.MainApp._apply_obj_only_fix(app2, 1, None)
expect(ok3 is False, "本就无覆盖时清空 → 返回 False")

ok4 = guimod.MainApp._apply_obj_only_fix(app2, 2, 10)
expect(ok4 is False and app2.overrides.get("") is None,
       "考号未涂/未识别的卡拒绝改客观分")

root.destroy()

print()
if FAILS:
    print("FAIL %d 项:" % len(FAILS))
    for f in FAILS:
        print("  -", f)
    sys.exit(1)
print("ALL PASS")

import shutil  # noqa: E402
shutil.rmtree(tmpd, ignore_errors=True)
