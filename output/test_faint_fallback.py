# -*- coding: utf-8 -*-
"""低置信度兜底判定测试（v1.14.0，任务单 任务单_v1.14.0.md）。

用户场景：学生"横着抹一道"涂卡，大量真实涂点低于判定线被丢弃。
需求：判空的题在护栏（下限+相对差+倍数）内"谁黑选谁"，救出的题标
low_confidence 并提醒人工核对；真空题必须仍然为空。

四行卡：①明显淡涂单选（小墨芯，比例≈0.15 → 救+标记）②真空行（不救）
③两列都淡且接近（0.098/0.08 → 双拦，不救）④正常深涂（走原逻辑不标记）。

用法：python output/test_faint_fallback.py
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
# selftest 合成卡选择题几何：origin(300,400) step(90,45) r=15（inner=0.85r≈12.75）
OX, OY, DX, DY, R = 300, 400, 90, 45, 15
OPTS = "ABCD"


def expect(cond, msg):
    if not cond:
        raise AssertionError(msg)
    print("  ✓", msg)


def core_ratio(rc):
    """半径 rc 的圆芯在 inner(0.85R) 采样圈内的面积占比。"""
    return min(1.0, (rc / (R * 0.85)) ** 2)


def draw_card(rows):
    """rows: {题号: [(选项索引, 芯半径), ...]}，芯半径 None=实心深涂。"""
    img = np.full((3400, 2100, 3), 255, dtype=np.uint8)
    cv2.rectangle(img, (0, 0), (2099, 3399), (0, 0, 0), 3)
    for i in range(50):   # 画全部气泡轮廓（印刷）
        for j in range(4):
            cv2.circle(img, (OX + j * DX, OY + i * DY), R, (80, 80, 80), 2)
    for q, fills in rows.items():
        y = OY + (q - 1) * DY
        for j, rc in fills:
            cx = OX + j * DX
            if rc is None:
                cv2.circle(img, (cx, y), R - 3, (30, 30, 30), -1)
            else:
                cv2.circle(img, (cx, y), int(rc), (120, 120, 120), -1)
    # 考号（保证考号读出，避免干扰 flags）
    ox2, oy2, dx2, dy2, r2 = 1400, 400, 45, 45, 15
    for col, digit in enumerate(NO.zfill(10)):
        cv2.circle(img, (ox2 + col * dx2, oy2 + int(digit) * dy2), r2 - 3,
                   (30, 30, 30), -1)
        cv2.circle(img, (ox2 + col * dx2, oy2 + int(digit) * dy2), r2,
                   (80, 80, 80), 2)
    return img


def main():
    t = build_synthetic_template()
    t["auto_align"] = False
    # 兜底判定的适用路径 = 常数门坎（adaptive_thresholds=False，块校准失败
    # 时的回退通道）。自适应路径下 v1.10.0 的放宽主导分支会把空簇淡涂
    # 直接读成正常答案（无 ? 号），与本测试场景不冲突。
    t["grids"]["choices"]["adaptive_thresholds"] = False

    # 任务书四场景的精确比例矩阵（行=题，列=ABCD）：
    #   Q1 明显淡涂单选 C（best≈0.15 → 兜底救+标记）
    #   Q2 真空（全 <0.02 → 必须仍为空）
    #   Q3 两列都淡且接近（0.08/0.07 → 相对差拦下，不救）
    #   Q4 正常深涂 D（0.90 → 原逻辑，不进 low_confidence）
    SCRIPT = {0: [0.02, 0.02, 0.15, 0.02],
              1: [0.005, 0.005, 0.005, 0.005],
              2: [0.08, 0.07, 0.02, 0.02],
              3: [0.02, 0.02, 0.02, 0.90]}

    import numpy as np
    card = np.full((3400, 2100, 3), 255, dtype=np.uint8)
    H, W = card.shape[:2]
    from app import template as tmpl_mod
    tmpl_mod.normalize_pixel_grids(t, W, H)
    g = t["grids"]["choices"]
    oy, dy = g["origin_y"], g["step_y"]
    ox, dx = g["origin_x"], g["step_x"]
    lookup = {}
    for row, vals in SCRIPT.items():
        for col, v in enumerate(vals):
            lookup[(round((ox + col * dx) * W), round((oy + row * dy) * H))] = v
    real_ratio = omr._bubble_ratio

    def stub(gray, cx, cy, r, inner=0.85, cap=170.0):
        return lookup.get((int(round(cx)), int(round(cy))), 0.0)

    omr._bubble_ratio = stub
    try:
        print("-- 1) 开关开（默认）：Q1 救出并标记，Q2/Q3 不救，Q4 走原逻辑 --")
        # 用全白图即可：比例全部来自桩
        res = omr.recognize_card(card, t)
        expect(res["choices"].get(1) == "C",
               f"Q1 兜底读出 C（实际 {res['choices'].get(1)}）")
        expect(1 in (res.get("low_confidence") or []), "Q1 在 low_confidence")
        expect(not res["choices"].get(2), "Q2 真空仍为空（不凭空造答案）")
        expect(2 not in (res.get("low_confidence") or []), "Q2 不在 low_confidence")
        expect(not res["choices"].get(3), f"Q3 双淡不救（实际 {res['choices'].get(3)}）")
        expect(3 not in (res.get("low_confidence") or []), "Q3 不在 low_confidence")
        expect(res["choices"].get(4) == "D", "Q4 深涂正常读出")
        expect(4 not in (res.get("low_confidence") or []), "Q4 不进 low_confidence")
        expect(any("低置信度" in f and "1" in f for f in res["flags"]),
               f"flags 提醒（{[f for f in res['flags'] if '低置信' in f]}）")

        print("-- 2) 答题明细 ? 号（gui._answer_summary）--")
        from app.gui import MainApp
        fake = type("S", (), {"roster": None,
                              "_matrix_qnos": lambda self: list(range(1, 11)),
                              "_answer_matrix": MainApp._answer_matrix})()
        summary = MainApp._answer_summary(
            fake,
            {"choices": res["choices"], "choice_ambiguous": res["choice_ambiguous"],
             "low_confidence": res["low_confidence"]})
        # 矩阵格式（v1.15.0）：槽位即题号，Q1=C?、Q4=D、其余留白 ·
        expect(summary == "C? · · D · · · · · ·", f"明细矩阵（{summary}）")

        print("-- 3) 开关关：与 v1.13.0 行为一致（Q1 也不读）--")
        res_off = omr.recognize_card(card, t, faint_fallback=False)
        expect(not res_off["choices"].get(1), "Q1 回到判空")
        expect(not (res_off.get("low_confidence") or []), "无 low_confidence")
        expect(not any("低置信度" in f for f in res_off["flags"]), "无提醒 flags")

        print("-- 4) 分段过滤在兜底之后（低置信题出分段即剔除）--")
        res_seg = omr.recognize_card(card, t, segments=[(1, 10)])
        expect(res_seg["choices"].get(1) == "C"
               and 1 in (res_seg.get("low_confidence") or []),
               "分段内兜底题保留")
    finally:
        omr._bubble_ratio = real_ratio

    print("✅ 低置信度兜底测试全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main()
)
