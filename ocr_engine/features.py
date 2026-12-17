# -*- coding: utf-8 -*-
"""单词格特征提取（训练与推理共用同一份代码）。

为什么要单独抽出来：特征口径一旦在训练脚本和引擎里各写一份，
早晚漂移（预处理参数、尺寸、HOG 参数改一处忘一处），
训出来的分类器在推理时莫名其妙不生效——且极难排查。
本模块是「口���的唯一来源」：
  - train_cell_classifier.py 用它提特征训练；
  - engine.classify_cell 用它提特征推理。

依赖：cv2 + numpy（不引入 sklearn / torch，保持零重依赖）。
"""
import cv2
import numpy as np

CELL_W, CELL_H = 64, 32   # 特征图尺寸
HOG_BINS = 9              # 方向分箱数
BLOCK = 8                 # 像素块大小（8x8 → 4x4 归一化）
MIN_INK = 60              # 墨迹像素下限（低于此视为空白格）
#  空白格判定的实测依据（2026-11-10）：纯白格预处理后墨迹像素 = 0，
#  真实手写格 = 3700~5900。取 60 作阈值，两侧都留了极大余量。
#
#  ⚠ 2026-11-11 更正：MIN_INK=60 **太松，判不住真空白**。
#  拿人工标注真值（目视原图）实测：
#     空白格的墨迹其实是 79~931 px（残留的印刷下划线 + 纸纹），
#     全被当成了「有墨」→ 空白格进了训练集、判分时给出「学生答了 X」。
#  墨迹量本身也不可靠：分布是连续单峰（P5=519 → P99=7510），
#  找不到能同时低漏判、低误杀的分界（实测误杀 1~22%）。
#  → **空白判定改用「开放识别结果里没有字母」**（fuzzy_match.has_letters）：
#     空白格的识别输出是 '' / '_' / ';' / '59' / '50' / '二'，全是数字符号；
#     实测 15/16 正确、**误杀 0**。
#  这里保留 MIN_INK 只作「极端空白」的一层兜底（纯白格），不作为主判据。
MIN_INK_STRICT = 60      # 仅用于「完全没有任何墨迹」的极端情况
MIN_INK = 60             # 兼容旧名：现只当兜底，主判据在引擎层

# 遮印刷题号区宽度（占格宽比例）—— **训练与推理的唯一来源**
#
# 2026-11-11 实测（output/exp_prep_tuning.py + exp_mask_holdout.py +
#                  exp_mask_strategies.py + exp_mask_strategies2.py）：
#   格子里印着**印刷体题号**，紧贴学生手写词左边，OCR 会一起读进来
#   （'59 hasbe' / '3 connect' / 'i9ishs'）—— **39% 的格子中招**。
#   判分侧 clean() 只能剥掉「数字+空格」前缀，粘连的剥不掉。
#
#   ⚠ **0.18 这条路已否决**（2026-11-11）：固定 18% 会**削掉学生手写的
#     首字母**。铁证：output/pilot_fill/cells/page_017/62.png
#       印刷题号「62」已被切到只剩一丝（列 0-7），
#       手写 t 从列 ~24 开始 → 遮 18%（55 列）→ 'techniques' 变 'echniques'
#       （判分层因模糊匹配仍判对，但**识别层被削坏了**）。
#     A 卷 66 格真值实测字符级：0.12 → 80.2% / 0.18 → 78.6%
#     —— 去掉数字噪声本该让字符级**上升**，却**下降**，正是削到手写所致。
#     判分层 89.4% → 92.4% 的「提升」只是抵消了识别层的下降，**不是净收益**。
#
#   → 现值保持 **0.12**（= v1.30.15 生产行为，不引入新风险）。
#
# ★ 安全自适应遮罩（2026-11-11 实测最优，output/exp_mask_strategies2.py
#   + exp_safe_mask_verify.py + exp_mask_algo_select.py）：
#   固定比例的根本问题是「一刀切」——题号印得靠左的格子没事，
#   印得靠右/被切掉的格子就把学生手写的首字母削了。
#   改成**按内容定宽**：只遮到「手写主体左端」之前，
#   能分出独立题号墨块时精确遮到该块末尾。
#   A 卷 66 格真值实测（output/exp_mask_algo_select.py，6 变体正面对比）：
#       固定 0.12 → 字符级 80.2% 词级 31.8% 带数字 27.3% 判分 89.4%
#       固定 0.18 → 字符级 78.6% 词级 31.8% 带数字  9.1% 判分 92.4%  ← 削手写
#       窄块串     → 字符级 80.9% 词级 43.9% 带数字  3.0% 判分 90.9%  ← 会削手写
#       墨量密度法 → 字符级 82.4% 词级 47.0% 带数字 47.0% 判分 90.9%  ← 去不掉题号
#       ★合并块+单窄块 → 字符级 83.0% 词级 45.5% 带数字 10.6% 判分 92.4% 漏判 3
#   ★逐格对比（以真值为准）：比固定 0.18 **更好 10 格、更差 0 格**（零回退）。
MASK_QNUM_RATIO = 0.12
# 安全自适应兜底宽度（格宽比例）+ 独立题号块的最小空隙比例
MASK_QNUM_FALLBACK = 0.18
MASK_QNUM_MIN_GAP = 0.02
# 相邻墨块合并的空隙上限（格宽比例）——把「59」这种被拆开的笔画并成一块
MASK_QNUM_MERGE_GAP = 0.015


