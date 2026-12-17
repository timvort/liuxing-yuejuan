# -*- coding: utf-8 -*-
"""report_pdf.py — 打印成绩单 PDF 生成与打印（v1.16.0）

版式对齐阅卷精灵打印预览（默认纵向 A4，一页四块，自上而下）：
  块1 成绩主表：按总分降序，每栏 5 列（考号/姓名/客观/总分/班·年名次），
      一行并排 3 栏，人数多自动续页；
  块2 班级对比统计表：两行（本班/全部），列=班级、考试人数、最高分、最低分、
      客观均分、主观均分、均分、前10/30/50均分（无优秀率/及格率/低分率）；
  块3 逐题正答率表：每题一列（题号+正确答案、正答率、A/B/C/D 各选项百分比）；
  块4 底部：分数段（边界含上不含下，如 (60-50]:7人）+ 缺考名单。

每班一份：勾选 N 个班生成 N 份，按班级号排序，PageBreak 分页不混班。

技术路线：reportlab 生成 PDF（Win7 兼容，不依赖新系统 API）→
预览=系统默认阅读器打开（所见即所得）；打印=ShellExecute "printto"
指定打印机（失败回退 "print" 默认打印机）。
"""
import os
import math

PAPERS = {"A4": (210.0, 297.0), "B5": (176.0, 250.0), "32开": (130.0, 184.0)}

# 中文字体（黑体优先；Win7/Win10 均自带）
_FONT_CANDIDATES = [
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\simfang.ttf",
    r"C:\Windows\Fonts\simsun.ttc",
]
_font_name = None


def _ensure_font():
    """注册中文字体，返回可用的字体名（进程内只注册一次）。"""
    global _font_name
    if _font_name:
        return _font_name
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    for path in _FONT_CANDIDATES:
        if not os.path.exists(path):
            continue
        try:
            name = "CNFont"
            if path.lower().endswith(".ttc"):      # ttc 集合：子字体逐个尝试
                ok = False
                for idx in (0, 1):
                    try:
                        pdfmetrics.registerFont(TTFont(name, path,
                                                       subfontIndex=idx))
                        ok = True
                        break
                    except Exception:
                        continue
                if ok:
                    _font_name = name
                    return name
            else:
                pdfmetrics.registerFont(TTFont(name, path))
                _font_name = name
                return name
        except Exception:
            continue
    _font_name = "Helvetica"      # 极端情况：无中文字体，内容仍能生成
    return _font_name


def paper_size(name, orientation):
    """纸张名 + 方向 → (宽mm, 高mm)。portrait=纵向（默认）/landscape=横向。"""
    w, h = PAPERS.get(name, PAPERS["A4"])
    if (orientation or "portrait").lower().startswith("land"):
        w, h = h, w
    return w, h


