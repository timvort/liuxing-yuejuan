# -*- coding: utf-8 -*-
"""v1.23.0 学情画像 mock 试跑（任务单第七节第 2 条）。

全链路不联网、不动用户数据：
  1. 临时 SQLite 建库（建表 + 初始维度 3+2+2 + 知识点 29 科导入 + 名单同步）；
  2. AI mock（假 chat）→ 真 grade_dimensions 解析链路（分数夹 1~5、维度名
     模糊对回清单、错因 JSON 抓取），并断言 grade_subjective 老格式不受影响；
  3. mock 维度分落库 + 近期/历史两条时间线 → query_portrait 聚合；
  4. 雷达图 / 柱状图有输出（假画布记录 create_* 调用，顶点数=维度数）；
  5. 打印 PDF（reportlab）有内容、导出 Excel（openpyxl）可读回；
  6. 自动备份线程到点备份出带时间戳的 db 文件；
  7. GUI 接线存在（MainApp._dimension_pass / 学情画像标签 / PortraitWindow）。
"""
import os
import sys
import glob
import time
import shutil
import tempfile
import datetime
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from app import portrait_db
from app.llm_client import LocalLLM
from app.gui import (MainApp, PortraitWindow, draw_radar, draw_bars,
                     build_portrait_pdf, export_portrait_excel)


def expect(cond, msg):
    if not cond:
        raise AssertionError(msg)
    print("  ✓", msg)


TMP = tempfile.mkdtemp(prefix="portrait_mock_")
DB = os.path.join(TMP, "portrait.db")

print("-- 1. 临时 SQLite 建库：建表 + 初始维度 + 知识点 29 科 + 名单同步 --")
ROSTER = {"000642906": {"姓名": "杨静雯", "班级": "29班"},
          "000642902": {"姓名": "欧亦诺", "班级": "29班"},
          "000642911": {"姓名": "测试生", "班级": "30班"}}
n_dim, n_kp, n_stu = portrait_db.init_db(
    db_file=DB, knowledge_dir=os.path.join("学情画像资料", "学科网知识点分类"),
    roster=ROSTER)
expect(n_dim == 7, f"初始维度 7 个（通用3+理科2+文科2）：实际 {n_dim}")
expect(n_kp == 29058, f"知识点 29 科共 29058 条：实际 {n_kp}")
conn = portrait_db.connect(DB)
n_subj_kp = conn.execute(
    "SELECT COUNT(DISTINCT subject) FROM knowledge_points").fetchone()[0]
sample = conn.execute(
    "SELECT name, parent_code FROM knowledge_points WHERE code='zsd18213'")\
    .fetchone()
conn.close()
expect(n_subj_kp == 29, f"知识点科目数 29：实际 {n_subj_kp}")
expect(sample and sample["name"] == "长度单位及换算" and sample["parent_code"] == "zsd18210",
       f"层级关系正确（长度单位及换算 ← zsd18210）：{dict(sample) if sample else None}")
expect(n_stu == 3, f"名单同步 3 名学生进 students 表：实际 {n_stu}")
expect(len(portrait_db.dimensions_for_subject("物理")) == 5
       and len(portrait_db.dimensions_for_subject("语文")) == 5
       and len(portrait_db.dimensions_for_subject("未分科")) == 3,
       "维度三层框架带出：理科 5 项 / 文科 5 项 / 未分科 3 项")

print("-- 2. AI mock 维度打分（真 grade_dimensions + 假 chat）--")


class FakeChatLLM(LocalLLM):
    """假传输层：记录 prompt，回固定【JSON】行。"""

    def __init__(self, payload=None):
        super().__init__({"enabled": True, "base_url": "http://mock",
                          "model": "mock", "api_key": "EMPTY"})
        self.payload = payload or (
            "总评：公式列对但中间计算有误，扣分位置明确。\n"
            '【JSON】{"scores": [{"dimension": "计算能力", "score": 2}, '
            '{"dimension": "审题能力", "score": 4}, '
            '{"dimension": "记忆能力", "score": 9}, '
            '{"dimension": "不存在的维度", "score": 1}], '
            '"confidence": 0.8, "comment": "公式列对但中间计算有误"}')
        self.user_texts = []

    def chat(self, messages, temperature=None, max_tokens=None):
        c = messages[-1]["content"]
        self.user_texts.append(c[0]["text"] if isinstance(c, list) else c)
        return self.payload


import numpy as np
img = np.full((80, 220, 3), 255, np.uint8)      # 假答题截图（numpy 分支）

fake = FakeChatLLM()
r = fake.grade_dimensions(img, "主观1 计算物体加速度", "物理", "F=ma，代入数据求 a")
expect(r["error"] is None, "正常返回无 error")
got = {s["dimension"]: s["score"] for s in r["scores"]}
expect(got.get("计算能力") == 2 and got.get("审题能力") == 4,
       f"维度分按题面错因解析：{got}")
expect(got.get("记忆能力（公式/概念能否准确复述）") == 5,
       "分数夹到 [1,5]（9→5），维度名「记忆能力」模糊对回清单全名")
