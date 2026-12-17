# -*- coding: utf-8 -*-
"""v1.30.2 回归：打印错题名单（每道选择题按错误选项列出选错学生）。

跑法：venv-TIM-WORK/Scripts/python.exe output/test_v1302.py
覆盖：grading.wrong_answer_groups 聚合口径（单选/多涂/多选真子集/未涂/
缺考/全对跳过/int-str 题号/姓名回退考号/组排序）+ build_wrong_pdf 冒烟
（真出 PDF、pypdfium2 能开）+ MainApp.print_wrong_list 链路（假对话框/
假打印，断言 PDF 生成）。
"""
import os
import sys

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

from app import grading, report_pdf  # noqa: E402

ANS = {1: "A", 2: "B", 8: "AD"}     # 8=多选题


def st(no, name, cls, choices=None, amb=None, absent=False):
    s = {"考号": no, "姓名": name, "班级": cls, "缺考": absent,
         "客观答案": choices or {}, "客观多涂": amb or {}}
    return s


def stu():
    """5 人样例：
    001 甲 对(1A)；002 乙 1题选B(错)；003 丙 1题多涂AB(单选多涂=错)；
    004 丁 1题未涂；005 戊 缺考；2题 001/002 对、003 涂C 错(单选)；
    8题 001 对(AD)、002 只涂A(真子集=错)"""
    out = [
        st("001", "甲", "01班", {1: "A", 2: "B", 8: "AD"}),
        st("002", "乙", "01班", {1: "B", 2: "B", 8: "A"}),
        st("003", "丙", "02班", {2: "C"}, amb={1: ["A", "B"]}),
        st("004", "丁", "02班", {2: "B"}),
        st("005", "戊", "01班", absent=True),
    ]
    return out


students = stu()
items = grading.wrong_answer_groups(students, ANS)
qs = {it["题号"]: it for it in items}

expect(4 not in qs, "全对的题不出现在名单")
expect(set(qs) == {1, 2, 8}, f"只有答错的题出列（实际 {sorted(qs)}）")

q1 = qs[1]
expect(q1["答案"] == "A", f"第1题标答 A（实际 {q1['答案']}）")
expect(q1["total"] == 4, f"分母不含缺考=4（实际 {q1['total']}）")
expect(q1["wrong"] == 3, f"第1题错3人（乙/丙/丁，实际 {q1['wrong']}）")
g1 = dict(q1["groups"])
expect(g1.get("B") == ["乙"], f"选B组=乙（实际 {g1.get('B')}）")
expect(g1.get("AB") == ["丙"], f"多涂AB组=丙（实际 {g1.get('AB')}）")
expect(g1.get("未涂") == ["丁"], f"未涂组=丁（实际 {g1.get('未涂')}）")
expect(q1["groups"][-1][0] == "未涂", "未涂组恒排最后")

q2 = qs[2]
g2 = dict(q2["groups"])
expect(g2.get("C") == ["丙"], f"第2题选C组=丙（实际 {g2.get('C')}）")
expect(q2["wrong"] == 1, f"第2题只错1人（实际 {q2['wrong']}）")

q8 = qs[8]
g8 = dict(q8["groups"])
expect(q8["答案"] == "AD", f"多选题标答连写 AD（实际 {q8['答案']}）")
expect(g8.get("A") == ["乙"], f"多选真子集A=错、归A组（实际 {g8.get('A')}）")
expect(g8.get("未涂") == ["丙", "丁"], f"第8题未涂=丙,丁（实际 {g8.get('未涂')}）")
expect(q8["wrong"] == 3, f"第8题错3人（实际 {q8['wrong']}）")

# int/str 题号键兼容（成绩 JSON 存盘后键变字符串）
students_str = stu()
for s in students_str:
    s["客观答案"] = {str(k): v for k, v in s["客观答案"].items()}
    s["客观多涂"] = {str(k): v for k, v in s["客观多涂"].items()}
items2 = grading.wrong_answer_groups(students_str,
                                     {str(k): v for k, v in ANS.items()})
expect({it["题号"]: it["wrong"] for it in items2} ==
       {1: 3, 2: 1, 8: 3}, "str 题号键口径与 int 一致")

# 姓名空回退考号
s_blank = [st("001", "", "01班", {1: "B"})]
it3 = grading.wrong_answer_groups(s_blank, ANS)[0]
expect(it3["groups"][0][1] == ["001"], f"姓名空回退考号（实际 {it3['groups']}）")

# 全班全对 → 空名单
ok_cls = [st("001", "甲", "01班", {1: "A", 2: "B", 8: "AD"})]
expect(grading.wrong_answer_groups(ok_cls, ANS) == [], "全对班级返回空名单")

