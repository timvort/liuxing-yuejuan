# -*- coding: utf-8 -*-
"""run_latest.py — 桌面快捷方式用的「永远跑最新源码」入口。

与直接双击 dist/流星阅卷/流星阅卷.exe 的区别：
  * 代码：每次启动都从源码目录现读（改完 .py 立即生效，不必重新打包）；
  * 数据：仍用 dist/流星阅卷/data 里已经录入好的模板、名单、成绩、画像库
    ——通过 LOCAL_GRADER_DATA 指定，源码/数据分离，不会读空壳目录。

只有 venv-TIM-WORK 不存在时才退回系统 python。启动失败写错误文件，
避免 pythonw.exe 无控制台时「点了没反应」无从排查。
"""
import os
import sys
import traceback

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(ROOT, "dist", "流星阅卷", "data")

if os.path.isdir(DATA):
    # setdefault：用户若自己指定过数据目录，尊重用户设置
    os.environ.setdefault("LOCAL_GRADER_DATA", DATA)
    os.environ.setdefault("本地阅卷_DATA", DATA)

if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def main():
    # 让 Win11 任务栏把本进程当成独立应用、显示流星图标而不是 Python 图标。
    # 必须在创建任何窗口前设置；与桌面快捷方式的 AUMID 同名才生效。
    # 失败静默跳过（图标是体验问题，不影响启动）。
    try:
        from app import taskbar_icon
        taskbar_icon.set_process_aumid()
    except Exception:
        pass
    from launcher import main as launcher_main
    launcher_main()


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise          # 自检/扫描等正常退出分支，不写错误文件、不弹窗
    except Exception:
        err = os.path.join(DATA if os.path.isdir(DATA) else ROOT,
                           "启动最新版_错误.txt")
        try:
            with open(err, "w", encoding="utf-8") as f:
                f.write(traceback.format_exc())
        except Exception:
            pass
        # pythonw 无控制台，尽量用弹窗告知；弹窗也失败就静默留错误文件
        try:
            import tkinter as tk
            from tkinter import messagebox
            r = tk.Tk()
            r.withdraw()
            messagebox.showerror("流星阅卷启动失败",
                                 "详细错误见：\n%s" % err)
            r.destroy()
        except Exception:
            pass
        raise
