# -*- coding: utf-8 -*-
"""倒卡自动翻身（v1.16.0 第6条）+ 打印成绩单 PDF（v1.16.0 第2/3/5条、
v1.17.0 三条版式打磨）测试。

倒卡：105819 page_001 转 180° 模拟倒卡 → autoflip 读回 000642043；
      正向 11 页零变化；空白卡不误转。
PDF：四块版式/纵向同页/按班分份（真实统计块驱动，程序化断言）。
"""
import os
import sys
import glob
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import cv2
import numpy as np
from app import omr
from app.template import load_template


def expect(cond, msg):
    if not cond:
        raise AssertionError(msg)
    print("  ✓", msg)


print("-- 倒卡自动翻身（第6条）--")
tpl = load_template("templates/通用课时练习卡.json")
kw = dict(read_subjective=False, dropout=False, segments=[(1, 10)],
          faint_fallback=True)

# v1.30.12：原来钉死 20261017_105819 这一批（11 页），但 dist 批次按保留
# 策略轮换后该批已不在，写死批次会让这条回归在某台机器上无声失效。
# 改成「动态取一个可用批次」，断言也跟着改成不依赖具体批次的不变量：
# 倒卡翻回后读出的考号 == 正向读出的考号。
from scanpick import pick_batches

_batches = pick_batches("物理")
if not _batches:
    print("  SKIP 倒卡段：dist 里没有可用的物理扫描批次（数据已轮换）")
else:
    batch_name, pages = _batches[0]
    print(f"  （批次 {batch_name}，{len(pages)} 页）")
    # 找一张能读出考号的页（跳过空白卡/废卡）
    img1 = r_norm = None
    for p in pages:
        img = omr.load_image(p)
        r = omr.recognize_card(img, tpl, page_name="t_norm", **kw)
        if r["student_no"]:
            img1, r_norm = img, r
            break
    if img1 is None:
        print("  SKIP 倒卡段：该批次没有能读出考号的卡")
    else:
        expect(bool(r_norm["student_no"]),
               f"正向 page_001 读出考号 {r_norm['student_no']}")

        img_flip = cv2.rotate(img1, cv2.ROTATE_180)
        r_flip_raw = omr.recognize_card(img_flip, tpl, page_name="t_flip", **kw)
        # 断言的是「不翻身就不可用」，不是「字段必须全空」：批次按保留策略
        # 轮换后，倒卡原样识别会随批次读出不同形态的残号——20261125 批读
        # 1 位残号（如 '9'），20261127 批读 8 位乱码（如 '32336266'）且
        # 可能蹭出几个噪声涂点。只要读不出正确完整考号（名单查不到、废卡
        # 特征旗标在），autoflip 就有存在价值；写死「考号空/0 题」会随批次
        # 变红（假失败，见 2026-12-01 定位）。
        flip_no = (r_flip_raw["student_no"] or "").strip()
        expect(flip_no != r_norm["student_no"],
               f"倒卡不翻身读不出正确考号（实际 {flip_no!r}）")
        expect(any("考号" in f or "涂点过少" in f
                   for f in r_flip_raw["flags"]),
               f"倒卡 flags 呈废卡特征（考号异常/涂点过少）: {r_flip_raw['flags']}")

        r_auto = omr.recognize_card_autoflip(img_flip, tpl, page_name="t_auto", **kw)
        expect(r_auto["student_no"] == r_norm["student_no"],
               f"倒卡 autoflip 读回 {r_norm['student_no']}"
               f"（实际 {r_auto['student_no']!r}）")
        expect(r_auto.get("_autoflipped") is True
               and any("180" in f for f in r_auto["flags"]),
               "flags 追加倒放提示")

        diff = 0
        for p in pages:
            img = omr.load_image(p)
            a = omr.recognize_card(img, tpl, page_name="a", **kw)
            b = omr.recognize_card_autoflip(img, tpl, page_name="b", **kw)
            if (a["student_no"], a["choices"], a.get("choice_ambiguous")) != \
               (b["student_no"], b["choices"], b.get("choice_ambiguous")):
                diff += 1
        expect(diff == 0, f"正向 {len(pages)} 页 autoflip 零变化（diff={diff}）")

