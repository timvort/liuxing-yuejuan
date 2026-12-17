# -*- coding: utf-8 -*-
"""
main.py — 程序入口

用法：
    python -m app.main          启动图形界面
    python -m app.main --scan   命令行：列出扫描仪
"""
import sys


def main():
    args = sys.argv[1:]
    if "--scan" in args:
        from .scanner import Scanner
        s = Scanner()
        print("设备列表：")
        for kind, name in s.list_devices():
            print(f"  [{kind}] {name}")
        return
    if "--selftest" in args:
        from . import selftest
        selftest.main()
        return
    from .gui import run
    run()


if __name__ == "__main__":
    main()
