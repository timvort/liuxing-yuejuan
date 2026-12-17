# -*- coding: utf-8 -*-
"""20261105 物理批全量复核：合并 96 张到一个文件夹 → 生产同款识别
（dropout 桥接路径 + 免识别前缀 00064）→ 重复/异常清单。"""
import os
import sys
import shutil
import json
import csv
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import cv2
import numpy as np
from app import omr, template as tmpl
from app import image_prep as ip

BASE = os.path.join(ROOT, "dist", "流星阅卷", "data", "scans", "物理")
B1 = os.path.join(BASE, "20261105_080236")
B2 = os.path.join(BASE, "20261105_080559")
MERGED = os.path.join(BASE, "20261105_全批96张")
os.makedirs(MERGED, exist_ok=True)

n = 0
for src in (B1, B2):
    for f in sorted(os.listdir(src)):
        if f.endswith(".jpg"):
            n += 1
            dst = os.path.join(MERGED, "card_%03d.jpg" % n)
            if not os.path.exists(dst):
                shutil.copy2(os.path.join(src, f), dst)
print("合并 %d 张 → %s" % (n, MERGED))

# ---- 生产同款识别 ----
t = tmpl.load_template(os.path.join(ROOT, "templates", "物理课时练习卡.json"))
t["student_no_prefix"] = "00064"          # 生产界面注入的免识别前缀
paths = sorted(os.path.join(MERGED, f) for f in os.listdir(MERGED)
               if f.endswith(".jpg"))


def bridge_dropout(path):
    img = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
    probe = ip.dropout_red(img)
    if ip.is_inverted(probe):
        img = cv2.bitwise_not(img)
    img, _ = ip.ensure_paper_bright(img)
    s = 2600.0 / max(img.shape[:2])
    if s < 1.0:
        img = cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    return ip.dropout_red(img)


def recog(path):
    try:
        r = omr.recognize_card(bridge_dropout(path), t, dropout=True)
        r["_file"] = os.path.basename(path)
        return r
    except Exception as e:
        return {"student_no": "", "choices": {}, "choice_ambiguous": {},
                "flags": ["识别异常: %s" % e], "_file": os.path.basename(path)}


with ThreadPoolExecutor(max_workers=3) as pool:
    results = list(pool.map(recog, paths))
results.sort(key=lambda r: r["_file"])

# ---- 名单 ----
roster = {}
rp = os.path.join(ROOT, "dist", "流星阅卷", "data", "名单模板.csv")
with open(rp, encoding="utf-8-sig", errors="replace") as f:
    for row in csv.DictReader(f):
        no = (row.get("学号") or "").strip()
        if no:
            roster[no] = (row.get("姓名") or "").strip()

# ---- 清单 ----
nos = [r["student_no"] for r in results]
dup = {k: v for k, v in __import__("collections").Counter(nos).items() if v > 1}
print("\n== 重复考号 ==")
for k, v in sorted(dup.items()):
    files = [r["_file"] for r in results if r["student_no"] == k]
    in_roster = k in roster
    print("  %s ×%d %s 名单:%s 文件:%s" % (
        k, v, roster.get(k, "（不在名单）"), "是" if in_roster else "否", files))

print("\n== 异常考号（非 00064 前缀 / 空号） ==")
for r in results:
    no = r["student_no"]
    if not no.startswith("00064"):
        match = roster.get(no)
        print("  %s %-8s 名单匹配:%s flags:%s" % (
            r["_file"], no or "（空）",
            (match or ("不存在" if no else "-")),
            [f[:26] for f in r["flags"][:2]]))

print("\n== 名单内考号但涂点可疑（不在名单/重涂考号） ==")
for r in results:
    no = r["student_no"]
    if no and no not in roster:
        print("  %s %s 不在名单（可能是错读）" % (r["_file"], no))
    if any("考号有重涂" in f for f in r["flags"]):
        print("  %s %s 考号重涂 %s" % (r["_file"], no,
                                       [f for f in r["flags"] if "重涂" in f][:1]))

unmatched_roster = [k for k in roster if k not in nos]
print("\n名单 %d 人，已识别 %d 个考号，名单中未出现 %d 人" % (
    len(roster), len(set(nos) - {""}), len(unmatched_roster)))

json.dump([{k: v for k, v in r.items() if k != "aligned"} for r in results],
          open(os.path.join(ROOT, "output", "recheck_20261105.json"), "w",
               encoding="utf-8"), ensure_ascii=False, default=str)
print("明细 → output/recheck_20261105.json")
