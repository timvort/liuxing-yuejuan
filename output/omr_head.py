# -*- coding: utf-8 -*-
"""
omr.py — 涂点（OMR）识别引擎

能力：
- 答题卡对齐/纠偏（检测卡片外框，透视校正）
- 气泡检测（圆形轮廓 + 填充率）
- 选项网格识别（每行一题，ABCD… 取填充率最高的选项）
- 数字网格识别（每列一个数位，行方向是 0-9 候选值）
- 调试可视化（把识别结果画回图上，便于人工核对）

坐标约定：模板里所有区域坐标用「归一化坐标」（0~1，相对图像宽高），
这样不同 DPI 的扫描都能用同一套模板。
"""
import os
import json
import datetime
import numpy as np
import cv2

# ---------------- 低置信度兜底常量（v1.14.0） ----------------
# 淡涂"谁黑选谁"的护栏：只对按现有逻辑全部判空的题生效，须同时满足
# 够黑（下限）与黑得明显（相对差+倍数），防止把纸灰/条纹噪声凭空造成答案。
# 取值依据（105819 批实测）：真涂横抹 Q1 best≈0.211 应救；真空题 Q6
# 噪声最大格 0.005 必须不救；两列都蹭墨的 0.08/0.07 组合由相对差拦下。
FALLBACK_ABS_MIN = 0.10    # 兜底下限：best 比例至少这么黑
FALLBACK_REL_DIFF = 0.04   # 相对差：best - second ≥ 此值
FALLBACK_REL_RATIO = 1.6   # 倍数：best ≥ second × 此值（second=0 时只看下限）

# ---------------- 入口抗条纹降噪（v1.15.0） ----------------
# 背景：130711 批 GUI 当场识别（扫描内存原图）与存档 jpg 复跑在 4 页上
# 系统性不一致（存档 jpg 经 JPEG 压缩轻度平滑了竖条纹，反而更稳；
# 实验复现：存档图叠加振幅 10 的竖条纹后，田一言 000642037 → '77733'）。
# 在识别入口做轻度高斯模糊，把内存原图拉到与存档 jpg 同等的噪声水平。
# 5×5/σ0.8 为实测取值（3×3/σ0.6 不足以稳住 130711 剩余两页翻转）：足以抑制条纹高频，又小到不改变正常批次的
# 涂点比例判定（105819 零差异、49 页 A/B 17/7/7+29/2 保持，见交接文档）。
DENOISE_KSIZE = (5, 5)
DENOISE_SIGMA = 0.8

# ---------------- 基础工具 ----------------

def load_image(path):
    img = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise FileNotFoundError(f"无法读取图片：{path}")
    return img


def save_image(path, img):
    ext = os.path.splitext(path)[1] or ".png"
    ok, buf = cv2.imencode(ext, img)
    if not ok:
        raise IOError(f"图片保存失败：{path}")
    buf.tofile(path)


def to_gray(img):
    if img.ndim == 3:
        return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return img


# ---------------- 答题卡对齐 ----------------

def deskew_rotate(img, max_angle=15.0):
    """
    旋转倾斜矫正（透视外框检测失败时的兜底）：
    用霍夫直线估计主导倾斜角，把整页旋转回正。

    参考开源成熟方案（OMRChecker / answer-sheet-scan / PyOMR）：
    倾斜矫正 = 二值化 + 边缘/直线检测估计角度 + 旋转回正。

    返回 (rotated, angle)：angle 为估计的倾斜角（度），接近 0 表示无需矫正。
    """
    gray = to_gray(img)
    h, w = gray.shape
    # 降采样加速（直线角度与分辨率无关）
    work = gray
    scale = 1.0
    if max(h, w) > 1600:
        scale = 1600.0 / max(h, w)
        work = cv2.resize(gray, None, fx=scale, fy=scale,
                          interpolation=cv2.INTER_AREA)

    _, th = cv2.threshold(work, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    # 形态学闭合，把零散笔画连成直线段
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5))
    th = cv2.morphologyEx(th, cv2.MORPH_CLOSE, kernel)

    angles = []
    lines = cv2.HoughLinesP(th, 1, np.pi / 180, threshold=80,
                            minLineLength=work.shape[1] // 8,
                            maxLineGap=15)
    if lines is not None:
        for l in lines:
            l = np.asarray(l).reshape(-1)   # 兼容 OpenCV4 (N,1,4) 与 5.x (N,4)
            x1, y1, x2, y2 = l[:4]
            if abs(x2 - x1) < 5 and abs(y2 - y1) < 5:
                continue
            ang = np.degrees(np.arctan2(y2 - y1, x2 - x1))  # [-180,180]
            ang = ang % 180.0
            if ang > 90:
                ang -= 180.0      # 映射到 [-90,90)
            if ang > 45:
                ang -= 90.0       # 映射到 [-45,45]
            elif ang < -45:
                ang += 90.0
            angles.append(ang)

    if not angles:
        # 直线检测不到：退化为最大轮廓的最小外接矩形角度
        cnts, _ = cv2.findContours(th, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if cnts:
            big = max(cnts, key=cv2.contourArea)
            rect = cv2.minAreaRect(big)
            ang = rect[2]
            angles = [ang if ang <= 45 else ang - 90]
    if not angles:
        return img, 0.0

    angle = float(np.median(angles))
    if abs(angle) < 0.3:
        return img, 0.0
    if abs(angle) > max_angle:
        # 超出可信范围，不矫正（避免方向/角度误判把图转坏）
        return img, 0.0

    M = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), angle, 1.0)
    rotated = cv2.warpAffine(img, M, (w, h), flags=cv2.INTER_LINEAR,
                             borderValue=(255, 255, 255))
    return rotated, float(angle)


