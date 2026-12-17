# -*- coding: utf-8 -*-
"""回归：源码启动任务栏图标（进程 AUMID + 快捷方式 AUMID 同名配对）。

锁住四次踩坑：
  2026-11-19  只设进程侧 → 任务栏仍是 Python 图标；
  2026-11-23  pylnk3 手拼字节在 IShellLinkW 生成的 lnk 上断言失败，写 AUMID
              静默不生效；
  2026-11-26  根因补齐：shell 解析 AUMID→图标只查「开始菜单\\程序」和任务栏
              固定项，桌面那份 .lnk 不算数 → 必须有开始菜单快捷方式；
  2026-11-26  PKEY 的 fmtid 写错（写成 9F4C4193-…）：SetValue/Commit 全成功、
              自家字节解析也读得回，但 shell 按真正的 PKEY(9F4C2855-…) 查不到，
              图标继续回落窗口图标。必须用 Explorer 属性系统读
              System.AppUserModel.ID 才算数（读法对照 Firefox.lnk）。
本测试不依赖 pylnk3（环境里没装），读 lnk 字段走 WScript.Shell（pywin32）。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app import taskbar_icon as ti

PASS, FAIL = [], []


def check(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name + ((" | " + str(extra)) if extra else ""))


def _wsh():
    from win32com.client import Dispatch
    return Dispatch("WScript.Shell")


def _shell_aumid(path):
    """用 Explorer 自己的属性系统读 AUMID —— 唯一可信的验收口径。

    自家的 _aumid_from_block 只能证明字节在文件里；只有这里读得出，
    才能说明 shell 解析快捷方式图标时会认。"""
    from win32com.client import Dispatch
    sh = Dispatch("Shell.Application")
    d, n = os.path.split(path)
    item = sh.NameSpace(d).ParseName(n)
    if item is None:
        return None
    return item.ExtendedProperty("System.AppUserModel.ID")


def main():
    # 1. 常量存在且非空、两端共用同一处
    check("AUMID 常量存在", bool(ti.AUMID), ti.AUMID)
    check("AUMID 稳定非空串", isinstance(ti.AUMID, str) and len(ti.AUMID) > 8)

    # 2. 进程侧设置函数可调用且读回一致
    ok, detail = ti.set_process_aumid()
    if sys.platform == "win32":
        check("set_process_aumid 成功", ok, detail)
        try:
            import ctypes
            p = ctypes.c_wchar_p()
            ctypes.windll.shell32.GetCurrentProcessExplicitAppUserModelID(
                ctypes.byref(p))
            check("进程 AUMID 读回一致", p.value == ti.AUMID, p.value)
        except Exception as e:
            check("进程 AUMID 读回一致", False, e)
    else:
        check("非 Windows 优雅跳过", ok is False)

    # 3. 快捷方式读写往返（用临时副本，不碰真实桌面）
    real_lnk = os.path.join(os.environ.get("USERPROFILE", ""), "Desktop",
                            "流星阅卷.lnk")
    start_lnk = os.path.join(
        os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Start Menu",
        "Programs", "流星阅卷.lnk")
    tmp = os.path.join(ROOT, "output", "_tmp_aumid_test.lnk")
    try:
        # 造一个干净样本（真实快捷方式已带 AUMID，不能拿来测「写入前」）。
        # 用含中文目录的路径：2026-11-19 的 bug 就是写 AUMID 把「脚本\本地阅卷」
        # 目录段写丢，导致快捷方式目标失效、双击打不开。
        sys.path.insert(0, os.path.join(ROOT, "tools"))
        from make_desktop_shortcut import _native_create_lnk
        pyw = os.path.join(ROOT, "venv-TIM-WORK", "Scripts", "pythonw.exe")
        target = pyw if os.path.exists(pyw) else sys.executable
        _native_create_lnk(tmp, target,
                           '"%s"' % os.path.join(ROOT, "run_latest.py"),
                           ROOT, target, "AUMID 测试样本")
        sh = _wsh()
        sc = sh.CreateShortcut(tmp)
        check("样本目标路径含中文目录", "本地阅卷" in (sc.WorkingDirectory or ""),
              sc.WorkingDirectory)
        check("写入前无目标 AUMID", ti.read_shortcut_aumid(tmp) != ti.AUMID,
              ti.read_shortcut_aumid(tmp))

        # 3a. 官方接口单独可写（不依赖 pylnk3）
        ok_o, d_o = ti.set_shortcut_aumid_official(tmp)
        check("官方 IPropertyStore 写入成功", ok_o, d_o)
        check("官方写入后 shell 读回一致", ti.read_shortcut_aumid(tmp) == ti.AUMID,
              ti.read_shortcut_aumid(tmp))
        # 关键：必须是 Explorer 读得出（fmtid 写错时这里会 None）
        check("官方写入后 Explorer 属性系统读回一致",
              _shell_aumid(tmp) == ti.AUMID, _shell_aumid(tmp))

        # 3b. 总入口走的是官方分支（detail 带 official 即没退回手拼字节）
        os.remove(tmp)
        _native_create_lnk(tmp, target,
                           '"%s"' % os.path.join(ROOT, "run_latest.py"),
                           ROOT, target, "AUMID 测试样本")
        ok2, d2 = ti.write_shortcut_aumid(tmp)
        check("write_shortcut_aumid 成功", ok2, d2)
        check("首选官方通道（不依赖 pylnk3）", "official" in str(d2), d2)
        check("快捷方式 AUMID 读回一致",
              ti.read_shortcut_aumid(tmp) == ti.AUMID,
              ti.read_shortcut_aumid(tmp))

        # 核心回归：写 AUMID 不得破坏目标路径与工作目录
        sc2 = sh.CreateShortcut(tmp)
        check("写 AUMID 后工作目录不丢失中文目录",
              sc2.WorkingDirectory == ROOT, sc2.WorkingDirectory)
        check("写 AUMID 后目标文件仍存在",
              os.path.exists(sc2.TargetPath), sc2.TargetPath)
        ti.write_shortcut_aumid(tmp)
        check("重复写 AUMID 后路径仍完整",
              _wsh().CreateShortcut(tmp).WorkingDirectory == ROOT,
              _wsh().CreateShortcut(tmp).WorkingDirectory)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except Exception:
                pass

    # 4. 真实快捷方式（若存在）已写入 AUMID
    if os.path.exists(real_lnk):
        check("桌面快捷方式 AUMID 已写入",
              ti.read_shortcut_aumid(real_lnk) == ti.AUMID,
              ti.read_shortcut_aumid(real_lnk))
        check("桌面快捷方式 Explorer 读回一致",
              _shell_aumid(real_lnk) == ti.AUMID, _shell_aumid(real_lnk))
    else:
        print("SKIP 桌面快捷方式不存在")

    # 5. 2026-11-26 根因：shell 只认开始菜单里那份，缺它任务栏必是鹅毛笔
    if os.path.exists(start_lnk):
        check("开始菜单快捷方式 AUMID 已写入",
              ti.read_shortcut_aumid(start_lnk) == ti.AUMID,
              ti.read_shortcut_aumid(start_lnk))
        check("开始菜单快捷方式 Explorer 读回一致",
              _shell_aumid(start_lnk) == ti.AUMID, _shell_aumid(start_lnk))
    else:
        check("开始菜单快捷方式存在（任务栏图标必要条件）", False, start_lnk)

    print("\n结果: %d PASS, %d FAIL" % (len(PASS), len(FAIL)))
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