def _ink_blocks(col_ink, limit, merge_gap=0):
    """逐列墨量 → 连续有墨的列区间列表 [(x0, x1), ...]。

    merge_gap > 0 时，把间隔 ≤ merge_gap 像素的相邻块合并成一块
    （印刷题号是多位数，字形之间常断开 → 不合并会被拆成好几块）。
    """
    raw = []
    inside = False
    for x in range(limit):
        if col_ink[x] > 0 and not inside:
            inside, start = True, x
        elif col_ink[x] == 0 and inside:
            inside = False
            raw.append((start, x - 1))
    if inside:
        raw.append((start, limit - 1))
    if merge_gap <= 0 or not raw:
        return raw
    merged = [list(raw[0])]
    for b in raw[1:]:
        if b[0] - merged[-1][1] - 1 <= merge_gap:
            merged[-1][1] = b[1]
        else:
            merged.append(list(b))
    return [tuple(m) for m in merged]


def qnum_mask_cut(gray, fallback=None, min_gap_ratio=None):
    """**安全自适应**遮题号宽度（像素）—— 训练与推理的唯一来源。

    目标：**只遮印刷题号，绝不削学生手写**。
    规则：
      1. 找「手写主体左端」—— 合并小空隙后，**最长**连续墨块的左端
         （手写词比题号长；手写字母之间也有小空隙 → 先合并）；
      2. 左侧第一个墨块（同样先合并）若**窄**（≤ 15% 格宽）且与后面
         有 ≥ min_gap_ratio 格宽的空隙 → 判定它就是印刷题号，
         **精确**遮到该块末尾；
      3. 否则 → 用 fallback 宽度，但**不许越过手写主体左端**；
      4. 遮完几乎没墨 → 不遮（判断不了就不动）。

    ⚠ 与 MASK_QNUM_RATIO 的关系：fallback 默认取 MASK_QNUM_FALLBACK，
      固定比例 MASK_QNUM_RATIO 仍保留（= 0.12，v1.30.15 行为），
      两者都是**训练/推理共用的唯一来源**。
    """
    if gray is None:
        return 0
    if fallback is None:
        fallback = MASK_QNUM_FALLBACK
    if min_gap_ratio is None:
        min_gap_ratio = MASK_QNUM_MIN_GAP
    th, tw = gray.shape[:2]
    if tw < 10 or th < 1:
        return 0
    col_ink = (gray < 200).sum(axis=0)
    merge_gap = max(1, int(tw * MASK_QNUM_MERGE_GAP))
    # ⚠ left_blocks 要扫**全宽**：题号块与手写块之间的空隙可能很大，
    #   若只扫左边 35%，就看不到「题号块后面还有块」→ 判定不出题号。
    left_blocks = _ink_blocks(col_ink, tw, merge_gap=merge_gap)
    all_blocks = left_blocks
    # 手写主体：够宽（≥3% 格宽）的块里最长的那个
    cand = [b for b in all_blocks if (b[1] - b[0] + 1) >= tw * 0.03]
    if not cand:
        return 0
    main_left = max(cand, key=lambda b: (b[1] - b[0]))[0]
    cut = int(tw * fallback)
    if len(left_blocks) >= 2:
        b0 = left_blocks[0]
        if ((b0[1] - b0[0] + 1) <= tw * 0.15
                and left_blocks[1][0] - b0[1] - 1 >= tw * min_gap_ratio):
            cut = min(b0[1] + 1, main_left)          # 精确遮题号块
    else:
        cut = min(cut, main_left)                     # 兜底但不越界
    cut = max(0, min(cut, main_left, tw - 1))
    if int((gray[:, cut:] < 200).sum()) < 20:
        return 0
    return cut


