# -*- coding: utf-8 -*-
"""生成「永远跑最新源码」的流星阅卷快捷方式。

目标：venv-TIM-WORK\\Scripts\\pythonw.exe  参数：<项目根>\\run_latest.py
图标：仍用打包版 exe 里的流星图标（没有 exe 时用 assets/meteor_melon.ico）
数据：run_latest.py 会把数据目录指向 dist/流星阅卷/data

★ 为什么桌面 + 开始菜单要各放一份（2026-11-26 根因）：
   Win11 任务栏按钮的图标由「窗口 AUMID → 带同名 AUMID 的快捷方式」解析，
   而 shell 只在**开始菜单和任务栏固定项**里查这张快捷方式，桌面不算。
   只在桌面放 .lnk 时解析失败 → 回落到「进程可执行文件的图标」= pythonw
   的 Python 图标，或窗口类图标 = Tk 鹅毛笔。这就是任务栏图标反复"修好
   又坏"的真正原因：以前只写了桌面那份。

用法：python tools/make_desktop_shortcut.py
      build_exe.py 打包后也会自动调用，避免重新打包把快捷方式改回 exe。
"""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
PYW = os.path.join(ROOT, "venv-TIM-WORK", "Scripts", "pythonw.exe")
SCRIPT = os.path.join(ROOT, "run_latest.py")
EXE = os.path.join(ROOT, "dist", "流星阅卷", "流星阅卷.exe")
ICO = os.path.join(ROOT, "assets", "meteor_melon.ico")
LNK_NAME = "流星阅卷.lnk"
DESC = "流星阅卷（源码最新版） - 扫描识别成绩系统"


def desktop_dirs():
    out = []
    for p in (os.environ.get("USERPROFILE", "") and
              os.path.join(os.environ["USERPROFILE"], "Desktop"),
              os.environ.get("OneDrive", "") and
              os.path.join(os.environ["OneDrive"], "Desktop")):
        if p and os.path.isdir(p):
            out.append(p)
    return out or [os.path.join(os.environ.get("USERPROFILE", ""), "Desktop")]


def start_menu_dir():
    """当前用户的「开始菜单\\程序」——shell 解析 AUMID 只认这里（和任务栏
    固定项），缺这份快捷方式任务栏就会回落成 Python/鹅毛笔图标。

    用 APPDATA 拼路径，不用 SHGetFolderPathW：实测 CSIDL 传进去会整体偏移
    2，取回来的是 C:\\ProgramData 那份（普通用户写不进去，Save 报
    0x80070005，2026-11-26 踩过）。
    """
    appdata = os.environ.get("APPDATA", "")
    if not appdata:
        return ""
    p = os.path.join(appdata, "Microsoft", "Windows", "Start Menu", "Programs")
    return p if os.path.isdir(p) else ""


def _native_create_lnk(lnk, target, args, workdir, icon, desc):
    """用系统 IShellLinkW 建链（纯 ctypes，不依赖 pylnk3）。

    pylnk3.for_file 在中文路径（G:\\教育项目总汇\\...）下会把 PathSegmentEntry
    按 cp1251 解码，写出的 lnk 连自己都解析不了、双击打不开（2026-11-20 实测）。
    Windows 原生接口没有这个编码问题，且会同时写 LinkTargetIDList。
    """
    import ctypes
    from ctypes import wintypes, c_void_p, c_wchar_p, c_int, POINTER

    hresult = ctypes.c_long

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                    ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

    def guid(s):
        a, b, c, d, e = s.split("-")
        tail = [int(d[i:i + 2], 16) for i in (0, 2)]
        tail += [int(e[i:i + 2], 16) for i in range(0, 12, 2)]
        return GUID(int(a, 16), int(b, 16), int(c, 16), (ctypes.c_ubyte * 8)(*tail))

    clsid = guid("00021401-0000-0000-C000-000000000046")
    iid_link = guid("000214F9-0000-0000-C000-000000000046")
    iid_file = guid("0000010B-0000-0000-C000-000000000046")

    def call(obj, index, restype, argtypes, *argv):
        vt = ctypes.cast(obj, POINTER(POINTER(c_void_p))).contents
        fn = ctypes.cast(vt[index], ctypes.WINFUNCTYPE(restype, c_void_p, *argtypes))
        ret = fn(obj, *argv)
        if restype is hresult and isinstance(ret, int) and ret < 0:
            raise RuntimeError("IShellLink 调用 #%d 失败 0x%08X" % (index, ret & 0xffffffff))
        return ret

    ole32 = ctypes.windll.ole32
    ole32.CoInitialize(None)
    link = c_void_p()
    hr = ole32.CoCreateInstance(ctypes.byref(clsid), None, 1,
                                ctypes.byref(iid_link), ctypes.byref(link))
    if hr != 0:
        raise RuntimeError("CoCreateInstance 失败 0x%08X" % (hr & 0xffffffff))
    try:
        call(link, 20, hresult, [c_wchar_p], target)          # SetPath
        call(link, 11, hresult, [c_wchar_p], args)            # SetArguments
        call(link, 9, hresult, [c_wchar_p], workdir)          # SetWorkingDirectory
        call(link, 7, hresult, [c_wchar_p], desc)             # SetDescription
        call(link, 17, hresult, [c_wchar_p, c_int], icon, 0)  # SetIconLocation
        call(link, 15, hresult, [c_int], 1)                   # SW_SHOWNORMAL
        persist = c_void_p()
        call(link, 0, hresult, [POINTER(GUID), POINTER(c_void_p)],
             ctypes.byref(iid_file), ctypes.byref(persist))    # IPersistFile
        try:
            call(persist, 6, hresult, [c_wchar_p, wintypes.BOOL], lnk, 1)
        finally:
            call(persist, 2, wintypes.ULONG, [])
    finally:
        call(link, 2, wintypes.ULONG, [])


def create():
    if not os.path.exists(PYW):
        raise FileNotFoundError("找不到源码启动解释器：" + PYW)
    if not os.path.exists(SCRIPT):
        raise FileNotFoundError("找不到源码入口：" + SCRIPT)
    icon = EXE if os.path.exists(EXE) else ICO
    dirs = desktop_dirs()
    sm = start_menu_dir()
    if sm:
        dirs.append(sm)
    made = []
    for d in dirs:
        lnk = os.path.join(d, LNK_NAME)
        _native_create_lnk(lnk, PYW, '"%s"' % SCRIPT, ROOT, icon, DESC)
        # 写入与进程同名的 AUMID：Win11 任务栏据此把 pythonw.exe 窗口归到
        # 本快捷方式、显示流星图标（否则显示 Python 解释器/鹅毛笔图标）。
        # 开始菜单那份是关键——shell 解析 AUMID 只查开始菜单和任务栏固定项。
        try:
            from app import taskbar_icon
            ok, detail = taskbar_icon.write_shortcut_aumid(lnk)
        except Exception as e:
            ok, detail = False, "%s: %s" % (type(e).__name__, e)
        if not ok:
            # 以前这里静默 pass：pylnk3 缺失时写失败没人知道，图标又变回
            # 鹅毛笔，还当是别的环节坏了（2026-11-26 的坑）。必须报出来。
            print("  警告：%s 写 AUMID 失败（%s），任务栏图标会不对" % (lnk, detail))
        made.append(lnk)
    return made


if __name__ == "__main__":
    try:
        for path in create():
            print("桌面快捷方式已指向源码最新版 →", path)
    except Exception as e:
        print("桌面快捷方式创建失败：", e)
        sys.exit(1)
