# -*- coding: utf-8 -*-
"""为「通用课时练习卡」构建模板 v3：红色掩码 + 投影 + 均匀网格最小二乘拟合。"""
import sys
import numpy as np
import cv2

sys.path.insert(0, r"C:\Users\Tim\Desktop\脚本\本地阅卷")
from app import omr, template as tmpl

IMG = r"C:\Users\Tim\Desktop\通用答题卡.jpg"
OUT = r"C:\Users\Tim\Desktop\脚本\本地阅卷\output"

img = omr.load_image(IMG)
H, W = img.shape[:2]
R = img[:, :, 2].astype(int); G = img[:, :, 1].astype(int); B = img[:, :, 0].astype(int)
red = ((R - G > 25) & (R - B > 25)).astype(np.uint8)


def peaks(proj, min_h_ratio=0.22, min_gap=4, smooth=3):
    p = proj.astype(float)
    if smooth > 1:
        p = np.convolve(p, np.ones(smooth) / smooth, mode="same")
    th = p.max() * min_h_ratio
    above = p > th
    segs = []
    i, n = 0, len(above)
    while i < n:
        if above[i]:
            j = i
            while j + 1 < n and above[j + 1]:
                j += 1
            segs.append([(i + j + 1) / 2.0, j - i + 1])
            i = j + 1
        else:
            i += 1
    merged = []
    for c, w in segs:
        if merged and c - merged[-1][0] < min_gap:
            c0, w0 = merged[-1]
            merged[-1] = [(c0 * w0 + c * w) / (w0 + w), max(w0, w)]
        else:
            merged.append([c, w])
    return merged


def fit_uniform(candidate_centers, n, tol=6.0):
    """RANSAC：从候选峰里拟合 a + i*b (i=0..n-1) 的等距序列，返回 (a,b,inliers)。"""
    best = None
    cs = sorted(candidate_centers)
    for i in range(len(cs)):
        for j in range(i + 1, len(cs)):
            b = (cs[j] - cs[i]) / (n - 1)
            if b <= 1:
                continue
            a = cs[i]
            # 内点：每个期望位置都有峰在 tol 内
            used = set()
            inl = 0
            for k in range(n):
                e = a + k * b
                near = [m for m, c in enumerate(cs)
                        if abs(c - e) <= tol and m not in used]
                if near:
                    used.add(min(near, key=lambda m: abs(cs[m] - e)))
                    inl += 1
            if best is None or inl > best[0]:
                best = (inl, a, b)
    return best[1], best[2], best[0]


# ================= 考号区 =================
# 列：x 投影（含粉色列）
reg = red[180:480, 690:1225]
xcols = peaks(reg.sum(axis=0), min_h_ratio=0.15, min_gap=8)
cx = [c + 690 for c, w in xcols]
print(f"考号列峰 {len(cx)} 个: {[round(c) for c in cx]}")
# 均匀 10 列拟合
a, b, inl = fit_uniform(cx, 10)
print(f"  拟合 10 列: 起点={a:.1f} 步距={b:.2f} 内点={inl}")
no_x = [a + i * b for i in range(10)]
# 行：取白列（x 745~800，含第1列数字）的 y 投影
reg = red[160:500, 750:800]
yrows = peaks(reg.sum(axis=0 * reg.sum(axis=1)) * 0 + reg.sum(axis=1),
              min_h_ratio=0.2, min_gap=5)
cy = [c + 160 for c, w in yrows]
print(f"考号行峰 {len(cy)} 个: {[(round(c), w) for c, w in yrows]}")
if len(cy) == 11:
    print("  （首行=空白表头框，去掉）")
    cy = cy[1:]
assert len(cy) == 10, f"考号应为10行，实际 {len(cy)}: {cy}"
a, b, inl = fit_uniform(cy, 10)
print(f"  拟合 10 行: 起点={a:.1f} 步距={b:.2f} 内点={inl}")
no_y = [a + i * b for i in range(10)]

student_no_grid = {
    "origin_x": no_x[0], "origin_y": no_y[0],
    "step_x": no_x[1] - no_x[0], "step_y": no_y[1] - no_y[0],
    "radius": 8.5, "rows": 10, "cols": 10,
    "value_axis": "rows", "value_labels": [str(i) for i in range(10)],
    "page": "front",
}

# ================= 选择题区 =================
reg = red[190:600, 90:715]
yrows = peaks(reg.sum(axis=1), min_h_ratio=0.25, min_gap=5)
print(f"\n选择题行峰 {len(yrows)} 个: {[round(c + 190) for c, w in yrows]}")
assert len(yrows) == 20, f"选择题应20行，实际{len(yrows)}"
row_ys = [c + 190 for c, w in yrows]
d = np.diff(row_ys)
band_break = np.where(d > np.median(d) * 1.8)[0]
bands = np.split(np.array(row_ys), band_break + 1)
print(f"  {len(bands)} 条带，每带行数 {[len(x) for x in bands]}")
assert len(bands) == 4 and all(len(x) == 5 for x in bands)