blank = np.full((2000, 1400), 245, dtype=np.uint8)
rb = omr.recognize_card_autoflip(blank, tpl, page_name="blank", **kw)
expect(not rb.get("_autoflipped") and not rb["student_no"],
       "空白卡转 180° 仍读不出 → 保持废卡原判，不误转")

print("-- 打印成绩单 PDF（第2/3/5条）--")
from app import grading, report_pdf

omr_results = []
answer_key = {1: "D", 2: "C", 3: "C", 4: "D", 5: "C", 6: "B", 7: "C",
              8: "BD", 9: "A", 10: "B"}
choices_pool = [
    {1: "D", 2: "C", 3: "C", 4: "D", 5: "C", 6: "B", 7: "C", 8: "B", 9: "A", 10: "B"},
    {1: "D", 2: "C", 3: "A", 4: "A", 5: "C", 9: "A"},
    {1: "A", 3: "C", 8: "B"},
]
class _MiniRoster:
    def __init__(self, rows):
        self.rows = rows
    def get(self, no):
        return self.rows.get(str(no), {})


roster_rows = {"000642099": {"姓名": "缺考生", "班级": "19班"}}
omr_results = []
for cls in ("19班", "20班"):
    for i in range(6):
        no = f"0006420{i:02d}" if cls == "19班" else f"0006430{i:02d}"
        roster_rows[no] = {"姓名": f"学生{i}", "班级": cls}
        omr_results.append({"student_no": no, "choices": choices_pool[i % 3],
                            "choice_ambiguous": {}, "sub_scores": {},
                            "flags": []})
score_map, multi_set, partial_map = grading.objective_from_segments(
    [{"start": 1, "end": 10, "type": "多选", "pts": 5.0, "partial": 3.0}])
students, _ = grading.compute_all(omr_results, {"score_scheme": {}}, answer_key,
                                  _MiniRoster(roster_rows), grade_subjective=False,
                                  score_map=score_map, multi_set=multi_set,
                                  partial_map=partial_map)
stats = grading.compute_report_stats(students, answer_key,
                                     grade_subjective=False, full_score=50.0,
                                     roster=_MiniRoster(roster_rows))
expect(set(stats["per_class"]) == {"19班", "20班"}, "统计块按班分组")
b19 = stats["per_class"]["19班"]
expect(len(b19["rows"]) == 6, "块1 行数=班级人数")
r0 = b19["rows"][0]
expect(len(r0) == 5, f"块1 每行 5 列（v1.17.0 名次错位修复）: {r0}")
expect(r0[0].startswith("000") and "/" in r0[4],
       f"块1 考号干净、班/年名次同格（如 1/1）: {r0[0]} {r0[4]}")
expect(len(b19["compare"]) == 9 and b19["compare"][0] == 6,
       "块2 对比行 9 列（人数/最高/最低/客观均分/主观均分/均分/前10/30/50）")
expect(len(b19["qstats"]) == 10 and b19["qstats"][0][0] == "1D",
       f"块3 正答率表 10 题，格式「1D」（v1.22.1 去点）: {b19['qstats'][0][0]!r}")
expect(len(b19["qstats"][0]) == 6,
       "块3 qstats 6 元素（用户修正：选项显示百分比，不加人数）")
expect(b19["qstats"][0][2] == "33%",
       f"块3 百分比取整（round）: {b19['qstats'][0][2]!r}")
expect(b19["qstats"][0][1] == "67%",
       f"块3 正答率取整: {b19['qstats'][0][1]!r}")
expect(b19["qstats"][0][1].endswith("%"), "块3 正答率为百分比")
expect(any("人" in s for s in b19["bins"]), "块4 分数段含人数")
expect(b19["absent"] == ["缺考生"],
       f"块4 缺考=本班名单−有成绩（学生99 在名单无成绩）: {b19['absent']}")
b20 = stats["per_class"]["20班"]
expect(b20["absent"] == [], "块4 20班无缺考（名单6人全有成绩）")
expect(stats["all"]["rows"][0][4] and "/" not in stats["all"]["rows"][0][4],
       "全部份班名次空→只显年名次（无空斜杠）")

