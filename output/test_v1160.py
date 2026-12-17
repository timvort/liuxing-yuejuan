# -*- coding: utf-8 -*-
"""v1.16.0 综合测试：持久化(第1条) + 结果表逐题列(第7条) + 异常卡管理(第8条)。

隔离目录里跑真实 GUI（不进 mainloop），模拟用户完整周期：
  会话A：录入→计算成绩→补录考号→删除重复卡→一键清除异常→关软件
  会话B：重开 → 成绩/修正/补录原样恢复；打印统计随盘恢复
"""
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import app.config as cfgmod

TMP = tempfile.mkdtemp(prefix="t_v1160_")
cfgmod.PROJECT_ROOT = TMP
os.makedirs(os.path.join(TMP, "templates"), exist_ok=True)
shutil.copy(os.path.join(ROOT, "templates", "通用课时练习卡.json"),
            os.path.join(TMP, "templates", "通用课时练习卡.json"))

import tkinter as tk
from app import gui as guimod

for fn in ("askyesno", "showinfo", "showwarning", "showerror"):
    setattr(guimod.messagebox, fn, lambda *a, **k: True)


def expect(cond, msg):
    if not cond:
        raise AssertionError(msg)
    print("  ✓", msg)


def fake_res(no, choices, img=""):
    return {"student_no": no, "choices": dict(choices),
            "choice_ambiguous": {}, "sub_scores": {}, "sub_ambiguous": {},
            "low_confidence": [], "flags": [], "_img": img}


def new_session():
    root = tk.Tk()
    root.withdraw()
    app = guimod.MainApp(root)
    app.scan_tpl_var.set("通用课时练习卡.json")
    app._load_tpl_from_combo()
    return root, app


print("== 会话A：录入→算分→异常管理 ==")
rootA, appA = new_session()
appA.subject_var.set("物理")
appA._on_subject_selected()
appA.answer_key = {1: "D", 2: "C", 3: "C"}
appA.obj_segments = [{"start": 1, "end": 3, "type": "多选",
                      "pts": 5.0, "partial": 3.0}]
appA._obj_refresh_tree()
# 名单：000642015=陈建奥 19班；000642043=邹佳怡 19班
with open(os.path.join(TMP, "名单.csv"), "w", encoding="utf-8-sig") as f:
    f.write("考号,姓名,班级\n000642015,陈建奥,19班\n000642043,邹佳怡,19班\n"
            "000642007,张延峥,19班\n")
appA.roster = __import__("app.grading", fromlist=["Roster"]).Roster()
appA.roster.load(os.path.join(TMP, "名单.csv"))

# 4 张卡：正常×1、考号空白(选项正常)×1、考号重复×2
appA.omr_results = [
    fake_res("000642007", {1: "D", 2: "C", 3: "A"}),
    fake_res("", {1: "D", 2: "C", 3: "C"}, img=os.path.join(TMP, "x.jpg")),
    fake_res("000642043", {1: "D", 2: "A", 3: "C"}),
    fake_res("000642043", {1: "C", 2: "C", 3: "C"}),
]
appA._process_results(appA.omr_results)
kids = appA.tree.get_children()
expect(len(kids) == 4, "结果表 4 行")
# 第7条：逐题分列
cols = appA.tree["columns"]
expect(cols[-4:-1] == ("1", "2", "3") and cols[-1] == "标记",
       f"逐题列头=数字题号（v1.25.15 起标记列移到最后）{cols[-4:]}")
vals1 = appA.tree.item("row0", "values")
expect(vals1[-4:-1] == ("D", "C", "A"), "逐题格内容与填涂一致（D C A）")
# 第8条：异常置顶
mark_col = cols.index("标记")
top3 = [appA.tree.item(k, "values")[mark_col] for k in kids[:3]]
# v1.30.1：异常卡的标签文案从「【异常…】」改成「【问题卡·未计入成绩·原因】」
# （问题卡不再计入成绩），置顶行为不变——这里认新文案，认旧文案反而会把
# 「行为退化」和「文案改版」混为一谈
expect(any("【问题卡" in m for m in top3) and "【问题卡" in top3[0],
       "异常卡置顶且带【问题卡·未计入成绩】标签")
ab = appA._abnormal_index()
expect(set(ab) == {1, 2, 3}, f"异常判定：空白考号+重复考号 {sorted(ab)}")

# 补录考号（v1.27.3 改版：mock _NoFixDialog 输入 000642015，
# wait_window 一并 stub——不弹真窗）
class _FakeNoDlg:
    def __init__(self, *a, **k):
        self.ok = True
        self.result_no = "000642015"

orig_dlg = guimod._NoFixDialog
orig_wait = appA.root.wait_window
guimod._NoFixDialog = _FakeNoDlg
appA.root.wait_window = lambda w=None: None
appA._fix_student_no(1)
guimod._NoFixDialog = orig_dlg
appA.root.wait_window = orig_wait
expect(appA.omr_results[1]["student_no"] == "000642015", "考号已补录")
st15 = [s for s in appA.students if s["考号"] == "000642015"]
expect(st15 and st15[0]["客观分"] == 15, "补录后成绩归位（3 题全对=15 分）")
expect("姓名" in st15[0] and st15[0]["姓名"] == "陈建奥", "姓名随名单命中归位")
expect(1 not in appA._abnormal_index(), "补录后异常标记消除、行恢复排序")

# 删除一张重复卡（idx 3）
n_before = len(appA.omr_results)
appA._delete_card(3)
expect(len(appA.omr_results) == n_before - 1, "单卡删除生效")
expect(2 not in appA._abnormal_index(), "删除后无重复异常残留")

