# 监工临时用：答题区裁剪 v3 —— 按用户反馈微调
# 题目1：上边再上移一点、下边下移很多(贴近涂分条2顶)；题目2：上边上移一点、下边上移一点
# 左右收到检测出的框线 0.0591 ~ 0.9526
import json, os, sys, cv2
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app import omr

t = json.load(open(os.path.join(ROOT, "templates", "通用课时练习卡_v2.json"), encoding="utf-8"))
img = omr.load_image(os.path.join(ROOT, "dist", "流星阅卷", "data", "scans", "物理",
                              "20261017_160423", "page_001.jpg"))
aligned, found = omr.align_card(img)
h, w = aligned.shape[:2]

g1 = t["sub_score_grids"]["主观1"]; g2 = t["sub_score_grids"]["主观2"]
r = g1["radius"]

XL, XR = 0.0591, 0.9526           # 检测出的答题框左右边线
demo = {
    "题目1答题区": (g1["origin_y"] + 2*r + 0.001, g2["origin_y"] - r - 0.0015),  # 0.3780 ~ 0.6440
    "题目2答题区": (g2["origin_y"] + 2*r + 0.002, 0.9400),                        # 0.6691 ~ 0.9400
}
vis = aligned.copy()
for name, (a, b) in demo.items():
    y1, y2 = int(a*h), int(b*h)
    x1, x2 = int(XL*w), int(XR*w)
    crop = aligned[y1:y2, x1:x2]
    omr.save_image(os.path.join(ROOT, "output", "debug_sub_check", f"essay3_{name}.png"), crop)
    cv2.rectangle(vis, (x1, y1), (x2, y2), (255, 0, 0), 4)
    print(name, f"y {a:.4f}~{b:.4f}  x {XL}~{XR}  尺寸 {x2-x1}x{y2-y1}px")
omr.save_image(os.path.join(ROOT, "output", "debug_sub_check", "essay3_fullview.png"),
               cv2.resize(vis, (w // 3, h // 3)))
print("DONE")
