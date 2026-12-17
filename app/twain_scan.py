# -*- coding: utf-8 -*-
"""
twain_scan.py — 纯 ctypes TWAIN 扫描实现（不依赖第三方 TWAIN 库）

支持：
- 枚举 TWAIN 数据源（找佳能 DR-G2090 等）
- 设置分辨率 / 灰度 / 自动进纸（ADF）/ 平板
- 批量扫描：DG_IMAGE / DAT_IMAGEMEMXFER 内存传输，逐页转成 numpy 图像

只支持 64 位（加载 64 位 TWAIN 2.x DSM：System32\\twaindsm.dll）。
若目标机只有 32 位 TWAIN 驱动（只有 SysWOW64\\twain_32.dll），
64 位程序加载不了，TWAIN 通道不可用——请用 WIA 设备。

⚠ 协议要点（全部对照官方 twain.h 核实过，勿凭记忆改）：
- 常量与旧资料差异极大：DAT_PARENT=0x0004、DAT_CAPABILITY=0x0001、
  DAT_IMAGEMEMXFER=0x0103、MSG_ENABLEDS=0x0502、MSG_OPENDS=0x0401、
  MSG_ENDXFER=0x0701、MSG_GETFIRST=0x0004、DF_APP2=0x20000000。
  官方头文件已存 output/TWAIN_official.h。
- DSM_Entry 是 6 参数：DSM_Entry(pOrigin, pDest, DG, DAT, MSG, pData)，
  TWAINDSM 源码规定 pOrigin 为 NULL 直接 TWRC_FAILURE——每次都必须带应用身份。
- TW_IDENTITY 的 Id 字段是 u32（160 字节），**搭配 DSM 2.4+**；DSM 2.3 的
  二进制按旧 u16 布局编译且在 Windows 写死传 NULL 探测数据源，与佳能 x64 DS
  不兼容——本机已升级 DSM 至 2.5.1.0 并设 TWAINDSM_USEAPPID=1。
"""
import os
import time
import ctypes
from ctypes import c_void_p, c_uint16, c_uint32, byref, Structure, sizeof
# 注意：不要设置 TWAINDSM_USEAPPID 环境变量——DSM 的逻辑是反的：
# 未设置时 Windows 上传应用身份（佳能 x64 DS 需要），设置了反而传 NULL。

# ---------------- 常量（对照官方 twain.h） ----------------
DG_CONTROL = 0x0001
DG_IMAGE = 0x0002
DF_APP2 = 0x20000000   # TWAIN 2.x 应用必须在 SupportedGroups 置位

DAT_CAPABILITY = 0x0001
DAT_IDENTITY = 0x0003
DAT_PARENT = 0x0004
DAT_PENDINGXFERS = 0x0005
DAT_STATUS = 0x0008
DAT_USERINTERFACE = 0x0009
DAT_IMAGEMEMXFER = 0x0103

MSG_GET = 0x0001
MSG_GETFIRST = 0x0004
MSG_GETNEXT = 0x0005
MSG_SET = 0x0006
MSG_OPENDSM = 0x0301
MSG_CLOSEDSM = 0x0302
MSG_OPENDS = 0x0401
MSG_CLOSEDS = 0x0402
MSG_DISABLEDS = 0x0501
MSG_ENABLEDS = 0x0502
MSG_ENDXFER = 0x0701

TWRC_SUCCESS = 0
TWRC_FAILURE = 1
TWRC_INFONOTSUPPORTED = 8
TWRC_XFERDONE = 6
TWRC_ENDOFLIST = 7
TWRC_BUSY = 10

TWON_ONEVALUE = 5
TWTY_UINT16 = 0x0004
TWTY_UINT32 = 0x0005
TWTY_BOOL = 0x0006
TWTY_FIX32 = 0x0007

ICAP_PIXELTYPE = 0x0101
ICAP_XRESOLUTION = 0x1118
ICAP_YRESOLUTION = 0x1119
CAP_FEEDERENABLED = 0x1002
CAP_FEEDERLOADED = 0x1003
CAP_AUTOFEED = 0x1007
CAP_CLEARPAGE = 0x1008
CAP_INDICATORS = 0x100b

