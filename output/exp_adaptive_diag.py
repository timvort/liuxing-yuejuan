# -*- coding: utf-8 -*-
"""自适应遮罩的覆盖率诊断：它在多少格上生效？遮多宽？漏的是哪种？"""
import io
import os
import re
import sys

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "output"))

from exp_gt_confusion import GT_102753, load_manifest      # noqa: E402
from ocr_engine.fuzzy_match import clean                    # noqa: E402

MANIFEST = os.path.join(ROOT, "ocr_engine", "dataset", "manifest.tsv")
OUT = os.path.join(ROOT, "output", "_acc_check", "adaptive_diag.txt")
rep = []


def w(s=""):
    rep.append(str(s))


def imread_cn(p):
    try:
        return cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_COLOR)
    except Exception:
        return None


def diagnose(gray):
    """返回 (是否遮, 切点px, 左侧块列表, 判定原因)"""
    th, tw = gray.shape[:2]
    if tw < 10:
        return (0, 0, [], "太窄")
    col_ink = (gray < 200).sum(axis=0)
    limit = int(tw * 0.35)
    blocks = []
    inb = False
    for x in range(limit):
        if col_ink[x] > 0 and not inb:
            inb, start = True, x
        elif col_ink[x] == 0 and inb:
            inb = False
            blocks.append((start, x - 1))
    if inb:
        blocks.append((start, limit - 1))
    if len(blocks) < 2:
        return (0, 0, blocks, "块数<2（左边没有独立的小墨块）")
    b0 = blocks[0]
    if (b0[1] - b0[0] + 1) > tw * 0.15:
        return (0, 0, blocks, "块0 太宽（>15%%格宽），可能已是手写")
    gap = blocks[1][0] - b0[1] - 1
    if gap < tw * 0.03:
        return (0, 0, blocks, "块0 与块1 之间无空隙（题号与手写粘连）")
    cut = b0[1] + 1
    if int((gray[:, cut:] < 200).sum()) < 20:
        return (0, 0, blocks, "遮完几乎没墨了")
    return (1, cut, blocks, "遮")


def main():
    rows = load_manifest()
    img_of = {}
    with io.open(MANIFEST, encoding="utf-8") as f:
        for ln in f:
            p = ln.rstrip("\n").split("\t")
            if len(p) < 3:
                continue
            m = re.search(r"pre_(.+?)_page_(\d+)_(\d+)_", p[0])
            if not m:
                continue
            img_of[(m.group(1), m.group(2), m.group(3))] = os.path.join(
                ROOT, "ocr_engine", "dataset", p[0])

    # 抽 A 卷有真值的格子，看自适应是否生效 + 覆盖了多少
    w("== A 卷真值格：自适应遮罩诊断 ==")
    tot = masked = 0
    reasons = {}
    ratios = []
    for b, pg, q, rec_old, ans, flag in rows:
        if b != "20261103_102753":
            continue
        if pg not in GT_102753 or q not in GT_102753[pg]:
            continue
        ip = img_of.get((b, pg, q))
        img = imread_cn(ip) if ip else None
        if img is None:
            continue
        g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        th, tw = g.shape[:2]
        did, cut, blocks, why = diagnose(g)
        tot += 1
        reasons[why] = reasons.get(why, 0) + 1
        if did:
            masked += 1
            ratios.append(cut / float(tw))
    w("  有真值的格：%d，其中自适应**生效**：%d（%.0f%%）"
      % (tot, masked, masked * 100.0 / max(tot, 1)))
    if ratios:
        r = np.array(ratios)
        w("  生效时的遮罩宽度（占格宽）：min=%.4f 中位=%.4f max=%.4f"
          % (r.min(), np.median(r), r.max()))
    w("  判定原因分布：")
    for k, v in sorted(reasons.items(), key=lambda x: -x[1]):
        w("    %-40s %d" % (k, v))

    # 全量 manifest 的分布
    w()
    w("== 全量 manifest（含无真值批次）==")
    tot2 = masked2 = 0
    reasons2 = {}
    for b, pg, q, rec_old, ans, flag in rows:
        ip = img_of.get((b, pg, q))
        img = imread_cn(ip) if ip else None
        if img is None:
            continue
        g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        did, cut, blocks, why = diagnose(g)
        tot2 += 1
        reasons2[why] = reasons2.get(why, 0) + 1
        if did:
            masked2 += 1
    w("  总格数 %d，自适应生效 %d（%.0f%%）"
      % (tot2, masked2, masked2 * 100.0 / max(tot2, 1)))
    for k, v in sorted(reasons2.items(), key=lambda x: -x[1]):
        w("    %-40s %d" % (k, v))

    io.open(OUT, "w", encoding="utf-8", newline="\n").write("\n".join(rep))
    print("written ->", OUT)


if __name__ == "__main__":
    main()