choice_blocks = []
for band in bands:
    y1, y2 = band[0] - 9, band[-1] + 9
    reg = red[int(y1):int(y2), 60:730]
    xcols = peaks(reg.sum(axis=0), min_h_ratio=0.25, min_gap=8)
    cx = [c + 60 for c, w in xcols]
    dd = np.diff(cx)
    blk_break = np.where(dd > np.median(dd) * 1.7)[0]
    xblocks = np.split(np.array(cx), blk_break + 1)
    print(f"  带 y={band[0]:.0f}: {len(xblocks)} 块，列数 {[len(x) for x in xblocks]}，"
          f"x={[round(x[0]) for x in xblocks]}")
    for xb in xblocks:
        assert len(xb) == 4, f"题块应4列，实际{len(xb)}: {xb}"
        ax, bx, inl = fit_uniform(xb, 4)
        choice_blocks.append({
            "origin_x": ax, "origin_y": float(band[0]),
            "step_x": bx, "step_y": float(np.median(np.diff(band))),
            "radius": 8.5, "rows": 5, "cols": 4,
            "options": ["A", "B", "C", "D"],
            "value_labels": ["A", "B", "C", "D"],
            "page": "front",
        })
choice_blocks.sort(key=lambda g: (g["origin_y"], g["origin_x"]))
assert len(choice_blocks) == 10

# ================= 分数条 =================
def build_strip(ya, yb, tag):
    reg = red[ya:yb, 30:1240]
    yr = peaks(reg.sum(axis=1), min_h_ratio=0.3, min_gap=6)
    print(f"\n{tag}: 行峰 {[(round(c + ya), w) for c, w in yr]}")
    y0 = yr[0][0] + ya
    reg = red[int(y0 - 9):int(y0 + 9), 30:1240]
    xc = peaks(reg.sum(axis=0), min_h_ratio=0.18, min_gap=9)
    cx = [c + 30 for c, w in xc]
    print(f"  {tag}: x 峰 {len(cx)} 个")
    a, b, inl = fit_uniform(cx, 26, tol=7)
    print(f"  拟合 26 格: 起点={a:.1f} 步距={b:.2f} 内点={inl}")
    assert inl >= 24, f"{tag} 等距拟合内点不足: {inl}"
    return {
        "origin_x": a, "origin_y": float(y0),
        "step_x": b, "step_y": 0.0,
        "radius": 9.0, "rows": 1, "cols": 26,
        "value_axis": "cols",
        "value_labels": [str(v) for v in range(25, -1, -1)],  # 卡上 25→0 递减！
        "page": "front",
    }

strip1 = build_strip(615, 700, "分数条1")
strip2 = build_strip(1120, 1205, "分数条2")
assert abs(strip1["step_x"] - strip2["step_x"]) < 2, "两条分数条步距不一致"

# ================= 黑色答题区外框（essay 边界） =================
dark = (omr.to_gray(img) < 140).astype(np.uint8)
sub = dark[600:1750, :]
col_hit = sub.sum(axis=0)
frame_cols = [x for x in range(W) if col_hit[x] > 1000]
row_hit = sub[:, 80:1190].sum(axis=1)
frame_rows = [y + 600 for y in range(len(row_hit)) if row_hit[y] > 900]
print(f"\n黑框竖线 x: {frame_cols}")
print(f"黑框横线 y: {frame_rows[:6]} ... {frame_rows[-6:]}")
fx1 = min(frame_cols); fx2 = max(frame_cols)
fy1 = min(frame_rows); fy2 = max(frame_rows)
print(f"答题区外框: x[{fx1},{fx2}] y[{fy1},{fy2}]")

# ================= 组装模板 =================
t = tmpl.new_template("通用课时练习卡")
t["dpi"] = 300
t["pages"] = ["front"]
t["grids"]["student_no"] = student_no_grid
t["grids"]["choices"] = choice_blocks
t["sub_score_grids"]["主观1"] = strip1
t["sub_score_grids"]["主观2"] = strip2
t["essay_regions"]["主观1"] = {
    "rect": [(fx1 + 8) / W, (strip1["origin_y"] + 22) / H,
             (fx2 - 8) / W, (strip2["origin_y"] - 22) / H],
    "max_score": 25, "answer": "", "page": "front"}
t["essay_regions"]["主观2"] = {
    "rect": [(fx1 + 8) / W, (strip2["origin_y"] + 22) / H,
             (fx2 - 8) / W, (fy2 - 8) / H],
    "max_score": 25, "answer": "", "page": "front"}
t["score_scheme"]["subjective_mode"] = "llm"
t["score_scheme"]["subjective_max"] = {"主观1": 25, "主观2": 25}
t["score_scheme"]["objective_per_question"] = 1.0

tmpl.normalize_pixel_grids(t, W, H)
out_json = r"C:\Users\Tim\Desktop\脚本\本地阅卷\templates\通用课时练习卡.json"
tmpl.save_template(t, out_json)
print(f"\n模板已保存: {out_json}")

