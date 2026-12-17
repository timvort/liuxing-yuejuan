# -*- coding: utf-8 -*-
"""任务栏图标：源码启动（pythonw.exe）时让 Win11 任务栏认流星图标。

背景（2026-11-19）：
  11-18 把桌面快捷方式从「直接跑打包 exe」改成「pythonw.exe + run_latest.py」
  后，任务栏按钮变成 Python 解释器图标（纸张+蓝黄蛇）。原因：Win11 任务栏按
  「进程的可执行文件」认图标，pythonw.exe 是系统共享解释器 → 显示 Python 图标。

正解（两边都要，缺一不可）：
  1) 进程侧：创建任何窗口前 SetCurrentProcessExplicitAppUserModelID(AUMID)；
  2) 快捷方式侧：带同名 AUMID 的 .lnk，且必须放在**开始菜单\\程序**（或任务栏
     固定项）里——shell 解析 AUMID→图标只查这两处，桌面 .lnk 不算数。
     这一条是 2026-11-26 才查清的根因：以前只写桌面那份，所以「修好了又坏」。
  解析成功 → 用快捷方式的 IconLocation（流星图标）；解析失败 → 回落
  「pythonw.exe 的图标」(Python) 或「窗口类图标」(Tk 鹅毛笔)，就是用户看到的
  「经常显示羽毛笔」。

本模块不依赖 GUI / tkinter，可在 run_latest.py 早期、建窗口前调用。
"""
import os
import sys

# 进程与快捷方式必须完全一致；变更时需重建桌面快捷方式并重启程序。
AUMID = "LiuxingYuejuan.Source.v1"

# System.AppUserModel.ID 的 PROPERTYKEY：fmtid + pid=5。
# ⚠ 这个 fmtid 必须和 Windows 自己的 PKEY_AppUserModel_ID 完全一致
# （{9F4C2855-…}，可用任意带 AUMID 的快捷方式对照，如 Firefox.lnk）。
# 2026-11-26 曾误写为 {9F4C4193-…}：SetValue/Commit 都返回 S_OK、我们自己的
# 字节解析也读得回，但 shell 按正确的 PKEY 查不到 → AUMID 等于没写，任务栏
# 仍回落窗口图标（窗口图标没设好时就是鹅毛笔）。判断依据：Explorer 属性系统
# 读 .lnk 的 System.AppUserModel.ID，Firefox 读得出、我们读不出。
_FMTID = "{9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3}"
_PID = 5

import uuid as _uuid
_FMTID_BYTES = _uuid.UUID(_FMTID).bytes_le   # 与 .lnk 里 format_id 的落盘顺序一致

# HKCU 下那个按 AUMID 命名的键是**通知(toast)**的登记位置（Firefox/向日葵/
# Watt Toolkit 都写在这里），与任务栏按钮图标无关。2026-11-26 走过弯路：
# 在这里写 Description/IconUri/CustomIconGroup 后任务栏照旧是鹅毛笔。
# 任务栏图标只认「开始菜单 / 任务栏固定项里带同名 AUMID 的快捷方式」，
# 见 tools/make_desktop_shortcut.py。
_LEGACY_TOAST_KEY = r"Software\Classes\AppUserModelID\%s" % AUMID


def clear_legacy_toast_key():
    """删掉早期误写的 toast 登记键（会在通知设置里冒出「流星阅卷」）。
    键不存在或删不掉都静默；不影响启动。"""
    try:
        import winreg
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, _LEGACY_TOAST_KEY)
        return True
    except OSError:
        return False
    except Exception:
        return False


def default_icon():
    """源码树里那份流星图标（打包 exe 不用管：exe 自带图标）。"""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    p = os.path.join(root, "assets", "meteor_melon.ico")
    return p if os.path.exists(p) else ""