# 无标答的题跳过
expect(grading.wrong_answer_groups(stu(), {9: ""}) == [],
       "标答为空的题跳过")

# ---------- build_wrong_pdf 冒烟 ----------
out_pdf = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "test_v1302_wrong.pdf")
if os.path.exists(out_pdf):
    os.remove(out_pdf)
blocks = [("01班", [qs[1], qs[2], qs[8]]), ("02班", [qs[1], qs[2]]),
          ("03班", [])]
report_pdf.build_wrong_pdf(
    blocks, {"科目": "物理", "项目": "10月月考"},
    {"paper": "A4", "orientation": "portrait", "margin_l": 1.0,
     "margin_r": 0.3, "margin_t": 0.2, "margin_b": 0.2}, out_pdf)
expect(os.path.exists(out_pdf) and os.path.getsize(out_pdf) > 500,
       "错题名单 PDF 已生成")
import pypdfium2 as pdfium  # noqa: E402
pdf = pdfium.PdfDocument(out_pdf)
expect(len(pdf) == 3, f"每班一页起手=3页（实际 {len(pdf)}）")
pdf.close()

# 多人折行不炸（60 人名字超宽）
many = [("大班", [{
    "题号": 1, "答案": "A", "total": 60, "wrong": 60,
    "groups": [("A", [f"学生{i:02d}" for i in range(60)]),
               ("未涂", ["张三", "李四"])],
}])]
out_pdf2 = out_pdf.replace("wrong.pdf", "wrong2.pdf")
report_pdf.build_wrong_pdf(many, {"科目": "物理", "项目": ""},
                           {"paper": "A4", "orientation": "portrait",
                            "margin_l": 1.0, "margin_r": 0.3,
                            "margin_t": 0.2, "margin_b": 0.2}, out_pdf2)
pdf2 = pdfium.PdfDocument(out_pdf2)
expect(len(pdf2) >= 1, "60人折行渲染不炸")
pdf2.close()

# ---------- GUI 链路（假对话框 + 假打印） ----------
import tkinter as tk  # noqa: E402
os.environ.setdefault("PORTRAIT_DB", os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "test_v1302_portrait.db"))

from app import gui as guimod  # noqa: E402

try:
    root = tk.Tk()
    root.withdraw()
except tk.TclError:
    root = None
    print("SKIP 无显示环境，跳过 GUI 链路")

if root is not None:
    import unittest.mock as mock  # noqa: E402

    made = {"pdf": None, "printed": None}

    class _Dlg:
        def __init__(self, parent, settings, mode="print", llm_used=False):
            self.settings = settings
            self.result = {"action": "print", "printer": "", "paper": "A4",
                           "orientation": "portrait", "qstat_gray": 0,
                           "llm_advice": False, "margin_l": 1.0,
                           "margin_r": 0.3, "margin_t": 0.2,
                           "margin_b": 0.2}

    def fake_print_pdf(path, printer=None):
        made["printed"] = path
        return "假打印成功"

    app = mock.MagicMock()
    app.students = stu()
    app.answer_key = ANS
    app.cfg = {"paths": {"output_dir": os.path.dirname(out_pdf)}}
    app._checked_classes.return_value = ["01班"]
    counted = [s for s in app.students]
    app._counted_students.return_value = counted
    app.exam_subj.get.return_value = "物理"
    app.exam_proj.get.return_value = "10月月考"
    app._persist_print_settings.return_value = None
    app._log.return_value = None

    with mock.patch.object(guimod, "_PageSetupDialog", _Dlg), \
            mock.patch.object(report_pdf, "print_pdf", fake_print_pdf), \
            mock.patch.object(guimod.messagebox, "showwarning"), \
            mock.patch.object(guimod.messagebox, "showerror"):
        guimod.MainApp.print_wrong_list(app)
    expect(made["printed"] and "错选名单_01班_" in made["printed"],
           f"GUI 链路生成并打印错选名单 PDF（实际 {made['printed']}）")
    # 学生里没成绩时的提示路径不炸（v1.30.6 修：原写法在 with 块外调用，
    # 真 messagebox 弹窗阻塞无人值守跑测——补上 mock，验证路径执行不炸）
    app.students = []
    app.answer_key = ANS
    with mock.patch.object(guimod.messagebox, "showwarning"), \
            mock.patch.object(guimod.messagebox, "showerror"):
        guimod.MainApp.print_wrong_list(app)
    expect(True, "无成绩时提示路径不炸")
    root.destroy()

print()
if FAILS:
    print(f"共 {len(FAILS)} 项失败：")
    for m in FAILS:
        print("  - " + m)
    sys.exit(1)
print("全部通过")
