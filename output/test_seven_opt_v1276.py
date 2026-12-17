# -*- coding: utf-8 -*-
"""v1.27.6 回归：七选一（英语卡 36-40，A-G）全链路支持。

- per_question_stats：E/F/G 涂点计入选项比例；
- _class_block qstats 行长 = 2 + 选项数（7 → 9 元素）；
- report_pdf 正答率表按 9 列渲染；
- 标答表选项列数把模板网格声明计入（英语卡加载即 7 列可点选）。

运行：python output/test_seven_opt_v1276.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.grading import per_question_stats, _class_block


def _stu(no, picks_by_q):
    amb = {q: list(v) for q, v in picks_by_q.items()}
    choices = {q: v[0] for q, v in picks_by_q.items()}
    return {"考号": no, "姓名": "生" + no[-1], "班级": "1班",
            "客观分": 0, "主观分": 0, "总分": 0,
            "客观答案": choices, "客观多涂": amb,
            "主观明细": {}, "缺考": False}


def test_stats_count_e_to_g():
    """标答 36=B、37=F：涂 E/F/G 的比例必须统计出来（此前只算 A-D）。"""
    students = [
        _stu("001", {36: "B", 37: "F"}),
        _stu("002", {36: "E", 37: "G"}),
        _stu("003", {36: "G", 37: "A"}),
    ]
    key = {36: "B", 37: "F"}
    qs = per_question_stats(students, key, [36, 37])
    assert set(qs[36]) == {"正答率", "A", "B", "C", "D", "E", "F", "G", "答案"}
    # 36: B 1/3, E 1/3, G 1/3；37: F 1/3, G 1/3, A 1/3
    assert qs[36]["正答率"] == 33.3 and qs[36]["E"] == 33.3 and qs[36]["G"] == 33.3
    assert qs[37]["F"] == 33.3 and qs[37]["G"] == 33.3 and qs[37]["A"] == 33.3
    print("PASS  E/F/G 涂点计入选项比例")


def test_stats_min_four_cols():
    """普通 A-D 单选：仍只出 A-D 4 列（版式与旧版一致）。"""
    students = [_stu("001", {1: "A"}), _stu("002", {1: "C"})]
    qs = per_question_stats(students, {1: "A"}, [1])
    assert [k for k in qs[1] if k not in ("正答率", "答案")] == \
        ["A", "B", "C", "D"]
    print("PASS  A-D 题保持 4 选项列")


def test_class_block_qstats_row_length():
    """v1.27.7 逐题出列：36 题涂到 E → 出 A-E 5 列（行 7 元素）。"""
    students = [_stu("001", {36: "B", 37: "F"}),
                _stu("002", {36: "E", 37: "G"})]
    blk = _class_block(students, {}, {}, {36: "B", 37: "F"}, full_score=2)
    row36 = next(r for r in blk["qstats"] if r[0].startswith("36"))
    assert len(row36) == 7 and row36[2:] == ["0%", "50%", "0%", "0%",
                                             "50%"], row36
    print("PASS  qstats 逐题出列：用到 E → 行 7 元素（A-E）")


def test_ans_nopts_uses_template():
    """标答表列数：英语卡模板（含 A-G 块）加载后立即 7 列，无需先手输。"""
    import tkinter as tk
    from tkinter import ttk
    from app.gui import MainApp

    root = tk.Tk()
    root.withdraw()
    s = MainApp.__new__(MainApp)
    s.root = root
    s.ans_frm = ttk.Frame(root)
    s.ans_canvas = None
    s._ans_opt_cols = []
    s.answer_key = {}
    s.template = {"grids": {"choices": [
        {"rows": 5, "cols": 4, "options": ["A", "B", "C", "D"]},
        {"rows": 5, "cols": 7,
         "options": ["A", "B", "C", "D", "E", "F", "G"]},
    ]}}
    assert s._ans_nopts() == 7
    s.template = {"grids": {"choices": [
        {"rows": 5, "cols": 4, "options": ["A", "B", "C", "D"]}]}}
    assert s._ans_nopts() == 4
    s.template = None
    assert s._ans_nopts() == 4
    print("PASS  标答表列数计入模板 7 选项")


def test_pdf_render_seven_opts():
    """真实渲染 9 列正答率表（36-40 七选一 + 1-5 四选混排）。"""
    from app.report_pdf import build_report_pdf
    import pypdfium2 as pdfium

    students = []
    picks = [{36: "B", 37: "F", 1: "A"}, {36: "E", 37: "G", 1: "C"},
             {36: "G", 37: "A", 1: "B"}]
    for i in range(6):
        students.append(_stu("000%02d" % i, picks[i % 3]))
        students[-1]["客观分"] = students[-1]["总分"] = 1
    blk = _class_block(students, {}, {}, {1: "A", 36: "B", 37: "F"},
                       full_score=3)
    out = os.path.join(os.environ["TEMP"], "report_7opt_test.pdf")
    build_report_pdf([("1班", blk)], blk,
                     {"科目": "英语", "项目": "七选一测试"},
                     {"paper": "A4", "orientation": "portrait",
                      "margin_l": 1.0, "margin_r": 0.3,
                      "margin_t": 0.2, "margin_b": 0.2}, out)
    pdf = pdfium.PdfDocument(out)
    img = pdf[0].render(scale=2.2).to_pil()
    png = os.path.join(os.environ["TEMP"], "report_7opt_test.png")
    img.save(png)
    print("PASS  PDF 渲染成功 →", png)


def main():
    test_stats_count_e_to_g()
    test_stats_min_four_cols()
    test_class_block_qstats_row_length()
    test_ans_nopts_uses_template()
    test_pdf_render_seven_opts()
    print("\n5/5 passed")


if __name__ == "__main__":
    main()
