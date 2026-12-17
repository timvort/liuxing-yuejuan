# -*- coding: utf-8 -*-
"""
image_prep.py — LLM 评阅前的图片预处理

复用自 物理自动阅卷/screenshot.py（纯 PIL 实现，与 Qt 无关）。
仅在 LLM 带图对话路径生效，不动 OMR 识别流程。
目的：裁掉答题区截图/扫描图边缘空白与黑框，缩小长边，
      减少视觉模型按像素计费的 token 消耗。
"""
from PIL import Image, ImageChops


def dropout_red(img):
    """红色套印卡退色（drop-out color，Scantron 式）：取 R 通道为工作图。
    红色油墨在 R 通道 ≈ 纸面亮度（实测本卡红印 R 中位 228-232 vs 亮度图
    195-200），黑色/蓝色笔迹三通道都暗（R 中位 50-101）——红底消失、
    笔迹原样保留。返回 3 通道 BGR（R 复制到三路，下游灰度转换即得 R）。
    对无红色内容的输入（灰度档案/黑白卡）自动原样返回。
    注意：学生用红笔涂写会一起消失——答题卡须要求黑/蓝笔（套色卡惯例）。"""
    import cv2
    import numpy as np
    if img is None or img.ndim != 3 or img.shape[2] != 3:
        return img
    b = img[:, :, 0].astype(int)
    r = img[:, :, 2].astype(int)
    # 偏红像素（R-B>40）占比 <0.4%：无红色内容（红印通常占卡面 2-10%；
    # 灰度图为 0%）。不能用全图中位数判——白底会把中位数稀释成 0。
    if float(np.mean((r - b) > 40)) < 0.004:
        return img
    rr = img[:, :, 2]
    return cv2.merge([rr, rr, rr])


def looks_color(img):
    """图像是否含红色内容（红卡判定，与 dropout_red 的守卫同一判据）。
    用偏红像素（R-B>40）占比而非中位数——白底会把中位数稀释成 0。"""
    import numpy as np
    if img is None or img.ndim != 3 or img.shape[2] != 3:
        return False
    r = img[:, :, 2].astype(int)
    b = img[:, :, 0].astype(int)
    return float(np.mean((r - b) > 40)) >= 0.004


def is_inverted(img, threshold=60):
    """整页灰度中位数 < threshold 视为反相图（底片）。"""
    import cv2
    import numpy as np
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    return float(np.median(g)) < threshold


def ensure_paper_bright(img, threshold=60):
    """纸面应为亮色：整页灰度中位数 < threshold 视为反相图（个别驱动/桥接通道
    会输出底片），自动反转修复。输入输出均为 ndarray（BGR 或灰度）。
    返回 (修复后图, 是否发生了反转)。正常图原样返回，零开销。
    注意 threshold 不能太高：合法扫描也可能整体偏灰（实测中位数 ~94），
    而真底片（白纸反相）中位数通常 <40（实测 12-35）。
    v1.25.13：红卡不要直接用本函数判定——去红前曝光偏暗的正常件会被
    误判成底片；应先 dropout_red 出探测图调 is_inverted，翻转作用于原图。"""
    import cv2
    if is_inverted(img, threshold):
        return cv2.bitwise_not(img), True
    return img, False


