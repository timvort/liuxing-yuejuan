# -*- coding: utf-8 -*-
"""卡纸误报可复现断言：驱动报卡纸时不得再当成"扫描结束 0 页"。"""
import os
import sys
import pythoncom

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.scanner_wia import _is_jam_error, _jam_detail, wia_scan_images
from app.scanner import Scanner, ScannerError


def test_jam_detection():
    jam = pythoncom.com_error(
        -2147352567, "发生意外。",
        (0, None, "扫描仪\\的文档送纸机中卡纸。", None, 0, -2145320958), None)
    assert _is_jam_error(jam), "真实卡纸错误必须被识别"
    assert "卡纸" in _jam_detail(jam), "应保留驱动原文"

    no_paper = pythoncom.com_error(
        -2147352567, "发生意外。",
        (0, None, "用户请求了扫描，但是文档送纸机中已没有文档剩余。",
         None, 0, -2145320957), None)
    assert not _is_jam_error(no_paper), "空纸不得误判为卡纸"
    print("[OK] 卡纸/空纸错误区分")


def test_real_device():
    """设备连着且锁存卡纸时，必须报卡纸而不是静默返回 0 页。"""
    from app.scanner_wia import wia_list_devices
    try:
        names = wia_list_devices()
    except Exception:
        names = []
    if not any("DR-G2090" in n for n in names):
        print("[SKIP] DR-G2090 当前不在线（WIA 设备：%s）" % names)
        return
    try:
        wia_scan_images("DR-G2090", mode="feeder", dpi=300,
                        color="gray", max_pages=1)
    except RuntimeError as e:
        # 设备在线但没锁存卡纸（已清除/已放纸）也属正常，只在明确报了
        # 「未找到扫描仪」时才算异常——那是枚举与扫描两次之间设备掉了。
        if "未找到扫描仪" in str(e):
            print("[SKIP] 扫描过程中设备掉线")
            return
        assert "卡纸" in str(e), "卡纸时错误文案必须明确"
        print("[OK] WIA 通道报卡纸: %s" % str(e).splitlines()[0])
    else:
        print("[SKIP] 扫描仪当前未锁存卡纸状态（可能已清除或已放纸）")


def test_full_chain():
    """GUI 实际走的链路：桥接失败回退 WIA，最终错误必须含卡纸提示。"""
    from app.scanner_wia import wia_list_devices
    try:
        names = wia_list_devices()
    except Exception:
        names = []
    if not any("DR-G2090" in n for n in names):
        print("[SKIP] DR-G2090 不在线，跳过完整链路")
        return
    try:
        Scanner("DR-G2090").scan_images(mode="feeder", dpi=300,
                                        color="gray", max_pages=1,
                                        prefer_wia=True)
    except ScannerError as e:
        msg = str(e)
        assert ("卡纸" in msg or "拒绝启动" in msg or "未找到扫描仪" in msg), \
            "完整链路必须把卡纸原因透出，实际: %s" % msg[:300]
        print("[OK] 完整链路错误可诊断: %s" % msg.splitlines()[0])
    else:
        print("[SKIP] 扫描成功，无需错误提示")


if __name__ == "__main__":
    test_jam_detection()
    test_real_device()
    test_full_chain()
    print("全部通过")
