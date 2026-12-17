# -*- coding: utf-8 -*-
"""在摆正的彩色扫描件上用红色掩码重新测量「通用课时练习卡(新版)」所有网格，
生成模板 templates/通用课时练习卡_v2.json，并做涂点回读验证。

版式（2026-10 新版，已逐区目视确认）：
  考号   9列×10行（左对齐，粉底列 2/4/6/8，列距≈141 行距≈69）
  选择题 45题 = 3带 × 3块 × 5题 × 4选项
  分数条 2条 × 26格，**25 在左 → 0 在右**（旧卡相反）

测量：红掩码(R-B>45 找考号括号框 / >30 找选项字母与分数格)。
粉底列红强度高 → 考号区用「框形连通域 + 聚类拟合」而不是投影。
"""
import os
import sys
import json
import numpy as np
import cv2

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app import omr, template as tmpl

img = omr.load_image(os.path.join(ROOT, "output", "实卡_彩色对齐.png"))
H, W = img.shape[:2]
b, g, r = cv2.split(img)
diff = r.astype(np.int16) - b.astype(np.int16)


def red_mask(th):
    return ((diff > th) & (r > 130)).astype(np.uint8)


def cluster1d(vals, expect, tol, label):
    v = sorted(vals)
    groups, cur = [], [v[0]]
    for x in v[1:]:
        if x - cur[-1] <= tol:
            cur.append(x)
        else:
            groups.append(cur)
            cur = [x]
    groups.append(cur)
    assert len(groups) == expect, (
        f"{label}: 期望{expect}组，得到{len(groups)}: {[[round(x) for x in gp] for gp in groups]}")
    return [float(np.mean(gp)) for gp in groups]


# ---------------- 考号区：框形连通域 → 9列×10行 ----------------
FG45 = red_mask(45)
sub = FG45[400:1350, 2050:3560]
n, lab, stats, cent = cv2.connectedComponentsWithStats(sub, 8)
boxes = []
for i in range(1, n):
    x, y, w, h, a = stats[i]
    if 60 <= w <= 125 and 28 <= h <= 60 and 600 <= a <= 3200:
        boxes.append((cent[i][0] + 2050, cent[i][1] + 400))
assert len(boxes) >= 30, f"考号括号框太少: {len(boxes)}"
xs = cluster1d([x for x, y in boxes], 9, 40, "考号列")
ys = cluster1d([y for x, y in boxes], 10, 30, "考号行")
no_c0, no_dx = xs[0], (xs[-1] - xs[0]) / 8
no_r0, no_dy = ys[0], (ys[-1] - ys[0]) / 9
print("考号 列中心:", [round(c) for c in xs], "列距 %.1f" % no_dx)
print("考号 行中心:", [round(v) for v in ys], "行距 %.1f" % no_dy)

# ---------------- 选择题：红掩码投影 → 15行 × 3带 × 3块×4选项 ----------------
FG30 = red_mask(30)

def proj_peaks(mask, x1, y1, x2, y2, axis, min_count=3, gap=8, min_width=0):
    sub = mask[y1:y2, x1:x2]
    proj = (sub > 0).sum(axis=0) if axis == "x" else (sub > 0).sum(axis=1)
    idx = np.where(proj >= min_count)[0]
    if len(idx) == 0:
        return []
    groups, cur = [], [idx[0]]
    for i in idx[1:]:
        if i - cur[-1] <= gap:
            cur.append(i)
        else:
            groups.append(cur)
            cur = [i]
    groups.append(cur)
    off = x1 if axis == "x" else y1
    # min_width：过滤细线（带框横线宽 2~3px，字母/数字行高 40px+）
    return [float(np.mean(gp)) + off for gp in groups
            if gp[-1] - gp[0] + 1 >= min_width]

ch_rows = proj_peaks(FG30, 230, 550, 2150, 1750, "y", min_count=25, gap=10,
                     min_width=30)
assert len(ch_rows) == 15, f"选择题行期望15，得到{len(ch_rows)}: {[round(v) for v in ch_rows]}"
row_vals = np.array(ch_rows)
bands, cur = [], [row_vals[0]]
for v in row_vals[1:]:
    if v - cur[-1] < 70:
        cur.append(v)
    else:
        bands.append(cur)
        cur = [v]
bands.append(cur)
assert len(bands) == 3 and all(len(b) == 5 for b in bands), "带划分异常"

band_blocks = []
for bi, band in enumerate(bands):
    col_samples = []
    for ry in band:
        ps = proj_peaks(FG30, 230, int(ry - 20), 2100, int(ry + 20), "x",
                        min_count=3, gap=10, min_width=25)
        if len(ps) == 12:
            col_samples.append(ps)
    assert len(col_samples) >= 3, f"带{bi+1}: 仅{len(col_samples)}/5行可用"
    xs12 = np.median(np.array(col_samples), axis=0).tolist()
    blocks, cur = [], [xs12[0]]
    for v in xs12[1:]:
        if v - cur[-1] < 120:
            cur.append(v)
        else:
            blocks.append(cur)
            cur = [v]
    blocks.append(cur)
    assert len(blocks) == 3 and all(len(b) == 4 for b in blocks), f"带{bi+1} 块划分异常"
    band_blocks.append(blocks)
    print(f"带{bi+1} 选项中心x:", [[round(v) for v in blk] for blk in blocks],
          f"（{len(col_samples)}/5 行可用）")

ch_grid_blocks = []
for bi, band in enumerate(bands):
    for blk_x in band_blocks[bi]:
        ch_grid_blocks.append({
            "origin_x": float(blk_x[0]), "origin_y": float(band[0]),
            "step_x": float((blk_x[-1] - blk_x[0]) / 3),
            "step_y": float((band[-1] - band[0]) / 4),
            "radius": 24.0, "rows": 5, "cols": 4,
            "options": ["A", "B", "C", "D"],
            "value_labels": ["A", "B", "C", "D"], "page": "front",
            "_pixel_mode": True,
        })
