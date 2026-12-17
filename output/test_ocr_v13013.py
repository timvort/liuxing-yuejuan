# -*- coding: utf-8 -*-
"""v1.30.13 英语填空 OCR 链路回归（采集 → 训练 → 分类器 → 打包接线）。

守住的 5 条不变量：
  1. collect_fill_samples.py 能读到 cell_geom.json 的真实结构（rows），
     不再是"读 cells 恒空 → 采集 0 条"；
  2. 采集产出的 manifest.tsv 有真实样本、标签列非空（不是自证的识别词）；
  3. 特征提取在训练与推理两侧口径一致（features.feature 是唯一来源）；
  4. engine.classify_cell 能加载 models/cell_clf.json 并给出分类结果；
  5. 打包接线：spec hiddenimports 含 app.local_ocr / ocr_engine，
     build_exe.py 会同步 models/，app.local_ocr 能定位到打包版布局。

用法：venv-TIM-WORK/Scripts/python.exe output/test_ocr_v13013.py
"""
import json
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


print("=== v1.30.13 英语 OCR 链路回归 ===")
print()

# 引擎要先于断言用（3b 的空白格断言、4 的推理断言都要用）
from ocr_engine import OcrEngine   # noqa: E402

eng = OcrEngine()

# ---------- 1. 几何读取 ----------
print("【1】采集脚本的几何读取")
import ocr_engine.collect_fill_samples as cfs   # noqa: E402

cells, mode = cfs.load_geom()
expect(len(cells) == 10, "读到 10 格（实际 %d）" % len(cells))
expect(mode == "band-relative", "坐标模式 = band-relative（实际 %s）" % mode)
qs = sorted(c[0] for c in cells)
expect(qs == list(range(56, 66)), "题号 56-65 齐全（实际 %s）" % qs)
expect(all(0.0 <= c[1] < c[2] <= 1.0 for c in cells),
       "fx 比例都在 [0,1] 且左<右")
expect(all(0.0 <= c[3] < c[4] <= 1.0 for c in cells),
       "fy 比例都在 [0,1] 且上<下")

# 旧版读法必须拿不到东西（这是原 bug 的根因）
geom_raw = json.load(open(os.path.join(ROOT, "output", "pilot_fill",
                                       "cell_geom.json"), encoding="utf-8"))
expect("cells" not in geom_raw,
       "cell_geom.json 里确实没有 'cells' 键（旧脚本读它必然空）")
expect("rows" in geom_raw, "cell_geom.json 里有 'rows' 键")

# 按批次自动选标答（v1.30.13：同一卡版式被不同卷子复用）
kd = os.path.join(ROOT, "output", "pilot_fill")
kp = cfs.auto_key(os.path.join(ROOT, "dist", "流星阅卷", "data", "scans",
                               "英语", "20261029_102756"))
expect(kp is not None and os.path.exists(kp),
       "auto_key 能按批次名找到标答（%s）"
       % (os.path.basename(kp) if kp else None))
if kp:
    k = json.load(open(kp, encoding="utf-8"))
    expect(len(k) == 10, "20261029 批标答 10 题（实际 %d）" % len(k))
kp2 = cfs.auto_key(os.path.join(ROOT, "dist", "流星阅卷", "data", "scans",
                                "英语", "20261103_102753"))
if kp2:
    k2 = json.load(open(kp2, encoding="utf-8"))
    expect(len(k2) == 6, "20261103 批标答 6 题（实际 %d）" % len(k2))

print()

# ---------- 2. 样本落盘 ----------
print("【2】样本落盘与标签")
DS = os.path.join(ROOT, "ocr_engine", "dataset")
MF = os.path.join(DS, "manifest.tsv")
if not os.path.exists(MF):
    expect(False, "manifest.tsv 存在（还没采集过——先跑 collect_fill_samples.py）")
