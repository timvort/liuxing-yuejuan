# -*- coding: utf-8 -*-
"""v1.24.0 学情画像二期 mock 试跑（任务单第二节四条 + 完成标准 2~6）。

全链路不联网、不动用户数据（临时 SQLite 库）：
  1. 手动改分/补录：record_manual_dimension 存 evaluations（source=教师手动）、
     没评过的维度补录、manual_dimension_history、GUI 对话框接线存在；
  2. 题目录入：questions 表落库（knowledge_code）、latest_questions 30 天
     窗口 + 同答题区取最新；dimension_pass（FakeLLM）把维度分挂到知识点
     名下，无题目时保持一期整卷行为；
  3. 公式预览：$..$ 切分、分数上下叠+横线、根号上划线、上下标升降、
     常用公式按钮全部可解析（Canvas 手绘排版，假画布断言）；
  4. 学情合并：CSV(GBK)/xlsx 两种文件解析 → 合并入库 → 重复导入幂等
     （判重=学生+科目+维度+日期+分数）→ 合并后画像立即可查；带年级行
     写 students.grade_name；
  5. 维度维护：新增/改名/改层级/删除（有记录软删、无记录硬删），
     dimension_tuples 喂 dimensions_for_subject 生效；
  6. 年级层级：名单带「年级」列（grading.Roster 解析）→ sync_roster 写
     grade_name → list_grades → query_portrait(scope=grade) 按年级过滤；
     知识点画像：选父知识点（含下级）出维度画像 + 下级掌握度，
     draw_bars 有输出。
"""
import os
import sys
import csv
import shutil
import tempfile
import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

TMP = tempfile.mkdtemp(prefix="portrait_v1240_")
DB = os.path.join(TMP, "portrait.db")
# 对话框（手动改分/题目录入等）走默认库路径——指到临时库，绝不碰用户数据
os.environ["PORTRAIT_DB"] = DB

from vutil import v_at_least  # noqa: E402
from app import __version__, portrait_db
from app.gui import (PortraitWindow, MainApp, dimension_pass,
                     draw_rich_text, draw_bars, parse_dollars,
                     _parse_math, FORMULA_BUTTONS,
                     _ManualScoreDialog, _QuestionEntryDialog,
                     _MergeDialog, _DimensionManageDialog, _KnowledgePicker)


def expect(cond, msg):
    if not cond:
        raise AssertionError(msg)
    print("  ✓", msg)


print("-- 0. 版本与建库 --")
expect(v_at_least(__version__, "1.29.0"),
           f"版本号 1.29.0：实际 {__version__}")
ROSTER = {"000642906": {"姓名": "杨静雯", "班级": "29班", "年级": "初三"},
          "000642902": {"姓名": "欧亦诺", "班级": "29班", "年级": "初三"},
          "000642911": {"姓名": "测试生", "班级": "30班", "年级": "初二"}}
portrait_db.init_db(db_file=DB, knowledge_dir=None, roster=ROSTER)
conn = portrait_db.connect(DB)
cols = [r[1] for r in conn.execute("PRAGMA table_info(students)")]
tables = [r[0] for r in conn.execute(
    "SELECT name FROM sqlite_master WHERE type='table'")]
conn.close()
expect("grade_name" in cols, f"students 表有 grade_name 字段：{cols}")
expect("questions" in tables, f"questions 表已建：{tables}")

print("-- 1. 手动改分 / 补录 --")
rid = portrait_db.record_manual_dimension("000642906", "物理", "审题能力", 4,
                                          db_file=DB)
expect(rid is not None, "改分存 evaluations（返回行号）")
conn = portrait_db.connect(DB)
row = conn.execute(
    "SELECT source, score FROM evaluations WHERE id=?", (rid,)).fetchone()
conn.close()
expect(row["source"] == "教师手动" and row["score"] == 4,
       f"source='教师手动'、分=4：{dict(row)}")