def fix_stripe_defects(img, min_dev=15.0, max_band=48, max_gain=1.5,
                       paper_min=170.0, feather=3):
    """固定竖条纹清除（v1.27.3）：CIS 扫描仪传感器坏元/玻璃灰尘/贴纸蹭脏
    会产生【位置固定、贯穿整幅】的竖向暗/亮条纹（130711 批 WIA 通道、
    双机部署的另一台设备都出现过）；抗条纹模糊只是把它糊开，本函数
    真正把它校掉。

    原理：每列的「纸面电平」（85 分位——墨迹稀疏，85 分位落在纸面）对照
    宽窗中值基线；偏离 ≥min_dev（默认 15，≈7% 纸面电平——必须是肉眼
    可见、识别相关的强度才动手；2026-10-29 实测 081016 批 dev 10-11 的
    单列弱纹校正会翻转 38 处临界读数，弱纹交给局部纸面阈值+抗条纹
    模糊）的窄带（宽 ≤max_band）判定为条纹，按 base/prof 增益逐列校正
    （乘性校正保持"填涂相对纸面的暗度"——淡涂点与纸面一起被校正，
    阈值语义不变）。带边 feather 列线性过渡防接缝。

    三道守卫（净页零改动、卡上印刷内容不误伤）：
    ① 基线须亮（>paper_min）——只在纸面上工作，扫描仪黑背景不碰；
    ② 带宽 ≤max_band——宽阴影带是光照问题（照明归一化/套准配准的
      既有机制管），不是固定缺陷，乱校会把整页压花；
    ③ 边距守卫——真传感器条纹贯穿整幅【含上下空白边距】，而卡上印刷
      竖线（右边框等）只在卡面内、边距处是白纸。只校"上下边距同一列
      也出现同向偏离"的带，印刷框线不会被抹掉。

    返回 (校正后图, 校正列数)。无条纹时原对象原样返回（bitwise 零改动，
    幂等——校正过的图再进一遍判不出带）。周期性滚轴纹（振幅均匀分布
    在所有列、中值基线跟踪其均值）偏离不到门槛，仍由抗条纹模糊管。"""
    import cv2
    import numpy as np
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    H, W = g.shape
    if W < 400 or H < 400:
        return img, 0
    # 纸面电平剖面（行抽样 1/4 提速；条纹沿 y 均匀，抽样无偏）
    prof = np.percentile(g[::4], 85, axis=0).astype(np.float32)
    u8 = np.clip(prof, 0, 255).astype(np.uint8)
    base = cv2.medianBlur(u8.reshape(1, -1), 97).ravel().astype(np.float32)
    dev = base - prof                      # >0 暗条纹，<0 亮条纹
    on_paper = base > paper_min
    mask = on_paper & (np.abs(dev) >= min_dev)

    # 上下边距守卫：同列在边距处也须同向偏离（见 docstring ③）
    my = max(4, int(H * 0.06))
    mprof_t = np.percentile(g[:my:2], 85, axis=0).astype(np.float32)
    mprof_b = np.percentile(g[H - my::2], 85, axis=0).astype(np.float32)
    ok = mask.copy()
    xs = np.where(mask)[0]
    if len(xs) == 0:
        return img, 0
    # 连续段处理
    runs = []
    s = xs[0]
    prev = xs[0]
    for x in xs[1:]:
        if x != prev + 1:
            runs.append((s, prev + 1))
            s = x
        prev = x
    runs.append((s, prev + 1))

    gain = np.ones(W, np.float32)
    n_cols = 0
    for x0, x1 in runs:
        if x1 - x0 > max_band:
            continue                        # 守卫②：宽带不碰
        # 边距参照 = 带两侧各 band+20px 的干净列中位数
        lo = max(0, x0 - max_band - 20)
        hi = min(W, x1 + max_band + 20)
        ref_t = float(np.median(mprof_t[lo:x0])) if x0 - lo >= 8 else None
        ref_t2 = float(np.median(mprof_t[x1:hi])) if hi - x1 >= 8 else None
        ref_t = min(v for v in (ref_t, ref_t2) if v is not None) \
            if (ref_t is not None or ref_t2 is not None) else None
        ref_b = float(np.median(mprof_b[lo:x0])) if x0 - lo >= 8 else None
        ref_b2 = float(np.median(mprof_b[x1:hi])) if hi - x1 >= 8 else None
        ref_b = min(v for v in (ref_b, ref_b2) if v is not None) \
            if (ref_b is not None or ref_b2 is not None) else None
        mt = float(np.median(mprof_t[x0:x1]))
        mb = float(np.median(mprof_b[x0:x1]))
        margin_hit = False
        if ref_t is not None and abs(ref_t - mt) >= 0.5 * min_dev \
                and np.sign(ref_t - mt) == np.sign(dev[x0:x1].mean()):
            margin_hit = True
        if ref_b is not None and abs(ref_b - mb) >= 0.5 * min_dev \
                and np.sign(ref_b - mb) == np.sign(dev[x0:x1].mean()):
            margin_hit = True
        if not margin_hit:
            ok[x0:x1] = False               # 守卫③：印刷竖线，放过
            continue
        gg_run = np.clip(base[x0:x1] / np.maximum(prof[x0:x1], 1.0),
                         1.0 / max_gain, max_gain)
        # 校正区间向外扩 feather 列：坡道落在带外干净纸上（增益≈1），
        # 带内拿满增益——若坡道放在带内，边缘列残留偏离会在下一次
        # 调用再次触发（非幂等）。
        ex0 = max(0, x0 - feather)
        ex1 = min(W, x1 + feather)
        gg = np.ones(ex1 - ex0, np.float32)
        off = x0 - ex0
        gg[off:off + (x1 - x0)] = gg_run
        w = np.ones(ex1 - ex0, np.float32)
        f_in = min(feather, x0 - ex0) if ex0 > 0 or x0 > 0 else 0
        f_out = min(feather, ex1 - x1)
        if f_in:
            w[:f_in] = np.linspace(0.0, 1.0, f_in + 2)[1:-1]
        if f_out:
            w[-f_out:] = np.linspace(1.0, 0.0, f_out + 2)[1:-1]
        gain[ex0:ex1] = 1.0 + w * (gg - 1.0)
        n_cols += x1 - x0
    if n_cols == 0:
        return img, 0
    out = img.astype(np.float32) * gain[None, :, None] \
        if img.ndim == 3 else img.astype(np.float32) * gain[None, :]
    return np.clip(out, 0, 255).astype(np.uint8), n_cols


