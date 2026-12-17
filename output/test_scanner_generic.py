# -*- coding: utf-8 -*-
"""扫描仪品牌无关（v2.5.0）可复现断言。

背景：程序原来只认佳能 DR-G2090——桥接进程的关键词写死型号、换扫描仪后
下拉框显示的设备和实际使用的设备不一致、WIA 取图格式写死 TIFF、
驱动报错被吞成「扫描完成 0 页」。这些都不需要真扫描仪，纯函数即可验证。

用法：python output/test_scanner_generic.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.scanner import autopick_device, pick_bridge_source, list_bridge_sources
from app.scanner_wia import (_classify_transfer_error, _driver_text,
                             no_device_msg, pick_transfer_format,
                             WIA_FMT_TIFF, WIA_FMT_PNG, WIA_FMT_BMP,
                             WIA_FMT_JPEG)
from app.twain_scan import _fix32_to_int


def test_autopick():
    devs = [("WIA", "HP LaserJet MFP M232dwc (0DE89A)"),
            ("WIA", "CANON DR-G2090 USB #2")]
    # 记住的设备在线 → 用它
    assert autopick_device(devs, "CANON DR-G2090 USB #2", "DR-G2090", "") == \
        ("WIA", "CANON DR-G2090 USB #2")
    # 记住的是旧扫描仪（已不在）→ 关键词命中的设备
    assert autopick_device(devs, "华高 S1500", "DR-G2090", "") == \
        ("WIA", "CANON DR-G2090 USB #2")
    # 换电脑：旧设备不在、关键词也不中、下拉框为空 → 列表第一台
    hg = [("WIA", "HP LJ M125126 Scan"), ("WIA", "HUAGAO S-1500")]
    assert autopick_device(hg, "CANON DR-G2090 USB #2", "DR-G2090", "") == \
        ("WIA", "HP LJ M125126 Scan")
    # 下拉框已有内容且都匹配不上 → 保持现状（返回 None）
    assert autopick_device(hg, "", "", "WIA: HUAGAO S-1500") is None
    # 没有设备
    assert autopick_device([], "", "DR-G2090", "") is None
    print("[OK] 下拉框自动回填：旧设备不在线时仍能选到可用设备")


def test_pick_bridge_source():
    canon = ["Canon DR-G2090 TWAIN", "Generic 20BW-7 TWAIN"]
    # 佳能原行为不变：关键词命中
    assert pick_bridge_source(canon, "DR-G2090") == "Canon DR-G2090 TWAIN"
    # 选中的设备名（WIA 名）能对上 TWAIN 源名（型号词交集）
    assert pick_bridge_source(canon, "DR-G2090",
                              "CANON DR-G2090 USB #2") == "Canon DR-G2090 TWAIN"
    # 换了扫描仪：配置关键词还是旧型号，按选中的设备名选到新驱动
    hg = ["Huagao S1500 TWAIN", "Generic 20BW-7 TWAIN"]
    assert pick_bridge_source(hg, "DR-G2090", "HUAGAO S-1500") == \
        "Huagao S1500 TWAIN"
    # 用户明确选了华高：即使列表里还登记着佳能驱动，也优先华高
    both = ["Canon DR-G2090 TWAIN", "Huagao S1500 TWAIN"]
    assert pick_bridge_source(both, "DR-G2090", "HUAGAO S-1500") == \
        "Huagao S1500 TWAIN"
    # 选中的设备在快速通道里没有驱动（如只有 WIA 驱动）：不拿别的型号顶替。
    # 旧逻辑会退回按关键词打开佳能——设备离线时要等很久才失败
    assert pick_bridge_source(canon, "DR-G2090", "HUAGAO S-1500") is None, \
        "选中的设备没有 32 位驱动时不得改用其他型号"
    # 没选设备、关键词不中，但只有一台真驱动 → 用它
    assert pick_bridge_source(["华高高速扫描仪"], "DR-G2090", None) == \
        "华高高速扫描仪"
    # 只剩 WIA 兼容桥（不是真 TWAIN 驱动）→ 不选，直接走 WIA
    assert pick_bridge_source(["Generic 20BW-7 TWAIN"], "", None) is None
    # 多台且无从判断 → 不选（宁可不走快速通道，也不抓错设备）
    assert pick_bridge_source(both, "", None) is None
    assert pick_bridge_source([], "DR-G2090", "x") is None
    print("[OK] 快速通道选源：按选中设备 > 型号关键词 > 唯一驱动")


def test_transfer_error_classify():
    import pythoncom

    def ce(text, code):
        return pythoncom.com_error(-2147352567, "发生意外。",
                                   (0, None, text, None, 0, code), None)

    jam = ce("扫描仪\\的文档送纸机中卡纸。", -2145320958)
    nopaper = ce("用户请求了扫描，但是文档送纸机中已没有文档剩余。", -2145320957)
    busy = ce("设备正被其他程序使用。", -2145320934)
    assert _classify_transfer_error(jam) == "jam"
    assert _classify_transfer_error(nopaper) == "nopaper"
    assert _classify_transfer_error(busy) == "other", \
        "非卡纸/非没纸的驱动错误不得再被当成「扫描结束」"
    assert _classify_transfer_error(
        ce("The document feeder is empty.", 0)) == "nopaper"
    assert "设备正被其他程序使用" in _driver_text(busy), "应透出驱动原文"
    print("[OK] 取图失败分类：卡纸 / 没纸 / 其他（原文透出）")


class _Prop:
    def __init__(self, pid, values=None):
        self.PropertyID = pid
        self.SupportedValues = values or []


def test_format_and_messages():
    # 驱动不支持 TIFF → 用它支持的 PNG；支持 TIFF → 保持原行为
    assert pick_transfer_format([_Prop(4103, ["{B96B3CAF-0728-11D3-9D7B-0000F81EF32E}",
                                             WIA_FMT_JPEG])]) == WIA_FMT_PNG
    assert pick_transfer_format([_Prop(4103, [WIA_FMT_TIFF, WIA_FMT_BMP])]) == \
        WIA_FMT_TIFF
    assert pick_transfer_format([_Prop(4103, ["B96B3CAB-0728-11D3-9D7B-0000F81EF32E"])]) \
        == WIA_FMT_BMP
    # 读不到支持列表 → 仍用 TIFF（原行为）
    assert pick_transfer_format([_Prop(6147, [300])]) == WIA_FMT_TIFF
    assert pick_transfer_format([]) == WIA_FMT_TIFF

    msg = no_device_msg("CANON DR-G2090 USB #2", "DR-G2090",
                        ["HP LJ M125126 Scan", "HUAGAO S-1500"])
    assert "未找到扫描仪" in msg and "HUAGAO S-1500" in msg and "刷新" in msg
    print("[OK] 取图格式按驱动支持选择；找不到设备时列出可用设备")


def test_fix32():
    # TW_FIX32：Whole 在低 16 位。300dpi 必须编码成 300（旧版是 300*65536）
    assert _fix32_to_int(300) == 300, "300dpi 的 FIX32 编码错误"
    assert _fix32_to_int(200) == 200
    v = _fix32_to_int(299.5)
    assert (v & 0xFFFF) == 299 and (v >> 16) == 0x8000, "小数部分应在高 16 位"
    print("[OK] 64 位 TWAIN 分辨率编码（TW_FIX32）")


def test_bridge_list():
    """真跑桥接 --list-sources（只枚举不打开设备）：本机装了佳能 32 位
    驱动时应列出 Canon；没有 32 位 DSM 的机器上返回空列表，不得抛异常。"""
    srcs = list_bridge_sources()
    if srcs:
        print("[OK] 桥接枚举 32 位 TWAIN 源：%s" % "、".join(srcs))
    else:
        print("[SKIP] 本机无 32 位 TWAIN 驱动管理器（或无桥接 exe）")


def test_twain_configure_tolerant():
    """能力设置失败不再抛异常（各家驱动支持的能力不同）。"""
    from app.twain_scan import TwainScanner, TwainError
    s = TwainScanner()

    def _boom(*_a):
        raise TwainError("设置能力 0x1118 失败 rc=1")
    s._set_cap_onevalue = _boom        # 模拟驱动拒绝设置，不真调 DSM
    s.cap_warnings = []
    assert s._try_cap(0x1118, 7, 300, "横向分辨率") is False
    assert "横向分辨率" in s.cap_warnings[0]

    def _unsupported(*_a):
        return False                   # TWRC_INFONOTSUPPORTED：驱动不支持
    s._set_cap_onevalue = _unsupported
    assert s._try_cap(0x100B, 6, 0, "关闭进度框") is False
    assert "驱动不支持" in s.cap_warnings[-1]
    print("[OK] 64 位 TWAIN 能力设置失败只记日志，不中断")


def test_gui_devsync():
    """界面层回归：配置里记着旧扫描仪（换电脑/换扫描仪）时，启动后
    「下拉框显示的设备」必须等于「实际扫描用的设备」。
    旧版下拉框显示列表第一台，实际却仍按旧设备名去找 → WIA 未找到扫描仪。"""
    import json
    import tempfile
    import time
    import tkinter as tk
    from app import config as cfgmod
    from app import gui as guimod

    tmp = tempfile.mkdtemp(prefix="liuxing_devsync_")
    cfgmod.PROJECT_ROOT = tmp
    cfgmod.DATA_ROOT = tmp
    cfg = json.loads(json.dumps(cfgmod.DEFAULT_CONFIG))
    cfg["scan"]["device_name"] = "CANON DR-G2090 USB #2"     # 旧扫描仪
    cfg["scan"]["device_keyword"] = "DR-G2090"
    cfg["scan"]["prefer_wia"] = True
    with open(os.path.join(tmp, "config.json"), "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False)
    root = tk.Tk()
    root.withdraw()
    try:
        app = guimod.MainApp(root)
        # 设备检测在后台线程，结果靠 root.after 送回界面——必须在真正的
        # 主循环里等（root.update() 不行：后台线程注册回调会报
        # 「main thread is not in main loop」，结果永远送不回来）
        deadline = time.time() + 30

        def _poll():
            if app.scan_dev_var.get() or time.time() > deadline:
                root.quit()
            else:
                root.after(100, _poll)
        root.after(100, _poll)
        root.mainloop()
        sel = app.scan_dev_var.get()
        if not sel:
            print("[SKIP] 本机当前没有在线的扫描仪，界面同步用例跳过")
            return
        shown = sel.split(":", 1)[1].strip()
        used = app.cfg["scan"]["device_name"]
        assert shown == used, (
            "下拉框显示 %r，实际使用 %r——两者必须一致" % (shown, used))
        scanner = app._selected_scanner()
        assert scanner.device_name == shown, "扫描入口仍拿着旧设备名"
        assert "CANON DR-G2090" not in shown, "佳能不在线时不应再选它"
        print("[OK] 换扫描仪后下拉框显示 = 实际使用的设备：%s" % sel)
    finally:
        root.destroy()


if __name__ == "__main__":
    test_autopick()
    test_pick_bridge_source()
    test_transfer_error_classify()
    test_format_and_messages()
    test_fix32()
    test_twain_configure_tolerant()
    test_bridge_list()
    test_gui_devsync()
    print("全部通过")
