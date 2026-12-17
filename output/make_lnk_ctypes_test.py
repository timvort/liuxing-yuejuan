# -*- coding: utf-8 -*-
"""试验：纯 ctypes 调 IShellLinkW 建链（绕开 pylnk3 中文路径 bug）。"""
import ctypes
from ctypes import wintypes, c_void_p, c_wchar_p, c_int, POINTER

HRESULT = ctypes.c_long

class GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

def guid(s):
    a, b, c, d, e = s.split("-")
    tail = [int(d[i:i+2], 16) for i in (0, 2)] + [int(e[i:i+2], 16) for i in range(0, 12, 2)]
    return GUID(int(a, 16), int(b, 16), int(c, 16), (ctypes.c_ubyte * 8)(*tail))

CLSID_SHELL_LINK = guid("00021401-0000-0000-C000-000000000046")
IID_SHELL_LINK_W = guid("000214F9-0000-0000-C000-000000000046")
IID_PERSIST_FILE = guid("0000010B-0000-0000-C000-000000000046")

def call(obj, index, restype, argtypes, *args):
    vt = ctypes.cast(obj, POINTER(POINTER(c_void_p))).contents
    fn = ctypes.cast(vt[index], ctypes.WINFUNCTYPE(restype, c_void_p, *argtypes))
    r = fn(obj, *args)
    if restype is HRESULT and isinstance(r, int) and r < 0:
        raise RuntimeError("COM call #%d failed 0x%08X" % (index, r & 0xffffffff))
    return r

def create_link(lnk, target, args=None, workdir=None, icon=None, icon_index=0,
                desc=None):
    ole32 = ctypes.windll.ole32
    ole32.CoInitialize(None)
    p = c_void_p()
    hr = ole32.CoCreateInstance(ctypes.byref(CLSID_SHELL_LINK), None, 1,
                                ctypes.byref(IID_SHELL_LINK_W), ctypes.byref(p))
    if hr != 0:
        raise RuntimeError("CoCreateInstance failed 0x%08X" % (hr & 0xffffffff))
    try:
        call(p, 20, HRESULT, [c_wchar_p], target)
        if args is not None:
            call(p, 11, HRESULT, [c_wchar_p], args)
        if workdir is not None:
            call(p, 9, HRESULT, [c_wchar_p], workdir)
        if desc is not None:
            call(p, 7, HRESULT, [c_wchar_p], desc)
        if icon is not None:
            call(p, 17, HRESULT, [c_wchar_p, c_int], icon, icon_index)
        call(p, 15, HRESULT, [c_int], 1)  # SW_SHOWNORMAL
        pf = c_void_p()
        hr = call(p, 0, HRESULT, [POINTER(GUID), POINTER(c_void_p)],
                  ctypes.byref(IID_PERSIST_FILE), ctypes.byref(pf))
        if hr != 0:
            raise RuntimeError("QueryInterface(IPersistFile) failed 0x%08X" % (hr & 0xffffffff))
        try:
            hr = call(pf, 6, HRESULT, [c_wchar_p, wintypes.BOOL], lnk, 1)
            if hr != 0:
                raise RuntimeError("IPersistFile.Save failed 0x%08X" % (hr & 0xffffffff))
        finally:
            call(pf, 2, wintypes.ULONG, [])
    finally:
        call(p, 2, wintypes.ULONG, [])

if __name__ == "__main__":
    import os, sys
    sys.path.insert(0, "G:/教育项目总汇/本地阅卷")
    root = "G:/教育项目总汇/本地阅卷"
    lnk = "C:/Users/Tim/Desktop/流星阅卷.lnk"
    create_link(
        lnk,
        os.path.join(root, "venv-TIM-WORK", "Scripts", "pythonw.exe"),
        args='"' + os.path.join(root, "run_latest.py") + '"',
        workdir=root,
        icon=os.path.join(root, "dist", "流星阅卷", "流星阅卷.exe"),
        desc="流星阅卷（源码最新版） - 扫描识别成绩系统",
    )
    print("saved", os.path.getsize(lnk))
    import pylnk3
    parsed = pylnk3.parse(lnk)
    print("parse OK")
    print("path =", parsed.link_info.local_base_path if parsed.link_info else None)
    print("args =", parsed.arguments)
    print("workdir =", parsed.work_dir)
    print("icon =", parsed.icon)
    from app.taskbar_icon import write_shortcut_aumid, read_shortcut_aumid
    print("aumid write ->", write_shortcut_aumid(lnk))
    print("aumid read ->", read_shortcut_aumid(lnk))
    print("parse after aumid ->", pylnk3.parse(lnk).arguments)