ch_grid_blocks.sort(key=lambda g_: (g_["origin_y"], g_["origin_x"]))

# ---------------- 分数条：2 条 × 26 格（25 左 → 0 右） ----------------
def strip_measure(yc, label):
    # 分数条红印刷较淡且碎：行带内闭运算合并后按框形连通域计数，缺失格等距补齐
    sub = FG30[yc - 15:yc + 15, 200:3450]
    sub = cv2.morphologyEx(sub, cv2.MORPH_CLOSE,
                           cv2.getStructuringElement(cv2.MORPH_RECT, (11, 11)))
    n, lab, stats, cent = cv2.connectedComponentsWithStats(sub, 8)
    comps = sorted(cent[i][0] + 200 for i in range(1, n)
                   if stats[i][4] >= 300 and 30 <= stats[i][2] <= 140)
    assert 22 <= len(comps) <= 26, f"{label}: 仅{len(comps)}块"
    if len(comps) < 26:
        diffs = np.diff(comps)
        pitch = float(np.median([d for d in diffs if d < np.median(diffs) * 1.6]))
        xs, cur = [comps[0]], comps[0]
        for c in comps[1:]:
            while c - cur > pitch * 1.6:
                cur += pitch
                xs.append(cur)
            xs.append(c)
            cur = c
        while len(xs) < 26:
            cur += pitch
            xs.append(cur)
        xs = xs[:26]
    else:
        xs = comps
    print(f"{label}: y={yc} 首格x={xs[0]:.0f} 末格x={xs[-1]:.0f} "
          f"间距={(xs[-1]-xs[0])/25:.1f}（缺失格已等距补齐）")
    return xs, yc

xs1, y1c = strip_measure(1850, "条1")
xs2, y2c = strip_measure(3330, "条2")

def make_strip(xs, yc):
    return {
        "origin_x": float(xs[0]), "origin_y": float(yc),
        "step_x": float((xs[-1] - xs[0]) / 25), "step_y": 0.0,
        "radius": 26.0, "rows": 1, "cols": 26,
        "value_axis": "cols",
        "value_labels": [str(v) for v in range(25, -1, -1)],  # 25 在左 → 0 在右
        "page": "front", "_pixel_mode": True,
    }

# ---------------- 组装模板 ----------------
t = tmpl.new_template("通用课时练习卡_v2")
t["grids"]["student_no"] = {
    "origin_x": float(no_c0), "origin_y": float(no_r0),
    "step_x": float(no_dx), "step_y": float(no_dy),
    "radius": 30.0, "rows": 10, "cols": 9,
    "value_axis": "rows", "value_labels": [str(i) for i in range(10)],
    "page": "front", "_pixel_mode": True,
}
t["grids"]["choices"] = ch_grid_blocks
t["sub_score_grids"]["主观1"] = make_strip(xs1, y1c)
t["sub_score_grids"]["主观2"] = make_strip(xs2, y2c)
t["score_scheme"].update({
    "objective_per_question": 1.0, "objective_points": {},
    "subjective_max": {"主观1": 25, "主观2": 25},
    "full_score": 45 + 50, "subjective_mode": "omr",
})
tmpl.normalize_pixel_grids(t, W, H)
out = os.path.join(ROOT, "templates", "通用课时练习卡_v2.json")
tmpl.save_template(t, out)
print("模板已保存:", out)

# ---------------- 回读验证：在真实彩色扫描图上程序化涂点 ----------------
t2 = json.loads(json.dumps(t))
def fill(grid, row, col):
    cx = (grid["origin_x"] + col * grid["step_x"]) * W
    cy = (grid["origin_y"] + row * grid["step_y"]) * H
    cv2.circle(img, (int(round(cx)), int(round(cy))), 20, (30, 30, 30), -1)

for col_i, ch in enumerate("000642339"):
    fill(t2["grids"]["student_no"], int(ch), col_i)
plan = {1: "A", 15: "D", 23: "B", 45: "C"}
for q, ans in plan.items():
    blk, row_in = divmod(q - 1, 5)
    fill(t2["grids"]["choices"][blk], row_in, "ABCD".index(ans))
fill(t2["sub_score_grids"]["主观1"], 0, 0)    # 最左格 = 25 分
fill(t2["sub_score_grids"]["主观2"], 0, 25)   # 最右格 = 0 分

ver_path = os.path.join(ROOT, "output", "实卡_v2_涂点验证.png")
omr.save_image(ver_path, img)
# 验证图已是"对齐后"基准：关闭 auto_align 避免二次扭曲（真实扫描不受影响）
tchk = json.loads(json.dumps(t))
tchk["auto_align"] = False
res = omr.recognize_card(omr.load_image(ver_path), tchk, page_name="v2验证")
print("回读 考号:", res["student_no"], "(期望 000642339)")
for q, ans in plan.items():
    got = res["choices"].get(q)
    print(f"回读 第{q}题: {got} (期望 {ans})", "✅" if got == ans else "❌")
print("回读 主观1:", res["sub_scores"].get("主观1"), "(期望 25)")
print("回读 主观2:", res["sub_scores"].get("主观2"), "(期望 0)")
ok = (res["student_no"] == "000642339"
      and all(res["choices"].get(q) == a for q, a in plan.items())
      and res["sub_scores"].get("主观1") == 25 and res["sub_scores"].get("主观2") == 0)
print("✅ 新模板回读验证通过" if ok else "❌ 回读有误")