def set_process_aumid():
    """给当前进程设显式 AUMID（必须在创建任何窗口前调用）。

    只设这一半不够：还得有带同名 AUMID 的开始菜单快捷方式，任务栏才会
    显示流星图标。非 Windows / 调用失败都静默跳过——图标是体验问题，
    不该影响启动。返回 (ok, detail) 便于自检与日志。
    """
    if sys.platform != "win32":
        return False, "not-win32"
    try:
        import ctypes
        fn = ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID
        fn.argtypes = [ctypes.c_wchar_p]
        fn.restype = ctypes.c_long
        hr = fn(AUMID)
        if hr != 0:
            return False, "HRESULT=0x%08X" % (hr & 0xFFFFFFFF)
        return True, AUMID
    except Exception as e:
        return False, "%s: %s" % (type(e).__name__, e)


def _u32(value):
    return int(value).to_bytes(4, "little")


def set_shortcut_aumid_official(lnk_path, aumid=None):
    """用 Windows 官方接口给 .lnk 写 AUMID（首选做法）。

    SHGetPropertyStoreFromParsingName(GPS_READWRITE) → IPropertyStore::
    SetValue(System.AppUserModel.ID) → Commit，shell 自己拼二进制块，格式
    一定被它自己认。以前用 pylnk3 手拼字节，pylnk3 一缺就静默写失败，
    每次重新打包/重建快捷方式后任务栏图标就退回鹅毛笔——这就是这个
    bug「修好又坏」的机制（2026-11-26 定位）。
    返回 (ok, detail)。
    """
    aumid = aumid or AUMID
    if sys.platform != "win32" or not os.path.exists(lnk_path):
        return False, "no-lnk"
    try:
        import ctypes
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                        ("Data3", wintypes.WORD),
                        ("Data4", ctypes.c_ubyte * 8)]

        class PROPERTYKEY(ctypes.Structure):
            _fields_ = [("fmtid", GUID), ("pid", wintypes.DWORD)]

        class PROPVARIANT(ctypes.Structure):
            _fields_ = [("vt", wintypes.USHORT), ("r1", wintypes.WORD),
                        ("r2", wintypes.WORD), ("r3", wintypes.WORD),
                        ("pval", ctypes.c_void_p), ("val2", ctypes.c_void_p)]

        PKEY = PROPERTYKEY(
            GUID(0x9F4C2855, 0x9F79, 0x4B39,
                 (ctypes.c_ubyte * 8)(0xA8, 0xD0, 0xE1, 0xD4,
                                      0x2D, 0xE1, 0xD5, 0xF3)), _PID)
        IID = GUID(0x886D8EEB, 0x8CF2, 0x4446,
                   (ctypes.c_ubyte * 8)(0x8D, 0x02, 0xCD, 0xBA,
                                        0x1D, 0xBD, 0xCF, 0x99))
        GPS_READWRITE = 0x02
        VT_LPWSTR = 31
        P = ctypes.c_void_p

        ctypes.windll.ole32.CoInitialize(None)
        shell32 = ctypes.windll.shell32
        shell32.SHGetPropertyStoreFromParsingName.argtypes = [
            ctypes.c_wchar_p, P, wintypes.DWORD, ctypes.POINTER(GUID), P]
        shell32.SHGetPropertyStoreFromParsingName.restype = ctypes.c_long
        ps = P()
        hr = shell32.SHGetPropertyStoreFromParsingName(
            lnk_path, None, GPS_READWRITE, ctypes.byref(IID),
            ctypes.byref(ps))
        if hr != 0 or not ps:
            return False, "get-store HRESULT=0x%08X" % (hr & 0xFFFFFFFF)

        def slot(i, argtypes):
            vt = ctypes.cast(ps, ctypes.POINTER(
                ctypes.POINTER(ctypes.c_void_p))).contents
            fn = ctypes.cast(vt[i], ctypes.WINFUNCTYPE(ctypes.c_long, P,
                                                       *argtypes))
            return lambda *a: fn(ps, *a)

        def release():
            # 不 Release 的话 shell 会一直握着这个 .lnk 的文件句柄，
            # 上层删临时样本/重建快捷方式就报「文件正在使用」（实测）。
            try:
                slot(2, [])()          # IUnknown::Release
            except Exception:
                pass

        buf = ctypes.create_unicode_buffer(aumid + "\x00")
        pv = PROPVARIANT()
        pv.vt = VT_LPWSTR
        pv.pval = ctypes.cast(buf, ctypes.c_void_p)
        # IPropertyStore: 5 GetValue / 6 SetValue / 7 Commit
        hr = slot(6, [ctypes.POINTER(PROPERTYKEY),
                      ctypes.POINTER(PROPVARIANT)])(
            ctypes.byref(PKEY), ctypes.byref(pv))
        if hr != 0:
            release()
            return False, "SetValue HRESULT=0x%08X" % (hr & 0xFFFFFFFF)
        hr = slot(7, [])()
        release()
        if hr != 0:
            return False, "Commit HRESULT=0x%08X" % (hr & 0xFFFFFFFF)
        return True, aumid
    except Exception as e:
        return False, "%s: %s" % (type(e).__name__, e)


