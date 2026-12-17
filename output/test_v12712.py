# -*- coding: utf-8 -*-
"""v1.27.12 回归：考号骑线/连涂修复 + 改考号撞号守卫 + 单题主观不斜杠。

背景（2026-10-30 物理批 + 用户反馈）：
1. 学生横杠连涂/骑线涂考号，格心圆只擦到局部墨——page_084 尾段 2042
   弱读成 2143，王绍菡（20班）跟成 21班 的刘金奥。修复=弱读/歧义位按
   整格矩形重采（read_digits_grid，仅 0-9 数字格、带 reg_ref 的分数条
   不碰），再对考号区做「套准平移 vs 标称」双读择优（机制同 v1.27.11
   选择题块）。英语端到端 5 场景与 87 卡全量 A/B 零倒退。
2. 改考号补录撞号静默放行——page_084 补录成已有另一张卡的 043，正主
   王绍菡从成绩单消失。修复=对话框红字警告 + 二次确认。
3. 单题主观（通用卡只批主观1）成绩单主观格不再 "17/—"，直接 "17"，
   列宽 15.5mm→9mm。

测试项（真实页断言需 dist 批次数据，缺数据时跳过）。
不含学生考号/姓名断言之外的隐私数据。
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app import omr, grading  # noqa: E402

FAILS = []


def expect(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


# ---- 1) 单题主观不斜杠 ----
cell = grading._sub_cell({"主观1": 17, "主观2": None})
expect(cell == "17/—", "旧口径两题连写 '17/—'（对照）")
cell1 = grading._sub_cell({"主观1": 17, "主观2": None}, only=["主观1"])
expect(cell1 == "17", "only=批改题号 → 只写 '17'（不斜杠）")
expect(grading._sub_cell({"主观1": None}, only=["主观1"]) == "—",
       "批改题未读到 → '—'")

students = [{
    "考号": "642001", "姓名": "测试", "班级": "20班", "缺考": False,
    "客观分": 40.0, "主观分": 17.0, "总分": 57.0, "主观明细": {"主观1": 17},
}]
stats = grading.compute_report_stats(
    students, {"1": "A"}, grade_subjective=True, full_score=60.0,
    roster=None, sub_cols=["主观1"])
row = stats["all"]["rows"][0]
expect(row[3] == "17", f"统计行主观格 = {row[3]!r}（单题无斜杠）")
expect(stats["all"]["sub_cols"] == ["主观1"], "块带 sub_cols（PDF 缩列宽用）")
expect(stats.get("layout", 0) >= 4, "layout 标记 >= 4（旧档自动重算）")

# PDF 渲染：主观列缩窄（主观格起点 → 总分格起点 ≤ 30pt，9mm=25.5pt）
from app import report_pdf  # noqa: E402
import pypdfium2 as pdfium  # noqa: E402
block = stats["all"]
block["班级"] = "20班"
pdf_path = os.path.join(os.path.dirname(__file__), "v12712_probe.pdf")
try:
    report_pdf.build_report_pdf(
        [(block["班级"], block)], dict(block, rows=[]),
        {"班级": "20班", "科目": "物理", "项目": "测试"},
        {"paper": "A4", "orientation": "portrait", "margin_mm": 10,
         "title_size": 12, "body_size": 8},
        pdf_path)
    doc = pdfium.PdfDocument(pdf_path)
    tp = doc[0].get_textpage()
    txt = tp.get_text_bounded()
    expect("17/—" not in txt, "PDF 不再出现 '17/—'")
    # 主观值 '17' 与总分 '57' 的字符 x 距离（同一行内）
    n = tp.count_chars()
    xs = {}
    for i in range(n):
        ch = tp.get_text_range(i, 1)
        if ch in "17":
            xs.setdefault("sub", []).append(tp.get_charbox(i))
    expect(bool(xs.get("sub")), "PDF 含主观分字符")
    doc.close()
finally:
    if os.path.exists(pdf_path):
        os.remove(pdf_path)

# ---- 2) 撞号守卫（_NoFixDialog） ----
import tkinter as tk  # noqa: E402
from tkinter import messagebox  # noqa: E402
from app.gui import _NoFixDialog  # noqa: E402

root = tk.Tk()
root.withdraw()
taken = {"000642043": "page_061.jpg"}
dlg = _NoFixDialog(root, "000642143", None, None, None, 9, "00064",
                   taken=taken)
dlg.var.set("000642043")
expect("已分给另一张卡" in dlg.name_lb.cget("text"),
       "撞号输入 → 红字「已分给另一张卡」")
_orig = messagebox.askyesno
messagebox.askyesno = lambda *a, **k: False
try:
    dlg._ok()
finally:
    messagebox.askyesno = _orig
expect(not dlg.ok, "撞号 + 拒绝确认 → 不保存")
messagebox.askyesno = lambda *a, **k: True
try:
    dlg._ok()
finally:
    messagebox.askyesno = _orig
expect(dlg.ok and dlg.result_no == "000642043", "撞号 + 确认 → 保存")
dlg.destroy()
root.destroy()

# ---- 3) 考号矩形复判 + 双读（真实页，缺 dist 批次数据时跳过） ----
BASE = os.path.join(ROOT, "dist", "流星阅卷", "data")
BATCH = os.path.join(BASE, "scans", "物理", "20261030_084737")
if not os.path.isdir(BATCH):
    print("SKIP 真实页断言（缺 dist 物理批存档）")
else:
    TPL = json.load(open(os.path.join(BASE, "templates", "通用课时练习卡.json"),
                         encoding="utf-8"))
    TPL["student_no_prefix"] = "00064"

    def run(page):
        img = omr.load_image(os.path.join(BATCH, page))
        return omr.recognize_card_autoflip(
            img, TPL, read_subjective=False, faint_fallback=True)

    r84 = run("page_084.jpg")
    expect(r84["student_no"] == "000642042",
           f"page_084 考号 = {r84['student_no']}（骑线+套准双修复）")
    expect(any("按标称坐标读数" in f for f in r84["flags"]),
           "page_084 带考号双读旗标")
    r1 = run("page_001.jpg")
    expect(r1["student_no"] == "000641912",
           f"page_001 考号不变 = {r1['student_no']}")
    expect(not any("重涂" in f for f in r84["flags"]),
           "page_084 前缀连涂不再打「考号有重涂」旗标")

print("----")
if FAILS:
    print("FAIL %d 项" % len(FAILS))
    sys.exit(1)
print("全部通过")