# 追加一批（第1条：新扫描不覆盖）后重算成绩再关
appA._store_results([fake_res("000642015", {1: "D", 2: "C", 3: "C"})])
expect(len(appA.omr_results) == 4, "新扫描追加而非替换")
appA._process_results(appA.omr_results)
appA._on_close()

print("== 会话B：重开恢复 ==")
rootB, appB = new_session()
expect(appB.subject_name == "物理" and len(appB.omr_results) == 4,
       "录入数据（含补录/删除结果）重启恢复")
expect(len(appB.students) == 4 and
       any(s["考号"] == "000642015" and s["客观分"] == 15
           for s in appB.students),
       "计算成绩结果（students）重启原样恢复")
expect(appB.report_stats is not None and "per_class" in appB.report_stats,
       "打印统计随成绩存盘并恢复")
kids = appB.tree.get_children()
expect(len(kids) == 4, "重启后结果表直接显示（无须再点计算成绩）")
# 一键清除异常（000642015 现在重复出现=异常 2 张）
ab = appB._abnormal_index()
expect(set(ab) == {1, 3}, f"重复考号两张被判定异常 {sorted(ab)}")
appB.clear_abnormal_cards()
expect(len(appB.omr_results) == 2, "一键清除异常生效（清 2 张重复卡）")
appB._on_close()

print("== 第3/4条：班级树勾选 + 页面设置 + PDF 生成 ==")
rootC, appC = new_session()
appC.subject_var.set("物理")
appC._on_subject_selected()
appC.answer_key = {1: "D", 2: "C", 3: "C"}
appC.obj_segments = [{"start": 1, "end": 3, "type": "多选",
                      "pts": 5.0, "partial": 3.0}]
appC._obj_refresh_tree()
appC.omr_results = [
    fake_res("000642015", {1: "D", 2: "C", 3: "C"}),
    fake_res("000642007", {1: "D", 2: "C", 3: "A"}),
    fake_res("000641001", {1: "A"}),
]
appC.roster = __import__("app.grading", fromlist=["Roster"]).Roster()
with open(os.path.join(TMP, "名单2.csv"), "w", encoding="utf-8-sig") as f:
    f.write("考号,姓名,班级\n000642015,陈建奥,20班\n000642007,张延峥,20班\n000641001,王同学,19班\n")
appC.roster.load(os.path.join(TMP, "名单2.csv"))
appC._process_results(appC.omr_results)

# 班级树
# 班级选择（v1.18.0 起为浮动勾选面板）：列表按班号排序、提示行文字
expect(appC._cls_list == ["19班", "20班"], f"班级列表按班号排序 {appC._cls_list}")
expect("全部" in appC.cls_sel_var.get(), f"已选提示行默认全部: {appC.cls_sel_var.get()}")

# 勾选 20班 → 1 份；勾 19+20 → 2 份；不勾（全部）→ v1.18.0 起逐班各一份
appC._cls_checked = {"20班"}
appC._update_cls_label()
expect("20班" in appC.cls_sel_var.get(), "勾 1 个班后提示行显示该班")
blocks = appC._report_blocks(appC.report_stats)
expect([b[0] for b in blocks] == ["20班"], "勾 1 个班=1 份该班成绩单")
appC._cls_checked = {"19班", "20班"}
blocks = appC._report_blocks(appC.report_stats)
expect([b[0] for b in blocks] == ["19班", "20班"], "勾 2 个班=2 份按班号排序")
appC._cls_checked = set()
appC._update_cls_label()
blocks = appC._report_blocks(appC.report_stats)
expect([b[0] for b in blocks] == ["19班", "20班"],
       "v1.18.0：全部=逐班各一份（不再出 __ALL__ 混合表）")
expect(all("__ALL__" != b[0] for b in blocks), "无 __ALL__ 混合大表")

# 页面设置对话框（自动点「确定」）
import threading
def _auto_ok():
    rootC.after(300, _find_and_ok)
def _find_and_ok():
    for w in rootC.winfo_children():
        if isinstance(w, guimod._PageSetupDialog):
            w._ok("print")
            return
    rootC.after(200, _find_and_ok)
rootC.after(100, _find_and_ok)
captured = {}
from app import report_pdf
orig_print = report_pdf.print_pdf
report_pdf.print_pdf = lambda path, printer=None: captured.setdefault(
    "msg", f"printed:{printer}") or "ok"
try:
    appC.print_report()
finally:
    report_pdf.print_pdf = orig_print
expect("printed:" in captured.get("msg", ""), "页面设置「确定」→ 生成PDF并送打印机")
pdfs = [f for f in os.listdir(os.path.join(TMP, "output"))
        if f.startswith("成绩单PDF_")]
expect(len(pdfs) == 1 and pdfs[0].startswith("成绩单PDF_全部"),
       f"生成 1 份 PDF（未勾班级=全部）: {pdfs}")
# 打印设置记忆持久化
pcfg = appC.cfg.get("print", {})
expect(pcfg.get("paper") == "A4" and pcfg.get("orientation") == "portrait",
       "打印设置已记忆（A4 纵向默认）")
expect(abs(pcfg.get("margin_l", 0) - 1.0) < 1e-9
       and abs(pcfg.get("margin_t", 0) - 0.2) < 1e-9,
       "默认边距 左1.0(v1.21.0)/右0.3/顶底0.2")
appC._on_close()

shutil.rmtree(TMP, ignore_errors=True)
print("✅ v1.16.0 持久化/逐题列/异常管理/班级树/页面设置测试全部通过")
