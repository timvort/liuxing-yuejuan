# -*- coding: utf-8 -*-
"""docx_paper.py — Word 试卷 → PDF → 整页图（v1.30.0，知识点映射用）。

为什么绕这一圈：试卷里的公式多半是 Equation 3.0/MathType 的 OLE 对象
（docx 里只剩 WMF 预览图），粘贴文字必丢公式；Word COM 把 docx 另存
PDF（公式原样渲染），pypdfium2 出整页 PNG 喂视觉大模型——实测 glm
可读 F-t 图、矢量式并正常映射知识点（2026-10-30 动量定理限时练验证）。

依赖：本机装 Word（COM 导出 PDF）；pypdfium2（项目既有依赖）。
"""
import os


class DocxPaperError(Exception):
    """人话错误（对话框直接 showwarning 弹给用户）。"""


def docx_to_pdf(docx_path, out_pdf):
    """Word COM 把 .doc/.docx 另存为 PDF，成功返回 out_pdf。

    - DispatchEx 单开一个 Word 实例：不掺和用户正开着的 Word 窗口；
    - CoInitialize 在调用线程内自成一体（对话框 worker 线程可用）；
    - Word 不在/COM 被拦 → DocxPaperError（提示改用粘贴文字方式）。
    """
    docx_path = os.path.abspath(docx_path)
    out_pdf = os.path.abspath(out_pdf)
    if not os.path.exists(docx_path):
        raise DocxPaperError(f"文件不存在：{docx_path}")
    try:
        import pythoncom
        import win32com.client
    except ImportError as e:
        raise DocxPaperError(
            f"本机缺少 Word 组件支持（{e}）：请改用「粘贴整卷文字」方式")
    pythoncom.CoInitialize()
    word = None
    try:
        word = win32com.client.DispatchEx("Word.Application")
        word.Visible = False
        word.DisplayAlerts = 0
        doc = word.Documents.Open(docx_path, ReadOnly=True,
                                  AddToRecentFiles=False)
        try:
            # 17 = wdExportFormatPDF（Word 2007 SP2+ 支持）
            doc.ExportAsFixedFormat(out_pdf, 17)
        finally:
            doc.Close(False)
        if not os.path.exists(out_pdf):
            raise DocxPaperError("Word 说导出成功了但 PDF 没找到")
        return out_pdf
    except DocxPaperError:
        raise
    except Exception as e:
        raise DocxPaperError(
            f"Word 转 PDF 失败（{e}）：确认本机装了 Word 且文档没被"
            "密码保护；或改用「粘贴整卷文字」方式")
    finally:
        if word is not None:
            try:
                word.Quit()
            except Exception:
                pass           # 文档损坏等场景 Quit 报 RPC 错，进程自退
        pythoncom.CoUninitialize()


def paper_page_images(docx_path, out_dir, scale=2.0, max_pages=10):
    """docx → 整页 PNG 列表（[第1页路径, ...]，150dpi 量级）。

    scale=2.0 ≈ 144dpi：整页文字与公式在视觉模型侧实测可读。页数超
    max_pages 直接报错（限时练/单元卷不至于超；真超了让老师拆卷或
    粘贴文字），避免一次请求几十张图既慢又贵。
    """
    os.makedirs(out_dir, exist_ok=True)
    pdf = docx_to_pdf(docx_path, os.path.join(out_dir, "paper.pdf"))
    try:
        import pypdfium2 as pdfium
    except ImportError as e:
        raise DocxPaperError(f"缺 pypdfium2（{e}）")
    doc = pdfium.PdfDocument(pdf)
    n = len(doc)
    if n > max_pages:
        raise DocxPaperError(
            f"文档有 {n} 页，超过单次分析上限 {max_pages} 页："
            "请拆分文档或改用粘贴文字方式")
    paths = []
    for i in range(n):
        img = doc[i].render(scale=scale).to_pil()
        p = os.path.join(out_dir, f"page{i + 1}.png")
        img.save(p)
        paths.append(p)
    return paths