else:
    rows = [ln.split("\t") for ln in
            open(MF, encoding="utf-8").read().splitlines() if ln.strip()]
    expect(len(rows) > 0, "manifest 有样本（%d 条）" % len(rows))
    expect(all(len(r) >= 3 for r in rows), "每行至少 3 列")
    labeled = [r for r in rows if len(r) > 2 and r[2].strip()]
    expect(len(labeled) == len(rows),
           "每行都有标签（%d/%d）" % (len(labeled), len(rows)))
    # 标签不能是自证的（标签列 ≠ 识别词列 的比例不能是 100%）
    same = sum(1 for r in rows
               if len(r) > 2 and r[1].strip() == r[2].strip())
    expect(same * 100.0 / max(len(rows), 1) < 90.0,
           "标签不是「识别词复读」（同值率 %.1f%%，说明带标答采集）"
           % (same * 100.0 / max(len(rows), 1)))
    # tag 必须带批次标识
    tagged = sum(1 for r in rows
                 if re.search(r"pre_.+_page_\d+_\d+_\d+\.png", r[0]))
    expect(tagged == len(rows),
           "文件名带批次标识（%d/%d，防不同批次 page_001 撞名）"
           % (tagged, len(rows)))
    imgs = os.path.join(DS, "imgs")
    n_png = len([f for f in os.listdir(imgs)]) if os.path.isdir(imgs) else 0
    expect(n_png >= len(rows), "图片文件数 ≥ 样本数（%d ≥ %d）"
           % (n_png, len(rows)))
    # v1.30.13：同一张卡版式被不同卷子复用（20261029 批 10 题全作答，
    # 20261103 两批只有 6 题）——标签必须按批次区分，否则把「没作答」
    # 当成「答错了」，训练集被污染。
    batches = {}
    for r in rows:
        m = re.search(r"pre_(\d{8}_\d+)_", r[0])
        if m:
            batches.setdefault(m.group(1), set()).add(
                int(re.search(r"_(\d{2})_\d+\.png$", r[0]).group(1)))
    expect(len(batches) >= 1, "样本按批次区分（%d 个批次）" % len(batches))
    if len(batches) >= 2:
        sizes = {b: len(qs) for b, qs in batches.items()}
        expect(len(set(sizes.values())) >= 2 or max(sizes.values()) == 6,
               "不同批次的题数集合符合实际（%s）" % sizes)
    # 每批的标答文件必须存在，且题数与该批样本的题号集合一致
    KEY_DIR = os.path.join(ROOT, "output", "pilot_fill")
    for b, qs in batches.items():
        kp = os.path.join(KEY_DIR, "key_%s.json" % b)
        expect(os.path.exists(kp), "标答文件存在：key_%s.json" % b)
        if os.path.exists(kp):
            k = json.load(open(kp, encoding="utf-8"))
            expect(set(int(x) for x in k) == qs,
                   "%s 的标答题号与样本题号一致（标答 %d 题 / 样本 %d 题）"
                   % (b, len(k), len(qs)))

print()

# ---------- 3. 特征口径一致 ----------
print("【3】特征提取口径（训练/推理唯一来源）")
from ocr_engine import features   # noqa: E402

expect(hasattr(features, "feature"), "features.feature 存在")
expect(features.CELL_W == 64 and features.CELL_H == 32, "特征尺寸 64×32")
expect(features.HOG_BINS == 9, "HOG 方向分箱 9")

import numpy as np   # noqa: E402
import cv2           # noqa: E402
g = np.full((60, 200, 3), 255, np.uint8)
cv2.putText(g, "test", (10, 40), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 0, 0), 2)
f1 = features.feature(g)
expect(f1 is not None and f1.shape[0] > 0, "能提特征（维度 %s）"
       % (f1.shape if f1 is not None else None))
f2 = features.feature(g)
expect(np.allclose(f1, f2), "同图两次提特征一致（确定性）")

# 训练脚本必须引用共享特征模块，而不是自己再写一份
tsrc = open(os.path.join(ROOT, "ocr_engine", "train_cell_classifier.py"),
            encoding="utf-8").read()
expect("from ocr_engine.features import" in tsrc,
       "训练脚本从 features 导入特征（不重复实现）")
expect("def hog(" not in tsrc, "训练脚本内没有另写 hog 实现")
esrc = open(os.path.join(ROOT, "ocr_engine", "engine.py"),
            encoding="utf-8").read()
expect("from ocr_engine.features import feature" in esrc,
       "引擎侧也从 features 导入（训练/推理同源）")

print()

# ---------- 3b. 采集必须绕过分类器 ----------
print("【3b】采集不得使用分类器（v1.30.13 踩过的坑）")
esrc2 = open(os.path.join(ROOT, "ocr_engine", "engine.py"),
             encoding="utf-8").read()
expect("use_clf" in esrc2, "engine.grade_fill 有 use_clf 开关")
expect("def grade_fill(self, cell, answers, confirm=False, tag=\"\", "
       "use_clf=True)" in esrc2,
       "grade_fill 默认 use_clf=True，采集时可关掉")
csrc = open(os.path.join(ROOT, "ocr_engine", "collect_fill_samples.py"),
            encoding="utf-8").read()
expect("use_clf=False" in csrc,
       "collect_fill_samples.py 调用 grade_fill 时传 use_clf=False")
expect("candidates=answers" in esrc2,
       "grade_fill 把候选词传给 classify_cell（词典受限）")
expect("def classify_cell(self, cell, candidates=None)" in esrc2,
       "classify_cell 支持 candidates 参数")

# 空白格必须能被认出来（v1.30.13：空白格被判成 'without'）
fsrc = open(os.path.join(ROOT, "ocr_engine", "features.py"),
            encoding="utf-8").read()
expect("MIN_INK" in fsrc, "features 有空白判定阈值 MIN_INK")
expect("def is_blank_cell" in esrc2, "engine 有 is_blank_cell")
expect("use_clf=False" in csrc and "is_blank_cell" in csrc,
       "采集脚本跳过空白格（空白不能进训练集）")

# --fresh 只能重置**指定批次**，不能删整表
# （早期版本删整表 → 重采一个批次会把其它批次的样本全冲掉）
expect("--fresh-all" in csrc, "collect 有 --fresh-all（显式清空整表）")
expect("其它 %d 行保留" in csrc, "--fresh 会保留其它批次的样本行")
expect(not re.search(r"if fresh:\s*\n\s*mf = [^\n]+\n\s*if os\.path\.exists"
                      r"\(mf\):\s*\n\s*os\.remove\(mf\)", csrc),
       "--fresh 不再无条件删掉整个 manifest.tsv")
