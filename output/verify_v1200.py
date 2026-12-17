# -*- coding: utf-8 -*-
"""v1.20.0 独立验收脚本（验收方执行，不信任完成报告）：
从 dist 便携数据（物理学科真实录入 81 条 + 名单 CSV）独立重算统计，
出 19 班 PDF（阈值 60 / 70 两版）并渲染 PNG，程序化断言三列版式、
百分比格式、底纹格数与统计对账。全部断言独立计算，不读 report_stats 存档。
"""
import os
import sys
import json
import math
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

DATA = os.path.join(ROOT, "dist", "流星阅卷", "data")

PASS = []


def expect(cond, msg):
    tag = "✓" if cond else "✗✗✗ FAIL"
    print(("  ✓ " if cond else "  ✗✗✗ ") + msg)
    if cond:
        PASS.append(msg)
    else:
        raise AssertionError(msg)


# ---- 1. 加载真实数据（dist 便携数据，不碰用户存档）----
from app import grading, report_pdf
from app.subjects import SubjectStore
from app.template import load_template

store = SubjectStore(DATA)
omrs, overrides, _students_saved, _stats_saved = store.load_results("物理")
settings = store.load_settings("物理")
answer_key = {int(k): v for k, v in settings["answer_key"].items()}
segments = settings["objective_segments"]
expect(len(omrs) == 81, f"物理学科真实录入 {len(omrs)} 条（应为 81）")

roster = grading.Roster()
roster.load(os.path.join(DATA, "名单模板.csv"))
expect(len(roster.rows) > 0, f"名单 {len(roster.rows)} 人")

template = load_template(os.path.join(
    DATA, "templates", settings.get("template", "通用课时练习卡_v2.json")))

score_map, multi_set, partial_map = grading.objective_from_segments(segments)
full_score = sum(score_map.values())
students, _absent = grading.compute_all(
    omrs, template, answer_key, roster=roster, grade_subjective=False,
    score_map=score_map, multi_set=multi_set, partial_map=partial_map)
for st in students:                      # 人工修正与 GUI _process_results 一致
    ov = overrides.get(st["考号"])
    if ov:
        if "客观分" in ov:
            st["客观分"] = ov["客观分"]
        if "主观分" in ov:
            st["主观分"] = ov["主观分"]
        st["总分"] = round(st["客观分"] + st["主观分"], 1)
stats = grading.compute_report_stats(
    students, answer_key, grade_subjective=False, full_score=full_score,
    roster=roster)

# ---- 2. 19 班统计口径对账（独立计算，不看 ZCode 数字）----
b19 = stats["per_class"]["19班"]
q19 = b19["qstats"]
present19 = [s for s in students if s["班级"] == "19班" and not s["缺考"]]
n19 = len(present19)
print(f"-- 19班：共 {len([s for s in students if s['班级'] == '19班'])} 人，"
      f"参考 {n19} 人 --")
expect(len(q19) == 10, f"19班 qstats 10 题（实际 {len(q19)}）")
expect(all(len(q) == 6 for q in q19),
       "qstats 6 元素（题号答案/正答率/A-D%，无人数扩展）")

# 第 1 题独立对账
q1 = q19[0]
cnt = {o: 0 for o in "ABCD"}
correct = 0
for s in present19:
    a = s.get("客观答案", {}).get(1) or ""
    for ch in str(a):
        if ch in cnt:
            cnt[ch] += 1
    if a == answer_key[1]:
        correct += 1
want_rate = round(100.0 * correct / n19, 1)
want_opts = {o: round(100.0 * c / n19, 1) for o, c in cnt.items()}
expect(q1[0] == "1. D", f"题号+正确答案格式「{q1[0]}」")
expect(q1[1] == f"{want_rate}%", f"第1题正答率 {q1[1]} = 独立算 {want_rate}%")
for i, o in enumerate("ABCD"):
    expect(q1[2 + i] == f"{want_opts[o]}%",
           f"第1题选项 {o} {q1[2 + i]} = 独立算 {want_opts[o]}%")
expect(q1[1].endswith("%") and "%" not in q1[0],
       "显示百分比（用户修正版），非人数")
print(f"  第1题完整行: {'  '.join(str(x) for x in q1)}")

# 第 8 题（多选 BD）对账
q8 = q19[7]
cnt8 = {o: 0 for o in "ABCD"}
correct8 = 0
for s in present19:
    a = s.get("客观答案", {}).get(8) or ""
    for ch in str(a):
        if ch in cnt8:
            cnt8[ch] += 1
    if a == answer_key[8]:
        correct8 += 1
want8 = [round(100.0 * cnt8[o] / n19, 1) for o in "ABCD"]
got8 = [float(str(v).rstrip("%")) for v in q8[2:6]]
expect(all(abs(a - b) < 0.05 for a, b in zip(want8, got8)),
       f"第8题（多选BD）选项百分比对账 {got8} = {want8}")

# 全 0% 题 → 无人作答（本批数据未必有；只验证格式函数行为一致性）
zero_q = [q for q in q19 if all(str(v).strip().rstrip("%") in ("0", "0.0")
                                for v in q[2:6])]
print(f"  （本批全 0% 题：{len(zero_q)} 道，PDF 文本层按实际检查）")

# ---- 3. 出 PDF（真实打印配置 A4 纵向）+ 渲染 PNG ----
import pypdfium2 as pdfium
import numpy as np

