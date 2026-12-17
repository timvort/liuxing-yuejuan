# -*- coding: utf-8 -*-
"""英语课时练习卡（双面）建模板脚本 —— 按 v2 模板同一套标准：
红掩码 + 连通域中心 + 等距拟合，全部测在 align_card 对齐后的图上
（与 recognize_card 的归一化基准一致）。
版式（第一面实测）：考号 9列x10行(0上9下, 隔列粉底)；选择题 55 题 =
3 横带(3,4,4 块)x每块5题，36-40 题为 7 选项(A-G)其余 4 选项；
两条分数条：15-0(16格,右上) 与 25-0(26格,填空行下)；书面表达手写区。
用法：
  python output/build_english_tpl.py measure   # 只测第一面并画叠加
  python output/build_english_tpl.py finish    # 正反面齐后落盘模板
"""
import sys
import os
import datetime
import numpy as np
import cv2

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app import omr, image_prep  # noqa: E402

SIDE1 = os.path.join(ROOT, "scans", "英语模板", "side1", "page_001.jpg")
SIDE2 = os.path.join(ROOT, "scans", "英语模板", "side2", "page_001.jpg")
WORK = os.path.join(ROOT, "scans", "英语模板")


def load_aligned(path):
    """与生产识别一致的预处理链：提亮 → 纸张比例自纠 → 外框透视对齐。"""
    img = omr.load_image(path)
    img, _ = image_prep.ensure_paper_bright(img)
    img = image_prep.normalize_paper_aspect(img)
    aligned, found, info = omr.align_card(img, return_info=True)
    assert found, "外框未检出: %s" % info
    return aligned, info


def red_mask(img, th=25):
    R = img[:, :, 2].astype(int)
    G = img[:, :, 1].astype(int)
    B = img[:, :, 0].astype(int)
    return ((R - G > th) & (R - B > th)).astype(np.uint8)


def box_centers(red_src, win):
    """窗口内红印刷框形连通域的中心与尺寸。"""
    x1, y1, x2, y2 = win
    m = red_src[y1:y2, x1:x2]
    n, _, stats, cents = cv2.connectedComponentsWithStats(m, connectivity=8)
    out = []
    for i in range(1, n):
        x, y, w, h, area = stats[i]
        if 24 <= w <= 130 and 18 <= h <= 110 and area >= 60:
            cx, cy = cents[i]
            out.append((cx + x1, cy + y1, w, h))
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


def fit_axis(centers, n_expected, tol):
    """对一轴的中心聚类，并断言数目；返回聚类中心列表。"""
    cs = cluster(centers, tol)
    assert len(cs) == n_expected, "聚类得 %d 组, 应 %d: %s" % (
        len(cs), n_expected, ["%.1f" % c for c in cs])
    return cs


def make_grid(cxs, cys, sizes, labels, value_axis, page="front"):
    """由中心序列构造网格 dict（归一化）。"""
    W, H = IMG_W, IMG_H
    scale = min(W, H)
    step_x = (cxs[-1] - cxs[0]) / (len(cxs) - 1) / W if len(cxs) > 1 else 0.0
    step_y = (cys[-1] - cys[0]) / (len(cys) - 1) / H if len(cys) > 1 else 0.0
    box_w = float(np.median([s[0] for s in sizes]))
    box_h = float(np.median([s[1] for s in sizes]))
    r_px = 0.42 * min(box_w, box_h)
    r_px = min(r_px, 0.30 * max(step_x * W, 1), 0.42 * max(step_y * H, 1))
    return {
        "origin_x": cxs[0] / W, "origin_y": cys[0] / H,
        "step_x": step_x, "step_y": step_y,
        "radius": r_px / scale,
        "rows": len(cys), "cols": len(cxs),
        "value_axis": value_axis, "value_labels": list(labels),
        "page": page,
    }