rid2 = portrait_db.record_manual_dimension("000642906", "物理", "表达能力（书面/口头）",
                                           2, db_file=DB)
hist = portrait_db.manual_dimension_history("000642906", "物理", "审题能力",
                                            db_file=DB)
expect(rid2 is not None and len(hist) == 1,
       "补录：没评过的维度（文科专属）也能直接打分入库")
expect(hist[0]["score"] == 4, "manual_dimension_history 能查到刚改的分")
expect(hasattr(PortraitWindow, "_manual_score_dialog")
       and _ManualScoreDialog is not None,
       "画像窗口「手动改分」按钮 + 对话框接线存在")

print("-- 2. 题目录入 + AI 打分挂靠知识点 --")
qid = portrait_db.add_question("物理", "主观1",
                               "求加速度 $a=\\frac{F}{m}$", "牛顿第二定律",
                               "zsd18213", "长度单位及换算", "", db_file=DB)
expect(qid is not None, "题目录入 questions 表")
# 同答题区再录一道更新的 → latest_questions 取最新
portrait_db.add_question("物理", "主观1", "新题（应生效）", "新解析",
                         "zsd18203", "长度和时间的测量", "", db_file=DB)
# 过期题目（40 天前）不应被挂靠
old = (datetime.datetime.now()
       - datetime.timedelta(days=40)).strftime("%Y-%m-%d %H:%M:%S")
conn = portrait_db.connect(DB)
conn.execute("INSERT INTO questions(subject, region, title, answer, "
             "knowledge_code, knowledge_name, image_path, created_at) "
             "VALUES ('物理','主观2','旧题','','zsd99999','过期','',?)", (old,))
conn.commit()
conn.close()
qs = portrait_db.latest_questions("物理", db_file=DB)
expect(len(qs) == 1 and qs[0]["title"] == "新题（应生效）"
       and qs[0]["knowledge_code"] == "zsd18203",
       "latest_questions：30 天窗口 + 同答题区只取最新，过期题不挂靠")

import numpy as np
import cv2
img = os.path.join(TMP, "card.png")
cv2.imwrite(img, np.full((40, 120, 3), 255, np.uint8))


class FakeChatLLM(object):
    """假 AI：记录 prompt，按维度清单回打分 JSON。"""

    def __init__(self):
        self.prompts = []

    def grade_dimensions(self, image, question, subject, rubric="",
                         dimensions=None):
        self.prompts.append((question, subject, rubric, list(dimensions or [])))
        dims = dimensions or ["审题能力", "计算能力"]
        scores = ",".join(f'{{"dimension": "{d}", "score": 3}}' for d in dims)
        return {"scores": [{"dimension": d, "score": 3} for d in dims],
                "confidence": 0.9, "comment": "ok", "error": None}


fake = FakeChatLLM()
cards = [(img, img)]
results = [{"student_no": "000642906", "flags": []}]
n = dimension_pass(fake, cards, results, "物理",
                   {"主观1": {"problem": "旧题干", "answer": ""}},
                   roster=ROSTER, db_file=DB)
conn = portrait_db.connect(DB)
kp_rows = conn.execute(
    "SELECT DISTINCT knowledge_code, source_detail FROM evaluations "
    "WHERE knowledge_code != ''").fetchall()
conn.close()
expect(n == 5, f"逐题挂靠落库 5 条（通用3+理科2）：实际 {n}")
expect(len(kp_rows) == 1 and kp_rows[0]["knowledge_code"] == "zsd18203",
       f"维度分挂到最新题的知识点名下：{[dict(r) for r in kp_rows]}")
expect("新题（应生效）" in fake.prompts[0][0],
       "AI 收到的题面是题目库里的新题（不是模板旧题干）")