def build_report_pdf(class_blocks, all_block, exam_info, settings, out_path):
    """生成成绩单 PDF。

    class_blocks: [(班名, block_dict), ...] 按班级号排序——勾几个班几份；
        「全部」整份用 ("__ALL__", all_block) 传入。
    all_block: 全部学生的统计块（对比表「全部」行 + 全部份的取数）。
    exam_info: {"科目": "物理", "项目": "..."}；settings 见 print_settings()。
    返回 out_path。"""
    from reportlab.lib.pagesizes import mm
    from reportlab.lib.units import cm
    from reportlab.pdfgen import canvas as pdfcanvas
    from reportlab.lib import colors

    font = _ensure_font()
    pw, ph = paper_size(settings.get("paper", "A4"),
                        settings.get("orientation", "portrait"))
    W, H = pw * mm, ph * mm
    # v1.21.0 单位纠错：边距设置单位是「厘米」，此前误乘 mm（1.0*mm=1 毫米），
    # 0.3 边距实际只渲染 0.3 毫米——用户看到的"贴纸边"根源。现按 cm 换算。
    ml = float(settings.get("margin_l", 1.0)) * cm   # 左边距默认 1cm
    mr = float(settings.get("margin_r", 0.3)) * cm
    mt = float(settings.get("margin_t", 0.2)) * cm
    mb = float(settings.get("margin_b", 0.2)) * cm
    # v1.21.1 单位纠错②：margin_l/r 是厘米值，此前当毫米减（210-1-0.3=208.7mm，
    # 实际可用 210-10-3=197mm）→ 三栏正答率表按 208.7mm 排，第三栏 D 列整列
    # 排出页面外。厘米 ×10 换成毫米再减。
    usable_w_mm = pw - float(settings.get("margin_l", 1.0)) * 10 \
        - float(settings.get("margin_r", 0.3)) * 10

    c = pdfcanvas.Canvas(out_path, pagesize=(W, H))
    import datetime
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")

    gray = colors.HexColor("#666666")
    dark = colors.HexColor("#222222")
    line = colors.HexColor("#999999")
    hdr_bg = colors.HexColor("#EEEEEE")
    gray_row = colors.HexColor("#DDDDDD")     # 正答率低于阈值的行底纹
    # 正答率标灰阈值（%）：0/留空 = 不标；异常值回退默认 60
    try:
        qthr = float(settings.get("qstat_gray", 60) or 0)
    except (TypeError, ValueError):
        qthr = 60.0
    if qthr <= 0:
        qthr = None

    def draw_table(x, y_top, col_ws_mm, rows, row_h, font_size=8.2,
                   header_bg=None, row_bg=None, col_fonts=None):
        """col_fonts: 逐列字号（v1.27.7，主观小列分值小一号用）；
        None/越界的列用 font_size。"""
        col_fonts = col_fonts or []
        """画表格（自 y_top 向下）。返回表格底 y。
        row_bg: callable(row_index, row) -> 底色或 None（v1.19.0，行级底纹，
        如正答率低于阈值标灰；表头行除外）。"""
        widths = [w * mm for w in col_ws_mm]
        y = y_top
        for ri, row in enumerate(rows):
            y -= row_h
            bg = None
            if ri == 0 and header_bg is not None:
                bg = header_bg
            elif row_bg is not None:
                try:
                    bg = row_bg(ri, row)
                except Exception:
                    bg = None
            if bg is not None:
                c.setFillColor(bg)
                c.rect(x, y, sum(widths), row_h, stroke=0, fill=1)
            c.setStrokeColor(line)
            c.setLineWidth(0.4)
            c.rect(x, y, sum(widths), row_h, stroke=1, fill=0)
            cx = x
            c.setFont(font, font_size)
            # v1.27.7 合并格语义统一为「右跨列」：None 格延续其左侧文字格，
            # 文字在本格+后继连续 None 格的整段内居中；合并段内部不画分隔
            # 线，段结束接普通格处补竖线。组表头（主观跨 N 小列）与正答率
            # 「无人作答」合并行共用。
            for ci, cell in enumerate(row):
                cw = widths[min(ci, len(widths) - 1)]
                fs = (col_fonts[ci] if ci < len(col_fonts)
                      and col_fonts[ci] else font_size)
                c.setFont(font, fs)
                if cell is None and ci > 0:
                    nxt = row[ci + 1] if ci + 1 < len(row) else None
                    if ci < len(widths) - 1 and nxt is not None:
                        c.line(cx + cw, y, cx + cw, y + row_h)
                    cx += cw
                    continue
                c.setFillColor(dark)
                txt = str(cell if cell is not None else "")
                span = cw
                k = ci + 1
                while k < len(row) and row[k] is None and k < len(widths):
                    span += widths[min(k, len(widths) - 1)]
                    k += 1
                # 超宽截断（不缩字号，保持可读）
                avail = span - 1.5
                while (c.stringWidth(txt, font, fs) > avail
                       and len(txt) > 1):
                    txt = txt[:-1]
                c.drawCentredString(cx + span / 2,
                                    y + row_h / 2 - fs * 0.38, txt)
                # 右分隔线：合并延续（下一格 None）不画；行尾短于网格时
                # 也要画——封住 A-D 题行用到区域的右边界（v1.27.7）
                at_row_end = ci + 1 >= len(row)
                nxt = None if at_row_end else row[ci + 1]
                if ci < len(widths) - 1 and (at_row_end
                                             or nxt is not None):
                    c.line(cx + cw, y, cx + cw, y + row_h)
                cx += cw
        return y

    blocks = [(nm, blk) for nm, blk in class_blocks]
    for bi, (cls_name, blk) in enumerate(blocks):
        if bi > 0:
            c.showPage()
        # ---- 标题 ----
        y = H - mt
        c.setFont(font, 12)
        c.setFillColor(dark)
        scope = "" if cls_name == "__ALL__" else cls_name
        c.drawCentredString(W / 2, y - 5 * mm,
                            f"{scope}{exam_info.get('科目', '')}成绩单")
        c.setFont(font, 8)
        c.setFillColor(gray)
        c.drawCentredString(W / 2, y - 9.5 * mm,
                            f"{exam_info.get('项目', '')}　{now}")
        y -= 12 * mm

        # ---- 块1 成绩主表：3 栏并排 ×5/6/7 列（主观拆列时 2 栏 ×N 列）----
        # v1.27.5：有主观分时在「客观」右侧加「主观」列（逐题分「/」连写，
        # 如通用卡 "12/8"、英语卡 "7.5/7/20"）；考号去前导 0 缩窄
        # （"000641538"→"641538"，省出的宽度给主观列）。列宽核算（8.2pt）：
        # "641538"≈9.7mm、主观 "7.5/7/20"≈12.1mm，均含 1.5mm 内边距后装得下；
        # 63.5×3 栏 + 2×3mm 缝 = 196.5 ≤ 197mm 可用。旧存盘统计（5 元素行）
        # 自动走 5 列版式，重算成绩后出新列。
        # v1.27.7：主观按题拆小列（blk["sub_cols"] 认列，0 分写 0、
        # 未读到写 -，列数=批改题数）。≤2 题仍 3 栏（单栏 7 列 61.5mm）；
        # ≥3 题（英语卡 3 题）单栏 8 列塞不下 197mm，改 2 栏（78mm/栏，
        # 行数翻倍后主表+对比+正答率在 A4 竖版一页内仍放得下）。旧存盘
        # 统计无 sub_cols 自动走斜杠旧版式，重算成绩后出新列。
        rows = blk.get("rows") or []
        rows = [[(str(r[0]).lstrip("0") or str(r[0])), *r[1:]] for r in rows]
        sub_cols = blk.get("sub_cols") or []
        main_fs = 8.2            # 主表字号：拆列压缩时降 7.5（分支内改）
        # v1.27.12：拆列只认多题（≥2，英语卡）；单题主观走下方 6 列版式、
        # 主观列按块里 sub_cols 缩窄（15.5mm 是三题斜杠连写的宽度，
        # 单题只放一个分值 9mm 足够）
        has_sub_cols = len(sub_cols) >= 2 and bool(rows)
        has_sub = bool(blk.get("has_sub")) or bool(rows and len(rows[0]) == 6)
        if has_sub_cols:
            nsub = len(sub_cols)
            # 组表头（v1.27.7）：「主观」一格合并跨 N 小列，小列不写
            # 主1/主2 标签——None 即与左格合并（draw_table 认 None）
            headers = (["考号", "姓名", "客观", "主观"]
                       + [None] * (nsub - 1) + ["总分", "班/年"])
            # 3 栏回归（v1.27.7 二次压缩，用户实测 2 栏太松）：主表整表
            # 7.5pt、主观小列再小一点 7.2pt，主观列只留分值位——首题可能
            # 有小数（13.5）7.5mm，整数题（≤25）5mm；单栏 62mm，3 栏 +
            # 2 缝 = 195 ≤ 197mm，学号+成绩+排名三组一页排得下
            main_fs = 7.5
            col_fonts = [None] * 3 + [7.2] * nsub + [None, None]
            if nsub >= 3:
                groups = 3
                col_ws = [10.5, 13, 6, 7.5] + [5] * (nsub - 1) + [6, 9]
            else:              # 2 题：单栏 7 列 61mm ×3 栏 + 缝 = 189
                groups = 3
                main_fs = 7.5
                col_ws = [10.5, 13, 6, 7.5, 7, 6, 9]
                col_fonts = [None] * 3 + [7.2] * nsub + [None, None]
        elif has_sub:
            groups = 3
            headers = ["考号", "姓名", "客观", "主观", "总分", "班/年"]
            # v1.27.12：单题主观（块带 sub_cols）主观格只放一个分值，
            # 列宽 15.5（三题斜杠连写）缩到 9mm
            w_sub = 9 if len(sub_cols) == 1 else 15.5
            col_ws = [11.5, 13, 6.5, w_sub, 7.5, 10]  # 单栏 6 列（mm）
        else:
            groups = 3
            headers = ["考号", "姓名", "客观", "总分", "班/年"]
            col_ws = [13, 14, 8, 9, 10]              # 单栏 5 列（mm），计 54
        gap = 3
        group_w = sum(col_ws) + gap          # 63mm × 3 栏 = 189 ≤ 197 可用
        if group_w * groups > usable_w_mm:   # 窄纸（32开）时压列宽
            scale = (usable_w_mm - 2 * gap) / (groups * sum(col_ws))
            col_ws = [w * scale for w in col_ws]
            group_w = sum(col_ws) + gap
        n = len(rows)
        rows_per_group = max(1, math.ceil(n / groups)) if n else 1
        row_h = 4.7 * mm
        for g in range(groups):
            gx = ml + g * group_w * mm
            draw_table(gx, y, col_ws, [headers], row_h, font_size=main_fs,
                       header_bg=hdr_bg)
        y_body = y - row_h
        for g in range(groups):
            gx = ml + g * group_w * mm
            grp = rows[g * rows_per_group:(g + 1) * rows_per_group]
            if grp:
                draw_table(gx, y_body, col_ws, grp, row_h, font_size=main_fs,
                           col_fonts=col_fonts if has_sub_cols else None)
        y = y_body - rows_per_group * row_h - 3 * mm

        # ---- 块2 班级对比统计表（本班 / 全部）----
        cmp_headers = ["班级", "人数", "最高分", "最低分", "客观均分", "主观均分",
                       "均分", "前10均分", "前30均分", "前50均分"]
        name_this = "全部" if cls_name == "__ALL__" else cls_name
        cmp_rows = [cmp_headers, [name_this, *blk.get("compare", [])]]
        if cls_name != "__ALL__" and all_block.get("compare"):
            cmp_rows.append(["全部", *all_block["compare"]])
        cmp_col_ws = [13, 9, 11, 11, 12, 12, 11, 12, 12, 12]
        scale = usable_w_mm / sum(cmp_col_ws)
        if scale < 1:
            cmp_col_ws = [w * scale for w in cmp_col_ws]
        y = draw_table(ml, y, cmp_col_ws, cmp_rows, 4.8 * mm, font_size=7.8,
                       header_bg=hdr_bg)
        y -= 3 * mm

        # ---- 块3 逐题正答率表：三栏（v1.21.0 选项拆列；v1.27.6 选项数动态）----
        # 每栏纵向排 ceil(题数/3) 题。栏内表格列：题号 | 正答率 | 选项×N
        # （N=2+选项数，由 qstats 行长决定：物理 A-D 4 列，英语卡 36-40
        # 七选一 A-G 7 列）。全 0% 题（无人作答）：选项各列**合并为一格**
        # 写「无人作答」，不占列。低于阈值整行（所有列）标灰。
        qstats = blk.get("qstats") or []
        if qstats:
            gap3 = 3
            # v1.27.7 分组：以第一道宽选项题（>4 选项，如 36-40 七选一）为界
            # ——之前的题平摊前两组（表头只到 D，不摆用不到的 EFG 列），
            # 宽选项题及其后排最后一组（表头到 G）；无宽选项题则均分三组。
            first_wide = next((i for i, q in enumerate(qstats)
                               if len(q) - 2 > 4), None)
            if first_wide is None or len(qstats) < 3:
                ncols0 = 3 if len(qstats) >= 3 else len(qstats)
                per_col0 = math.ceil(len(qstats) / ncols0)
                groups_rows = [qstats[i * per_col0:(i + 1) * per_col0]
                               for i in range(ncols0)]
            else:
                front, tail = qstats[:first_wide], qstats[first_wide:]
                half = math.ceil(len(front) / 2)
                groups_rows = [front[:half], front[half:], tail]
            groups_rows = [g for g in groups_rows if g]
            per_col = max(len(g) for g in groups_rows)
            # 题号列按「题号+答案」最长串实测宽度：固定 7mm 时 "10BCD"
            # 超宽被截断成 "10BC"（2026-11-30 物理第10题打印丢 D 的根因）。
            q_txt_w = max((c.stringWidth(str(q[0]), font, 7.4)
                           for q in qstats), default=0.0)
            q_col_w = max(7.0, q_txt_w / mm + 2.0)

            def _qstat_row(q):
                if all(str(v).strip().rstrip("%") in ("0", "0.0")
                       for v in q[2:]):
                    # 无人作答：题号/正答率 + 本题选项各列合并一格
                    return [q[0], q[1], "无人作答"] + [None] * (len(q) - 3)
                return list(q)

            top3 = y
            gx = ml
            for grp in groups_rows:
                # v1.27.7c：三组统一列宽（mm 直传 draw_table）——题号列按
                # 内容实测（见上 q_col_w）、正答率 9.9（装下三字表头）、
                # 选项 8（"100%" 不截断）；组间 3mm
                g_opt = max(len(q) for q in grp) - 2
                g_hdr = ["题号", "正答率"] + list("ABCDEFG"[:g_opt])
                g_ws = [q_col_w, 9.9] + [8.0] * g_opt
                g_w = sum(g_ws)
                data = [g_hdr] + [_qstat_row(q) for q in grp]

                def _row_bg(ri, row):
                    if qthr is None or ri == 0:
                        return None
                    try:
                        v = float(str(row[1]).strip().rstrip("%"))
                    except (TypeError, ValueError):
                        return None
                    return gray_row if v < qthr else None

                draw_table(gx, top3, g_ws, data,
                           4.6 * mm, font_size=7.4, header_bg=hdr_bg,
                           row_bg=_row_bg)
                # gx 是画布 pt 坐标：组宽/缝是 mm，必须换算（v1.27.7b
                # 修：此前直接加 mm 数，三组表叠在一起）
                gx += (g_w + gap3) * mm
            y = top3 - (per_col + 1) * 4.6 * mm - 3 * mm

        # ---- 块4 分数段 + 缺考 ----
        c.setFont(font, 8)
        c.setFillColor(dark)
        bins = blk.get("bins") or []
        if bins:
            c.drawString(ml, y - 3 * mm, "分数段：" + "，".join(bins))
            y -= 6 * mm
        absent = blk.get("absent") or []
        txt = "缺考：" + ("，".join(absent) if absent else "无")
        while c.stringWidth(txt, font, 8) > W - ml - mr and len(txt) > 4:
            txt = txt[:int(len(txt) * 0.9)] + "…"
        c.drawString(ml, y - 3 * mm, txt)
        y -= 7 * mm

        # ---- 块5 本班典型失分与建议（v1.22.0，可选：智能阅后由大模型生成）----
        # 内容只在生成 PDF 时经内存传入，不写盘；空间不足时静默跳过不出错。
        advice = blk.get("advice") or []
        if advice:
            need = (len(advice) + 1) * 3.6 * mm + 2 * mm
            if y - need >= mb:
                c.setFont(font, 8.5)
                c.setFillColor(dark)
                c.drawString(ml, y - 2 * mm, "本班典型失分与建议")
                yy = y - 6 * mm
                c.setFont(font, 7.5)
                for ln in advice:
                    t = str(ln)
                    while (c.stringWidth(t, font, 7.5) > W - ml - mr
                           and len(t) > 4):
                        t = t[:len(t) - 1] + "…"
                    c.drawString(ml, yy, "· " + t)
                    yy -= 3.6 * mm
            # 空间不够：跳过渲染（打印不被阻塞）

    c.save()
    return out_path


