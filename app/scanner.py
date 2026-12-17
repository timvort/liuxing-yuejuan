# -*- coding: utf-8 -*-
"""
scanner.py — 扫描入口（自动选择通道）

优先：TWAIN（佳能 DR-G2090 是 TWAIN 设备，纯 ctypes 实现，见 twain_scan.py）
备用：WIA（Windows Image Acquisition，pywin32 COM）

对外接口：
    list_devices()            -> [设备名...]
    scan_images(mode, dpi, color, max_pages) -> [numpy 图像...]

v2.5.0：扫描仪品牌无关——选源不再写死佳能型号（见 pick_bridge_source /
autopick_device），换任意一台有 TWAIN 或 WIA 驱动的扫描仪都能用。
"""
import os
import datetime
import numpy as np

from .twain_scan import TwainScanner, TwainError


class ScannerError(Exception):
    pass


def is_jam_error(exc):
    """异常是否为「卡纸 / 传感器脏污」类误报（v2.2.1）。

    明确排除「进纸器里没有纸 / 没有文档剩余」——那是正常结束，
    不应触发重试（重试只会让空纸扫描白等一轮）。
    """
    text = str(exc)
    if ("没有文档剩余" in text or "进纸器里没有纸" in text) \
            and "卡纸" not in text:
        return False
    return any(k in text for k in (
        "卡纸", "PAPERJAM", "paper jam", "-2145320958",
        "脏污", "不清洁", "传感器",
    ))


def retry_on_jam(func, *, enabled=True, got_pages=lambda: 0,
                 log=None, label="扫描"):
    """扫描失败且像传感器误报时，重新建立会话重试一轮（v2.2.1）。

    参数：
      func       —— 无参可调用，返回扫描结果；每次调用都是全新会话
                     （桥接=新进程，WIA=新 Connect），这本身就是「清状态」。
      got_pages  —— 返回已收到页数的函数。**只在 0 页时重试**：中途报
                    卡纸若重试，逐页回调会把已扫页重复提交识别、重复存档。
      enabled    —— 常开（界面上不再有这项开关，见 config.py 说明）。

    固件真正锁存的卡纸状态重试也清不掉（实测需断电/面板复位）——
    这里只兜住暂时性误报；重试仍失败就把原始错误抛给调用方，文案里
    已带面板/断电处理指引。
    """
    try:
        return func()
    except Exception as e:
        if not enabled or not is_jam_error(e) or got_pages() > 0:
            raise
        if log is None:
            from .logutil import log as _log
            log = _log
        first = str(e).splitlines()[0][:120]
        log("%s：传感器误报（%s），重新建立扫描会话重试一轮…" % (label, first))
        import time
        time.sleep(1.2)   # 给固件从「脏污/卡纸中断」态复位的时间
        return func()


