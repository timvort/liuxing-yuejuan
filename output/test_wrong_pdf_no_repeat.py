# -*- coding: utf-8 -*-
"""回归：错题名单 PDF 续行不得重复打印「选 X（N人）：」组标题。

重现自用户截图：第 1 题「选 B（20人）：」被打印了两遍。
根因在 app/report_pdf.py::build_wrong_pdf 的 wrap_names()：
每一行都把 prefix 拼上，续行于是重复组标题。

跑法：
    venv-TIM-WORK/Scripts/python.exe output/test_wrong_pdf_no_repeat.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app.report_pdf import build_wrong_pdf  # noqa: E402


def _pdf_text(path):
    import pypdfium2 as pdfium
    doc = pdfium.PdfDocument(path)
    parts = []
    for i in range(len(doc)):
        tp = doc[i].get_textpage()
        parts.append(tp.get_text_range())
    return "\n".join(parts)


def main():
    names_b = [
        "蔡炳恒", "刘高顺", "范怀鹏", "张志杰", "白兴航", "耿方旭",
        "郭子豪", "李敬轩", "刘姝含", "王鸿哲", "孙梦情", "贺锡文",
        "陈利佳", "李金珊", "王舒五", "杨启睿", "李弘远", "侯庆傲",
        "王家豪", "刘欣研",
    ]
    blocks = [("__ALL__", [{
        "题号": 1, "答案": "D", "wrong": 30, "total": 45,
        "groups": [
            ("A", ["吕德轩", "胡瑞娟", "豆振轩", "邹佳怡"]),
            ("B", names_b),
            ("C", ["郭世宇", "王守迪", "刘晓晴", "陈建奥", "尹正阳"]),
            ("未涂", ["张延峥"]),
        ],
    }])]
    out = os.path.join(HERE, "_test_wrong_no_repeat.pdf")
    build_wrong_pdf(blocks, {"科目": "英语", "项目": "回归测试"},
                    {"paper": "A4", "orientation": "portrait",
                     "margin_l": 1.0, "margin_r": 0.3,
                     "margin_t": 0.2, "margin_b": 0.2}, out)
    txt = _pdf_text(out)
    # PDF 文本抽取可能把中文全角冒号原样保留，也可能按字形拆分；
    # 直接数「选」+「B」这类组标题片段的最稳妥方式：按每行统计出现次数。
    lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]

    def count_group(marker):
        return sum(1 for ln in lines if marker in ln)

    # 1) 选 B 的组标题只应出现一次
    b_lines = [ln for ln in lines if "B" in ln and ("选" in ln or "人" in ln)]
    b_heads = [ln for ln in b_lines if "20人" in ln or "20 人" in ln]
    assert len(b_heads) == 1, (
        "选 B（20人）组标题应只出现 1 次，实际 %d 次：%r"
        % (len(b_heads), b_heads))
    # 2) 未涂组标题也只应出现一次
    blank_heads = [ln for ln in lines if "未涂" in ln and "人" in ln]
    assert len(blank_heads) == 1, (
        "未涂组标题应只出现 1 次，实际 %d 次：%r"
        % (len(blank_heads), blank_heads))
    # 3) 20 个姓名一个都不能丢（续行别把人吞掉）
    missing = [nm for nm in names_b if nm not in txt]
    assert not missing, "折行后丢失姓名：%r" % missing
    # 4) 首行组标题后面确实跟了姓名
    assert "蔡炳恒" in b_heads[0], (
        "首行组标题应与姓名同行：%r" % b_heads[0])
    print("ALL PASS | 错题名单组标题只打印一次 | 20 人姓名完整 | PDF:", out)


if __name__ == "__main__":
    main()