def _property_store_bytes(aumid):
    """按 [MS-SHLLINK]/[MS-PROPSTORE] 拼一个 PropertyStore 的字节。

    用 pylnk3 的 PropertyStore.bytes 生成（这段没有断言），只取它的
    TypedPropertyValue 编码，不再经过 ExtraData.bytes()——后者会重新
    序列化文件里已有的未知数据块，对 IShellLinkW 生成的块触发
    `assert size == 0x314` 直接失败（2026-11-23 实测根因）。
    """
    from pylnk3 import PropertyStore, TypedPropertyValue, bytes_from_guid
    store = PropertyStore(format_id=bytes_from_guid(_FMTID))
    tv = TypedPropertyValue()
    tv.set_string(aumid)
    store.properties.append((_PID, tv))
    return store.bytes


def _find_property_store_blocks(raw, sigs=(0xA0000009,)):
    """扫描文件中所有属性存储块，返回 [(start, size), ...]。

    只认 0xA0000009 = PropertyStoreDataBlock。别把 0xA000000B 当属性块：
    它是 VistaAndAboveIDListDataBlock（存的是目标 IDList），不是属性存储。
    2026-11-26 曾误以为官方接口写出的是 0xA000000B：其实是当时 PKEY 的
    fmtid 写错，属性被写进了 shell 不认的存储（见 _FMTID 注释）。
    每块 = 4 字节 size + 4 字节 signature + 负载，size 含头尾；
    只按 signature 定位、按 size 精确切块，**不解析也不重建其它块**
    （IShellLinkW 末尾有额外填充字节、还有未知块，整区解析会失败）。
    """
    found = []
    pos = 0
    limit = len(raw) - 8
    sigs = set(sigs)
    while pos <= limit:
        sig = int.from_bytes(raw[pos + 4:pos + 8], "little")
        if sig in sigs:
            size = int.from_bytes(raw[pos:pos + 4], "little")
            if 12 <= size <= len(raw) - pos:
                found.append((pos, size))
                pos += size
                continue
        pos += 1
    return found


