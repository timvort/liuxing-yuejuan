# -*- coding: utf-8 -*-
"""v1.30.5 回归：预览原图窗口改学号/改分 + 大模型提示随模型刷新。

跑法：venv-TIM-WORK/Scripts/python.exe output/test_v1305.py
  1) llm_model_hint_text / llm_progress_text 纯函数文案（不缓存旧模型）；
  2) _update_llm_progress 每次刷新现读 cfg["llm"]["model"]；
  3) _viewer_card_idx 图片路径 → omr_results 下标；
  4) _ImageViewer(host=...) 装配：改学号/改分按钮、右键菜单绑定不炸。
"""
import os
import sys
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
expect(v_at_least(__version__, "1.30.11"),
           f"版本号 = 1.30.11（实际 {__version__}）")

import tkinter as tk  # noqa: E402
from tkinter import ttk  # noqa: E402
from app.gui import (MainApp, _ImageViewer, llm_model_hint_text,  # noqa: E402
                     llm_progress_text)

# ---- 1) 文案纯函数：换模型后必须反映新模型 ----
expect(llm_model_hint_text("glm-4.6v-flash") ==
       "（当前模型：glm-4.6v-flash）",
       "提示文案读当前模型 glm-4.6v-flash")
expect(llm_model_hint_text("glm-4.6v-flash", "glm-5.3-flash") ==
       "（当前模型：glm-4.6v-flash；该服务建议：glm-5.3-flash）",
       "当前模型与服务建议不同时两者都显示")
old = llm_model_hint_text("glm-4v-flash", "glm-4v-flash")
new = llm_model_hint_text("glm-4.6v-flash", "glm-4v-flash")
expect("glm-4.6v-flash" in new and old != new,
       "换模型后文案立即变化（不缓存旧字符串）")
expect(llm_model_hint_text("") == "（请填该服务的视觉模型名）",
       "模型名为空给填写提示")
expect(llm_model_hint_text("", "glm-5.3-flash") ==
       "（建议：glm-5.3-flash，点输入框可直接改）",
       "模型名空且有建议时显示建议")
expect(llm_progress_text("glm-4.6v-flash") ==
       "主观题后台批改（模型 glm-4.6v-flash）：空闲",
       "空闲文案带当前模型名")
expect(llm_progress_text("glm-4.6v-flash", 3, 10) ==
       "主观题后台批改（模型 glm-4.6v-flash）：3/10"
       "（逐张进行，完成后自动填 Z 列并保存）",
       "进行中文案带当前模型名与进度")
expect("glm-5.3-flash" in llm_progress_text("glm-5.3-flash", 0, 0),
       "进度文案模型名随入参变化")


def all_buttons(w):
    out = []
    for c in w.winfo_children():
        if isinstance(c, ttk.Button):
            out.append(str(c.cget("text")))
        out.extend(all_buttons(c))
    return out


# ---- 2) _update_llm_progress 现读配置（最小注入法，同 v1304）----
root = tk.Tk()
root.withdraw()
try:
    app = MainApp.__new__(MainApp)
    app.root = root
    app.cfg = {"llm": {"model": "glm-4v-flash"}}
    app._llm_batches = {}
    app.llm_progress_var = tk.StringVar(value="旧文案（模型 glm-4v-flash）")
    app._update_llm_progress()
    expect("glm-4v-flash" in app.llm_progress_var.get(),
           f"刷新后文案反映配置模型（实际 「{app.llm_progress_var.get()}」）")
    # 用户把模型换成 glm-4.6v-flash（save_llm_cfg 同款写法）
    app.cfg["llm"]["model"] = "glm-4.6v-flash"
    app._update_llm_progress()
    cur = app.llm_progress_var.get().replace("glm-4.6v-flash", "")
    expect("glm-4.6v-flash" in app.llm_progress_var.get()
           and "glm-4v-flash" not in cur,
           "换模型后再次刷新 → 提示跟新，不再停留旧模型")
    app._llm_batches = {1: {"total": 4, "done": 1}}
    app._update_llm_progress()
    expect("1/4" in app.llm_progress_var.get(),
           f"进行中文案带进度（实际 「{app.llm_progress_var.get()}」）")

    # ---- 3) _viewer_card_idx：图片路径 → 下标 ----
    app.omr_results = [{"student_no": "0001", "_img": "C:/x/page_001.jpg"},
                       {"student_no": "0002", "_img": "C:/x/page_003.jpg"}]
    expect(app._viewer_card_idx("C:/x/page_003.jpg") == 1,
           "_viewer_card_idx 命中第 2 张")
    expect(app._viewer_card_idx("C:/x/不存在.jpg") is None,
           "_viewer_card_idx 未命中返回 None")
    expect(app._viewer_card_idx("") is None, "_viewer_card_idx 空路径安全")

    # ---- 4) _ImageViewer(host=...) 装配：按钮/右键绑定不炸 ----
    import cv2  # noqa: E402
    import numpy as np  # noqa: E402
    td = tempfile.mkdtemp()
    img_path = os.path.join(td, "page_001.jpg")
    cv2.imencode(".jpg", np.full((120, 90, 3), 255, np.uint8))[1].tofile(img_path)
    host = MainApp.__new__(MainApp)
    host.omr_results = [{"student_no": "0001", "_img": img_path}]
    host._fix_student_no = lambda i: None
    host._edit_score_by_idx = lambda i: None
    v = _ImageViewer(root, [img_path], 0, host=host)
    expect(v._card_idx() == 0, "预览窗口当前图定位到识别记录 0")
    btns = all_buttons(v)
    expect(any("改学号" in b for b in btns) and any("删除本图" in b for b in btns),
           "预览窗口有 改学号/删除本图 按钮")
    expect(not any("改分数" in b for b in btns),
           "v2.4.0 起预览窗口不再有 改分数 按钮")
    expect(bool(v.canvas.bind("<Button-3>")), "画布右键菜单已绑定")
    v._base_info = "1/1"
    v._refresh_card_info()
    expect("学号:0001" in v.title(),
           f"标题栏显示当前卡考号（实际 「{v.title()}」）")
    expect("学号:" not in v.info.cget("text"),
           f"顶栏中间行不重复考号（实际 「{v.info.cget('text')}」）")
    v.destroy()
    # 无 host 时（旧调用口径）不出现改学号/改分按钮
    v2 = _ImageViewer(root, [img_path], 0, host=None)
    btns2 = all_buttons(v2)
    expect(not any("改分数" in b or "改学号" in b for b in btns2),
           "无 host 时维持纯预览")
    v2.destroy()
finally:
    root.destroy()

print()
if FAILS:
    print(f"FAILED {len(FAILS)} 项")
    sys.exit(1)
print("ALL PASS")
