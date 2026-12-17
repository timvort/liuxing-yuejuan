# -*- coding: utf-8 -*-
"""回归：换电脑后打印必须仍然走【直连打印】（win32ui + MFC 运行库）。

事故（2026-12-11）：程序包拷到另一台电脑，点打印报
    打印失败：直连与系统委托均未成功（DLL load failed while importing win32ui:
    找不到指定的模块。； (31, 'ShellExecute', …)）

根因：win32ui.pyd 静态链接 MFC（mfc140u.dll），而 PyInstaller 默认排除
C:\\Windows 下的一切 DLL、_win_includes 只放行 CRT 不放行 MFC → 旧包里有
win32ui.pyd 却没有 mfc140u.dll。开发机 System32 里有它所以本机一直正常，
没装 MFC 运行库的电脑直接 import 失败，直连打印整条链断，只剩 ShellExecute
"printto" 回落——而那台机器的 .pdf 又没关联支持 printto 的程序，回落也失败。

本测试守住三件事：
  1) 打包配置（.spec）显式把 mfc140u.dll 放进 pythonwin/，且不让 UPX 压它；
  2) 打印代码在 import win32ui 失败时会先预加载 MFC 再试一次；
  3) 报错文案能告诉老师「缺 MFC 运行库 / 没有能代打 PDF 的程序」怎么解决。

跑法：
    venv-TIM-WORK/Scripts/python.exe output/test_print_mfc.py
"""
import inspect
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


def main():
    # ---- 1. 打包配置 ----
    spec = open(os.path.join(ROOT, "流星阅卷.spec"), encoding="utf-8").read()
    check("mfc140u.dll" in spec, "spec 里显式收集 mfc140u.dll")
    check("'pythonwin'" in spec or '"pythonwin"' in spec,
          "mfc140u.dll 放到 pythonwin/（与 win32ui.pyd 同目录）")
    check("binaries=_find_mfc_binaries()" in spec,
          "Analysis 的 binaries 真的挂上了 _find_mfc_binaries()")
    check("upx_exclude=['mfc140u.dll']" in spec,
          "mfc140u.dll 不交给 UPX 压缩")

    bsrc = open(os.path.join(ROOT, "build_exe.py"), encoding="utf-8").read()
    check("mfc140u.dll" in bsrc, "build_exe.py 打包后兜底检查 mfc140u.dll")

    # ---- 2. 打印代码 ----
    src = inspect.getsource(report_pdf.print_pdf)
    check("preload_mfc_runtime()" in src,
          "print_pdf 在 import win32ui 失败时预加载 MFC 再试")
    check("except ImportError" in src and "import win32ui" in src,
          "win32ui 的导入包在可重试的分支里")
    check("_fail_hint(_why, why2)" in src, "最终报错走 _fail_hint 给下一步建议")

    check(hasattr(report_pdf, "preload_mfc_runtime"), "report_pdf 暴露 preload_mfc_runtime")

    # ---- 3. 报错文案 ----
    why1 = ImportError("DLL load failed while importing win32ui: 找不到指定的模块。")
    why2 = Exception("(31, 'ShellExecute', '连到系统上的设备没有发挥作用。')")
    hint = report_pdf._fail_hint(why1, why2)
    check("mfc140u.dll" in hint, "缺 MFC 时点明 mfc140u.dll（%s）" % hint[:40])
    check("Visual C++" in hint, "缺 MFC 时给出可执行的解决办法（装 VC++ 运行库）")
    check("预览" in hint, "系统委托失败时提示改用「预览」在阅读器里打印")

    hint2 = report_pdf._fail_hint(OSError("打印机驱动未上报可打印区域"),
                                  OSError("boom"))
    check("打印机是否在线" in hint2, "无关错误仍给通用建议（不误导成缺 MFC）")
    check("mfc140u.dll" not in hint2, "无关错误不谎报缺 MFC")

    # ---- 4. 本机 MFC 可用性（只验证预加载函数本身，不依赖打印机）----
    if sys.platform == "win32":
        ok = report_pdf.preload_mfc_runtime()
        sysdll = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                              "System32", "mfc140u.dll")
        if os.path.isfile(sysdll):
            check(ok, "本机 System32 有 mfc140u.dll 时预加载返回 True")
        else:
            print("  SKIP 本机没有 mfc140u.dll，跳过预加载断言")

    # ---- 5. 已构建的程序包必须带 mfc140u.dll（没有 dist 就跳过）----
    pyd = os.path.join(ROOT, "dist", "流星阅卷", "_internal", "pythonwin",
                       "win32ui.pyd")
    if os.path.isfile(pyd):
        mfc = os.path.join(os.path.dirname(pyd), "mfc140u.dll")
        check(os.path.isfile(mfc),
              "dist/流星阅卷/_internal/pythonwin/ 里带了 mfc140u.dll")
    else:
        print("  SKIP 没有已构建的 dist，跳过包内容断言")

    if FAILS:
        print("\nFAIL %d 项" % len(FAILS))
        sys.exit(1)
    print("\nALL PASS")


if __name__ == "__main__":
    main()
