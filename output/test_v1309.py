# -*- coding: utf-8 -*-
"""v1.30.9 回归：录入界面三项改进。

  1) 追加模式扫描不再另开新文件夹：_scan_worker 从既有录入结果的原图
     路径推导上一批文件夹、页号接续旧批最大页号（抽 _derive_append_dir
     可测函数）；无图/换考试（非追加）→ 新时间戳文件夹不变。
  2) 双击识别结果行 → 大图综合窗（_ImageViewer，改学号/改分数/删除本卡
     都在窗内）；无图退回原对话框流程。
  3) 主观分 Z 列单击就地改分：_apply_sub_only_fix 只动一个大题 sub_scores、
     清旧主观总分覆盖、重算落盘（_FixDialog 口径一致）。
  4) _delete_card 返回成功与否（预览窗删除本卡据此关窗）。

跑法：venv-TIM-WORK/Scripts/python.exe -X utf8 output/test_v1309.py
"""
import os
import sys
import tempfile
from types import SimpleNamespace
from unittest import mock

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

# ---- 1) 追加模式文件夹推导 ----
tmp = tempfile.mkdtemp(prefix="lx_append_")
scans_root = os.path.join(tmp, "scans", "物理")
batch = os.path.join(scans_root, "20261105_080236")
os.makedirs(os.path.join(batch, "page"), exist_ok=True)
for i in (1, 2, 3):
    open(os.path.join(batch, f"page_{i:03d}.jpg"), "wb").write(b"jpg")
app = SimpleNamespace(
    omr_results=[{"_img": os.path.join(batch, "page_001.jpg")}],
    cfg={"paths": {"scans_dir": os.path.join(tmp, "scans")}},
    subject_name="物理",
)
d, ps = guimod.MainApp._derive_append_dir(app)
expect(d == batch and ps == 3,
       f"追加推导：文件夹={os.path.basename(d) if d else None} 起始页={ps}")

# 图路径不存在（文件被清理）→ 不复用
app2 = SimpleNamespace(
    omr_results=[{"_img": os.path.join(tmp, "gone", "page_001.jpg")}],
    cfg=app.cfg, subject_name="物理")
d2, ps2 = guimod.MainApp._derive_append_dir(app2)
expect(d2 is None and ps2 == 0, "原图文件不在 → 不复用（新文件夹）")

# 空数据 → 不复用
app3 = SimpleNamespace(omr_results=[], cfg=app.cfg, subject_name="物理")
expect(guimod.MainApp._derive_append_dir(app3) == (None, 0), "空数据不复用")

# ---- 2) Z 列就地改分落库 ----
calls = {"process": 0, "save": 0, "log": []}
app4 = SimpleNamespace(
    omr_results=[{"student_no": "000641943", "sub_scores": {"主观1": 12}},
                 {"student_no": "000641944", "sub_scores": {}}],
    overrides={"000641943": {"客观分": 14, "主观分": 20}},
    _process_results=lambda rs: calls.__setitem__("process", calls["process"] + 1),
    _save_subject_state=lambda: calls.__setitem__("save", calls["save"] + 1),
    _log=lambda m: calls["log"].append(m),
)
ok = guimod.MainApp._apply_sub_only_fix(app4, 0, "主观1", 15)
expect(ok and app4.omr_results[0]["sub_scores"]["主观1"] == 15,
       "Z 列改分写入 sub_scores")
expect(app4.overrides["000641943"].get("主观分") is None
       and app4.overrides["000641943"].get("客观分") == 14,
       "改各题分清旧主观总分覆盖、客观分覆盖不动")
expect(calls["process"] == 1 and calls["save"] == 1, "重算+落盘各一次")

ok2 = guimod.MainApp._apply_sub_only_fix(app4, 1, "主观2", None)
expect(ok2 is False and app4.omr_results[1]["sub_scores"] == {},
       "空值清空但本就为空 → 返回 False（零改动）")

ok3 = guimod.MainApp._apply_sub_only_fix(app4, 0, "主观1", None)
expect(ok3 and "主观1" not in app4.omr_results[0]["sub_scores"],
       "空值清掉已有大题分")

# ---- 3) 删除链 ----
import tkinter as tk  # noqa: E402
root = tk.Tk()
root.withdraw()
del_calls = {"process": 0}
app5 = SimpleNamespace(
    omr_results=[{"student_no": "000642002", "choices": {"1": "A"},
                  "sub_scores": {}},
                 {"student_no": "000642003", "choices": {}, "sub_scores": {}}],
    roster=None,
    students=[], report_stats=None,
    _process_results=lambda rs: del_calls.__setitem__(
        "process", del_calls["process"] + 1),
    _log=lambda m: None,
)
with mock.patch.object(guimod.messagebox, "askyesno", return_value=True):
    ok4 = guimod.MainApp._delete_card(app5, 0)
expect(ok4 is True and len(app5.omr_results) == 1
       and app5.omr_results[0]["student_no"] == "000642003",
       "_delete_card 确认后删除并返回 True")
with mock.patch.object(guimod.messagebox, "askyesno", return_value=False):
    ok5 = guimod.MainApp._delete_card(app5, 0)
expect(ok5 is False and len(app5.omr_results) == 1,
       "取消删除返回 False、数据不动")
root.destroy()

# ---- 4) 双击行 → 大图综合窗 ----
app6 = mock.MagicMock()
app6.tree.selection.return_value = ["row0"]
app6._row_img = {"row0": os.path.join(batch, "page_001.jpg")}
app6._batch_pages = [os.path.join(batch, "page_001.jpg"),
                     os.path.join(batch, "page_002.jpg")]
opened = []
# v1.31.0：双击行改为走单例入口 _open_image_viewer（不再直接 new _ImageViewer）
# ——复用已开窗口、防止多开卡死。app6 是 MagicMock，类级 patch 不会生效，
# 直接在实例上挂方法，断言入口被以正确的 pages/idx 调用。
app6._open_image_viewer = lambda pages, idx=0: opened.append((tuple(pages), idx))
guimod.MainApp.on_row_double_click(app6)
expect(len(opened) == 1 and opened[0][0] == (app6._batch_pages[0],
                                             app6._batch_pages[1])
       and opened[0][1] == 0,
       f"双击行走单例入口开大图窗（pages={opened[0][0] if opened else None} "
       f"idx={opened[0][1] if opened else None}）")

print()
if FAILS:
    print("FAIL %d 项:" % len(FAILS))
    for f in FAILS:
        print("  -", f)
    sys.exit(1)
print("ALL PASS")

import shutil  # noqa: E402
shutil.rmtree(tmp, ignore_errors=True)