def prep_cell(img):
    """填空格预处理 → 灰度图。

    与 engine._prep_cell 同口径（遮印刷题号区 + 去印刷下划线），
    但不做放大（放大在推理时由 word() 管，这里只要几何一致）。
    """
    if img is None:
        return None
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    gray = gray.copy()
    th, tw = gray.shape[:2]
    if tw == 0 or th == 0:
        return None
    # 遮印刷题号区 —— 与推理侧 engine._prep_cell **同一口径**
    # （都走 qnum_mask_cut；自适应时按内容定宽，绝不削学生手写）
    _cut = qnum_mask_cut(gray)
    if _cut:
        gray[:, :_cut] = 255
    binv = (gray < 200).astype(np.uint8) * 255
    hk = cv2.getStructuringElement(cv2.MORPH_RECT, (max(6, tw // 6), 1))
    hline = cv2.morphologyEx(binv, cv2.MORPH_OPEN, hk)
    gray[hline > 0] = 255                   # 去印刷下划线
    return gray


def resize_cell(gray):
    return cv2.resize(gray, (CELL_W, CELL_H),
                      interpolation=cv2.INTER_AREA)


def hog(gray):
    """HOG 特征向量（float32，已 L2 归一化）。

    自实现（不引 skimage）：梯度幅值 → 方向分箱 → 8x8 块累加 →
    逐块 L2 归一化 → 展平。
    """
    g = resize_cell(gray).astype(np.float32)
    gx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3)
    mag = np.sqrt(gx * gx + gy * gy)
    ang = np.arctan2(gy, gx) % np.pi          # 0..pi（无符号方向）
    bins = np.clip((ang / np.pi * HOG_BINS).astype(np.int32),
                   0, HOG_BINS - 1)
    h, w = mag.shape
    nb_h, nb_w = h // BLOCK, w // BLOCK
    feat = np.zeros((nb_h, nb_w, HOG_BINS), np.float32)
    magc = mag[:nb_h * BLOCK, :nb_w * BLOCK]
    bc = bins[:nb_h * BLOCK, :nb_w * BLOCK]
    for bh in range(nb_h):
        for bw in range(nb_w):
            sl_m = magc[bh * BLOCK:(bh + 1) * BLOCK,
                        bw * BLOCK:(bw + 1) * BLOCK]
            sl_b = bc[bh * BLOCK:(bh + 1) * BLOCK,
                      bw * BLOCK:(bw + 1) * BLOCK]
            for bi in range(HOG_BINS):
                feat[bh, bw, bi] = sl_m[sl_b == bi].sum()
    nrm = np.linalg.norm(feat, axis=2, keepdims=True)
    feat = feat / np.maximum(nrm, 1e-6)
    return feat.reshape(-1).astype(np.float32)


def feature(img):
    """图 → 特征向量（None 表示输入无效**或该格是空白**）。

    空白格返回 None 是必须的：空白格的 HOG 全零，与任何词的特征
    都不像，但余弦相似度照样能算出一个「最近质心」——分类器会把
    空白格判成某个词（2026-11-10 实测：空白格被判成 'without'，
    判分时会给一个根本不存在的「学生答了 without」）。
    空白必须走「没作答」的路子，不是「答错」。
    """
    gray = prep_cell(img)
    if gray is None:
        return None
    if int((gray < 200).sum()) < MIN_INK:
        return None                     # 空白格
    return hog(gray)