expect('r"pre_(.+?)_page_\\d+_"' in csrc or "pre_(.+?)_page_" in csrc,
       "--fresh 按批次名精确匹配要重置的行")

import numpy as _np   # noqa: E402
_blank = _np.full((40, 160), 255, _np.uint8)
expect(OcrEngine.is_blank_cell(_blank), "纯白格判为空白")
expect(not eng.is_blank_cell(_blank) is False, "is_blank_cell 可调用")
_r = eng.classify_cell(_blank, candidates=["without"])
expect(_r is None, "空白格 classify_cell 返回 None（不硬判成某个词）")
_ok, _rec = eng.grade_fill(_blank, ["without"])
expect(_ok is False and _rec == "",
       "空白格 grade_fill 判 False 且识别为空（%r）" % _rec)

print()
print("【4】分类器加载与推理")
clf_path = os.path.join(ROOT, "ocr_engine", "models", "cell_clf.json")
if not os.path.exists(clf_path):
    expect(False, "cell_clf.json 存在（样本不足 5000 还没训）")
else:
    meta = json.load(open(clf_path, encoding="utf-8"))
    expect(bool(meta.get("centroids")), "模型含 centroids")
    expect(bool(meta.get("labels")), "模型含 labels")
    # v1.30.13：按词典分组（同一卡版式不同卷子词典不同，混训会跨卷污染）
    groups = meta.get("groups") or {}
    expect(bool(groups), "模型含分组（按词典分组，%d 组）" % len(groups))
    for gname, g in groups.items():
        expect(bool(g.get("label_set")), "组 %s 有 label_set" % gname[:24])
        expect(bool(g.get("centroids")), "组 %s 有 centroids" % gname[:24])
    # 跨组词典必须不同（否则分组没意义）
    if len(groups) >= 2:
        sets = [frozenset(g.get("label_set") or []) for g in groups.values()]
        expect(len(set(sets)) == len(sets),
               "各组词典互不相同（分组才有意义）")
    eng2 = OcrEngine()
    cell = None
    if os.path.isdir(os.path.join(DS, "imgs")):
        fs = sorted(os.listdir(os.path.join(DS, "imgs")))
        if fs:
            cell = cv2.imdecode(np.fromfile(
                os.path.join(DS, "imgs", fs[0]), dtype=np.uint8),
                cv2.IMREAD_GRAYSCALE)
    if cell is not None:
        r = eng2.classify_cell(cell)
        expect(r is not None, "classify_cell 对真实格图给出结果（%r）" % r)
        # 带候选：应只在候选里选
        cand = sorted(meta["labels"])[:3]
        r2 = eng2.classify_cell(cell, candidates=cand)
        expect(r2 is None or r2 in cand,
               "带候选时结果在候选内（cand=%s → %r）" % (cand, r2))
        # 候选词模型没见过 → 返回 None（交给 word() 兜底）
        r3 = eng2.classify_cell(cell, candidates=["zzzqqqnotaword"])
        expect(r3 is None, "候选词模型没见过时返回 None（实际 %r）" % r3)
    else:
        expect(True, "无样本图，跳过 classify_cell 推理断言")

print()

# ---------- 5. 打包接线 ----------
print("【5】打包接线")
spec = open(os.path.join(ROOT, "流星阅卷.spec"), encoding="utf-8").read()
expect("app.local_ocr" in spec, "spec hiddenimports 含 app.local_ocr")
expect("ocr_engine.engine" in spec, "spec hiddenimports 含 ocr_engine.engine")
expect("ocr_engine.features" in spec, "spec hiddenimports 含 ocr_engine.features")

bsrc = open(os.path.join(ROOT, "build_exe.py"), encoding="utf-8").read()
expect("ocr_engine" in bsrc, "build_exe.py 处理 ocr_engine 目录")
expect(os.path.join("ocr_src", "models") in bsrc.replace('"ocr_src"', "'ocr_src'")
       or '"models"' in bsrc,
       "build_exe.py 会同步 ocr_engine/models")
expect('endswith(".json")' in bsrc,
       "build_exe.py 同步 models 下的 .json（含 cell_clf.json）")

from app import local_ocr   # noqa: E402
expect(hasattr(local_ocr, "_find_ocr_dir"),
       "app.local_ocr 有 _find_ocr_dir（打包版布局定位）")
d = local_ocr._find_ocr_dir()
expect(os.path.isdir(d), "_find_ocr_dir 指向存在的目录（%s）" % d)
e = local_ocr.get_engine()
expect(e is not None, "get_engine 能加载引擎")
if e:
    expect(os.path.basename(e.models_dir) == "models",
           "引擎 models_dir 指向 models/")

print()
print("FAILED: %d" % len(FAILS) if FAILS else "ALL PASS")
sys.exit(1 if FAILS else 0)