TWPT_BW = 0
TWPT_GRAY = 1
TWPT_RGB = 2

GMEM_MOVEABLE = 0x0002
GMEM_ZEROINIT = 0x0040


class TW_VERSION(Structure):
    _fields_ = [("MajorNum", c_uint16), ("MinorNum", c_uint16),
                ("Language", c_uint16), ("Country", c_uint16),
                ("Info", ctypes.c_char * 34)]   # TW_STR32 = 34 字节（含预留）


class TW_IDENTITY(Structure):
    """⚠ Id 用 u16（结构体 156 字节）：实测 DSM 2.3/2.5 的 Windows 二进制都按
    此经典布局编译（官方跨平台头文件的 u32 版与 Windows 实际二进制不符——
    u32 布局会让 DSM 读 ProductName 读到偏移空的字段而报"empty"）。"""
    _fields_ = [("Id", c_uint16),
                ("Version", TW_VERSION),
                ("ProtocolMajor", c_uint16),
                ("ProtocolMinor", c_uint16),
                ("SupportedGroups", c_uint32),
                ("Manufacturer", ctypes.c_char * 34),
                ("ProductFamily", ctypes.c_char * 34),
                ("ProductName", ctypes.c_char * 34)]


class TW_USERINTERFACE(Structure):
    _fields_ = [("ShowUI", c_uint16), ("ModalUI", c_uint16),
                ("hParent", c_void_p)]


class TW_MEMORY(Structure):
    _fields_ = [("Flags", c_uint32), ("Length", c_uint32),
                ("TheMem", c_void_p)]


class TW_IMAGEMEMXFER(Structure):
    _fields_ = [("Compression", c_uint16),
                ("BytesPerRow", c_uint32),
                ("Columns", c_uint32),
                ("Rows", c_uint32),
                ("XOffset", c_uint32),
                ("YOffset", c_uint32),
                ("BytesWritten", c_uint32),
                ("Memory", TW_MEMORY)]


class TW_ONEVALUE(Structure):
    _fields_ = [("ItemType", c_uint16), ("Item", c_uint32)]


class TW_CAPABILITY(Structure):
    _fields_ = [("Cap", c_uint16), ("ConType", c_uint16),
                ("hContainer", c_void_p)]


class TW_PENDINGXFERS(Structure):
    _fields_ = [("Count", c_uint16), ("EOJ", c_uint32)]


class TwainError(Exception):
    pass


def _fix32_to_int(v):
    """数值 → TW_FIX32 的 32 位编码。TW_FIX32 = {int16 Whole; uint16 Frac}，
    值 = Whole + Frac/65536，小端下 Whole 在低 16 位。
    旧写法 v*65536 是反的（Whole=0、Frac=300 ≈ 0.005dpi），驱动只能按
    默认分辨率出图——桥接 twain_bridge.cs 在 2026-10-16 已改正，这里
    同步修正（v2.5.0）。"""
    whole = int(v)
    frac = int(round((v - whole) * 65536.0)) & 0xFFFF
    return (whole & 0xFFFF) | (frac << 16)