# ---------------- 系统打印机（Win7 兼容：pywin32 / ShellExecute）----------------

def list_printers():
    """([(名称, 状态文本, 是否默认)], 默认打印机名)。无 win32print 返回空。"""
    try:
        import win32print
    except ImportError:
        return [], None
    try:
        default = win32print.GetDefaultPrinter()
    except Exception:
        default = None
    out = []
    try:
        flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
        for p in win32print.EnumPrinters(flags):
            name = p[2] if isinstance(p, (tuple, list)) and len(p) > 2 else str(p)
            out.append((name, "", name == default))
    except Exception:
        pass
    return out, default


def set_default_printer(name):
    import win32print
    win32print.SetDefaultPrinter(name)


def resolve_printer(name):
    """把（可能来自旧电脑的）记忆打印机名解析成本机当前可用的名字。

    换电脑后 config.json 里记的是旧机器的打印机名（如「导出为WPS PDF」），
    新机器没有这个名字 → GDI 建 DC 失败、回落 ShellExecute 也指向不存在的
    名字，表现就是「换新打印机连不上」。这里统一按本机实际列表解析：
      记忆名仍在本机列表 → 原样用（尊重上次选择）；
      不在 → 回退系统默认，再退列表第一台；
      一个打印机都没有 / 没装 win32print → 原样交回，让底层给出明确错误。

    返回 (实际要用的名字, 提示文本)；提示为空表示未发生回退。
    """
    printers, default = list_printers()
    names = [n for n, _s, _d in printers]
    if not names:
        return name, ""
    if name and name in names:
        return name, ""
    if default and default in names:
        return default, ("记忆的打印机「%s」在本机不存在，已改用系统默认「%s」"
                         % (name or "（空）", default))
    return names[0], ("记忆的打印机「%s」在本机不存在，已改用「%s」"
                      % (name or "（空）", names[0]))


