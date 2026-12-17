# -*- coding: utf-8 -*-
"""脏污/轻涂退化卡测试集（v1.10.0，任务书任务二.3）。

用 app.selftest 的合成答题卡程序化叠加真实阅卷室常见的退化场景：
  faint   轻涂/淡印（整卡墨迹变浅，模拟铅笔轻涂、印刷淡）
  gray    整页发灰（纸面老化/扫描仪底灰）
  stripes 竖向滚轴条纹（DR-G2090 滚轴脏污实拍形态）
  light   照明不均（右侧亮带/横向渐变）
  jpeg    压缩伪影
  组合（faint+stripes、faint+gray）
每场景在新判定（块内自校准门坎+照明归一化锚点）与旧判定
（v1.9.1 常数规则，adaptive_thresholds=False + illum_normalize=False
精确仿真）下各识别一遍，输出考号/选择题/主观分正确率对照。

用法：python output/test_dirty_cards.py
"""
import copy
import os
import sys

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app import omr                                       # noqa: E402
from app.selftest import build_synthetic_template        # noqa: E402

OUT = os.path.join(ROOT, "output", "dirty_cards")
STUDENT_NO = "0060040112"
CHOICES = {i + 1: "ABCD"[(i * 7 + 3) % 4] for i in range(50)}
SUB = {"主观1": 13, "主观2": 8}


# ---------------- 退化算子 ----------------
def deg_faint(img, alpha=0.45):
    """墨迹变浅：向白场压缩对比度（alpha=1 原样，越小越淡）。"""
    f = img.astype(np.float32)
    out = 255.0 - (255.0 - f) * alpha
    return np.clip(out, 0, 255).astype(np.uint8)


def deg_gray(img, gain=0.72, floor=46):
    """整页发灰：纸面从 255 压到 ~floor+(255-floor)*gain。"""
    f = img.astype(np.float32)
    return np.clip(f * gain + floor, 0, 255).astype(np.uint8)


def deg_stripes(img, period=37, amp=26):
    """竖向滚轴条纹：列向正弦明暗（真实 DR-G2090 脏滚轴形态）。"""
    f = img.astype(np.float32)
    w = img.shape[1]
    col = 1.0 - amp / 255.0 * (0.5 + 0.5 * np.sin(np.arange(w) * 2 * np.pi / period))
    return np.clip(f * col[None, :, None], 0, 255).astype(np.uint8)


def deg_light(img, lo=185):
    """照明渐变：左亮右暗（扫描亮带/盖板漏光形态）。"""
    f = img.astype(np.float32)
    h, w = img.shape[:2]
    col = np.linspace(1.0, lo / 255.0, w)
    return np.clip(f * col[None, :, None], 0, 255).astype(np.uint8)


def deg_jpeg(img, q=55):
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, q])
    return cv2.imdecode(buf, cv2.IMREAD_COLOR) if ok else img


DEGS = [
    ("无退化(对照)", lambda x: x),
    ("轻涂alpha0.45", lambda x: deg_faint(x, 0.45)),
    ("轻涂alpha0.30", lambda x: deg_faint(x, 0.30)),
    ("整页发灰", deg_gray),
    ("竖条纹", deg_stripes),
    ("照明渐变", deg_light),
    ("JPEG压缩", lambda x: deg_jpeg(x, 55)),
    ("轻涂+竖条纹", lambda x: deg_stripes(deg_faint(x, 0.45))),
    ("轻涂+发灰", lambda x: deg_gray(deg_faint(x, 0.45))),
]


def set_mode(t, new_style):
    """切换判定模式：new_style=True 用块自校准+归一化锚点；
    False 精确仿真 v1.9.1（常数规则+无归一化）。"""
    t = copy.deepcopy(t)
    if not new_style:
        t["illum_normalize"] = False
    for grp in ("choices",):
        grids = t["grids"].get(grp)
        grids = grids if isinstance(grids, list) else [grids]
        for g in grids:
            g["adaptive_thresholds"] = new_style
    t["grids"]["student_no"]["adaptive_thresholds"] = new_style
    for g in t["sub_score_grids"].values():
        g["adaptive_thresholds"] = new_style
    return t


def main():
    os.makedirs(OUT, exist_ok=True)
    tpl = build_synthetic_template()
    base_card = omr.make_synthetic_card(student_no=STUDENT_NO,
                                        choices=CHOICES, sub_scores=SUB)
    # 模板归一化到合成卡坐标系（selftest 同款流程）
    H, W = base_card.shape[:2]
    tpl0 = build_synthetic_template()
    tpl0["auto_align"] = False
    from app import template as tmpl_mod
    tmpl_mod.normalize_pixel_grids(tpl0, W, H)

    print(f"{'场景':<14} {'旧判定(v1.9.1)':>22} {'新判定(v1.10.0)':>22}")
    all_pass = True
    for name, fn in DEGS:
        card = fn(base_card)
        line = f"{name:<14}"
        for mode in (False, True):
            t = set_mode(tpl0, mode)
            res = omr.recognize_card(card, t)
            no_ok = res["student_no"] == STUDENT_NO
            ch_ok = sum(1 for q, a in CHOICES.items()
                        if res["choices"].get(q) == a)
            sub_ok = sum(1 for sid, v in SUB.items()
                         if res["sub_scores"].get(sid) == v)
            cell = (f"考号{'✓' if no_ok else '✗'} 选择{ch_ok}/50 主观{sub_ok}/2")
            line += f" {cell:>24}" if mode else f" {cell:>22}"
            if mode and not (no_ok and ch_ok == 50 and sub_ok == 2):
                all_pass = False
            if not mode:
                old_no, old_ch = no_ok, ch_ok
        # 保存最恶劣两张的调试图供人工核对
        if name in ("轻涂alpha0.30", "轻涂+竖条纹"):
            t = set_mode(tpl0, True)
            omr.recognize_card(card, t, debug_dir=OUT,
                               page_name=name.replace("+", "_"))
        print(line + (f"   <- 改善(选择 {old_ch}->{ch_ok})"
                      if ch_ok > old_ch or (no_ok and not old_no) else ""))
    print("\n新判定全部场景满分" if all_pass else "\n⚠ 新判定有场景未满分（见上表）")
    return 0 if all_pass else 1


if __name__ == "__main__":
    sys.exit(main())
