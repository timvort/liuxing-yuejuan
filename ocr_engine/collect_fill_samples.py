# -*- coding: utf-8 -*-
"""从英语卡扫描批次采集填空格训练样本（喂分类器用）。

复用试点标定的填空格几何（output/pilot_fill/cell_geom.json），把批次里
每张卡的主观1 填空带裁成 10 格小图，RapidOCR 预识别写进 manifest.tsv，
老师只改错的（配合阅卷时的确认判分，后续样本可全自动落盘）。

用法：
    python ocr_engine/collect_fill_samples.py <扫描批次目录> [模板json]
    python ocr_engine/collect_fill_samples.py <扫描批次目录> --key key.json
    # v1.30.13：支持**多个批次**一次采完
    python ocr_engine/collect_fill_samples.py --fresh 批次1 批次2 批次3
    # --fresh 只重置**本次要采的批次**在 manifest 里的行，其它批次保留；
    # --fresh-all 才清空整表（几乎不用）。
样本落盘 ocr_engine/dataset/（imgs/ + manifest.tsv）。

v1.30.13 修复（原版实证采集 0 条、manifest.tsv 都不生成）：
  ① 几何读错键——cell_geom.json 里是 "rows"（2 行 × 5 格，fx/fy 相对
     横带坐标），原版读 geom.get("cells") 恒为空列表 → 采集循环一次都不进；
  ② 坐标语义错——fx/fy 是「占横带宽/高的比例」，必须先对齐切出主观1
     横带再按比例切格；原版把整页图当横带切，位置全错；
  ③ 没有对齐步骤——实扫页要先 align_card + normalize_paper_to_aspect
     再 crop_region 切横带，否则比例坐标对不上。
"""
import json
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
sys.path.insert(0, _ROOT)

import cv2                      # noqa: E402
import numpy as np             # noqa: E402

from ocr_engine.engine import OcrEngine      # noqa: E402
from app.omr import align_card, crop_region  # noqa: E402
from app.image_prep import normalize_paper_to_aspect  # noqa: E402

TPL_DEFAULT = os.path.join(_ROOT, "templates", "英语答题卡.json")


def read_gray(path):
    return cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)


def load_geom():
    """读标定几何 → 返回 [(题号, fx0, fx1, fy0, fy1), ...]（横带相对坐标）。

    兼容两种结构：
      - 新版 {"rows": [[{q,fx0,fx1,fy0,fy1}, ...], ...]}（当前 cell_geom.json）
      - 旧版 {"cells": [{rect:[x1,y1,x2,y2]}, ...]}（整页相对坐标，直接用）
    """
    p = os.path.join(_ROOT, "output", "pilot_fill", "cell_geom.json")
    with open(p, encoding="utf-8") as f:
        geom = json.load(f)
    cells = []
    rows = geom.get("rows")
    if rows:
        # 相对横带坐标（fx/fy）
        for row in rows:
            for d in row:
                cells.append((int(d["q"]), float(d["fx0"]), float(d["fx1"]),
                              float(d["fy0"]), float(d["fy1"])))
        return cells, "band-relative"
    for i, d in enumerate(geom.get("cells") or []):
        x1, y1, x2, y2 = d["rect"]
        cells.append((56 + i, float(x1), float(x2), float(y1), float(y2)))
    return cells, "page-relative"


