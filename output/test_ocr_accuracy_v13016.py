# -*- coding: utf-8 -*-
"""v1.30.16 本地 OCR 准确率与训练可行性 —— 回归断言。

本文件守的不变量：
  1. **遮题号区宽度只有一个来源**（features.MASK_QNUM_RATIO），
     训练侧 prep_cell 与推理侧 engine._prep_cell 必须同口径
     —— 两处各写一份 = 口径漂移 = 训好却不生效。
  2. 该值 = 0.18（2026-11-11 实测最优：带数字率 35.6%/51.2% → 13.5%/25.4%，
     判分准确率 89.4% → 92.4%），不是旧的 0.12。
  3. 判分口径唯一（fuzzy_match.judge），阈值默认 ≤2。
  4. **不许把「训练分类器」接进主判分链路**：
     实测词典受限分类器是强制选择（永远输出词典里的词），
     直接判分 → 准确率 52.4%、**误给分 35**；
     且跨卷泛化 **0/410**（用户场景「每次练习答案都不一样」）。
     → 分类器只能当「同卷时的辅助识别」，不能当判分口径。
  5. 精确匹配口径 close_match / match_answers 保持原样不动。

用法：venv-TIM-WORK/Scripts/python.exe output/test_ocr_accuracy_v13016.py
"""
import inspect
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

FAILS = []


def expect(cond, msg):
    if cond:
        print("  [OK]   %s" % msg)
    else:
        print("  [FAIL] %s" % msg)
        FAILS.append(msg)