class Scanner:
    """统一扫描入口。"""

    def __init__(self, device_keyword="DR-G2090", device_name=None):
        self.device_keyword = device_keyword
        self.device_name = device_name   # 指定设备名（从下拉列表选出的那台）

    # ---------------- 设备 ---------------- 
    def list_devices(self):
        return self.list_devices_diag()[0]

    def list_devices_diag(self):
        """
        枚举扫描设备（TWAIN + WIA），返回 (devices, diag)。
        devices: [(kind, name), ...]；diag: 各通道检测结果文字，
        列表为空时 diag 能说明具体原因（驱动缺失/枚举失败等），
        便于界面上提示用户和远程排查。

        已知现象"启动有设备、刷新后没有"多因上一次 TWAIN 会话
        释放不干净（驱动短暂占用）。因此 TWAIN 枚举到 0 台时
        自动等待后重试最多 3 次，并汇报关闭/打开阶段的错误。
        """
        import os
        import struct
        from .logutil import log
        out = []
        diag = []

        bitness = struct.calcsize("P") * 8
        win = os.environ.get("SystemRoot", r"C:\Windows")
        dsm64 = os.path.exists(os.path.join(win, "System32", "twaindsm.dll"))
        dsm32 = os.path.exists(os.path.join(win, "SysWOW64", "twain_32.dll"))
        twain_env = ("%d位程序；System32\\twaindsm.dll(%d位DSM)%s；"
                     "SysWOW64\\twain_32.dll(32位DSM)%s"
                     % (bitness, bitness,
                        "存在" if dsm64 else "不存在",
                        "存在(64位程序加载不了)" if dsm32 else "不存在"))

        def _twain_enum():
            s = TwainScanner(self.device_keyword)
            s.open_dsm()
            try:
                return s.list_devices(), s.close_error
            finally:
                s.close()

        tw = []
        tw_err = ""
        for attempt in range(1, 4):
            try:
                tw, cerr = _twain_enum()
                if tw:
                    out.extend(("TWAIN", n) for n in tw)
                    diag.append("TWAIN: 发现 %d 台设备" % len(tw))
                    break
                if attempt < 3:
                    import time
                    time.sleep(0.8)   # 旧驱动释放慢，给足时间再重试
            except Exception as e:
                tw_err = str(e)
                if attempt < 3:
                    import time
                    time.sleep(0.8)
        else:
            # 三次都枚举到 0 台
            reason = tw_err or ("枚举到 0 台" + ("；释放:%s" % cerr if cerr else ""))
            diag.append("TWAIN: %s（已自动重试3次；环境：%s）" % (reason, twain_env))

        try:
            from .scanner_wia import wia_list_devices
            w = wia_list_devices()
            out.extend(("WIA", n) for n in w)
            diag.append("WIA: 发现 %d 台设备" % len(w) if w
                        else "WIA: 枚举到 0 台设备")
        except Exception as e:
            diag.append("WIA: %s" % e)
        bridge_srcs = []
        try:
            bridge_srcs = list_bridge_sources()
        except Exception as e:
            diag.append("32位TWAIN源: %s" % e)
        if bridge_srcs:
            diag.append("32位TWAIN源(快速通道): %s" % "、".join(bridge_srcs))
        text = "；".join(diag)
        log("扫描仪检测: %s | 结果: %s" % (text, out))
        return out, text

    def scan_images(self, mode="feeder", dpi=300, color="gray", max_pages=200,
                    prefer_wia=False, page_cb=None, stop_event=None,
                    dropout_red=False):
        """
        扫描并返回 numpy 图像列表（灰度 uint8 或彩色 BGR）。
        prefer_wia=True：先走 WIA 通道（用户在下拉框里选的是 WIA 设备）。
        dropout_red: 红色套印卡（color 须 'color'），WIA 收页后取 R 通道去红底。
        page_cb: 可选回调 page_cb(页码, 图像)，每收到一页调用一次（仅 WIA 通道）。
        """
        if prefer_wia:
            # ---- 通道1：WIA（用户明确选的是 WIA 设备）----
            wia_err = None
            try:
                from .scanner_wia import wia_scan_images
                imgs = wia_scan_images(self.device_keyword, device_name=self.device_name,
                                       mode=mode, dpi=dpi, color=color,
                                       max_pages=max_pages, page_cb=page_cb,
                                       stop_event=stop_event,
                                       dropout_red=dropout_red)
                if not imgs:
                    raise ScannerError("WIA 扫描没有返回任何图像。")
                return [self._to_bgr(i) for i in imgs]
            except Exception as e:
                wia_err = e
                # ---- 通道2：TWAIN 兜底 ----
                try:
                    imgs = self._scan_twain(mode=mode, dpi=dpi, color=color,
                                            max_pages=max_pages)
                    return imgs
                except Exception as e2:
                    raise ScannerError(
                        "WIA 通道失败：%s\nTWAIN 通道也失败：%s\n"
                        "请确认扫描仪驱动已安装且已开机连接。" % (wia_err, e2))
        # ---- 默认：TWAIN 优先，失败一律回落 WIA ----
        twain_err = None
        try:
            imgs = self._scan_twain(mode=mode, dpi=dpi, color=color,
                                    max_pages=max_pages)
            return imgs
        except Exception as e:
            twain_err = e
        # TWAIN 不可用/无源/无图 → 尝试 WIA
        try:
            from .scanner_wia import wia_scan_images
            imgs = wia_scan_images(self.device_keyword, device_name=self.device_name,
                                   mode=mode, dpi=dpi, color=color,
                                   max_pages=max_pages)
            return [self._to_bgr(i) for i in imgs]
        except Exception as e2:
            raise ScannerError(
                "TWAIN 通道失败：%s\nWIA 通道也失败：%s\n"
                "请确认扫描仪驱动已安装且已开机连接。" % (twain_err, e2))

    def _scan_twain(self, mode="feeder", dpi=300, color="gray", max_pages=200):
        s = TwainScanner(self.device_keyword, device_name=self.device_name)
        try:
            s.open_dsm()
            s.open_source()
            s.configure(mode=mode, dpi=dpi, color=color)
            imgs = s.scan_all(max_pages=max_pages)
        finally:
            s.close()
        if not imgs:
            raise ScannerError("TWAIN 扫描没有返回任何图像。")
        return [self._to_bgr(i) for i in imgs]

    @staticmethod
    def _to_bgr(img):
        import cv2
        if img.ndim == 2:
            return cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        if img.shape[2] == 3:
            return cv2.cvtColor(img, cv2.COLOR_RGB2BGR)
        return img



