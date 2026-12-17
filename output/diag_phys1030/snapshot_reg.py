# -*- coding: utf-8 -*-
"""套准校验修复 A/B 基线快照：物理批全量 + 英语批抽样，修复前后各跑一次。
用法：python snapshot_reg.py <输出json>"""
import sys, os, json, glob
sys.path.insert(0, r"C:\Users\Tim\脚本\本地阅卷")
from app import omr
from app.image_prep import looks_color

OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
    os.path.dirname(__file__), "baseline_reg.json")
BASE = r"C:\Users\Tim\脚本\本地阅卷\dist\流星阅卷\data"
PHYS_TPL = json.load(open(os.path.join(
    BASE, "templates", "通用课时练习卡.json"), encoding="utf-8"))
ENG_TPL = json.load(open(
    r"C:\Users\Tim\脚本\本地阅卷\templates\英语答题卡.json", encoding="utf-8"))
SEG = [{"start": 1, "end": 8, "type": "多选", "pts": 5.0, "partial": 3.0}]

snap = {}

# ---- 物理批 87 页（单面，复刻 GUI autoflip 路径，含主观条） ----
phys = os.path.join(BASE, "scans", "物理", "20261030_084737")
for f in sorted(glob.glob(os.path.join(phys, "page_*.jpg"))):
    img = omr.load_image(f)
    r = omr.recognize_card_autoflip(img, PHYS_TPL, read_subjective=True,
                                    segments=SEG, faint_fallback=True)
    r.pop("aligned", None)
    snap["物理/" + os.path.basename(f)] = {
        k: r.get(k) for k in ("student_no", "choices", "choice_ambiguous",
                              "low_confidence", "sub_scores", "flags")}

# ---- 英语批前 6 张（双面 pair，真实卡） ----
eng = os.path.join(BASE, "scans", "英语", "20261029_102756")
pages = sorted(glob.glob(os.path.join(eng, "*.jpg")))
print("英语批文件数:", len(pages))
for i in range(0, min(6, len(pages)), 2):
    front = omr.load_image(pages[i])
    back = (omr.load_image(pages[i + 1])
            if i + 1 < len(pages) else None)
    drp = looks_color(front)
    r = omr.recognize_card_pair(front, back, ENG_TPL, mode="omr",
                                read_subjective=True, dropout=drp,
                                faint_fallback=True)
    r.pop("aligned", None)
    snap["英语/" + os.path.basename(pages[i])] = {
        k: r.get(k) for k in ("student_no", "choices", "choice_ambiguous",
                              "low_confidence", "sub_scores", "flags")}

json.dump(snap, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("快照写入", OUT, "共", len(snap), "条")