# 无题目 → 一期整卷行为（不挂知识点）
conn = portrait_db.connect(DB)
conn.execute("DELETE FROM questions")
conn.commit()
conn.close()
fake2 = FakeChatLLM()
n2 = dimension_pass(fake2, cards, results, "物理",
                    {"主观1": {"problem": "模板题干", "answer": "要点"}},
                    roster=ROSTER, db_file=DB)
conn = portrait_db.connect(DB)
n_nokp = conn.execute(
    "SELECT COUNT(*) FROM evaluations WHERE id>? AND knowledge_code=''", (rid2,)
).fetchone()[0]
conn.close()
expect(n2 == 5 and fake2.prompts[0][0] == "主观1 模板题干",
       "无题目时保持一期整卷一次调用（题面=模板答题区）")
expect(n_nokp >= n2, "整卷路径的维度分不挂知识点（knowledge_code 空）")

print("-- 3. 公式预览（Canvas 手绘 LaTeX 子集） --")


class FakeCanvas:
    def __init__(self):
        self.calls = []

    def create_text(self, *a, **kw):
        self.calls.append(("t", a, kw))
        return len(self.calls)

    def create_line(self, *a, **kw):
        self.calls.append(("l", a, kw))
        return len(self.calls)

    def create_rectangle(self, *a, **kw):
        self.calls.append(("r", a, kw))
        return len(self.calls)


segs = parse_dollars("已知 $x$ 和 $\\frac{a}{b}$")
expect(segs == [("text", "已知 "), ("math", "x"),
                ("text", " 和 "), ("math", "\\frac{a}{b}")],
       f"$..$ 公式段切分：{segs}")
meas = lambda t, s: len(t) * s * 0.6
fc = FakeCanvas()
sample = (r"力 $F=\frac{m v^{2}}{r}$，角 $\angle A=90^{\circ}$，"
          r"根号 $\sqrt{a^{2}+b^{2}}$，$a \ne b$，$\pi \times \le \ge \approx \infty$")
h = draw_rich_text(fc, 0, 0, 700, sample, meas, size=14)
lines = [c for c in fc.calls if c[0] == "l"]
texts = {}
for c in fc.calls:
    if c[0] == "t":
        texts.setdefault(c[2].get("text"), []).append(round(c[1][1], 1))
expect(len(lines) >= 2, f"分数线+根号上划线有绘制（create_line×{len(lines)}）")
expect(texts["2"][0] < texts["m v"][0] < texts["r"][0],
       f"分数上下叠+上标抬高：2@{texts['2'][0]} < m v@{texts['m v'][0]} < r@{texts['r'][0]}")
for sym in ("√", "∠", "°", "≠", "π", "×"):
    expect(sym in texts, f"符号宏转印刷体 Unicode：{sym}")
for lbl, snip in FORMULA_BUTTONS:
    _parse_math(snip.replace("{}", "{x}"), meas, 14)
expect(True, f"常用公式按钮 {len(FORMULA_BUTTONS)} 个全部可解析")
expect(hasattr(PortraitWindow, "_question_entry_dialog")
       and hasattr(_QuestionEntryDialog, "_preview"),
       "画像窗口「题目录入」按钮 + 预览方法接线存在")

print("-- 4. 学情合并（CSV/xlsx → 同一 portrait.db）--")
# CSV（UTF-8-BOM，模拟另一台机器导出的评价明细）
csv_path = os.path.join(TMP, "学情.csv")
with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
    w = csv.writer(f)
    w.writerow(["时间", "学号", "姓名", "班级", "年级", "科目", "维度",
                "分（1-5）", "知识点编号", "来源", "备注"])
    w.writerow(["2026-10-01 10:00:00", "000642906", "杨静雯", "29班", "初三",
                "物理", "审题能力", 4, "", "导入合并", "外校数据"])
    w.writerow(["2026-10-01 10:00:00", "000642902", "欧亦诺", "29班", "初三",
                "物理", "计算能力", 2, "zsd18203", "导入合并", ""])
    w.writerow(["2026-10-02 11:00:00", "000642906", "杨静雯", "29班", "",
                "物理", "审题能力", 5, "", "", ""])     # 同维度不同日=新记录
    w.writerow(["2026-10-04 08:00:00", "000642909", "转学生", "31班", "初一新",
                "数学", "审题能力", 3, "", "", ""])     # 新学生带年级
    w.writerow(["", "000642910", "坏行", "31班", "",
                "数学", "审题能力", "bad", "", "", ""])  # 坏行（分数非数字）
