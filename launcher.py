# -*- coding: utf-8 -*-
"""
launcher.py — PyInstaller 打包入口
用法：python launcher.py           启动图形界面
      python launcher.py --selftest  自检（写 SELFTEST_OK.txt 后退出）
      python launcher.py --scan      列出扫描仪
      python launcher.py --ocr-check 本地OCR自检（打包版能否跑通 OCR 引擎）
      python launcher.py --print-check 打印链路自检（不出纸，写 PRINTCHECK_OK.txt）
"""
import os
import sys


def main():
    args = sys.argv[1:]
    if "--selftest" in args:
        try:
            sys.stdout.reconfigure(encoding="utf-8")
            sys.stderr.reconfigure(encoding="utf-8")
        except Exception:
            pass
        from app import selftest
        base = os.path.dirname(sys.executable)
        try:
            selftest.main()
            with open(os.path.join(base, "SELFTEST_OK.txt"), "w", encoding="utf-8") as f:
                f.write("自检通过：OMR 识别与算分逻辑正常")
            print("SELFTEST OK")
        except Exception as e:
            import traceback
            with open(os.path.join(base, "SELFTEST_FAIL.txt"), "w", encoding="utf-8") as f:
                f.write(traceback.format_exc())
            print("SELFTEST FAIL:", e)
            sys.exit(1)
        sys.exit(0)
    if "--ocr-check" in args:
        # 打包版本地 OCR 自检（v1.30.15）：rapidocr 是懒加载的，
        # 静态分析收不全 → 打包后必须真跑一次确认能用。
        try:
            sys.stdout.reconfigure(encoding="utf-8")
            sys.stderr.reconfigure(encoding="utf-8")
        except Exception:
            pass
        import traceback
        base = os.path.dirname(sys.executable)
        try:
            import numpy as np
            from app.local_ocr import get_engine
            eng = get_engine()
            if eng is None:
                raise RuntimeError("本地OCR引擎不可用（get_engine() 返回 None）")
            # 白图喂识别：模型加载 + 推理都跑一遍
            img = np.full((48, 320, 3), 255, np.uint8)
            rec = eng._v6_rec()
            if rec is None:
                raise RuntimeError("PP-OCRv6 rec 引擎不可用")
            out = rec(img, use_det=False, use_cls=False, use_rec=True)
            txt = "".join(getattr(out, "txts", None) or [])
            from ocr_engine.fuzzy_match import judge
            j = judge(txt, ["without"], paper_candidates=["without"],
                      threshold=2, on_low_conf="wrong")
            with open(os.path.join(base, "OCRCHECK_OK.txt"), "w", encoding="utf-8") as f:
                f.write("本地OCR可用：v6 rec 已加载，空白识别=%r，判分=%s"
                        % (txt, j["status"]))
            print("OCRCHECK OK | rec 可用 | 空白识别=%r | 判分=%s"
                  % (txt, j["status"]))
        except Exception as e:
            with open(os.path.join(base, "OCRCHECK_FAIL.txt"), "w", encoding="utf-8") as f:
                f.write(traceback.format_exc())
            print("OCRCHECK FAIL:", e)
            sys.exit(1)
        sys.exit(0)
    if "--print-check" in args:
        # 打印链路自检（2026-12-11）：验证这台电脑能不能走【直连打印】——
        # import win32ui（= MFC 运行库齐全）+ 建打印机 DC + 渲染一页 + AbortDoc。
        # dry_run=True：作业最后被丢弃，**不出纸**，任何机器上都能放心跑。
        # 结果写 exe 旁的 PRINTCHECK_OK/FAIL.txt（打包版无控制台，看文件）。
        try:
            sys.stdout.reconfigure(encoding="utf-8")
            sys.stderr.reconfigure(encoding="utf-8")
        except Exception:
            pass
        import tempfile
        import traceback
        base = os.path.dirname(sys.executable)
        try:
            from app import report_pdf
            printers, default = report_pdf.list_printers()
            mfc_ok = report_pdf.preload_mfc_runtime()
            import win32ui  # noqa: F401  —— 缺 MFC 时这里就抛
            from reportlab.pdfgen import canvas
            pdf = os.path.join(tempfile.gettempdir(), "liuxing_print_check.pdf")
            c = canvas.Canvas(pdf)
            c.drawString(72, 720, "print check")
            c.save()
            msg = report_pdf.print_pdf(pdf, None, dry_run=True)
            detail = ("打印链路 OK\n%s\nMFC 运行库：%s\n本机打印机：%s\n默认：%s"
                      % (msg, "已就绪" if mfc_ok else "缺失",
                         "、".join(n for n, _s, _d in printers) or "（无）",
                         default or "（无）"))
            with open(os.path.join(base, "PRINTCHECK_OK.txt"), "w",
                      encoding="utf-8") as f:
                f.write(detail)
            print("PRINTCHECK OK |", msg)
        except Exception as e:
            with open(os.path.join(base, "PRINTCHECK_FAIL.txt"), "w",
                      encoding="utf-8") as f:
                f.write(traceback.format_exc())
            print("PRINTCHECK FAIL:", e)
            sys.exit(1)
        sys.exit(0)
    if "--scan" in args:
        from app.scanner import Scanner
        s = Scanner()
        print("设备列表：")
        for kind, name in s.list_devices():
            print(f"  [{kind}] {name}")
        sys.exit(0)
    from app.gui import run
    run()


if __name__ == "__main__":
    main()
