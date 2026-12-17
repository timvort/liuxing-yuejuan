# -*- coding: utf-8 -*-
"""
report.py — 成绩单生成（Excel）与打印

版式参考阅卷精灵打印预览：
  第1行：班级/科目/项目/时间
  表头：考号 姓名 客观 总分 名次（×3 列分组）
  学生按总分降序，三列排版
  底部：考试人数/最高/最低/优秀率/及格率/低分率/均分/前10/30/50均分
  附页：题号正答率 A B C D / 客观均分 主观均分 / 分数段 / 缺考名单
"""
import os
import datetime
import subprocess


def rank_students(students):
    """竞争排名：同分同名次。返回排名列表（与 students 顺序一致）。"""
    total_sorted = sorted([s["总分"] for s in students], reverse=True)
    ranks = {}
    for i, t in enumerate(total_sorted, 1):
        if t not in ranks:
            ranks[t] = i
    return [ranks[s["总分"]] for s in students]


def _pct(v):
    """百分比单元格——判不出满分时（v 为 None）写「—」而不是「None%」。"""
    return "—" if v is None else f"{v}%"


def generate_excel(students, template, answer_key, out_path, exam_info=None,
                   stats_cfg=None, full_score=None, grade_subjective=True,
                   essay_comments=None, show_comments=False,
                   sub_cols=None, q_opts=None):
    """
    生成成绩单 xlsx。
    exam_info: {"班级": "01班", "科目": "语文", "项目": "[高三]26/09/10课时练1"}
    grade_subjective: 是否批阅主观题（False 时主观列与主观均分显示「-」）。
    essay_comments: {考号: {题号: 评语}} LLM 批改评语，show_comments=True 时生成附页。
    sub_cols: 批改的主观题号列表（v1.27.7）——主表主观按题拆成 N 小列
    （0 分写 0、未读到写 -，列数=批改题数）；None 时按学生明细里出现
    过的题号兜底，仍无则保持单「主观」列旧版式。
    """
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, Border, Side
    from openpyxl.utils import get_column_letter

    from .grading import class_stats, per_question_stats, _sub_natural_key

    if sub_cols is None:
        sub_cols = sorted({k for s in students
                           for k in (s.get("主观明细") or {})},
                          key=_sub_natural_key) if grade_subjective else []
    sub_cols = [str(c) for c in (sub_cols or [])]
    # v1.27.12：拆列只属多题主观（≥2，英语卡）；单题主观不拆列，
    # 下方单列路径直接写 s["主观分"]（本就无斜杠），与 PDF 口径一致
    split_sub = bool(grade_subjective and len(sub_cols) >= 2)

    exam_info = exam_info or {"班级": "", "科目": "", "项目": ""}
    # v1.30.12 满分优先级：① stats_cfg["full_score"]（用户手动设置，class_stats
    # 里优先于一切）；② 调用方传入的 full_score（GUI 按判分同源口径算出的
    # 真实满分）；③ 模板静态 full_score 兜底。旧代码在这里抢先用模板静态
    # 满分赋值，把 ① 永久屏蔽——用户在「设置」里手改的满分对成绩单毫无
    # 作用，只能看模板里的旧数。
    if full_score is None:
        full_score = template.get("score_scheme", {}).get("full_score")
    stats = class_stats(students, full_score=full_score, stats_cfg=stats_cfg)

    wb = Workbook()
    ws = wb.active
    ws.title = "成绩单"

    thin = Side(style="thin", color="999999")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    center = Alignment(horizontal="center", vertical="center")

    # ---- 标题 ----
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    title = (f"班级:{exam_info.get('班级','')} {exam_info.get('科目','')}成绩单 "
             f"{exam_info.get('项目','')} {now}")
    groups = 3
    ncol = 5 + len(sub_cols) if split_sub else 6    # 组内列数
    ncols = max(15, groups * ncol)
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=ncols)
    c = ws.cell(row=1, column=1, value=title)
    c.font = Font(size=14, bold=True)
    c.alignment = center

    # ---- 表头（3 列分组 × 5/6/7+ 列）----
    # v1.27.7：拆列时「主观」合并跨 N 小列（小列不写 主观1/主观2 标签）
    if split_sub:
        headers = (["考号", "姓名", "客观", "主观"]
                   + [None] * (len(sub_cols) - 1) + ["总分", "名次"])
    else:
        headers = ["考号", "姓名", "客观", "主观", "总分", "名次"]
    for g in range(groups):
        base = g * ncol + 1
        for j, h in enumerate(headers):
            cell = ws.cell(row=2, column=base + j)
            cell.font = Font(bold=True, size=11)
            cell.alignment = center
            cell.border = border
            if h is not None:
                cell.value = h
        if split_sub:
            ws.merge_cells(start_row=2, start_column=base + 3,
                           end_row=2, end_column=base + 2 + len(sub_cols))

    # ---- 学生数据 ----
    present = [s for s in students if not s["缺考"]]
    # 名次按总分降序排（同分同名次），按排名顺序填
    ordered = sorted(present, key=lambda s: -s["总分"])
    # v1.30.12：名次一次算好复用——旧代码在学生循环体内每次都重算一遍
    # rank_students(ordered)（O(n² log n)，600 人实测 0.204s）
    ordered_ranks = rank_students(ordered)
    rows_per_group = max(1, (len(ordered) + groups - 1) // groups)
    for idx, s in enumerate(ordered):
        g = idx // rows_per_group
        r = 3 + (idx % rows_per_group)
        base = g * ncol + 1
        if split_sub:
            d = s.get("主观明细") or {}
            sub_vals = ["-" if d.get(k) is None else d[k] for k in sub_cols]
        else:
            # v1.27.8：「-」缩窄符只用于英语卡拆列版式；斜杠/单列旧版式
            # （其它模板）保持「—」
            sub_vals = ["—" if not grade_subjective else s["主观分"]]
        vals = ([s["考号"], s["姓名"], s["客观分"]] + sub_vals
                + [s["总分"], ordered_ranks[idx]])
        for j, v in enumerate(vals):
            cell = ws.cell(row=r, column=base + j, value=v)
            cell.alignment = center
            cell.border = border
            if j in (ncol - 2, ncol - 1):
                cell.font = Font(bold=True)

    # ---- 底部统计 ----
    bottom_row = 3 + rows_per_group + 1
    stat_headers = ["班级", "考试人数", "最高分", "最低分", "优秀率", "及格率",
                    "低分率", "均分", "前10均分", "前30均分", "前50均分"]
    for j, h in enumerate(stat_headers):
        cell = ws.cell(row=bottom_row, column=j + 1, value=h)
        cell.font = Font(bold=True)
        cell.border = border
        cell.alignment = center
    stat_vals = [exam_info.get("班级", ""), stats["考试人数"], stats["最高分"],
                 stats["最低分"], _pct(stats["优秀率"]), _pct(stats["及格率"]),
                 _pct(stats["低分率"]), stats["均分"], stats["前10均分"],
                 stats["前30均分"], stats["前50均分"]]
    for j, v in enumerate(stat_vals):
        cell = ws.cell(row=bottom_row + 1, column=j + 1, value=v)
        cell.border = border
        cell.alignment = center

    # ---- 附页：正答率与分段 ----
    ws2 = wb.create_sheet("统计")
    questions = sorted(answer_key.keys())
    qstats = per_question_stats(ordered, answer_key, questions,
                                q_opts=q_opts)

    ws2.cell(row=1, column=1, value=f"题号正答率统计（{exam_info.get('科目','')}）").font = Font(bold=True, size=13)
    # v1.27.6：选项列数动态（英语卡 36-40 七选一 → A-G 7 列）
    # v1.27.7：选项逐题出列——每题行只写到自己用到的字母，未用列写空串
    n_opt = max((len(st) - 2) for st in qstats.values()) if qstats else 4
    letters = list("ABCDEFG"[:n_opt])
    hdr = ["题号", "答案", "正答率"] + letters
    for j, h in enumerate(hdr, 1):
        cell = ws2.cell(row=2, column=j, value=h)
        cell.font = Font(bold=True)
        cell.border = border
        cell.alignment = center
    row = 3
    for q in questions:
        st = qstats.get(q)
        if not st:
            continue
        vals = [q, st.get("答案", ""), f"{st['正答率']}%"] \
               + [f"{st[o]}%" if o in st else "" for o in letters]
        for j, v in enumerate(vals, 1):
            cell = ws2.cell(row=row, column=j, value=v)
            cell.border = border
            cell.alignment = center
        row += 1

    # 汇总行
    row += 1
    # v1.27.8：占位符恒「—」（缩窄"-"只用于英语卡拆列格，拆列必在批主观时）
    sub_avg = "—" if not grade_subjective else stats['主观均分']
    summary = [f"人数：{stats['考试人数']}",
               f"客观均分：{stats['客观均分']}",
               f"主观均分：{sub_avg}",
               f"平均分：{stats['均分']}",
               f"最高分：{stats['最高分']}",
               f"最低分：{stats['最低分']}"]
    for j, v in enumerate(summary, 1):
        ws2.cell(row=row, column=j, value=v).border = border
    row += 1
    # v1.30.12：分数段与 PDF 侧同一份算法（grading.score_segments），标签逐字
    # 一致；判不出满分时写「?」而不是「None」
    seg = "，".join(f"{k}：{v}人" for k, v in stats.get("分数段", {}).items())
    full_txt = stats.get("满分") or "?"
    ws2.cell(row=row, column=1, value=f"分数段（满分{full_txt}）：{seg}").border = border
    row += 1
    absent = stats.get("缺考", [])
    ws2.cell(row=row, column=1,
             value="缺考：" + ("，".join(absent) if absent else "无")).border = border

    # 列宽
    for j in range(1, ncols + 1):
        ws.column_dimensions[get_column_letter(j)].width = 9
    for j in range(1, 8):
        ws2.column_dimensions[get_column_letter(j)].width = 10

    # ---- 附页：主观评语（LLM 批改，show_comments=True 时生成）----
    if show_comments and essay_comments:
        ws3 = wb.create_sheet("主观评语")
        ws3.cell(row=1, column=1, value="主观题评语").font = Font(bold=True, size=13)
        hdr3 = ["考号", "姓名", "题号", "评语"]
        for j, h in enumerate(hdr3, 1):
            c = ws3.cell(row=2, column=j, value=h)
            c.font = Font(bold=True); c.border = border; c.alignment = center
        r3 = 3
        name_map = {s["考号"]: s["姓名"] for s in students}
        for no, comments in essay_comments.items():
            if not comments:
                continue
            for sid, cmt in comments.items():
                vals = [no, name_map.get(no, ""), sid, cmt]
                for j, v in enumerate(vals, 1):
                    cell = ws3.cell(row=r3, column=j, value=v)
                    cell.border = border; cell.alignment = center
                r3 += 1
        for j, w in zip(range(1, 5), [14, 12, 10, 60]):
            ws3.column_dimensions[get_column_letter(j)].width = w

    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    # ---- 打印页面：横向 A4、缩放为一页宽、水平居中（阅卷精灵式直接可打印）----
    from openpyxl.worksheet.properties import PageSetupProperties
    from openpyxl.worksheet.page import PageMargins
    for _ws in wb.worksheets:
        _ws.page_setup.orientation = "landscape"
        _ws.page_setup.paperSize = 9            # A4
        _ws.page_setup.fitToWidth = 1
        _ws.page_setup.fitToHeight = 0
        _ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
        _ws.print_options.horizontalCentered = True
        _ws.page_margins = PageMargins(left=0.4, right=0.4, top=0.5, bottom=0.5)
    wb.save(out_path)
    return out_path, stats


def print_excel(path):
    """用系统默认程序（Excel/WPS）打开并打印。"""
    if not os.path.exists(path):
        raise FileNotFoundError(path)
    # 优先用 Excel COM 直接打印（整本：成绩单 + 统计附页）
    try:
        import win32com.client
        excel = win32com.client.Dispatch("Excel.Application")
        excel.Visible = False
        wb = excel.Workbooks.Open(path)
        wb.PrintOut()
        wb.Close(False)
        excel.Quit()
        return "已发送到默认打印机"
    except Exception:
        os.startfile(path, "print")  # type: ignore[attr-defined]
        return "已用系统默认程序发送打印"


def preview_excel(path):
    """打印预览（阅卷精灵式，先看后打）：优先用 Excel COM 逐表打开打印预览
    窗口，用户在预览里可直接打印或关闭；没有 Excel 时回退为用系统默认程序
    打开文件（用户可在里面自行预览/打印）。"""
    if not os.path.exists(path):
        raise FileNotFoundError(path)
    try:
        import win32com.client
        excel = win32com.client.Dispatch("Excel.Application")
        excel.Visible = True
        wb = excel.Workbooks.Open(path)
        for ws in wb.Worksheets:
            ws.PrintPreview()
        wb.Close(False)
        excel.Quit()
        return "打印预览已关闭"
    except Exception:
        os.startfile(path)  # type: ignore[attr-defined]
        return "已用系统默认程序打开（Excel 打印预览不可用）"
