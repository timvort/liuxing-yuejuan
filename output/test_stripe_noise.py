# -*- coding: utf-8 -*-
"""竖条纹噪声卡测试（v1.15.0，任务单验收 3）。

背景：130711 批实测——GUI 当场识别（扫描内存原图，条纹噪声原样保留）
与存档 jpg（JPEG 压缩轻度平滑）结果系统性不一致，田一言 000642037 被
读成 662 类错号。v1.15.0 在识别入口加轻度高斯降噪（5×5/σ0.8，
DENOISE_KSIZE/DENOISE_SIGMA 常量）。

断言：同一张合成卡，叠加轻微竖条纹前后考号与选择题读数完全一致
（识别不受条纹影响）；并对照关掉降噪时的表现。

用法：python output/test_stripe_noise.py
"""
import os
import sys

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app import omr                                        # noqa: E402
from app.selftest import build_synthetic_template          # noqa: E402

NO = "0060040112"
CHOICES = {i + 1: "ABCD"[(i * 7 + 3) % 4] for i in range(50)}


def stripes(img, period=37, amp=10):
    """竖向滚轴条纹（130711 批同款形态）。"""
    f = img.astype(np.float32)
    col = 1.0 - amp / 255.0 * (0.5 + 0.5 * np.sin(
        np.arange(img.shape[1]) * 2 * np.pi / period))
    return np.clip(f * col[None, :, None], 0, 255).astype(np.uint8)


def expect(cond, msg):
    if not cond:
        raise AssertionError(msg)
    print("  ✓", msg)


def dither_mark(img, cx, cy, r, seed):
    """铅笔纹理淡涂：内部像素灰度随机抖动（均值~190，σ45），
    sub-threshold 像素占比 ~25%——对乘性条纹敏感（真实淡涂形态）。"""
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:img.shape[0], 0:img.shape[1]]
    m = (xx - cx) ** 2 + (yy - cy) ** 2 <= (r * 0.85) ** 2
    vals = np.clip(rng.normal(190, 45, img.shape[:2]), 0, 255)
    img[m] = vals[m][:, None]


def main():
    t = build_synthetic_template()
    t["auto_align"] = False
    card = omr.make_synthetic_card(student_no=NO, choices=CHOICES,
                                   sub_scores={})
    # 50 题全部改抖动纹理淡涂（仿真"横着抹一道"的铅笔淡涂）
    ox, oy, dx, dy, r = 300, 400, 90, 45, 15
    for i in range(50):
        j = "ABCD".index(CHOICES[i + 1])
        dither_mark(card, ox + j * dx, oy + i * dy, r, seed=1000 + i)
    H, W = card.shape[:2]
    from app import template as tmpl_mod
    tmpl_mod.normalize_pixel_grids(t, W, H)

    print("-- 抖动淡涂卡：加条纹前后读数（入口降噪开启）--")
    res_clean = omr.recognize_card(card, t)
    res_striped = omr.recognize_card(stripes(card), t)
    n_ok = sum(1 for q, a in CHOICES.items() if res_striped["choices"].get(q) == a)
    expect(res_clean["student_no"] == NO == res_striped["student_no"],
           f"考号稳定（{res_clean['student_no']} / {res_striped['student_no']}）")
    expect(n_ok == 50, f"加条纹 50 题读数一致（{n_ok}/50，"
                       f"差异题 {sorted(q for q, a in CHOICES.items() if res_striped['choices'].get(q) != a)}）")

    print("-- 对照：关掉降噪 + 条纹（信息项）--")
    omr.DENOISE_SIGMA = 0.0
    res_nod = omr.recognize_card(stripes(card), t)
    omr.DENOISE_SIGMA = 0.8
    n_bad = sum(1 for q, a in CHOICES.items() if res_nod["choices"].get(q) != a)
    print(f"     无降噪 + 条纹：读对 {50 - n_bad}/50（合成纯色涂点对乘性条纹"
          f"天然较稳；真实失败=淡印+纹理+配准交互，已在 130711 真实存档"
          f"实验中复现：振幅 10 条纹使 000642037 → '77733'，降噪+列向平滑后"
          f" 26/26 收敛，见交接文档）")

    print("-- 强条纹（振幅 24）下仍稳定 --")
    res_heavy = omr.recognize_card(stripes(card, amp=24), t)
    n_ok_h = sum(1 for q, a in CHOICES.items() if res_heavy["choices"].get(q) == a)
    expect(res_heavy["student_no"] == NO, "考号稳定")
    expect(n_ok_h >= 48, f"强条纹下选择稳定（{n_ok_h}/50）")

    print("✅ 条纹噪声测试全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