# 方向与纸张
expect(report_pdf.paper_size("A4", "portrait") == (210.0, 297.0), "A4 纵向尺寸")
expect(report_pdf.paper_size("A4", "landscape") == (297.0, 210.0),
       "A4 横向=宽高对调")
expect(report_pdf.paper_size("B5", "portrait") == (176.0, 250.0), "B5")
expect(report_pdf.paper_size("32开", "portrait") == (130.0, 184.0), "32开")

# 每班一份：勾两个班 → 2 页；纵向默认
import pypdfium2 as pdfium
settings = {"paper": "A4", "orientation": "portrait", "margin_l": 0.3,
            "margin_r": 0.3, "margin_t": 0.2, "margin_b": 0.2}
out = os.path.join(tempfile.gettempdir(), "test_report_pdf_v1160.pdf")
report_pdf.build_report_pdf(
    [("19班", stats["per_class"]["19班"]),
     ("20班", stats["per_class"]["20班"])],
    stats["all"], {"科目": "物理", "项目": "测试"}, settings, out)
doc = pdfium.PdfDocument(out)
expect(len(doc) == 2, f"勾两个班 = 2 页各一份（实际 {len(doc)}）")
w, h = doc[0].get_size()
expect(h > w, f"默认纵向（{w:.0f}×{h:.0f}）")
txt = doc[0].get_textpage().get_text_bounded()
expect("19班物理成绩单" in txt, "第 1 页=19班一份（含标题）")
expect("20班" not in txt.split("班级")[0].split("题号")[0].strip()
       or "20班物理成绩单" not in txt, "两班不混在同一份")
txt2 = doc[1].get_textpage().get_text_bounded()
expect("20班物理成绩单" in txt2, "第 2 页=20班一份")
for blk in ("班级", "人数", "最高分", "最低分", "客观均分", "主观均分",
            "均分", "前10均分", "正答率", "分数段", "缺考"):
    expect(blk in txt, f"四块版式含「{blk}」")
expect("1D" in txt, "正答率表行首「1D」（v1.22.1 去点格式）")
expect(txt.count("正答率 A B C D") == 3,
       f"6 列表头（题号|正答率|A|B|C|D）每栏一个 x{txt.count('正答率 A B C D')}")
# 6 列整行：题号|正答率|A|B|C|D 各列数字（6 人班第 1 题：A 33.3/B 0/C 0/D 66.7）
expect("1D 67% 33% 0% 0% 67%" in txt,
       "A-D 列整数百分比（行=1D 正答率 A B C D，v1.22.1）")
expect("缺考生" in txt, "缺考行列出名单缺考生姓名")

# v1.21.0 无人作答合并格
import copy
blk_na = copy.deepcopy(b19)
blk_na["qstats"] = [["5. A", "0%", "0%", "0%", "0%", "0%"]]
out_na = os.path.join(tempfile.gettempdir(), "test_qstat_noanswer.pdf")
report_pdf.build_report_pdf([("19班", blk_na)], stats["all"],
    {"科目": "物理", "项目": "测试"},
    {"paper": "A4", "orientation": "portrait", "margin_l": 1.0,
     "margin_r": 0.3, "margin_t": 0.2, "margin_b": 0.2, "qstat_gray": 60},
    out_na)
_d = pdfium.PdfDocument(out_na)
t_na = _d[0].get_textpage().get_text_bounded()
expect("无人作答" in t_na, "全 0% 题 A-D 合并显示「无人作答」")
expect(t_na.count("0% 0% 0% 0%") == 0, "不出现 4 个 0% 占四列")
del _d

# v1.21.0 左边距默认 1cm（settings 不传 margin_l）
out_m = os.path.join(tempfile.gettempdir(), "test_margin_default.pdf")
report_pdf.build_report_pdf([("19班", b19)], stats["all"],
    {"科目": "物理", "项目": "测试"},
    {"paper": "A4", "orientation": "portrait", "margin_r": 0.3,
     "margin_t": 0.2, "margin_b": 0.2, "qstat_gray": 0},
    out_m)