rows, bad = portrait_db.parse_evaluations_file(csv_path)
expect(len(rows) == 4 and bad == 1,
       f"CSV 解析 4 条有效 + 1 条坏行跳过：{len(rows)}/{bad}")
m1 = portrait_db.merge_evaluations(rows, db_file=DB)
expect(m1["imported"] == 4 and m1["skipped"] == 0 and m1["students"] == 1,
       f"首次合并导入 4 条、自动补建 1 名新学生：{m1}")
m2 = portrait_db.merge_evaluations(rows, db_file=DB)
expect(m2["imported"] == 0 and m2["skipped"] == 4,
       f"重复导入同一文件全部判重跳过（学生+科目+维度+日期+分数）：{m2}")
# xlsx（openpyxl 生成，表头同本软件「导出Excel」）
from openpyxl import Workbook
xlsx_path = os.path.join(TMP, "学情.xlsx")
wb = Workbook()
ws = wb.active
ws.title = "评价明细"
ws.append(["时间", "学号", "姓名", "班级", "年级", "科目", "维度",
           "分（1-5）", "知识点编号", "来源", "备注"])
ws.append(["2026-10-03 09:00:00", "000642911", "测试生", "30班", "初二",
           "化学", "记忆能力（公式/概念能否准确复述）", 3, "", "导入合并", ""])
wb.save(xlsx_path)
rows2, _ = portrait_db.parse_evaluations_file(xlsx_path)
m3 = portrait_db.merge_evaluations(rows2, db_file=DB)
expect(m3["imported"] == 1, f"xlsx 合并导入 1 条：{m3}")
p = portrait_db.query_portrait(scope="class", target="29班", subject="物理",
                               db_file=DB)
expect(p["n_records"] >= 6,
       f"合并后画像立即可查（29班物理记录数）：{p['n_records']}")
conn = portrait_db.connect(DB)
g = conn.execute("SELECT grade_name FROM students WHERE student_id='000642909'"
                 ).fetchone()
conn.close()
expect(g["grade_name"] == "初一新",
       "合并自动补建新学生（带年级）：转学生 000642909=初一新")
expect(hasattr(PortraitWindow, "_merge_dialog") and _MergeDialog is not None,
       "画像窗口「合并学情文件」按钮 + 对话框接线存在")

print("-- 5. 维度清单维护 --")
did = portrait_db.add_dimension("实验探究能力", "理科专属", db_file=DB)
expect(did is not None, "新增维度「实验探究能力」（理科专属）")
portrait_db.rename_dimension(did, "实验探究", db_file=DB)
portrait_db.set_dimension_layer(did, "通用", db_file=DB)
tups = portrait_db.dimension_tuples(db_file=DB)
expect(("实验探究", "通用", "") in tups, "改名+改层级后清单即时生效")
expect("实验探究" in portrait_db.dimensions_for_subject("物理", all_dims=tups)
       and "实验探究" in portrait_db.dimensions_for_subject("语文", all_dims=tups),
       "通用层级：物理/语文的维度清单都带上新维度")
try:
    portrait_db.add_dimension("审题能力", "通用", db_file=DB)
    raise SystemExit("重名应拦截")
except ValueError:
    expect(True, "重名维度被拦截")
how = portrait_db.delete_dimension(did, db_file=DB)
expect(how == "hard", "无历史记录的维度真删")
# 有记录的维度 → 软删
portrait_db.record_manual_dimension("000642906", "物理", "实验探究", 5,
                                    db_file=DB)