# ---------------- 32 位 TWAIN 桥接通道 ----------------
def find_bridge_exe():
    """定位 twain_bridge.exe（32 位桥接进程）。冻结版在 exe 旁；源码版在
    dist/流星阅卷/ 或 tools/。找不到返回 None。"""
    import sys
    cands = []
    if getattr(sys, "frozen", False):
        cands.append(os.path.join(os.path.dirname(sys.executable), "twain_bridge.exe"))
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cands.append(os.path.join(root, "dist", "流星阅卷", "twain_bridge.exe"))
    cands.append(os.path.join(root, "tools", "twain_bridge.exe"))
    for c in cands:
        if os.path.exists(c):
            return c
    return None


def _flat(s):
    """型号比对用：忽略大小写、连字符、空格。"""
    return (s or "").replace("-", "").replace(" ", "").lower()


def _is_generic_twain(name):
    """wiatwain.ds 之类的「WIA 转 TWAIN」兼容桥不算真 TWAIN 驱动——
    它底层仍走 WIA，出图规格与 WIA 通道一样，没必要绕道桥接。"""
    low = (name or "").lower()
    return "generic" in low or "wiatwain" in low


# 选源时忽略的泛词：厂商/通用词，不能代表型号
_PICK_STOPWORDS = {"twain", "usb", "scan", "scanner", "driver", "wia",
                   "color", "colour", "flatbed", "feeder", "adf", "series",
                   "device"}


def _name_tokens(s):
    import re
    return {t.lower() for t in re.findall(r"[A-Za-z0-9]+", s or "")
            if len(t) >= 3 and t.lower() not in _PICK_STOPWORDS}


def pick_bridge_source(sources, keyword="", device_name=None):
    """从 32 位 TWAIN 源列表里选出要用的那台（v2.5.0，品牌无关）。

    旧版只把配置里的 device_keyword（默认 DR-G2090）传给桥接做子串匹配，
    换成别的品牌直接「未找到数据源」→ 只能走慢速 WIA，甚至完全不能用。

    选择顺序：
      1. 用户在下拉框选中的设备名（WIA 名 / TWAIN 名均可）：与源名忽略
         大小写、连字符、空格后相同或互为包含，或型号词有交集
         （"CANON DR-G2090 USB" ↔ "Canon DR-G2090 TWAIN" 的 canon/g2090）。
         **选了设备却对不上任何驱动时直接返回 None**——不拿别的型号顶替
         （否则会去打开另一台离线的扫描仪，等很久才失败）；
      2. 没选设备（device_name 为空）时：配置里的型号关键词（兼容老配置）；
      3. 仍没选到且列表里只有一台真 TWAIN 驱动就用它（兼容桥不算）。
    都不满足返回 None。
    """
    if not sources:
        return None
    if device_name:
        tgt = _flat(device_name)
        tn = _name_tokens(device_name)
        best, best_score = None, 0
        for s in sources:
            fs = _flat(s)
            if tgt and fs and (fs == tgt or (len(fs) >= 4 and fs in tgt)
                               or (len(tgt) >= 4 and tgt in fs)):
                return s
            score = len(tn & _name_tokens(s))
            if score > best_score:
                best, best_score = s, score
        return best
    kw = _flat(keyword)
    if kw:
        for s in sources:
            if kw in _flat(s):
                return s
    real = [s for s in sources if not _is_generic_twain(s)]
    if len(real) == 1:
        return real[0]
    return None