_dm = pdfium.PdfDocument(out_m)
_tp = _dm[0].get_textpage()
# 首个文本片段的 x 坐标 ≥ 1cm 边距(28.3pt)
import pypdfium2.raw as pdfium_raw
_rects = []
_tp2 = _dm[0].get_textpage()
x0_min = None
for _i in range(_tp2.count_rects(0, len(_tp2.get_text_bounded()))):
    l, b, r, t = _tp2.get_rect(_i)
    x0_min = l if x0_min is None else min(x0_min, l)
expect(x0_min is not None and x0_min >= 27.0,
       f"左边距默认 1cm（文本最左 x={x0_min:.1f}pt ≥ 28.3-1）")
del _dm
expect("优秀率" not in txt and "及格率" not in txt and "低分率" not in txt,
       "对比表无优秀率/及格率/低分率（用户调整①）")

# ---- v1.19.0 正答率底纹：渲染像素验证 ----
def _qstat_group_ranges(blk, settings, page_w_mm=210.0):
    """正答率表三组的水平区间（页宽比例）。

    v1.30.12：原先直接写死 (0.02-0.31)/(0.36-0.64)/(0.69-0.98)——那是
    **学生主表**三组的宽度假设；正答率表每组只有 48.9mm（A-D 题，组宽
    7+9.9+8×4），起点 ml=3mm，组间缝 3mm，实际落在 0.018/0.265/0.513。
    用错的区间去数，灰底明明画对了也会数出「少了几条」——假失败。
    这里按 report_pdf 的排版常量算出真实区间。
    """
    qstats = blk.get("qstats") or []
    if not qstats:
        return []
    g_opt = max(len(q) for q in qstats) - 2
    g_w = 7.0 + 9.9 + 8.0 * g_opt
    gap, ml = 3.0, float(settings.get("margin_l", 1.0)) * 10
    return [((ml + i * (g_w + gap)) / page_w_mm + 0.004,
             (ml + i * (g_w + gap) + g_w) / page_w_mm - 0.004)
            for i in range(3)]


def _count_gray_bands(pdf_path, ranges):
    """渲染 PDF 首页，数 #DDDDDD 底纹格条数。
    v1.20.0 三列压缩：底纹只标低于阈值的题组**所在格**，跨栏同一行的
    灰格会拼成一条 y 带——按各题组的水平区间分别计数。"""
    import numpy as np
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
        if prev:
            spans.append((start, len(row_hits)))
        # 只数有厚度的真底纹带（row_h≈4.6mm 渲染后 ~24px；1px 抗锯齿假带排除）
        return sum(1 for a, b in spans if b - a >= 5)

    return sum(bands_in(x0, x1) for x0, x1 in ranges)


b19q = stats["per_class"]["19班"]["qstats"]
want60 = sum(1 for q in b19q if float(q[1].rstrip("%")) < 60)
out60 = os.path.join(tempfile.gettempdir(), "test_qstat60.pdf")
_gsettings = {"paper": "A4", "orientation": "portrait", "margin_l": 0.3,
              "margin_r": 0.3, "margin_t": 0.2, "margin_b": 0.2,
              "qstat_gray": 60}
report_pdf.build_report_pdf(
    [("19班", stats["per_class"]["19班"])], stats["all"],
    {"科目": "物理", "项目": "测试"}, _gsettings, out60)
_got60 = _count_gray_bands(out60, _qstat_group_ranges(
    stats["per_class"]["19班"], _gsettings))
expect(_got60 == want60 and want60 > 0,
       f"阈值60：灰底题行 {_got60} 条 = 正答率<60% 的题数 {want60}")
out0 = os.path.join(tempfile.gettempdir(), "test_qstat0.pdf")
report_pdf.build_report_pdf(
    [("19班", stats["per_class"]["19班"])], stats["all"],
    {"科目": "物理", "项目": "测试"},
    {"paper": "A4", "orientation": "portrait", "margin_l": 0.3,
     "margin_r": 0.3, "margin_t": 0.2, "margin_b": 0.2, "qstat_gray": 0},
    out0)
expect(_count_gray_bands(out0, _qstat_group_ranges(
    stats["per_class"]["19班"], _gsettings)) == 0, "阈值0：全白底无灰带")
del doc
for _p in (out, out60, out0):
    try:
        os.remove(_p)
    except OSError:
        pass

print("✅ 倒卡翻身 + PDF 版式测试全部通过")