def fit_strip(aligned, red, yband, xwin, n_cells, th_frac=0.35):
    """分数条测量：黑色分隔线（细、共享边、个别印淡）→ 列投影出候选线，
    RANSAC 等距拟合出 n_cells+1 条线；行中心与格高由暗行投影给出。
    th_frac: 列投影的行数阈值比例。默认 0.35；双次对齐的背面用 0.60
    （拉伸后格内红色分数字形 ~55 行也会过 0.35 阈值混进候选，分隔线
    ~76 行，0.60 才能把字形剔掉）。
    返回 (格中心x列表, 行中心y, 格高px)。"""
    H, W = aligned.shape[:2]
    g = omr.to_gray(aligned)
    ya, yb = int(yband[0] * H), int(yband[1] * H)
    x1, x2 = int(xwin[0] * W), int(xwin[1] * W)
    dark = (g[ya:yb, x1:x2] < 185).astype(np.uint8)
    proj = dark.sum(axis=0)
    th = int((yb - ya) * th_frac)
    cands, i = [], 0
    above = proj >= th
    while i < len(above):
        if above[i]:
            j = i
            while j + 1 < len(above) and above[j + 1]:
                j += 1
            cands.append((i + j) / 2.0 + x1)
            i = j + 1
        else:
            i += 1
    assert len(cands) >= 2, "分隔线候选只有 %d (%d格条)" % (len(cands), n_cells)
    # 先两两定间距（等距 = 跨 n_cells 格），再对每个「候选线×格序」假设重锚，
    # 缺线（印淡）时锚点不能默认在候选线上。
    # 节距假设补充：右端线被图边裁掉（双次对齐的背面条）时不存在
    # "恰好相距 n_cells 格"的候选对——相邻候选间距是节距整数倍（缺1线=2x），
    # 取最小间距簇的中位数作为节距假设兜底。
    spans = []
    for a_i in range(len(cands)):
        for b_i in range(a_i + 1, len(cands)):
            span = (cands[b_i] - cands[a_i]) / n_cells
            if 80 <= span <= 160:
                spans.append(span)
    if len(cands) >= 2:
        gaps = sorted(cands[i + 1] - cands[i] for i in range(len(cands) - 1))
        unit = [g for g in gaps if g <= gaps[0] * 1.25]
        if len(unit) >= 2:
            spans.append(float(np.median(unit)))
    best = None
    for span in spans:
        for c in cands:
            for k0 in range(n_cells + 1):
                x0 = c - k0 * span
                if not (x1 - 15 <= x0
                        and x0 + n_cells * span <= x2 + 15):
                    continue
                inl = sum(1 for k in range(n_cells + 1)
                          for cc in cands
                          if abs(cc - (x0 + k * span)) <= 4)
                if best is None or inl > best[0]:
                    best = (inl, x0, span)
    assert best and best[0] >= max(4, n_cells // 2), \
        "分隔线拟合失败: %s" % (best,)
    _, x0, span = best
    lines = [x0 + k * span for k in range(n_cells + 1)]
    # 分隔线命中统计（叠加重核的机器版）：每条拟合线应贴近某条原始候选线
    # （≤4px 与 RANSAC inlier 同口径）；印淡缺线允许，但过半必须命中
    ldev = [min(abs(cc - lx) for cc in cands) for lx in lines]
    n_hit = sum(1 for d in ldev if d <= 4)
    assert n_hit >= (n_cells + 1) * 55 // 100, \
        "分隔线命中 %d/%d" % (n_hit, n_cells + 1)
    dev_hit = max(d for d in ldev if d <= 4)
    print("    分隔线命中 %d/%d (≤4px), 命中残差最大 %.1fpx, "
          "缺线%d条(印淡), RANSAC内点%d"
          % (n_hit, n_cells + 1, dev_hit, n_cells + 1 - n_hit, best[0]))
    cxs = [(lines[k] + lines[k + 1]) / 2.0 for k in range(n_cells)]
    # 行中心与格高：暗行投影（横线较淡，阈值放宽；找不到就按格距兜底）
    rowproj = (g[ya:yb, x1:x2] < 205).astype(np.uint8).sum(axis=1)
    rows = [i for i, v in enumerate(rowproj) if v > (x2 - x1) * 0.25]
    span_px = span
    if len(rows) >= 2:
        top, bot = rows[0], rows[-1]
        cy = (top + bot) / 2.0 + ya
        cell_h = max(bot - top, 0.55 * span_px)
    else:
        cy = (ya + yb) / 2.0
        cell_h = 0.6 * span_px
    return cxs, cy, cell_h


def strip_grid(cxs, cy, cell_h, labels, page="front"):
    W, H = IMG_W, IMG_H
    scale = min(W, H)
    step_x = (cxs[-1] - cxs[0]) / (len(cxs) - 1) / W
    r_px = min(0.42 * cell_h, 0.30 * step_x * W)
    return {
        "origin_x": cxs[0] / W, "origin_y": cy / H,
        "step_x": step_x, "step_y": 0.0,
        "radius": r_px / scale,
        "rows": 1, "cols": len(cxs),
        "value_axis": "cols", "value_labels": list(labels),
        "page": page,
    }


def struct_bands(aligned, th=200, min_frac=0.01, xwin=(0.05, 0.95)):
    """低阈值结构行段（写作线/分数条/底bar），归一化 y 区间列表。
    叠加重核与 essay_regions 边界校正的实测依据（红线在灰度图里太淡，
    用 200 低阈值 + 1% 覆盖率抓写作线/分数条/底部条码 bar）。"""
    H, W = aligned.shape[:2]
    g = omr.to_gray(aligned)
    x1, x2 = int(xwin[0] * W), int(xwin[1] * W)
    prof = (g[:, x1:x2] < th).mean(axis=1)
    rows = [i for i, v in enumerate(prof) if v > min_frac]
    bands = []
    for y in rows:
        if bands and y - bands[-1][1] <= 8:
            bands[-1][1] = y
        else:
            bands.append([y, y])
    return [(a / H, b / H, float(prof[a:b + 1].max())) for a, b in bands]


def band_at(bands, y, hint):
    """包含 y 的结构段（找不到即断言失败）。"""
    for a, b, pk in bands:
        if a - 0.002 <= y <= b + 0.002:
            return a, b, pk
    raise AssertionError("结构段未找到: %s @y=%.3f of %s" % (hint, y, bands))


def verify_essay_rects(aligned1, aligned2, tpl):
    """essay_regions 边界实测校验：三块手写区必须落在
    （上方分数条下沿, 底部bar上沿）之间，不许吞条码 bar / 分数条。"""
    b1 = struct_bands(aligned1)
    b2 = struct_bands(aligned2)
    _, y15b, _ = band_at(b1, 0.436, "正面15分条")     # 条身中心
    y25a, _, _ = band_at(b1, 0.535, "正面25分条")
    _, y25b, _ = band_at(b1, 0.535, "正面25分条")
    bars1 = [bd for bd in b1 if bd[0] > 0.90 and bd[2] > 0.1]
    assert bars1, "正面底部bar未检出"
    ybar1 = bars1[0][0]
    bars2 = [bd for bd in b2 if bd[0] > 0.90 and bd[2] > 0.1]
    assert bars2, "背面底部bar未检出"
    _, ysb, _ = band_at(b2, 0.070, "背面25分条")
    ybar2 = bars2[0][0]
    r1 = tpl["essay_regions"]["主观1"]["rect"]
    r2 = tpl["essay_regions"]["主观2"]["rect"]
    r3 = tpl["essay_regions"]["主观3"]["rect"]
    assert y15b < r1[1] < r1[3] < y25a, "主观1越界: %s vs 条(%.4f,%.4f)" % (r1, y15b, y25a)
    assert y25b < r2[1] < r2[3] < ybar1, "主观2越界: %s vs (%.4f,%.4f)" % (r2, y25b, ybar1)
    assert ysb < r3[1] < r3[3] < ybar2, "主观3越界: %s vs (%.4f,%.4f)" % (r3, ysb, ybar2)
    print("essay边界实测: 15条底%.4f<主观1<25条顶%.4f; 25条底%.4f<主观2<底bar%.4f; "
          "背条底%.4f<主观3<底bar%.4f — 全部合规"
          % (y15b, y25a, y25b, ybar1, ysb, ybar2))


def build_front(aligned):
    """测量第一面：考号 + 选择题 55 + 两条分数条。返回 (tpl, overlay诊断)。"""
    H, W = aligned.shape[:2]
    # 20：本张卡选择题部分框线印得淡（11-15 块 C 列外框断成碎片，
    # 25 阈值下最大碎片宽 22px < 连通域宽度下限会整列漏检）
    red25 = red_mask(aligned, 20)
    red45 = red_mask(aligned, 45)   # 高阈值：考号区隔列粉底(淡红)在 45 下消失

    # ---- 考号区（右上；数字框行 y≈0.088H~0.242H）----
    # 双掩码联合取证：@20 看得到强红列（隔列粉底外的 5 列）全部 10 行，
    # @45 粉底消失后能捞出粉底列下半部的框；两者并集 = 9 列全有锚。
    # 单用 @45 会被碎片假簇坑（实测 566/624 两个单成员簇冒充行，
    # 所幸格子只取首末簇；联合聚类行簇干净均匀 69-75px）。
    no_win = (int(0.59 * W), int(0.085 * H), int(0.99 * W), int(0.245 * H))
    cs = box_centers(red25, no_win) + box_centers(red45, no_win)
    cxs = fit_axis([c[0] for c in cs], 9, 30)
    cys = fit_axis([c[1] for c in cs], 10, 20)
    g_no = make_grid(cxs, cys, cs, [str(d) for d in range(10)], "rows")
    # 等距校验：每列/行中心与等距预测的偏差应远小于步距（实测 2.8/2.3px）
    fit = np.linspace(cxs[0], cxs[-1], 9)
    dev_x = float(np.abs(np.array(cxs) - fit).max())
    fit = np.linspace(cys[0], cys[-1], 10)
    dev_y = float(np.abs(np.array(cys) - fit).max())
    # 格心↔连通域中心残差（叠加重核的机器版）：强红列应全部命中；
    # 粉底列上半部两掩码都取不到 CC 属已知盲区，覆盖率按 ≥72/90 把关
    pts = np.array([(c[0], c[1]) for c in cs], float)
    devs = [float(np.min(np.hypot(pts[:, 0] - x, pts[:, 1] - y)))
            for y in cys for x in cxs]
    n_cov = sum(1 for d in devs if d <= 15)
    assert dev_x <= 8 and dev_y <= 8, "考号等距偏差 %.1f/%.1fpx" % (dev_x, dev_y)
    assert n_cov >= 72, "考号格心覆盖 %d/90" % n_cov
    print("考号: 9列x10行, 列距%.1fpx 行距%.1fpx, 等距偏差%.1f/%.1fpx, "
          "格心覆盖%d/90(残差≤15px, 盲区=粉底列上半), CC=%d"
          % (g_no["step_x"] * W, g_no["step_y"] * H, dev_x, dev_y,
             n_cov, len(cs)))

    # ---- 选择题区（三横带；行距~60px 带间距~105px）----
    # 考号区与带1在 y 上共存，但 x 分离——按考号实测边界精确抠掉考号矩形
    red_c = red25.copy()
    y_lo = int(cys[0] - 0.5 * g_no["step_y"] * H) - 4
    y_hi = int(cys[-1] + 0.5 * g_no["step_y"] * H) + 4
    x_lo = int(cxs[0] - 0.5 * g_no["step_x"] * W) - 4
    x_hi = int(cxs[-1] + 0.5 * g_no["step_x"] * W) + 4
    red_c[max(0, y_lo):y_hi + 1, max(0, x_lo):x_hi + 1] = 0
    ch_win = (int(0.02 * W), int(0.13 * H), int(0.99 * W), int(0.42 * H))
    cs = box_centers(red_c, ch_win)
    # 按行的 y 中心聚类到题行，再按行间距分带（带间 105px > 85 > 带内 60px）
    rows_y = cluster([c[1] for c in cs], 25)
    assert len(rows_y) == 15, "题行 %d, 应 15" % len(rows_y)
    bands = [[rows_y[0]]]
    for y in rows_y[1:]:
        if y - bands[-1][-1] > 85:
            bands.append([])
        bands[-1].append(y)
    assert [len(b) for b in bands] == [5, 5, 5], "带内行数 %s" % [len(b) for b in bands]

    blocks = []   # (带序, 块内 x 序, 选项数)
    for bi, band in enumerate(bands):
        sel = [c for c in cs if any(abs(c[1] - y) <= 25 for y in band)]
        colx = cluster([c[0] for c in sel], 40)
        # 选项列 = 中心彼此间距 ~102px；相邻列距 > 2.2 倍中位列距即新块
        gaps = [colx[i + 1] - colx[i] for i in range(len(colx) - 1)]
        pitch = float(np.median([g for g in gaps if g < 200]))
        blocks_x, cur = [], [colx[0]]
        for i, g in enumerate(gaps):
            if g > 2.2 * pitch:
                blocks_x.append(cur)
                cur = []
            cur.append(colx[i + 1])
        blocks_x.append(cur)
        print("带%d: 选项列 %d 个 -> %d 块 (各块列数 %s), 列距 %.1fpx"
              % (bi + 1, len(colx), len(blocks_x),
                 [len(b) for b in blocks_x], pitch))
        for bx in blocks_x:
            opts = len(bx)
            assert opts in (4, 7), "块选项数 %d" % opts
            blk_cs = [c for c in sel if any(abs(c[0] - x) <= 40 for x in bx)]
            bxs = fit_axis([c[0] for c in blk_cs], opts, 30)
            bys = fit_axis([c[1] for c in blk_cs], 5, 20)
            # 格心残差（叠加重核的机器版）：覆盖格到最近实测 CC 的距离
            # 应远小于列距；淡印格（11-15 块 C 列断框）无 CC 属已知盲区，
            # 格位由同行同列其余簇锚定的等距格补齐，覆盖率 ≥80% 把关
            bpts = np.array([(c[0], c[1]) for c in blk_cs], float)
            bdev = [float(np.min(np.hypot(bpts[:, 0] - x,
                                          bpts[:, 1] - y)))
                    for y in bys for x in bxs]
            n_cov = sum(1 for d in bdev if d <= 0.25 * pitch)
            dev_max = max(d for d in bdev if d <= 0.25 * pitch)
            assert n_cov >= len(bdev) * 4 / 5, "块覆盖 %d/%d" % (n_cov, len(bdev))
            print("  块(5行x%d列): 格心覆盖%d/%d, 覆盖内残差最大%.1fpx (列距%.0fpx)"
                  % (opts, n_cov, len(bdev), dev_max, pitch))
            labels = (["A", "B", "C", "D"] if opts == 4
                      else ["A", "B", "C", "D", "E", "F", "G"])
            g = make_grid(bxs, bys, blk_cs, labels, "rows")
            g["options"] = list(labels)   # 与通用答题卡.json 同构
            blocks.append(g)

    # ---- 分数条（黑色细线格 + 格内小红号码框；号码太碎、格线共享边，
    #      连通域都不适用 → 黑分隔线 RANSAC 等距拟合）----
    # 15 分条：11 格、1.5 分一档（语法填空 10 题 x1.5），位于非选择题框右上
    cxs, cy, cell_h = fit_strip(aligned, red25, (0.424, 0.448),
                                (0.45, 0.95), 11)
    g15 = strip_grid(cxs, cy, cell_h,
                     ["15", "13.5", "12", "10.5", "9", "7.5",
                      "6", "4.5", "3", "1.5", "0"])
    print("15分条: 11格(1.5分档), 格距%.1fpx 格高%.0fpx 首格x=%.0f"
          % (g15["step_x"] * W, cell_h, cxs[0]))

    # 25 分条：26 格整数（书面表达），在 61-65 填空行与书面表达之间
    cxs, cy, cell_h = fit_strip(aligned, red25, (0.522, 0.548),
                                (0.02, 0.99), 26)
    g25 = strip_grid(cxs, cy, cell_h,
                     [str(v) for v in range(25, -1, -1)])
    print("25分条: 26格, 格距%.1fpx 格高%.0fpx 首格x=%.0f"
          % (g25["step_x"] * W, cell_h, cxs[0]))

    tpl = {
        "name": "英语答题卡",
        "created": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "dpi": 300, "auto_align": True,
        "pages": ["front"],
        "grids": {
            "student_no": g_no,
            "choices": blocks,
        },
        "sub_score_grids": {"主观1": g15, "主观2": g25},
        "essay_regions": {},   # 落盘前补（需对齐图坐标）
        "score_scheme": {
            "objective_per_question": 1.0,
            "objective_points": {},
            "subjective_max": {"主观1": 15, "主观2": 25},
            "full_score": 55 + 15 + 25,
            "subjective_mode": "omr",
        },
    }
    diag = {"aligned": aligned, "red": red25}
    return tpl, diag


def draw_overlay(aligned, tpl, out_path, page="front"):
    """网格叠加图：绿=选择题/考号, 蓝=分数条, 红字=推算题号, 紫框=手写区。
    page="back" 时只画背面分数条；背面作文区坐标是外层单次对齐基准、
    与双次对齐图不同帧，不画（另存主观3_essay_crop.jpg 供核对）。"""
    vis = aligned.copy()
    H, W = vis.shape[:2]
    scale = min(W, H)
    qno = 1
    from app.omr import _sort_blocks_yx
    if page == "front":
        for g in _sort_blocks_yx(tpl["grids"]["choices"]):
            for i in range(g["rows"]):
                for j in range(g["cols"]):
                    cx = (g["origin_x"] + j * g["step_x"]) * W
                    cy = (g["origin_y"] + i * g["step_y"]) * H
                    r = g["radius"] * scale
                    cv2.circle(vis, (int(cx), int(cy)), int(r), (0, 200, 0), 2)
                cv2.putText(vis, str(qno + i),
                            (int((g["origin_x"] - 0.03) * W),
                             int((g["origin_y"] + i * g["step_y"]) * H)),
                            cv2.FONT_HERSHEY_SIMPLEX, 1.1, (0, 0, 255), 2)
            qno += g["rows"]
        g = tpl["grids"]["student_no"]
        for i in range(g["rows"]):
            for j in range(g["cols"]):
                cx = (g["origin_x"] + j * g["step_x"]) * W
                cy = (g["origin_y"] + i * g["step_y"]) * H
                cv2.circle(vis, (int(cx), int(cy)), int(g["radius"] * scale),
                           (0, 200, 0), 2)
    for sid, g in tpl["sub_score_grids"].items():
        if g.get("page", "front") != page:
            continue
        for j in range(g["cols"]):
            cx = (g["origin_x"] + j * g["step_x"]) * W
            cy = (g["origin_y"] + g.get("step_y", 0) * 0) * H
            cv2.circle(vis, (int(cx), int(cy)), int(g["radius"] * scale),
                       (255, 120, 0), 2)
        cv2.putText(vis, sid, (int(g["origin_x"] * W),
                               int((g["origin_y"] - 0.02) * H)),
                    cv2.FONT_HERSHEY_SIMPLEX, 1.2, (255, 120, 0), 2)
    if page == "front":
        for reg in tpl.get("essay_regions", {}).values():
            if reg.get("page", "front") != "front":
                continue
            x1, y1, x2, y2 = [int(v * (W if i % 2 == 0 else H))
                              for i, v in enumerate(reg["rect"])]
            cv2.rectangle(vis, (x1, y1), (x2, y2), (255, 0, 255), 3)
    s = 1400.0 / max(H, W)
    prev = cv2.resize(vis, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    cv2.imencode(".jpg", prev, [cv2.IMWRITE_JPEG_QUALITY, 92])[1].tofile(out_path)
    return out_path


def build_back(aligned2):
    """测量第二面（物理位=外层单次对齐坐标）：一条 25-0 分数条 + 大作文区。
    注意：这里测的是"卡片上的物理位置"，供涂卡模拟/作文截图参考；
    落盘模板里的分数条网格用 build_back_grid（双次对齐坐标，见其注释）。"""
    H, W = aligned2.shape[:2]
    red = red_mask(aligned2, 20)
    cxs, cy, cell_h = fit_strip(aligned2, red, (0.056, 0.084),
                                (0.02, 0.99), 26)
    g25b = strip_grid(cxs, cy, cell_h,
                      [str(v) for v in range(25, -1, -1)], page="back")
    print("背面25分条(物理位): 26格, 格距%.1fpx 格高%.0fpx 首格x=%.0f y=%.4fH"
          % (g25b["step_x"] * W, cell_h, cxs[0], g25b["origin_y"]))
    return g25b


def build_back_grid(aligned2):
    """第二面分数条模板网格 —— 双次对齐坐标（生产识别实际基准）。

    recognize_card_pair 对背面图会做两次 align_card：外层把纸张铺满，
    内层（recognize_card 入口，先 bright→GaussianBlur 再对齐）在这张
    "纸边即图边"的图上会把卡面大块的作文区印刷框当成"卡"再做一次透视
    （实测 3609x5000 → ~3609x5220，横向拉伸 14%）。omr.py 不可改，
    模板层解法=背面分数条网格直接测在复刻生产管线（bright→blur→align）
    的双次对齐图上（等效"按印刷框配准"，对纸张裁切差异反而更稳）。
    已知代价：分数条最右端（"0"分格中心在框线外 ~36px）会被裁掉——
    涂 0 分与空白同样读 None+flags 人工处理。
    作文截图（llm 模式）用的是外层图，essay_regions.主观3 仍是单次坐标
    ——两套坐标不可混用。"""
    from app import image_prep
    bl = aligned2
    if omr.DENOISE_SIGMA > 0:
        bl = cv2.GaussianBlur(bl, omr.DENOISE_KSIZE, omr.DENOISE_SIGMA)
    bl = image_prep.ensure_paper_bright(bl)[0]
    a2, found2, info2 = omr.align_card(bl, return_info=True)
    assert found2, "背面二次对齐失败: %s" % info2
    H, W = a2.shape[:2]
    print("back 2nd align(生产内层复刻): %dx%d" % (W, H))
    red = red_mask(a2, 20)
    # xwin 从 0 起：条与装饰框齐边，双次对齐后第 0 根分隔线贴图左缘（x≈2）
    cxs, cy, cell_h = fit_strip(a2, red, (0.014, 0.034),
                                (0.0, 0.995), 26, th_frac=0.60)
    g = strip_grid(cxs, cy, cell_h,
                   [str(v) for v in range(25, -1, -1)], page="back")
    print("背面25分条(模板/双次对齐): 26格, 格距%.1fpx 格高%.0fpx "
          "首格x=%.0f 末格x=%.0f y=%.4fH"
          % (g["step_x"] * W, cell_h, cxs[0], cxs[-1], g["origin_y"]))
    return g, a2


IMG_W = IMG_H = 0


def main():
    global IMG_W, IMG_H
    mode = sys.argv[1] if len(sys.argv) > 1 else "measure"
    aligned1, info1 = load_aligned(SIDE1)
    IMG_W, IMG_H = aligned1.shape[1], aligned1.shape[0]
    print("front aligned: %dx%d %s" % (IMG_W, IMG_H, info1))
    tpl, _ = build_front(aligned1)
    # 题号推演：必须与 _sort_blocks_yx 展平结果一致（1..55）
    from app.omr import _sort_blocks_yx
    order = _sort_blocks_yx(tpl["grids"]["choices"])
    nums, q = [], 1
    for g in order:
        nums.append((q, q + g["rows"] - 1))
        q += g["rows"]
    print("块序题号:", nums, " 共", q - 1, "题")
    assert nums[0] == (1, 5) and nums[-1] == (51, 55) and q - 1 == 55

    aligned2, info2 = load_aligned(SIDE2)
    print("back aligned: %dx%d %s" % (aligned2.shape[1], aligned2.shape[0], info2))
    build_back(aligned2)          # 物学位（外层单次对齐坐标；涂卡/作文截图基准）
    # 背面模板网格 = 双次对齐坐标（生产识别实际基准）。
    # 实测（2026-10-21，生产调用深度逐构造验证）：recognize_card_pair 对
    # 背面恒做两次 align_card，内层在"纸边即图边"的图上会把卡面装饰框
    # 当卡再透视（近均匀 1.144 缩放）——A 直入/B JPEG/C raw 涂点/D+2°
    # 四种构造全部 warp，仅 D-2° 走 deskew 兜底。因此模板网格必须测在
    # 复刻生产管线（bright→blur→align）的双次对齐图上（等效按印刷框
    # 配准）。罕见 deskew 结局下主观3 读空(None)+flag 人工补分——可见
    # 不错分。essay_regions 仍用外层单次坐标（llm 截图取外层图）。
    g25b, _ = build_back_grid(aligned2)

    tpl["pages"] = ["front", "back"]
    tpl["sub_score_grids"]["主观3"] = g25b
    # 维护注记（防后人把背面网格挪回单次对齐坐标）
    tpl["note_back_page"] = (
        "背面 sub_score_grids=双次对齐坐标：recognize_card_pair 对背面恒两次 "
        "align_card，内层把装饰框当卡再透视(~1.144)，网格必须测在该帧（实测"
        "四种生产构造全部如此；罕见 deskew 结局主观3读None+flag人工补分）。"
        "essay_regions.主观3=外层单次对齐坐标（llm 截图用外层图）。两套坐标"
        "不可混用。详见 output/build_english_tpl.py。")
    # 手写区边界按 struct_bands 实测校正（2026-10-21 复核）：
    # 正面主观2 原rect 0.958、背面主观3 原 0.945 都伸进了底部条码 bar
    # （0.934 起）——收回到 bar 上沿之前；主观1 底边从 0.524 收到 25 分条
    # 顶边线(0.5238)之上；主观2 顶边放到 0.545 完整包含标题行(0.5468~)。
    tpl["essay_regions"] = {
        "主观1": {"rect": [0.062, 0.450, 0.94, 0.522], "page": "front",
                  "max_score": 15, "answer": "",
                  "problem": "语法填空（56-65， 每题1.5分）"},
        "主观2": {"rect": [0.062, 0.545, 0.94, 0.930], "page": "front",
                  "max_score": 25, "answer": "",
                  "problem": "书面表达（应用文写作）"},
        "主观3": {"rect": [0.055, 0.080, 0.94, 0.930], "page": "back",
                  "max_score": 25, "answer": "", "problem": ""},
    }
    tpl["score_scheme"]["subjective_max"] = {"主观1": 15, "主观2": 25, "主观3": 25}
    tpl["score_scheme"]["full_score"] = 55 + 15 + 25 + 25
    verify_essay_rects(aligned1, aligned2, tpl)
    # 对齐图存档（缩到与 overlay 同宽，供人工核对/报告引用）。
    # 两面都是模板同帧（外层单次对齐）；主观3 作文截图另存 crop。
    for tag, im in (("side1_aligned.jpg", aligned1),
                    ("side2_aligned.jpg", aligned2)):
        s = 1400.0 / max(im.shape[0], im.shape[1])
        prev = cv2.resize(im, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
        cv2.imencode(".jpg", prev, [cv2.IMWRITE_JPEG_QUALITY, 92])[1].tofile(
            os.path.join(WORK, tag))
        print("aligned:", os.path.join(WORK, tag))
    crop = omr.crop_region(aligned2, tpl["essay_regions"]["主观3"]["rect"])
    assert crop is not None and crop.size, "主观3 作文截图为空"
    s = 1400.0 / max(crop.shape[:2])
    prev = cv2.resize(crop, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    cv2.imencode(".jpg", prev, [cv2.IMWRITE_JPEG_QUALITY, 92])[1].tofile(
        os.path.join(WORK, "主观3_essay_crop.jpg"))
    print("essay crop:", os.path.join(WORK, "主观3_essay_crop.jpg"))
    ov1 = draw_overlay(aligned1, tpl, os.path.join(WORK, "side1_overlay.jpg"),
                       page="front")
    ov2 = draw_overlay(aligned2, tpl, os.path.join(WORK, "side2_overlay.jpg"),
                       page="back")
    print("overlay:", ov1, "|", ov2)
    if mode == "finish":
        tpl["reg_patch"] = {}
        ok = omr.embed_reg_patch(tpl, omr.to_gray(aligned1))
        print("reg_patch:", ok)
        import json
        out = os.path.join(ROOT, "templates", "英语答题卡.json")
        json.dump(tpl, open(out, "w", encoding="utf-8"),
                  ensure_ascii=False, indent=2)
        import shutil
        shutil.copy2(out, os.path.join(
            ROOT, "dist", "流星阅卷", "data", "templates", "英语答题卡.json"))
        print("saved:", out, "+ dist")
    return tpl


if __name__ == "__main__":
    main()