def autopick_device(devs, saved, kw, current=""):
    """下拉框自动回填（v2.5.0 抽出成纯函数，便于测试）。

    devs: [(kind, name)]；saved: 配置里记住的设备名；kw: 型号关键词；
    current: 下拉框当前文字。返回 (kind, name) 或 None（保持现状）。
    顺序：记住的设备在线 → 关键词命中的设备 → 列表第一台（仅当下拉框为空）。
    换扫描仪/换电脑后 saved 是旧设备名、不在列表里——旧版此时下拉框
    显示第一台，实际却仍按旧设备名去找，表现为「WIA 未找到扫描仪」。
    """
    if saved and any(name == saved for _, name in devs):
        return next((k, n) for k, n in devs if n == saved)
    if kw:
        hit = next(((k, n) for k, n in devs if kw.lower() in n.lower()), None)
        if hit:
            return hit
    if not current and devs:
        return devs[0]
    return None


def list_bridge_sources(exe_path=None, timeout=20):
    """列出 32 位 TWAIN 数据源（桥接进程 --list-sources），只枚举不打开设备。
    桥接缺失/超时/异常一律返回 []，不影响后续流程。"""
    import subprocess
    exe = exe_path or find_bridge_exe()
    if not exe:
        return []
    try:
        r = subprocess.run([exe, "--list-sources"], capture_output=True,
                           text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, cwd=os.path.dirname(exe),
                           creationflags=0x08000000)   # CREATE_NO_WINDOW
    except Exception:
        return []
    out = []
    for line in (r.stdout or "").splitlines():
        line = line.strip()
        if line.startswith("SOURCE "):
            name = line[len("SOURCE "):].strip()
            if name:
                out.append(name)
    return out


