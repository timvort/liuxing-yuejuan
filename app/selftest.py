# -*- coding: utf-8 -*-
"""
selftest.py — 无扫描仪自检：合成答题卡 -> 识别 -> 校验
运行：venv\\Scripts\\python.exe -m app.selftest
"""
import os
import sys
import json

import numpy as np

from app import omr
from app import template as tmpl
from app import grading

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "output", "selftest")


def build_synthetic_template():
    """按 make_synthetic_card 的已知布局构造模板。"""
    # 选择题：origin(300,400) step(90,45) r=15, 50行x4列
    t = tmpl.new_template("自检卡")
    t["grids"]["choices"] = {
        "origin_x": 300, "origin_y": 400, "step_x": 90, "step_y": 45,
        "radius": 15, "rows": 50, "cols": 4,
        "options": ["A", "B", "C", "D"], "fill_threshold": 0.45,
        "_pixel_mode": True,
    }
    # 考号：origin(1400,400) step(45,45) r=15, 10列x10行（值0-9沿行）
    t["grids"]["student_no"] = {
        "origin_x": 1400, "origin_y": 400, "step_x": 45, "step_y": 45,
        "radius": 15, "rows": 10, "cols": 10,
        "value_labels": ["0", "1", "2", "3", "4", "5", "6", "7", "8", "9"],
        "_pixel_mode": True,
    }
    # 主观题：主观1 origin(300, 2850) 主观2 origin(430, 2850)（合成卡里两个块间隔 130）
    t["sub_score_grids"]["主观1"] = {
        "origin_x": 300, "origin_y": 2850, "step_x": 45, "step_y": 45,
        "radius": 15, "rows": 10, "cols": 2,
        "value_labels": ["0", "1", "2", "3", "4", "5", "6", "7", "8", "9"],
        "_pixel_mode": True,
    }
    t["sub_score_grids"]["主观2"] = {
        "origin_x": 430, "origin_y": 2850, "step_x": 45, "step_y": 45,
        "radius": 15, "rows": 10, "cols": 2,
        "value_labels": ["0", "1", "2", "3", "4", "5", "6", "7", "8", "9"],
        "_pixel_mode": True,
    }
    t["score_scheme"] = {
        "objective_per_question": 1.0,
        "objective_points": {},
        "subjective_max": {"主观1": 20, "主观2": 20},
        "full_score": 50 + 20 + 20,
    }
    return t


