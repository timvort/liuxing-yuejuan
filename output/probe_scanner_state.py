# -*- coding: utf-8 -*-
"""只读诊断：通过 WIA 读取佳能 DR-G2090 当前状态，并尝试扫 1 页验证通道。

不放纸也能跑：没纸时会明确返回"进纸器空"，不会造成误扫。
用法：venv-TIM-WORK\Scripts\python.exe output\probe_scanner_state.py
"""
import sys
import os
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import pythoncom
import win32com.client


def dump(props, tag):
    print("--- %s properties ---" % tag)
    for i in range(1, props.Count + 1):
        try:
            p = props.Item(i)
            v = p.Value
            s = repr(v)
            if len(s) > 120:
                s = s[:120] + "..."
            print("  %-6s %-38s %s" % (p.PropertyID, p.Name, s))
        except Exception as e:
            print("  [prop %d error] %s" % (i, e))


def main():
    pythoncom.CoInitialize()
    try:
        mgr = win32com.client.Dispatch("WIA.DeviceManager")
        found = None
        for i in range(1, mgr.DeviceInfos.Count + 1):
            info = mgr.DeviceInfos.Item(i)
            try:
                name = str(info.Properties("Name").Value)
            except Exception:
                name = ""
            print("WIA 设备: %s" % name)
            if "DR-G2090" in name:
                found = info
        if found is None:
            print("未找到 DR-G2090")
            return
        dev = found.Connect()
        dump(dev.Properties, "DEVICE")
        item = dev.Items(1)
        dump(item.Properties, "ITEM")

        print("--- 尝试 WIA 原始 Transfer（保留驱动原始错误）---")
        # 设成进纸器模式（和阅卷程序一致）
        try:
            item.Properties(3087).Value = 2  # FEEDER
            print("  已切换 FEEDER 模式")
        except Exception as e:
            print("  切换 FEEDER 失败: %s" % e)
        WIA_FMT_TIFF = "{B96B3CB1-0728-11D3-9D7B-0000F81EF32E}"
        try:
            img = item.Transfer(WIA_FMT_TIFF)
            print("Transfer 成功: %s" % img)
        except pythoncom.com_error as e:
            print("Transfer com_error HRESULT=%s" % hex(e.hresult & 0xFFFFFFFF))
            for i, a in enumerate(e.args):
                print("  arg[%d] = %r" % (i, a))
        except Exception as e:
            print("Transfer 失败: %s: %s" % (type(e).__name__, e))

        print("--- 尝试 WIA 单页扫描（项目通道）---")
        from app.scanner_wia import wia_scan_images
        try:
            imgs = wia_scan_images("DR-G2090", mode="feeder", dpi=300,
                                   color="gray", max_pages=1)
            print("WIA 扫描结果: %d 页" % len(imgs))
        except Exception as e:
            print("WIA 扫描失败: %s: %s" % (type(e).__name__, e))
            traceback.print_exc(limit=2)
    finally:
        pythoncom.CoUninitialize()


if __name__ == "__main__":
    main()