expect("不存在的维度" not in got and len(r["scores"]) == 3,
       "清单外的维度条目被丢弃")
expect(abs(r["confidence"] - 0.8) < 1e-9 and "公式列对" in r["comment"],
       "confidence / comment 正常")
prompt = fake.user_texts[0]
expect("逻辑推理能力" in prompt and "阅读理解能力" not in prompt
       and "【科目】物理" in prompt,
       "物理带出「通用3+理科专属2」维度清单，不含文科专属")

fake2 = FakeChatLLM()
fake2.grade_dimensions(img, "阅读题", "语文", "")
list_section = fake2.user_texts[0].split("【维度清单】")[1].split("【打分规则】")[0]
expect("阅读理解能力" in list_section and "计算能力" not in list_section,
       "语文【维度清单】带出「通用3+文科专属2」，不含理科专属")

bad = FakeChatLLM(payload="模型没按格式回答")
r2 = bad.grade_dimensions(img, "主观1", "物理", "")
expect(r2["scores"] == [] and r2["error"], "无 JSON 时返回空 scores + error")

# grade_subjective 现有格式零影响（铁律 5）
gr = LocalLLM._parse_grade_response('{"score": 5, "comment": "老格式"}', 25)
expect(set(gr) == {"score", "comment", "error"} and gr["score"] == 5.0,
       "grade_subjective 老返回格式 {_score,comment,error_} 不变")

print("-- 3. mock 维度分落库 + 画像聚合（近期 vs 历史）--")
n_rows = portrait_db.record_ai_dimensions(
    "000642906", "物理", r, source_detail="智能阅：主观1、主观2", db_file=DB)
expect(n_rows == 3, f"AI 维度分落库 3 条（source=AI自动）：实际 {n_rows}")
conn = portrait_db.connect(DB)
src = conn.execute("SELECT DISTINCT source FROM evaluations").fetchone()[0]
expect(src == "AI自动", f"来源标记 AI自动：{src}")
old = (datetime.datetime.now() - datetime.timedelta(days=40)).strftime(
    "%Y-%m-%d %H:%M:%S")
sid = conn.execute(
    "SELECT id FROM students WHERE student_id='000642906'").fetchone()[0]
for name, sc in (("计算能力", 5), ("审题能力", 2), ("理解能力（概括/迁移）", 4)):
    did = conn.execute("SELECT id FROM dimensions WHERE name=?",
                       (name,)).fetchone()[0]
    conn.execute("INSERT INTO evaluations(student_id, subject, dimension_id, "
                 "score, source, created_at) VALUES (?,?,?,?,?,?)",
                 (sid, "物理", did, sc, "AI自动", old))
conn.commit()
conn.close()
p = portrait_db.query_portrait(scope="student", target="000642906",
                               subject="物理", recent="month", db_file=DB)
expect(len(p["dims"]) == 4 and p["n_records"] == 6,
       f"聚合 4 个维度 / 6 条记录：{len(p['dims'])} / {p['n_records']}")
expect(p["recent"]["计算能力"] == 2.0 and p["history"]["计算能力"] == 3.5,
       f"近一个月 vs 全历史：计算能力 2.0 vs 3.5（{p['recent']}）")
p_t = portrait_db.query_portrait(scope="student", target="000642906",
                                 recent="times", recent_n=5, db_file=DB)
expect(p_t["recent"]["计算能力"] == 3.5,
       "近5次口径=每维度最近5条（2 与 5 的均值 3.5）")
portrait_db.record_manual_dimension("000642902", "物理", "审题能力", 5,
                                    db_file=DB)   # 教师手动补录入口
p_c = portrait_db.query_portrait(scope="class", target="29班", db_file=DB)
expect(p_c["n_students"] == 2,
       f"班级范围聚合 29班 2 名学生（30班测试生不计入）：{p_c['n_students']}")

print("-- 4. 雷达图 / 柱状图有输出（假画布记录绘制调用）--")


class FakeCanvas:
    def __init__(self):
        self.calls = []

    def _rec(self, kind, *a, **kw):
        self.calls.append((kind, a, kw))
        return len(self.calls)

    create_polygon = lambda self, *a, **kw: FakeCanvas._rec(self, "create_polygon", *a, **kw)  # noqa: E731
    create_rectangle = lambda self, *a, **kw: FakeCanvas._rec(self, "create_rectangle", *a, **kw)  # noqa: E731
    create_line = lambda self, *a, **kw: FakeCanvas._rec(self, "create_line", *a, **kw)  # noqa: E731
    create_text = lambda self, *a, **kw: FakeCanvas._rec(self, "create_text", *a, **kw)  # noqa: E731
    create_oval = lambda self, *a, **kw: FakeCanvas._rec(self, "create_oval", *a, **kw)  # noqa: E731


fc = FakeCanvas()
nverts = draw_radar(fc, 250, 300, 170, p["dims"], p["recent"], p["history"])
kinds = [k for k, _a, _kw in fc.calls]
expect(nverts == len(p["dims"]),
       f"雷达图近期多边形顶点数=维度数（{nverts}）")
