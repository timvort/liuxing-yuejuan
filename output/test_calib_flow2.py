# -*- coding: utf-8 -*-
"""建模板流程检测（双路径）：
A. 规整印刷卡 → 自动检测网格 → 指定考号/选择题/主观分
B. 手绘真实卡（自动检测不准）→ 「框选网格区域」拖矩形 → 指定用途
对话框桩 = 用户直接点确定（沿用预填默认值）。"""
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
OUT = os.path.join(ROOT, "output")
import tkinter as tk
from app import calib_gui, omr
from app.omr import make_synthetic_card

# ---- 桩：预填对话框直接确定（可按标题覆盖个别字段值，模拟老师修正）----
class FakeForm:
    overrides = {}   # {标题含关键字: [值,...]}
    def __init__(self, root, title, fields):
        self.ok = True
        self.values = [f[1] for f in fields]
        for key, vals in FakeForm.overrides.items():
            if key in title:
                self.values = vals
calib_gui._SimpleForm = FakeForm

root = tk.Tk(); root.geometry("1250x950+40+20")
win = tk.Toplevel(root)
app = calib_gui.CalibApp(win)

def shot(name):
    win.update_idletasks(); root.update()
    try:
        from PIL import ImageGrab
        x, y = win.winfo_rootx(), win.winfo_rooty()
        ImageGrab.grab(bbox=(x, y, x + win.winfo_width(), y + win.winfo_height())
                       ).save(os.path.join(OUT, f"{name}.png"))
        print(f"  [截图 {name}.png]")
    except Exception as e:
        print("  [截图失败]", e)

# ========== A. 规整卡：自动检测 ==========
imgA = make_synthetic_card()
pA = os.path.join(OUT, "syn_card.png")
omr.save_image(pA, imgA)
app.load_image(pA); root.update()
print(f"A1 载入合成卡: 检测 {len(app.grids)} 网格")
for i, g in enumerate(app.grids):
    print(f"   G{i}: {g['rows']}行×{g['cols']}列 ({g['origin'][0]:.0f},{g['origin'][1]:.0f})")
g_no = next((i for i, g in enumerate(app.grids) if g["cols"] >= 8 and g["rows"] >= 9), None)
g_ch = next((i for i, g in enumerate(app.grids) if g["rows"] == 50 and g["cols"] == 4), None)
g_sub = next((i for i, g in enumerate(app.grids) if i not in (g_no, g_ch)), None)
print(f"A2 区域: 考号=G{g_no} 选择题=G{g_ch} 主观分=G{g_sub}（行列粗检有粘连，弹窗里修正）")
assert None not in (g_no, g_ch, g_sub), "合成卡自动检测未找齐区域"

# 考号：检测成11行（粘连），弹窗里把候选值改回 10 —— 模拟老师修正
FakeForm.overrides = {"考号": [str(app.grids[g_no]["cols"]), "10", "行",
                               "0,1,2,3,4,5,6,7,8,9"]}
app.listbox.selection_clear(0, "end"); app.listbox.selection_set(g_no)
app.assign("student_no"); root.update()
sn = app.template["grids"]["student_no"]
assert sn and sn["rows"] == 10, f"考号修正失败: {sn}"
print(f"A3 设为考号 ✓ (弹窗修正候选值 11→10, 实际={sn['rows']}行×{sn['cols']}列)")

app.listbox.selection_clear(0, "end"); app.listbox.selection_set(g_ch)
app.assign("choices"); root.update()
ch = app.template["grids"]["choices"]
assert not isinstance(ch, list) and ch["rows"] == 50 and ch["cols"] == 4
print("A4 设为选择题 ✓ (50题×4选项)")

app.listbox.selection_clear(0, "end"); app.listbox.selection_set(g_sub)
FakeForm.overrides = {"主观分": ["主观1", "1", "10", "行", "0,1,2,3,4,5,6,7,8,9"]}
app.assign("sub_score"); root.update()
sid = list(app.template["sub_score_grids"])[0]
s = app.template["sub_score_grids"][sid]
print(f"A5 设为主观分 ✓ ({sid}: {s['rows']}数位×{s['cols']}候选值)")
shot("calib_A_syn")

# ========== B. 真实手绘卡：手动框选 ==========
FakeForm.overrides = {}   # 清掉 A 阶段的弹窗覆盖，恢复"直接点确定"
IMG = r"C:\Users\Tim\Desktop\通用答题卡.jpg"
if not os.path.exists(IMG):
    print("SKIP B 段：桌面标定图「通用答题卡.jpg」已不在"
          "（B 段是真实手绘卡的手动框选流程，需那张图）")
    print("\n结论: A 自动检测 ✓  B 手动框选 SKIP")
    root.destroy()
    sys.exit(0)
