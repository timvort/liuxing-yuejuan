# -*- coding: utf-8 -*-
"""决定性实验：
A) 画布纵向拉伸 1.25（模拟驱动漂移 1.38→1.73）前后，通用模板识别对比；
   再声明 aligned_aspect=1.3810 看是否恢复。
B) 暗底件（标准答案卡）强制翻正后识别是否恢复。"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import cv2
import numpy as np
from app import omr, template as tmpl
from app import image_prep as ip

t = tmpl.load_template(os.path.join(ROOT, "templates", "通用课时练习卡.json"))
img0 = omr.load_image(os.path.join(ROOT, "scans", "标准答案卡实扫.png"))
print("原始 median =", float(np.median(cv2.cvtColor(img0, cv2.COLOR_BGR2GRAY))))
img_flip = cv2.bitwise_not(img0)
print("翻正后 median =", float(np.median(cv2.cvtColor(img_flip, cv2.COLOR_BGR2GRAY))))


def run(tag, img, tpl):
    r = omr.recognize_card(img, tpl)
    nch = len([q for q, a in r["choices"].items() if a])
    print("%-28s 考号=%r 客观=%d题 重涂=%d 主观=%s" % (
        tag, r["student_no"], nch, len(r["choice_ambiguous"]), r["sub_scores"]))
    return r


print("\n== A. 暗底件 ==")
run("暗底原件", img0, t)
run("翻正后", img_flip, t)

print("\n== B. 画布拉伸 1.25（用翻正后的图，排除暗底干扰） ==")
H, W = img_flip.shape[:2]
stretched = cv2.resize(img_flip, (W, int(H * 1.25)),
                       interpolation=cv2.INTER_LINEAR)
print("拉伸后画布 aspect = %.3f（原 %.3f）" % (
    int(H * 1.25) / W, H / W))
run("拉伸-无aligned_aspect", stretched, t)

# 声明 aligned_aspect（仅内存中改，不落盘）后再认
t2 = dict(t)
t2["aligned_aspect"] = 1.3807
run("拉伸-aligned_aspect=1.3807", stretched, t2)
t3 = dict(t)
t3["aligned_aspect"] = 1.3807
run("未拉伸-aligned_aspect对照", img_flip, t3)
