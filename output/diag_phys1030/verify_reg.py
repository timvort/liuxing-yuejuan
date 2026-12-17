# -*- coding: utf-8 -*-
"""验证 reg_patch 平移被学生涂点污染：
1) 全批 88 页的 reg 平移量分布；
2) page_005 / page_081 去掉大块涂点后重测平移；
3) 去掉 reg 平移后重识别 7 张问题卡，看空白是否消失。"""
import sys, os, json
sys.path.insert(0, r"C:\Users\Tim\脚本\本地阅卷")
import numpy as np
import cv2
from app import omr

BASE = r"C:\Users\Tim\脚本\本地阅卷\dist\流星阅卷\data"
TPL_PATH = os.path.join(BASE, "templates", "通用课时练习卡.json")
BATCH = os.path.join(BASE, "scans", "物理", "20261030_084737")
template = json.load(open(TPL_PATH, encoding="utf-8"))

# ---- 1) 全批 reg 平移分布 ----
shifts = {}
for f in sorted(os.listdir(BATCH)):
    if not f.startswith("page_"):
        continue
    img = omr.load_image(os.path.join(BATCH, f))
    from app.image_prep import ensure_paper_bright, fix_stripe_defects
    img, _ = ensure_paper_bright(img)
    img, _ = fix_stripe_defects(img)
    aligned, found, info = omr.align_card(img, return_info=True)
    gray = omr.to_gray(aligned)
    reg = omr._register_by_print(gray, template)
    shifts[f] = (None if reg is None else (round(reg[0], 1), round(reg[1], 1)),
                 info["method"], round(info["angle"], 2))

dys = [abs(s[0][1]) for s in shifts.values() if s[0]]
dxs = [abs(s[0][0]) for s in shifts.values() if s[0]]
print("批内 reg 平移 |dx| px: 中位=%.1f 最大=%.1f" % (np.median(dxs), max(dxs)))
print("批内 reg 平移 |dy| px: 中位=%.1f 最大=%.1f" % (np.median(dys), max(dys)))
big = {f: s for f, s in shifts.items() if s[0] and (abs(s[0][1]) > 6 or abs(s[0][0]) > 6)}
print("|dy|或|dx|>6px 的页数:", len(big))
for f, s in sorted(big.items()):
    print("  ", f, s)
print("问题卡页:", {f: shifts[f] for f in
      ("page_005.jpg", "page_030.jpg", "page_062.jpg", "page_069.jpg",
       "page_080.jpg", "page_081.jpg", "page_086.jpg")})

# ---- 2) 去大块涂点后重测 page_005 / page_081 ----
def reg_shift_clean(gray, template):
    """复刻 _register_by_print 主通道，但先挖掉大块连通域（学生涂点）。"""
    patch, rect = omr._decode_reg_patch(template)
    H, W = gray.shape
    x1, y1 = int(rect[0] * W), int(rect[1] * H)
    x2, y2 = int(rect[2] * W), int(rect[3] * H)
    cur = cv2.resize(gray[y1:y2, x1:x2], (patch.shape[1], patch.shape[0]),
                     interpolation=cv2.INTER_AREA)

    def strip_blobs(a):
        _, b = cv2.threshold(a, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
        n, lab, stats, _ = cv2.connectedComponentsWithStats(b)
        out = a.copy()
        for i in range(1, n):
            if stats[i, cv2.CC_STAT_AREA] > 400:      # 大块=涂点（印刷字<200）
                out[lab == i] = 255
        return out

    patch2, cur2 = strip_blobs(patch), strip_blobs(cur)
    k = max(5, (patch.shape[1] // 50) | 1)
    win = cv2.createHanningWindow((patch.shape[1], patch.shape[0]), cv2.CV_32F)

    def corr(a, b):
        a = cv2.blur(a, (k, 1)); b = cv2.blur(b, (k, 1))
        (dx, dy), resp = cv2.phaseCorrelate(a.astype(np.float32),
                                            b.astype(np.float32), win)
        dx *= (x2 - x1) / a.shape[1]; dy *= (y2 - y1) / a.shape[0]
        return round(dx, 1), round(dy, 1), round(resp, 3)

    return corr(patch, cur), corr(patch2, cur2)

print()
for f in ("page_005.jpg", "page_081.jpg", "page_001.jpg"):
    img = omr.load_image(os.path.join(BATCH, f))
    from app.image_prep import ensure_paper_bright, fix_stripe_defects
    img, _ = ensure_paper_bright(img); img, _ = fix_stripe_defects(img)
    aligned, _, _ = omr.align_card(img, return_info=True)
    gray = omr.to_gray(aligned)
    raw, clean = reg_shift_clean(gray, template)
    print(f, "原样(dx,dy,resp)=", raw, " 去涂点后=", clean)