def _aumid_from_block(block):
    """从一个 PropertyStoreDataBlock(sig=0xA0000009) 里抽出 PID=5 的字符串。

    必须核对存储的 format_id == _FMTID：只有这个存储才是 shell 认的
    System.AppUserModel.ID。历史上 fmtid 写错的那份虽然读得出字符串，
    但 shell 不认，不能拿来当「已写入」的证据。
    """
    size = int.from_bytes(block[:4], "little")
    p = 8                      # size + signature
    end = size
    while p + 8 <= end:
        store_size = int.from_bytes(block[p:p + 4], "little")
        if store_size == 0 or p + store_size > end:
            break
        # version 是 u32=0x53505331，小端字节序落盘为 b"1SPS"（不是 "PS31"）
        # format_id 紧随其后 16 字节（uuid.bytes_le 顺序，与落盘一致）
        if (int.from_bytes(block[p + 4:p + 8], "little") == 0x53505331
                and block[p + 8:p + 24] == _FMTID_BYTES):
            q = p + 8 + 16      # size + version + format_id
            while q + 9 <= p + store_size:
                value_size = int.from_bytes(block[q:q + 4], "little")
                if value_size == 0:
                    break
                pid = int.from_bytes(block[q + 4:q + 8], "little")
                # value: 2 字节 type + 2 字节 padding + value_size 起算
                # value 从 q 起：[4B size][4B id][1B reserved]（共 9 字节）
                # 之后是 TypedPropertyValue：[2B type][2B padding][payload]
                # payload 对字符串是 [4B 字符数][UTF-16LE 内容][2B 终止]
                # → 字符串内容起点 = q + 9 + 4 + 4 = q + 17，即 value[8:]
                value = block[q + 9:q + value_size]
                if pid == _PID and len(value) >= 12:
                    raw = value[8:]
                    try:
                        return raw.decode("utf-16-le").rstrip("\x00")
                    except UnicodeDecodeError:
                        return ""
                q += value_size
        p += store_size
    return ""


def write_shortcut_aumid(lnk_path, aumid=None):
    """给已存在的 .lnk 写入 AUMID 属性。

    首选官方接口 set_shortcut_aumid_official（shell 自己拼块，格式一定认）；
    只有它失败才回落手拼字节：在 TerminalBlock 前删掉旧的单存储块、插入新块，
    其它块原样保留。不用 pylnk3 整文件序列化，也不重新序列化任何已有块——
    前者会写丢中文目录段导致双击打不开（2026-11-19 实测），后者对 IShellLinkW
    生成的块触发断言失败（2026-11-23 实测，即任务栏图标一直不生效的根因）。
    返回 (ok, detail)。
    """
    aumid = aumid or AUMID
    if sys.platform != "win32" or not os.path.exists(lnk_path):
        return False, "no-lnk"
    ok, detail = set_shortcut_aumid_official(lnk_path, aumid)
    if ok:
        return True, detail + " (official)"
    try:
        with open(lnk_path, "rb") as f:
            raw = f.read()
        # 手拼字节只替换 0xA0000009 属性块；文件里若还有别的 ExtraData 块
        # （Tracker / VistaAndAboveIDList 等），一个字节都不碰。
        blocks = _find_property_store_blocks(raw, sigs=(0xA0000009,))
        store = _property_store_bytes(aumid)
        # PropertyStoreDataBlock: size = 8 + len(store) + 4(terminal int)
        block = _u32(len(store) + 12) + _u32(0xA0000009) + store + _u32(0)
        # 在最后一个 PropertyStore 块位置替换；没有就插到末尾（TerminalBlock 前）
        if blocks:
            start, size = blocks[0]
            new_raw = raw[:start] + block + raw[start + size:]
        else:
            # 无旧块：插到文件末尾 4 字节 TerminalBlock 之前；
            # 若末尾是长填充，插到最后一个非零字节之后更稳妥。
            pos = len(raw)
            while pos > 0 and raw[pos - 1] == 0:
                pos -= 1
            new_raw = raw[:pos] + block + raw[pos:]
        with open(lnk_path, "wb") as f:
            f.write(new_raw)
        return True, aumid
    except Exception as e:
        return False, "%s: %s" % (type(e).__name__, e)


def read_shortcut_aumid(lnk_path):
    """读回 .lnk 的 AUMID，用于验证。找不到返回 ""。"""
    try:
        with open(lnk_path, "rb") as f:
            raw = f.read()
        for start, size in _find_property_store_blocks(raw):
            got = _aumid_from_block(raw[start:start + size])
            if got:
                return got
    except Exception:
        pass
    return ""
