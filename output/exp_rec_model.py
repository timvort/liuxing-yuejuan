# -*- coding: utf-8 -*-
"""★ rec_small vs rec_medium：换更大的识别模型能不能提高准确率？

当前用 PP-OCRv6_rec_small（21MB）。rapidocr 的 default_models.yaml 里还有
rec_medium（77MB，SHA256 已校验一致）。

这条路的意义：**比训练便宜得多** —— 不用攒样本、不用标注、换卷即时生效。
训练是「按词典」的路（跨卷 0%，实测），换模型是「通用」的路（对任何卷子都生效）。

加载方式（踩过坑）：
  RapidOCR(params={"Rec.ocr_version": OCRVersion.PPOCRV6,
                    "Rec.model_path": <abs path>})
  —— 用 `Rec.model_path` 直接指到 .onnx 文件即可，不要去动 config.yaml。

指标：
  A 卷（人工标注真值 66 格）：字符级准确率 / 词级完全一致 / 判分准确率
  B 卷（留出 410 格，无真值）：带数字率 / 自一致率
"""
import os
import re
import sys
import io
import json

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "output"))

import numpy as np                                        # noqa: E402
import cv2                                                # noqa: E402

from exp_gt_confusion import GT_102753, load_manifest      # noqa: E402
from ocr_engine.fuzzy_match import clean, judge           # noqa: E402

MANIFEST = os.path.join(ROOT, "ocr_engine", "dataset", "manifest.tsv")
KEYDIR = os.path.join(ROOT, "output", "pilot_fill")
BATCH_A = "20261103_102753"
BATCH_B = "20261029_102756"
MEDIUM = os.path.join(ROOT, "output", "_acc_check", "models",
                      "PP-OCRv6_rec_medium.onnx")


def imread_cn(p):
    try:
        return cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_COLOR)
    except Exception:
        return None


