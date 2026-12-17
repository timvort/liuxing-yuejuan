# -*- coding: utf-8 -*-
"""英语卡主观3 分数条静态层标定（v1.27.8）。

从实扫批次（生产帧：recognize_card 内层灰度图）采集背页条带 →
逐像素中位得印刷层参考图 reg_ref（base64 PNG 入模板）+ 从参考图
暗墨段测 static_zone（印刷文字干扰区 x 范围）。

用法：
  venv-TIM-WORK/Scripts/python.exe output/calib_sub_static_v1278.py          # 标定并写入模板
  venv-TIM-WORK/Scripts/python.exe output/calib_sub_static_v1278.py --clear  # 清除 reg_ref/static_zone（改版重印后用）
"""
import base64
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
import cv2

import app.omr as omr

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BATCH = os.path.join(ROOT, "dist", "流星阅卷", "data", "scans",
                     "英语", "20261029_102756")
TPL_PATH = os.path.join(ROOT, "templates", "英语答题卡.json")
SID = "主观3"
STRIP = (0.005, 0.002, 0.985, 0.050)     # 条带邻域 rect（归一）
RW, RH = 1600, 80


def capture_production_strips(tpl):
    """复刻生产路径抓条带：monkeypatch read_digits_grid，取背页主观3
    读数时的 gray（含生产模糊/对位/印刷套准帧），裁 STRIP 重采样。"""
    res = json.load(open(os.path.join(
        ROOT, "dist", "流星阅卷", "data", "subjects", "英语",
        "results.json"), encoding="utf-8"))["omr_results"]
    orig = omr.read_digits_grid
    strips = []

    def wrapped(gray, grid_def, *a, **kw):
        out = orig(gray, grid_def, *a, **kw)
        try:
            if (int(grid_def.get("cols", 0)) == 26
                    and grid_def.get("page") == "back"):
                H, W = gray.shape
                x1, y1, x2, y2 = STRIP
                roi = gray[int(y1 * H):int(y2 * H), int(x1 * W):int(x2 * W)]
                s = cv2.resize(roi, (RW, RH),
                               interpolation=cv2.INTER_AREA).astype(np.float32)
                strips.append(s)
        except Exception:
            pass
        return out

    omr.read_digits_grid = wrapped
    try:
        for i in range(1, len(res) + 1):
            bp = os.path.join(BATCH, "page_%03d.jpg" % (2 * i))
            if not os.path.exists(bp):
                continue
            omr.recognize_card_pair(
                omr.load_image(os.path.join(BATCH, "page_%03d.jpg"
                                            % (2 * i - 1))),
                omr.load_image(bp), tpl, mode="omr")
            print("captured card", i, flush=True)
    finally:
        omr.read_digits_grid = orig
    return strips


def measure_zone(static_img, g):
    """参考图暗墨段 → 干扰区 x 范围（按格粒度外扩 0.6 格距）。"""
    band = static_img[int(RH * 0.3):int(RH * 0.75), :]
    paper = float(np.percentile(band, 85))
    ink = (band < min(170.0, max(paper * 0.6, paper - 40))).mean(axis=0)
    sm = np.convolve(ink, np.ones(15) / 15, "same")
    segs, st = [], None
    for x, v in enumerate(sm):
        if v > 0.05 and st is None:
            st = x
        elif v <= 0.05 and st is not None:
            segs.append((st, x))
            st = None
    if st is not None:
        segs.append((st, RW))
    segs = [(a, b) for a, b in segs if b - a > 20]
    if not segs:
        return None
    tn = lambda px: STRIP[0] + px / RW * (STRIP[2] - STRIP[0])
    pad = 0.6 * g["step_x"]
    return [round(tn(segs[0][0]) - pad, 4), round(tn(segs[-1][1]) + pad, 4)]


def main():
    tpl = json.load(open(TPL_PATH, encoding="utf-8"))
    g = tpl["sub_score_grids"][SID]

    if "--clear" in sys.argv:
        for k in ("reg_ref", "static_zone"):
            g.pop(k, None)
        json.dump(tpl, open(TPL_PATH, "w", encoding="utf-8"),
                  ensure_ascii=False, indent=1)
        print("已清除", SID, "的 reg_ref/static_zone（改版重印后记得重标定）")
        return

    strips = capture_production_strips(tpl)
    if len(strips) < 5:
        print("样本不足（%d < 5），不标定" % len(strips))
        return
    static_img = np.median(np.stack(strips), axis=0).astype(np.uint8)
    ok, buf = cv2.imencode(".png", static_img)
    assert ok
    png = base64.b64encode(buf.tobytes()).decode("ascii")
    g["reg_ref"] = {"rect": list(STRIP), "w": RW, "h": RH, "png": png}
    zone = measure_zone(static_img.astype(np.float32), g)
    if zone:
        g["static_zone"] = zone
    # 备份后写回
    bak = TPL_PATH + ".bak-v1278"
    if not os.path.exists(bak):
        import shutil
        shutil.copyfile(TPL_PATH, bak)
    json.dump(tpl, open(TPL_PATH, "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print("n=%d 参考图=%dB zone=%s → 已写入 %s (备份 %s)" % (
        len(strips), len(png), zone, TPL_PATH, bak))


if __name__ == "__main__":
    main()
