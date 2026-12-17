# -*- coding: utf-8 -*-
"""为「通用课时练习卡」构建模板（最终版）：红色掩码 + 投影 + RANSAC 等距拟合。
版式（实测）：考号 9列x10行(0上9下, 第2/4/6/8列粉底)；选择题 50题=4横带x(3,3,3,1)块
每块5题x4选项；两条 0-25 分数条(26格, 从左到右 25→0)；黑色答题区外框。
"""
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


def segs_1d(proj, th):
    above = proj > th
    out, i = [], 0
    while i < len(above):
        if above[i]:
            j = i
            while j + 1 < len(above) and above[j + 1]:
                j += 1
            out.append([(i + j + 1) / 2.0, j - i + 1])
            i = j + 1
        else:
            i += 1
    return out


def cluster(vals, tol):
    s = np.sort(np.array(vals, float))
    groups = [[s[0]]]
    for v in s[1:]:
        if v - groups[-1][-1] <= tol:
            groups[-1].append(v)
        else:
            groups.append([v])
    return [float(np.mean(g)) for g in groups]


def fit_uniform(candidates, n, tol=6.0):
    cs = sorted(candidates)
    best = None
    for i in range(len(cs)):
        for j in range(i + 1, len(cs)):
            b = (cs[j] - cs[i]) / (n - 1)
            if b <= 2:
                continue
            used, inl = set(), 0
            for k in range(n):
                e = cs[i] + k * b
                near = [m for m, c in enumerate(cs)
                        if abs(c - e) <= tol and m not in used]
                if near:
                    used.add(min(near, key=lambda m: abs(cs[m] - e)))
                    inl += 1
            if best is None or inl > best[0]:
                best = (inl, cs[i], b)
    # LSQ 精化：内点峰对期望位置做最小二乘
    inl, a, b = best
    ks, vs = [], []
    used = set()
    for k in range(n):
        e = a + k * b
        near = [m for m, c in enumerate(cs)
                if abs(c - e) <= tol and m not in used]
        if near:
            m = min(near, key=lambda m: abs(cs[m] - e))
            used.add(m)
            ks.append(k)
            vs.append(cs[m])
    if len(ks) >= 2:
        A = np.vstack([np.ones(len(ks)), ks]).T
        (a, b), *_ = np.linalg.lstsq(A, np.array(vs), rcond=None)
    return int(inl), float(a), float(b)


# ================= 考号区：9 列 x 10 行 =================
proj = red[215:475, 750:1195].sum(axis=0)
seg = segs_1d(proj, 12)
cols = cluster([c for c, w in seg if w >= 2], tol=10)
print(f"考号列聚类 {len(cols)} 个: {[round(c + 750) for c in cols]}")
inl, a, b = fit_uniform(cols, 9, tol=7)
print(f"  拟合9列: 起点={a + 750:.1f} 步距={b:.2f} 内点={inl}")
assert inl >= 8
no_x = [a + i * b for i in range(9)]

# 行：白列窗口投影 → 横向框线峰（11条线=10行），行中心=相邻线中点
win = [(762, 788), (859, 885), (956, 982), (1052, 1078), (1155, 1181)]
proj = np.zeros(H)
for x1, x2 in win:
    proj += red[:, x1:x2].sum(axis=1)
proj = proj[200:500]
seg = segs_1d(proj, 40)
borders = cluster([c for c, w in seg], tol=6)
print(f"考号框线 {len(borders)} 条: {[round(c + 200) for c in borders]}")
inl, a, b = fit_uniform(borders, 11, tol=6)
print(f"  拟合11条框线: 起点={a + 200:.1f} 步距={b:.2f} 内点={inl}")
assert inl >= 10
no_y = [a + b / 2 + i * b for i in range(10)]
print(f"  行中心: {[round(y + 200) for y in no_y]}")
student_no_grid = {
    "origin_x": no_x[0], "origin_y": no_y[0] + 200,
    "step_x": no_x[1] - no_x[0], "step_y": b,
    "radius": 8.5, "rows": 10, "cols": 9,
    "value_axis": "rows", "value_labels": [str(i) for i in range(10)],
    "page": "front",
}

# ================= 选择题区 =================
proj = red[196:600, 90:715].sum(axis=1)
seg = segs_1d(proj, 25)
row_ys = cluster([c for c, w in seg], tol=6)
print(f"\n选择题行 {len(row_ys)} 个: {[round(c + 196) for c in row_ys]}")
assert len(row_ys) == 20, f"应20行, 实际{len(row_ys)}"
row_ys = [c + 196 for c in row_ys]
d = np.diff(row_ys)
brk = np.where(d > np.median(d) * 1.8)[0]
bands = np.split(np.array(row_ys), brk + 1)
print(f"  {len(bands)} 条带: 行数 {[len(x) for x in bands]}, y0 {[round(x[0]) for x in bands]}")
assert len(bands) == 4 and all(len(x) == 5 for x in bands)

