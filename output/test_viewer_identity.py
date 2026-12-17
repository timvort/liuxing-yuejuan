# -*- coding: utf-8 -*-
"""扫描原图预览：标题栏显示当前识别的学号与学生姓名（v2.4.0）。

覆盖：翻页换人、名单查姓名、名单缺失时退回成绩行、查无姓名、改号后
不重复堆叠；顶栏中间行不再重复考号姓名（只留主观分）。不打开真实
Toplevel，只给 _ImageViewer 注入必要字段。
"""
import os
import sys
import tkinter as tk
from tkinter import ttk
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app import gui as guimod  # noqa: E402

FAILS = []


def expect(ok, msg):
    print(("PASS  " if ok else "FAIL  ") + msg)
    if not ok:
        FAILS.append(msg)


root = tk.Tk()
root.withdraw()
paths = ["p1.jpg", "p2.jpg"]
host = SimpleNamespace(
    omr_results=[
        {"student_no": "000641603", "sub_scores": {"主观1": 12}},
        {"student_no": "000641631", "sub_scores": {}},
    ],
    students=[{"考号": "000641631", "姓名": "李四"}],
    roster=SimpleNamespace(rows={"000641603": {"姓名": "张三"}}),
)
host._viewer_card_idx = lambda p: paths.index(p) if p in paths else None

v = guimod._ImageViewer.__new__(guimod._ImageViewer)
v.paths = paths
v.idx = 0
v.host = host
v.info = ttk.Label(root)
v.title = lambda *a, **_k: setattr(v, "_title_txt", a[0] if a else "")
v._base_info = "1/2　p1.jpg　2100×2970px"
v._refresh_card_info()
t1 = v.info.cget("text")
expect("学号:" not in t1 and "姓名:" not in t1,
       f"顶栏中间行不再重复考号姓名（{t1}）")
expect("主观1=12" in t1, f"主观分保留在信息行（{t1}）")
expect("扫描原图预览" in v._title_txt and "学号:000641603" in v._title_txt
       and "姓名:张三" in v._title_txt,
       f"标题栏显示学号+名单姓名（{v._title_txt}）")

# 翻页：标题整行重建且换人，旧学号/旧姓名不能残留
v.idx = 1
v._base_info = "2/2　p2.jpg　2100×2970px"
v._refresh_card_info()
t2 = v.info.cget("text")
expect("学号:000641631" in v._title_txt and "姓名:李四" in v._title_txt,
       f"翻到第 2 张换学号、名单缺失退回成绩行姓名（{v._title_txt}）")
expect("000641603" not in v._title_txt and "张三" not in v._title_txt,
       f"旧卡信息不残留（{v._title_txt}）")
expect(v.info.cget("text") == v._base_info,
       f"无主观分时中间行只剩页码信息（{t2}）")

# 名单和成绩行都没有：明确显示占位，不猜姓名
host.omr_results[1]["student_no"] = "999999999"
v._refresh_card_info()
expect("姓名:—" in v._title_txt, f"查无此人显示占位（{v._title_txt}）")

# 改学号后重复刷新：只出现一段学号，不会越堆越长
host.roster.rows["000641700"] = {"姓名": "王五"}
host.omr_results[1]["student_no"] = "000641700"
v._refresh_card_info()
v._refresh_card_info()
expect(v._title_txt.count("学号:") == 1 and v._title_txt.count("姓名:") == 1,
       f"重复刷新不堆叠（{v._title_txt}）")

# 无 host（纯看图）时只显示页码/文件名，不报错；标题退回纯提示
v.host = None
v._refresh_card_info()
t5 = v.info.cget("text")
expect(t5 == v._base_info, f"无识别记录时保持页码信息（{t5}）")
expect(v._title_txt == "扫描原图预览（滚轮缩放，拖动平移，←/→ 翻页）",
       f"无识别记录时标题不带学号（{v._title_txt}）")

root.destroy()
print()
if FAILS:
    print("FAIL %d 项" % len(FAILS))
    for f in FAILS:
        print("  - " + f)
    sys.exit(1)
print("ALL PASS")
