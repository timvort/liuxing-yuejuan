# -*- coding: utf-8 -*-
"""
scanner_wia.py — WIA 备用扫描通道（pywin32 COM）
TWAIN 快速通道不可用时使用；扫描仪只要装了 WIA 驱动就能走这里。
v2.5.0：去掉佳能专属假设——图像格式按驱动支持的选、找不到设备时列出
可用设备、首页取图失败把驱动原文透给界面，并在日志里记属性快照。
"""
import os
import time
import numpy as np

WIA_FMT_TIFF = "{B96B3CB1-0728-11D3-9D7B-0000F81EF32E}"
WIA_FMT_PNG = "{B96B3CAF-0728-11D3-9D7B-0000F81EF32E}"
WIA_FMT_BMP = "{B96B3CAB-0728-11D3-9D7B-0000F81EF32E}"
WIA_FMT_JPEG = "{B96B3CAE-0728-11D3-9D7B-0000F81EF32E}"
WIA_IPA_FORMAT = 4103

PID_HORIZONTAL_RESOLUTION = 6146
PID_VERTICAL_RESOLUTION = 6147
PID_CURRENT_INTENT = 4104
PID_DOCUMENT_HANDLING_SELECT = 3087
PID_DOCUMENT_HANDLING_STATUS = 3092
INTENT_GRAY = 2
INTENT_COLOR = 1
DOC_STATUS_FEED_READY = 0x1     # 进纸器里有纸


def _feeder_ready(item):
    """进纸器是否还有纸。查不到该属性时返回 True（别拦，交给驱动判断）。"""
    v = _prop(item.Properties, PID_DOCUMENT_HANDLING_STATUS, None)
    if v is None:
        return True
    try:
        return bool(int(v) & DOC_STATUS_FEED_READY)
    except Exception:
        return True


def _prop(props, name_or_id, default=None):
    try:
        return props(name_or_id).Value
    except Exception:
        return default


def _set_prop(props, name_or_id, value):
    try:
        props(name_or_id).Value = value
        return True
    except Exception:
        return False


# WIA 驱动内部错误码：文档送纸机卡纸（实测佳能 DR-G2090 报此码）
WIA_JAM_CODE = "-2145320958"


def _is_jam_error(e):
    """区分「没纸了」和「驱动报卡纸」：前者正常收尾，后者必须提示用户。"""
    text = " ".join(str(a) for a in getattr(e, "args", ()))
    return (WIA_JAM_CODE in text or "卡纸" in text
            or "paper jam" in text.lower())


def _jam_detail(e):
    """抽出驱动原文，如「扫描仪\\的文档送纸机中卡纸。」"""
    try:
        args = e.args
        if len(args) > 2 and isinstance(args[2], (tuple, list)):
            for item in args[2]:
                if isinstance(item, str) and ("卡纸" in item
                                              or "jam" in item.lower()):
                    return item
    except Exception:
        pass
    return str(e)


_NOPAPER_HINTS = (
    "没有文档剩余", "文档送纸机中已没有", "进纸器里没有纸", "进纸器已空",
    "没有纸", "无纸", "纸盒已空",
    "no paper", "paper empty", "out of paper", "no documents",
    "feeder is empty", "feeder empty", "adf empty",
)


def _driver_text(e):
    """抽出驱动给的原文（com_error 的 excepinfo 里第一段非空文字），
    取不到再退回整段异常文本。"""
    try:
        args = e.args
        if len(args) > 2 and isinstance(args[2], (tuple, list)):
            for item in args[2]:
                if (isinstance(item, str) and item.strip()
                        and item.strip() != "发生意外。"):
                    return item
    except Exception:
        pass
    return str(e)


def _classify_transfer_error(e):
    """Transfer 抛错的原因分类：'jam' 卡纸 / 'nopaper' 没纸 / 'other' 其他。

    旧版除卡纸外一律当成「扫描结束」——别的品牌驱动报的「设备被占用」
    「参数不支持」等也变成「扫描完成 0 页」，看不出真因（v2.5.0）。
    """
    if _is_jam_error(e):
        return "jam"
    text = _driver_text(e).lower()
    if any(h in text for h in _NOPAPER_HINTS):
        return "nopaper"
    return "other"


def no_device_msg(device_name, device_keyword, names):
    """WIA 里找不到要用的扫描仪时的提示（列出当前可见设备）。"""
    want = ("「%s」" % device_name if device_name
            else "型号含「%s」的设备" % (device_keyword or "（未指定）"))
    return ("WIA 未找到扫描仪：要找的是%s，当前能看到的扫描仪：%s。"
            "如果换了扫描仪：请点「刷新」，再在下拉框里选新扫描仪。"
            % (want, "、".join(names) or "无"))


def _norm_fmt(v):
    return str(v).strip().strip("{}").upper()