choice_blocks = []
for band in bands:
    reg = red[int(band[0] - 9):int(band[-1] + 9), 60:730]
    seg = segs_1d(reg.sum(axis=0), 8)
    xs = cluster([c for c, w in seg], tol=8)
    xs = [c + 60 for c in xs]
    dd = np.diff(xs)
    brk = np.where(dd > np.median(dd) * 1.7)[0]
    xblocks = np.split(np.array(xs), brk + 1)
    print(f"  带 y={band[0]:.0f}: {len(xblocks)} 块 列数 {[len(x) for x in xblocks]} "
          f"块x0 {[round(x[0]) for x in xblocks]}")
    for xb in xblocks:
        assert len(xb) == 4, f"题块应4列, 实际{len(xb)}: {xb}"
        inl, ax, bx = fit_uniform(xb, 4, tol=6)
        choice_blocks.append({
            "origin_x": ax, "origin_y": float(band[0]),
            "step_x": bx, "step_y": float(np.median(np.diff(band))),
            "radius": 8.5, "rows": 5, "cols": 4,
            "options": ["A", "B", "C", "D"],
            "value_labels": ["A", "B", "C", "D"],
            "page": "front"})
choice_blocks.sort(key=lambda g: (g["origin_y"], g["origin_x"]))
assert len(choice_blocks) == 10
print(f"选择题 10 块 OK；第10块(46-50) x0={choice_blocks[-1]['origin_x']:.0f}")

# ================= 分数条 =================
def build_strip(ya, yb, tag):
    proj = red[ya:yb, 30:1240].sum(axis=1)
    seg = segs_1d(proj, 20)
    y0 = seg[0][0] + ya
    print(f"\n{tag}: y带 {[(round(c + ya), w) for c, w in seg]}")
    reg = red[int(y0 - 11):int(y0 + 11), 30:1240]
    seg = segs_1d(reg.sum(axis=0), 10)
    xs = [c + 30 for c, w in seg]
    inl, a, b = fit_uniform(xs, 26, tol=7)
    print(f"  {tag}: 候选峰 {len(xs)} 个, 拟合26格 起点={a:.1f} 步距={b:.2f} 内点={inl}")
    assert inl >= 24, f"{tag} 内点不足"
    return {"origin_x": a, "origin_y": float(y0), "step_x": b, "step_y": 0.0,
            "radius": 9.0, "rows": 1, "cols": 26, "value_axis": "cols",
            "value_labels": [str(v) for v in range(25, -1, -1)],
            "page": "front"}

strip1 = build_strip(615, 700, "分数条1")
strip2 = build_strip(1120, 1205, "分数条2")
assert abs(strip1["step_x"] - strip2["step_x"]) < 1.5

# ================= 黑色答题区外框 =================
dark = (omr.to_gray(img) < 140).astype(np.uint8)
col_hit = dark[600:1750].sum(axis=0)
fc = [x for x in range(40, 1240) if col_hit[x] > 900]
row_hit = dark[:, 90:1180].sum(axis=1)
fr = [y for y in range(580, H) if row_hit[y] > 800]
print(f"\n黑框竖线 x: {fc}")
print(f"黑框横线 y: {fr}")
fx1, fx2 = min(fc), max(fc)
fy2 = max(fr)

# ================= 组装模板 =================
t = tmpl.new_template("通用课时练习卡")
t["dpi"] = 300
t["pages"] = ["front"]
t["grids"]["student_no"] = student_no_grid
t["grids"]["choices"] = choice_blocks
t["sub_score_grids"]["主观1"] = strip1
t["sub_score_grids"]["主观2"] = strip2
t["essay_regions"]["主观1"] = {
    "rect": [(fx1 + 8) / W, (strip1["origin_y"] + 24) / H,
             (fx2 - 8) / W, (strip2["origin_y"] - 24) / H],
    "max_score": 25, "answer": "", "page": "front"}
t["essay_regions"]["主观2"] = {
    "rect": [(fx1 + 8) / W, (strip2["origin_y"] + 24) / H,
             (fx2 - 8) / W, (fy2 - 45) / H],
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
for blk in t["grids"]["choices"]:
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
    cv2.putText(vis, sid, (int(x1 * W) + 4, int(y1 * H) + 26),
                cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255, 0, 255), 2)
omr.save_image(OUT + "/tpl_overlay.png", vis)
print(f"叠加验证图: {OUT}\\tpl_overlay.png")

# ================= 合成涂点端到端验证 =================
TEST_STU = "000000057"[:9]
TEST_CHOICES = {1: "A", 2: "B", 7: "C", 15: "D", 31: "A", 46: "B", 50: "D"}
TEST_SUB = {"主观1": 12, "主观2": 25}
test = img.copy()

def fill(x, y, r):
    cv2.circle(test, (int(x), int(y)), int(r * 0.8), (40, 40, 40), -1)

g = student_no_grid
for col, ch in enumerate(TEST_STU):
    fill(g["origin_x"] * W + col * g["step_x"] * W,
         g["origin_y"] * H + int(ch) * g["step_y"] * H,
         g["radius"] * min(W, H))
for bi, blk in enumerate(choice_blocks):
    for i in range(5):
        opt = TEST_CHOICES.get(bi * 5 + i + 1)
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
print(f"考号: 期望 {TEST_STU}  识别 {got_stu}  {'✓' if got_stu == TEST_STU else '✗'}")
miss = {q: o for q, o in TEST_CHOICES.items() if got_choices.get(q) != o}
print(f"选择题: 期望 {TEST_CHOICES}")
print(f"        识别 {got_choices}  {'✓' if not miss else '✗ 错: ' + str(miss)}")
print(f"主观分: 期望 {TEST_SUB}  识别 {got_sub}  "
      f"{'✓' if all(got_sub[k] == v for k, v in TEST_SUB.items()) else '✗'}")
