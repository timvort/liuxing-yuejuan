# -*- coding: utf-8 -*-
"""logutil — 极简文件日志。

打包版无控制台，异常/诊断信息写 stderr 看不见；写到数据目录的「日志.txt」，
用户把文件发来即可远程定位（便携模式下随程序目录走）。"""
import os
import datetime


def log(msg):
    try:
        from .config import PROJECT_ROOT
        d = os.path.join(PROJECT_ROOT, "日志.txt")
        with open(d, "a", encoding="utf-8") as f:
            f.write("[%s] %s\n" % (datetime.datetime.now().strftime("%m-%d %H:%M:%S"),
                                   msg))
    except Exception:
        pass   # 日志绝不影响主流程


def log_exc(prefix, e):
    import traceback
    log("%s: %s\n%s" % (prefix, e, traceback.format_exc()[-800:]))