def pick_transfer_format(props):
    """从驱动支持的图像格式里挑一个（TIFF > PNG > BMP > JPEG）。

    各家驱动支持的格式不一样，旧代码写死 TIFF——不支持的驱动在
    Transfer 时直接报错。读不到支持列表时仍用 TIFF（原行为不变）。"""
    try:
        sup = None
        for prop in props:
            try:
                pid = prop.PropertyID
            except Exception:
                continue
            if pid == WIA_IPA_FORMAT:
                sup = {_norm_fmt(v) for v in prop.SupportedValues}
                break
        if not sup:
            return WIA_FMT_TIFF
        for f in (WIA_FMT_TIFF, WIA_FMT_PNG, WIA_FMT_BMP, WIA_FMT_JPEG):
            if _norm_fmt(f) in sup:
                return f
    except Exception:
        pass
    return WIA_FMT_TIFF


def property_snapshot(item):
    """读回关键属性的当前值（分辨率/意图/进纸器/状态），写日志用——
    换了扫描仪识别异常时，靠它判断驱动是否真的按 300dpi、进纸器出图。"""
    out = {}
    for prop in item.Properties:
        try:
            pid = prop.PropertyID
        except Exception:
            continue
        if pid in (6146, 6147, 6148, 3087, 3092):
            try:
                out[pid] = prop.Value
            except Exception:
                pass
    return out


def wia_list_devices():
    import win32com.client
    import pythoncom
    # 枚举通常在后台线程跑（GUI 刷新按钮），COM 必须先初始化，
    # 否则 Dispatch 必报 CoInitialize 未调用 → 表现为"刷新后列表为空"
    pythoncom.CoInitialize()
    try:
        wia = win32com.client.Dispatch("WIA.DeviceManager")
        out = []
        for i in range(1, wia.DeviceInfos.Count + 1):
            info = wia.DeviceInfos.Item(i)
            out.append(str(_prop(info.Properties, "Name") or "未知设备"))
        return out
    finally:
        pythoncom.CoUninitialize()


def _match(name, device_name, device_keyword):
    """设备匹配：指定了设备名则精确匹配；否则关键词宽松匹配
    （忽略大小写、连字符、空格，兼容 "Canon DR-G2090" / "DR G2090" 等变体）。"""
    if device_name:
        return name == device_name
    kw = device_keyword.replace("-", "").replace(" ", "").lower()
    nm = name.replace("-", "").replace(" ", "").lower()
    return kw in nm