def _mfc_search_dirs():
    """mfc140u.dll 可能躺着的目录（打包版/源码版都覆盖）。"""
    import sys
    dirs = []
    meipass = getattr(sys, "_MEIPASS", None)     # PyInstaller 打包版
    if meipass:
        dirs += [os.path.join(meipass, "pythonwin"), meipass]
    exe_dir = os.path.dirname(getattr(sys, "executable", "") or "")
    if exe_dir:
        dirs += [exe_dir,
                 os.path.join(exe_dir, "_internal"),
                 os.path.join(exe_dir, "_internal", "pythonwin")]
    return dirs


def preload_mfc_runtime():
    """把 MFC 运行库 mfc140u.dll 预先加载进本进程（找不到就静默跳过）。

    为什么需要：直连打印用的 win32ui.pyd **静态链接 MFC**，缺 mfc140u.dll 时
    `import win32ui` 直接报「DLL load failed while importing win32ui: 找不到
    指定的模块」——2026-12-11 用户另一台电脑打印失败的根因（那台机器没装
    MFC 运行库，而旧程序包没带这个 DLL：PyInstaller 默认排除 C:\\Windows 下
    的一切 DLL，_win_includes 只放行 CRT，没放行 MFC）。

    新程序包已把它放进 _internal/pythonwin/；这里再兜一层：只要 DLL 在程序
    目录附近（哪怕是老师手工拷进去的），先加载好，win32ui 就能正常导入。
    返回 True 表示本进程里已经有 mfc140u.dll。"""
    try:
        import ctypes
    except Exception:
        return False
    try:                       # 系统装了 MFC 运行库 → 直接命中
        ctypes.WinDLL("mfc140u.dll")
        return True
    except Exception:
        pass
    for d in _mfc_search_dirs():
        p = os.path.join(d, "mfc140u.dll")
        if not os.path.isfile(p):
            continue
        try:
            ctypes.WinDLL(p)
            return True
        except Exception:
            continue
    return False