how2 = portrait_db.delete_dimension(
    portrait_db.connect(DB).execute(
        "SELECT id FROM dimensions WHERE name='实验探究'").fetchone()[0],
    db_file=DB)
tups2 = portrait_db.dimension_tuples(db_file=DB)
expect(how2 == "soft" and "实验探究" not in tups2,
       "有历史记录的维度软删（清单不再出现，历史保留）")
expect(hasattr(PortraitWindow, "_dimension_dialog")
       and _DimensionManageDialog is not None,
       "画像窗口「维度维护」按钮 + 对话框接线存在")

print("-- 6. 年级层级 + 知识点画像出数 --")
from app.grading import Roster
roster_csv = os.path.join(TMP, "名单.csv")
with open(roster_csv, "w", newline="", encoding="utf-8-sig") as f:
    w = csv.writer(f)
    w.writerow(["学号", "姓名", "班级", "年级"])
    w.writerow(["100001", "张三", "1班", "高一"])
    w.writerow(["100002", "李四", "2班", "高二"])
r = Roster()
r.load(roster_csv)
expect(r.rows["100001"].get("年级") == "高一",
       "名单加载带「年级」列（grading.Roster）")
portrait_db.sync_roster(r.rows, db_file=DB)
expect(portrait_db.list_grades(db_file=DB) == sorted(
    ["初三", "初二", "初三", "初一新", "高一", "高二"], key=str) or set(
    portrait_db.list_grades(db_file=DB)) == {"初三", "初二", "初一新", "高一", "高二"},
    f"list_grades 汇总全部年级：{portrait_db.list_grades(db_file=DB)}")
p_g1 = portrait_db.query_portrait(scope="grade", target="初三", subject="物理",
                                  db_file=DB)
p_g2 = portrait_db.query_portrait(scope="grade", target="高一", subject="物理",
                                  db_file=DB)
expect(p_g1["n_records"] > 0 and p_g2["n_records"] == 0,
       f"年级范围真正过滤：初三 {p_g1['n_records']} 条 / 高一 {p_g2['n_records']} 条")
expect("grade" in PortraitWindow.SCOPE_MAP.values(),
       "画像窗口范围下拉含「年级」（SCOPE_MAP grade）")
# 知识点画像：父知识点（含下级）出维度画像 + 下级掌握度
# 层级：zsd18203 长度和时间的测量 → zsd18210 长度的单位 → zsd18213 长度单位及换算
kids = portrait_db.kp_descendants(["zsd18203"], db_file=DB)
expect("zsd18213" in kids,
       f"kp_descendants 展开到孙级：{len(kids)} 个编号含 zsd18213")
p_kp = portrait_db.query_portrait(scope="class", target="29班", subject="物理",
                                  content="knowledge", knowledge_code="zsd18203",
                                  db_file=DB)
expect(p_kp["n_records"] == 6,
       f"选父知识点按含下级过滤：{p_kp['n_records']} 条"
       f"（5 条挂 zsd18213 + 1 条合并 zsd18203）")
expect(p_kp["dims"] and any(p_kp["recent"].values()),
       f"知识点维度画像有数：dims={p_kp['dims']} recent={p_kp['recent']}")
expect(any(c == "zsd18203" for c, _n, _a, _k in p_kp["kp"]),
       f"下级知识点掌握度聚合出数：{p_kp['kp']}")
fk = FakeCanvas()
draw_bars(fk, 20, 100, 400, [nm for _c, nm, _a, _n in p_kp["kp"]],
          {nm: a for _c, nm, a, _n in p_kp["kp"]})
expect(any(c[0] == "r" for c in fk.calls),
       "知识点柱状图有输出")
expect(hasattr(PortraitWindow, "_pick_kp") and _KnowledgePicker is not None,
       "画像窗口「选择知识点」按钮 + 选择器接线存在")

