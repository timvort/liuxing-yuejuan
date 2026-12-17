# -*- coding: utf-8 -*-
"""用用户真实数据（dist 物理 11 人，22:34 批，带智能阅评语）端到端验证
「成绩单底部失分分析」：块生成 → LLM(mock) 建议 → PDF 渲染 → 文本抽取确认。
不连网：try_loss_advice 打桩返回固定建议。"""
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import tkinter as tk  # noqa: E402

tmp = tempfile.mkdtemp(prefix="loss_verify_")
import app.config as cfgmod  # noqa: E402
old_root = cfgmod.PROJECT_ROOT
cfgmod.PROJECT_ROOT = tmp
with open(os.path.join(tmp, "config.json"), "w", encoding="utf-8") as f:
    json.dump({"print": {"llm_advice": True}}, f, ensure_ascii=True)

from app import gui as guimod  # noqa: E402

try:
    real = json.load(open(
        os.path.join(ROOT, "dist", "流星阅卷", "data", "subjects", "物理",
                     "results.json"), encoding="utf-8"))
    students, stats = real["students"], real.get("report_stats")
    n_comments = sum(1 for s in students if s.get("主观评语"))
    print(f"真实数据：{len(students)} 学生，{n_comments} 人有智能阅评语")
    assert n_comments > 0, "没有评语数据，验证无意义"

    root = tk.Tk()
    root.withdraw()
    for fn in ("showinfo", "showwarning", "showerror", "askyesno"):
        setattr(guimod.messagebox, fn, lambda *a, **k: True)
    app = guimod.MainApp(root)
    app.template = {"grids": {"choices": []}, "sub_score_grids": {},
                    "score_scheme": {"subjective_max": {"主观1": 12.0}}}
    app.students = students
    app.report_stats = stats
    # 打桩：不连网，固定 5 条建议（模拟 parse_loss_advice 输出）
    guimod.try_loss_advice = lambda llm, summary: [
        "1. 主观1 公式步骤得分率偏低（61%），建议强化公式书写规范；",
        "2. 部分学生最终结果未带单位，扣分集中；",
        "3. 计算能力维度：中间量代入错误较多；",
        "4. 建议对受力分析步骤做专项讲评；",
        "5. 空白卷 2 人，建议课后跟进。"]
    blocks = app._report_blocks(stats)
    print(f"成绩块：{[b[0] for b in blocks]}")
    app._apply_loss_advice(blocks)
    for cls, blk in blocks:
        print(f"  班 {cls}: advice {len(blk.get('advice') or [])} 条")
    exam_info = {"班级": "", "科目": "物理", "项目": ""}
    pdf = os.path.join(tmp, "验证_失分分析.pdf")
    report_pdf = __import__("app.report_pdf", fromlist=["build_report_pdf"])
    report_pdf.build_report_pdf(blocks, stats.get("all", {}), exam_info,
                                {"margin_l": 1.0, "margin_r": 0.3,
                                 "margin_t": 0.2, "margin_b": 0.2,
                                 "paper": "A4", "orientation": "portrait",
                                 "qstat_gray": 60}, pdf)
    size = os.path.getsize(pdf)
    print(f"PDF 生成：{size} 字节")

    # 文本抽取确认块 5 在页面上（pypdfium2 渲染文本）
    import pypdfium2 as pdfium
    doc = pdfium.PdfDocument(pdf)
    all_text = ""
    for i in range(len(doc)):
        all_text += doc[i].get_textpage().get_text_range() + "\n"
    ok_title = "本班典型失分与建议" in all_text
    ok_item = "公式步骤得分率偏低" in all_text
    print(f"标题出现：{ok_title}；建议条目出现：{ok_item}")
    print(f"页数：{len(doc)}")
    assert ok_title and ok_item, "块 5 未渲染（可能空间不足被跳过）"
    print("✅ 真实数据端到端验证通过")
finally:
    try:
        app._on_close()
    except Exception:
        pass
    try:
        root.destroy()
    except Exception:
        pass
    cfgmod.PROJECT_ROOT = old_root
    shutil.rmtree(tmp, ignore_errors=True)
