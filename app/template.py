# -*- coding: utf-8 -*-
"""
template.py — 答题卡模板：定义、自动检测、保存/加载

模板用「归一化坐标」（0~1，相对图像宽高）记录各涂点区域，不同 DPI 通用。
一条模板 = 一张答题卡版式的完整描述：
  - 考号数字网格
  - 选择题选项网格
  - 若干主观题分数数字网格
  - 计分方案（各题分值、主观题满分）

自动检测：`auto_detect_grids()` 找出图上的气泡并聚成矩形网格，
校准界面基于检测结果让用户指定每个网格的用途。
"""
import os
import json
import datetime
import numpy as np

DEFAULT_OPTIONS = ["A", "B", "C", "D", "E", "F", "G"]
DEFAULT_DIGITS = ["0", "1", "2", "3", "4", "5", "6", "7", "8", "9"]


def new_template(name="未命名答题卡"):
    return {
        "name": name,
        "created": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "dpi": 300,
        "auto_align": True,
        "pages": ["front"],     # 声明几面：["front"] 或 ["front","back"]
        "grids": {},          # {"student_no": ..., "choices": ...}（每条可带 "page":"front"）
        "sub_score_grids": {},  # {"主观1": {...}, ...}（涂卡型主观分）
        "essay_regions": {},    # 手写型主观题区域：{"主观1":{rect,max_score,answer,page}}
        "score_scheme": {
            "objective_per_question": 1.0,  # 每题分值（可统一）
            "objective_points": {},         # 题号->分值（可选，覆盖默认）
            "subjective_max": {},           # 大题id -> 满分（涂卡+手写统一来源）
            "full_score": None,
            "subjective_mode": "omr",       # 主观题方式默认：none/omr/llm
        },
    }


def save_template(t, path):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(t, f, ensure_ascii=False, indent=2)


def load_template(path):
    """读模板。支持本程序 .json/.txt（UTF-8 或 GBK 编码的 JSON）；若内容是
    阅卷精灵导出格式则自动转换后返回（不落盘）。"""
    with open(path, "rb") as f:
        raw = f.read()
    obj = None
    for enc in ("utf-8-sig", "gbk"):
        try:
            obj = json.loads(raw.decode(enc))
            break
        except Exception:
            continue
    if obj is None:
        raise ValueError(f"无法解析模板文件（不是有效的 JSON）：{path}")
    if (isinstance(obj, list) and obj and isinstance(obj[0], dict)
            and "Context" in obj[0]):
        from .yjjl_import import import_yjjl
        t, _info = import_yjjl(path, out_path=None, save=False)
        return t
    return obj


def list_templates(templates_dir):
    if not os.path.isdir(templates_dir):
        return []
    out = []
    for fn in sorted(os.listdir(templates_dir)):
        if fn.endswith((".json", ".txt")):
            out.append((fn, os.path.join(templates_dir, fn)))
    return out


def import_template_file(path, templates_dir):
    """「导入模板…」按钮：把模板文件导入模板库。
    阅卷精灵导出格式自动转换；本程序 .json/.txt 直接入库（统一存为 .txt，
    内容是 UTF-8 JSON，记事本可直接查看）。返回 (模板 dict, 已保存路径)。"""
    templates_dir = os.path.abspath(templates_dir)
    src = os.path.abspath(path)
    stem = os.path.splitext(os.path.basename(src))[0]
    if stem.endswith(".txt"):
        stem = stem[:-4]
    with open(src, "rb") as f:
        raw = f.read()
    obj = None
    for enc in ("utf-8-sig", "gbk"):
        try:
            obj = json.loads(raw.decode(enc))
            break
        except Exception:
            continue
    if obj is None:
        raise ValueError("无法解析模板文件（不是有效的 JSON）")
    is_yjjl = (isinstance(obj, list) and obj and isinstance(obj[0], dict)
               and "Context" in obj[0])
    if is_yjjl:
        from .yjjl_import import import_yjjl
        dest = _unique_path(templates_dir, stem)
        t, _info = import_yjjl(src, out_path=dest, name=stem)
        return t, dest
    t = obj
    if os.path.dirname(src) == templates_dir:
        return t, src                      # 已在模板库里，无需复制
    dest = _unique_path(templates_dir, stem)
    save_template(t, dest)
    return t, dest


