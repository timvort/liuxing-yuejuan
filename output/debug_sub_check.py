# 监工临时用：把主观涂分区在真卡上的采样位置画出来给用户核对
import json, os, sys, cv2
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app import omr
TPL = os.path.join(ROOT, "templates", "通用课时练习卡_v2.json")
CARD = os.path.join(ROOT, "dist", "流星阅卷", "data", "scans", "物理",
                    "20261017_160423", "page_001.jpg")
OUT = os.path.join(ROOT, "output", "debug_sub_check")
os.makedirs(OUT, exist_ok=True)

t = json.load(open(TPL, encoding="utf-8"))
img = omr.load_image(CARD) if hasattr(omr, "load_image") else cv2.imread(CARD)
aligned, found = omr.align_card(img)
print("align found:", found, "aligned size:", aligned.shape[:2])
h, w = aligned.shape[:2]

vis = aligned.copy()
for sid, g in t["sub_score_grids"].items():
    ox, oy = g["origin_x"] * w, g["origin_y"] * h
    r = max(2, int(g["radius"] * w))
    for c in range(g["cols"]):
        x = int(ox + c * g["step_x"] * w)
        y = int(oy + 0)  # rows=1
        cv2.circle(vis, (x, y), r, (0, 0, 255), 2)
    # 整区红框
    x1 = int(ox - 2 * g["step_x"] * w); x2 = int(ox + (g["cols"]) * g["step_x"] * w)
    y1 = int(oy - 3 * r); y2 = int(oy + 3 * r)
    cv2.rectangle(vis, (x1, y1), (x2, y2), (255, 0, 0), 3)
    cv2.putText(vis, sid, (x1, max(30, y1 - 10)), cv2.FONT_HERSHEY_SIMPLEX, 2.0, (255, 0, 0), 3)

small = cv2.resize(vis, (w // 3, h // 3))
p_full = os.path.join(OUT, "full_card_zones.png")
omr.save_image(p_full, small)

# 每条涂分区放大裁切（上下留边）
for sid, g in t["sub_score_grids"].items():
    oy = g["origin_y"]
    y1 = max(0, int((oy - 0.045) * h)); y2 = min(h, int((oy + 0.045) * h))
    crop = vis[y1:y2, :]
    p = os.path.join(OUT, f"zone_{sid}.png")
    omr.save_image(p, crop)
    print(sid, "band:", y1, y2, "->", p)

# 顺便实测这张卡当前识别出的主观分
res = omr.recognize_card(aligned, t, read_subjective=True)
print("识别主观分:", res["sub_scores"])
print("考号:", res.get("student_no"))
print("DONE ->", OUT)
