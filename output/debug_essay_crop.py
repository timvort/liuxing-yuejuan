# 监工临时用：演示主观题"答题区"裁剪范围（模板 essay_regions 目前为空，按分数条位置推算演示）
import json, os, sys, cv2
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app import omr

t = json.load(open(os.path.join(ROOT, "templates", "通用课时练习卡_v2.json"), encoding="utf-8"))
img = omr.load_image(os.path.join(ROOT, "dist", "流星阅卷", "data", "scans", "物理",
                              "20261017_160423", "page_001.jpg"))
aligned, found = omr.align_card(img)
h, w = aligned.shape[:2]
print("aligned:", w, "x", h)

g1 = t["sub_score_grids"]["主观1"]; g2 = t["sub_score_grids"]["主观2"]
# 题1答题区：分数条1下方 ~ 分数条2上方；题2答题区：分数条2下方 ~ 卡底答题框
demo = {
    "题目1答题区": (0.395, g2["origin_y"] - 0.02),
    "题目2答题区": (g2["origin_y"] + 0.03, 0.955),
}
vis = aligned.copy()
for name, (y1f, y2f) in demo.items():
    y1, y2 = int(y1f * h), int(y2f * h)
    crop = aligned[y1:y2, int(0.03*w):int(0.97*w)]
    omr.save_image(os.path.join(ROOT, "output", "debug_sub_check", f"essay_{name}.png"), crop)
    cv2.rectangle(vis, (int(0.03*w), y1), (int(0.97*w), y2), (255, 0, 0), 4)
    print(name, "->", y1, y2)
omr.save_image(os.path.join(ROOT, "output", "debug_sub_check", "essay_fullview.png"),
               cv2.resize(vis, (w // 3, h // 3)))
print("DONE")
