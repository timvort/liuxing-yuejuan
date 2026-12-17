# -*- coding: utf-8 -*-
"""v1.27.5 回归：成绩单主表加「主观」列（逐题分「/」连写）+ 考号去前导 0。

运行：python output/test_report_sub_col_v1275.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.grading import _class_block, _sub_cell


def _stu(no, obj, sub, sub_detail=None, absent=False):
    return {"考号": no, "姓名": "生" + no[-1], "班级": "1班",
            "客观分": obj, "主观分": sub, "总分": obj + sub,
            "客观答案": {}, "主观明细": sub_detail or {},
            "缺考": absent}


def test_sub_cell_formats():
    assert _sub_cell({"主观1": 12.0, "主观2": 8.0}) == "12/8"
    assert _sub_cell({"主观1": 12.0}) == "12"
    assert _sub_cell({"主观1": 7.5, "主观2": 7.0, "主观3": 20.0}) == "7.5/7/20"
    # 题号自然序：主观10 排在主观2 后面
    assert _sub_cell({"主观10": 1.0, "主观2": 2.0}) == "2/1"
    # 未读到分：默认「—」（其它模板旧版式）；narrow=True（英语卡）"-"（v1.27.8）
    assert _sub_cell({"主观1": 12.0, "主观2": None}) == "12/—"
    assert _sub_cell({"主观1": 12.0, "主观2": None}, narrow=True) == "12/-"
    assert _sub_cell({}) == "" and _sub_cell(None) == ""
    print("PASS  _sub_cell 各形态")


def test_class_block_with_sub():
    students = [
        _stu("000641538", 15.0, 20.0, {"主观1": 12.0, "主观2": 8.0}),
        _stu("000641539", 10.0, 7.5, {"主观1": 7.5, "主观2": 0.0}),
    ]
    blk = _class_block(students, {}, {}, {}, full_score=50)
    assert blk["has_sub"] is True
    r = blk["rows"][0]
    assert len(r) == 6 and r[3] == "12/8", r
    assert r[2] == "15" and r[4] == "35"
    print("PASS  有主观分：6 列，主观格 = 12/8")


def test_class_block_without_sub():
    students = [_stu("000641538", 15.0, 0.0)]
    blk = _class_block(students, {}, {}, {}, grade_subjective=False,
                       full_score=50)
    assert blk["has_sub"] is False
    assert len(blk["rows"][0]) == 5
    print("PASS  无主观分：保持 5 列旧版式")


def test_pdf_render():
    """真实渲染：6 列版式 + 长主观串（7.5/7/20）+ 9 位考号 → 成图供人工核对。"""
    from app.report_pdf import build_report_pdf
    import pypdfium2 as pdfium

    students = []
    for i in range(12):
        students.append(_stu("0006415%02d" % i, 10.0 + (i % 6),
                             7.5 + i * 0.5,
                             {"主观1": 12.5, "主观2": 8.0 + (i % 4),
                              "主观3": 12.0}))   # 最长 "12.5/11/12" 考截断
    blk = _class_block(students, {}, {}, {}, full_score=60)
    out = os.path.join(os.environ["TEMP"], "report_v1275_test.pdf")
    build_report_pdf([("1班", blk)], blk,
                     {"科目": "物理", "项目": "测试"},
                     {"paper": "A4", "orientation": "portrait",
                      "margin_l": 1.0, "margin_r": 0.3,
                      "margin_t": 0.2, "margin_b": 0.2},
                     out)
    pdf = pdfium.PdfDocument(out)
    assert len(pdf) == 1
    img = pdf[0].render(scale=2.2).to_pil()
    png = os.path.join(os.environ["TEMP"], "report_v1275_test.png")
    img.save(png)
    print("PASS  PDF 渲染成功 →", png)


def main():
    test_sub_cell_formats()
    test_class_block_with_sub()
    test_class_block_without_sub()
    test_pdf_render()
    print("\n4/4 passed")


if __name__ == "__main__":
    main()