print("-- 7. Tk 冒烟：画像窗口 + 四个对话框真实打开 --")
import tkinter as tk
from tkinter import messagebox as _mb
_mb.showinfo = lambda *a, **k: None      # 打桩：自动跑不卡弹窗
_mb.showwarning = lambda *a, **k: None
_mb.showerror = lambda *a, **k: None
_mb.askyesno = lambda *a, **k: True


class _FakeApp:
    subject_name = "物理"
    roster = None
    template = {"essay_regions": {"主观1": {"problem": "", "answer": ""}}}
    cfg = {"paths": {"output_dir": TMP}}


try:
    root = tk.Tk()
    root.withdraw()
    win = PortraitWindow(root, _FakeApp())
    win.update_idletasks()

    def _all_buttons(widget, acc):
        for ch in widget.winfo_children():
            if ch.winfo_class() == "TButton":
                acc.append(str(ch.cget("text")))
            _all_buttons(ch, acc)
        return acc

    btns = _all_buttons(win, [])
    expect(any("手动改分" in b for b in btns)
           and any("题目录入" in b for b in btns)
           and any("合并学情文件" in b for b in btns)
           and any("维度维护" in b for b in btns),
           f"画像窗口数据维护四按钮都在：{[b for b in btns if '改分' in b or '录入' in b or '合并' in b or '维护' in b]}")

    md = _ManualScoreDialog(win)
    md.update_idletasks()
    md.stu_var.set("000642906 杨静雯（29班）")
    md.subj_var.set("物理")
    md._fill_dims()
    md.score_var.set(5)
    md._save()
    hist = portrait_db.manual_dimension_history("000642906", "物理",
                                                md.dim_var.get(), db_file=DB)
    expect(hist and hist[0]["score"] == 5 and hist[0]["source"] == "教师手动",
           "改分对话框端到端：选学生+科目+维度+分数 → 保存落库")
    md.destroy()

    qe = _QuestionEntryDialog(win)
    qe.update_idletasks()
    qe._insert_formula("\\frac{}{}")          # 模拟点「分数」按钮
    expect("\\frac" in qe.title_text.get("1.0", "end"),
           "常用公式按钮把 LaTeX 插进光标处")
    qe.kp = ("zsd18203", "长度和时间的测量")
    qe.title_text.delete("1.0", "end")
    qe.title_text.insert("1.0", "## 题目\n求 $v_{0}=\\frac{s}{t}$")
    qe._save()
    qs = portrait_db.list_questions(subject="物理", db_file=DB)
    expect(len(qs) == 1 and qs[0]["knowledge_code"] == "zsd18203"
           and "v_{0}" in qs[0]["title"],
           f"题目录入对话框端到端：保存落库（knowledge_code/公式文字）：{qs[0]['title'][:20]}")
    qe.destroy()

    mg = _MergeDialog(win)
    mg.update_idletasks()
    mg.destroy()

    dm = _DimensionManageDialog(win)
    dm.update_idletasks()
    dm.name_var.set("信息提取能力")
    dm.layer_var.set("通用")
    dm._add()
    expect(("信息提取能力", "通用", "") in portrait_db.dimension_tuples(db_file=DB),
           "维度维护对话框端到端：新增维度即时进清单")
    dm.destroy()

    kp_dlg = _KnowledgePicker(win, default_subject="物理")
    kp_dlg.update_idletasks()
    kp_dlg.kw_var.set("弹力")
    kids = kp_dlg.tree.get_children()
    expect(len(kids) > 0, f"知识点选择器搜索「弹力」有结果：{len(kids)} 条")
    kp_dlg.destroy()

    win.destroy()
    root.destroy()
except tk.TclError as e:                       # 无显示环境：跳过（CI 场景）
    print(f"  （本机无显示环境，Tk 冒烟跳过：{e}）")

shutil.rmtree(TMP, ignore_errors=True)
print("✅ 学情画像二期（v1.24.0）mock 试跑全部通过")