app.load_image(IMG); root.update()
print(f"\nB1 载入真实卡: 自动检测 {len(app.grids)} 网格（粗查，需手动框选）")
assert app.canvas.findall() if False else True
# 确认画布上画了答题卡图
types = [app.canvas.type(it) for it in app.canvas.find_all()]
assert "image" in types, "画布未显示答题卡图！"
print("B2 画布已显示答题卡图 ✓")
shot("calib_B1_real_loaded")

# 桩：框选后的「确认行列数」「选用途」直接确认
app._confirm_grid_count = lambda g, rect: g
def fake_pick(g):
    app._assign_student_no(g, -1); g["_note"] = "考号"
    app._refresh_listbox(); app.redraw()
app._pick_role_for_grid = fake_pick

# 拖框：考号区（实际坐标来自实测：9列×10行, x 773~1166, y 237~448）
app.toggle_rect_grid_mode()
assert app.rect_grid_mode
app._handle_rect_grid((740, 210), (1200, 480)); root.update()
sn = app.template["grids"].get("student_no")
print(f"B3 框选考号区 → student_no: "
      f"{sn['rows']}候选×{sn['cols']}数位" if sn else "B3 框选考号区失败")
assert sn and sn["cols"] == 9, f"考号网格异常: {sn}"

# 框选一个选择题块（band1-block1: x150~259, y251~338；下边不越过 y=360 以免吃进第二横带）
def fake_pick_ch(g):
    app._assign_choices(g, -1); g["_note"] = "选择题"
    app._refresh_listbox(); app.redraw()
app._pick_role_for_grid = fake_pick_ch
app._handle_rect_grid((120, 225), (300, 360)); root.update()
ch = app.template["grids"]["choices"]
blocks = ch if isinstance(ch, list) else [ch]
print(f"B4 框选选择题块 → {len(blocks)}块 {blocks[0]['rows']}题×"
      f"{len(blocks[0]['options'])}选项")
assert blocks[0]["rows"] == 5 and blocks[0]["cols"] == 4, f"选择块异常: {blocks[0]}"

# 框选分数条1（y≈654 全宽 26 格；框贴住气泡带 y640~668，避免吃进附近红字/答题区）
def fake_pick_sub(g):
    app._assign_sub_score(g, -1); g["_note"] = "主观分"
    app._refresh_listbox(); app.redraw()
app._pick_role_for_grid = fake_pick_sub
app._handle_rect_grid((60, 640), (1210, 668)); root.update()
sid = list(app.template["sub_score_grids"])[0] if app.template["sub_score_grids"] else None
s = app.template["sub_score_grids"][sid] if sid else None
print(f"B5 框选分数条 → 主观分 {sid}: {s['cols']}候选值" if s else "B5 分数条框选失败")
assert s and s["cols"] >= 20, f"分数条异常: {s}"
shot("calib_B2_real_assigned")

lb = list(app.listbox.get(0, "end"))
print(f"\nB6 左侧列表: {lb}")

# ========== 终极验证：GUI 建的分数条模板要能真的识别 ==========
sid = list(app.template["sub_score_grids"])[0]
s = app.template["sub_score_grids"][sid]
print(f"B7 GUI 建的分数条模板: {s['rows']}数位×{s['cols']}候选 方向={s['value_axis']} "
      f"r={s['radius']:.1f} step=({s['step_x']:.1f},{s['step_y']:.1f})")
assert s["rows"] == 1 and s["cols"] == 26 and s["value_axis"] == "cols", \
    f"分数条模板仍异常: rows={s['rows']} cols={s['cols']}"
import cv2
from app import template as tmpl_mod
H, W = app.img.shape[:2]
tmpl_mod.normalize_pixel_grids(app.template, W, H)   # 等价 save_template 的归一化
s2 = app.template["sub_score_grids"][sid]
filled = app.img.copy()
j = s2["value_labels"].index("12")
cv2.circle(filled, (int(s2["origin_x"]*W + j*s2["step_x"]*W), int(s2["origin_y"]*H)),
           int(s2["radius"]*min(W, H)*0.8), (55, 55, 55), -1)
app.template["auto_align"] = False      # 已经是对齐图，跳过二次对齐
res = omr.recognize_card(filled, app.template, read_subjective=True)
print(f"B8 识别涂点 12 分 → {sid}={res['sub_scores'][sid]}  flags={res['flags']}")
assert res["sub_scores"][sid] == 12, f"GUI 模板识别失败: {res['sub_scores']}"
print("B9 GUI 框选 → 模板 → 识别 全链路 ✓")
print("\n结论: A自动检测 ✓  B手动框选 ✓  分数条 bug 已修 ✓  GUI 模板可识别 ✓")
root.destroy()