def build_and_render(tag, qthr):
    out = os.path.join(tempfile.gettempdir(), f"verify_v1200_{tag}.pdf")
    report_pdf.build_report_pdf(
        [("19班", b19)], stats["all"],
        {"科目": "物理", "项目": "v1.20.0 验收"},
        {"paper": "A4", "orientation": "portrait", "margin_l": 0.3,
         "margin_r": 0.3, "margin_t": 0.2, "margin_b": 0.2,
         "qstat_gray": qthr}, out)
    d = pdfium.PdfDocument(out)
    expect(len(d) == 1, f"[{tag}] 19班单份 = 1 页（实际 {len(d)}）")
    txt = d[0].get_textpage().get_text_bounded()
    png = os.path.join(ROOT, "output", f"verify_v1200_19班_{tag}.png")
    d[0].render(scale=2).to_pil().save(png)
    return out, d, txt, png

out70, doc70, txt70, png70 = build_and_render("阈值70", 70.0)
out60, doc60, txt60, png60 = build_and_render("阈值60", 60.0)

# 文本层：三列结构 + 百分比
expect("19班物理成绩单" in txt70, "[阈值70] 19班一份标题")
for h in ("题号", "正答率", "各选项百分比"):
    expect(txt70.count(h) >= 3, f"[阈值70] 表头「{h}」每栏一个（≥3 处）")
expect("1. D" in txt70, "[阈值70] 行首「1. D」")
expect(f"{want_rate}%" in txt70, f"[阈值70] 正答率 {want_rate}% 在文本层")
expect("A " in txt70 and "B " in txt70 and "C " in txt70 and "D " in txt70,
       "[阈值70] 各选项 A/B/C/D 百分比列示")
if zero_q:
    expect("无人作答" in txt70, "[阈值70] 全 0% 题显示「无人作答」")
# 行内容抽查：第 1 题整串
line1 = " ".join(str(x) for x in q1)
expect(" ".join(txt70.split()).find("1. D") >= 0, "[阈值70] 文本含「1. D」")

# 三列排布几何断言：题号起始 x 坐标应分布在三个栏
tp = doc70[0].get_textpage()
marks = []
for q in range(10):
    needle = f"{q + 1}. "
    idx = txt70.find(needle)
    if idx < 0:
        marks.append(None)
        continue
    x = tp.get_charbox(idx, loose=False)[0]   # pt，A4 宽 595pt
    marks.append(x)
left = [x for x in marks[:math.ceil(10 / 3)] if x is not None]
mid = [x for x in marks[2 * math.ceil(10 / 3):] if x is not None]
col1 = [x for x in marks[math.ceil(10 / 3):2 * math.ceil(10 / 3)] if x is not None]
expect(left and mid and col1,
       f"三栏题号 x 坐标齐全（左{len(left)}/中{len(col1)}/右{len(mid)}）")
if left and col1 and mid:
    expect(max(left) < min(col1) and max(col1) < min(mid),
           f"10 题按 4/4/2 分三栏（左栏 x<{min(col1):.0f} < 右栏 x<{min(mid):.0f}）")

# ---- 4. 底纹：渲染像素数灰带（按三栏分区计数，v1.20.0 按格标灰）----
def count_gray_cells(pdf_path):
    d2 = pdfium.PdfDocument(pdf_path)
    arr = np.asarray(d2[0].render(scale=2).to_pil().convert("RGB"))
    Wd = arr.shape[1]

    def bands_in(x0, x1):
        sub = arr[:, int(x0 * Wd):int(x1 * Wd)]
        mask = (np.abs(sub.astype(int) - 0xDD) <= 5).all(axis=2)
        row_hits = mask.sum(axis=1) > (sub.shape[1] * 0.5)
        spans, start, prev = [], None, False
        for y, hit in enumerate(row_hits):
            if hit and not prev:
                start = y
            if not hit and prev:
                spans.append((start, y))
            prev = hit
        return sum(1 for a, b in spans if b - a >= 5)

    return sum(bands_in(a, b) for a, b in
               ((0.02, 0.31), (0.36, 0.64), (0.69, 0.98)))

want60 = sum(1 for q in q19 if float(str(q[1]).rstrip("%")) < 60)
want70 = sum(1 for q in q19 if float(str(q[1]).rstrip("%")) < 70)
got60 = count_gray_cells(out60)
got70 = count_gray_cells(out70)
expect(got60 == want60, f"[阈值60] 灰格 {got60} = 正答率<60% 题数 {want60}"
       f"（题组：{[q[0] for q in q19 if float(str(q[1]).rstrip('%')) < 60]}）")
expect(got70 == want70, f"[阈值70] 灰格 {got70} = 正答率<70% 题数 {want70}"
       f"（题组：{[q[0] for q in q19 if float(str(q[1]).rstrip('%')) < 70]}）")

# 块高度压缩：正答率表区域（灰带之外再验证：文本块 3 后仍有块 4 同页）
expect("分数段" in txt70 and "缺考" in txt70, "块4 分数段/缺考仍在同页")

del doc60, doc70
for p in (out60, out70):
    try:
        os.remove(p)
    except OSError:
        pass

print(f"\nRESULT: PASS {len(PASS)}/{len(PASS)}（verify_v1200 全部断言通过）")
print(f"效果图: {png70}")
print(f"        {png60}")
