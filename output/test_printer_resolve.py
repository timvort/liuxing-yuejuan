# -*- coding: utf-8 -*-
"""回归：换电脑后 memory 里的旧打印机名必须回退到本机可用打印机。

重现用户现象：便携包拷到另一台电脑，config.json 的 print.printer 记着旧电脑的
「导出为WPS PDF」，新电脑没这个名字 → 打印成绩单「连不上」。
修法在 app/report_pdf.py::resolve_printer：记忆名不在本机列表就回退系统默认/
第一台；print_pdf 直连与回落都用解析后的名字；页面设置对话框初值同样解析。

用假的 win32print 注入（不依赖本机是否装打印机 / 是否 Windows），确定性验证。

跑法：
    venv-TIM-WORK/Scripts/python.exe output/test_printer_resolve.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app import report_pdf  # noqa: E402

FAILS = []


def check(cond, msg):
    if cond:
        print("  OK  " + msg)
    else:
        print("  FAIL " + msg)
        FAILS.append(msg)


class _FakeWin32Print:
    """假 win32print：EnumPrinters 返回给定名字，GetDefaultPrinter 返回默认值。"""

    PRINTER_ENUM_LOCAL = 2
    PRINTER_ENUM_CONNECTIONS = 4

    def __init__(self, names, default):
        self.names = names
        self.default = default

    def GetDefaultPrinter(self):
        return self.default

    def EnumPrinters(self, flags):
        # list_printers 取 p[2] 作为名字
        return [(None, None, n) for n in self.names]


def _stub_list_printers(names, default):
    """monkeypatch list_printers，返回与真实现同构的 [(name, status, is_default)]。"""
    return ([(n, "", n == default) for n in names], default)


def main():
    orig = report_pdf.list_printers
    try:
        # 场景1：新电脑有两台打印机，记忆的是旧电脑的名字 → 回退系统默认
        report_pdf.list_printers = lambda: _stub_list_printers(
            ["HP LaserJet", "Canon G2090"], "HP LaserJet")
        name, note = report_pdf.resolve_printer("导出为WPS PDF")
        check(name == "HP LaserJet", "旧名不在本机列表 → 回退系统默认（拿到 %r）" % name)
        check(bool(note) and "导出为WPS PDF" in note, "回退时给出说明（含旧名）")

        # 场景2：记忆名仍在本机列表 → 原样用，不回退、不打扰
        name, note = report_pdf.resolve_printer("Canon G2090")
        check(name == "Canon G2090", "记忆名在本机 → 原样保留")
        check(note == "", "未回退时无提示")

        # 场景3：默认打印机恰好不在列表（个别驱动异常）→ 退列表第一台
        report_pdf.list_printers = lambda: ([( "HP LaserJet", "", False)], "幽灵默认")
        name, note = report_pdf.resolve_printer("导出为WPS PDF")
        check(name == "HP LaserJet", "默认名也不在列表 → 退第一台（拿到 %r）" % name)

        # 场景4：一台打印机都没有 → 原样交回，不擅自改成别的
        report_pdf.list_printers = lambda: ([], None)
        name, note = report_pdf.resolve_printer("导出为WPS PDF")
        check(name == "导出为WPS PDF", "本机无打印机 → 原样交回让底层报错")
        check(note == "", "无打印机时不给误导性回退提示")

        # 场景5：print_pdf 源码级断言——直连与回落都必须用解析后的 name，
        #         不能再把原始 printer 传给 ShellExecute（否则回落仍连不上）。
        import inspect
        src = inspect.getsource(report_pdf.print_pdf)
        check("name, note = resolve_printer(printer)" in src,
              "print_pdf 入口调用 resolve_printer")
        check('f\'"{name}"\',\n' in src or 'f\'"{name}"\',' in src,
              "回落 printto 用的是解析后的 name")
        check('f\'"{printer}"\'' not in src,
              "回落未再直传原始 printer 旧名")

        # 场景6：GUI 页面设置对话框源码级断言——初值必须走 resolve_printer
        gsrc = open(os.path.join(ROOT, "app", "gui.py"), encoding="utf-8").read()
        check("report_pdf.resolve_printer(remembered)" in gsrc,
              "页面设置对话框初值走 resolve_printer（不再显示无效的旧名）")
    finally:
        report_pdf.list_printers = orig

    if FAILS:
        print("\nFAIL %d 项" % len(FAILS))
        sys.exit(1)
    print("\nALL PASS")


if __name__ == "__main__":
    main()