expect(kinds.count("create_polygon") >= len(p["dims"]) + 2,
       f"雷达图有网格环+双多边形输出（create_polygon×{kinds.count('create_polygon')}）")
expect(kinds.count("create_text") >= len(p["dims"]),
       "雷达图有维度标签/分数标注")
fb = FakeCanvas()
rect0, nbars = draw_bars(fb, 20, 100, 400, p["dims"], p["recent"])
expect(nbars == len(p["recent"]) == 3 and rect0,
       f"柱状图有近期数据的维度各一根彩色条（{nbars} 根，"
       f"无近期数据的维度显示「暂无数据」），首条 {tuple(round(v, 1) for v in rect0)}")
# 知识点画像数据 + 绘制
portrait_db.add_evaluation("000642906", "物理", "逻辑推理能力", 3,
                           knowledge_code="zsd18213", db_file=DB)
p_k = portrait_db.query_portrait(scope="student", target="000642906",
                                 content="knowledge", db_file=DB)
expect(p_k["kp"] and p_k["kp"][0][1] == "长度单位及换算",
       f"知识点聚合挂上分类名：{p_k['kp'][0][:3]}")
fk = FakeCanvas()
draw_bars(fk, 20, 100, 400, [nm for _c, nm, _a, _n in p_k["kp"]],
          {nm: a for _c, nm, a, _n in p_k["kp"]})
expect(any(k == "create_rectangle" for k, _a, _kw in fk.calls),
       "知识点柱状图有输出")

print("-- 5. 打印 PDF + 导出 Excel --")
pdf_out = os.path.join(TMP, "portrait.pdf")
build_portrait_pdf(pdf_out, ["学情画像 · 000642906 杨静雯",
                             "科目：物理 ｜ 近期口径：近一个月"],
                   [("dims", "整体画像（跨学科综合）", p),
                    ("kp", "知识点画像", p_k)])
expect(os.path.getsize(pdf_out) > 4000, f"PDF 已生成（{os.path.getsize(pdf_out)} 字节）")
import pypdfium2 as pdfium
_doc = pdfium.PdfDocument(pdf_out)
tp = "\n".join(pg.get_textpage().get_text_bounded() for pg in _doc)
expect("学情画像" in tp and "维度明细" in tp, "PDF 含标题与维度明细表")
expect("知识点掌握度" in tp and len(_doc) == 2, "PDF 含知识点页（共 2 页）")
from openpyxl import load_workbook
xlsx_out = os.path.join(TMP, "portrait.xlsx")
export_portrait_excel(xlsx_out, ["学情画像 · 000642906 杨静雯", "科目：物理"],
                      p, portrait_db.export_rows(scope="student",
                                                 target="000642906",
                                                 db_file=DB),
                      kp=p_k["kp"])
wb = load_workbook(xlsx_out)
expect(wb.sheetnames == ["画像汇总", "评价明细", "知识点"],
       f"Excel 三个工作表：{wb.sheetnames}")
expect(wb["评价明细"].max_row == 8, f"评价明细 1 表头 + 7 条记录：{wb['评价明细'].max_row}")

print("-- 6. 自动备份（设置 + 立即备份 + 后台线程到点备份）--")
portrait_db.set_backup_settings(True, 60, db_file=DB)
st = portrait_db.get_backup_settings(db_file=DB)
expect(st["enabled"] and st["interval_minutes"] == 60, f"备份设置可读写：{st}")
conn = portrait_db.connect(DB)
conn.execute("UPDATE backup_settings SET last_backup='2026-01-01 00:00:00'")
conn.commit()
conn.close()
stop = threading.Event()
t = threading.Thread(target=portrait_db.backup_loop,
                     kwargs={"stop_event": stop, "db_file": DB,
                             "poll_seconds": 0.3}, daemon=True)
t.start()
bak_files = []
for _ in range(40):                      # 最多等 6 秒
    time.sleep(0.15)
    bak_files = glob.glob(os.path.join(TMP, "backup", "portrait_*.db"))
    if bak_files:
        break
stop.set()
expect(bool(bak_files), f"后台线程到点自动备份出文件：{[os.path.basename(f) for f in bak_files]}")
last = portrait_db.get_backup_settings(db_file=DB)["last_backup"]
expect(bool(last) and last.startswith("20"), f"备份时间已回写：{last}")

print("-- 7. GUI 接线存在（不启 Tk，查类方法）--")
expect(hasattr(MainApp, "_dimension_pass") and hasattr(MainApp, "open_portrait")
       and hasattr(MainApp, "_build_portrait_tab") and hasattr(MainApp, "_init_portrait_db"),
       "MainApp 有学情画像标签构建/开窗/建库/AI 落库方法")
expect(hasattr(MainApp, "_sync_portrait_roster"), "名单导入后同步画像库")
expect(PortraitWindow.SCOPE_MAP and PortraitWindow.RECENT_MAP
       and PortraitWindow.CONTENT_MAP,
       "画像窗口四组下拉（范围/选择/科目/内容/近期口径）配置齐")

shutil.rmtree(TMP, ignore_errors=True)
print("✅ 学情画像 mock 试跑全部通过")
