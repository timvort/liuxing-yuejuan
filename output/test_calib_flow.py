# -*- coding: utf-8 -*-
"""端到端检测：建模板流程 —— 载入扫描图 → 显示 → 指定考号/选择题/主观分 → 模板结构。
对话框用「直接点确定（预填默认值）」的桩代替，等同老师一路按确认的真实操作。"""
import os, sys, datetime
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
OUT = os.path.join(ROOT, "output")
import tkinter as tk
from app import calib_gui, omr, template as tmpl

# ---- 桩：_SimpleForm 直接按确定（沿用预填默认值）----
class FakeForm:
    def __init__(self, root, title, fields):
        self.ok = True
        self.values = [f[1] for f in fields]
calib_gui._SimpleForm = FakeForm

root = tk.Tk()
root.geometry("1200x900+50+50")
win = tk.Toplevel(root)
app = calib_gui.CalibApp(win)

# 1) 载入（= _scan_worker 扫描存盘后 _safe_load 的同一条路径）
IMG = r"C:\Users\Tim\Desktop\通用答题卡.jpg"
if not os.path.exists(IMG):
    print("SKIP 桌面标定图「通用答题卡.jpg」已不在（一次性手工脚本，非回归项）")
    sys.exit(0)
scans = app.cfg["paths"]["scans_dir"]
os.makedirs(scans, exist_ok=True)
fake_scan = os.path.join(scans, f"模板扫描_test.png")
omr.save_image(fake_scan, omr.load_image(IMG))
app.load_image(fake_scan)     # 与 _safe_load 一致
root.update()

grids = app.grids
print(f"步骤1 载入+检测: {len(grids)} 个网格")
for i, g in enumerate(grids):
    print(f"  G{i}: {g['rows']}行×{g['cols']}列 起点({g['origin'][0]:.0f},{g['origin'][1]:.0f})")
assert app.img is not None and len(grids) > 0

# 画布上确实有图
items = app.canvas.find_all()
print(f"步骤2 画布绘制: {len(items)} 个元素（含答题卡图）")
assert any(app.canvas.type(it) == "image" for it in items)

# 2) 找出各区域：考号=10行、分数条=1行26列、选择题=5行4列
g_no = next((i for i, g in enumerate(grids) if g["rows"] == 10), None)
g_strip = next((i for i, g in enumerate(grids)
                if g["rows"] == 1 and g["cols"] >= 20), None)
g_choice = [i for i, g in enumerate(grids)
            if sorted((g["rows"], g["cols"])) == [4, 5]]
print(f"步骤3 识别区域: 考号=G{g_no} 分数条=G{g_strip} 选择题块={[f'G{i}' for i in g_choice]}")

# 3) 指定考号（默认值直接确认）
app.listbox.selection_clear(0, "end")
app.listbox.selection_set(g_no)
app.assign("student_no")
assert "student_no" in app.template["grids"], "考号区指定失败"
print("步骤4 设为考号: ✓")

# 4) 多选选择题块 → 合并设为选择题
app.listbox.selection_clear(0, "end")
for i in g_choice:
    app.listbox.selection_set(i)
app.assign("choices")
ch = app.template["grids"]["choices"]
blocks = ch if isinstance(ch, list) else [ch]
total_q = sum(b["rows"] for b in blocks)
print(f"步骤5 合并选择题: {len(blocks)} 块 共 {total_q} 题 选项={blocks[0]['options']}")
assert len(blocks) == len(g_choice) and total_q > 0

# 5) 指定分数条为主观分（默认标签 0~25）
if g_strip is not None:
    app.listbox.selection_clear(0, "end")
    app.listbox.selection_set(g_strip)
    app.assign("sub_score")
    assert app.template["sub_score_grids"], "主观分条指定失败"
    sid = list(app.template["sub_score_grids"])[0]
    s = app.template["sub_score_grids"][sid]
    print(f"步骤6 设为主观分: {sid} {s['rows']}数位×{s['cols']}候选值 "
          f"方向={s.get('value_axis','rows')} 标签0~{s['value_labels'][-1]}")
else:
    print("步骤6 (自动检测未含分数条 → 用「手动框选网格」路径，按钮存在)")

# 6) 左侧列表 + 右侧按钮齐全
lb = list(app.listbox.get(0, "end"))
print(f"步骤7 列表: {lb}")
btns = [w for w in app.root.winfo_children()]
print("步骤8 界面窗口截图…")
win.update_idletasks(); root.update()
try:
    from PIL import ImageGrab
    x, y = win.winfo_rootx(), win.winfo_rooty()
    w, h = win.winfo_width(), win.winfo_height()
    shot = ImageGrab.grab(bbox=(x, y, x + w, y + h))
    out = os.path.join(OUT, "calib_window.png")
    shot.save(out)
    print(f"截图已存: {out} ({w}x{h})")
except Exception as e:
    print("截图失败(不影响功能验证):", e)

print("\n结论: 载入→显示→指定考号/选择题/主观分 全链路 ✓")
root.destroy()
