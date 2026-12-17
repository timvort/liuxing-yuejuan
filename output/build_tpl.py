# -*- coding: utf-8 -*-
"""为「通用课时练习卡」精确构建模板 + 合成涂点验证识别。

方法：红色印刷在 G 通道是深色空心环，黑色题号数字是实心字形，
find_bubbles 的 is_ring 标志可完美区分两者 → 只保留红框涂点。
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
g_chan = img[:, :, 1]                      # G 通道：红框深、白纸亮
bubbles = omr.find_bubbles(g_chan)
rings = [b for b in bubbles if b[3]]       # is_ring=True：空心红框
print(f"G通道气泡 {len(bubbles)}，其中空心环 {len(rings)}")

pts = np.array([(b[0], b[1]) for b in rings])
rr = np.array([b[2] for b in rings])
print(f"环半径: 中位={np.median(rr):.1f} min={rr.min():.1f} max={rr.max():.1f}")


def cluster_1d(vals, tol):
    s = np.sort(np.array(vals, dtype=float))
    groups = [[s[0]]]
    for v in s[1:]:
        if v - groups[-1][-1] <= tol:
            groups[-1].append(v)
        else:
            groups.append([v])
    return [float(np.mean(g)) for g in groups]


def fit_lattice(sel, tag):
    """对选中的环点拟合均匀行列网格，返回 (row_centers, col_centers)。"""
    ys = cluster_1d(sel[:, 1], tol=9)
    xs = cluster_1d(sel[:, 0], tol=9)
    print(f"  [{tag}] 行中心 {len(ys)} 个: {[round(y) for y in ys]}")
    print(f"  [{tag}] 列中心 {len(xs)} 个: {[round(x) for x in xs]}")
    return ys, xs


# ---------- 分区 ----------
m = {
    "student_no": (pts[:, 0] > 730) & (pts[:, 1] > 140) & (pts[:, 1] < 500),
    "choices":    (pts[:, 0] < 730) & (pts[:, 1] > 140) & (pts[:, 1] < 600),
    "strip1":     (pts[:, 1] >= 600) & (pts[:, 1] < 790),
    "strip2":     (pts[:, 1] >= 1060) & (pts[:, 1] < 1290),
}
for k, v in m.items():
    print(f"区域 {k}: {int(v.sum())} 个环")

# ---------- 考号 ----------
sel = pts[m["student_no"]]
ys, xs = fit_lattice(sel, "考号")
assert len(xs) == 10, f"考号应为10列，实际{len(xs)}"
if len(ys) == 11:      # 首行是空白表头框
    print("  （检测到11行，去掉最上面的空白表头行）")
    ys = ys[1:]
assert len(ys) == 10, f"考号应为10行候选值，实际{len(ys)}"
dy = np.median(np.diff(ys)); dx = np.median(np.diff(xs))
r_no = float(np.median(rr[m["student_no"]]))
student_no_grid = {
    "origin_x": float(xs[0]), "origin_y": float(ys[0]),
    "step_x": float(dx), "step_y": float(dy),
    "radius": r_no, "rows": 10, "cols": 10,
    "value_axis": "rows", "value_labels": [str(i) for i in range(10)],
    "page": "front",
}

# ---------- 选择题（4 条横带 × 3 竖块，最后 1 块） ----------
sel = pts[m["choices"]]
ys_all = cluster_1d(sel[:, 1], tol=9)
print(f"\n选择题区行中心 {len(ys_all)} 个（应=20）")
assert len(ys_all) == 20, f"选择题应为20行，实际{len(ys_all)}"
# 按行距切 4 条带（带内行距 ~22，带间隙更大）
row_gaps = np.diff(ys_all)
band_break = np.where(row_gaps > dy * 1.8)[0]
bands = np.split(np.array(ys_all), band_break + 1)
print(f"切分出 {len(bands)} 条带: {[len(b) for b in bands]}")
assert len(bands) == 4 and all(len(b) == 5 for b in bands)

choice_blocks = []
for band in bands:
    band_pts = sel[(sel[:, 1] > band[0] - 12) & (sel[:, 1] < band[-1] + 12)]
    xs_all = cluster_1d(band_pts[:, 0], tol=9)
    col_gaps = np.diff(xs_all)
    blk_break = np.where(col_gaps > dx * 1.8)[0]
    xblocks = np.split(np.array(xs_all), blk_break + 1)
    print(f"  带 y={band[0]:.0f}: {len(xblocks)} 个题块，每块列数 {[len(xb) for xb in xblocks]}")
    for xb in xblocks:
        assert len(xb) == 4, f"题块应4列(A-D)，实际{len(xb)}: {xb}"
        choice_blocks.append({
            "origin_x": float(xb[0]), "origin_y": float(band[0]),
            "step_x": float(np.median(np.diff(xb))),
            "step_y": float(np.median(np.diff(band))),
            "radius": float(np.median(rr[m["choices"]])),
            "rows": 5, "cols": 4,
            "options": ["A", "B", "C", "D"],
            "value_labels": ["A", "B", "C", "D"],
            "page": "front",
        })
choice_blocks.sort(key=lambda b: (b["origin_y"], b["origin_x"]))
print(f"选择题共 {len(choice_blocks)} 块（应=10）")
assert len(choice_blocks) == 10

# ---------- 分数条 ----------
def build_strip(sel_pts, tag):
    ys, xs = fit_lattice(sel_pts, tag)
    assert len(ys) == 1, f"{tag}应为单行，实际{len(ys)}行"
    assert len(xs) == 26, f"{tag}应为26格(0-25)，实际{len(xs)}"
    r = float(np.median([b[2] for b in rings
                         if ys[0] - 10 < b[1] < ys[0] + 10]))
    return {
        "origin_x": float(xs[0]), "origin_y": float(ys[0]),
        "step_x": float(np.median(np.diff(xs))), "step_y": 0.0,
        "radius": r, "rows": 1, "cols": 26,
        "value_axis": "cols",
        # 卡上从左到右印的是 25..0（递减），标签必须反向对应！
        "value_labels": [str(v) for v in range(25, -1, -1)],
        "page": "front",
    }

strip1 = build_strip(pts[m["strip1"]], "分数条1")
strip2 = build_strip(pts[m["strip2"]], "分数条2")

# ---------- 组装模板 ----------
t = tmpl.new_template("通用课时练习卡")
t["dpi"] = 300
t["pages"] = ["front"]
t["grids"]["student_no"] = student_no_grid
t["grids"]["choices"] = choice_blocks
t["sub_score_grids"]["主观1"] = strip1
t["sub_score_grids"]["主观2"] = strip2
# 手写主观题答题区（LLM 批改用）：分数条下方到下一条分数条/卡底
strip1_bottom = strip1["origin_y"] * H + 30
strip2_top = strip2["origin_y"] * H - 40
strip2_bottom = strip2["origin_y"] * H + 30
t["essay_regions"]["主观1"] = {
    "rect": [70 / W, strip1_bottom / H, 1195 / W, strip2_top / H],
    "max_score": 25, "answer": "", "page": "front"}
t["essay_regions"]["主观2"] = {
    "rect": [70 / W, strip2_bottom / H, 1195 / W, 1700 / H],
    "max_score": 25, "answer": "", "page": "front"}
t["score_scheme"]["subjective_mode"] = "llm"
t["score_scheme"]["subjective_max"] = {"主观1": 25, "主观2": 25}
t["score_scheme"]["objective_per_question"] = 1.0

tmpl.normalize_pixel_grids(t, W, H)
out_json = r"C:\Users\Tim\Desktop\脚本\本地阅卷\templates\通用课时练习卡.json"
tmpl.save_template(t, out_json)
print(f"\n模板已保存: {out_json}")

# ---------- 叠加验证图 ----------
vis = img.copy()
for gx, block in (("考号", student_no_grid),):
    ox, oy = block["origin_x"] * W, block["origin_y"] * H
    sx, sy = block["step_x"] * W, block["step_y"] * H
    r = block["radius"] * min(W, H)
    for j in range(block["cols"]):
        for i in range(block["rows"]):
            cv2.circle(vis, (int(ox + j * sx), int(oy + i * sy)), int(r) + 3,
                       (255, 0, 0), 1)
for bi, block in enumerate(choice_blocks):
    ox, oy = block["origin_x"] * W, block["origin_y"] * H
    sx, sy = block["step_x"] * W, block["step_y"] * H
    r = block["radius"] * min(W, H)
    for i in range(block["rows"]):
        for j in range(block["cols"]):
            cv2.circle(vis, (int(ox + j * sx), int(oy + i * sy)), int(r) + 3,
                       (0, 180, 0), 1)
for sid in ("主观1", "主观2"):
    b = t["sub_score_grids"][sid]
    ox, oy = b["origin_x"] * W, b["origin_y"] * H
    sx = b["step_x"] * W
    r = b["radius"] * min(W, H)
    for j in range(b["cols"]):
        cv2.circle(vis, (int(ox + j * sx), int(oy)), int(r) + 3, (0, 0, 255), 1)
    cv2.putText(vis, sid, (int(ox) - 10, int(oy) - 16),
                cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 255), 2)
for sid, reg in t["essay_regions"].items():
    x1, y1, x2, y2 = reg["rect"]
    cv2.rectangle(vis, (int(x1 * W), int(y1 * H)), (int(x2 * W), int(y2 * H)),
                  (255, 0, 255), 2)
    cv2.putText(vis, sid, (int(x1 * W) + 4, int(y1 * H) + 20),
                cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 0, 255), 2)
omr.save_image(OUT + "/tpl_overlay.png", vis)
print(f"叠加验证图: {OUT}\\tpl_overlay.png")

# ---------- 合成涂点端到端验证 ----------
TEST_STU = "0057"
TEST_CHOICES = {1: "A", 2: "B", 7: "C", 15: "D", 46: "A", 50: "D"}
TEST_SUB = {"主观1": 12, "主观2": 25}
test = img.copy()

def fill(gx, gy, r):
    cv2.circle(test, (int(gx), int(gy)), int(r * 0.7), (30, 30, 30), -1)

b = student_no_grid
ox, oy = b["origin_x"] * W, b["origin_y"] * H
sx, sy, r = b["step_x"] * W, b["step_y"] * H, b["radius"] * min(W, H)
for col, ch in enumerate(TEST_STU.zfill(10)):
    fill(ox + col * sx, oy + int(ch) * sy, r)
for bi, q in enumerate(range(1, 51)):
    block = choice_blocks[bi // 5]
    row_i = bi % 5
    opt = TEST_CHOICES.get(q)
    if opt:
        j = "ABCD".index(opt)
        ox, oy = block["origin_x"] * W, block["origin_y"] * H
        sx, sy, r = block["step_x"] * W, block["step_y"] * H, block["radius"] * min(W, H)
        fill(ox + j * sx, oy + row_i * sy, r)
for sid, score in TEST_SUB.items():
    b = t["sub_score_grids"][sid]
    ox, oy = b["origin_x"] * W, b["origin_y"] * H
    sx, r = b["step_x"] * W, b["radius"] * min(W, H)
    j = b["value_labels"].index(str(score))
    fill(ox + j * sx, oy, r)
omr.save_image(OUT + "/tpl_test_filled.png", test)

gray_test = omr.to_gray(test)
stu, _ = omr.read_digits_grid(gray_test, t["grids"]["student_no"])
got_stu = "".join(c["value"] for c in stu if c["value"] is not None)
qno = 1
got_choices = {}
for block in t["grids"]["choices"]:
    rows_res, _ = omr.read_options_grid(gray_test, block)
    for i, row in enumerate(rows_res):
        if row["best"] is not None:
            got_choices[qno + i] = block["options"][row["best"]]
    qno += len(rows_res)
got_sub = {}
for sid in ("主观1", "主观2"):
    cols_res, _ = omr.read_digits_grid(gray_test, t["sub_score_grids"][sid])
    digits = "".join(c["value"] for c in cols_res if c["value"] is not None)
    got_sub[sid] = int(digits) if digits else None

print("\n===== 端到端识别验证 =====")
print(f"考号: 期望 {TEST_STU.zfill(10)} 识别 {got_stu}  {'✓' if got_stu == TEST_STU.zfill(10) else '✗'}")
ok_c = all(got_choices.get(q) == o for q, o in TEST_CHOICES.items())
print(f"选择题: 期望 {TEST_CHOICES} 识别 {got_choices}  {'✓' if ok_c else '✗'}")
ok_s = all(got_sub[k] == v for k, v in TEST_SUB.items())
print(f"主观分: 期望 {TEST_SUB} 识别 {got_sub}  {'✓' if ok_s else '✗'}")