def prep(img, mask_ratio=0.12, upscale=3):
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    gray = gray.copy()
    th, tw = gray.shape[:2]
    gray[:, :int(tw * mask_ratio)] = 255
    binv = (gray < 200).astype(np.uint8) * 255
    hk = cv2.getStructuringElement(cv2.MORPH_RECT, (max(6, tw // 6), 1))
    hline = cv2.morphologyEx(binv, cv2.MORPH_OPEN, hk)
    gray[hline > 0] = 255
    big = cv2.resize(gray, None, fx=upscale, fy=upscale,
                     interpolation=cv2.INTER_CUBIC)
    return cv2.cvtColor(big, cv2.COLOR_GRAY2BGR)


def align_char_acc(r, t):
    lo, lt = len(r), len(t)
    if lt == 0:
        return 1.0
    dp = [[0] * (lt + 1) for _ in range(lo + 1)]
    bt = [[""] * (lt + 1) for _ in range(lo + 1)]
    for i in range(1, lo + 1):
        bt[i][0] = "d"
    for j in range(1, lt + 1):
        bt[0][j] = "i"
    for i in range(1, lo + 1):
        for j in range(1, lt + 1):
            c = dp[i - 1][j - 1] + (r[i - 1] != t[j - 1])
            op = "s"
            if dp[i - 1][j] + 1 < c:
                c, op = dp[i - 1][j] + 1, "d"
            if dp[i][j - 1] + 1 < c:
                c, op = dp[i][j - 1] + 1, "i"
            dp[i][j] = c
            bt[i][j] = op
    i, j, ok = lo, lt, 0
    while i > 0 or j > 0:
        op = bt[i][j] if (i > 0 and j > 0) else ("d" if i > 0 else "i")
        if op == "s":
            if r[i - 1] == t[j - 1]:
                ok += 1
            i -= 1
            j -= 1
        elif op == "d":
            i -= 1
        else:
            j -= 1
    return ok / float(lt)


def load_rec(model_path=None):
    # 本机只有 7.8GB 内存（空闲 2.1GB），medium 模型 77MB 时
    # onnxruntime 默认 arena 会吃满 → 进程被 SIGTERM。
    # 限死 arena / 线程数，显存与内存都省下来。
    import onnxruntime as ort
    # ⚠ 不能把 SessionOptions 塞进 params（omegaconf 不认这种对象），
    #    只能改 ort 的**全局默认** SessionOptions。
    so = ort.SessionOptions()
    so.enable_cpu_mem_arena = False          # 别预留大块 arena
    so.intra_op_num_threads = 2
    so.inter_op_num_threads = 1
    ort.set_default_logger_severity(3)
    from rapidocr import OCRVersion, RapidOCR
    params = {"Rec.ocr_version": OCRVersion.PPOCRV6}
    if model_path:
        params["Rec.model_path"] = model_path
    rec = RapidOCR(params=params)
    warm = np.full((48, 320, 3), 255, np.uint8)
    rec(warm, use_det=False, use_cls=False, use_rec=True)
    return rec


def ocr_with(img, recobj, mask_ratio):
    big = prep(img, mask_ratio)
    try:
        r = recobj(big, use_det=False, use_cls=False, use_rec=True)
        txt = "".join(r.txts) if getattr(r, "txts", None) else ""
        return re.sub(r"\s+", " ", str(txt)).strip()
    except Exception:
        return ""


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

    keys = {}
    for b in (BATCH_A, BATCH_B):
        p = os.path.join(KEYDIR, "key_%s.json" % b)
        if os.path.exists(p):
            keys[b] = json.load(io.open(p, encoding="utf-8"))

    def cand_of(b):
        s = set()
        for q, v in keys.get(b, {}).items():
            for a in (v if isinstance(v, list) else [v]):
                s.add(clean(a))
        return sorted(s)

    # ⚠ 两个 onnx rec 会话同时驻留内存会被系统杀（SIGTERM）→
    #   拆成两次进程跑：--model small / --model medium
    which = sys.argv[1] if len(sys.argv) > 1 else "small"
    if which == "medium":
        rec_small = None
        rec_medium = load_rec(MEDIUM)
    else:
        rec_small = load_rec()
        rec_medium = None
    print("已加载模型：%s\n" % which)

    # ---------------- A 卷真值
    tests = []
    for b, pg, q, rec, ans, flag in rows:
        if b != BATCH_A or pg not in GT_102753 or q not in GT_102753[pg]:
            continue
        truth = clean(GT_102753[pg][q])
        if not truth:
            continue
        ip = img_of.get((b, pg, q))
        im = imread_cn(ip) if ip else None
        if im is None:
            continue
        k = keys.get(BATCH_A, {}).get(q)
        acc = [clean(a) for a in (k if isinstance(k, list) else [k])]
        tests.append({"img": im, "truth": truth, "acc": acc})
    candA = cand_of(BATCH_A)
    print("A 卷真值测试格：%d" % len(tests))
    print("%-26s %9s %9s %9s %9s %6s"
          % ("配置", "字符级", "词级完全", "带数字率", "判分准确", "漏判"))
    print("-" * 76)
    combos = []
    if rec_small is not None:
        combos += [("small + mask0.12（现状）", rec_small),
                   ("small + mask0.18", rec_small)]
    if rec_medium is not None:
        combos += [("medium + mask0.12", rec_medium),
                   ("medium + mask0.18", rec_medium)]
    for name, recobj in combos:
        mr = 0.18 if "0.18" in name else 0.12
        tot = exact = withdig = dec = ok = fn = 0
        for s in tests:
            rec = ocr_with(s["img"], recobj, mr)
            r = clean(rec)
            t = s["truth"]
            tot += align_char_acc(r, t)
            if r == t:
                exact += 1
            if re.search(r"\d", rec):
                withdig += 1
            j = judge(rec, s["acc"], paper_candidates=candA, threshold=2,
                      on_low_conf="wrong")
            if j["status"] == "blank":
                continue
            dec += 1
            real = (t == s["acc"][0]) if s["acc"] else False
            if (j["status"] == "correct") == real:
                ok += 1
            if real and j["status"] == "wrong":
                fn += 1
        n = len(tests)
        sys.stdout.flush()
        print("%-26s %8.1f%% %8.1f%% %8.1f%% %8.1f%% %6d"
              % (name, tot * 100.0 / n, exact * 100.0 / n,
                 withdig * 100.0 / n, ok * 100.0 / max(dec, 1), fn))

    # ---------------- B 卷留出
    print("\nB 卷（留出验证，410 格，无人工真值）：")
    candB = cand_of(BATCH_B)
    bcombos = []
    if rec_small is not None:
        bcombos.append(("small", rec_small))
    if rec_medium is not None:
        bcombos.append(("medium", rec_medium))
    for name, recobj in bcombos:
        for mr in (0.12, 0.18):
            n = withdig = dec = ok = 0
            for b, pg, q, rec_old, ans, flag in rows:
                if b != BATCH_B:
                    continue
                ip = img_of.get((b, pg, q))
                if not ip:
                    continue
                im = imread_cn(ip)
                if im is None:
                    continue
                n += 1
                rec = ocr_with(im, recobj, mr)
                if re.search(r"\d", rec):
                    withdig += 1
                k = keys.get(BATCH_B, {}).get(q)
                acc = [clean(a) for a in (k if isinstance(k, list) else [k])]
                if not acc or not acc[0]:
                    continue
                j = judge(rec, acc, paper_candidates=candB, threshold=2,
                          on_low_conf="wrong")
                if j["status"] == "blank":
                    continue
                dec += 1
                real = (clean(rec_old) == acc[0])
                if (j["status"] == "correct") == real:
                    ok += 1
            print("  %-8s mask %.2f：带数字率 %5.1f%%   自一致率 %5.1f%%"
                  % (name, mr, withdig * 100.0 / max(n, 1),
                     ok * 100.0 / max(dec, 1)))

    print("\n" + "=" * 76)


if __name__ == "__main__":
    main()