def _find_card_quad(gray, min_card_ratio=0.3):
    """
    在灰度图上找卡片/纸张外框四角点（像素坐标）。
    综合 3 种二值化方法取最优，避免拍照图把卡内某个大框误判成外框：
      1) OTSU 反相（适合扫描图：内容为前景）
      2) Canny 边缘 + 膨胀（适合拍照图：纸与桌面有边缘）
      3) OTSU 正相（适合拍照图：纸比背景亮）
    优先取真正的四边形轮廓；面积最大者胜出。
    降采样检测（最长边 1600），坐标按比例放大回原图。
    找不到返回 None。
    """
    H, W = gray.shape
    scale = 1.0
    if max(H, W) > 1600:
        scale = 1600.0 / max(H, W)
    work = cv2.resize(gray, None, fx=scale, fy=scale,
                      interpolation=cv2.INTER_AREA) if scale < 1.0 else gray
    h, w = work.shape
    min_area = w * h * min_card_ratio
    full_area = w * h

    # 图像四周是否是暗色机器底（进纸扫描纸张小于扫描窗口）。暗底时反相/
    # 边缘通道会出现"整图环形"轮廓：外边界=整图、凸四边形、bbox 铺满，
    # 会被下面的捷径误判成"纸张即图像边界"直接返回整图（=放弃矫正），
    # 歪斜内缩的卡按全图模板映射读数全错（2026-10-16 批实踩）。暗底时
    # 禁用该捷径，让环形轮廓被 bbox>=0.98 规则跳过，由纸张通道找真纸边。
    bm = max(3, int(min(h, w) * 0.005))
    border = np.concatenate([work[:bm].ravel(), work[-bm:].ravel(),
                             work[:, :bm].ravel(), work[:, -bm:].ravel()])
    border_dark = float(np.median(border)) < 140

    _, th_inv = cv2.threshold(work, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    edges = cv2.Canny(work, 40, 120)
    edges = cv2.dilate(edges, cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5)))
    # OTSU 正相（纸张通道）：进纸扫描时纸张常比扫描窗口小，四周露出的机器
    # 底色发暗，暗区会糊住 OTSU 反相/边缘通道里的外框轮廓；此时"亮区"就是
    # 纸张本身。闭运算桥接滚轴竖条纹造成的暗缝，把纸张连成一整块。
    # 拍照图白底会把整图判亮 → 该通道的整图轮廓被下面 0.98 规则跳过，
    # 不影响原有两种通道对拍照图的行为。
    th_paper = None
    tval, th_bin = cv2.threshold(work, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    if 40 <= tval <= 230:   # 阈值过偏（图整体近白/近黑）时通道不可信
        th_paper = cv2.morphologyEx(
            th_bin, cv2.MORPH_CLOSE,
            cv2.getStructuringElement(cv2.MORPH_RECT, (31, 31)))

    quads = []   # (area, quad4x2) 真四边形
    boxes = []   # (area, quad4x2) 外接矩形兜底
    channels = [(0, th_inv), (1, edges), (2, th_paper)]
    for ci, th in channels:
        if th is None:
            continue
        contours, _ = cv2.findContours(th, cv2.RETR_EXTERNAL,
                                       cv2.CHAIN_APPROX_SIMPLE)
        for c in contours:
            area = cv2.contourArea(c)
            if area < min_area:
                continue
            x, y, bw, bh = cv2.boundingRect(c)
            peri = cv2.arcLength(c, True)
            quad = cv2.approxPolyDP(c, 0.02 * peri, True)
            if ci == 2:
                # 纸张通道：整图/近整图轮廓是"白底拍照图全亮"的退化情形，
                # 不能当外框（否则歪斜照片失去纠偏机会），直接跳过。
                if bw * bh >= full_area * 0.98:
                    continue
            elif (not border_dark
                    and bw * bh >= full_area * 0.995
                    and len(quad) == 4 and cv2.isContourConvex(quad)):
                # bbox 几乎铺满整图 且 轮廓本身是真四边形 → 纸张即图像边界，
                # 直接返回整图（无需透视变换）。仅对暗景/边缘通道生效，
                # 避免拍照图白色背景铺满时误触发。
                return np.array(
                    [[0, 0], [W, 0], [W, H], [0, H]],
                    dtype=np.float32)
            elif bw * bh >= full_area * 0.98:
                continue

            if len(quad) == 4 and cv2.isContourConvex(quad):
                quads.append((area, quad.reshape(4, 2).astype(np.float32), ci))
            else:
                boxes.append((area, np.array(
                    [[x, y], [x + bw, y], [x + bw, y + bh], [x, y + bh]],
                    dtype=np.float32), ci))
    pool = quads if quads else boxes
    if not pool:
        return None
    # 排除「卡内大框」：真卡片外框之外应基本是空白背景；
    # 若候选四边形外仍有大量前景（文字/气泡/框线），说明它是
    # 卡内某个区域框（如主观题答题区），不是卡片外框，不能用。
    # 校验用各候选自己通道的二值图：纸张通道（亮区找纸）的框外
    # "前景"指框外残留的亮区，四周的暗色机器底不算前景。
    def _outside_ratio(q, ci):
        src = th_paper if ci == 2 else th_inv
        m = np.zeros(src.shape, np.uint8)
        cv2.fillConvexPoly(m, q.astype(np.int32), 255)
        outside = cv2.bitwise_and(src, cv2.bitwise_not(m))
        return cv2.countNonZero(outside) / float(src.size)
    pool = [t for t in pool if _outside_ratio(t[1], t[2]) < 0.012]
    if not pool:
        return None
    best = max(pool, key=lambda t: t[0])[1]
    return best / scale


def align_card(img, target_w=2100, target_h=2970, min_card_ratio=0.3,
               return_info=False):
    """
    检测卡片外框并做透视纠偏（去除歪斜/旋转，保持原尺寸比例，不做缩放，
    这样模板的归一化坐标不会因重映射而偏移）。

    参考开源成熟方案（OMRChecker / answer-sheet-scan）：
    二值化 → 找最大四边形轮廓 → 四角点排序 → 透视变换。
    手机拍照图会综合边缘/亮度多判据，避免把卡内大框误当外框。

    外框检测失败时，自动兜底做「旋转矫正」（deskew_rotate）。

    返回：
        return_info=False -> (aligned, found)
        return_info=True  -> (aligned, found, info)
            info = {"found": bool, "method": "perspective"|"rotate"|"none",
                    "angle": float}
    """
    info = {"found": False, "method": "none", "angle": 0.0}
    gray = to_gray(img)
    H, W = gray.shape
    quad = _find_card_quad(gray, min_card_ratio)
    if quad is not None:
        quad = order_points(quad)

        # 输出尺寸：宽取原图宽，高按纸张实测比例换算。纸张斜放/纸边检测
        # 带误差时，若强行拉回原图尺寸（纸在图里只占一部分、比例不同），
        # 卡面内容会被各向异性拉伸（实测一批横向多压 30%），锚点模板匹配
        # 与气泡圆度全劣化。按 quad 比例输出 → 卡面像素接近正方形。
        # 纸张铺满整图的扫描（quad=整图）算出 out_h=H，行为与旧版一致。
        qw = float(np.mean([np.linalg.norm(quad[1] - quad[0]),
                            np.linalg.norm(quad[2] - quad[3])]))
        qh = float(np.mean([np.linalg.norm(quad[3] - quad[0]),
                            np.linalg.norm(quad[2] - quad[1])]))
        out_h = H
        if qw > 10 and qh > 10:
            r = qh / qw
            if 0.5 <= r <= 2.5:
                out_h = max(int(H * 0.5),
                            min(int(round(W * r)), int(H * 2.5)))
        dst = np.array([[0, 0], [W, 0], [W, out_h], [0, out_h]],
                       dtype=np.float32)
        M = cv2.getPerspectiveTransform(quad, dst)
        aligned = cv2.warpPerspective(
            img, M, (W, out_h), flags=cv2.INTER_LINEAR,
            borderValue=(255, 255, 255))
        info = {"found": True, "method": "perspective", "angle": 0.0}
        return (aligned, True, info) if return_info else (aligned, True)

    # 透视失败：旋转矫正兜底
    rotated, angle = deskew_rotate(img)
    if abs(angle) > 0.3:
        info = {"found": False, "method": "rotate", "angle": angle}
        return (rotated, False, info) if return_info else (rotated, False)
    return (img, False, info) if return_info else (img, False)


def order_points(pts):
    """pts: (4,2) float32，排序为 左上 右上 右下 左下。"""
    pts = pts.reshape(4, 2)
    s = pts.sum(axis=1)
    d = np.diff(pts, axis=1).reshape(-1)
    tl = pts[np.argmin(s)]
    br = pts[np.argmax(s)]
    tr = pts[np.argmin(d)]
    bl = pts[np.argmax(d)]
    return np.array([tl, tr, br, bl], dtype=np.float32)


# ---------------- 气泡检测 ----------------

def find_bubbles(gray, min_radius_px=4, max_radius_px=60):
    """
    检测所有圆形涂点（空圆环 + 涂满的实心圆都算），返回列表：
    [(cx, cy, radius, is_ring, area)]
    用于自动识别网格结构。

    同时用 OTSU 全局阈值 和 自适应高斯阈值 检测，合并去重，
    以兼顾扫描图（光照均匀）和拍照图（光照不均）。
    """
    results = {}  # (int(cx), int(cy)) -> bubble，用于去重

    def _detect(th_img):
        contours, hier = cv2.findContours(th_img, cv2.RETR_CCOMP,
                                          cv2.CHAIN_APPROX_SIMPLE)
        for i, c in enumerate(contours):
            area = cv2.contourArea(c)
            if area < np.pi * min_radius_px ** 2 * 0.6:
                continue
            (x, y), r = cv2.minEnclosingCircle(c)
            if r < min_radius_px or r > max_radius_px:
                continue
            peri = cv2.arcLength(c, True)
            if peri <= 0:
                continue
            circ = 4 * np.pi * area / (peri * peri)
            if circ < 0.42:  # 容忍拍照透视导致的椭圆
                continue
            has_hole = False
            child = hier[0][i][2]
            if child != -1:
                child_area = cv2.contourArea(contours[child])
                if child_area > area * 0.15:
                    has_hole = True
            key = (int(round(x)), int(round(y)))
            # 同位置取圆度更高/面积更大的
            old = results.get(key)
            if old is None or (circ, area) > (old[4], old[5]):
                results[key] = (x, y, r, has_hole, circ, area)

    # 1) OTSU 全局二值（适合扫描图）
    _, th_otsu = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    _detect(th_otsu)
    # 2) 自适应高斯二值（适合拍照图，光照不均）
    block = max(15, (min(gray.shape) // 20) | 1)  # 奇数
    th_adapt = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                     cv2.THRESH_BINARY_INV, block, 10)
    _detect(th_adapt)
    # 3) 形态学闭运算（适合方括号 [A] 等矩形气泡：闭运算填上内部小孔后
    #    变成实心矩形，能被 contour 的 boundingRect 捕获）
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (7, 7))
    th_closed = cv2.morphologyEx(th_otsu, cv2.MORPH_CLOSE, kernel)
    contours, _ = cv2.findContours(th_closed, cv2.RETR_EXTERNAL,
                                   cv2.CHAIN_APPROX_SIMPLE)
    for c in contours:
        area = cv2.contourArea(c)
        if area < 80 or area > 3000:
            continue
        x, y, w, h = cv2.boundingRect(c)
        if w < 8 or h < 8 or w > 50 or h > 50:
            continue
        aspect = max(w, h) / min(w, h)
        if aspect > 2.5:
            continue
        extent = area / (w * h)
        if extent < 0.45:
            continue
        cx = x + w / 2.0
        cy = y + h / 2.0
        r = min(w, h) / 2.0
        key = (int(round(cx)), int(round(cy)))
        # 同位置取更大的
        old = results.get(key)
        if old is None or area > old[5]:
            results[key] = (cx, cy, r, False, 0.0, area)

    out = [(x, y, r, hole, area) for (x, y, r, hole, circ, area) in results.values()]
    # 合并邻近检出：同一物理气泡（尤其方括号 [A]）会被多通道/碎片化
    # 检测成中心略偏移的多个"气泡"（如 [ 竖条、闭运算连接体、] 竖条），
    # 不合并的话聚类时一列会被撑成多列，行列数全错
    if out:
        radii = sorted(b[2] for b in out)
        med_r = radii[len(radii) // 2]
        merge_tol = min(20.0, max(4.0, med_r * 1.2))
        out.sort(key=lambda b: -b[4])  # 面积大的优先保留（完整连接体 > 碎片）
        merged = []
        for b in out:
            for m in merged:
                if abs(b[0] - m[0]) <= merge_tol and abs(b[1] - m[1]) <= merge_tol:
                    break
            else:
                merged.append(b)
        out = merged
    return out


def cluster_grid(points, x_tol_ratio=0.25, y_tol_ratio=0.25):
    """
    把气泡中心点聚类成行列网格。
    points: [(x, y), ...]
    返回 {'rows': [[cols...], ...]} 形式：
    先按 y 聚类成行，行内按 x 排序成列。
    """
    if not points:
        return []
    xs = np.array([p[0] for p in points])
    ys = np.array([p[1] for p in points])
    # 行聚类：按 y 排序，间距大于中位行距的切开
    order = np.argsort(ys)
    rows = []
    cur = [order[0]]
    for o in order[1:]:
        gap = ys[o] - ys[cur[-1]]
        # 参考间距：当前行内点与上一行内点的中位
        if gap > 1.5 * np.median(np.diff(np.sort(ys))) * 1.0 + 1e-6 and gap > 4:
            rows.append(cur)
            cur = [o]
        else:
            cur.append(o)
    rows.append(cur)
    # 每行内按 x 排序
    grid = []
    for row in rows:
        row_pts = sorted(row, key=lambda i: xs[i])
        grid.append([(float(xs[i]), float(ys[i])) for i in row_pts])
    return grid


# ---------------- 模板网格读取 ----------------

def _norm_rect_to_px(rect, W, H):
    """归一化 (x1,y1,x2,y2) -> 像素矩形。rect 可为 4 元组。"""
    x1, y1, x2, y2 = rect
    return (int(round(x1 * W)), int(round(y1 * H)),
            int(round(x2 * W)), int(round(y2 * H)))


def _block_gap_threshold(vals, min_jump=0.10, lo=0.12, hi=0.80,
                         low_frac_min=0.35, high_min=2, smooth=2):
    """从块内全部格子的"暗像素比例"分布推涂点门坎（OMRChecker
    get_global_threshold 的 FIRST LARGE GAP 语义：所有格子值排序后自底向上
    扫，取第一个 ≥ min_jump 的跳变，门坎=跳变中点——即贴着空簇上沿。
    脏卡/淡印卡的门坎由本卡数据自校准，不依赖全局常数）。

    vals: 一块网格里所有格子的涂点比例（0~1，多数为空格≈纸面底噪，
          少数为涂点）。约束：低簇（空格）至少占 low_frac_min、
          高簇（涂点）至少 high_min 个，中点落在 [lo, hi]（lo 同时用来
          跳过底部微噪声小间隙）。
    注意必须取"第一个"大间隙而非最大间隙：同一卡深浅涂点混排时，
    最大间隙会落在深涂/淡涂两簇之间，把淡涂点切掉（实测考号块
    p85=0.000 却算出 thr=0.538 的反面教材）。分布单峰（全空/全满）
    时返回 None，调用方回退原常数规则。"""
    vals = sorted(float(v) for v in vals if 0.0 <= v <= 1.0)
    n = len(vals)
    if n < 8:
        return None
    ls = max(1, smooth)
    for i in range(ls, n - ls):
        jump = vals[i + ls] - vals[i - ls]
        if jump < min_jump:
            continue
        low_n = i - ls + 1
        high_n = n - (i + ls)
        if low_n < n * low_frac_min or high_n < high_min:
            continue
        t = vals[i - ls] + jump / 2.0
        if t > hi:
            # 低簇本身太深（不像空格），分布异常——继续向上找
            continue
        # 中点低于 lo：间隙真实存在（≥min_jump、贴着空簇上沿），钳到 lo。
        # 不能向上跳过：深浅涂点混排时下一个间隙在淡涂/深涂之间，
        # 跳过去会把淡涂点切掉（实测考号 p85=0.000 却算出 thr=0.538）。
        # 底部微噪声由 min_jump 与调用方的相对差/主导判定拦截。
        return max(t, lo)
    return None


def _decode_reg_patch(template):
    """从模板取出印刷配准参考块（灰度 uint8 图 + 归一化矩形）。
    模板字段 reg_patch = {"rect": [x1,y1,x2,y2], "png": base64}，
    建模板时从校准图自动嵌入（无此字段的旧模板返回 (None, None)）。"""
    rp = template.get("reg_patch")
    if not rp or not rp.get("png") or not rp.get("rect"):
        return None, None
    import base64
    buf = np.frombuffer(base64.b64decode(rp["png"]), dtype=np.uint8)
    patch = cv2.imdecode(buf, cv2.IMREAD_GRAYSCALE)
    if patch is None or patch.size == 0:
        return None, None
    return patch, rp["rect"]


def embed_reg_patch(template, gray, rect=None, patch_w=1000):
    """建模板时调用：从校准灰度图裁出印刷参考块并嵌入模板（原地修改）。
    rect: 归一化 [x1,y1,x2,y2]，默认按全部网格的外接范围外扩。
    存 1000px 宽的灰度 PNG（base64），相位相关在该尺度上足够精确。"""
    import base64
    H, W = gray.shape[:2]
    if rect is None:
        xs, ys = [], []
        defs = list(template.get("grids", {}).values())
        defs += list(template.get("sub_score_grids", {}).values())
        for g in defs:
            for gd in (g if isinstance(g, list) else [g]):
                if not isinstance(gd, dict) or "origin_x" not in gd:
                    continue
                rows, cols = int(gd.get("rows", 1)), int(gd.get("cols", 1))
                if gd.get("value_axis") == "cols":
                    rows, cols = cols, rows
                xs += [gd["origin_x"], gd["origin_x"] + (cols - 1) * gd.get("step_x", 0.0)]
                ys += [gd["origin_y"], gd["origin_y"] + (rows - 1) * gd.get("step_y", 0.0)]
        if not xs:
            return False
        x1 = max(0.0, min(xs) - 0.06); x2 = min(1.0, max(xs) + 0.06)
        y1 = max(0.0, min(ys) - 0.025); y2 = min(1.0, max(ys) + 0.05)
        rect = [x1, y1, x2, y2]
    x1, y1 = int(rect[0] * W), int(rect[1] * H)
    x2, y2 = int(rect[2] * W), int(rect[3] * H)
    patch = gray[y1:y2, x1:x2]
    if patch.size == 0:
        return False
    ph = max(1, int(round(patch.shape[0] * patch_w / patch.shape[1])))
    patch = cv2.resize(patch, (patch_w, ph), interpolation=cv2.INTER_AREA)
    png = cv2.imencode(".png", patch)[1].tobytes()
    template["reg_patch"] = {"rect": [float(rect[0]), float(rect[1]),
                                      float(rect[2]), float(rect[3])],
                             "png": base64.b64encode(png).decode("ascii")}
    return True


def _register_by_print(gray, template):
    """印刷套准配准（v1.12.0）：相位相关测本页印刷相对模板参考块的
    整体位移 (dx, dy)（页像素）。
    背景：同一版答题卡每张纸的印刷位置有 ±0.1~0.7 行的套准漂移
    （复印/打印走纸差），纸张外框检测再准也对不齐印刷内容；考号网格
    行距密、涂块高（≈1 行距），漂移 ≥0.4 行时涂块墨落入相邻行采样圈
    →「0」读成「1」等整行错位。参考块是建模板那张图的印刷区，
    与本页同名区域做相位相关，印刷纹理（格子/题号/字母）给出绝对位移
    （无逐行歧义）；学生涂块稀疏，不影响相关峰。
    守卫：相关响应 <0.08（卡面不符/严重脏污）、|dy|>0.8 行距、
    |dx|>0.35 列距（疑似错配）时返回 None——保持原坐标不动。"""
    patch, rect = _decode_reg_patch(template)
    if patch is None:
        return None
    H, W = gray.shape
    x1, y1 = int(rect[0] * W), int(rect[1] * H)
    x2, y2 = int(rect[2] * W), int(rect[3] * H)
    if x2 - x1 < 50 or y2 - y1 < 50:
        return None
    cur = cv2.resize(gray[y1:y2, x1:x2], (patch.shape[1], patch.shape[0]),
                     interpolation=cv2.INTER_AREA)
    # 列向平滑（v1.15.0）：竖条纹亮度沿 x 方向变化，在相关前对两图各做
    # 一次沿 x 的均值滤波（宽度≈条纹周期量级），把条纹频段从相关面里
    # 抹掉；印刷行的横向结构保留，dy/dx 峰不受影响。守卫参数不动。
    k = max(5, (patch.shape[1] // 50) | 1)
    cur = cv2.blur(cur, (k, 1))
    patch_f = cv2.blur(patch, (k, 1))
    win = cv2.createHanningWindow((patch.shape[1], patch.shape[0]), cv2.CV_32F)
    (dx, dy), resp = cv2.phaseCorrelate(
        patch_f.astype(np.float32), cur.astype(np.float32), win)
    dx *= (x2 - x1) / patch.shape[1]
    dy *= (y2 - y1) / patch.shape[0]
    if resp < 0.08:
        return None
    g = template.get("grids", {}).get("student_no") or {}
    sy = (g.get("step_y", 0.0135) if isinstance(g, dict) else 0.0135) * H
    sx = (g.get("step_x", 0.039) if isinstance(g, dict) else 0.039) * W
    if abs(dy) > 0.8 * sy or abs(dx) > 0.35 * sx:
        return None
    return dx, dy


def _shift_template_grids(template, dxn, dyn):
    """返回网格原点整体平移 (dxn, dyn)（归一化）后的模板副本。
    只深拷贝 grids/sub_score_grids（锚点图块等大字段共享引用，不复制）。"""
    import copy
    t = dict(template)
    grids = {}
    for k, g in template.get("grids", {}).items():
        if isinstance(g, list):
            grids[k] = [{**gd, "origin_x": gd["origin_x"] + dxn,
                         "origin_y": gd["origin_y"] + dyn} for gd in g]
        else:
            grids[k] = {**g, "origin_x": g["origin_x"] + dxn,
                        "origin_y": g["origin_y"] + dyn}
    t["grids"] = grids
    subs = {}
    for k, g in template.get("sub_score_grids", {}).items():
        if isinstance(g, list):
            subs[k] = [{**gd, "origin_x": gd["origin_x"] + dxn,
                        "origin_y": gd["origin_y"] + dyn} for gd in g]
        else:
            subs[k] = {**g, "origin_x": g["origin_x"] + dxn,
                       "origin_y": g["origin_y"] + dyn}
    t["sub_score_grids"] = subs
    return t


def normalize_illumination(g, strength=0.85):
    """照明/底色归一化：形态学闭运算估计纸面亮度背景（大核，
    气泡/字符远小于核被抹掉，只留光照与底色梯度），原图除以背景后
    纸面统一拉到 ~255，竖条纹/右侧亮带/整页发灰被压平。
    strength: 0~1 修正强度（1=完全归一化）。用于对齐/锚点的二值化通道；
    涂点比例判定不改用归一化图（红印刷/格线的相对深度会被扰动，
    实测淡涂 0.252→0.078）。
    背景在 1/4 分辨率上估计（背景是低频信息，效果等价，全页
    形态学大核的开销从 ~0.8s 降到 ~0.05s——8000 张/天的吞吐必须省）。"""
    h, w = g.shape[:2]
    sw, sh = max(1, w // 4), max(1, h // 4)
    small = cv2.resize(g, (sw, sh), interpolation=cv2.INTER_AREA)
    k = max(13, (min(sh, sw) // 20) | 1)      # 奇数，等效全分辨率的 min//20
    bg = cv2.morphologyEx(small, cv2.MORPH_CLOSE,
                          cv2.getStructuringElement(cv2.MORPH_RECT, (k, k)))
    bg = cv2.medianBlur(bg, 9)                # 平滑闭运算的台阶
    bg = cv2.resize(bg, (w, h), interpolation=cv2.INTER_LINEAR)
    bg = np.maximum(bg, 1).astype(np.float32)
    norm = cv2.divide(g.astype(np.float32), bg, scale=255.0)
    out = g.astype(np.float32) + (norm - g.astype(np.float32)) * strength
    return np.clip(out, 0, 255).astype(np.uint8)


def _bubble_ratio(gray, cx, cy, r, inner=0.85, cap=170.0):
    """涂点内部暗像素比例（0~1）。
    阈值自适应：以气泡外围环形区域的中位数亮度为背景，
    阈值取 max(背景*0.6, 背景-40)，兼顾扫描图（高对比）和拍照图（低对比/光照不均）。"""
    h, w = gray.shape
    cx, cy, r = int(cx), int(cy), max(1, int(r))
    x0, x1 = max(0, cx - r), min(w, cx + r + 1)
    y0, y1 = max(0, cy - r), min(h, cy + r + 1)
    roi = gray[y0:y1, x0:x1]
    if roi.size == 0:
        return 0.0
    yy, xx = np.mgrid[0:roi.shape[0], 0:roi.shape[1]]
    inner_mask = ((xx - r) ** 2 + (yy - r) ** 2) <= (r * inner) ** 2
    # 背景环：1.2r ~ 2.0r，用于估计局部背景亮度
    outer_mask = (((xx - r) ** 2 + (yy - r) ** 2) > (r * 1.2) ** 2) & \
                 (((xx - r) ** 2 + (yy - r) ** 2) <= (r * 2.0) ** 2)
    inner_vals = roi[inner_mask]
    if inner_vals.size == 0:
        return 0.0
    outer_vals = roi[outer_mask]
    if outer_vals.size == 0:
        # 没有背景环（气泡贴边），退化为全局固定阈值
        return float(np.mean(inner_vals < 100))
    bg = float(np.percentile(outer_vals, 85))
    thresh = max(bg * 0.6, bg - 40.0)
    # 上限保护：亮扫描件下阈值封顶 170（红印刷 ~184 仍排除）。
    # 背景用 85 分位数而非中位数：学生笔迹漫出格子时会污染背景环，
    # 中位数被墨拉低 → 阈值反而降到笔迹亮度之下 → 整格误读为空；
    # 85 分位数只要环里还有 15% 纸面就能估出真实纸面亮度。
    thresh = min(thresh, cap)
    return float(np.mean(inner_vals < thresh))


def read_options_grid(gray, grid_def, fill_threshold=0.32, cap=170.0,
                      faint_fallback=True):
    """
    选项网格：每行一题，每列一个选项。
    grid_def 需包含（归一化坐标，全部相对图像）：
        x1,y1,x2,y2   矩形范围（可略）
        origin_x, origin_y  第 0 行 0 列气泡中心（归一化）
        step_x, step_y      气泡中心间距（归一化）
        radius              气泡半径（归一化，相对短边）
        rows               题数
        cols               选项数（或提供 options 标签列表）
    cap: 比例阈值封顶。灰度输入 170（挡红色印刷 ~184）；红卡退色图
    （dropout_red 取 R 通道，红印 ≈ 纸面 215+）传 210，淡黑涂点
    （灰度 178-200）不再被牺牲。
    返回 (per_row_results, ratio_matrix)
    per_row_results: [{'filled': [col,...], 'best': col, 'ratio': r}, ...]

    门坎（v1.10.0）：先整块采样所有格子的比例，用 _block_gap_threshold
    从本块分布自校准门坎（脏卡/淡印卡自适应）；分布不支持时回退原有
    通道自适应常数规则（0.25/0.32 + 相对差 0.25）。
    faint_fallback（v1.14.0）：整行判空时的低置信度兜底——在 FALLBACK_*
    三护栏（下限+相对差+倍数）下"谁黑选谁"，行结果带 low_confidence=True，
    由 recognize_card 记入 low_confidence 集合并提醒人工核对。
    """
    H, W = gray.shape
    scale = min(W, H)
    ox = grid_def["origin_x"] * W
    oy = grid_def["origin_y"] * H
    sx = grid_def["step_x"] * W
    sy = grid_def["step_y"] * H
    r = grid_def.get("radius", 0.01) * scale
    rows = int(grid_def["rows"])
    cols = int(grid_def["cols"])

    # 第一遍：全块采样比例
    def _sample(cap_):
        mat = np.zeros((rows, cols))
        for i in range(rows):
            cy = oy + i * sy
            for j in range(cols):
                mat[i, j] = _bubble_ratio(gray, ox + j * sx, cy, r, cap=cap_)
        return mat

    ratio_mat = _sample(cap)

    # 第二遍：块级自校准门坎 + 行级判定
    # 开关：grid_def["adaptive_thresholds"]（默认开）=块内分布自校准门坎；
    # 关闭时完全回退 v1.9.1 常数规则（保守回退通道）。
    adaptive = grid_def.get("adaptive_thresholds", True)
    block_thr = _block_gap_threshold(ratio_mat.ravel()) if adaptive else None
    if adaptive and block_thr is None and float(ratio_mat.max()) < 0.05:
        # 淡印救援：默认通道整块全零（整卡墨迹均匀变浅、被阈值封顶拦在
        # 门外的特征信号）→ 放宽阈值上限重采并重新校准。
        # 只在"什么都没读到"时触发，对已有正常卡零影响。
        # dropout 图红印 ≈215+，救援上限压到 212 防把红印读进来。
        ratio_mat = _sample(212.0 if cap >= 200 else 230.0)
        block_thr = _block_gap_threshold(ratio_mat.ravel())
    block_ref = float(np.percentile(ratio_mat, 85))   # 高簇参考（涂点典型深度）
    if block_thr is not None:
        jump = max(0.10, block_ref - float(np.percentile(ratio_mat, 40)))
        rel_eff = max(0.08, min(0.22, jump * 0.5))
        abs_eff = block_thr
    else:
        rel_eff, abs_eff = 0.25, fill_threshold

    out = []
    for i in range(rows):
        row_ratios = [float(v) for v in ratio_mat[i]]
        row_bg = min(row_ratios) if row_ratios else 0.0
        # 干净行的常数回退分支（v1.7.0）：最浅格≈0 时绝对线 0.25 抓浅铅笔；
        # 噪声行维持 0.32。块门坎生效时 abs_eff 已按本块分布校准。
        abs_thr = abs_eff
        if block_thr is None and row_bg <= 0.05:
            abs_thr = 0.25
        filled = [j for j, v in enumerate(row_ratios)
                  if v >= abs_thr and v - row_bg >= rel_eff]
        best = max(range(cols), key=lambda j: row_ratios[j]) if row_ratios else None
        # 主导判断：best 须明显高于同题其他选项。
        # 块门坎生效且第二高仍在空簇（< 门坎）时放宽为差 ≥0.06——淡印卡
        # 涂点深度 0.18-0.30、底噪 0.02，旧规则（差≥0.15 或 ≥0.55 绝对深度）
        # 会把唯一涂点当"无主导"丢弃（漏题主因之一）。
        if best is not None and cols > 1:
            others = [v for k, v in enumerate(row_ratios) if k != best]
            second = max(others) if others else 0.0
            ok = row_ratios[best] >= abs_eff and (
                row_ratios[best] - second >= 0.15
                or row_ratios[best] >= max(0.55, second * 1.4)
                or (block_thr is not None and second < block_thr
                    and row_ratios[best] - second >= 0.06))
            if not ok:
                best = None
        # 低置信度兜底（v1.14.0）：仅在整行按现有逻辑**全部判空**（filled
        # 为空且主导判定已把 best 置空 → 该题既不进 choices 也不进
        # ambiguous）之后才尝试"谁黑选谁"。三护栏全过才救：
        # 下限 FALLBACK_ABS_MIN（够黑）+ 相对差/倍数（黑得明显，second=0
        # 时只看下限）——把真没涂的空题（噪声最大格 ~0.005-0.05）与真淡涂
        # （横抹实测 0.15-0.21）分开。救出的行标 low_confidence，由调用方
        # 显式提醒人工核对。兜底行自带护栏即主导条件，不再走上面判定。
        low_conf = False
        if faint_fallback and not filled and best is None and row_ratios:
            fb = max(range(cols), key=lambda j: row_ratios[j])
            fbv = row_ratios[fb]
            others = [v for k, v in enumerate(row_ratios) if k != fb]
            second = max(others) if others else 0.0
            if (fbv >= FALLBACK_ABS_MIN
                    and fbv - second >= FALLBACK_REL_DIFF
                    and fbv >= second * FALLBACK_REL_RATIO):
                best = fb
                low_conf = True
        out.append({"filled": filled, "best": best,
                    "ratio": max(row_ratios) if row_ratios else 0.0,
                    "ratios": row_ratios,
                    "block_thr": block_thr,
                    "low_confidence": low_conf})
    return out, ratio_mat


def read_digits_grid(gray, grid_def, fill_threshold=0.32, cap=170.0):
    """
    数字网格：每「列」一个数位，每行一个候选值（通常 0-9）。
    grid_def:
        origin_x/y, step_x/y, radius, rows（候选值个数）, cols（数位个数）
        value_labels: 行方向候选值标签，如 ["0",...,"9"]（长度=rows）
        value_axis: "rows"（默认，候选值沿行）或 "cols"
    cap: 比例阈值封顶（同 read_options_grid；灰度 170 / 红卡退色图 210）。
    返回 (per_column_results, ratio_mat)
    per_column_results: [{'value': label|None, 'filled': [label...], 'ratio': r, 'ambiguous': bool}, ...]
    """
    H, W = gray.shape
    scale = min(W, H)
    ox = grid_def["origin_x"] * W
    oy = grid_def["origin_y"] * H
    sx = grid_def["step_x"] * W
    sy = grid_def["step_y"] * H
    r = grid_def.get("radius", 0.01) * scale
    rows = int(grid_def["rows"])
    cols = int(grid_def["cols"])
    labels = grid_def.get("value_labels") or [str(i) for i in range(rows)]
    value_axis = grid_def.get("value_axis", "rows")  # 候选值沿行（默认）还是沿列

    # value_axis=cols：每行是一个数位，每列是一个候选值
    # 统一换算为：positions（数位方向）x values（候选值方向）
    if value_axis == "cols":
        n_pos, n_val = rows, cols
        labels = grid_def.get("value_labels") or [str(i) for i in range(cols)]
    else:
        n_pos, n_val = cols, rows

    def _pos_center(pos_idx, val_idx):
        if value_axis == "cols":
            return ox + val_idx * sx, oy + pos_idx * sy
        return ox + pos_idx * sx, oy + val_idx * sy

    # 第一遍：全块采样比例（v1.10.0：整块分布 → 自校准门坎）
    def _sample(cap_):
        out_r = []
        for p in range(n_pos):
            ratios = []
            for i in range(n_val):
                cx, cy = _pos_center(p, i)
                ratios.append(_bubble_ratio(gray, cx, cy, r, cap=cap_))
            out_r.append(ratios)
        return out_r

    all_ratios = _sample(cap)
    adaptive = grid_def.get("adaptive_thresholds", True)
    block_thr = (_block_gap_threshold(
        [v for ratios in all_ratios for v in ratios]) if adaptive else None)
    if adaptive and block_thr is None and max(
            max(ratios) for ratios in all_ratios) < 0.05:
        # 淡印救援（同 read_options_grid）：默认通道全零时放宽重采；
        # dropout 图红印 ≈215+，救援上限压到 212 防读进红印
        all_ratios = _sample(212.0 if cap >= 200 else 230.0)
        block_thr = _block_gap_threshold(
            [v for ratios in all_ratios for v in ratios])
    if block_thr is not None:
        flat = [v for ratios in all_ratios for v in ratios]
        block_ref = float(np.percentile(flat, 85))
        jump = max(0.08, block_ref - float(np.percentile(flat, 40)))
        rel_eff = max(0.08, min(0.18, jump * 0.5))
    else:
        rel_eff = None    # 回退通道自适应常数

    def _read_pos(pos_idx, ratios):
        # 相对判定：背景 = 本数位 10 格的中位数（1 格涂点时中位数即纸面底噪，
        # 抗条纹/底色不均）。涂点 = 高于绝对底线 且 比背景深足够多。
        bg = float(np.median(ratios))
        if block_thr is not None:
            filled = [i for i, v in enumerate(ratios)
                      if v >= block_thr and v - bg >= rel_eff]
        # 通道自适应（2026-10-15）：干净通道（背景 ≤0.10，空格实测 0.00，如
        # TWAIN 灰度）浅铅笔涂点实测只有 0.18-0.30，老底线 0.32 会整列丢数字
        # （"000" 读成缺位/邻位）→ 放宽为 ≥0.15 且比背景深 ≥0.15；噪声通道
        # （WIA 条纹，背景 0.2-0.28）维持原规则，防噪声尖峰冒充涂点。
        elif bg <= 0.10:
            filled = [i for i, v in enumerate(ratios)
                      if v >= 0.15 and v - bg >= 0.15]
        else:
            filled = [i for i, v in enumerate(ratios)
                      if v >= fill_threshold and v - bg >= 0.25]
        if filled:
            best = max(filled, key=lambda i: ratios[i])
        else:
            best = None
        ambiguous = len(filled) > 1
        # 数字位主导判定：数位上只应有一个数字。最佳格明显高于其余（差 ≥0.3
        # 或 ≥2 倍）时直接取之——避免条纹噪声/轻涂痕跨过低阈值后把强涂点
        # 顶成"重涂"而丢弃整位（考号缺位的主要原因）。
        if ambiguous and best is not None:
            others = [v for i, v in enumerate(ratios) if i != best]
            second = max(others) if others else 0.0
            if ratios[best] - second >= 0.30 or ratios[best] >= second * 2:
                ambiguous = False
        return {"value": labels[best] if best is not None else None,
                "filled": [labels[i] for i in filled],
                "ratio": ratios[best] if best is not None else 0.0,
                "ambiguous": ambiguous,
                "ratios": ratios}

    out = []
    if value_axis == "cols":
        ratio_mat = np.zeros((n_pos, n_val))
        for p in range(n_pos):
            res = _read_pos(p, all_ratios[p])
            out.append(res)
            for i in range(n_val):
                ratio_mat[p, i] = res["ratios"][i]
    else:
        ratio_mat = np.zeros((n_val, n_pos))
        for p in range(n_pos):
            res = _read_pos(p, all_ratios[p])
            out.append(res)
            for i in range(n_val):
                ratio_mat[i, p] = res["ratios"][i]
    return out, ratio_mat


def rescue_score_bar(gray, grid_def, cap=170.0):
    """分数条淡涂/涂偏兜底（v1.25.6，仅主判 read_digits_grid 读不出时用）。

    实测两类漏读（2026-10-25 物理班 85 张）：①淡铅笔涂点在红卡 R 通道下
    v-bg ≈ 0.14，够不着干净通道 0.15 的绝对深差；②勾打在两格之间的格线上
    并偏出格心，格心圆只擦到涂点边缘（格心比例 ~0.1）。这里改为按「整个
    填涂格矩形」采样（宽 0.85×格距、高 ±1.1 半径，不越出条外去碰主观题
    手写区），阈值用本格纸面亮度自校准；门槛放宽为 v≥0.10 且
    v-中位数≥0.08（空条实测格内 ≤0.10 且贴着中位数，不会误救）。
    返回与 read_digits_grid 相同结构的 per-column 结果列表。"""
    H, W = gray.shape
    ox = grid_def["origin_x"] * W
    oy = grid_def["origin_y"] * H
    sx = grid_def["step_x"] * W
    sy = grid_def["step_y"] * H
    r = grid_def.get("radius", 0.01) * min(W, H)
    rows = int(grid_def["rows"])
    cols = int(grid_def["cols"])
    value_axis = grid_def.get("value_axis", "rows")
    if value_axis == "cols":
        n_pos, n_val = rows, cols
    else:
        n_pos, n_val = cols, rows
    labels = (grid_def.get("value_labels")
              or [str(i) for i in range(n_val)])
    hw = max(2, int(0.425 * sx))          # 半宽：0.85×格距
    hh = max(2, int(1.1 * r))             # 半高：±1.1 半径 ≈ 填涂格高度
    out = []
    for p in range(n_pos):
        ratios = []
        for i in range(n_val):
            if value_axis == "cols":
                cx, cy = ox + i * sx, oy + p * sy
            else:
                cx, cy = ox + p * sx, oy + i * sy
            x0, x1 = max(0, int(cx - hw)), min(W, int(cx + hw) + 1)
            y0, y1 = max(0, int(cy - hh)), min(H, int(cy + hh) + 1)
            roi = gray[y0:y1, x0:x1]
            if roi.size == 0:
                ratios.append(0.0)
                continue
            # 纸面亮度取本格 85 分位（涂点只占格内一小块，85 分位≈纸面），
            # 阈值同 _bubble_ratio 逻辑，封顶 cap（灰 170 / 红卡退色图 210）
            paper = float(np.percentile(roi, 85))
            thresh = min(cap, max(paper * 0.6, paper - 40.0))
            ratios.append(float(np.mean(roi < thresh)))
        bg = float(np.median(ratios))
        filled = [i for i, v in enumerate(ratios)
                  if v >= 0.10 and v - bg >= 0.08]
        best = max(filled, key=lambda i: ratios[i]) if filled else None
        out.append({"value": labels[best] if best is not None else None,
                    "filled": [labels[i] for i in filled],
                    "ratio": ratios[best] if best is not None else 0.0,
                    "ambiguous": len(filled) > 1,
                    "ratios": ratios})
    return out


# ---------------- 整卡识别 ----------------

def crop_region(img, rect_normalized):
    """按归一化矩形 [x1,y1,x2,y2] 从图截出子区域（numpy，BGR/gray 通用）。
    越界自动 clamp。返回截图副本或 None（空区域）。用于手写型主观题答题区截图。"""
    H, W = img.shape[:2]
    x1, y1, x2, y2 = _norm_rect_to_px(rect_normalized, W, H)
    x1 = max(0, min(W, x1)); y1 = max(0, min(H, y1))
    x2 = max(0, min(W, x2)); y2 = max(0, min(H, y2))
    if x2 <= x1 or y2 <= y1:
        return None
    return img[y1:y2, x1:x2].copy()


def _decode_patch(patch_str, w, h):
    """阅卷精灵定位点像素串 → uint8 图（墨=255，行优先）。
    实测极性：'1'=纸面（白），'0'=墨——与直觉相反，已按实测反转。"""
    arr = np.frombuffer(patch_str.encode("ascii"), dtype=np.uint8).copy()
    arr = (arr != ord("1")).astype(np.uint8) * 255
    return arr[:int(w) * int(h)].reshape(int(h), int(w))


def _remap_by_anchors(gray, template):
    """锚点配准（v3）：匹配定位文字块（±6° 旋转搜索，两段式得分门坎），
    仿射最小二乘拟合模板→图像映射（吸收扫描横纵比例差），
    距离比/尺度/重投影检查不过或锚点不足 3 个时返回 None（回退普通基准）。"""
    PW, PH = template["page_size"]
    H, W = gray.shape
    _, binimg = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    binf = binimg.astype(np.float32) / 255.0
    scale0 = H / PH
    margin = int(0.09 * H)
    angles = np.arange(-6.0, 6.01, 1.5)
    matches = []     # (score, anchor, x, y) 全部记录，之后按门坎两段式挑
    for a in template["anchors"]:
        patch = _decode_patch(a["patch"], a["w"], a["h"])
        pred_x, pred_y = a["x"] / PW * W, a["y"] / PH * H
        x0 = max(0, int(pred_x - a["w"] * scale0))
        y0 = max(0, int(pred_y - a["h"] * scale0))
        x1 = min(W, int(pred_x + a["w"] * scale0 * 1.5))
        y1 = min(H, int(pred_y + a["h"] * scale0 * 1.5))
        if x1 - x0 < 30 or y1 - y0 < 30:
            continue
        best = None
        for ang in angles:
            ph0, pw0 = patch.shape
            Mr = cv2.getRotationMatrix2D((pw0 / 2, ph0 / 2), ang, 1.0)
            cosv, sinv = abs(Mr[0, 0]), abs(Mr[0, 1])
            nw, nh = int(ph0 * sinv + pw0 * cosv), int(ph0 * cosv + pw0 * sinv)
            Mr[0, 2] += nw / 2 - pw0 / 2
            Mr[1, 2] += nh / 2 - ph0 / 2
            rot = cv2.warpAffine(patch, Mr, (nw, nh))
            pw, ph = int(round(a["w"] * scale0)), int(round(a["h"] * scale0))
            if pw < 8 or ph < 8:
                continue
            pt = cv2.resize(rot, (pw, ph), interpolation=cv2.INTER_AREA)
            ptf = pt.astype(np.float32) / 255.0
            roi = binf[y0:y1, x0:x1]
            if roi.shape[0] < ph or roi.shape[1] < pw:
                continue
            res = cv2.matchTemplate(roi, ptf, cv2.TM_CCOEFF_NORMED)
            _, score, _, loc = cv2.minMaxLoc(res)
            if best is None or score > best[0]:
                best = (score, x0 + loc[0] + pw / 2, y0 + loc[1] + ph / 2, ang)
        if best is not None:
            matches.append((best[0], a, best[1], best[2]))
    # 两段式门坎：先取高分（0.55）；淡印/条纹卡上定位点相关分整体偏低
    # （实测同批卡有 0.41-0.47 的正确匹配，位置与高分卡一致），不足 3 个
    # 时降到 0.40 再收。坏匹配由后面的距离比/尺度/重投影三重检查拦截。
    picked = [m for m in matches if m[0] >= 0.55]
    if len(picked) < 3:
        picked = [m for m in matches if m[0] >= 0.40]
    if len(picked) < 3:
        return None
    src = [[m[1]["x"], m[1]["y"]] for m in picked]
    dst = [[m[2], m[3]] for m in picked]

    # 距离一致性：任意两锚点间距离的缩放比应接近；坏匹配（匹配到别处
    # 的相似文字）会破坏距离比，先拦掉
    rat = []
    for i in range(len(src)):
        for j in range(i + 1, len(src)):
            d_s = float(np.linalg.norm(np.float32(src[i]) - np.float32(src[j])))
            d_d = float(np.linalg.norm(np.float32(dst[i]) - np.float32(dst[j])))
            if d_s > 1:
                rat.append(d_d / d_s)
    if rat and max(rat) / max(min(rat), 1e-9) > 1.2:
        return None

    src = np.float32(src)
    dst = np.float32(dst)
    # 仿射最小二乘，不用相似变换（Umeyama）：扫描横纵分辨率本就差 2-5%
    # （走纸速度漂移），三个锚点又构成细长三角形，相似模型下真实的一点
    # 各向异性会让重投影残差放大到百像素级 → 一致性检查永远不过 → 配准
    # 从未成功过、一直静默回退（2026-10-16 批次实锤，另发现旧 Umeyama
    # 尺度分母多乘 len(src) 的 bug）。仿射可吸收真实变形，上面的距离
    # 一致性 + 下面的尺度/行列式/残差门槛防坏匹配。
    M, _ = cv2.estimateAffine2D(src.reshape(-1, 1, 2), dst.reshape(-1, 1, 2))
    if M is None:
        return None
    sx = float(np.hypot(M[0, 0], M[1, 0]))
    sy = float(np.hypot(M[0, 1], M[1, 1]))
    if not (0.3 * scale0 <= sx <= 3.0 * scale0
            and 0.3 * scale0 <= sy <= 3.0 * scale0):
        return None
    if float(np.linalg.det(M[:, :2])) <= 0:
        return None

    # 一致性检查：重投影误差（模板像素单位）
    proj = (M[:, :2] @ src.T).T + M[:, 2]
    err = np.linalg.norm(proj - dst, axis=1)
    if float(np.max(err)) > 0.02 * PH:
        return None

    import copy
    t2 = copy.deepcopy(template)
    t2["anchors"] = []          # 重映射后的副本不再带锚点（防递归）

    def _remap_grid(g):
        ox, oy = g["origin_x"] * PW, g["origin_y"] * PH
        p00 = (M[0, 0] * ox + M[0, 1] * oy + M[0, 2],
               M[1, 0] * ox + M[1, 1] * oy + M[1, 2])
        p10 = (M[0, 0] * (ox + g["step_x"] * PW) + M[0, 1] * oy + M[0, 2],
               M[1, 0] * (ox + g["step_x"] * PW) + M[1, 1] * oy + M[1, 2])
        p01 = (M[0, 0] * ox + M[0, 1] * (oy + g["step_y"] * PH) + M[0, 2],
               M[1, 0] * ox + M[1, 1] * (oy + g["step_y"] * PH) + M[1, 2])
        g["origin_x"] = p00[0] / W
        g["origin_y"] = p00[1] / H
        g["step_x"] = (p10[0] - p00[0]) / W
        g["step_y"] = (p01[1] - p00[1]) / H
        r_px = g.get("radius", 0.01) * min(PW, PH)
        g["radius"] = r_px * (sx + sy) / 2 / min(W, H)
        return g

    grids = t2["grids"].get("choices")
    if isinstance(grids, list):
        for g in grids:
            _remap_grid(g)
    elif grids:
        _remap_grid(grids)
    if "student_no" in t2["grids"]:
        _remap_grid(t2["grids"]["student_no"])
    for g in t2.get("sub_score_grids", {}).values():
        _remap_grid(g)
    for reg in t2.get("essay_regions", {}).values():
        x1, y1 = M[0, 0] * reg["rect"][0] * PW + M[0, 1] * reg["rect"][1] * PH + M[0, 2],                  M[1, 0] * reg["rect"][0] * PW + M[1, 1] * reg["rect"][1] * PH + M[1, 2]
        x2, y2 = M[0, 0] * reg["rect"][2] * PW + M[0, 1] * reg["rect"][3] * PH + M[0, 2],                  M[1, 0] * reg["rect"][2] * PW + M[1, 1] * reg["rect"][3] * PH + M[1, 2]
        reg["rect"] = [x1 / W, y1 / H, x2 / W, y2 / H]
    return t2



def _sort_blocks_yx(blocks):
    """块排序：先按 y 聚成横带（带间距>1% 开新带），带内按 x，展平。
    直接按精确 (y,x) 排序会被模板测量/锚点配准的 ±0.2% y 抖动打乱块序
    （题号整体错位）——聚类排序对抖动安全。"""
    bs = sorted(blocks, key=lambda g: g.get("origin_y", 0))
    out, band = [], []
    for b in bs:
        if band and b.get("origin_y", 0) - band[0].get("origin_y", 0) > 0.01:
            out.extend(sorted(band, key=lambda g: g.get("origin_x", 0)))
            band = []
        band.append(b)
    out.extend(sorted(band, key=lambda g: g.get("origin_x", 0)))
    return out


def _segments_qset(segments):
    """客观题分段 → 题号集合。接受 [(start,end),...] 或 int 集合/列表；
    None/空 返回 None（不过滤，行为与 v1.12.1 一致）。非法段忽略。"""
    if not segments:
        return None
    if isinstance(segments, (set, frozenset)):
        qs = {int(q) for q in segments}
        return qs or None
    qs = set()
    for seg in segments:
        if isinstance(seg, (tuple, list)) and len(seg) >= 2:
            a, b = int(seg[0]), int(seg[1])
            if 1 <= a <= b:
                qs.update(range(a, b + 1))
        elif isinstance(seg, dict) and "start" in seg and "end" in seg:
            a, b = int(seg["start"]), int(seg["end"])
            if 1 <= a <= b:
                qs.update(range(a, b + 1))
    return qs or None


def recognize_card(img, template, debug_dir=None, page_name="page",
                   read_subjective=True, page=None, dropout=False,
                   segments=None, faint_fallback=True, skip_align=False):
    """
    按模板识别一张答题卡。
    template: 模板 dict（见 template.py）
    read_subjective: 是否读取主观题分数网格（False 时跳过主观题网格读取，
                    sub_scores 保持为空，用于不批阅主观题的考试）。
    page: "front"/"back"/None。指定时只读取 template 里 page 字段匹配的
          grids/sub_score_grids（None=全部读取，向后兼容）。用于双面卡分页识别。
    dropout: 红色套印卡模式。输入已经过 image_prep.dropout_red（R 通道）时
          传 True：涂点阈值封顶从 170（挡灰度图里的红印）放宽到 210，
          淡黑涂点（灰度 178-200）可读。
    返回结果 dict：
    {
      'student_no': str,
      'choices': {题号: 选项},
      'choice_ambiguous': {题号: [选项...]},
      'sub_scores': {大题id: 分数},
      'sub_ambiguous': {大题id: [候选分数]},
      'flags': [...]
    }
    """
    # 0. 反相自愈：导入图片/个别通道可能拿到黑底底片图，先翻正再识别
    from .image_prep import ensure_paper_bright
    img = ensure_paper_bright(img)[0]
    # 0.5 抗条纹降噪（v1.15.0）：见顶部常量区注释。只模糊工作副本输入，
    # 强度经实测锁定（105819/49 页 A/B 零变化），阈值体系不受影响。
    if DENOISE_SIGMA > 0:
        img = cv2.GaussianBlur(img, DENOISE_KSIZE, DENOISE_SIGMA)
    # 1. 对齐（透视纠偏；外框检测失败自动旋转矫正兜底）
    #    skip_align=True：调用方（recognize_card_pair）已对齐过——二次对齐
    #    会把卡面装饰框误当卡框（2026-10-25 实测单面卡考号读错），跳过；
    #    锚点/套准配准仍照常执行。
    align_info = {"found": False, "method": "none", "angle": 0.0}
    if template.get("auto_align", True) and not skip_align:
        aligned, found, align_info = align_card(img, return_info=True)
        # 画布几何归一（v1.26.0）：驱动纵向分辨率逐批漂移（同一张卡实测
        # 纸张像素比 1.385/1.48/1.85），对齐画布比例随之而变，模板归一化
        # 网格整体错位——2026-10-25 21:38 批 4/11 考号失败根因。对齐成功
        # 后按模板声明的 aligned_aspect 把画布重采样回校准几何（容差内
        # 零开销原样返回；锚点/套准/网格读数都在归一后的画布上做）。
        if (found and template.get("aligned_aspect")):
            from .image_prep import normalize_paper_to_aspect
            aligned = normalize_paper_to_aspect(
                aligned, template["aligned_aspect"],
                tol=float(template.get("aligned_aspect_tol", 0.05)))
    else:
        aligned = img

    gray = to_gray(aligned)
    # 1.2 照明/底色归一化（v1.10.0，开关：模板 illum_normalize，默认开）：
    # 只用于锚点配准的二值化通道（压平竖条纹/亮带/发灰，定位更稳）。
    # 涂点比例采样必须用原始灰度——归一化会把淡涂点整体提亮，越过
    # _bubble_ratio 按原始色调域标定的阈值封顶（实测位7淡涂 0.252→0.078）。
    gray_align = (normalize_illumination(gray)
                  if template.get("illum_normalize", True) else gray)
    H, W = gray.shape

    # 1.5 锚点配准（阅卷精灵式）：模板带 anchors（定位文字块）时，在图里匹配
    # 定位点 → 仿射变换 → 模板坐标精确映射到扫描图。比"外框铺满"基准更准
    # （不受卡片裁切/页边距影响）。匹配失败回退普通基准。
    anchored = False
    if template.get("anchors") and template.get("page_size"):
        remapped = _remap_by_anchors(gray_align, template)
        if remapped is not None:
            template = remapped
            anchored = True

    # 1.6 印刷套准配准（v1.12.0）：无锚点模板专用。每张纸印刷位置有
    # ±0.1~0.7 行套准漂移（外框对的是纸边，救不了印刷漂移），考号密行距
    # 下漂移 ≥0.4 行就把「0」读成「1」。用模板内嵌参考图块相位相关测
    # 本页印刷位移，平移全部网格原点；测不出（响应低/位移异常）则不动。
    if not anchored and template.get("reg_patch"):
        reg = _register_by_print(gray, template)
        if reg is not None:
            template = _shift_template_grids(
                template, reg[0] / W, reg[1] / H)

    result = {
        "student_no": "",
        "choices": {},
        "choice_ambiguous": {},
        "low_confidence": [],
        "sub_scores": {},
        "sub_ambiguous": {},
        "flags": [],
        "aligned": aligned,
    }
    if align_info["method"] == "rotate":
        result["flags"].append(
            "卡片外框未检出，已旋转矫正 %.1f°（请核对模板是否对准）"
            % align_info["angle"])

    # 2. 考号
    if "student_no" in template.get("grids", {}):
        g = template["grids"]["student_no"]
        if page is None or g.get("page", "front") == page:
            cols_res, ratio_mat = read_digits_grid(gray, g, cap=210.0 if dropout else 170.0)
            digits = "".join(c["value"] for c in cols_res if c["value"] is not None)
            result["student_no"] = digits
            # 每列候选（错位填涂模糊纠正用）：[数字, 证据比例] 按证据降序。
            # 学生常把涂点涂到相邻行（实测整卡上移一行、前导 0 没涂进格），
            # 直接读出的考号错且不在名单；把每列"有点墨"的行都带给界面，
            # 与名单模糊匹配后提示候选（只提示，不自动改）。
            alts = []
            ncols = len(cols_res)
            for j in range(ncols):
                colvals = []
                if (ratio_mat is not None and len(ratio_mat)
                        and j < len(ratio_mat[0])):
                    colvals = [float(ratio_mat[i][j]) for i in range(len(ratio_mat))]
                if not colvals:
                    alts.append([])
                    continue
                colmax = max(colvals)
                if colmax < 0.06:
                    alts.append([[0, 0.0]])     # 整列无信号：按前导 0 处理
                    continue
                thr = max(0.06, 0.3 * colmax)
                cand = {i for i, v in enumerate(colvals) if v >= thr}
                b = colvals.index(colmax)
                cand.update(x for x in (b - 1, b + 1) if 0 <= x < len(colvals))
                alts.append(sorted(([d, colvals[d]] for d in cand),
                                   key=lambda t: -t[1]))
            result["student_no_alts"] = alts
            amb = [c["filled"] for c in cols_res if c["ambiguous"]]
            if amb:
                result["flags"].append("考号有重涂/异常: %s" % amb)

    # 3. 选择题（支持单网格 或 多块网格列表——适配 1-5/6-10/… 分块排版）
    choices_def = template.get("grids", {}).get("choices")
    if choices_def:
        blocks = choices_def if isinstance(choices_def, list) else [choices_def]
        # 横带聚类排序（抗 y 抖动），保证题号从上到下、从左到右递增
        blocks = _sort_blocks_yx(blocks)
        qno = 1
        for g in blocks:
            if page is not None and g.get("page", "front") != page:
                qno += int(g.get("rows", 0))
                continue
            rows_res, _ = read_options_grid(gray, g,
                                            cap=210.0 if dropout else 170.0,
                                            faint_fallback=faint_fallback)
            options = g.get("options", ["A", "B", "C", "D", "E", "F", "G"])
            for i, row in enumerate(rows_res):
                cur = qno + i
                # 接受层：块门坎生效时信任本块自校准（淡印卡涂点比例 0.18-0.30
                # 低于旧模板底线 0.32，会被这里误杀）；门坎缺失时保留模板底线；
                # 低置信度兜底行自带三护栏，直接放行（v1.14.0）
                if row["best"] is not None and (
                        row.get("low_confidence")
                        or row.get("block_thr") is not None
                        or row["ratio"] >= g.get("fill_threshold", 0.32)):
                    result["choices"][cur] = options[row["best"]]
                if row["filled"]:
                    if len(row["filled"]) > 1:
                        # 一题多涂：不打扰用户，记录在 choice_ambiguous 供算分
                        # （多选=按全对/漏选/错选判分；单选多涂=0）与答题明细显示
                        result["choice_ambiguous"][cur] = [options[j] for j in row["filled"]]
                if row.get("low_confidence"):
                    # 低置信度兜底救回的题（v1.14.0）：随结果返回，界面在
                    # 答题明细加 ? 号并提醒人工核对
                    result.setdefault("low_confidence", []).append(cur)
            qno += len(rows_res)

    # 3.5 客观题分段过滤（v1.13.0）：识别仍全块采样（自适应门坎依赖整块
    # 分布，不能抽行），但结果只保留分段内题号——用户只要求读设置的题
    # （如考试只有 10 题，学生涂的第 11 题不应出现在结果里干扰核对）。
    # 过滤放在"涂点过少"判定之前，分段外涂点不影响空白卡判定。
    qset = _segments_qset(segments)
    if qset is not None:
        result["choices"] = {q: a for q, a in result["choices"].items()
                             if q in qset}
        result["choice_ambiguous"] = {q: a for q, a in
                                      result["choice_ambiguous"].items()
                                      if q in qset}
        if result.get("low_confidence"):
            result["low_confidence"] = [q for q in result["low_confidence"]
                                        if q in qset]

    # 4. 主观题分数（不批阅主观题时跳过网格读取，省时间）
    if read_subjective:
        for sid, g in template.get("sub_score_grids", {}).items():
            if page is not None and g.get("page", "front") != page:
                continue
            cols_res, _ = read_digits_grid(gray, g, cap=210.0 if dropout else 170.0)
            digits = "".join(c["value"] for c in cols_res if c["value"] is not None)
            try:
                score = int(digits) if digits else None
            except ValueError:
                score = None
            result["sub_scores"][sid] = score
            amb = [c["filled"] for c in cols_res if c["ambiguous"]]
            if amb:
                result["sub_ambiguous"][sid] = amb
                result["flags"].append(f"{sid}分数有重涂: {amb}")
            if score is None:
                # 淡涂/涂偏兜底（v1.25.6）：主判按格心采样读不出时，
                # 用放宽门槛+偏移采样重试一次。命中必带「请核对」标记，
                # 空条（底噪 ≤0.10 且贴着中位数）不会误救。
                rescue = rescue_score_bar(gray, g, cap=210.0 if dropout else 170.0)
                resc_digits = "".join(c["value"] for c in rescue
                                      if c["value"] is not None)
                try:
                    resc_score = int(resc_digits) if resc_digits else None
                except ValueError:
                    resc_score = None
                if resc_score is not None:
                    score = resc_score
                    result["sub_scores"][sid] = score
                    amb = [c["filled"] for c in rescue if c["ambiguous"]]
                    if amb:
                        result["sub_ambiguous"][sid] = amb
                    result["flags"].append(
                        f"{sid}分数淡涂/涂偏兜底：{score}（请对照原图核对）")
                else:
                    result["flags"].append(f"{sid}分数未识别")

    # 4.4 低置信度提醒（v1.14.0）：兜底救出的题可能救对也可能救错，
    # 必须显式提醒人工对照原图（分段过滤后计数）
    n_lc = len(result.get("low_confidence") or [])
    if n_lc:
        result["flags"].append(
            f"含{n_lc}道低置信度题目（答题明细带?号），请对照原图核对")

    # 4.5 空白卡/少涂卡标记（整摞卡里混入空白卡很常见，标出来方便老师快速抽出问题卡；
    # 仅正面判——背面涂点少是正常的）
    if page in (None, "front"):
        n_marks = len([q for q, a in result["choices"].items() if a]) \
            + len(result["choice_ambiguous"])
        if not result["student_no"]:
            result["flags"].append("考号未涂或未识别（该卡未计入任何学生）")
        if n_marks <= 2:
            result["flags"].append("涂点过少——可能未填涂、填涂过浅或非答题面")

    # 5. 调试图
    if debug_dir:
        os.makedirs(debug_dir, exist_ok=True)
        debug = draw_debug(aligned, template, result)
        save_image(os.path.join(debug_dir, f"{page_name}_debug.png"), debug)
        save_image(os.path.join(debug_dir, f"{page_name}_aligned.png"), aligned)

    return result


# 废卡特征（v1.16.0 倒卡兜底用）：考号空白 + 涂点过少——倒着交的卡
# （旋转 180°）识别结果正是这个样子；真空白卡/背面朝上卡同样命中，
# 由"重试后仍读不出则保持原判"兜住，不误伤。
_WASTE_NO_MARK = "考号未涂或未识别"
_WASTE_FEW_MARK = "涂点过少"


def recognize_card_autoflip(img, template, **kwargs):
    """倒卡自动翻身识别（v1.16.0，任务单第 6 条）。

    首次按正常方向识别；结果呈废卡特征（考号空白且涂点过少）时把图
    旋转 180° 重跑一次识别（只重试一次，防递归）：
      - 重试读出考号（或任一选择涂点）→ 采用重试结果，flags 追加
        "该卡疑似倒放，已自动旋转 180° 识别，请核对"；
      - 重试仍读不出（真空白卡/背面朝上）→ 保持原判废卡结果。
    正常读得出的卡不触发重试，识别参数/阈值与 recognize_card 完全一致
    （本函数只是调用包装，不改任何判定逻辑）。kwargs 透传 recognize_card。
    """
    result = recognize_card(img, template, **kwargs)
    flags = result.get("flags") or []
    has_no = any(_WASTE_NO_MARK in f for f in flags)
    has_few = any(_WASTE_FEW_MARK in f for f in flags)
    if not (has_no and has_few):
        return result                      # 正常卡：零影响
    flipped = cv2.rotate(img, cv2.ROTATE_180)
    retry = recognize_card(flipped, template, **kwargs)
    if retry.get("student_no") or retry.get("choices") \
            or retry.get("choice_ambiguous"):
        retry.setdefault("flags", [])
        retry["flags"].append(
            "该卡疑似倒放，已自动旋转 180° 识别，请核对")
        retry["_autoflipped"] = True
        return retry
    return result                          # 转过来也读不出：保持原判


def crop_is_blank(crop, threshold=0.006):
    """答题区截图是否空白（只有印刷题号/虚线，没有手写笔迹）。
    实测 2026-10-25 物理班 20 卡 40 条：空白区墨迹比例 0.0015-0.0038，
    有字区 ≥0.011，门槛 0.006 取间隙中点。用于智能阅跳过空白卡省 token。"""
    g = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
    paper = float(np.percentile(g, 85))
    ink = g < min(paper - 40.0, paper * 0.75)
    return float(np.mean(ink)) < threshold


def recognize_card_pair(front_img, back_img, template, debug_dir=None,
                        page_name="card", mode="omr", llm_client=None,
                        read_subjective=True, sub_max_map=None, dropout=False,
                        segments=None, faint_fallback=True,
                        essay_crop_dir=None):
    """双面卡识别包装。front_img 必填，back_img 可为 None（单面或漏扫背面）。
    mode: none/omr/llm。omr=涂卡读主观分，llm=按 essay_regions 截图送 LLM，
    none=不计主观分。返回合并结果 dict（同 recognize_card；llm 模式额外 essay_comments）。
    sub_max_map: {大题id: 满分}（可选，界面「主观满分」传入），智能阅提示词与截分优先生效。
    dropout: 红色套印卡模式（同 recognize_card，透传给内部全部调用）。
    segments: 客观题分段过滤（同 recognize_card，透传给内部全部调用）。
    faint_fallback: 淡涂低置信度兜底（同 recognize_card，仅选择题，透传）。
    essay_crop_dir: v1.25.10 后台批改用——llm 模式下 llm_client 传 None 且本参数
    给出目录时，只把主观题区域截图落盘（结果里 essay_crops={sid: 路径}、
    essay_meta={sid: {q_text,max,rubric}}），不现场请求 LLM，客观题立即出结果；
    主观题由界面后台队列逐张批改。"""
    auto = template.get("auto_align", True)
    front_aligned, front_found, _ = (align_card(front_img, return_info=True)
                                     if auto else (front_img, True, None))
    back_aligned = None
    back_found = False
    if back_img is not None:
        back_aligned, back_found, _ = (align_card(back_img, return_info=True)
                                       if auto else (back_img, True, None))
    # 画布几何归一（v1.26.0）：正反两面同一批次扫描，驱动纵向漂移一致；
    # 在 pair 外层对齐后统一归一——后续内层双次对齐（英语卡背面）、网格
    # 读数、主观题截图全都在归一后的画布上，与模板标定几何一致。
    if template.get("aligned_aspect"):
        from .image_prep import normalize_paper_to_aspect
        _ptol = float(template.get("aligned_aspect_tol", 0.05))
        if front_found:
            front_aligned = normalize_paper_to_aspect(
                front_aligned, template["aligned_aspect"], tol=_ptol)
        if back_aligned is not None and back_found:
            back_aligned = normalize_paper_to_aspect(
                back_aligned, template["aligned_aspect"], tol=_ptol)

    # 客观题：先读 front，考号缺失回退 back
    # 正面：pair 已对齐，内层跳过二次对齐（二次对齐会把装饰框当卡框，
    # 单面通用卡考号实测读错）。背面保留双次对齐——英语卡背面模板坐标
    # 当年按双次对齐帧标定（内层恒定 1.144 warp），去掉会读丢主观3，
    # 改动需重新标定（见 项目交接.md「背面坐标系」）。
    result = recognize_card(front_aligned, template, debug_dir=debug_dir,
                            page_name=f"{page_name}_front",
                            read_subjective=False, page="front", dropout=dropout,
                            segments=segments, faint_fallback=faint_fallback,
                            skip_align=True)
    if not result.get("student_no") and back_aligned is not None:
        back_res = recognize_card(back_aligned, template, debug_dir=debug_dir,
                                  page_name=f"{page_name}_back",
                                  read_subjective=False, page="back", dropout=dropout,
                                  segments=segments, faint_fallback=faint_fallback)
        if back_res.get("student_no"):
            result["student_no"] = back_res["student_no"]
        result["choices"].update(back_res.get("choices", {}))
        result["choice_ambiguous"].update(back_res.get("choice_ambiguous", {}))
        result["flags"].extend(back_res.get("flags", []))

    if mode == "omr" and read_subjective:
        for src, pg in ((front_aligned, "front"), (back_aligned, "back")):
            if src is None:
                continue
            sub = recognize_card(src, template, read_subjective=True, page=pg,
                                 dropout=dropout, segments=segments,
                                 faint_fallback=faint_fallback,
                                 skip_align=(pg == "front"))
            result["sub_scores"].update(sub["sub_scores"])
            result["sub_ambiguous"].update(sub["sub_ambiguous"])
            for f in sub["flags"]:
                if f not in result["flags"]:
                    result["flags"].append(f)
    elif mode == "llm" and (llm_client is not None or essay_crop_dir):
        defer = llm_client is None and bool(essay_crop_dir)
        if not defer:
            result["essay_comments"] = {}
        if defer:
            os.makedirs(essay_crop_dir, exist_ok=True)
        scheme = template.get("score_scheme", {})
        for sid, reg in template.get("essay_regions", {}).items():
            # 按题关闭批改（v1.25.11）：设置弹窗里可勾掉不批的主观题
            if reg.get("grade") is False:
                result["sub_scores"][sid] = None
                continue
            src = front_aligned if reg.get("page", "front") == "front" else back_aligned
            if src is None:
                result["flags"].append(f"{sid} 区域缺失（无对应面图）")
                result["sub_scores"][sid] = None
                continue
            crop = crop_region(src, reg["rect"])
            if crop is None or crop.size == 0:
                result["flags"].append(f"{sid} 截图失败")
                result["sub_scores"][sid] = None
                continue
            # 空白答题区（只有印刷题号/虚线）跳过 LLM 省 token（v1.25.11）
            if crop_is_blank(crop):
                result["sub_scores"][sid] = None
                result["flags"].append(f"{sid} 空白（未批改）")
                continue
            mx = ((sub_max_map or {}).get(sid) or reg.get("max_score")
                  or scheme.get("subjective_max", {}).get(sid))
            # 智能阅题面：模板里填了题干就用「题号+题干」，没有则用题号兜底
            # （旧模板无 problem 字段，.get 兜底不报错）
            prob = (reg.get("problem") or "").strip()
            q_text = f"{sid} {prob}" if prob else sid
            # 评分材料 = 参考答案(answer) + 评分标准(rubric，v1.25.6 拆分字段)
            rubric = "\n".join(
                x.strip() for x in (reg.get("answer", ""), reg.get("rubric", ""))
                if (x or "").strip())
            if defer:
                # 后台批改模式：只落盘裁图+批改材料，客观题不等网络
                fn = os.path.join(essay_crop_dir,
                                  f"{page_name}_{sid}.jpg")
                save_image(fn, crop)
                result.setdefault("essay_crops", {})[sid] = fn
                result.setdefault("essay_meta", {})[sid] = {
                    "q_text": q_text, "max": mx, "rubric": rubric}
                result["sub_scores"][sid] = None
                continue
            try:
                gr = llm_client.grade_subjective(crop, q_text, mx, rubric)
                result["sub_scores"][sid] = gr.get("score")
                if gr.get("comment"):
                    result["essay_comments"][sid] = gr["comment"]
                if gr.get("error"):
                    result["flags"].append(f"{sid} 智能阅：{gr['error']}")
            except Exception as e:
                result["flags"].append(f"{sid} 智能阅异常: {e}")
                result["sub_scores"][sid] = None
    # mode == "none" 或 read_subjective=False：sub_scores 保持空

    if debug_dir:
        os.makedirs(debug_dir, exist_ok=True)
        save_image(os.path.join(debug_dir, f"{page_name}_front.png"), front_aligned)
        if back_aligned is not None:
            save_image(os.path.join(debug_dir, f"{page_name}_back.png"), back_aligned)
    return result


def draw_debug(aligned, template, result):
    """把识别结果画回图上（绿色=识别值，红色=可疑）。"""
    img = aligned.copy()
    H, W = img.shape[:2]
    scale = min(W, H)

    def _circle(g):
        ox = g["origin_x"] * W
        oy = g["origin_y"] * H
        sx = g["step_x"] * W
        sy = g["step_y"] * H
        r = g.get("radius", 0.01) * scale
        rows = int(g["rows"])
        cols = int(g["cols"])
        return ox, oy, sx, sy, r, rows, cols

    # 考号
    if "student_no" in template.get("grids", {}):
        g = template["grids"]["student_no"]
        ox, oy, sx, sy, r, rows, cols = _circle(g)
        for j in range(cols):
            cx = ox + j * sx
            for i in range(rows):
                cy = oy + i * sy
                cv2.circle(img, (int(cx), int(cy)), int(r), (0, 200, 200), 1)

    # 选择题
    choices_def = template.get("grids", {}).get("choices")
    if choices_def:
        blocks = choices_def if isinstance(choices_def, list) else [choices_def]
        blocks = _sort_blocks_yx(blocks)
        qno = 1
        for g in blocks:
            ox, oy, sx, sy, r, rows, cols = _circle(g)
            options = g.get("options", ["A", "B", "C", "D"])
            for i in range(rows):
                cy = oy + i * sy
                for j in range(cols):
                    cx = ox + j * sx
                    color = (0, 200, 0)  # 绿：普通
                    cur = qno + i
                    if cur in result.get("choice_ambiguous", {}):
                        color = (0, 0, 255)
                    elif result.get("choices", {}).get(cur) == options[j]:
                        color = (0, 255, 0)
                    cv2.circle(img, (int(cx), int(cy)), int(r), color, 2)
                # 标注题号
                q = result.get("choices", {}).get(cur)
                if q is not None:
                    cv2.putText(img, str(q), (int(ox) - 60, int(cy) + 6),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 0), 2)
            qno += rows

    # 主观题分数
    for sid, g in template.get("sub_score_grids", {}).items():
        ox, oy, sx, sy, r, rows, cols = _circle(g)
        for j in range(cols):
            cx = ox + j * sx
            for i in range(rows):
                cy = oy + i * sy
                cv2.circle(img, (int(cx), int(cy)), int(r), (200, 100, 0), 1)
        score = result.get("sub_scores", {}).get(sid)
        if score is not None:
            cv2.putText(img, f"{sid}={score}", (int(ox), int(oy) - 20),
                        cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 100, 255), 2)
        else:
            cv2.putText(img, f"{sid}=??", (int(ox), int(oy) - 20),
                        cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 255), 2)
    return img


# ---------------- 测试用：合成答题卡 ----------------

def make_synthetic_card(student_no="0060040112", choices=None, sub_scores=None,
                        size=(2100, 3400), questions=50, options=["A", "B", "C", "D"]):
    """
    生成一张测试答题卡（白底黑框+涂点），用于在没有扫描仪时验证识别逻辑。
    """
    W, H = size
    img = np.full((H, W, 3), 255, dtype=np.uint8)
    # 外框贴整图边缘（真实答题卡外框≈纸张边缘，这样纠偏后模板坐标零偏移）
    cv2.rectangle(img, (0, 0), (W - 1, H - 1), (0, 0, 0), 3)
    # 标题
    cv2.putText(img, "测试答题卡", (W // 2 - 200, 120), cv2.FONT_HERSHEY_SIMPLEX, 2.0, (0, 0, 0), 4)

    choices = choices or {}
    sub_scores = sub_scores or {"主观1": 12, "主观2": 8}

    # 选择题区：50 行 × 4 列
    ox, oy = 300, 400
    dx, dy, r = 90, 45, 15
    for i in range(questions):
        cy = oy + i * dy
        for j, opt in enumerate(options):
            cx = ox + j * dx
            cv2.circle(img, (cx, cy), r, (0, 0, 0), 2)
            if choices.get(i + 1) == opt:
                cv2.circle(img, (cx, cy), r - 3, (0, 0, 0), -1)
        cv2.putText(img, str(i + 1), (ox - 70, cy + 7), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 2)

    # 考号区：10 位数 × 10 候选值（0-9）
    ox2, oy2 = 1400, 400
    dx2, dy2, r2 = 45, 45, 15
    for col in range(10):
        cx = ox2 + col * dx2
        digit = int(student_no[col]) if col < len(student_no) else 0
        for v in range(10):
            cy = oy2 + v * dy2
            cv2.circle(img, (cx, cy), r2, (0, 0, 0), 2)
            if v == digit:
                cv2.circle(img, (cx, cy), r2 - 3, (0, 0, 0), -1)
    cv2.putText(img, "考号", (ox2, oy2 - 30), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 0), 2)

    # 主观题分数区：每个大题 2 个数位 × 10 候选值
    ox3, oy3 = 300, 400 + questions * dy + 200
    sidx = 0
    for sid, score in sub_scores.items():
        s = str(score).zfill(2)
        for col in range(2):
            cx = ox3 + sidx * (2 * dx2 + 40) + col * dx2
            for v in range(10):
                cy = oy3 + v * dy2
                cv2.circle(img, (cx, cy), r2, (0, 0, 0), 2)
                if v == int(s[col]):
                    cv2.circle(img, (cx, cy), r2 - 3, (0, 0, 0), -1)
        cv2.putText(img, sid, (ox3 + sidx * (2 * dx2 + 40), oy3 - 30),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 0), 2)
        sidx += 1
    return img