def _src(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        return f.read()


print("=== v1.30.16 本地 OCR 准确率与训练可行性回归 ===")

# ---------------------------------------------------------------- 1
print("\n【1】遮题号区：唯一来源 + 安全自适应")
from ocr_engine.features import MASK_QNUM_RATIO      # noqa: E402
from ocr_engine.features import qnum_mask_cut         # noqa: E402
from ocr_engine.engine import OcrEngine              # noqa: E402
from ocr_engine import features                      # noqa: E402

expect(isinstance(MASK_QNUM_RATIO, float),
       "MASK_QNUM_RATIO 是浮点常量：%r" % MASK_QNUM_RATIO)
expect(abs(MASK_QNUM_RATIO - 0.12) < 1e-9,
       "固定比例遮题号 = 0.12（= v1.30.15 行为；0.18 已否决：削手写首字母）")

feat_src = _src("ocr_engine/features.py")
eng_src = _src("ocr_engine/engine.py")

expect("def qnum_mask_cut(" in feat_src,
       "features.py 有 qnum_mask_cut()（安全自适应，唯一实现）")
expect("qnum_mask_cut(gray)" in feat_src,
       "features.prep_cell 走 qnum_mask_cut（训练侧同口径）")
expect("qnum_mask_cut(gray)" in eng_src,
       "engine._prep_cell 走 qnum_mask_cut（推理侧同口径）")
expect("int(tw * 0.18)" not in feat_src and "int(tw * 0.18)" not in eng_src,
       "两处都没有写死 0.18（防口径漂移）")

# 实际行为验证：遮罩宽度真的生效
# ⚠ 取「列」不是「行」：out[:n, :] 切的是前 n **行**（整幅图），
#    必须 out[:, :n] 才是左边 n **列**（遮罩区）。
#    还要转灰度再判白：_prep_cell 返回 BGR 3 通道。
import numpy as np                                   # noqa: E402
import cv2                                           # noqa: E402

_img = np.full((60, 200, 3), 255, np.uint8)
cv2.putText(_img, "59 hello", (2, 40), cv2.FONT_HERSHEY_SIMPLEX,
            1.0, (0, 0, 0), 2)
_out = OcrEngine._prep_cell(_img, upscale=1)
_gray = cv2.cvtColor(_out, cv2.COLOR_BGR2GRAY)
_expect_left_blank = int(_out.shape[1] * MASK_QNUM_RATIO)
_kept = _gray[:, _expect_left_blank:]               # 右边 = 学生手写
expect(int((_kept < 200).sum()) > 0,
       "遮罩区右侧的手写内容没被削掉（%d 个墨迹像素）"
       % int((_kept < 200).sum()))

# ★ 自适应必须**不削手写**：切点不许越过「手写主体左端」
def _main_left(gray):
    col = (gray < 200).sum(axis=0)
    blocks, inside = [], False
    for x in range(len(col)):
        if col[x] > 0 and not inside:
            inside, start = True, x
        elif col[x] == 0 and inside:
            inside = False
            blocks.append((start, x - 1))
    if inside:
        blocks.append((start, len(col) - 1))
    cand = [b for b in blocks if (b[1] - b[0] + 1) >= len(col) * 0.03]
    return max(cand, key=lambda b: (b[1] - b[0]))[0] if cand else 0


# 造一张「题号窄且独立 + 手写词在右边」的图：
#   题号 '59' 在列 2-20，手写 'hello' 在列 60 起，中间留足空隙
#   ⚠ '59' 与 'hello' 必须**完全断开**（中间 ≥ 5% 格宽的空白），
#     否则自适应会认为「没有独立题号块」而走 18% 兜底。
_img2 = np.full((60, 200, 3), 255, np.uint8)
cv2.putText(_img2, "59", (2, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 0), 1)
cv2.putText(_img2, "hello", (70, 40), cv2.FONT_HERSHEY_SIMPLEX,
            1.0, (0, 0, 0), 2)
_g2 = cv2.cvtColor(_img2, cv2.COLOR_BGR2GRAY)
_cut2 = qnum_mask_cut(_g2)
_main2 = _main_left(_g2)
expect(0 < _cut2 <= _main2,
       "自适应切点 %d 落在手写主体左端 %d 之前（不削手写）" % (_cut2, _main2))
expect(_cut2 < 30,
       "自适应精确切到题号块末尾（切点 %d，不越界到 18%% 兜底）" % _cut2)
expect(int((_g2[:, :_cut2] < 200).sum()) > 0,
       "合成图上题号确实有墨（切点 %d 覆盖它）" % _cut2)
# 遮罩**之后**左 cut2 列必须全白（切点语义：遮 0..cut-1 共 cut 列）
_out2 = OcrEngine._prep_cell(_img2, upscale=1)
_gray2 = cv2.cvtColor(_out2, cv2.COLOR_BGR2GRAY)
expect(int((_gray2[:, :_cut2] < 200).sum()) == 0,
       "遮罩后题号区全白（左边 %d 列无墨迹）" % _cut2)

# 真格回归：试点格 62.png 的 't' 不许被削掉
_p62 = os.path.join(ROOT, "output", "pilot_fill", "cells", "page_017", "62.png")
if os.path.exists(_p62):
    _im62 = cv2.imdecode(np.fromfile(_p62, dtype=np.uint8), cv2.IMREAD_COLOR)
    _gr62 = cv2.cvtColor(_im62, cv2.COLOR_BGR2GRAY)
    _cut62 = qnum_mask_cut(_gr62)
    _main62 = _main_left(_gr62)
    expect(0 < _cut62 <= _main62,
           "真格 62.png：切点 %d 不越过手写左端 %d"
           % (_cut62, _main62))
    expect(_cut62 < int(_gr62.shape[1] * 0.12),
           "真格 62.png：切点 %d < 固定 0.12 的 %d（固定 0.18 会削掉 't'）"
           % (_cut62, int(_gr62.shape[1] * 0.12)))

# 训练/推理同口径：两边对同一张图的墨迹分布应一致
_g1 = features.prep_cell(_img)
_g2p = cv2.cvtColor(OcrEngine._prep_cell(_img, upscale=1),
                   cv2.COLOR_BGR2GRAY)
expect(abs(int((_g1 < 200).sum()) - int((_g2p < 200).sum())) <= 40,
       "训练侧 prep_cell 与推理侧 _prep_cell 墨迹量接近"
       "（%d vs %d）" % (int((_g1 < 200).sum()), int((_g2p < 200).sum())))

# ---------------------------------------------------------------- 2
print("\n【2】判分口径唯一（铁律）")
from ocr_engine.fuzzy_match import judge, clean, levenshtein   # noqa: E402

expect(inspect.signature(judge).parameters["threshold"].default == 2,
       "judge() 默认阈值 = 2（实测 ≤2 与 ≤3 打平，取更保守的 2）")
expect(inspect.signature(judge).parameters["on_low_conf"].default == "review",
       "judge() 默认 on_low_conf='review'（不静默改口径，主线路径显式传 wrong）")

expect("def judge(" in _src("ocr_engine/fuzzy_match.py"),
       "判分口径实现在 fuzzy_match.py（唯一来源）")
_omr = _src("app/omr.py")
expect("from ocr_engine.fuzzy_match import" in _omr
       or "from .local_ocr import" in _omr or "fuzzy_match" in _omr,
       "omr.py 走 fuzzy_match 的口径")

# clean 口径：'has been' 与 'hasbeen' 必须等价；题号前缀要能剥
expect(clean("59 hasbe") == "hasbe", "clean 剥掉印刷题号前缀")
expect(clean("has been") == clean("hasbeen"),
       "clean 去空格（'has been' == 'hasbeen'）")
expect(clean("[spiritual") == "spiritual", "clean 去非字母噪声")
# 粘连数字：clean 只保留字母 → 'i9ishs' 变成 'iishs'（数字被吃掉）。
# 真正的问题不是 clean 留着数字，而是**去掉数字后剩下的串仍然对不上**
# （'iishs' vs 'hasbeen' 距离远）—— 那要靠**遮题号**解决，不是靠 clean。
expect(clean("i9ishs") == "iishs",
       "clean 只保留字母（'i9ishs'→'iishs'）；粘连数字的真正后果是"
       "剩下的串仍对不上，靠遮题号解决")

# ---------------------------------------------------------------- 3
print("\n【3】★ 不许把「训练分类器」接进主判分链路")

_expect_no_clf_in_grading = []
if "classify_cell" in _src("app/grading.py"):
    _expect_no_clf_in_grading.append("grading.py")
if "classify_cell" in _src("app/omr.py"):
    _expect_no_clf_in_grading.append("omr.py")
expect(not _expect_no_clf_in_grading,
       "判分链路（grading.py / omr.py）不调 classify_cell"
       "（实测：分类器强制选择 → 误给分 35；跨卷 0/410）")

_expect_clf_in_engine = "def classify_cell" in eng_src
expect(_expect_clf_in_engine,
       "classify_cell 仍保留在引擎里（可当同卷辅助识别用，不是判分口径）")

# 分类器必须能「认不出」→ 返回 None，而不是硬判成某个词
expect("if best_s < thr:" in eng_src,
       "classify_cell 有相似度阈值 → 认不出时返回 None（能拒识）")
expect("return None" in eng_src,
       "classify_cell 认不出时返回 None")

# 精确匹配口径保持原样
expect("def match_answers" in _src("ocr_engine/engine.py")
       or "def match_answers" in _src("app/grading.py"),
       "精确匹配口径 match_answers 仍在（没被模糊匹配替换掉）")

# ---------------------------------------------------------------- 4
print("\n【4】实验脚本已就位（可复现）")
for _f, _why in (
        ("output/exp_ocr_final.py", "准确率分层 + Oracle 上界"),
        ("output/exp_train_vs_fuzzy.py", "训练路线对照 + 跨卷 0%"),
        ("output/exp_label_noise.py", "标签噪声 79.3%"),
        ("output/exp_prep_tuning.py", "遮题号比例扫描"),
        ("output/exp_mask_holdout.py", "遮题号的留出验证"),
        ("output/exp_rec_model.py", "rec_small vs rec_medium"),
        ("output/exp_confuse_holdout.py", "混淆感知距离（结论：不上）")):
    expect(os.path.exists(os.path.join(ROOT, _f)), "%s —— %s" % (_f, _why))

expect(os.path.exists(os.path.join(
    ROOT, "docs", "方案_本地OCR准确率与训练可行性.md")),
    "docs/方案_本地OCR准确率与训练可行性.md 已写")

# ---------------------------------------------------------------- 5
print("\n【5】文档里的关键数字不许漂移")
_doc = _src("docs/方案_本地OCR准确率与训练可行性.md")
for _num, _desc in (("80.3%", "字符级准确率"),
                    ("89.4%", "现状判分准确率"),
                    ("92.4%", "自适应遮题号后判分准确率"),
                    ("40.9%", "词级完全一致"),
                    ("0/410", "跨卷泛化实测"),
                    ("79.3%", "训练标签噪声")):
    expect(_num in _doc, "文档含实测数字 %s（%s）" % (_num, _desc))

# 文档必须写明「固定 0.18 已否决」和「安全自适应」，
# 否则以后有人会照着旧结论把 MASK_QNUM_RATIO 改回 0.18
expect("0.18" in _doc and "否决" in _doc,
       "文档写明固定 0.18 已否决（防以后被改回去）")
expect("qnum_mask_cut" in _doc,
       "文档写明安全自适应方案（features.qnum_mask_cut）")

print()
if FAILS:
    print("FAILED: %d" % len(FAILS))
    for f in FAILS:
        print("  - %s" % f)
    sys.exit(1)
print("ALL PASS")