def _fail_hint(why1, why2):
    """把两条底层报错翻译成老师能照着做的下一步（纯文本，拼进最终异常）。"""
    tips = []
    s1 = str(why1)
    if "win32ui" in s1 and ("DLL load failed" in s1 or "找不到指定的模块" in s1):
        tips.append("直连打印组件不完整（缺 MFC 运行库 mfc140u.dll）——"
                    "请换用新版程序包，或在这台电脑上安装"
                    "「Microsoft Visual C++ 2015-2022 Redistributable (x64)」")
    if "ShellExecute" in str(why2):
        tips.append("系统里没有能按指定打印机代打 PDF 的程序（.pdf 没关联"
                    "支持 printto 的阅读器）——可先点「预览」，在阅读器里选打印机打印")
    if not tips:
        tips.append("请检查打印机是否在线，或在页面设置里另选打印机")
    return "；".join(tips)


def print_pdf(path, printer=None, dry_run=False):
    """打印 PDF：默认走【GDI 直打】——pypdfium2 逐页渲染成位图、
    PIL ImageWin.Dib 经打印机 DC 直接送打印队列，不拉起 WPS/Adobe 等
    任何 PDF 程序（v1.27.3：此前 ShellExecute "printto" 把 PDF 委托给
    系统关联程序代打，装了 WPS 的机器每次打印都被拉起 WPS，慢且弹窗）。
    直打失败（缺 win32ui/驱动异常等）回落 ShellExecute 旧路径。

    dry_run=True：完整走直打链路（建 DC→StartDoc→逐页渲染绘制→
    EndPage）最后 AbortDoc 丢弃作业——不出纸，供自检/诊断用。

    版面：PDF 整页按比例缩放进【可打印区域】（HORZRES×VERTRES，GDI
    打印机 DC 原点即其左上角）并居中——硬件不可打印边（4-5mm）不会被
    裁，代价是整页约缩小 3-5%（成绩单肉眼不可辨）。渲染精度按打印机
    LOGPIXELS 但封顶 300 DPI（Win7 低内存机安全，文字已清晰）。"""
    if not os.path.exists(path):
        raise FileNotFoundError(path)
    # 换电脑后记忆的旧打印机名往往已不存在，先按本机实际列表解析（否则直连
    # 与回落都用同一个无效名字，必然连不上）。提示随成功消息回传写进日志。
    name, note = resolve_printer(printer)
    tail_msg = ("（%s）" % note) if note else ""
    try:
        import win32con
        import win32print
        import pypdfium2 as pdfium
        from PIL import ImageWin
        try:
            import win32ui
        except ImportError:
            # 旧程序包没带 mfc140u.dll（PyInstaller 不收 Windows 目录下的 MFC）：
            # 程序目录里有、或系统装了 MFC 运行库，就在这里救回来再试一次。
            preload_mfc_runtime()
            import win32ui

        name = name or win32print.GetDefaultPrinter()
        dc = win32ui.CreateDC()
        dc.CreatePrinterDC(name)
        try:
            logpix = dc.GetDeviceCaps(win32con.LOGPIXELSX) or 300
        except Exception:
            logpix = 300
        dpi = max(150, min(300, logpix))
        horz = dc.GetDeviceCaps(win32con.HORZRES)
        vert = dc.GetDeviceCaps(win32con.VERTRES)
        if horz <= 0 or vert <= 0:
            raise OSError("打印机驱动未上报可打印区域")

        pdf = pdfium.PdfDocument(path)
        n_pages = len(pdf)
        dc.StartDoc(os.path.basename(path))
        try:
            for i in range(n_pages):
                page = pdf[i]
                bmp = page.render(scale=dpi / 72.0)
                pil = bmp.to_pil().convert("RGB")
                w, h = pil.size
                scale = min(horz / w, vert / h)
                dw, dh = max(1, int(w * scale)), max(1, int(h * scale))
                x0 = (horz - dw) // 2
                y0 = (vert - dh) // 2
                dib = ImageWin.Dib(pil)
                dc.StartPage()
                dib.draw(dc.GetHandleOutput(), (x0, y0, x0 + dw, y0 + dh))
                dc.EndPage()
            if dry_run:
                dc.AbortDoc()       # 丢弃作业：链路验证不出纸
                return (f"dry_run 直打链路 OK：{n_pages} 页 @ {dpi}dpi → "
                        f"{name}{tail_msg}（可打印区 {horz}x{vert}px，作业已丢弃）")
        finally:
            if not dry_run:
                dc.EndDoc()
            dc.DeleteDC()
        return f"已直连打印机打印 {n_pages} 页：{name}{tail_msg}（不再经过 WPS）"
    except Exception as _why:
        # 直打不可用（打印机离线/驱动异常/缺 win32ui）：回落系统委托路径
        # （由系统关联的 PDF 程序代打，如 WPS——打印机能响应时优先直打）。
        # dry_run 绝不进回落（ShellExecute/startfile 是真实打印动作）。
        if dry_run:
            raise
        try:
            import win32api
            if name:
                win32api.ShellExecute(0, "printto", path, f'"{name}"',
                                      os.path.dirname(path) or ".", 0)
                return (f"已发送到打印机：{name}{tail_msg}"
                        f"（直打未成功：{_why}；可能由 WPS 等代打）")
            win32api.ShellExecute(0, "print", path, None,
                                  os.path.dirname(path) or ".", 0)
            return "已发送到默认打印机（直打未成功，可能由 WPS 等代打）"
        except Exception as why2:
            # 系统委托也不收（多半打印机不在线）：明确报错，别让老师以为
            # 打出去了。旧版最后会 os.startfile 静默再试一次——实测只会
            # 悄悄拉起 WPS 然后什么也打不出来，已去掉。
            raise OSError(f"打印失败：直连与系统委托均未成功（{_why}；"
                          f"{why2}）。{_fail_hint(_why, why2)}") from why2