def paper_bbox_aspect(img):
    """检测纸张亮区（相对暗滚轴底）的像素高宽比。不可信时返回 None。

    判据：亮度 >150 的行/列占比 >0.5 视为纸（实测滚轴底 ~70、纸面
    中位 ~222-225）；纸的宽或高不足画幅 25% 视为检测不可信。"""
    import cv2
    import numpy as np
    gray = img if img.ndim == 2 else cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    H, W = gray.shape[:2]
    bright = (gray > 150).astype(np.uint8)
    ys = np.where(bright.mean(axis=1) > 0.5)[0]
    xs = np.where(bright.mean(axis=0) > 0.5)[0]
    if len(ys) < 10 or len(xs) < 10:
        return None
    pw, ph = int(xs.max() - xs.min()), int(ys.max() - ys.min())
    if pw < 0.25 * W or ph < 0.25 * H:
        return None
    return ph / float(pw)


def normalize_paper_to_aspect(img, target, tol=0.05):
    """把图像里纸张/画布的像素高宽比重采样到 target（偏差 ≤tol 不动，零开销）。

    背景（2026-10-25 晚 21:38 批 4/11 考号失败根因）：DR-G2090 驱动
    纵向分辨率逐批漂移，同一张卡实测纸张像素比 1.385/1.48/1.85 三种
    出图；align_card 按设计保持纸张比例 → 对齐画布比例跟着变 → 模板
    归一化网格整体错位（考号行距最密先死）。修法：模板声明对齐画布的
    标定比例（aligned_aspect/aligned_aspect_tol），识别在对齐成功后实测
    画布比例、超界就把整图纵向重采样回声明值——驱动怎么漂都归一到
    校准几何。注意必须在 align 之后做：英语卡原扫描是横向的（纸比
    0.94），对齐画布是竖向的（1.386），原始图上的比例对模板无意义。
    只做整图缩放，不碰任何识别阈值；未声明 aligned_aspect 的模板不走
    本函数（行为与 v1.25.x 一致）。"""
    import cv2
    a = paper_bbox_aspect(img)
    if a is None or a <= 0:
        return img
    f = float(target) / a
    if abs(f - 1.0) <= tol or not (0.6 <= f <= 1.6):
        return img
    new_h = int(round(img.shape[0] * f))
    interp = cv2.INTER_AREA if new_h < img.shape[0] else cv2.INTER_LINEAR
    return cv2.resize(img, (img.shape[1], new_h), interpolation=interp)


def normalize_paper_aspect(img, expect_ratio=297.0 / 210.0, tol=0.035):
    """把进纸扫描的画幅重采样为 A4 宽高比（恢复正方形像素），修驱动压扁出图。

    v1.25.13 重写：不再做四边形检测——进纸出图纸充满画幅，检出的"纸张"
    往往是卡面装饰框/答题框，比例随页面内容漂移（2026-10-25 在去红图上
    误测 0.69，整批图被拉长 2 倍毁掉考号）。改为直接以画幅高宽比为准：
    A4 附近（1.25-1.60，容差 3.5%）视为正常原样返回；压扁形态
    （0.85-1.25，历史驱动压扁实测 0.92-1.05）按比例拉回 1.414（幅度
    ≤1.6 倍）；其余形态（横放/极端）一律不动。
    v1.26.0 注：本函数按画幅比例工作，隐含"纸充满画幅"假设，对纸张
    真实比例非 A4 的卡（通用练习卡 ~1.43-1.48、英语卡 0.94）会误拉
    变形——识别入口已改用按模板 paper_aspect 的 normalize_paper_to_aspect，
    扫描收包路径不再调用本函数（保留供离线脚本/测试用）。"""
    import cv2
    H, W = img.shape[:2]
    ratio = H / float(W)
    if abs(ratio - expect_ratio) / expect_ratio <= tol:
        return img
    if not (0.85 <= ratio <= 1.25):
        return img
    new_h = int(round(W * expect_ratio))
    interp = cv2.INTER_AREA if new_h < H else cv2.INTER_LINEAR
    return cv2.resize(img, (W, new_h), interpolation=interp)