# ================= 叠加验证图 =================
vis = img.copy()
g = t["grids"]["student_no"]
for j in range(g["cols"]):
    for i in range(g["rows"]):
        cv2.circle(vis, (int(g["origin_x"] * W + j * g["step_x"] * W),
                         int(g["origin_y"] * H + i * g["step_y"] * H)),
                   int(g["radius"] * min(W, H)) + 3, (255, 0, 0), 1)
for bi, blk in enumerate(t["grids"]["choices"]):
    for i in range(blk["rows"]):
        for j in range(blk["cols"]):
            cv2.circle(vis, (int(blk["origin_x"] * W + j * blk["step_x"] * W),
                             int(blk["origin_y"] * H + i * blk["step_y"] * H)),
                       int(blk["radius"] * min(W, H)) + 3, (0, 180, 0), 1)
for sid in ("主观1", "主观2"):
    s = t["sub_score_grids"][sid]
    for j in range(s["cols"]):
        cv2.circle(vis, (int(s["origin_x"] * W + j * s["step_x"] * W),
                         int(s["origin_y"] * H)),
                   int(s["radius"] * min(W, H)) + 3, (0, 0, 255), 1)
for sid, reg_ in t["essay_regions"].items():
    x1, y1, x2, y2 = reg_["rect"]
    cv2.rectangle(vis, (int(x1 * W), int(y1 * H)), (int(x2 * W), int(y2 * H)),
                  (255, 0, 255), 2)
    cv2.putText(vis, sid, (int(x1 * W) + 4, int(y1 * H) + 24),
                cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255, 0, 255), 2)
omr.save_image(OUT + "/tpl_overlay.png", vis)
print(f"叠加验证图: {OUT}\\tpl_overlay.png")

# ================= 合成涂点端到端验证 =================
TEST_STU = "0057"
TEST_CHOICES = {1: "A", 2: "B", 7: "C", 15: "D", 31: "A", 46: "B", 50: "D"}
TEST_SUB = {"主观1": 12, "主观2": 25}
test = img.copy()

def fill(x, y, r):
    cv2.circle(test, (int(x), int(y)), int(r * 0.8), (40, 40, 40), -1)

g = student_no_grid
for col, ch in enumerate(TEST_STU.zfill(10)):
    fill(g["origin_x"] * W + col * g["step_x"] * W,
         g["origin_y"] * H + int(ch) * g["step_y"] * H,
         g["radius"] * min(W, H))
for bi, blk in enumerate(choice_blocks):
    for i in range(5):
        q = bi * 5 + i + 1
        opt = TEST_CHOICES.get(q)
        if opt:
            j = "ABCD".index(opt)
            fill(blk["origin_x"] * W + j * blk["step_x"] * W,
                 blk["origin_y"] * H + i * blk["step_y"] * H,
                 blk["radius"] * min(W, H))
for sid, score in TEST_SUB.items():
    s = t["sub_score_grids"][sid]
    j = s["value_labels"].index(str(score))
    fill(s["origin_x"] * W + j * s["step_x"] * W, s["origin_y"] * H,
         s["radius"] * min(W, H))
omr.save_image(OUT + "/tpl_test_filled.png", test)

gray_test = omr.to_gray(test)
stu, _ = omr.read_digits_grid(gray_test, t["grids"]["student_no"])
got_stu = "".join(c["value"] for c in stu if c["value"] is not None)
qno, got_choices = 1, {}
for blk in t["grids"]["choices"]:
    rows_res, _ = omr.read_options_grid(gray_test, blk)
    for i, row in enumerate(rows_res):
        if row["best"] is not None:
            got_choices[qno + i] = blk["options"][row["best"]]
    qno += len(rows_res)
got_sub = {}
for sid in ("主观1", "主观2"):
    cols_res, _ = omr.read_digits_grid(gray_test, t["sub_score_grids"][sid])
    digits = "".join(c["value"] for c in cols_res if c["value"] is not None)
    got_sub[sid] = int(digits) if digits else None

print("\n===== 端到端识别验证（灰度模拟涂卡）=====")
ok1 = got_stu == TEST_STU.zfill(10)
print(f"考号: 期望 {TEST_STU.zfill(10)}  识别 {got_stu}  {'✓' if ok1 else '✗'}")
miss = {q: o for q, o in TEST_CHOICES.items() if got_choices.get(q) != o}
print(f"选择题: 期望 {len(TEST_CHOICES)} 题涂卡，识别 {len([q for q in TEST_CHOICES if got_choices.get(q)==TEST_CHOICES[q]])} 题正确"
      f"{'，错题: ' + str(miss) if miss else ' ✓'}")
ok3 = all(got_sub[k] == v for k, v in TEST_SUB.items())
print(f"主观分: 期望 {TEST_SUB}  识别 {got_sub}  {'✓' if ok3 else '✗'}")
