# -*- coding: utf-8 -*-
"""红色套印卡（drop-out color）测试（v1.11.0）。

答题卡为红色印刷（部分文字黑色），学生黑笔涂写。经典 OMR 做法：
扫彩色 → 取 R 通道，红墨 ≈ 纸面亮度自动消失，黑迹原样保留。
本测试验证三件事：
  1. dropout_red 转换：红印像素在 R 通道恢复到纸面亮度（≥210）；
  2. 端到端：同一张"红底+淡黑涂点"合成卡，灰度路径（旧）漏读淡涂点，
     dropout 路径（新）读对；
  3. 真实彩色存档卡（scans/模板扫描_test.png）：去红后暗像素大幅减少
     （红印消失），黑迹保留。
另验证：灰度图输入 dropout_red 原样返回（旧档案零影响）。

用法：python output/test_dropout_red.py
"""
import os
import sys

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app import omr, image_prep                          # noqa: E402
from app.selftest import build_synthetic_template        # noqa: E402


def expect(cond, msg):
    if not cond:
        raise AssertionError(msg)
    print("  ✓", msg)


def make_red_card(student_no="0060040112", faint=1.0):
    """合成"红色套印"答题卡：红印气泡/文字 + 黑笔涂点（可调淡）。
    红色按真实扫描实测（亮度 ~197、R-B≈47）仿真。"""
    img = omr.make_synthetic_card(student_no=student_no,
                                  choices={i + 1: "ABCD"[(i * 7 + 3) % 4]
                                           for i in range(50)},
                                  sub_scores={"主观1": 13, "主观2": 8})
    # 全部印刷元素改红（BGR，实测扫描红印的等效色：亮度≈184，
    # 正是当年灰度图 170 封顶线要挡的值）
    red = np.array([164, 164, 230], dtype=np.uint8)
    is_print = (img.max(axis=2) < 250)
    img[is_print] = red
    # 涂点改黑笔并可选变淡（faint<1：模拟轻涂）
    marks = np.zeros(img.shape[:2], bool)
    ox, oy, dx, dy, r = 300, 400, 90, 45, 12
    for i in range(50):
        cv2.circle(marks, (ox + ("ABCD".index("ABCD"[(i * 7 + 3) % 4])) * dx,
                           oy + i * dy), r, True, thickness=-1)
    ox2, oy2, dx2, dy2, r2 = 1400, 400, 45, 45, 12
    for col, digit in enumerate(student_no.zfill(10)):
        cv2.circle(marks, (ox2 + col * dx2, oy2 + int(digit) * dy2), r2,
                   True, thickness=-1)
    mark_val = np.clip(255 - 235 * faint, 0, 255)
    img[marks] = (mark_val, mark_val, mark_val)
    return img


def main():
    print("-- 1) dropout_red 转换 --")
    card = make_red_card()
    # 灰度路径：红印在亮度图里 ~197（>170 旧封顶，但靠近噪声带）
    luma = omr.to_gray(card)
    drop = image_prep.dropout_red(card)
    drop_luma = omr.to_gray(drop)
    # 红印像素判定（BGR: R-B>40，与 dropout_red 内部判定一致）
    reddish = (card[:, :, 2].astype(int) - card[:, :, 0].astype(int)) > 40
    expect(reddish.mean() > 0.01, f"合成卡含红印像素 {reddish.mean()*100:.1f}%")
    expect(np.median(drop_luma[reddish]) >= 210,
           f"红印在退色图中恢复纸面亮度（中位 {np.median(drop_luma[reddish]):.0f} ≥210）")
    expect(150 < np.median(luma[reddish]) < 210,
           f"亮度图中红印处在噪声带（中位 {np.median(luma[reddish]):.0f}）")
    # 灰度输入原样返回
    gray_img = omr.to_gray(card)
    expect(image_prep.dropout_red(gray_img) is gray_img,
           "灰度输入 dropout_red 原样返回（旧档案零影响）")

    print("-- 2) 端到端：深淡混排（25 深涂 + 25 淡涂，红底卡日常）--")
    # 淡印救援只在整块全零时触发；深淡混排时块门坎被深涂垫高，
    # 灰度路径的淡涂半永远丢失——这是 dropout 的主战场。
    faint_card = make_red_card(faint=1.0)
    marks = np.zeros(faint_card.shape[:2], bool)
    ox, oy, dx, dy, r = 300, 400, 90, 45, 12
    truths = {}
    for i in range(50):
        ans = "ABCD"[(i * 7 + 3) % 4]
        truths[i + 1] = ans
        cv2.circle(marks, (ox + "ABCD".index(ans) * dx, oy + i * dy), r,
                   True, thickness=-1)
    faint_card[marks] = (184, 184, 184)   # 先统一淡涂
    # 前 25 题改深涂(30)，后 25 题保持淡涂(184)
    for i in range(50):
        m = np.zeros(faint_card.shape[:2], bool)
        cv2.circle(m, (ox + "ABCD".index(truths[i + 1]) * dx, oy + i * dy), r,
                   True, thickness=-1)
        if i < 25:
            faint_card[m] = (30, 30, 30)
    t = build_synthetic_template()
    t["auto_align"] = False
    H, W = faint_card.shape[:2]
    from app import template as tmpl_mod
    tmpl_mod.normalize_pixel_grids(t, W, H)
    res_gray = omr.recognize_card(faint_card, t)                       # 旧路径
    res_drop = omr.recognize_card(image_prep.dropout_red(faint_card), t,
                                  dropout=True)                        # 新路径
    ch_old = sum(1 for q, a in truths.items()
                 if res_gray["choices"].get(q) == a)
    ch_new = sum(1 for q, a in truths.items()
                 if res_drop["choices"].get(q) == a)
    faint_old = sum(1 for q in range(26, 51)
                    if res_gray["choices"].get(q) == truths[q])
    faint_new = sum(1 for q in range(26, 51)
                    if res_drop["choices"].get(q) == truths[q])
    print(f"     灰度路径: 选择{ch_old}/50（淡涂半 {faint_old}/25）")
    print(f"     退色路径: 选择{ch_new}/50（淡涂半 {faint_new}/25）")
    expect(ch_new == 50, "退色路径 50/50 全读出（含淡涂半 25/25）")
    expect(faint_old <= 20,
           f"灰度路径淡涂半确实丢失（{faint_old}/25，混排下救援不触发）")
    expect(res_drop["student_no"] == "0060040112", "退色路径考号全对")

    print("-- 3) 真实彩色存档卡（scans/模板扫描_test.png）--")
    f = os.path.join(ROOT, "scans", "模板扫描_test.png")
    if os.path.exists(f) and image_prep.looks_color(omr.load_image(f)):
        real = omr.load_image(f)
        h, w = real.shape[:2]
        area = real[int(h * 0.18):int(h * 0.32), int(w * 0.05):int(w * 0.62)]
        rd = image_prep.dropout_red(area)
        la = omr.to_gray(area)
        ld = omr.to_gray(rd)
        dark_before = np.mean(la < 170) * 100
        dark_after = np.mean(ld < 170) * 100
        print(f"     选择题区 <170 暗像素：亮度图 {dark_before:.1f}% → 退色图 {dark_after:.1f}%")
        expect(dark_after < dark_before * 0.6, "红印在退色图中大幅消失")
        # 黑色手写笔迹保留：暗像素不能全消失
        expect(dark_after > 0.2, "黑色笔迹仍保留")
    else:
        print("     （无彩色存档，跳过）")

    print("✅ 红卡退色测试全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