def strip_black_border(img, dark=70, ratio=0.55, max_crop_frac=0.2):
    """裁掉截图最边缘的黑框（阅卷平台/截图区域可能带入深色边框）。
    判定：从四边逐行/列推进，该行/列暗像素占比 ≥ ratio 即视为黑框；
    每边最多裁掉 max_crop_frac，避免误伤深色答题内容。
    返回 (裁剪后图片, 是否发生裁剪)。"""
    gray = img.convert("L")
    w, h = gray.size
    px = gray.load()

    def row_dark_ratio(y):
        cnt = 0
        for x in range(w):
            if px[x, y] < dark:
                cnt += 1
        return cnt / w

    def col_dark_ratio(x):
        cnt = 0
        for y in range(h):
            if px[x, y] < dark:
                cnt += 1
        return cnt / h

    top = 0
    while top < int(h * max_crop_frac) and row_dark_ratio(top) >= ratio:
        top += 1
    bottom = h
    while bottom > h - int(h * max_crop_frac) and row_dark_ratio(bottom - 1) >= ratio:
        bottom -= 1
    left = 0
    while left < int(w * max_crop_frac) and col_dark_ratio(left) >= ratio:
        left += 1
    right = w
    while right > w - int(w * max_crop_frac) and col_dark_ratio(right - 1) >= ratio:
        right -= 1

    box = (left, top, right, bottom)
    if box == (0, 0, w, h) or right - left < 60 or bottom - top < 40:
        return img, False
    return img.crop(box), True


