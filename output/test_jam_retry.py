# -*- coding: utf-8 -*-
"""v2.2.1 传感器误报容错：重试边界的可复现断言。

覆盖：
1. 首页卡纸误报 → 重试一轮成功
2. 重试仍失败 → 抛出原始错误（带面板/断电指引）
3. 开关关闭 → 不重试
4. 已收到页（got_pages>0）→ 不重试（防重复卡）
5. 「进纸器没纸」→ 不当成误报，不重试
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.scanner import retry_on_jam, is_jam_error, ScannerError
from app.logutil import log

JAM = ScannerError("TWAIN 桥接失败：扫描仪拒绝启动（面板提示卡纸）")
NOPAPER = ScannerError("进纸器里没有纸，请先放好答题卡")


def test_retry_success():
    calls = [0]

    def flaky():
        calls[0] += 1
        if calls[0] == 1:
            raise JAM
        return ["ok"]

    result = retry_on_jam(flaky, got_pages=lambda: 0, log=log)
    assert result == ["ok"] and calls[0] == 2, "首页误报应重试一次并成功"
    print("[OK] 首页误报 → 重试一轮成功")


def test_retry_still_fails():
    calls = [0]

    def always_jam():
        calls[0] += 1
        raise JAM

    try:
        retry_on_jam(always_jam, got_pages=lambda: 0, log=log)
    except ScannerError as e:
        assert "卡纸" in str(e), "重试仍失败应抛出原始卡纸错误（含处理指引）"
    else:
        raise AssertionError("重试仍失败必须抛错")
    assert calls[0] == 2, "只重试一轮，不能无限重试"
    print("[OK] 重试仍失败 → 抛原始错误，仅重试一轮")


def test_disabled():
    calls = [0]

    def flaky():
        calls[0] += 1
        raise JAM

    try:
        retry_on_jam(flaky, enabled=False, got_pages=lambda: 0, log=log)
    except ScannerError:
        pass
    assert calls[0] == 1, "开关关闭时不得重试"
    print("[OK] 开关关闭 → 不重试")


def test_pages_received_no_retry():
    calls = [0]

    def flaky():
        calls[0] += 1
        raise JAM

    try:
        retry_on_jam(flaky, got_pages=lambda: 3, log=log)
    except ScannerError:
        pass
    assert calls[0] == 1, "已收到 3 页时重试会重复提交识别，必须不重试"
    print("[OK] 已收到页 → 不重试（防重复卡）")


def test_no_paper_not_jam():
    assert not is_jam_error(NOPAPER), "空纸不得误判为卡纸误报"
    calls = [0]

    def empty():
        calls[0] += 1
        raise NOPAPER

    try:
        retry_on_jam(empty, got_pages=lambda: 0, log=log)
    except ScannerError:
        pass
    assert calls[0] == 1, "空纸不应触发重试"
    print("[OK] 进纸器没纸 → 不当成误报")


if __name__ == "__main__":
    test_retry_success()
    test_retry_still_fails()
    test_disabled()
    test_pages_received_no_retry()
    test_no_paper_not_jam()
    print("全部通过")