def wia_scan_images(device_keyword, device_name=None, mode="feeder", dpi=300,
                    color="gray", max_pages=200, page_cb=None, stop_event=None,
                    dropout_red=False):
    """扫描返回 numpy 图像列表（灰度，color='color' 时为 BGR）。
    page_cb: 可选回调 page_cb(页码, 图像)，每收到一页调用一次（用于实时显示）。
    dropout_red: 红色套印卡——color 须为 'color'，收页后取 R 通道去红底，
    返回 3 通道图（R 复制三路）。"""
    import win32com.client
    import pythoncom
    import cv2
    pythoncom.CoInitialize()
    wia = win32com.client.Dispatch("WIA.DeviceManager")
    info = None
    seen = []
    for i in range(1, wia.DeviceInfos.Count + 1):
        cand = wia.DeviceInfos.Item(i)
        name = str(_prop(cand.Properties, "Name") or "")
        if not name:
            continue
        seen.append(name)
        if _match(name, device_name, device_keyword):
            info = cand
            break
    if info is None:
        raise RuntimeError(no_device_msg(device_name, device_keyword, seen))
    dev = info.Connect()
    item = dev.Items(1)
    # 分辨率/意图设置（佳能 DR-G2090 实测）：该驱动的属性 ID 与标准不同——
    # 6146=Current Intent、6147=Horizontal Resolution、6148=Vertical Resolution
    # （旧代码把 6146/6147 当水平/垂直分辨率，垂直从来没设置过 → 按 ~437dpi 出图）。
    # 且不能按数字 PID 索引属性集合（会"索引超出范围"），必须遍历按 PropertyID 匹配。
    want = {6146: (INTENT_COLOR if color == "color" else INTENT_GRAY),
            6147: dpi, 6148: dpi}
    for prop in item.Properties:
        try:
            pid = prop.PropertyID
        except Exception:
            continue
        if pid in want:
            try:
                prop.Value = want[pid]
            except Exception:
                pass
    if mode == "feeder":
        _set_prop(item.Properties, PID_DOCUMENT_HANDLING_SELECT, 2)   # FEEDER
    else:
        _set_prop(item.Properties, PID_DOCUMENT_HANDLING_SELECT, 1)   # FLATBED

    import tempfile
    from .logutil import log
    # 属性快照进日志：换扫描仪后若出图规格不对（识别率差），据此判断
    # 驱动是否接受了 300dpi / 进纸器设置，还是按自己的默认值出图
    fmt = pick_transfer_format(item.Properties)
    log("WIA: 设备「%s」属性快照 %s，取图格式=%s"
        % (name, property_snapshot(item), fmt))
    images = []
    tmpdir = tempfile.mkdtemp(prefix="wia_scan_")
    for idx in range(max_pages):
        # 停止请求：页间检查（已扫的页照常返回，与 TWAIN 桥接行为一致）
        if stop_event is not None and stop_event.is_set():
            log("WIA: 收到停止请求，第 %d 页前结束扫描" % (idx + 1))
            break
        # 关键：再次 Transfer 前先查进纸器状态。进纸器空了还调 Transfer，
        # 部分驱动会无限等待（表现为"扫描中"永远不结束——建模板只放
        # 一张纸时必现）。首张无纸则直接报错。
        if mode == "feeder" and not _feeder_ready(item):
            if idx == 0:
                raise RuntimeError("进纸器里没有纸，请先放好答题卡再扫描")
            log("WIA: 第 %d 页前进纸器已空，正常结束" % (idx + 1))
            break
        try:
            img = item.Transfer(fmt)
        except pythoncom.com_error as e:
            # 有的驱动空纸时抛错而不是等待 → 按"没有更多页"处理。
            # 但「卡纸」不是正常结束：佳能 DR-G2090 固件锁存卡纸状态时，
            # 即使纸仓是空的也会抛 DISP_E_EXCEPTION + 内部码 -2145320958，
            # 旧代码一律当扫完 → 界面只显示"扫描完成 0 页"，看不出真因。
            kind = _classify_transfer_error(e)
            if kind == "jam":
                raise RuntimeError(
                    "扫描仪进纸器卡纸（驱动原始错误：%s）。\n"
                    "如果确认机器里没有纸：请查看扫描仪面板是否显示卡纸提示，"
                    "按停止/清除键确认；仍不行就关电源 30 秒后重开，再重试。"
                    % _jam_detail(e))
            if kind == "other" and idx == 0:
                # 第一张就失败且既不是卡纸也不是没纸（设备被占用/驱动
                # 不接受参数/连接异常…）：把驱动原文透给界面，别报成
                # 「扫描完成 0 页」。中途失败仍按「没有更多页」收尾，
                # 已扫到的页照常有效。
                raise RuntimeError(
                    "扫描仪取图失败（驱动原文：%s）。\n"
                    "请确认扫描仪面板没有报错、数据线已连好；"
                    "如果换了扫描仪，请点「刷新」后在下拉框重新选择。"
                    "仍失败请把 data\\日志.txt 发给作者。"
                    % _driver_text(e))
            log("WIA: 第 %d 页 Transfer 失败（视为扫描结束）: %s" % (idx + 1, e))
            break
        # 直接从内存取图像数据（FileData），省去写盘+重读的 ~1s/页
        try:
            data = img.FileData
            g = cv2.imdecode(np.frombuffer(data, dtype=np.uint8),
                             cv2.IMREAD_COLOR if color == "color"
                             else cv2.IMREAD_GRAYSCALE)
            if g is None:
                raise ValueError("解码失败")
        except Exception:
            p = os.path.join(tmpdir, f"p{idx}.tif")
            img.SaveFile(p)
            g = _load_color(p) if color == "color" else _load_gray(p)
        # v1.25.13 顺序修正（同桥接通道）：反相判定用"去红探测图"（曝光偏暗
        # 的正常件在去红图上纸面是亮的，不会误判成底片；真底片去红后整页
        # 仍黑，照样能识别出来修复），翻转作用于原图；亮度/长边缩放全部在
        # 原始图上做。v2.4.0：彩色原图直接返回，去红延迟到识别入口对齐
        # 之后（提前去红外框检测会锁错，见 omr 注释）。
        from .image_prep import is_inverted as _is_inverted
        from .image_prep import ensure_paper_bright as _ensure
        if dropout_red:
            from .image_prep import dropout_red as _drop
            if _is_inverted(_drop(g)):
                g = cv2.bitwise_not(g)
                log("WIA: 第 %d 页为反相图，已自动反转" % (idx + 1))
        else:
            g, inverted = _ensure(g)
            if inverted:
                log("WIA: 第 %d 页为反相图，已自动反转" % (idx + 1))
        # 驱动若忽略 DPI 按 ~437dpi 出图则降到长边 3500；真 300dpi（2480×3508）
        # 保持原生不缩——缩图会砍半轻涂笔迹的信号，考号/浅涂点容易漏读
        scale = 3500.0 / max(g.shape[:2])
        if scale < 1.0:
            g = cv2.resize(g, None, fx=scale, fy=scale,
                           interpolation=cv2.INTER_AREA)
        # 纸张几何归一已移至识别入口按模板 paper_aspect 执行（v1.26.0）；
        # 画幅比例启发式对非 A4 卡会误拉变形（2026-10-25 实测），不再调用。
        images.append(g)
        log("WIA: 已接收第 %d 页" % (idx + 1))
        if page_cb:
            try:
                page_cb(idx + 1, g)
            except Exception as e:
                log("WIA: page_cb 异常（忽略继续）: %s" % e)
        time.sleep(0.05)
    return images


def _load_color(path):
    import cv2
    img = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
    return img


def _load_gray(path):
    import cv2
    img = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
    return img