def strip_thin_frame(img, scan=20, gray=230, ratio=0.3):
    """裁掉贴边的细灰/黑框线（1-5px，亮度不够黑，strip_black_border 的 55%/70 阈值抓不到）。
    判定：每边 scan px 范围内，某行/列灰度 < gray 的像素占比 >= ratio 即视为框线，
    取最深处框线位置裁过它。手写笔迹不可能单列覆盖 30% 全高，不会误伤。
    返回 (裁剪后图片, 是否发生裁剪)。"""
    gray_img = img.convert("L")
    w, h = gray_img.size
    px = gray_img.load()

    def row_is_line(y):
        return sum(1 for x in range(w) if px[x, y] < gray) / w >= ratio

    def col_is_line(x):
        return sum(1 for y in range(h) if px[x, y] < gray) / h >= ratio

    top = 0
    for y in range(min(scan, h // 4)):
        if row_is_line(y):
            top = y + 1
    bottom = h
    for y in range(h - 1, max(h - 1 - scan, h * 3 // 4), -1):
        if row_is_line(y):
            bottom = y
    left = 0
    for x in range(min(scan, w // 4)):
        if col_is_line(x):
            left = x + 1
    right = w
    for x in range(w - 1, max(w - 1 - scan, w * 3 // 4), -1):
        if col_is_line(x):
            right = x

    if (left, top, right, bottom) == (0, 0, w, h):
        return img, False
    if right - left < 60 or bottom - top < 40:
        return img, False
    return img.crop((left, top, right, bottom)), True


def auto_crop(path, padding=20):
    """自动裁剪图片边距：先裁黑框，再裁空白边缘，只保留答题内容区，减少 token 消耗。
    背景色取四角像素均值（卷面一般是白色，可兼容平台浅色边框）。
    原地覆盖保存。
    裁剪成功返回 ((原宽,原高), (新宽,新高))；未裁剪/失败返回 None。"""
    try:
        img = Image.open(path)
        if img.mode != "RGB":
            img = img.convert("RGB")
        ow, oh = img.size
        # 第 1 层：先裁掉最边缘可能存在的黑框
        img, black_cropped = strip_black_border(img)
        w, h = img.size
        # 第 2 层：再裁贴边的细灰/黑框线（1-5px 细线，第 1 层阈值抓不到）
        img, frame_cropped = strip_thin_frame(img)
        black_cropped = black_cropped or frame_cropped
        w, h = img.size
        # 估计背景色：四角各取 5×5 区域均值，再逐通道取最大。
        # 用最大而不用均值：单个角落有阴影/污渍（如拍照暗角）不会把 bg 拉低，
        # 否则整页白纸都会被误判成"墨迹"导致包围盒失效
        corner_means = []
        for cx, cy in [(2, 2), (w - 3, 2), (2, h - 3), (w - 3, h - 3)]:
            vals = [img.getpixel((cx + dx, cy + dy)) for dy in range(-2, 3) for dx in range(-2, 3)]
            corner_means.append(tuple(sum(v[i] for v in vals) // 25 for i in range(3)))
        bg_color = tuple(max(c[i] for c in corner_means) for i in range(3))
        bg = Image.new("RGB", img.size, bg_color)
        diff = ImageChops.difference(img, bg)
        # 阈值化，忽略轻微噪点和色差
        diff = diff.point(lambda v: 255 if v > 24 else 0)
        # 缩到 1/4 再取包围盒：孤立噪点被双线性平均掉（4×4 块均摊后 <60），
        # 真实笔迹（2px 以上笔画）保留；比逐像素过滤快得多
        sw, sh = max(1, w // 4), max(1, h // 4)
        small = diff.resize((sw, sh), Image.BILINEAR)
        small = small.point(lambda v: 255 if v > 60 else 0)
        bbox = small.getbbox()
        if bbox:
            bbox = (bbox[0] * 4, bbox[1] * 4, min(w, bbox[2] * 4 + 4), min(h, bbox[3] * 4 + 4))
        if not bbox:
            # 全图无内容：仅裁过黑框才保存，否则不动
            if black_cropped:
                img.save(path, "PNG")
                return (ow, oh), (w, h)
            return None
        # 加边距，避免裁到笔迹
        pad = 30  # 稍大边距，防止贴边裁掉手写内容
        x1 = max(0, bbox[0] - pad)
        y1 = max(0, bbox[1] - pad)
        x2 = min(w, bbox[2] + pad)
        y2 = min(h, bbox[3] + pad)
        nw, nh = x2 - x1, y2 - y1
        white_changed = not (nw >= w * 0.95 and nh >= h * 0.95)
        # 裁结果太小可能是噪点误判：只保留黑框裁剪结果
        if nw < 60 or nh < 40:
            if black_cropped:
                img.save(path, "PNG")
                return (ow, oh), (w, h)
            return None
        if white_changed:
            img.crop((x1, y1, x2, y2)).save(path, "PNG")
            return (ow, oh), (nw, nh)
        if black_cropped:
            img.save(path, "PNG")
            return (ow, oh), (w, h)
        return None
    except Exception:
        return None


def _diff_from_bg(img, thresh=24):
    """图片与背景色（四角均值）的差异图，已阈值化。供 auto_crop / is_blank 复用。"""
    if img.mode != "RGB":
        img = img.convert("RGB")
    w, h = img.size
    corners = [img.getpixel(p) for p in [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)]]
    bg_color = tuple(sum(c[i] for c in corners) // 4 for i in range(3))
    bg = Image.new("RGB", img.size, bg_color)
    diff = ImageChops.difference(img, bg)
    return diff.point(lambda v: 255 if v > thresh else 0), img


def is_blank(path):
    """判断截图是否基本没有手写内容（空白卷）。True=空白，可跳过 AI 调用省 token。"""
    try:
        img = Image.open(path)
        w, h = img.size
        diff, _ = _diff_from_bg(img)
        if not diff.getbbox():
            return True
        # 阈值化后只剩 0/255，非零像素即"墨迹"，占比过低视为空白
        ink = diff.histogram()[255]
        return ink < w * h * 0.0005
    except Exception:
        return False


def shrink_image(path, max_side=1568):
    """图片长边超过 max_side 时等比缩小（图片 token 按像素计费，超大图纯浪费）。
    原地覆盖保存。
    缩放成功返回 ((原宽,原高), (新宽,新高))；未缩放/失败返回 None。"""
    try:
        img = Image.open(path)
        w, h = img.size
        if max(w, h) <= max_side:
            return None
        scale = max_side / max(w, h)
        nw, nh = round(w * scale), round(h * scale)
        img.resize((nw, nh), Image.LANCZOS).save(path, "PNG")
        return (w, h), (nw, nh)
    except Exception:
        return None