def preview_pdf(path):
    """用系统默认 PDF 阅读器打开（预览所见即所得）。"""
    if not os.path.exists(path):
        raise FileNotFoundError(path)
    os.startfile(path)                  # type: ignore[attr-defined]
    return "已打开打印预览（PDF）"


def build_wrong_pdf(wrong_blocks, exam_info, settings, out_path):
    """错题名单 PDF（v1.30.2「打印错题名单」）：每道选择题按错误选项分组
    列出选错的学生。

    wrong_blocks: [(班名, [题目dict, ...]), ...]——题目dict 见
    grading.wrong_answer_groups 返回结构。每班一份不混班。
    settings: 打印设置（paper/orientation/margin_*，厘米边距）。
    返回 out_path。"""
    from reportlab.lib.pagesizes import mm
    from reportlab.lib.units import cm
    from reportlab.pdfgen import canvas as pdfcanvas
    from reportlab.lib import colors

    font = _ensure_font()
    pw, ph = paper_size(settings.get("paper", "A4"),
                        settings.get("orientation", "portrait"))
    W, H = pw * mm, ph * mm
    ml = float(settings.get("margin_l", 1.0)) * cm
    mr = float(settings.get("margin_r", 0.3)) * cm
    mt = float(settings.get("margin_t", 0.2)) * cm
    mb = float(settings.get("margin_b", 0.2)) * cm
    x0 = ml
    avail = W - ml - mr

    c = pdfcanvas.Canvas(out_path, pagesize=(W, H))
    import datetime
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")

    dark = colors.HexColor("#222222")
    gray = colors.HexColor("#666666")
    line = colors.HexColor("#999999")
    hdr_bg = colors.HexColor("#EEEEEE")

    body = 9.5

    def wrap_names(prefix, names, indent):
        """组名+姓名串按可用宽度折行；返回 [(x, 文本), ...]。

        只有第一行带组名 prefix，续行只写姓名并从 indent 处开始——
        旧版每行都拼 prefix，导致「选 B（20人）：」在续行重复出现。
        """
        lines = []
        cur_x, cur, first = x0, "", True
        for nm in names:
            trial = (cur + "　" + nm) if cur else nm
            head = prefix if first else ""
            limit = avail if first else avail - indent
            if cur and c.stringWidth(head + trial, font, body) > limit:
                lines.append((cur_x, head + cur))
                first, cur_x, cur = False, x0 + indent, nm
            else:
                cur = trial
        lines.append((cur_x, (prefix if first else "") + cur))
        return lines

    lh = 6.2 * mm                    # 行高
    title_font, title_sz = font, 14

    for bi, (cls_name, items) in enumerate(wrong_blocks):
        if bi > 0:
            c.showPage()
        y = H - mt
        c.setFont(title_font, title_sz)
        c.setFillColor(dark)
        scope = "" if cls_name == "__ALL__" else cls_name
        c.drawCentredString(W / 2, y - 6 * mm,
                            f"{scope}{exam_info.get('科目', '')}选择题错选名单")
        c.setFont(font, 8)
        c.setFillColor(gray)
        c.drawCentredString(W / 2, y - 11 * mm,
                            f"{exam_info.get('项目', '')}　{now}")
        y -= 16 * mm

        if not items:
            c.setFont(font, 10)
            c.setFillColor(dark)
            c.drawString(x0, y - 6 * mm, "本班无答错学生")
            c.showPage()
            continue

        for it in items:
            # 题头行：放不下另起一页（简化页眉：班名 + 标题）
            if y - lh - 2 * mm < mb:
                c.showPage()
                y = H - mt
                c.setFont(font, 10)
                c.setFillColor(dark)
                c.drawCentredString(W / 2, y - 5 * mm,
                                    f"{scope}{exam_info.get('科目', '')}选择题错选名单（续）")
                y -= 9 * mm
            y -= lh
            c.setFillColor(hdr_bg)
            c.rect(x0, y, avail, lh, stroke=0, fill=1)
            c.setStrokeColor(line)
            c.setLineWidth(0.4)
            c.rect(x0, y, avail, lh, stroke=1, fill=0)
            c.setFont(font, 10)
            c.setFillColor(dark)
            head = (f"第 {it['题号']} 题　正确答案 {it['答案']}"
                    f"　答错 {it['wrong']}/{it['total']} 人")
            c.drawString(x0 + 2 * mm, y + lh / 2 - 3.4, head)
            y -= 2 * mm
            # 各选项组一行（可折行续行）
            for gk, names in it["groups"]:
                if gk == "未涂":
                    prefix = "未涂（%d人）：" % len(names)
                elif len(gk) > 1:
                    prefix = f"多涂 {gk}（{len(names)}人）："
                else:
                    prefix = f"选 {gk}（{len(names)}人）："
                c.setFont(font, body)
                indent = c.stringWidth("多涂 AB（00人）：", font, body)
                for lx, txt in wrap_names(prefix, names, indent):
                    if y - lh < mb:
                        c.showPage()
                        y = H - mt
                    y -= lh
                    c.setFillColor(dark)
                    c.setFont(font, body)
                    c.drawString(lx, y + lh / 2 - 3.2, txt)
            y -= 2 * mm                 # 题与题之间留白
    c.save()
    return out_path
