# -*- coding: utf-8 -*-
"""twain_bridge.exe --dib2jpg 离线验证（无需扫描仪）。

2026-10-14 晚：桥接的 8 位/1 位 DIB 转换把像素区当调色板读（基址错），
导致当晚 4 批 27 页扫描图颜色全乱（发灰/发红/反相）。本测试构造各种
DIB（不同位深/调色板/方向/biClrUsed）走真实转换，断言输出像素正确。

用法：python output/test_bridge_dib.py
"""
import os
import struct
import subprocess
import sys
import tempfile

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXE = os.path.join(ROOT, "tools", "twain_bridge.exe")
W, H = 40, 30


def bmp_file_header(info_size, palette_bytes, pixel_bytes):
    off = 14 + info_size + palette_bytes
    total = off + pixel_bytes
    return struct.pack("<2sIHHI", b"BM", total, 0, 0, off)


def make_dib(path, bit_count, pixels_rows, palette=None, clr_used=0,
             top_down=False, xppm=0, yppm=0):
    """pixels_rows: list（自上而下）of list of int（8/1 位）或 (B,G,R)（24 位）。"""
    h_sign = -H if top_down else H
    info = struct.pack("<IiiHHIIiiII", 40, W, h_sign, 1, bit_count,
                       0, 0, xppm, yppm, clr_used, 0)
    stride = ((W * bit_count + 31) // 32) * 4
    # bottom-up（正高）DIB 按惯例从最后一行往上存；top-down 按原序
    store = pixels_rows if top_down else list(reversed(pixels_rows))
    if bit_count == 8:
        pal = palette if palette is not None else \
            bytes(b for i in range(256) for b in (i, i, i, 0))
        raw = bytearray()
        for r in store:
            raw += bytes(r) + b"\0" * (stride - W)
        pixels = bytes(raw)
    elif bit_count == 1:
        pal = palette if palette is not None else \
            bytes(b for i in range(2) for b in ((0, 0, 0, 0) if i == 0 else (255, 255, 255, 0)))
        raw = bytearray()
        for r in store:
            rowbytes = bytearray(stride)
            for x, v in enumerate(r):
                if v:
                    rowbytes[x >> 3] |= 0x80 >> (x & 7)
            raw += rowbytes
        pixels = bytes(raw)
    else:  # 24
        raw = bytearray()
        for r in store:
            row = bytearray()
            for bgr in r:
                row += bytes(bgr)
            row += b"\0" * (stride - W * 3)
            raw += row
        pixels = bytes(raw)
        pal = b""
    body = info + pal + pixels
    with open(path, "wb") as f:
        f.write(bmp_file_header(40, len(pal), len(pixels)))
        f.write(body)


def convert(dib_path, jpg_path):
    r = subprocess.run([EXE, "--dib2jpg", dib_path, jpg_path],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise AssertionError(f"--dib2jpg 失败 rc={r.returncode}: {r.stderr[:200]}")


def load(jpg_path):
    return cv2.imdecode(np.fromfile(jpg_path, dtype=np.uint8), cv2.IMREAD_COLOR)


def expect(cond, msg):
    if not cond:
        raise AssertionError(msg)
    print("  ✓", msg)


def main():
    if not os.path.exists(EXE):
        print("未找到", EXE)
        return 1
    tmp = tempfile.mkdtemp(prefix="bridge_dib_")
    fails = 0

    # 1) 8 位灰度、标准灰调色板、bottom-up：白底黑方块
    rows = [[245] * W for _ in range(H)]
    for y in range(10, 20):
        for x in range(5, 15):
            rows[y][x] = 30
    make_dib(os.path.join(tmp, "t1.dib"), 8, rows)
    convert(os.path.join(tmp, "t1.dib"), os.path.join(tmp, "t1.jpg"))
    img = load(os.path.join(tmp, "t1.jpg"))
    expect(img.shape[:2] == (H, W), f"8位gray 尺寸 {img.shape[:2]}==(30,40)")
    expect(img.mean() > 180, f"8位gray 整体亮（均值 {img.mean():.0f}）")
    expect(img[15, 10].mean() < 100, f"8位gray 黑方块在 (15,10)（{img[15,10].mean():.0f}）")

    # 2) 8 位「白零」数据 + 忠实调色板（pal[i]=(255-i)：模拟 0=白 驱动约定）
    pal = bytes(b for i in range(256) for b in ((255 - i) % 256,) * 3 + (0,))
    rows = [[10] * W for _ in range(H)]          # 10 → 白
    for y in range(10, 20):
        for x in range(5, 15):
            rows[y][x] = 225                      # 225 → 暗
    make_dib(os.path.join(tmp, "t2.dib"), 8, rows, palette=pal)
    convert(os.path.join(tmp, "t2.dib"), os.path.join(tmp, "t2.jpg"))
    img = load(os.path.join(tmp, "t2.jpg"))
    expect(img.mean() > 180, f"白零调色板 整体亮（均值 {img.mean():.0f}）")
    expect(img[15, 10].mean() < 100, f"白零调色板 方块暗（{img[15,10].mean():.0f}）")

    # 3) 8 位 + biClrUsed=2（调色板只 2 项，像素紧随其后）
    pal2 = bytes(b for i in (60, 200) for b in (i, i, i, 0))
    rows = [[1] * W for _ in range(H)]
    for y in range(12, 18):
        for x in range(8, 14):
            rows[y][x] = 0
    make_dib(os.path.join(tmp, "t3.dib"), 8, rows, palette=pal2, clr_used=2)
    convert(os.path.join(tmp, "t3.dib"), os.path.join(tmp, "t3.jpg"))
    img = load(os.path.join(tmp, "t3.jpg"))
    expect(img.mean() > 170, f"biClrUsed=2 整体是 200 灰（均值 {img.mean():.0f}）")
    expect(img[15, 10].mean() < 100, f"biClrUsed=2 方块是 60 灰（{img[15,10].mean():.0f}）")

    # 4) 1 位黑白、palette 黑@0 白@1、bottom-up：纸面=1
    rows = [[1] * W for _ in range(H)]
    for y in range(5, 9):
        for x in range(20, 30):
            rows[y][x] = 0
    make_dib(os.path.join(tmp, "t4.dib"), 1, rows)
    convert(os.path.join(tmp, "t4.dib"), os.path.join(tmp, "t4.jpg"))
    img = load(os.path.join(tmp, "t4.jpg"))
    expect(img.mean() > 180, f"1位 整体白（均值 {img.mean():.0f}）")
    expect(img[7, 25].mean() < 100, f"1位 黑块在 (7,25)（{img[7,25].mean():.0f}）")

    # 5) 24 位 BGR：蓝底
    rows = [[(200, 100, 50)] * W for _ in range(H)]   # (B,G,R)
    make_dib(os.path.join(tmp, "t5.dib"), 24, rows)
    convert(os.path.join(tmp, "t5.dib"), os.path.join(tmp, "t5.jpg"))
    img = load(os.path.join(tmp, "t5.jpg"))
    b, g, r = img[H // 2, W // 2].astype(int)
    expect(b > g > r and b > 150, f"24位 BGR 通道序正确（B={b} G={g} R={r}）")

    # 6) 8 位 top-down（负高）：标记行仍应在顶部
    rows = [[245] * W for _ in range(H)]
    for x in range(0, W):
        rows[2][x] = 20                                  # 顶部第 2 行一条黑线
    make_dib(os.path.join(tmp, "t6.dib"), 8, rows, top_down=True)
    convert(os.path.join(tmp, "t6.dib"), os.path.join(tmp, "t6.jpg"))
    img = load(os.path.join(tmp, "t6.jpg"))
    expect(img[2, 20].mean() < 100, f"top-down 方向保持：顶行黑线在 y=2（{img[2,20].mean():.0f}）")
    expect(img[H - 3, 20].mean() > 180, f"top-down 底部不受影响（{img[H-3,20].mean():.0f}）")

    # 7) 横纵 DPI 不一致（横300/纵200，即 DR-G2090 忽略乱值分辨率后的实测行为）：
    #    必须重采样为正方形像素——30 行 × 300/200 = 45 行，否则卡被压扁
    rows = [[245] * W for _ in range(H)]
    make_dib(os.path.join(tmp, "t7.dib"), 8, rows,
             xppm=11811, yppm=7874)          # 300dpi / 200dpi
    convert(os.path.join(tmp, "t7.dib"), os.path.join(tmp, "t7.jpg"))
    img = load(os.path.join(tmp, "t7.jpg"))
    expect(img.shape[1] == W and abs(img.shape[0] - 45) <= 1,
           f"非正方形像素已归一 (h,w)={img.shape[:2]}≈(45,40)（原 30×40）")
    from PIL import Image
    dpi = Image.open(os.path.join(tmp, "t7.jpg")).info.get("dpi")
    expect(dpi and abs(dpi[0] - 300) < 2 and abs(dpi[1] - 300) < 2,
           f"JPEG DPI 元数据 = 稠密轴 300dpi（实际 {dpi}）")

    # 8) 横纵一致（300×300）：尺寸不动，只写 DPI 元数据
    make_dib(os.path.join(tmp, "t8.dib"), 8, rows, xppm=11811, yppm=11811)
    convert(os.path.join(tmp, "t8.dib"), os.path.join(tmp, "t8.jpg"))
    img = load(os.path.join(tmp, "t8.jpg"))
    expect(img.shape[:2] == (H, W),
           f"正方形像素尺寸不动 {img.shape[:2]}==(30,40)")
    dpi = Image.open(os.path.join(tmp, "t8.jpg")).info.get("dpi")
    expect(dpi and abs(dpi[0] - 300) < 2 and abs(dpi[1] - 300) < 2,
           f"DPI 元数据 300dpi（实际 {dpi}）")

    # 9) 反向：纵 300 / 横 200（平板/其他驱动可能反过来）→ 宽度放大
    make_dib(os.path.join(tmp, "t9.dib"), 8, rows, xppm=7874, yppm=11811)
    convert(os.path.join(tmp, "t9.dib"), os.path.join(tmp, "t9.jpg"))
    img = load(os.path.join(tmp, "t9.jpg"))
    expect(img.shape[0] == H and abs(img.shape[1] - 60) <= 1,
           f"反向非正方形也归一 (h,w)={img.shape[:2]}≈(30,60)（原 30×40）")

    print("\n全部通过" if fails == 0 else f"\n{fails} 项失败")
    return 0 if fails == 0 else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as e:
        print("✗", e)
        sys.exit(1)