def _unique_path(templates_dir, stem):
    dest = os.path.join(templates_dir, stem + ".txt")
    n = 2
    while os.path.exists(dest):
        dest = os.path.join(templates_dir, f"{stem}_{n}.txt")
        n += 1
    return dest


# ---------------- 网格自动检测 ----------------

def _cluster_1d(values, tol):
    """把一维坐标按间距聚类：相邻差 <= tol 归为一组，返回每组的均值列表（排序后）。"""
    if len(values) == 0:
        return []
    s = np.sort(np.array(values, dtype=float))
    groups = [[s[0]]]
    for v in s[1:]:
        if v - groups[-1][-1] <= tol:
            groups[-1].append(v)
        else:
            groups.append([v])
    return [float(np.mean(g)) for g in groups]


def _filter_bubbles_by_radius(bubbles):
    """过滤掉半径过小的噪声（如数字/字母的小圆圈），只保留实际气泡/方括号。
    策略：取半径 >= 中位半径 * 0.5 的气泡。用中位（而非最大）作基准，
    避免大圆气泡把方括号（enclosing circle 半径较小）误杀。"""
    if not bubbles:
        return bubbles
    radii = sorted(b[2] for b in bubbles)
    med_r = radii[len(radii) // 2]
    threshold = med_r * 0.5
    return [b for b in bubbles if b[2] >= threshold]


def _split_runs(vals, ratio=1.2):
    """把排好序的一维坐标按「大间距」切成若干段（行/列断档）。"""
    if len(vals) <= 1:
        return [list(vals)]
    gaps = [vals[i + 1] - vals[i] for i in range(len(vals) - 1)]
    med = float(np.median(gaps))
    runs = [[vals[0]]]
    for i, g in enumerate(gaps):
        if med > 0 and g > ratio * med:
            runs.append([vals[i + 1]])
        else:
            runs[-1].append(vals[i + 1])
    return runs


def _pitch(vals):
    """一维坐标的典型间距（中位）。"""
    if len(vals) < 2:
        return 0.0
    return float(np.median([vals[i + 1] - vals[i]
                            for i in range(len(vals) - 1)]))


def _fill_slots(vals):
    """补齐等距序列里缺失的坐标（浅印漏检造成的空档）。
    若某相邻间距是最小间距的 2~4 倍，按最小间距插值。"""
    vals = sorted(vals)
    if len(vals) < 2:
        return vals
    gaps = sorted(vals[i + 1] - vals[i] for i in range(len(vals) - 1))
    gaps = [d for d in gaps if d > 0]
    if not gaps:
        return vals
    k = max(1, len(gaps) // 3)
    base = float(np.median(gaps[:k]))
    out = [vals[0]]
    for i in range(1, len(vals)):
        gap = vals[i] - out[-1]
        n = int(round(gap / base)) if base > 0 else 1
        if 2 <= n <= 4 and gap > 1.6 * base:
            step = gap / n
            for _ in range(1, n):
                out.append(out[-1] + step)
        out.append(vals[i])
    return out


def _find_bubble_cells(gray):
    """圆形气泡卡兜底：把圆涂点转成等价的「框」参与同一套聚类。
    只在印刷框检测不足时启用（方框卡走 find_cell_boxes，结果不受影响）。"""
    from .omr import find_bubbles
    bubbles = find_bubbles(gray)
    if not bubbles:
        return []
    radii = sorted(b[2] for b in bubbles)
    med_r = radii[len(radii) // 2]
    cells = []
    for b in bubbles:
        cx, cy, r = float(b[0]), float(b[1]), float(b[2])
        if r < med_r * 0.4:
            continue
        cells.append((cx, cy, 2.0 * r, 2.0 * r))
    return cells


def find_cell_boxes(gray):
    """检测答题框（[A] 这类空心印刷框或涂满的框都算，不依赖填涂状态）。
    自适应阈值 → 3×3 闭运算 → 轮廓 → 尺寸/长宽比/填充度过滤 → 去重。
    返回 [(cx, cy, w, h), ...]（像素）。"""
    import cv2
    h, w = gray.shape
    block = max(25, (w // 40) | 1)
    th = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                               cv2.THRESH_BINARY_INV, block, 10)
    th = cv2.morphologyEx(
        th, cv2.MORPH_CLOSE,
        cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3)))
    contours, hier = cv2.findContours(th, cv2.RETR_CCOMP,
                                      cv2.CHAIN_APPROX_SIMPLE)
    cands = []
    for i, c in enumerate(contours):
        if hier[0][i][3] != -1:      # 只要最外层轮廓，不要框内笔画/字母
            continue
        x, y, cw, ch = cv2.boundingRect(c)
        if cw < 8 or ch < 10:
            continue
        if not (w * 0.004 <= cw <= w * 0.030):
            continue
        if not (h * 0.005 <= ch <= h * 0.045):
            continue
        ar = max(cw, ch) / float(min(cw, ch))
        if not (0.75 <= ar <= 2.5):
            continue
        ext = cv2.contourArea(c) / float(cw * ch)
        if ext < 0.78:               # 印刷框 >0.85；数字/字母笔画 0.3~0.7
            continue
        cands.append((x + cw / 2.0, y + ch / 2.0, cw, ch))
    if not cands:
        return []
    med_w = float(np.median([c[2] for c in cands]))
    med_h = float(np.median([c[3] for c in cands]))
    tol = 0.4 * min(med_w, med_h)
    cands.sort(key=lambda c: -(c[2] * c[3]))
    kept = []
    for c in cands:
        if all(abs(c[0] - k[0]) > tol or abs(c[1] - k[1]) > tol for k in kept):
            kept.append(c)
    return kept


def auto_detect_grids(gray, max_grids=30):
    """
    自动把图上的答题框聚成矩形网格（考号区/选择题块/分数条一次全部找出）。

    流程：
      1) find_cell_boxes 找出所有印刷答题框
      2) 按 x 聚成竖列，列内按 y 断档切成若干「竖串」
      3) 竖串之间按行对齐 + 行距一致用并查集合并成块
      4) 块内再按列距大断档切成独立网格（一行排多块）
      5) 单独扫横向分数条（一行 ≥8 框的连续串）
    检测只依赖印刷框，空白卡/已涂卡都能找到；浅印漏检的行列按等距插值补齐。

    返回 [ {'rows','cols','origin','step','radius'}, ... ]（像素坐标）
    """
    cells = find_cell_boxes(gray)
    if len(cells) < 12:
        # 圆气泡卡（自印/合成卡常见）没有 [A] 方框，用气泡检测兜底
        cells = cells + _find_bubble_cells(gray)
    if len(cells) < 12:
        return []
    med_w = float(np.median([c[2] for c in cells]))
    med_h = float(np.median([c[3] for c in cells]))
    tol_x = 0.5 * med_w
    tol_y = 0.5 * med_h

    # ---- 1. 按列聚类，列内按 y 断档切竖串 ----
    xs = _cluster_1d([c[0] for c in cells], tol_x)
    cols = {}
    for cx, cy, cw, ch in cells:
        xi = int(np.argmin([abs(cx - v) for v in xs]))
        if abs(cx - xs[xi]) <= 0.75 * med_w:
            cols.setdefault(xi, []).append((cx, cy))

    runs = []
    for xi, pts in cols.items():
        ys = _cluster_1d([p[1] for p in pts], tol_y)
        for run in _split_runs(ys, 1.2):
            if len(run) >= 3:
                runs.append({'xi': xi,
                             'x': float(np.mean([p[0] for p in pts])),
                             'ys': run, 'pitch': _pitch(run)})

    # ---- 2. 行对齐 + 行距一致的竖串合并成块 ----
    n = len(runs)
    parent = list(range(n))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for i in range(n):
        for j in range(i + 1, n):
            ri, rj = runs[i], runs[j]
            p = max(ri['pitch'], rj['pitch'], 1.0)
            if abs(ri['ys'][0] - rj['ys'][0]) > 0.6 * p:
                continue
            if abs(ri['ys'][-1] - rj['ys'][-1]) > 0.6 * p:
                continue
            if ri['pitch'] <= 0 or rj['pitch'] <= 0:
                continue
            ratio = ri['pitch'] / rj['pitch']
            if not (0.8 <= ratio <= 1.25):
                continue
            union(i, j)

    groups = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)

    grids = []
    for members in groups.values():
        members.sort(key=lambda i: runs[i]['x'])
        # 同块相邻列的间距基本一致；某处大断档 = 另一个网格块（一行排多块）
        all_gaps = sorted(runs[members[t + 1]]['x'] - runs[members[t]]['x']
                          for t in range(len(members) - 1))
        kk = max(1, len(all_gaps) // 3) if all_gaps else 0
        base_gap = float(np.median(all_gaps[:kk])) if all_gaps else 0.0
        blocks = [[members[0]]]
        for k in range(1, len(members)):
            xi, xp = runs[members[k]]['x'], runs[members[k - 1]]['x']
            if base_gap and xi - xp > 2.5 * base_gap:
                blocks.append([members[k]])
            else:
                blocks[-1].append(members[k])
        for blk in blocks:
            if len(blk) < 2:
                continue
            ys_all = []
            for i in blk:
                ys_all.extend(runs[i]['ys'])
            ys_all.sort()
            ys = []
            for v in ys_all:
                if not ys or v - ys[-1] > 0.5 * med_h:
                    ys.append(v)
                else:
                    ys[-1] = (ys[-1] + v) / 2.0
            if len(ys) < 2:
                continue
            # 先补齐漏检的行列，再算步距（否则步距会被空档拉大）
            xs_blk = _fill_slots([runs[i]['x'] for i in blk])
            ys = _fill_slots(ys)
            sx = _pitch(xs_blk)
            sy = _pitch(ys)
            if sy < 1.15 * med_h or sx < 1.15 * med_w:
                continue
            # 步距远大于典型答题框尺寸 = 把相邻两块的边缘列硬拼成的假网格
            if sx > 3.0 * med_w or sy > 3.5 * med_h:
                continue
            grids.append(dict(rows=len(ys), cols=len(xs_blk),
                              origin=(xs_blk[0], ys[0]), step=(sx, sy),
                              radius=0.42 * min(sx, sy)))

    # ---- 3. 横向分数条（1 行 ≥8 框的连续串）----
    ys_lines = _cluster_1d([c[1] for c in cells], tol_y)
    strips = []
    for yv in ys_lines:
        row = [c for c in cells if abs(c[1] - yv) <= 0.75 * med_h]
        if len(row) < 8:
            continue
        xcl = _cluster_1d([c[0] for c in row], tol_x)
        for run in _split_runs(xcl, 1.2):
            if len(run) < 8:
                continue
            run = _fill_slots(run)
            pitch = _pitch(run)
            if pitch < 1.15 * med_w:
                continue
            strips.append(dict(rows=1, cols=len(run),
                               origin=(run[0], yv),
                               step=(pitch, med_h),
                               radius=0.42 * min(pitch, med_h)))

    def bbox(g):
        ox, oy = g['origin']
        sx, sy = g['step']
        return (ox - sx / 2, oy - sy / 2,
                ox + sx * (g['cols'] - 1) + sx / 2,
                oy + sy * (g['rows'] - 1) + sy / 2)

    def inter_area(a, b):
        ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
        iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
        return ix * iy

    def b_area(b):
        return max(1.0, (b[2] - b[0]) * (b[3] - b[1]))

    # ---- 4. 分数条与块重叠的去掉（考号的行也可能被扫成长串）----
    grids_b = [(g, bbox(g)) for g in grids]
    for s in strips:
        sb = bbox(s)
        if any(g['rows'] >= 2 and inter_area(sb, gb) > 0 for g, gb in grids_b):
            continue
        grids.append(s)
        grids_b.append((s, sb))

    # ---- 5. 重叠去重（被更大网格覆盖 ≥60% 的小网格 = 误检碎片）----
    grids.sort(key=lambda g: -b_area(bbox(g)))
    kept = []
    for g in grids:
        gb = bbox(g)
        if any(inter_area(gb, bbox(k)) >= 0.6 * b_area(gb) for k in kept):
            continue
        kept.append(g)

    grids = [g for g in kept if (g['rows'] >= 2 and g['cols'] >= 2)
             or (g['rows'] == 1 and g['cols'] >= 8)]
    grids.sort(key=lambda g: (round(g['origin'][1] / (2 * med_h)),
                              g['origin'][0]))
    return grids[:max_grids]


def auto_roles(grids):
    """给检测到的网格猜用途（新建模板时省去一个个手点，错了再改）。
    保守策略：只在有把握时给建议，宁可留空让人工指定——
      - 考号：恰好 10 行（或 10 列）、另一维 6~16 的网格（0~9 一列一格）
      - 选择题：3~8 行、4~5 列、行数≥列数的块，且同形状块占多数；
        选项数只认 4/5，避免把漏检掉一列的 3 列块当成选择题（会少读一个选项）
      - 主观分：1 行 ≥8 列（0~25 分数条）
    返回与 grids 等长的列表，元素为 dict 或 None。"""
    roles = [None] * len(grids)
    used = set()

    cand = []
    for i, g in enumerate(grids):
        r, c = g["rows"], g["cols"]
        if r == 10 and 6 <= c <= 16:
            cand.append((i, c, "rows"))
        elif c == 10 and 6 <= r <= 16:
            cand.append((i, r, "cols"))
    if cand:
        i, _n, axis = max(cand, key=lambda it: it[1])
        roles[i] = {"role": "student_no", "value_axis": axis}
        used.add(i)

    votes = {}
    for i, g in enumerate(grids):
        if i in used:
            continue
        r, c = g["rows"], g["cols"]
        if 3 <= r <= 8 and 4 <= c <= 5 and r >= c:
            votes[(r, c)] = votes.get((r, c), 0) + 1
    if votes:
        shape = max(votes.items(), key=lambda kv: kv[1])[0]
        for i, g in enumerate(grids):
            if i in used:
                continue
            if (g["rows"], g["cols"]) == shape:
                roles[i] = {"role": "choices", "options": shape[1]}

    k = 0
    for i, g in enumerate(grids):
        if roles[i] is not None:
            continue
        # 分数条只认标准 26 格（本批答题卡的 0~25 分数条）；长度不符 = 有漏检，
        # 自动分配会把标签方向标错、分数读错，宁可留给人工指定
        if g["rows"] == 1 and g["cols"] == 26:
            k += 1
            roles[i] = {"role": "sub_score", "name": f"主观{k}"}
    return roles


def pixel_grid_from_def(defn, W, H):
    """模板里的归一化网格定义 → 校准界面的像素网格（显示/编辑用）。"""
    return {
        "origin": (defn.get("origin_x", 0.0) * W, defn.get("origin_y", 0.0) * H),
        "step": (defn.get("step_x", 0.0) * W, defn.get("step_y", 0.0) * H),
        "radius": defn.get("radius", 0.01) * min(W, H),
        "rows": int(defn.get("rows", 1)),
        "cols": int(defn.get("cols", 1)),
    }


def grid_to_normalized(g, W, H):
    """把像素网格定义转成模板用的归一化网格定义。"""
    ox, oy = g["origin"]
    sx, sy = g["step"]
    return {
        "origin_x": round(ox / W, 6),
        "origin_y": round(oy / H, 6),
        "step_x": round(sx / W, 6),
        "step_y": round(sy / H, 6),
        "radius": round(g["radius"] / min(W, H), 6),
        "rows": int(g["rows"]),
        "cols": int(g["cols"]),
    }


def grid_from_two_points(p1, p2, rows, cols):
    """
    手动定义：用户点网格左上角与右下角两个气泡中心，
    按均匀行列展开。
    p1, p2: 像素坐标 (x, y)（左上、右下）
    返回（像素模式）网格定义，保存前需 normalize_pixel_grids。
    """
    x1, y1 = p1
    x2, y2 = p2
    sx = (x2 - x1) / (cols - 1) if cols > 1 else 0
    sy = (y2 - y1) / (rows - 1) if rows > 1 else 0
    r = max(abs(sx), abs(sy)) * 0.32 if (sx or sy) else 1.0
    return {
        "origin_x": x1, "origin_y": y1,
        "step_x": sx, "step_y": sy,
        "radius": r,
        "rows": rows, "cols": cols,
        "_pixel_mode": True,
    }


def rect_from_two_points(p1, p2):
    """拖矩形框选：p1=按下像素，p2=松开像素，返回 _pixel_mode 的 rect dict。
    保存前由 normalize_pixel_grids 统一归一化。用于手写型主观题答题区域。"""
    x1, y1 = min(p1[0], p2[0]), min(p1[1], p2[1])
    x2, y2 = max(p1[0], p2[0]), max(p1[1], p2[1])
    return {"rect": [float(x1), float(y1), float(x2), float(y2)], "_pixel_mode": True}


def normalize_pixel_grids(t, W, H):
    """把模板里所有 _pixel_mode 的网格/矩形区域归一化。
    同时给 grids/sub_score_grids 补 page 字段默认值（front）。
    choices 支持单个网格或多块列表。"""
    def _norm_one(g):
        if g.pop("_pixel_mode", False):
            g["origin_x"] = round(g["origin_x"] / W, 6)
            g["origin_y"] = round(g["origin_y"] / H, 6)
            g["step_x"] = round(g["step_x"] / W, 6)
            g["step_y"] = round(g["step_y"] / H, 6)
            g["radius"] = round(g["radius"] / min(W, H), 6)
        g.setdefault("page", "front")

    for key in list(t.get("grids", {})):
        val = t["grids"].get(key)
        if val is None:
            continue
        if isinstance(val, list):
            for g in val:
                _norm_one(g)
        else:
            _norm_one(val)
    for key in list(t.get("sub_score_grids", {})):
        g = t["sub_score_grids"].get(key)
        if g:
            _norm_one(g)
    # 手写型主观题区域
    for sid, reg in t.get("essay_regions", {}).items():
        if reg.pop("_pixel_mode", False):
            x1, y1, x2, y2 = reg["rect"]
            reg["rect"] = [round(x1 / W, 6), round(y1 / H, 6),
                           round(x2 / W, 6), round(y2 / H, 6)]
        reg.setdefault("page", "front")


# ---------------- 模板内置预览图（仅供编辑时显示，不参与识别）----------------

def embed_preview(t, img, max_w=1100, quality=72):
    """把校准图缩成 JPEG 存进模板的 preview_jpg 字段。
    只用于「编辑模板」时当底图显示，阅卷识别完全不读它，不影响速度。"""
    import cv2
    import base64
    if img is None:
        return False
    h, w = img.shape[:2]
    if w > max_w:
        img = cv2.resize(img, (max_w, int(round(h * max_w / w))),
                         interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, int(quality)])
    if not ok:
        return False
    t["preview_jpg"] = base64.b64encode(buf.tobytes()).decode("ascii")
    return True


def decode_preview(t):
    """取模板内置预览图（BGR）。没有或损坏返回 None。"""
    import cv2
    import base64
    s = t.get("preview_jpg")
    if not s:
        return None
    try:
        buf = np.frombuffer(base64.b64decode(s), dtype=np.uint8)
        return cv2.imdecode(buf, cv2.IMREAD_COLOR)
    except Exception:
        return None