def main():
    os.makedirs(OUT, exist_ok=True)
    # 1. 合成答题卡（随机答案）
    rng = np.random.default_rng(42)
    choices = {i + 1: rng.choice(["A", "B", "C", "D"]) for i in range(50)}
    student_no = "0060040112"
    sub = {"主观1": 13, "主观2": 8}
    img = omr.make_synthetic_card(student_no=student_no, choices=choices, sub_scores=sub)
    omr.save_image(os.path.join(OUT, "synthetic.png"), img)

    gray = omr.to_gray(img)
    H, W = gray.shape
    print(f"合成卡尺寸 {W}x{H}")

    # 2. 自动检测网格
    grids = tmpl.auto_detect_grids(gray)
    print(f"自动检测到 {len(grids)} 个网格：")
    for gi, g in enumerate(grids):
        print(f"  G{gi}: rows={g['rows']} cols={g['cols']} origin={g['origin']} "
              f"step={g['step']} r={g['radius']:.1f}")

    # 3. 手动模板识别
    t = build_synthetic_template()
    t["auto_align"] = False   # 合成卡本身是正的，关闭纠偏以验证纯 OMR 逻辑
    tmpl.normalize_pixel_grids(t, W, H)

    # 对齐函数冒烟测试（真实扫描会走这里）
    aligned, found = omr.align_card(img)
    print(f"align_card: found={found}, 尺寸 {aligned.shape[1]}x{aligned.shape[0]}")
    assert found, "对齐失败"

    res = omr.recognize_card(img, t, debug_dir=OUT, page_name="synthetic")

    # 4. 校验
    print(f"\n考号识别: {res['student_no']}（期望 {student_no}）")
    assert res["student_no"] == student_no, "考号识别错误"

    n_wrong = 0
    for q, ans in choices.items():
        got = res["choices"].get(q)
        if got != ans:
            n_wrong += 1
            print(f"  第{q}题: 期望{ans} 识别{got}")
    print(f"选择题: {50 - n_wrong}/50 正确")
    assert n_wrong == 0, "选择题识别有误"

    for sid, v in sub.items():
        got = res["sub_scores"].get(sid)
        print(f"{sid}: 识别 {got}（期望 {v}）")
        assert got == v, f"{sid} 识别错误"

    # 5. 算分测试
    answer_key = {q: a for q, a in choices.items()}
    obj, detail = grading.objective_score(res["choices"], answer_key, t)
    print(f"\n客观分={obj}（期望 50）")
    assert obj == 50.0

    # 5.5 分值划定：解析 + 按题段计分
    pts, err = grading.parse_score_map("1-40:1, 41-45:2")
    assert err is None and pts[1] == 1.0 and pts[45] == 2.0 and len(pts) == 45, \
        f"分值解析错误: {pts}, {err}"
    pts2, err2 = grading.parse_score_map("5=2；12: 1.5")
    assert err2 is None and pts2[5] == 2.0 and pts2[12] == 1.5, "分值解析(单题)错误"
    bad, berr = grading.parse_score_map("1-:2")
    assert bad is None and berr, "非法分值文本未被拦截"
    # 造两处错答：第1题(自定义1分)改错、第41题(自定义2分)改错 → 55-1-2=52
    wrong = dict(res["choices"])
    wrong[1] = "A" if choices[1] != "A" else "B"
    wrong[41] = "A" if choices[41] != "A" else "B"
    obj2, _ = grading.objective_score(wrong, answer_key, t, score_map=pts)
    print(f"分值划定：1-40/41-45 按1/2分，错2题（1道1分+1道2分）→ 客观分={obj2}（期望 52）")
    assert obj2 == 52.0, f"分值划定计分错误: {obj2}"
    st_one = grading.compute_student(res, t, answer_key, score_map=pts)
    print(f"compute_student 贯穿：客观分={st_one['客观分']}（期望 55 = 40+10）")
    assert st_one["客观分"] == 55.0, "score_map 未贯穿 compute_student"

    # 5.6 主观满分覆盖：解析 + 封顶贯穿
    sm, smerr = grading.parse_sub_max_map("主观1:10, 主观2：20")
    assert smerr is None and sm == {"主观1": 10.0, "主观2": 20.0}, \
        f"满分解析错误: {sm}, {smerr}"
    bad, berr = grading.parse_sub_max_map("主观1;")
    assert bad is None and berr, "非法满分文本未被拦截"
    st_cap = grading.compute_student(res, t, answer_key, score_map=pts,
                                     sub_max_map=sm)
    print(f"主观满分覆盖：主观1 {st_cap['主观明细']['主观1']}（13→10 封顶）、"
          f"主观2 {st_cap['主观明细']['主观2']}（8 不变），主观分={st_cap['主观分']}（期望 18）")
    assert st_cap["主观明细"]["主观1"] == 10.0 and st_cap["主观明细"]["主观2"] == 8.0
    assert st_cap["主观分"] == 18.0, "sub_max_map 未贯穿 compute_student"

    # 6. 纠偏测试（参考开源 OMR 方案：透视矫正 + 旋转矫正兜底）
    print("\n--- 纠偏测试（歪斜卡片）---")
    import cv2
    H0, W0 = gray.shape
    def _rotate(img_in, deg):
        M = cv2.getRotationMatrix2D((W0 / 2, H0 / 2), deg, 1.0)
        return cv2.warpAffine(img_in, M, (W0, H0), flags=cv2.INTER_LINEAR,
                              borderValue=(255, 255, 255))

    tilt = 1.0
    skew = _rotate(img, tilt)
    src_pts = np.float32([[0, 0], [W0, 0], [W0, H0], [0, H0]])
    dst_pts = np.float32([[8, 10], [W0 - 12, 6], [W0 - 4, H0 - 8], [5, H0 - 4]])
    Mpersp = cv2.getPerspectiveTransform(src_pts, dst_pts)
    skew = cv2.warpPerspective(skew, Mpersp, (W0, H0), flags=cv2.INTER_LINEAR,
                               borderValue=(255, 255, 255))
    omr.save_image(os.path.join(OUT, "skewed.png"), skew)

    # 6a. 旋转+透视变形 → 主链路（透视矫正）
    t_align = build_synthetic_template()
    t_align["auto_align"] = True
    tmpl.normalize_pixel_grids(t_align, W0, H0)
    res_align = omr.recognize_card(skew, t_align, debug_dir=OUT, page_name="skewed")
    assert res_align["student_no"] == student_no, "纠偏后考号识别错误"
    n_wrong2 = sum(1 for q, a in choices.items()
                   if res_align["choices"].get(q) != a)
    print(f"旋转{tilt}°+透视变形 → 透视矫正：考号={res_align['student_no']} "
          f"选择 {50 - n_wrong2}/50")
    assert n_wrong2 == 0, "纠偏后选择题识别有误"

    # 6b. 大角度旋转（5°，外框会被旋出图截断）→ 旋转矫正兜底链路
    tilt5 = 5.0
    skew5 = _rotate(img, tilt5)
    omr.save_image(os.path.join(OUT, "skewed5.png"), skew5)
    rot_only, rot_angle = omr.deskew_rotate(skew5)
    print(f"deskew_rotate 估角={rot_angle:.2f}°（输入倾斜 {tilt5}°）")
    assert 1.0 <= abs(rot_angle) <= 12.0, "未检测到应有的倾斜"
    _, ang2 = omr.deskew_rotate(rot_only)
    assert abs(ang2) < 1.0, "旋转矫正方向/角度错误（未回正）"
    t_rot = build_synthetic_template()
    t_rot["auto_align"] = True
    tmpl.normalize_pixel_grids(t_rot, W0, H0)
    res_rot = omr.recognize_card(rot_only, t_rot, debug_dir=OUT, page_name="deskewed")
    assert res_rot["student_no"] == student_no, "旋转矫正后考号识别错误"
    n_wrong3 = sum(1 for q, a in choices.items()
                   if res_rot["choices"].get(q) != a)
    print(f"旋转矫正兜底：考号={res_rot['student_no']} 选择 {50 - n_wrong3}/50")
    assert n_wrong3 == 0, "旋转矫正后选择题识别有误"

    # 6c. 整页纵向漂移半行（2026-11-10）：真机进纸/印刷纵向漂移会让考号
    #     每位墨压在两行分界上（page_086 真 000642020 读成 000643130——
    #     前缀恰好读对、尾段每位 +1 而不触发纠正）。这里把合成卡整体下移
    #     0.5 行、关掉外框对齐（否则对齐会把平移抵消掉），注入前缀后必须
    #     仍读对：靠「尾段成片骑线 → ±行搜索 + 前缀消歧」兜住。
    print("\n--- 纵向漂移测试（整页下移半行）---")
    t_drift = build_synthetic_template()
    t_drift["auto_align"] = False
    t_drift["student_no_prefix"] = student_no[:5]
    tmpl.normalize_pixel_grids(t_drift, W0, H0)
    g_drift = t_drift["grids"]["student_no"]
    dy_px = 0.5 * g_drift["step_y"] * H0
    Mdrift = np.float32([[1, 0, 0], [0, 1, dy_px]])
    drift = cv2.warpAffine(img, Mdrift, (W0, H0), flags=cv2.INTER_LINEAR,
                           borderValue=(255, 255, 255))
    res_drift = omr.recognize_card(drift, t_drift, read_subjective=False)
    print(f"纵向漂移0.5行 → 考号={res_drift['student_no']}（期望 {student_no}）")
    assert res_drift["student_no"] == student_no, "半行纵向漂移后考号识别错误"

    print("\n✅ 自检通过：OMR 识别、算分与纠偏逻辑正常")


if __name__ == "__main__":
    main()
