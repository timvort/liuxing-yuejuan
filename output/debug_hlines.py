# 监工临时用：检测中间分隔横线 + 答题框左右边线
import json, os, sys, cv2, numpy as np
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app import omr

img = omr.load_image(os.path.join(ROOT, "dist", "流星阅卷", "data", "scans", "物理",
                              "20261017_160423", "page_001.jpg"))
aligned, found = omr.align_card(img)
h, w = aligned.shape[:2]
gray = cv2.cvtColor(aligned, cv2.COLOR_BGR2GRAY)
print("aligned:", w, "x", h)

# ---- 1) 中间分隔线：重点扫 0.60~0.72 区域，threshold 降到 160 ----
for thresh in (160, 150, 140, 130):
    bw = cv2.threshold(gray[int(0.60*h):int(0.72*h), :], thresh, 255, cv2.THRESH_BINARY_INV)[1]
    hor = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (int(w*0.5), 1)))
    rows = (hor.sum(axis=1) > 255 * w * 0.15).astype(np.uint8)
    seg = []
    for y, v in enumerate(rows):
        if v: seg.append(y + int(0.60*h))
    if seg:
        print(f"thresh={thresh} 中间线 y:", [f"{y/h:.4f}" for y in seg])

# ---- 2) 答题框左右边线：从横线检测结果里挑最左/最右实线 ----
# 先取第一行横线（y≈0.361）上下各5行，扫竖线
yband = int(0.361*h)
for thresh in (180, 160, 140):
    bw = cv2.threshold(gray[yband-5:yband+6, :], thresh, 255, cv2.THRESH_BINARY_INV)[1]
    ver = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, int(h*0.008))))
    cols = (ver.sum(axis=0) > 255 * 11 * 0.008).astype(np.uint8)
    csegs = []
    cur = None
    for x, v in enumerate(cols):
        if v and cur is None: cur = x
        elif not v and cur is not None: csegs.append((cur, x-1)); cur = None
    if cur is not None: csegs.append((cur, len(cols)-1))
    # 只保留宽>2px 的粗线
    thick = [(x1, x2, x2-x1) for x1, x2 in csegs if x2-x1 >= 2]
    print(f"thresh={thresh} 左右粗竖线:", [(f"{x1/w:.4f}-{x2/w:.4f}({d}px)") for x1,x2,d in thick[:6]])
