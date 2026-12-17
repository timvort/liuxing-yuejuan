# -*- coding: utf-8 -*-
"""_NoFixDialog 烟雾测试：真实原图 + 真实名单构造对话框，
验证预填/前缀补全/名单核对/确定路径，不进 mainloop。"""
import os
import sys
import io

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import tkinter as tk
from app import grading
from app import gui as guimod

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TPL_FILE = os.path.join(ROOT, "dist", "流星阅卷", "data", "templates",
                        "通用课时练习卡.json")
IMG = os.path.join(ROOT, "dist", "流星阅卷", "data", "scans", "物理",
                   "20261028_154303", "page_041.jpg")

from app import template as tmpl
tpl = tmpl.load_template(TPL_FILE)
tpl["student_no_prefix"] = "00064"
roster = grading.Roster()
roster.load(os.path.join(ROOT, "dist", "流星阅卷", "data", "名单模板.csv"))

root = tk.Tk()
root.withdraw()

# 场景1：部分识别 0006419 → 预填不变（已含前缀），尾段选中
d = guimod._NoFixDialog(root, "0006419", IMG, tpl, roster, 9, "00064")
assert d.var.get() == "0006419", d.var.get()
d._check_name()
d.var.set("000641901")          # 模拟老师补两位
d._check_name()
d._ok()
assert d.ok and d.result_no == "000641901", (d.ok, d.result_no)
d.destroy()
print("场景1 通过：部分识别预填 + 实时核对 + 确定 =", d.result_no)

# 场景2：识别值缺前缀 "42012" → 自动补成 0006442012（选中尾段可覆盖）
d2 = guimod._NoFixDialog(root, "42012", IMG, tpl, roster, 9, "00064")
assert d2.var.get() == "0006442012", d2.var.get()
d2.var.set("000642012")
d2._check_name()
d2._ok()
assert d2.result_no == "000642012"
d2.destroy()
print("场景2 通过：缺前缀自动补全 =", "0006442012 → 改后", d2.result_no)

# 场景3：空考号 → 预填仅前缀
d3 = guimod._NoFixDialog(root, "", IMG, tpl, roster, 9, "00064")
assert d3.var.get() == "00064", d3.var.get()
d3.destroy()
print("场景3 通过：空识别预填 =", d3.var.get())

root.destroy()
print("烟雾测试全部通过")
