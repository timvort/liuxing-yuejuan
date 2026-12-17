# -*- coding: utf-8 -*-
"""v1.27.8 回归：成绩单新版式按模板分流（英语卡专用）。

用户定版：主观按题拆列/缩窄"-"只用于英语卡；其它模板保持旧版式
（主观斜杠列 + "—"），仅沿用「客观右加主观列」与「考号去前导0」。
本测锁定 grading/report 层的分流行为（GUI 层 _report_is_english 返回
[] / {} 使其它模板天然走以下旧路径）。

运行：venv-TIM-WORK/Scripts/python.exe output/test_report_gate_v1278.py
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.grading import _class_block, compute_report_stats, per_question_stats
from app.report import generate_excel

PASS = []


def _stu(no, obj, sub, sub_detail=None, absent=False, obj_ans=None):
    return {"考号": no, "姓名": "生" + no[-1], "班级": "1班",
            "客观分": obj, "主观分": sub,
            "总分": obj + (sub or 0),
            "客观答案": obj_ans or {}, "主观明细": sub_detail or {},
            "缺考": absent}


def test_other_template_slash():
    """其它模板（sub_cols=[]）：主观斜杠连写、未读到写「—」。"""
    students = [
        _stu("000641538", 90.0, 12.0, {"主观1": 12.0}),
        _stu("000641539", 85.0, 8.0, {"主观1": 8.0}),
    ]
    students.append(_stu("000641540", 80.0, 0.0, {"主观1": None}))
    blk = _class_block(students, {}, {}, {}, full_score=100, sub_cols=[])
    assert blk["sub_cols"] == [], blk["sub_cols"]
    r2 = blk["rows"][2]
    # 旧版式：考号 姓名 客观 主观(斜杠) 总分 名次 → 6 列
    assert len(r2) == 6 and r2[3] == "—", r2
    assert blk["rows"][0][3] == "12", blk["rows"][0]
    print("PASS  其它模板：主观斜杠列保留、未读到写「—」")


def test_english_split_unchanged():
    """英语卡（sub_cols 传入）拆列行为与 v1.27.7 一致（缩窄"-"）。"""
    students = [_stu("000641538", 90.0, 27.5,
                     {"主观1": 7.5, "主观2": None, "主观3": 20.0})]
    blk = _class_block(students, {}, {}, {}, full_score=145,
                       sub_cols=["主观1", "主观2", "主观3"])
    r = blk["rows"][0]
    assert r[4] == "-", r
    print("PASS  英语卡：拆列版式不变（未读到写 -）")


def test_compare_row_dash():
    """对比块「主观均分」占位：v1.27.8 恒「—」（v1.27.7 曾改"-"，回收）。"""
    students = [_stu("000641540", 80.0, 0.0, {})]
    b_old = _class_block(students, {}, {}, {}, grade_subjective=False,
                         sub_cols=[])
    b_new = _class_block(students, {}, {}, {}, grade_subjective=False,
                         sub_cols=["主观1"])
    assert b_old["compare"][4] == "—" and b_new["compare"][4] == "—", \
        (b_old["compare"], b_new["compare"])
    print("PASS  对比块占位符：恒「—」")


def test_excel_other_template():
    """Excel：其它模板不拆列、未批主观写「—」、主观列仍存在。"""
    students = [
        _stu("000641538", 90.0, 12.0, {"主观1": 12.0}),
        _stu("000641539", 85.0, 8.0, {"主观1": 8.0}),
    ]
    out = os.path.join(tempfile.gettempdir(), "report_gate_v1278.xlsx")
    generate_excel(students, {"name": "通用课时练习卡"}, {1: "A"},
                   out, exam_info={"班级": "1班", "科目": "物理",
                                   "项目": "回归"},
                   grade_subjective=True, sub_cols=[], q_opts={})
    from openpyxl import load_workbook
    ws = load_workbook(out).active
    hdr = [ws.cell(row=2, column=j + 1).value for j in range(6)]
    assert hdr == ["考号", "姓名", "客观", "主观", "总分", "名次"], hdr
    v = ws.cell(row=3, column=4).value
    assert v == 12.0, v
    print("PASS  Excel 其它模板：6 列旧表头、主观列在、不拆列")


def test_qstats_ad_opts():
    """正答率：其它模板（q_opts={}）A-D 卷仍 4 列，不出 E/F/G 空列。"""
    students = [_stu("000641538", 3.0, 0, {},
                     obj_ans={1: "A", 2: "B"})]
    qs = per_question_stats(students, {1: "A", 2: "C"}, [1, 2], q_opts={})
    assert not any(k in qs[1] for k in ("E", "F", "G")), qs[1]
    assert {"正答率", "A", "B", "C", "D"} <= set(qs[1]), qs[1]
    print("PASS  正答率：A-D 卷无 E/F/G 空列")


if __name__ == "__main__":
    test_other_template_slash()
    test_english_split_unchanged()
    test_compare_row_dash()
    test_excel_other_template()
    test_qstats_ad_opts()
    print("\n%d/%d passed" % (len(PASS) + 5, 5))