class TwainScanner:
    """TWAIN 数据源封装（64 位，TWAIN 2.x DSM）。"""

    def __init__(self, device_keyword="DR-G2090", device_name=None):
        self.device_keyword = device_keyword
        self.device_name = device_name   # 指定设备名时按名精确选择（多台扫描仪时用）
        self._dll = None
        self._entry = None
        self._app = TW_IDENTITY()
        self._src = None
        self._pump_flag = None
        self.cap_warnings = []   # configure() 里没设上的能力（写日志用）

    # ---------------- DSM 加载与打开 ----------------
    def _load_dsm(self):
        candidates = ["twaindsm.dll", "twain_32.dll"]
        errs = []
        for name in candidates:
            try:
                dll = ctypes.WinDLL(name)
                proto = ctypes.WINFUNCTYPE(
                    c_uint16, c_void_p, c_void_p, c_uint16, c_uint16,
                    c_uint16, c_void_p)
                entry = proto(("DSM_Entry", dll))
                return dll, entry
            except Exception as e:
                errs.append("%s: %s" % (name, e))
        bitness = 64 if ctypes.sizeof(c_void_p) == 8 else 32
        raise TwainError(
            "未找到可用的 TWAIN 驱动管理器。\n"
            "本程序是 %d 位，只能加载 %d 位 DSM（64 位系统在 System32\\twaindsm.dll；"
            "SysWOW64\\twain_32.dll 是 32 位的，%d 位程序加载不了）。\n"
            "若你的扫描仪只装了 32 位 TWAIN 驱动，TWAIN 通道用不了——"
            "请用设备列表里的 WIA 设备扫描。\n探测记录：%s"
            % (bitness, bitness, bitness, "；".join(errs)))

    def open_dsm(self):
        self._dll, self._entry = self._load_dsm()
        app = self._app
        app.Id = 0
        app.ProtocolMajor = 2
        app.ProtocolMinor = 4
        # DF_APP2：TWAIN 2.x 应用必须置位，否则 DSM 拒绝 OPENDSM
        app.SupportedGroups = DG_IMAGE | DG_CONTROL | DF_APP2
        app.Manufacturer = b"LocalGrader"
        app.ProductFamily = b"LocalGrader"
        app.ProductName = b"LocalGrader"
        app.Version.MajorNum = 1
        app.Version.MinorNum = 27
        app.Version.Language = 0x0804  # LANG_SIMPLIFIED_CHINESE
        app.Version.Country = 86       # TWCY_CHINA
        app.Version.Info = b"LocalGrader 1.27"

        # 对照官方样例 TwainApp.cpp：
        # pOrigin=&应用身份, pDest=NULL, pData=&父窗口句柄(HWND，可为 0)
        self._hwnd = c_void_p(0)
        rc = self._call(DG_CONTROL, DAT_PARENT, MSG_OPENDSM, byref(self._hwnd),
                        origin=byref(app))
        if rc != TWRC_SUCCESS:
            raise TwainError(
                "TWAIN DSM 打开失败（rc=%d）。若反复出现请把 data\\日志.txt 发来。"
                % rc)
        self._app = app
        return self

    def _call(self, dg, dat, msg, pdata, origin=None, dest=None):
        # DSM_Entry(pOrigin, pDest, DG, DAT, MSG, pData) — TWAIN 2.x 六参数
        # TWAINDSM 源码规定：_pOrigin 为 NULL 直接 TWRC_FAILURE——
        # 每次调用都必须带应用身份；pDest 才是目标（DSM 或源）。
        if origin is None:
            origin = byref(self._app)
        return self._entry(origin, dest, dg, dat, msg, pdata)

    def _dest(self):
        """源定向三元组的 pDest：源已打开返回其身份，否则 NULL。"""
        return byref(self._src) if self._src is not None else None

    # ---------------- 设备枚举 ----------------
    def list_devices(self):
        src = TW_IDENTITY()
        rc = self._call(DG_CONTROL, DAT_IDENTITY, MSG_GETFIRST, byref(src))
        out = []
        while rc == TWRC_SUCCESS:
            name = src.ProductName.decode("gbk", "ignore").strip("\x00") or \
                   src.ProductName.decode("utf-8", "ignore").strip("\x00")
            out.append(name)
            rc = self._call(DG_CONTROL, DAT_IDENTITY, MSG_GETNEXT, byref(src))
        return out

    def open_source(self):
        src = TW_IDENTITY()
        rc = self._call(DG_CONTROL, DAT_IDENTITY, MSG_GETFIRST, byref(src))
        found = None
        names = []
        # 关键词宽松匹配：忽略大小写、连字符、空格
        # （驱动里设备名可能是 "Canon DR-G2090" / "DR G2090" / "DR-G2090 (TWAIN)" 等）
        kw_flat = self.device_keyword.replace("-", "").replace(" ", "").lower()
        while rc == TWRC_SUCCESS:
            name = src.ProductName.decode("gbk", "ignore").strip("\x00") or \
                   src.ProductName.decode("utf-8", "ignore").strip("\x00")
            names.append(name)
            if self.device_name:
                if name == self.device_name:
                    found = src
                    break
            else:
                name_flat = name.replace("-", "").replace(" ", "").lower()
                if kw_flat in name_flat:
                    found = src
                    break
            rc = self._call(DG_CONTROL, DAT_IDENTITY, MSG_GETNEXT, byref(src))
        if found is None and not self.device_name:
            # 未指定设备名且关键词没匹配到：若只有一台设备就用它
            src2 = TW_IDENTITY()
            rc = self._call(DG_CONTROL, DAT_IDENTITY, MSG_GETFIRST, byref(src2))
            if rc == TWRC_SUCCESS:
                rc = self._call(DG_CONTROL, DAT_IDENTITY, MSG_GETNEXT, byref(src2))
                if rc == TWRC_ENDOFLIST:
                    found = src2
        if found is None:
            hint = ("设备名：%s" % self.device_name) if self.device_name else \
                   ("关键词：%s" % self.device_keyword)
            raise TwainError("未找到 TWAIN 扫描仪（%s）。已发现设备：%s"
                             % (hint, names))
        rc = self._call(DG_CONTROL, DAT_IDENTITY, MSG_OPENDS, byref(found))
        if rc != TWRC_SUCCESS:
            raise TwainError("打开 TWAIN 数据源失败（rc=%d）" % rc)
        self._src = found
        return found

    # ---------------- 能力设置 ----------------
    def _set_cap_onevalue(self, cap, item_type, item_value):
        ov = TW_ONEVALUE()
        ov.ItemType = item_type
        ov.Item = item_value
        h = ctypes.windll.kernel32.GlobalAlloc(GMEM_MOVEABLE | GMEM_ZEROINIT,
                                               sizeof(TW_ONEVALUE))
        if not h:
            raise TwainError("GlobalAlloc 失败")
        try:
            p = ctypes.windll.kernel32.GlobalLock(h)
            ctypes.memmove(p, byref(ov), sizeof(TW_ONEVALUE))
            ctypes.windll.kernel32.GlobalUnlock(h)
            cap_struct = TW_CAPABILITY()
            cap_struct.Cap = cap
            cap_struct.ConType = TWON_ONEVALUE
            cap_struct.hContainer = h
            rc = self._call(DG_CONTROL, DAT_CAPABILITY, MSG_SET, byref(cap_struct),
                            dest=self._dest())
            if rc not in (TWRC_SUCCESS, TWRC_INFONOTSUPPORTED):
                raise TwainError("设置能力 0x%X 失败 rc=%d" % (cap, rc))
            return rc == TWRC_SUCCESS
        finally:
            ctypes.windll.kernel32.GlobalFree(h)

    def _get_cap(self, cap):
        """读取能力当前值（OneValue），返回 (成功?, 值)。"""
        h = ctypes.windll.kernel32.GlobalAlloc(GMEM_MOVEABLE | GMEM_ZEROINIT,
                                               sizeof(TW_ONEVALUE))
        if not h:
            return False, 0
        try:
            cap_struct = TW_CAPABILITY()
            cap_struct.Cap = cap
            cap_struct.ConType = TWON_ONEVALUE
            cap_struct.hContainer = h
            rc = self._call(DG_CONTROL, DAT_CAPABILITY, MSG_GET, byref(cap_struct),
                            dest=self._dest())
            if rc != TWRC_SUCCESS:
                return False, 0
            p = ctypes.windll.kernel32.GlobalLock(h)
            ov = TW_ONEVALUE.from_address(p)
            val = ov.Item
            ctypes.windll.kernel32.GlobalUnlock(h)
            return True, val
        finally:
            ctypes.windll.kernel32.GlobalFree(h)

    def _try_cap(self, cap, item_type, item_value, label):
        """尽力设置一项能力：失败只记日志，不中断（v2.5.0）。

        各家 TWAIN 驱动支持的能力参差不齐（有的不支持灰度、有的不让关
        进度框），旧版任何一项失败都抛异常、整条通道报废 → 回落 WIA。
        真正影响出图的分辨率/像素类型失败时，后续仍按实际像素解析。"""
        try:
            ok = self._set_cap_onevalue(cap, item_type, item_value)
        except Exception as e:
            self.cap_warnings.append("%s设置失败（%s）" % (label, e))
            return False
        if not ok:
            self.cap_warnings.append("%s驱动不支持" % label)
        return ok

    def configure(self, mode="feeder", dpi=300, color="gray"):
        """扫描前配置（在 open_source 之后调用；源定向三元组带 pDest）。"""
        self.cap_warnings = []
        self._try_cap(ICAP_XRESOLUTION, TWTY_FIX32, _fix32_to_int(dpi), "横向分辨率")
        self._try_cap(ICAP_YRESOLUTION, TWTY_FIX32, _fix32_to_int(dpi), "纵向分辨率")
        pixel = {"bw": TWPT_BW, "gray": TWPT_GRAY, "color": TWPT_RGB}.get(color, TWPT_GRAY)
        self._try_cap(ICAP_PIXELTYPE, TWTY_UINT16, pixel, "像素类型")
        self._try_cap(CAP_INDICATORS, TWTY_BOOL, 0, "关闭进度框")   # 不弹进度框
        if mode == "feeder":
            ok, loaded = self._get_cap(CAP_FEEDERLOADED)
            if ok and not loaded:
                raise TwainError("进纸器里没有纸，请先放好答题卡。")
            self._try_cap(CAP_FEEDERENABLED, TWTY_BOOL, 1, "启用进纸器")
            self._try_cap(CAP_AUTOFEED, TWTY_BOOL, 1, "自动进纸")
            self._try_cap(CAP_CLEARPAGE, TWTY_BOOL, 1, "每页清屏")
        else:
            self._try_cap(CAP_FEEDERENABLED, TWTY_BOOL, 0, "关闭进纸器")
        if self.cap_warnings:
            from .logutil import log
            log("TWAIN(64位): %s" % "；".join(self.cap_warnings))

    # ---------------- 消息泵 ----------------
    def _start_pump(self):
        """源启用期间跑一个消息泵：TWAIN 驱动多数要求宿主线程有消息循环，
        否则部分驱动在无界面采集时挂起不返回。"""
        import threading
        self._pump_flag = [True]
        flag = self._pump_flag

        def run():
            user32 = ctypes.windll.user32
            msg = ctypes.create_string_buffer(64)
            while flag[0]:
                if user32.PeekMessageW(msg, None, 0, 0, 1):   # PM_REMOVE
                    user32.TranslateMessage(msg)
                    user32.DispatchMessageW(msg)
                else:
                    time.sleep(0.01)

        threading.Thread(target=run, daemon=True).start()

    def _stop_pump(self):
        if self._pump_flag is not None:
            self._pump_flag[0] = False
            self._pump_flag = None

    # ---------------- 扫描 ----------------
    def scan_all(self, max_pages=200):
        """
        批量扫描，返回 numpy 图像列表（灰度 uint8）。
        流程：ENABLEDS（启用源，开始采集）→ 逐页 IMAGEMEMXFER 读取 →
        ENDXFER 收尾 → DISABLEDS。
        """
        import numpy as np
        from .logutil import log
        images = []
        ui = TW_USERINTERFACE()
        ui.ShowUI = 0        # 不弹驱动界面
        ui.ModalUI = 0
        ui.hParent = None
        rc = self._call(DG_CONTROL, DAT_USERINTERFACE, MSG_ENABLEDS, byref(ui),
                        dest=self._dest())
        if rc != TWRC_SUCCESS:
            raise TwainError("启用扫描源失败（rc=%d）" % rc)
        self._start_pump()
        try:
            mem = TW_IMAGEMEMXFER()
            for page in range(max_pages):
                rc = self._call(DG_IMAGE, DAT_IMAGEMEMXFER, MSG_GET, byref(mem),
                                dest=self._dest())
                if rc != TWRC_XFERDONE:
                    log("TWAIN: 第 %d 页传输返回 rc=%d（按无更多页结束）" % (page + 1, rc))
                    break
                ok, pixel = self._get_cap(ICAP_PIXELTYPE)
                pixel = pixel if ok else TWPT_GRAY
                img = self._mem_to_numpy(mem, pixel)
                if img is not None:
                    images.append(img)
                    log("TWAIN: 已接收第 %d 页" % len(images))
                # 结束本次传输，查询剩余页数
                pend = TW_PENDINGXFERS()
                self._call(DG_CONTROL, DAT_PENDINGXFERS, MSG_ENDXFER, byref(pend),
                           dest=self._dest())
                if pend.Count == 0:
                    break
        finally:
            try:
                ui2 = TW_USERINTERFACE()
                self._call(DG_CONTROL, DAT_USERINTERFACE, MSG_DISABLEDS, byref(ui2),
                           dest=self._dest())
            except Exception:
                pass
            self._stop_pump()
        return images

    def _mem_to_numpy(self, mem, pixel_type):
        import numpy as np
        h = mem.Memory.TheMem
        if not h:
            return None
        rows = int(mem.Rows)
        cols = int(mem.Columns)
        bpr = int(mem.BytesPerRow)
        try:
            p = ctypes.windll.kernel32.GlobalLock(h)
            if not p:
                return None
            buf = ctypes.string_at(p, bpr * rows)
            ctypes.windll.kernel32.GlobalUnlock(h)
        finally:
            ctypes.windll.kernel32.GlobalFree(h)

        if rows <= 0 or cols <= 0:
            return None
        if pixel_type == TWPT_RGB:
            arr = np.frombuffer(buf, dtype=np.uint8).reshape(rows, -1)[:, :cols * 3]
            arr = arr.reshape(rows, cols, 3)
            return arr
        arr = np.frombuffer(buf, dtype=np.uint8).reshape(rows, -1)[:, :cols]
        if pixel_type == TWPT_BW:
            arr = np.where(arr > 127, 255, 0).astype(np.uint8)
        return arr

    def close(self):
        """释放 TWAIN 数据源和 DSM。失败原因记录下来（供诊断），
        并确保后续能重新打开——旧驱动释放不干净是"第一次有设备、
        刷新后没有"的常见原因。"""
        errs = []
        if self._src is not None:
            try:
                self._call(DG_CONTROL, DAT_IDENTITY, MSG_CLOSEDS, byref(self._src),
                           dest=byref(self._src))
            except Exception as e:
                errs.append("CLOSEDS: %s" % e)
            self._src = None
        try:
            rc = self._call(DG_CONTROL, DAT_PARENT, MSG_CLOSEDSM, byref(self._app))
            if rc != TWRC_SUCCESS:
                errs.append("CLOSEDSM rc=%d" % rc)
        except Exception as e:
            errs.append("CLOSEDSM: %s" % e)
        self._close_error = "；".join(errs) if errs else ""

    @property
    def close_error(self):
        return getattr(self, "_close_error", "")


def scan_with_twain(mode="feeder", dpi=300, color="gray", keyword="DR-G2090",
                    device_name=None, max_pages=200):
    """便捷入口：返回 (images: [numpy], device_name)。"""
    s = TwainScanner(keyword, device_name=device_name)
    try:
        s.open_dsm()
        s.open_source()
        s.configure(mode=mode, dpi=dpi, color=color)
        imgs = s.scan_all(max_pages=max_pages)
        return imgs, s._src.ProductName.decode("gbk", "ignore").strip("\x00")
    finally:
        s.close()


if __name__ == "__main__":
    s = TwainScanner()
    s.open_dsm()
    try:
        print("TWAIN 设备：")
        for n in s.list_devices():
            print("  -", n)
    finally:
        s.close()