def load_template(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def band_of(page_gray, tpl):
    """实扫页 → 主观1 横带（BGR）。对齐失败返回 None。"""
    aligned, found, _ = align_card(page_gray, return_info=True)
    if not found:
        return None
    aspect = tpl.get("aligned_aspect")
    if aspect:
        aligned = normalize_paper_to_aspect(
            aligned, aspect, float(tpl.get("aligned_aspect_tol", 0.05)))
    rect = (tpl.get("essay_regions") or {}).get("主观1", {}).get("rect")
    if not rect:
        return None
    band = crop_region(aligned, rect)
    if band is None or band.size == 0:
        return None
    return band if band.ndim == 3 else cv2.cvtColor(band, cv2.COLOR_GRAY2BGR)


def load_key(path):
    """标答 {题号: 答案或答案列表}。找不到返回 {}。"""
    if not path or not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    key = {}
    for k, v in raw.items():
        try:
            q = int(k)
        except (TypeError, ValueError):
            continue
        if isinstance(v, list):
            key[q] = [str(x) for x in v]
        else:
            key[q] = [str(v)]
    return key


def auto_key(batch, key_dir=None):
    """按批次名找标答：output/pilot_fill/key_<批次>.json。

    v1.30.13：同一张卡版式被**不同卷子**复用（20261029 批 56-65 十题
    全作答，20261103 两批只有 56-61 六题）。用一套标答给所有批次打标
    → 没作答的题被标成「答错了」，训练集被污染。所以按批次分别给标答。
    """
    if key_dir is None:
        key_dir = os.path.join(_ROOT, "output", "pilot_fill")
    batch_tag = os.path.basename(os.path.normpath(batch))
    p = os.path.join(key_dir, "key_%s.json" % batch_tag)
    if os.path.exists(p):
        return p
    return None


def collect_one(batch, tpl_path, cells, mode, eng, ds, key_path=None):
    """采集单个批次 → 返回 (采集格数, 判对数)。"""
    if not os.path.isdir(batch):
        print("批次目录不存在:", batch)
        return 0, 0
    if not os.path.exists(tpl_path):
        print("模板不存在:", tpl_path)
        return 0, 0

    tpl = load_template(tpl_path)
    # 标答优先级：--key 显式指定 > 按批次名自动找 key_<批次>.json
    if not key_path:
        key_path = auto_key(batch)
        if key_path:
            print("自动选用批次标答:", os.path.basename(key_path))
        else:
            print("⚠ 没找到本批次标答（key_<批次>.json）——标签将退化为"
                  "「识别词自己」（自证，无监督价值）。建议先跑 "
                  "output/derive_fill_keys.py 生成。")
    key = load_key(key_path)
    print("几何 %d 格（%s）；标答 %d 题；模板 %s"
          % (len(cells), mode, len(key), os.path.basename(tpl_path)))

    files = sorted(f for f in os.listdir(batch)
                   if f.lower().endswith((".jpg", ".png"))
                   and f.lower().startswith("page_"))
    if not files:
        print("批次里没有 page_*.jpg 扫描页:", batch)
        return 0, 0

    n_page = n_band = n_cell = n_ok = 0
    # v1.30.13：tag 里带批次名——不同批次的 page_001 会撞名，
    # 不带批次就分不清样本来自哪次扫描（交叉验证按页分组时会失效）。
    batch_tag = os.path.basename(os.path.normpath(batch))
    for fn in files:
        n_page += 1
        gray = read_gray(os.path.join(batch, fn))
        if gray is None:
            continue
        band = band_of(gray, tpl)
        if band is None:
            continue
        n_band += 1
        H, W = band.shape[:2]
        base = os.path.splitext(fn)[0]
        for q, fx0, fx1, fy0, fy1 in cells:
            # v1.30.13：没有标答的题**跳过**——那些格在这套卷子里没人
            # 作答（卡上印了空下划线），采集进来就是「学生答错了」的
            # 假负样本，会污染训练集。
            if key and q not in key:
                continue
            if mode == "band-relative":
                x1, x2 = int(fx0 * W), int(fx1 * W)
                y1, y2 = int(fy0 * H), int(fy1 * H)
            else:
                x1, y1, x2, y2 = int(fx0 * W), int(fy0 * H), int(fx1 * W), int(fy1 * H)
            cell = band[y1:y2, x1:x2]
            if cell.size == 0:
                continue
            # v1.30.13：空白格不采——学生没作答的格落进训练集，
            # 会让分类器把「没写」当成某个词（实测空白格被判成
            # 'without'，判分时给出根本不存在的作答）。
            # ⚠ 2026-11-11：is_blank_cell 的墨迹量判据只兜「极端空白」，
            # 真空白（残留印刷下划线，墨迹 79~931）判不出来 →
            # 改成「识别结果里没有字母」才算空白。
            # （代价：每格多跑一次 OCR；但训练集里混进空白格
            #   会直接教分类器「空白 = 某个词」，比慢一点严重得多。）
            rec = eng.word(cell)
            if not eng.has_answer_text(rec):
                continue
            answers = key.get(q) or ([rec] if rec else [])
            # use_clf=False：采集必须用**开放识别**，不能走分类器——
            # 分类器是按某套卷子的词典训的，拿它去认另一套卷子的格子，
            # 会把每格都判成旧词典里的词，采出来的样本标签全错。
            ok, _ = eng.grade_fill(cell, answers, confirm=True,
                                   tag="pre_%s_%s_%02d" % (batch_tag, base, q),
                                   use_clf=False)
            if ok:
                n_ok += 1
            n_cell += 1
        if n_page % 20 == 0:
            print("  已处理 %d/%d 页，采集 %d 格" % (n_page, len(files), n_cell),
                  flush=True)
    print("完成[%s]：%d 页 → 对齐切带 %d 页 → 采集 %d 格（判对 %d）"
          % (batch_tag, n_page, n_band, n_cell, n_ok))
    return n_cell, n_ok


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    key_path = None
    fresh = "--fresh" in sys.argv
    fresh_all = "--fresh-all" in sys.argv
    tpl_path = TPL_DEFAULT
    for a in sys.argv[1:]:
        if a.startswith("--key="):
            key_path = a.split("=", 1)[1]
        elif a.startswith("--tpl="):
            tpl_path = a.split("=", 1)[1]
    if len(args) < 1:
        print(__doc__)
        return
    batches = [a for a in args if os.path.isdir(a)]
    if not batches:
        print("批次目录不存在:", args[0])
        return
    if not os.path.exists(tpl_path):
        print("模板不存在:", tpl_path)
        return

    cells, mode = load_geom()
    if not cells:
        print("几何为空（cell_geom.json 无 rows/cells），无法采集。")
        return

    eng = OcrEngine()
    ds = os.path.join(_HERE, "dataset")
    # --fresh：**只重置本次要采的这几个批次**在 manifest 里的行，
    #   其它批次的样本原样保留。
    # ⚠ 早期版本是「删掉整个 manifest.tsv」——重采一个批次会把其它批次
    #   的样本全冲掉（攒到 5000 条的过程中必然要重采某几批，很危险）。
    # ⚠ 不在这里删图：批量删图很慢（见 output/clean_ocr_dataset.py）。
    #   旧图留着不影响——新样本用时间戳命名，不会撞名；孤儿图最后统一清。
    # --fresh-all：显式清空整表（几乎不用，留个后门）。
    if fresh_all:
        mf = os.path.join(ds, "manifest.tsv")
        if os.path.exists(mf):
            os.remove(mf)
            print("--fresh-all：已清空整个 manifest.tsv")
        else:
            print("--fresh-all：manifest 不存在，从零开始")
    elif fresh:
        mf = os.path.join(ds, "manifest.tsv")
        tags = {os.path.basename(os.path.normpath(b)) for b in batches}
        kept, dropped = [], 0
        if os.path.exists(mf):
            for ln in open(mf, encoding="utf-8").read().splitlines():
                if not ln.strip():
                    continue
                rel = ln.split("\t")[0]
                m = re.search(r"pre_(.+?)_page_\d+_", rel)
                if m and m.group(1) in tags:
                    dropped += 1
                else:
                    kept.append(ln)
            with open(mf, "w", encoding="utf-8", newline="\n") as f:
                f.write("\n".join(kept) + ("\n" if kept else ""))
        print("--fresh：已重置 %d 个批次的样本（%d 行）；其它 %d 行保留"
              % (len(tags), dropped, len(kept)))
    eng.set_dataset_dir(ds)

    total_cell = total_ok = 0
    for i, batch in enumerate(batches):
        print("\n=== %s (%d/%d) ===" % (os.path.basename(os.path.normpath(batch)),
                                       i + 1, len(batches)))
        c, o = collect_one(batch, tpl_path, cells, mode, eng, ds, key_path)
        total_cell += c
        total_ok += o
    print("\n全部完成：%d 个批次 → 累计采集 %d 格（判对 %d）→ %s"
          % (len(batches), total_cell, total_ok, ds))
    print("manifest.tsv 里改错标即可作训练标签")


if __name__ == "__main__":
    main()
