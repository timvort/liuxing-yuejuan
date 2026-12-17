# -*- coding: utf-8 -*-
"""v1.27.7 回归：成绩单主表主观按批改题数拆小列。

设置批改几道主观题就几列；0 分写 0、未读到写 -。
PDF ≤2 题保持 3 栏、≥3 题（英语卡）转 2 栏；旧存盘统计（斜杠连写行）
自动走旧版式。Excel 同步拆列。

运行：python output/test_report_sub_split_v1277.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.grading import _class_block, compute_report_stats


def _stu(no, obj, sub, sub_detail=None, absent=False, obj_ans=None):
    return {"考号": no, "姓名": "生" + no[-1], "班级": "1班",
            "客观分": obj, "主观分": sub,
            "总分": obj + (sub or 0),
            "客观答案": obj_ans or {}, "主观明细": sub_detail or {},
            "缺考": absent}


SUB3 = ["主观1", "主观2", "主观3"]


def test_split_three():
    """英语卡 3 题：8 元素行，0 分写 0，未读到写 -。"""
    students = [
        _stu("000641538", 90.0, 27.5,
             {"主观1": 7.5, "主观2": 0.0, "主观3": 20.0}),
        _stu("000641539", 85.0, 7.0,
             {"主观1": 7.0, "主观2": None, "主观3": None}),
    ]
    blk = _class_block(students, {}, {}, {}, full_score=145, sub_cols=SUB3)
    assert blk["sub_cols"] == SUB3
    r0, r1 = blk["rows"][0], blk["rows"][1]
    assert len(r0) == 8, r0
    assert r0[2] == "90" and r0[3] == "7.5" and r0[4] == "0" \
        and r0[5] == "20", r0
    assert r1[4] == "-" and r1[5] == "-", r1
    # 每题 0 分的格必须显示 0 而不是 -
    assert "0" in r0 and "-" not in r0, r0
    print("PASS  拆 3 列：0 分写 0、未读到写 -")


def test_split_fewer_than_detail():
    """配置只批 2 题（主观3 未勾）→ 只出 2 列，明细里的主观3 不出列。"""
    students = [_stu("000641538", 90.0, 27.5,
                     {"主观1": 7.5, "主观2": 8.0, "主观3": 20.0})]
    blk = _class_block(students, {}, {}, {}, full_score=145,
                       sub_cols=["主观1", "主观2"])
    assert blk["sub_cols"] == ["主观1", "主观2"]
    r = blk["rows"][0]
    assert len(r) == 7 and r[3] == "7.5" and r[4] == "8", r
    print("PASS  按批改题数出列（未勾的不出）")


def test_none_falls_back_slash():
    """sub_cols=None（旧调用/旧存档）→ 保持斜杠连写 6 列旧行。"""
    students = [_stu("000641538", 15.0, 20.0,
                     {"主观1": 12.0, "主观2": 8.0})]
    blk = _class_block(students, {}, {}, {}, full_score=50)
    assert blk["sub_cols"] == []
    r = blk["rows"][0]
    assert len(r) == 6 and r[3] == "12/8", r
    print("PASS  不传 sub_cols：斜杠旧版式不变（兼容旧存档）")


def test_grade_off():
    """不批主观：即使传了 sub_cols 也保持 5 列。"""
    students = [_stu("000641538", 15.0, 0.0)]  # 不批主观时明细为空
    blk = _class_block(students, {}, {}, {}, grade_subjective=False,
                       full_score=50, sub_cols=["主观1"])
    assert blk["sub_cols"] == [] and len(blk["rows"][0]) == 5
    print("PASS  不批主观：5 列旧版式")


def test_stats_passthrough():
    """compute_report_stats 的 sub_cols 透传到每个班块与全部块。"""
    students = [
        _stu("000641538", 90.0, 27.5,
             {"主观1": 7.5, "主观2": 0.0, "主观3": 20.0}),
        _stu("000641539", 85.0, 25.0,
             {"主观1": 7.0, "主观2": 8.0, "主观3": 10.0}),
    ]
    for s in students:
        s["班级"] = "3班"
    stats = compute_report_stats(students, {}, grade_subjective=True,
                                 full_score=145, sub_cols=SUB3)
    assert stats["per_class"]["3班"]["sub_cols"] == SUB3
    assert stats["all"]["sub_cols"] == SUB3
    assert len(stats["all"]["rows"][0]) == 8
    print("PASS  compute_report_stats 透传 sub_cols")


def test_pdf_render_split3():
    """3 题 → 2 栏 ×8 列版式渲染，成图供人工核对。"""
    from app.report_pdf import build_report_pdf
    import pypdfium2 as pdfium

    students = []
    for i in range(24):
        students.append(_stu("0006415%02d" % i, 85.0 + (i % 10),
                             20.0 + (i % 8),
                             {"主观1": 7.5 if i % 3 else 0.0,
                              "主观2": None if i % 5 == 0 else 7.0,
                              "主观3": 20.0 - (i % 9)}))
    blk = _class_block(students, {}, {}, {}, full_score=145, sub_cols=SUB3)
    assert len(blk["rows"][0]) == 8
    out = os.path.join(os.environ["TEMP"], "report_v1277_split3.pdf")
    build_report_pdf([("1班", blk)], blk,
                     {"科目": "英语", "项目": "主观拆列测试"},
                     {"paper": "A4", "orientation": "portrait",
                      "margin_l": 1.0, "margin_r": 0.3,
                      "margin_t": 0.2, "margin_b": 0.2},
                     out)
    pdf = pdfium.PdfDocument(out)
    assert len(pdf) == 1
    png = os.path.join(os.environ["TEMP"], "report_v1277_split3.png")
    pdf[0].render(scale=2.2).to_pil().save(png)
    print("PASS  3 题 2 栏 PDF 渲染成功 →", png)


def test_pdf_render_split2_and_old():
    """2 题 → 3 栏 7 列；旧存档（斜杠行）→ 3 栏 6 列，各渲染一张。"""
    from app.report_pdf import build_report_pdf
    import pypdfium2 as pdfium

    students = [_stu("0006415%02d" % i, 10.0 + i % 5, 15.0,
                     {"主观1": 12.0, "主观2": 3.0 + i % 4})
                for i in range(15)]
    blk2 = _class_block(students, {}, {}, {}, full_score=50,
                        sub_cols=["主观1", "主观2"])
    # 旧存档形态：6 元素斜杠行、无 sub_cols
    blk_old = {"rows": [["641538", "生8", "15", "12/8", "35", "1/1"]],
               "has_sub": True, "compare": [], "qstats": [],
               "bins": [], "absent": []}
    settings = {"paper": "A4", "orientation": "portrait",
                "margin_l": 1.0, "margin_r": 0.3,
                "margin_t": 0.2, "margin_b": 0.2}
    for name, blk in (("split2", blk2), ("oldslash", blk_old)):
        out = os.path.join(os.environ["TEMP"], f"report_v1277_{name}.pdf")
        build_report_pdf([("1班", blk)], blk,
                         {"科目": "通用", "项目": name}, settings, out)
        pdf = pdfium.PdfDocument(out)
        assert len(pdf) == 1
        png = os.path.join(os.environ["TEMP"], f"report_v1277_{name}.png")
        pdf[0].render(scale=2.2).to_pil().save(png)
        print(f"PASS  {name} 渲染成功 →", png)


def test_excel_split():
    """Excel 首页同步拆列：「主观」合并跨 3 小列，值 0/-/数字，总分加粗。"""
    from openpyxl import load_workbook
    from app import report as report_mod

    students = [
        _stu("000641538", 90.0, 27.5,
             {"主观1": 7.5, "主观2": 0.0, "主观3": 20.0}),
        _stu("000641539", 85.0, 17.0,
             {"主观1": 7.0, "主观2": None, "主观3": 10.0}),
    ]
    out = os.path.join(os.environ["TEMP"], "report_v1277_split3.xlsx")
    report_mod.generate_excel(students, {}, {}, out,
                              exam_info={"班级": "1班", "科目": "英语",
                                         "项目": "测试"},
                              full_score=145, sub_cols=SUB3)
    wb = load_workbook(out)
    ws = wb["成绩单"]
    hdr = [ws.cell(row=2, column=j + 1).value for j in range(8)]
    # 「主观」合并跨 3 小列，小列不写标签
    assert hdr == ["考号", "姓名", "客观", "主观", None, None,
                   "总分", "名次"], hdr
    merged = [str(r) for r in ws.merged_cells.ranges]
    assert "D2:F2" in merged, merged
    r0 = [ws.cell(row=3, column=j + 1).value for j in range(8)]
    assert r0[3] == 7.5 and r0[4] == 0 and r0[5] == 20, r0
    # 3 组并排：第 2 个学生排进第 2 组（第 9 列起）同一行
    r1 = [ws.cell(row=3, column=9 + j).value for j in range(8)]
    assert r1[0] == "000641539" and r1[4] == "-", r1  # Excel 保留前导 0
    # 第 2 组起始列 = 9：表头对齐
    assert ws.cell(row=2, column=9).value == "考号"
    print("PASS  Excel 拆列：表头/0/-/分组步长全对")


def test_qstats_per_question_letters():
    """正答率选项逐题出列：1 题(A-D)行 6 元素，36 题(涂到 G)行 9 元素。"""
    students = [
        _stu("000641501", 3.0, 0.0, obj_ans={1: "A", 36: "B"}),
        _stu("000641502", 3.0, 0.0, obj_ans={1: "C", 36: "E"}),
        _stu("000641503", 3.0, 0.0, obj_ans={1: "B", 36: "G"}),
    ]
    blk = _class_block(students, {}, {}, {1: "A", 36: "B"}, full_score=100)
    r1 = next(r for r in blk["qstats"] if r[0].startswith("1"))
    r36 = next(r for r in blk["qstats"] if r[0].startswith("36"))
    # PDF 端 _pct 四舍五入到整数百分比
    assert len(r1) == 6 and r1[1] == "33%" and r1[2:] == [
        "33%", "33%", "33%", "0%"], r1
    assert len(r36) == 9, r36
    print("PASS  正答率逐题出列：A-D 题 6 元素、七选一 9 元素")


def main():
    test_qstats_per_question_letters()
    test_split_three()
    test_split_fewer_than_detail()
    test_none_falls_back_slash()
    test_grade_off()
    test_stats_passthrough()
    test_pdf_render_split3()
    test_pdf_render_split2_and_old()
    test_excel_split()
    print("\n9/9 passed")


if __name__ == "__main__":
    main()