def scan_images_bridge(device_keyword, out_dir, dpi=300, gray=True,
                       max_pages=500, page_cb=None, stop_event=None,
                       exe_path=None, dropout_red=False, device_name=None):
    """通过 32 位桥接进程扫描（TWAIN 直连驱动，~1 秒/张；v2.5.0 品牌无关）。
    page_cb(页码, 灰度图) 逐页回调（图已归一化到长边 2600）。
    device_name: 下拉框选中的设备名——优先按它选 TWAIN 源（见
      pick_bridge_source）；device_keyword 仅作兜底。
    dropout_red: 红色套印卡——桥接按彩色出图，收页后取 R 通道去红底
    （返回 3 通道图，下游灰度转换即 R）。
    返回扫描页数。桥接失败抛 ScannerError（调用方回退 WIA）。"""
    import subprocess
    import threading
    import time
    import cv2
    from . import image_prep
    from .logutil import log

    exe = exe_path or find_bridge_exe()
    if not exe:
        raise ScannerError("未找到 twain_bridge.exe（32 位桥接进程）")
    os.makedirs(out_dir, exist_ok=True)
    # 选源：先问桥接有哪些 32 位 TWAIN 驱动，再按「选中的设备 → 关键词 →
    # 唯一真源」挑一台，把源名原样回传（桥接按子串匹配，必中它自己）。
    # 枚举失败则退回旧行为（直接拿关键词让桥接自己找）。
    sources = list_bridge_sources(exe)
    if sources:
        pick = pick_bridge_source(sources, device_keyword, device_name)
        if pick is None:
            raise ScannerError(
                "快速通道（32 位 TWAIN）里没有这台扫描仪的驱动"
                "（已装的驱动：%s），改走 WIA 通道" % "、".join(sources))
        keyword = pick
    else:
        keyword = device_keyword
    cmd = [exe, "--dpi", str(dpi), "--keyword", keyword,
           "--out", out_dir, "--max", str(max_pages)]
    if not gray or dropout_red:
        cmd.append("--color")
    log("TWAIN桥接: 启动 %s（数据源：%s）"
        % (os.path.basename(exe), keyword))
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, encoding="utf-8", errors="replace",
                            cwd=os.path.dirname(exe),
                            creationflags=0x08000000)   # CREATE_NO_WINDOW

    def _watch_stop():
        if stop_event is None:
            return
        flag = os.path.join(out_dir, "stop.flag")
        while proc.poll() is None:
            if stop_event.is_set():
                try:
                    open(flag, "w").close()
                except Exception:
                    pass
                return
            time.sleep(0.2)

    threading.Thread(target=_watch_stop, daemon=True).start()

    pages = []
    err_lines = []

    def _reader():
        for line in proc.stdout:
            line = line.strip()
            if line.startswith("PAGE "):
                try:
                    # 只取页码，路径按 out 目录本地拼回——桥接输出的路径文本在
                    # 编码链路上出过乱码（曾致整批 0 页），不可信
                    no = int(line.split(" ", 2)[1])
                    path = os.path.join(out_dir, "page_%03d.jpg" % no)
                    img = None
                    deadline = time.time() + 3.0
                    while img is None and time.time() < deadline:
                        if os.path.exists(path):
                            img = cv2.imdecode(np.fromfile(path, dtype=np.uint8),
                                               cv2.IMREAD_COLOR)
                        if img is None:
                            time.sleep(0.05)
                    if img is None:
                        log("TWAIN桥接: 第 %d 页 3 秒内未等到文件，跳过" % no)
                        continue
                    # v1.25.13 顺序修正：反相判定用"去红探测图"（红印刷不干
                    # 扰亮度判定），翻转作用于原图；亮度/长边缩放全部在原
                    # 始图上做。v2.4.0：彩色原图直接返回，去红延迟到识别
                    # 入口对齐之后（提前去红外框检测会锁错，见 omr 注释）。
                    if dropout_red:
                        probe = image_prep.dropout_red(img)
                        inverted = image_prep.is_inverted(probe)
                    else:
                        inverted = image_prep.is_inverted(img)
                    if inverted:
                        img = cv2.bitwise_not(img)
                        log("TWAIN桥接: 第 %d 页为反相图，已自动反转" % no)
                    img, _ = image_prep.ensure_paper_bright(img)
                    scale = 2600.0 / max(img.shape[:2])
                    if scale < 1.0:
                        img = cv2.resize(img, None, fx=scale, fy=scale,
                                         interpolation=cv2.INTER_AREA)
                    # 纸张几何归一已移至识别入口按模板 paper_aspect 执行
                    # （v1.26.0，omr.normalize_paper_to_aspect）。画幅比例
                    # 启发式隐含"纸充满画幅且是 A4"假设，对通用练习卡
                    # （真实纸比 ~1.43-1.48）和英语卡（0.94）会误拉变形
                    # （2026-10-25 实测），归档图保留驱动原始几何。
                    pages.append((int(no), img))
                    if page_cb:
                        page_cb(int(no), img)
                except Exception as e:
                    log("TWAIN桥接: 页处理失败 %s" % e)
            elif line.startswith(("ERROR", "SOURCES", "SOURCE", "DONE", "STOP")):
                if line.startswith("ERROR"):
                    err_lines.append(line)
                log("TWAIN桥接: %s" % line)

    t = threading.Thread(target=_reader, daemon=True)
    t.start()
    try:
        rc = proc.wait(timeout=600)
    except subprocess.TimeoutExpired:
        proc.kill()
        raise ScannerError("TWAIN 桥接超时（10 分钟无进展），已终止")

    # 等读线程把最后的输出处理完
    t.join(timeout=5)
    stderr = ""
    try:
        stderr = proc.stderr.read() or ""
    except Exception:
        pass
    if rc not in (0, 2) and not pages:
        # 旧代码把 err_lines（列表）当字符串判型，stderr 永远拼不进报错，
        # 且 rc=1（启用扫描源失败）只显示"异常退出"，看不出是卡纸。
        detail = ("；".join(err_lines) or stderr or "").strip()[:200]
        msg = {
            "1": ("扫描仪拒绝启动（驱动返回失败）。若机器面板提示卡纸，"
                  "请先按停止/清除键；确认无纸卡住时可关电源 30 秒后重开。"
                  + ("；驱动原文：%s" % detail if detail else "")),
            "3": "扫描仪离线或未找到 TWAIN 数据源",
        }.get(str(rc), "桥接进程异常退出 rc=%d %s" % (rc, detail))
        raise ScannerError("TWAIN 桥接失败：%s" % msg)
    log("TWAIN桥接: 完成 %d 页 rc=%d" % (len(pages), rc))
    return len(pages)

def save_images(images, out_dir, prefix="page"):
    """把图像保存为 PNG，返回路径列表。"""
    import cv2
    os.makedirs(out_dir, exist_ok=True)
    paths = []
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    for i, img in enumerate(images, 1):
        p = os.path.join(out_dir, f"{prefix}_{i:03d}_{ts}.png")
        ok, buf = cv2.imencode(".png", img)
        if ok:
            buf.tofile(p)
            paths.append(p)
    return paths


if __name__ == "__main__":
    s = Scanner()
    print("设备列表：")
    for kind, name in s.list_devices():
        print(f"  [{kind}] {name}")
