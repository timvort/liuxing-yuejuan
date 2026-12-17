# -*- coding: utf-8 -*-
"""v1.27.10 冒烟：模型名 Combobox 化——
1) 设置页构建后模型控件是可编辑 Combobox，初值=配置里的模型；
2) 当前服务地址（智谱）对到的建议清单含 glm-5.3-flash / flashx / 4.6v-flash；
3) 选「自定义」预设清单清空、选回智谱恢复；手填值不被清掉；
4) 「拉取模型列表」按钮存在，处理函数在（不真发网络）。"""
import sys, os, json, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import tkinter as tk
from app import gui as guimod

tmp_cfg = os.path.join(tempfile.mkdtemp(), "config.json")
json.dump({
    "paths": {"scans_dir": "x", "output_dir": "x", "templates_dir": "x",
              "roster_path": "x"},
    "scan": {}, "llm": {
        "enabled": True, "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "model": "glm-5.3-flash"},
}, open(tmp_cfg, "w", encoding="utf-8"))

root = tk.Tk()
root.withdraw()
app = guimod.MainApp.__new__(guimod.MainApp)   # 不跑完整 __init__
app.cfg = json.load(open(tmp_cfg, encoding="utf-8"))
nb = tk.Notebook(root) if hasattr(tk, "Notebook") else None
import tkinter.ttk as ttk
nb = ttk.Notebook(root)
nb.pack()
app.tab_settings = ttk.Frame(nb)
app._log = lambda msg: None
# 本测试故意用 __new__ 绕开完整 __init__，凡是被 save_llm_cfg 间接用到、
# 但由 __init__ 负责创建的成员都要在这里补上（否则测的是「缺成员」，
# 不是「设置页逻辑」）
app._llm_batches = {}                 # __init__ 里初始化，_update_llm_progress 要用
app.llm_progress_var = tk.StringVar()  # 扫描页的进度标签变量
app._build_settings_tab()

errs = []
w = app.llm_model
if not isinstance(w, ttk.Combobox):
    errs.append("模型控件不是 Combobox: %r" % type(w))
if w.get() != "glm-5.3-flash":
    errs.append("初值错: %r" % w.get())
vals = list(w["values"])
for m in ("glm-5.3-flash", "glm-5.3-flashx", "glm-4.6v-flash"):
    if m not in vals:
        errs.append("智谱清单缺 %s: %r" % (m, vals))

app.llm_preset.set("自定义")
app._on_llm_preset()
if list(w["values"]) != []:
    errs.append("自定义预设应清空清单: %r" % list(w["values"]))
if w.get() != "glm-5.3-flash":
    errs.append("自定义预设不应动已填模型: %r" % w.get())

app.llm_preset.set("智谱GLM-4V-Flash（网络·免费推荐）")
app._on_llm_preset()
if "glm-5.3-flash" not in list(w["values"]):
    errs.append("切回智谱清单丢失: %r" % list(w["values"]))
if app.llm_url.get() != "https://open.bigmodel.cn/api/paas/v4":
    errs.append("预设没填地址: %r" % app.llm_url.get())

btns = [str(c.cget("text")) for c in app.llm_model.master.winfo_children()
        if isinstance(c, ttk.Button)]
if "拉取模型列表" not in btns:
    errs.append("缺「拉取模型列表」按钮: %r" % btns)
if not hasattr(app, "_fetch_llm_models"):
    errs.append("缺 _fetch_llm_models 处理函数")

# save_llm_cfg 落盘回路（密钥字段留空不动已加密值）；拦掉落盘与完成弹窗
saved = {"msg": None}
orig_save, orig_info = guimod.save_config, guimod.messagebox.showinfo
guimod.save_config = lambda c: saved.__setitem__("msg", c["llm"]["model"])
guimod.messagebox.showinfo = lambda *a, **k: None
try:
    app.save_llm_cfg()
finally:
    guimod.save_config = orig_save
    guimod.messagebox.showinfo = orig_info
if saved["msg"] != "glm-5.3-flash":
    errs.append("保存回路模型值错: %r" % saved["msg"])

root.destroy()
if errs:
    print("FAIL")
    for e in errs:
        print(" -", e)
    sys.exit(1)
print("PASS 5/5")
