# -*- coding: utf-8 -*-
r"""portrait_db.py — 学情画像 SQLite 存储（v1.23.0 一期骨架 + v1.24.0 二期补齐）

单文件数据库 portrait.db（SQLite，Python 标准库自带 sqlite3，零新依赖）：
    students         学生表（名单同步，学号唯一；v1.24.0 加 grade_name 年级）
    dimensions       评价维度（三层框架：通用/理科专属/文科专属，可增改）
    knowledge_points 知识点分类（学科网 29 科导入）
    evaluations      评价流水（每条一个维度分 1-5，带时间戳/来源）
    questions        题目库（v1.24.0：甜瓜式截图录入，knowledge_code 挂靠）
    backup_settings  自动备份设置（单条）

DB 路径：与便携数据同目录（打包便携版=exe 旁 data\portrait.db，整个文件夹
复制即备份）；开发版=项目根 portrait.db。所有函数自开短连接，后台线程与
界面线程可安全混用（写入量小，sqlite3 timeout=15 足够）。

「近期」口径（设计思路六-2）：近一个月=时间窗；近 N 次=每个维度取最近
N 条评价记录（打一轮分=每个维度各一条）。历史=范围内全部记录。
"""
import os
import re
import sys
import glob
import shutil
import sqlite3
import datetime
import threading


# ---------------- 路径 ----------------

def default_db_path():
    """portrait.db 默认位置：优先环境变量（测试用），否则与便携数据同目录。"""
    env = os.environ.get("PORTRAIT_DB")
    if env:
        return env
    from . import config as cfgmod
    base = cfgmod.data_root()
    return os.path.join(base, "portrait.db")


def default_knowledge_dir():
    """学科网知识点分类 md 目录（打包版在 exe 旁，源码版在项目根；
    都不存在→导入自动跳过）。"""
    env = os.environ.get("PORTRAIT_KNOWLEDGE_DIR")
    if env:
        return env
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cands = [os.path.join(here, "学情画像资料", "学科网知识点分类")]
    if getattr(sys, "frozen", False):
        cands.insert(0, os.path.join(os.path.dirname(sys.executable),
                                     "学情画像资料", "学科网知识点分类"))
    for c in cands:
        if os.path.isdir(c):
            return c
    return cands[-1]


# ---------------- 初始维度清单（三层框架，可增改） ----------------

INIT_DIMENSIONS = [
    # (name, layer, subject)  subject：专属维度填类别（理科/文科），通用空串
    ("审题能力", "通用", ""),
    ("理解能力（概括/迁移）", "通用", ""),
    ("记忆能力（公式/概念能否准确复述）", "通用", ""),
    ("计算能力", "理科专属", "理科"),
    ("逻辑推理能力", "理科专属", "理科"),
    ("阅读理解能力", "文科专属", "文科"),
    ("表达能力（书面/口头）", "文科专属", "文科"),
]

SCIENCE_SUBJECTS = {"数学", "物理", "化学", "生物", "科学",
                    "信息技术", "通用技术", "技术"}
LIBERAL_SUBJECTS = {"语文", "英语", "政治", "历史", "地理", "日语",
                    "道德与法治", "思想政治", "历史与社会"}

RECENT_MONTH_DAYS = 30      # 「近一个月」= 30 天窗口


def subject_category(subject):
    """科目名 → '理科'/'文科'/''（判断不了返回空，只打通用维度）。
    兼容带学段前缀的写法（初中物理/高中语文…取末两字再判一次）。"""
    s = str(subject or "").strip()
    if s in SCIENCE_SUBJECTS:
        return "理科"
    if s in LIBERAL_SUBJECTS:
        return "文科"
    tail = s[-2:] if len(s) >= 2 else s
    if tail in ("数学", "物理", "化学", "生物", "科学"):
        return "理科"
    if tail in ("语文", "英语", "政治", "历史", "地理", "日语", "法治"):
        return "文科"
    return ""


def dimensions_for_subject(subject, all_dims=None):
    """按科目带出维度清单：通用全部 + 该科专属（理科/文科判断不了只给通用）。
    all_dims 可传 DB 里的现行清单（含教师后加的），None 用内置初始清单。"""
    dims = all_dims if all_dims is not None else INIT_DIMENSIONS
    cat = subject_category(subject)
    out = []
    for name, layer, subj in dims:
        if isinstance(name, dict):        # 兼容 DB 行 {"name","layer","subject"}
            name, layer, subj = name["name"], name["layer"], name.get("subject", "")
        if layer == "通用" or (cat and layer.endswith("专属") and subj == cat):
            out.append(name)
    return out


# ---------------- 建库 / 初始化 ----------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS students (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    class_name TEXT,
    grade_name TEXT DEFAULT '',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS dimensions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    layer TEXT NOT NULL,
    subject TEXT DEFAULT '',
    is_active INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS knowledge_points (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    subject TEXT NOT NULL,
    code TEXT NOT NULL,
    name TEXT NOT NULL,
    parent_code TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS evaluations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL,
    subject TEXT NOT NULL,
    dimension_id INTEGER NOT NULL,
    score INTEGER NOT NULL CHECK(score BETWEEN 1 AND 5),
    knowledge_code TEXT DEFAULT '',
    source TEXT NOT NULL,
    source_detail TEXT DEFAULT '',
    created_at TIMESTAMP,
    FOREIGN KEY(student_id) REFERENCES students(id),
    FOREIGN KEY(dimension_id) REFERENCES dimensions(id)
);
CREATE TABLE IF NOT EXISTS questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    subject TEXT DEFAULT '',
    region TEXT DEFAULT '',
    title TEXT DEFAULT '',
    answer TEXT DEFAULT '',
    knowledge_code TEXT DEFAULT '',
    knowledge_name TEXT DEFAULT '',
    image_path TEXT DEFAULT '',
    created_at TIMESTAMP
);
CREATE TABLE IF NOT EXISTS backup_settings (
    id INTEGER PRIMARY KEY CHECK(id=1),
    enabled INTEGER DEFAULT 0,
    interval_minutes INTEGER DEFAULT 60,
    last_backup TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_eval_student ON evaluations(student_id);
CREATE INDEX IF NOT EXISTS idx_eval_dim ON evaluations(dimension_id);
CREATE INDEX IF NOT EXISTS idx_kp_subject ON knowledge_points(subject);
CREATE INDEX IF NOT EXISTS idx_eval_kp ON evaluations(knowledge_code);
CREATE INDEX IF NOT EXISTS idx_q_subject ON questions(subject);
CREATE TABLE IF NOT EXISTS objective_options (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    subject TEXT NOT NULL,
    exam_tag TEXT NOT NULL,
    question_no INTEGER NOT NULL,
    option_letter TEXT NOT NULL,
    knowledge_code TEXT DEFAULT '',
    knowledge_name TEXT NOT NULL,
    is_answer INTEGER DEFAULT 0,
    created_at TIMESTAMP,
    UNIQUE(subject, exam_tag, question_no, option_letter)
);
CREATE TABLE IF NOT EXISTS objective_answers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_no TEXT NOT NULL,
    subject TEXT NOT NULL,
    exam_tag TEXT NOT NULL,
    question_no INTEGER NOT NULL,
    chosen TEXT DEFAULT '',
    correct INTEGER NOT NULL DEFAULT 0,
    knowledge_code TEXT DEFAULT '',
    knowledge_name TEXT DEFAULT '',
    created_at TIMESTAMP,
    UNIQUE(student_no, subject, exam_tag, question_no)
);
CREATE INDEX IF NOT EXISTS idx_oa_student ON objective_answers(student_no);
CREATE INDEX IF NOT EXISTS idx_oa_kp ON objective_answers(knowledge_code);
"""


def _migrate(conn):
    """老库平滑升级（v1.24.0）：students 补 grade_name 列。列已存在则跳过。"""
    try:
        conn.execute("ALTER TABLE students ADD COLUMN grade_name TEXT DEFAULT ''")
        conn.commit()
    except sqlite3.OperationalError:
        pass                     # duplicate column：已迁移过


_SCHEMA_ENSURED = set()          # 本进程已补齐表结构的库路径（幂等加速）


def connect(db_file=None):
    """短连接。首次连到的库自动补齐表结构（v1.23.0 老库升级 v1.24.0：
    加 grade_name 列 / questions 表 / 新索引），免得绕过 init_db 的写路径
    （教师手动改分、题目录入）在老库上静默失败。"""
    path = db_file or default_db_path()
    conn = sqlite3.connect(path, timeout=15)
    conn.row_factory = sqlite3.Row
    key = os.path.abspath(path)
    if key not in _SCHEMA_ENSURED:
        try:
            conn.executescript(SCHEMA)
            _migrate(conn)
            _SCHEMA_ENSURED.add(key)
        except sqlite3.Error:
            pass                # 库文件只读等极端情况：后续调用自行报错
    return conn


def init_db(db_file=None, knowledge_dir=None, roster=None, force_knowledge=False):
    """首次调用自动建表 + 写初始维度 + 导入知识点分类 + 同步名单。
    幂等：表/维度/知识点只在为空时写入（知识点 force=True 强制重导）。
    roster: {学号: {"姓名":..,"班级":..}}（grading.Roster.rows）或
            [(学号, 姓名, 班级), ...]。返回 (维度数, 知识点数, 学生数)。"""
    path = db_file or default_db_path()
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    conn = connect(path)
    try:
        conn.executescript(SCHEMA)
        _migrate(conn)
        conn.commit()
        if conn.execute("SELECT COUNT(*) c FROM dimensions").fetchone()["c"] == 0:
            conn.executemany(
                "INSERT INTO dimensions(name, layer, subject) VALUES (?,?,?)",
                INIT_DIMENSIONS)
            conn.commit()
        n_dim = conn.execute("SELECT COUNT(*) c FROM dimensions").fetchone()["c"]
    finally:
        conn.close()
    # 知识点导入（目录不存在→跳过；一期骨架打包版可不带资料）
    kdir = knowledge_dir if knowledge_dir is not None else default_knowledge_dir()
    if os.path.isdir(kdir):
        from . import import_knowledge
        _n_subj, _n_kp = import_knowledge.import_all(
            kdir, db_file=path, force=force_knowledge)
    if roster:
        sync_roster(roster, db_file=path)
    conn = connect(path)
    try:
        n_kp = conn.execute("SELECT COUNT(*) c FROM knowledge_points")\
                   .fetchone()["c"]
        n_stu = conn.execute("SELECT COUNT(*) c FROM students").fetchone()["c"]
    finally:
        conn.close()
    return n_dim, n_kp, n_stu


def is_ready(db_file=None):
    """库已建好且维度已写入（AI 落库前的守卫）。"""
    path = db_file or default_db_path()
    if not os.path.exists(path):
        return False
    try:
        conn = connect(path)
        try:
            return conn.execute(
                "SELECT COUNT(*) c FROM dimensions").fetchone()["c"] > 0
        finally:
            conn.close()
    except sqlite3.Error:
        return False


# ---------------- 名单同步 / 学生 ----------------

def sync_roster(roster, db_file=None):
    """把现有名单同步进 students 表（学号为主键去重，姓名/班级/年级有变化
    则更新；绝不删除已有学生——评价流水按 students.id 关联，删人会孤儿化
    历史数据）。roster 支持 {学号:{"姓名","班级","年级"}} 或
    [(学号, 姓名, 班级[, 年级]), ...]（名单有「年级」列才会带年级）。
    返回同步后的学生总数。"""
    rows = []
    if isinstance(roster, dict):
        for no, info in roster.items():
            info = info or {}
            rows.append((str(no).strip(), str(info.get("姓名", "") or ""),
                         str(info.get("班级", "") or ""),
                         str(info.get("年级", "") or "")))
    else:
        for row in roster:
            no, name, cls = row[0], row[1], row[2]
            grade = row[3] if len(row) > 3 else ""
            rows.append((str(no).strip(), str(name or ""),
                         str(cls or ""), str(grade or "")))
    conn = connect(db_file)
    try:
        for no, name, cls, grade in rows:
            if not no:
                continue
            conn.execute(
                "INSERT INTO students(student_id, name, class_name, grade_name) "
                "VALUES (?,?,?,?) "
                "ON CONFLICT(student_id) DO UPDATE SET "
                "name=excluded.name, class_name=excluded.class_name, "
                "grade_name=CASE WHEN excluded.grade_name='' "
                "THEN students.grade_name ELSE excluded.grade_name END",
                (no, name, cls, grade))
        conn.commit()
        return conn.execute("SELECT COUNT(*) c FROM students").fetchone()["c"]
    finally:
        conn.close()


def upsert_student(student_no, name="", class_name="", grade_name="",
                   db_file=None):
    """按学号取学生（无则建），返回 students.id；学号为空返回 None。"""
    no = str(student_no or "").strip()
    if not no:
        return None
    conn = connect(db_file)
    try:
        conn.execute(
            "INSERT INTO students(student_id, name, class_name, grade_name) "
            "VALUES (?,?,?,?) "
            "ON CONFLICT(student_id) DO UPDATE SET name=excluded.name, "
            "grade_name=CASE WHEN excluded.grade_name='' "
            "THEN students.grade_name ELSE excluded.grade_name END",
            (no, name, class_name, grade_name))
        conn.commit()
        return conn.execute("SELECT id FROM students WHERE student_id=?",
                            (no,)).fetchone()["id"]
    finally:
        conn.close()


def list_students(db_file=None):
    """[(学号, 姓名, 班级), ...]（画像窗口「单个学生」下拉用）。"""
    conn = connect(db_file)
    try:
        return [(r["student_id"], r["name"], r["class_name"] or "")
                for r in conn.execute(
                    "SELECT student_id, name, class_name FROM students "
                    "ORDER BY class_name, student_id")]
    finally:
        conn.close()


def list_classes(db_file=None):
    """数据库里出现过的班级名列表（画像窗口「班级」下拉用）。"""
    conn = connect(db_file)
    try:
        return [r[0] for r in conn.execute(
            "SELECT DISTINCT class_name FROM students "
            "WHERE class_name IS NOT NULL AND class_name != '' "
            "ORDER BY class_name")]
    finally:
        conn.close()


def list_grades(db_file=None):
    """数据库里出现过的年级名列表（画像窗口「年级」下拉用，v1.24.0）。
    名单带「年级」列或学情文件合并带年级才会有数据。"""
    conn = connect(db_file)
    try:
        cols = [r[1] for r in conn.execute("PRAGMA table_info(students)")]
        if "grade_name" not in cols:
            return []
        return [r[0] for r in conn.execute(
            "SELECT DISTINCT grade_name FROM students "
            "WHERE grade_name IS NOT NULL AND grade_name != '' "
            "ORDER BY grade_name")]
    finally:
        conn.close()


# ---------------- 评价写入 ----------------

def add_evaluation(student_no, subject, dimension_name, score,
                   knowledge_code="", source="AI自动", source_detail="",
                   class_hint="", grade_hint="", created_at=None,
                   db_file=None):
    """写一条维度分（1-5 夹紧；学生/维度自动补建）。返回 evaluations.id。
    created_at 供学情合并按原时间落库（None=现在）。"""
    no = str(student_no or "").strip()
    if not no:
        return None
    sc = int(max(1, min(5, round(float(score)))))
    conn = connect(db_file)
    try:
        row = conn.execute("SELECT id FROM dimensions WHERE name=?",
                           (dimension_name,)).fetchone()
        if row:
            dim_id = row["id"]
        else:                       # 教师后续新加的维度不在初始清单：随写随建
            layer, subj = "通用", ""
            for n, l, s in INIT_DIMENSIONS:
                if n == dimension_name:
                    layer, subj = l, s
                    break
            dim_id = conn.execute(
                "INSERT INTO dimensions(name, layer, subject) VALUES (?,?,?)",
                (dimension_name, layer, subj)).lastrowid
        # 学生 upsert 同连接完成（避免跨连接写锁互相等待）；
        # 空名不覆盖名单同步来的姓名；年级空串不覆盖已有年级
        conn.execute(
            "INSERT INTO students(student_id, name, class_name, grade_name) "
            "VALUES (?,?,?,?) "
            "ON CONFLICT(student_id) DO UPDATE SET "
            "name=CASE WHEN excluded.name='' THEN students.name "
            "ELSE excluded.name END, "
            "grade_name=CASE WHEN excluded.grade_name='' "
            "THEN students.grade_name ELSE excluded.grade_name END",
            (no, "", class_hint, grade_hint))
        sid = conn.execute("SELECT id FROM students WHERE student_id=?",
                           (no,)).fetchone()["id"]
        cur = conn.execute(
            "INSERT INTO evaluations(student_id, subject, dimension_id, score, "
            "knowledge_code, source, source_detail, created_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (sid, str(subject or ""), dim_id, sc, str(knowledge_code or ""),
             str(source or ""), str(source_detail or ""),
             created_at or _now_str()))
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def record_ai_dimensions(student_no, subject, dim_result, source_detail="",
                         class_hint="", knowledge_code="", db_file=None):
    """AI 打维度分结果落库：dim_result 为 grade_dimensions 的返回
    {"scores":[{"dimension":..,"score":..},...], ...}。knowledge_code 非空时
    维度分挂到该知识点名下（v1.24.0 题目挂靠）。返回写入条数；
    学生识别不了或结果异常返回 0（绝不抛出，阅卷链路不为此中断）。"""
    try:
        scores = (dim_result or {}).get("scores") or []
        if not str(student_no or "").strip() or not scores:
            return 0
        n = 0
        for it in scores:
            if not isinstance(it, dict) or "dimension" not in it:
                continue
            if add_evaluation(student_no, subject, str(it["dimension"]),
                              it.get("score", 3), source="AI自动",
                              knowledge_code=knowledge_code,
                              source_detail=source_detail,
                              class_hint=class_hint, db_file=db_file) is not None:
                n += 1
        return n
    except Exception:
        return 0


def record_manual_dimension(student_no, subject, dimension_name, score,
                            source_detail="教师手动", db_file=None):
    """教师手动改分/补录入口（v1.24.0 画像窗口「手动改分」对话框接线）。
    改分=同一学生同一维度再写一条新流水（画像按时间聚合，新记录即时生效）；
    补录=没评过的维度直接写第一条。"""
    return add_evaluation(student_no, subject, dimension_name, score,
                          source="教师手动", source_detail=source_detail,
                          db_file=db_file)


def manual_dimension_history(student_no, subject, dimension_name,
                             limit=5, db_file=None):
    """某学生某科某维度的最近几条记录（改分对话框给老师看当前分数用）。"""
    conn = connect(db_file)
    try:
        return [dict(r) for r in conn.execute(
            "SELECT e.score, e.source, e.created_at FROM evaluations e "
            "JOIN students s ON s.id=e.student_id "
            "JOIN dimensions d ON d.id=e.dimension_id "
            "WHERE s.student_id=? AND e.subject=? AND d.name=? "
            "ORDER BY e.id DESC LIMIT ?",
            (str(student_no or "").strip(), str(subject or ""),
             str(dimension_name or ""), int(limit)))]
    finally:
        conn.close()


# ---------------- 画像查询 ----------------

def _now_str():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def query_portrait(scope="student", target="", subject="", recent="month",
                   recent_n=5, content="overall", knowledge_code="",
                   db_file=None):
    """按范围聚合维度均分（雷达图/柱状图数据源）。
    scope: student/class/grade/school（v1.24.0 起 grade 真按 grade_name 过滤）
    target: 学号 或 班级名 或 年级名（school 忽略）
    subject: ''=全部科目
    recent: 'month'（近一个月）或 'times'（每维度最近 recent_n 条）
    content: overall/subject/knowledge/all（knowledge 额外返回知识点聚合）
    knowledge_code: 非空=只统计挂靠到该知识点（含子孙节点）的记录（v1.24.0）
    返回 {"dims": [...], "recent": {维度: 均分}, "history": {...},
          "kp": [(code, name, 均分, 条数)], "n_students": n, "n_records": n}"""
    conn = connect(db_file)
    try:
        dims = [{"id": r["id"], "name": r["name"], "layer": r["layer"],
                 "subject": r["subject"] or ""}
                for r in conn.execute(
                    "SELECT * FROM dimensions WHERE is_active=1 ORDER BY id")]
        dim_by_id = {d["id"]: d["name"] for d in dims}
        sql = ("SELECT e.id, e.subject, e.dimension_id, e.score, "
               "e.knowledge_code, e.created_at, s.student_id, s.name "
               "FROM evaluations e JOIN students s ON s.id = e.student_id")
        conds, args = [], []
        t = str(target).strip()
        if scope == "student" and t:
            conds.append("s.student_id = ?")
            args.append(t)
        elif scope == "class" and t and t != "全部":
            conds.append("s.class_name = ?")
            args.append(t)
        elif scope == "grade" and t and t != "全部":
            conds.append("s.grade_name = ?")
            args.append(t)
        if subject:
            conds.append("e.subject = ?")
            args.append(str(subject))
        if str(knowledge_code or "").strip():
            codes = kp_descendants([str(knowledge_code).strip()],
                                   db_file=db_file)
            if not codes:
                codes = [str(knowledge_code).strip()]
            conds.append("e.knowledge_code IN (%s)"
                         % ",".join("?" * len(codes)))
            args.extend(codes)
        if conds:
            sql += " WHERE " + " AND ".join(conds)
        sql += " ORDER BY e.id"
        rows = [dict(r) for r in conn.execute(sql, args)]
    finally:
        conn.close()

    # 近期集合：month=时间窗；times=每个维度取最近 N 条
    if recent == "times":
        try:
            n = max(1, int(recent_n))
        except (TypeError, ValueError):
            n = 5
        seen = {}
        recent_ids = set()
        for r in reversed(rows):                 # id 升序→倒着数最近 N 条
            d = r["dimension_id"]
            seen[d] = seen.get(d, 0) + 1
            if seen[d] <= n:
                recent_ids.add(r["id"])
        is_recent = lambda r: r["id"] in recent_ids
    else:
        cutoff = (datetime.datetime.now()
                  - datetime.timedelta(days=RECENT_MONTH_DAYS)).strftime(
                      "%Y-%m-%d %H:%M:%S")
        is_recent = lambda r: (r["created_at"] or "") >= cutoff

    def _avg(rs):
        return round(sum(x["score"] for x in rs) / len(rs), 2) if rs else None

    from collections import defaultdict
    rec, hist = defaultdict(list), defaultdict(list)
    for r in rows:
        hist[dim_by_id.get(r["dimension_id"], f"#{r['dimension_id']}")].append(r)
        if is_recent(r):
            rec[dim_by_id.get(r["dimension_id"],
                              f"#{r['dimension_id']}")].append(r)
    # 维度顺序：按维度表（通用+专属原顺序），只保留有数据的
    order = [d["name"] for d in dims]
    order += [n for n in hist if n not in order]
    dims_out = [n for n in order if n in hist]
    recent_avg = {n: _avg(rec[n]) for n in dims_out if rec[n]}
    history_avg = {n: _avg(hist[n]) for n in dims_out}

    # 知识点聚合（有 knowledge_code 的记录才算）
    kp_rows = [r for r in rows if (r["knowledge_code"] or "").strip()]
    kp = []
    if kp_rows:
        names = kp_names({r["knowledge_code"] for r in kp_rows},
                         db_file=db_file)
        kgrp = defaultdict(list)
        for r in kp_rows:
            kgrp[r["knowledge_code"]].append(r)
        kp = [(code, names.get(code, ""), _avg(rs), len(rs))
              for code, rs in sorted(kgrp.items(),
                                     key=lambda kv: -sum(x["score"]
                                                         for x in kv[1]))]
        kp = [(c, n, a, k) for c, n, a, k in kp if n]     # 挂不上名的丢弃
    return {"dims": dims_out, "recent": recent_avg, "history": history_avg,
            "kp": kp, "n_students": len({r["student_id"] for r in rows}),
            "n_records": len(rows)}


def kp_names(codes, db_file=None):
    """知识点编号 → 名称映射（编号不在库里→不在返回里）。"""
    conn = connect(db_file)
    try:
        out = {}
        for c in codes:
            row = conn.execute("SELECT name FROM knowledge_points WHERE code=?",
                               (c,)).fetchone()
            if row:
                out[c] = row["name"]
        return out
    finally:
        conn.close()


def kp_descendants(codes, db_file=None):
    """知识点编号 → 自己+全部子孙编号（选「力学」时把它下面的弹力/摩擦力
    等全部带上，v1.24.0 知识点画像用）。按 parent_code 逐层往下搜。"""
    conn = connect(db_file)
    try:
        seen = {str(c) for c in codes}
        frontier = list(seen)
        while frontier:
            qm = ",".join("?" * len(frontier))
            children = [r[0] for r in conn.execute(
                f"SELECT code FROM knowledge_points WHERE parent_code IN ({qm})",
                frontier)]
            frontier = [c for c in children if c not in seen]
            seen.update(frontier)
        return sorted(seen)
    finally:
        conn.close()


def search_knowledge_points(keyword="", subject="", limit=200, db_file=None):
    """知识点搜索（录入题目/知识点画像选择用）：按名称或编号模糊匹配，
    返回 [(科目, 编号, 名称)]，最多 limit 条。"""
    kw = str(keyword or "").strip()
    conn = connect(db_file)
    try:
        sql = ("SELECT subject, code, name FROM knowledge_points")
        conds, args = [], []
        if kw:
            conds.append("(name LIKE ? OR code LIKE ?)")
            args.extend([f"%{kw}%", f"{kw}%"])
        if subject:
            conds.append("subject = ?")
            args.append(str(subject))
        if conds:
            sql += " WHERE " + " AND ".join(conds)
        sql += " ORDER BY subject, id LIMIT ?"
        args.append(int(limit))
        return [(r[0], r[1], r[2]) for r in conn.execute(sql, args)]
    finally:
        conn.close()


def knowledge_subjects(db_file=None):
    """知识点库里出现过的科目（选择器的科目筛选用）。"""
    conn = connect(db_file)
    try:
        return [r[0] for r in conn.execute(
            "SELECT DISTINCT subject FROM knowledge_points ORDER BY subject")]
    finally:
        conn.close()


def knowledge_codes_used(db_file=None):
    """评价记录里已挂靠的知识点编号（知识点画像下拉优先展示有数据的）。"""
    conn = connect(db_file)
    try:
        return [(r[0], r[1] or 0) for r in conn.execute(
            "SELECT knowledge_code, COUNT(*) FROM evaluations "
            "WHERE knowledge_code != '' "
            "GROUP BY knowledge_code ORDER BY COUNT(*) DESC")]
    finally:
        conn.close()


def evaluation_subjects(db_file=None):
    """评价记录里出现过的科目（画像窗口「科目」下拉）。"""
    conn = connect(db_file)
    try:
        return [r[0] for r in conn.execute(
            "SELECT DISTINCT subject FROM evaluations "
            "WHERE subject != '' ORDER BY subject")]
    finally:
        conn.close()


def export_rows(scope="student", target="", subject="", db_file=None):
    """评价明细导出（Excel 用）：[{时间,学号,姓名,班级,年级,科目,维度,分,
    知识点,来源,备注}]。与「合并学情文件」的导入列名一一对应（导出→拷走→
    别的机器导入即可合并）。"""
    conn = connect(db_file)
    try:
        sql = ("SELECT e.created_at, s.student_id, s.name, s.class_name, "
               "s.grade_name, e.subject, d.name AS dim, e.score, "
               "e.knowledge_code, e.source, e.source_detail "
               "FROM evaluations e JOIN students s ON s.id=e.student_id "
               "JOIN dimensions d ON d.id=e.dimension_id")
        conds, args = [], []
        t = str(target).strip()
        if scope == "student" and t:
            conds.append("s.student_id = ?")
            args.append(t)
        elif scope == "class" and t and t != "全部":
            conds.append("s.class_name = ?")
            args.append(t)
        elif scope == "grade" and t and t != "全部":
            conds.append("s.grade_name = ?")
            args.append(t)
        if subject:
            conds.append("e.subject = ?")
            args.append(str(subject))
        if conds:
            sql += " WHERE " + " AND ".join(conds)
        sql += " ORDER BY e.id DESC"
        return [dict(r) for r in conn.execute(sql, args)]
    finally:
        conn.close()


# ---------------- 维度清单维护（v1.24.0） ----------------

VALID_LAYERS = ("通用", "理科专属", "文科专属")
_LAYER_SUBJECT = {"通用": "", "理科专属": "理科", "文科专属": "文科"}


def list_dimensions(db_file=None, active_only=False):
    """维度清单（维护界面用）：[{id,name,layer,subject,is_active,n_evals}]。"""
    conn = connect(db_file)
    try:
        sql = ("SELECT d.*, (SELECT COUNT(*) FROM evaluations e "
               "WHERE e.dimension_id=d.id) AS n_evals FROM dimensions d")
        if active_only:
            sql += " WHERE d.is_active=1"
        sql += " ORDER BY d.id"
        return [{"id": r["id"], "name": r["name"], "layer": r["layer"],
                 "subject": r["subject"] or "", "is_active": bool(r["is_active"]),
                 "n_evals": r["n_evals"]}
                for r in conn.execute(sql)]
    finally:
        conn.close()


def dimension_tuples(db_file=None):
    """现行生效维度 → [(名称, 层级, 适用), ...]（喂给 dimensions_for_subject
    的 all_dims 参数，AI 打分清单/手动改分下拉随之自动生效）。"""
    return [(d["name"], d["layer"], d["subject"])
            for d in list_dimensions(db_file, active_only=True)]


def add_dimension(name, layer="通用", db_file=None):
    """新增维度（重名拦截）。layer ∈ 通用/理科专属/文科专属。返回 id。"""
    nm = str(name or "").strip()
    if not nm:
        raise ValueError("维度名不能为空")
    if layer not in VALID_LAYERS:
        raise ValueError(f"层级必须是 {'/'.join(VALID_LAYERS)}")
    conn = connect(db_file)
    try:
        if conn.execute("SELECT 1 FROM dimensions WHERE name=?",
                        (nm,)).fetchone():
            raise ValueError(f"维度「{nm}」已存在")
        cur = conn.execute(
            "INSERT INTO dimensions(name, layer, subject) VALUES (?,?,?)",
            (nm, layer, _LAYER_SUBJECT[layer]))
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def rename_dimension(dim_id, new_name, db_file=None):
    """改维度名（历史流水按 id 关联，改名后旧记录自动跟着新名出数）。"""
    nm = str(new_name or "").strip()
    if not nm:
        raise ValueError("维度名不能为空")
    conn = connect(db_file)
    try:
        dup = conn.execute(
            "SELECT id FROM dimensions WHERE name=? AND id != ?", (nm, dim_id)
        ).fetchone()
        if dup:
            raise ValueError(f"维度「{nm}」已存在")
        conn.execute("UPDATE dimensions SET name=? WHERE id=?", (nm, dim_id))
        conn.commit()
    finally:
        conn.close()


def set_dimension_layer(dim_id, layer, db_file=None):
    """改层级归属（通用/理科专属/文科专属；适用科目随层级自动带出）。"""
    if layer not in VALID_LAYERS:
        raise ValueError(f"层级必须是 {'/'.join(VALID_LAYERS)}")
    conn = connect(db_file)
    try:
        conn.execute("UPDATE dimensions SET layer=?, subject=? WHERE id=?",
                     (layer, _LAYER_SUBJECT[layer], dim_id))
        conn.commit()
    finally:
        conn.close()


def delete_dimension(dim_id, db_file=None):
    """删除维度：有历史评价→软删（is_active=0，清单里不再出现、历史数据
    保留可查）；无历史评价→真删。返回 'soft'/'hard'。"""
    conn = connect(db_file)
    try:
        n = conn.execute("SELECT COUNT(*) c FROM evaluations WHERE dimension_id=?",
                         (dim_id,)).fetchone()["c"]
        if n:
            conn.execute("UPDATE dimensions SET is_active=0 WHERE id=?", (dim_id,))
            conn.commit()
            return "soft"
        conn.execute("DELETE FROM dimensions WHERE id=?", (dim_id,))
        conn.commit()
        return "hard"
    finally:
        conn.close()


# ---------------- 题目库（v1.24.0 甜瓜式截图录入） ----------------

def add_question(subject, region="", title="", answer="", knowledge_code="",
                 knowledge_name="", image_path="", db_file=None):
    """录入一道题（题目+答案解析 Markdown/LaTeX，截图路径，挂靠知识点）。
    返回 questions.id。"""
    conn = connect(db_file)
    try:
        cur = conn.execute(
            "INSERT INTO questions(subject, region, title, answer, "
            "knowledge_code, knowledge_name, image_path, created_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (str(subject or ""), str(region or ""), str(title or ""),
             str(answer or ""), str(knowledge_code or ""),
             str(knowledge_name or ""), str(image_path or ""), _now_str()))
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def list_questions(subject="", db_file=None):
    """题目清单（最新在前）。subject 空=全部科目。"""
    conn = connect(db_file)
    try:
        sql = "SELECT * FROM questions"
        args = []
        if subject:
            sql += " WHERE subject=?"
            args.append(str(subject))
        sql += " ORDER BY id DESC"
        return [dict(r) for r in conn.execute(sql, args)]
    finally:
        conn.close()


def latest_questions(subject, days=30, db_file=None):
    """当前科目最近 days 天内录入的题目，同一答题区只取最新一条（AI 打分
    挂靠知识点用；过期题目不再挂靠，防止上月旧题污染本次画像）。"""
    cutoff = (datetime.datetime.now()
              - datetime.timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    conn = connect(db_file)
    try:
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM questions WHERE subject=? AND created_at>=? "
            "ORDER BY id", (str(subject or ""), cutoff))]
    finally:
        conn.close()
    best = {}
    for r in rows:
        best[r["region"] or ""] = r          # id 升序扫过去=同区留最新
    return [r for r in best.values() if (r["knowledge_code"] or "").strip()]


def delete_question(qid, db_file=None):
    conn = connect(db_file)
    try:
        conn.execute("DELETE FROM questions WHERE id=?", (qid,))
        conn.commit()
    finally:
        conn.close()


# ---------------- 学情文件合并（v1.24.0） ----------------
#
# 支持外部 Excel/CSV（列名与本软件「导出Excel」的评价明细一致，见
# export_rows）：时间/学号/姓名/班级/年级/科目/维度/分/知识点编号/来源/备注。
# 合并按「学生+科目+维度+日期+分数」判重：完全相同视为同一条已存在→跳过
# （重复导入同一文件不会翻倍）；日期/分数不同的新记录正常写入（评价是带
# 时间戳的流水，同一学生同一维度允许多条）。

MERGE_ALIASES = {
    "时间": "created_at", "日期": "created_at", "created_at": "created_at",
    "学号": "student_id", "考号": "student_id", "student_id": "student_id",
    "姓名": "name", "name": "name",
    "班级": "class_name", "class_name": "class_name",
    "年级": "grade_name", "grade_name": "grade_name",
    "科目": "subject", "学科": "subject", "subject": "subject",
    "维度": "dim", "dimension": "dim", "评价维度": "dim",
    "分": "score", "分数": "score", "得分": "score", "分（1-5）": "score",
    "score": "score",
    "知识点编号": "knowledge_code", "knowledge_code": "knowledge_code",
    "来源": "source", "source": "source",
    "备注": "source_detail", "source_detail": "source_detail", "说明": "source_detail",
}


def _parse_eval_table(rows_iter):
    """通用表解析：找表头行（含「学号/考号」和「维度」），按别名映射列名。
    rows_iter 产出字符串列表行。返回 [{规范列: 值}, ...]；找不到表头抛错。"""
    rows = list(rows_iter)
    hdr_idx, mapping = None, None
    for i, row in enumerate(rows[:8]):
        cells = [str(c).strip() if c is not None else "" for c in row]
        m = {}
        for ci, c in enumerate(cells):
            key = MERGE_ALIASES.get(c)
            if key and key not in m:
                m[key] = ci
        if "student_id" in m and "dim" in m:
            hdr_idx, mapping = i, m
            break
    if hdr_idx is None:
        raise ValueError("找不到表头：需要同时有「学号/考号」和「维度」列"
                         "（本软件导出的 Excel 直接可用）")
    out = []
    for row in rows[hdr_idx + 1:]:
        cells = [str(c).strip() if c is not None else "" for c in row]
        rec = {k: (cells[ci] if ci < len(cells) else "")
               for k, ci in mapping.items()}
        out.append(rec)
    return out


def parse_evaluations_file(path):
    """读外部学情文件（xlsx/csv）→ 记录列表。返回 (有效记录, 跳过的坏行数)。
    坏行=学号/维度空或分数不是 1~5 数字。"""
    ext = os.path.splitext(path)[1].lower()
    if ext in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook
        wb = load_workbook(path, read_only=True, data_only=True)
        ws = wb["评价明细"] if "评价明细" in wb.sheetnames else wb.active
        raw = [list(r) for r in ws.iter_rows(values_only=True)]
        wb.close()
    elif ext == ".csv":
        with open(path, "rb") as f:
            raw_b = f.read()
        text = None
        for enc in ("utf-8-sig", "gbk"):
            try:
                text = raw_b.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            raise ValueError("CSV 编码无法识别（请用 UTF-8 或 GBK 另存）")
        import csv as _csv
        first = text.splitlines()[0] if text.splitlines() else ""
        delim = "\t" if "\t" in first else ","
        raw = list(_csv.reader(text.splitlines(), delimiter=delim))
    else:
        raise ValueError("只支持 .xlsx / .csv 学情文件")
    recs = _parse_eval_table(raw)
    good, bad = [], 0
    for r in recs:
        no = str(r.get("student_id", "") or "").strip()
        dim = str(r.get("dim", "") or "").strip()
        try:
            sc = int(round(float(r.get("score", ""))))
        except (TypeError, ValueError):
            sc = 0
        if not no or not dim or not 1 <= sc <= 5:
            bad += 1
            continue
        r["student_id"], r["dim"], r["score"] = no, dim, sc
        good.append(r)
    return good, bad


def _norm_time(val):
    """合并文件里的时间串 → ('%Y-%m-%d %H:%M:%S', 日期'YYYY-MM-DD')。
    解析不了的用现在时间（判重按今天算）。"""
    s = str(val or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d",
                "%Y/%m/%d %H:%M:%S", "%Y/%m/%d"):
        try:
            dt = datetime.datetime.strptime(s, fmt)
            return dt.strftime("%Y-%m-%d %H:%M:%S"), dt.strftime("%Y-%m-%d")
        except ValueError:
            continue
    now = _now_str()
    return now, now[:10]


def merge_evaluations(records, db_file=None):
    """把外部学情记录合并进本库。逐条判重（学生+科目+维度+日期+分数完全
    相同→跳过），学生不存在自动补建（带班级/年级信息）。
    返回 {"imported": n, "skipped": m, "students": 新增学生数}。"""
    imported = skipped = new_students = 0
    conn = connect(db_file)
    try:
        conn.executescript(SCHEMA)
        _migrate(conn)
        conn.commit()
        existing = set()
        for r in conn.execute(
                "SELECT s.student_id, e.subject, d.name, "
                "substr(e.created_at,1,10), e.score FROM evaluations e "
                "JOIN students s ON s.id=e.student_id "
                "JOIN dimensions d ON d.id=e.dimension_id"):
            existing.add((r[0], r[1], r[2], r[3], r[4]))
        have_students = {r[0] for r in conn.execute("SELECT student_id FROM students")}
    finally:
        conn.close()
    for r in records:
        no = str(r.get("student_id", "") or "").strip()
        if no and no not in have_students:
            have_students.add(no)
            new_students += 1
        created, day = _norm_time(r.get("created_at"))
        key = (no, str(r.get("subject", "") or ""), str(r.get("dim") or ""),
               day, int(r["score"]))
        if key in existing:
            skipped += 1
            continue
        rid = add_evaluation(
            no, str(r.get("subject", "") or ""), str(r.get("dim") or ""),
            r["score"], knowledge_code=str(r.get("knowledge_code", "") or ""),
            source=str(r.get("source", "") or "") or "导入合并",
            source_detail=str(r.get("source_detail", "") or ""),
            class_hint=str(r.get("class_name", "") or ""),
            grade_hint=str(r.get("grade_name", "") or ""),
            created_at=created, db_file=db_file)
        if rid is not None:
            existing.add(key)
            imported += 1
        else:
            skipped += 1
    return {"imported": imported, "skipped": skipped, "students": new_students}


# ---------------- 自动备份 ----------------

def get_backup_settings(db_file=None):
    conn = connect(db_file)
    try:
        conn.executescript(
            "CREATE TABLE IF NOT EXISTS backup_settings ("
            "id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER DEFAULT 0, "
            "interval_minutes INTEGER DEFAULT 60, last_backup TIMESTAMP)")
        r = conn.execute("SELECT * FROM backup_settings WHERE id=1").fetchone()
        if not r:
            conn.execute("INSERT INTO backup_settings(id) VALUES (1)")
            conn.commit()
            r = conn.execute("SELECT * FROM backup_settings WHERE id=1").fetchone()
        return {"enabled": bool(r["enabled"]),
                "interval_minutes": int(r["interval_minutes"] or 60),
                "last_backup": r["last_backup"] or ""}
    finally:
        conn.close()


def set_backup_settings(enabled, interval_minutes, db_file=None):
    iv = max(1, int(interval_minutes))
    conn = connect(db_file)
    try:
        conn.executescript(
            "CREATE TABLE IF NOT EXISTS backup_settings ("
            "id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER DEFAULT 0, "
            "interval_minutes INTEGER DEFAULT 60, last_backup TIMESTAMP)")
        conn.execute(
            "INSERT INTO backup_settings(id, enabled, interval_minutes) "
            "VALUES (1, ?, ?) ON CONFLICT(id) DO UPDATE SET "
            "enabled=excluded.enabled, interval_minutes=excluded.interval_minutes",
            (1 if enabled else 0, iv))
        conn.commit()
    finally:
        conn.close()


def do_backup(db_file=None):
    """立即备份：sqlite 在线快照 → backup/portrait_YYYYMMDD_HHMMSS.db。
    返回备份文件路径（失败/无库返回 None）。"""
    path = db_file or default_db_path()
    if not os.path.exists(path):
        return None
    bdir = os.path.join(os.path.dirname(os.path.abspath(path)), "backup")
    os.makedirs(bdir, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    out = os.path.join(bdir, f"portrait_{stamp}.db")
    tmp = out + ".tmp"
    src = sqlite3.connect(path, timeout=15)
    try:
        dst = sqlite3.connect(tmp)
        try:
            src.backup(dst)          # 在线快照，写入中也能备出一致文件
        finally:
            dst.close()
        os.replace(tmp, out)
        conn = connect(path)
        try:
            conn.execute("UPDATE backup_settings SET last_backup=? WHERE id=1",
                         (_now_str(),))
            conn.commit()
        finally:
            conn.close()
        return out
    except Exception:
        for p in (tmp, out):
            try:
                if os.path.exists(p) and p != path:
                    os.remove(p)
            except OSError:
                pass
        return None
    finally:
        src.close()


def backup_loop(stop_event, db_file=None, poll_seconds=30):
    """后台备份线程：每 poll 秒看一眼设置，到点自动备份（GUI 起 daemon 线程）。"""
    while not stop_event.is_set():
        try:
            st = get_backup_settings(db_file)
            if st["enabled"]:
                last = st["last_backup"] or ""
                due = True
                if last:
                    try:
                        lt = datetime.datetime.strptime(
                            last, "%Y-%m-%d %H:%M:%S")
                        due = (datetime.datetime.now() - lt
                               ).total_seconds() >= st["interval_minutes"] * 60
                    except ValueError:
                        due = True
                if due:
                    do_backup(db_file)
        except Exception:
            pass                      # 备份线程任何异常都不许带崩软件
        stop_event.wait(poll_seconds)


# ---------------- 客观题知识点映射与作答入库（v1.29.0） ----------------

def kp_name_list(subject="", db_file=None):
    """学科知识点名清单（LLM 选项映射的候选约束；供提示词注入）。
    subject 匹配链（v1.30.0 修正）：全名（高中物理）→ 末两字（物理 →
    高中物理/初中物理两段一起给，DISTINCT 天然去重）→ 都空才回退全部。
    旧实现按「理科/文科」类别 LIKE 匹配（库里没有叫『理科』的 subject）
    永远落空 → 26188 条全学科清单整包塞进提示词，映射实际不可用。"""
    s = str(subject or "").strip()
    if s == "未分科":
        s = ""
    pats = []
    if s:
        pats.append(s)
        if len(s) >= 2:
            pats.append("%" + s[-2:] + "%")
    conn = connect(db_file)
    try:
        for pat in pats:
            rows = conn.execute(
                "SELECT DISTINCT name FROM knowledge_points "
                "WHERE subject LIKE ? ORDER BY name", (pat,)
            ).fetchall()
            if rows:
                return [r["name"] for r in rows]
        rows = conn.execute(
            "SELECT DISTINCT name FROM knowledge_points ORDER BY name"
        ).fetchall()
        return [r["name"] for r in rows]
    finally:
        conn.close()


def kp_code_by_name(name, db_file=None):
    """知识点名 → 编码（映射保存时回填 code；查不到返回空串）。"""
    conn = connect(db_file)
    try:
        r = conn.execute("SELECT code FROM knowledge_points WHERE name=? "
                         "LIMIT 1", (str(name or ""),)).fetchone()
        return (r["code"] if r else "") or ""
    finally:
        conn.close()


def set_option_kp(subject, exam_tag, rows, db_file=None):
    """整卷替换式写入选项→知识点映射（同 subject+exam_tag 旧映射先删）。
    rows: [(question_no, letter, code, name, is_answer)]。"""
    conn = connect(db_file)
    try:
        conn.execute("DELETE FROM objective_options WHERE subject=? AND exam_tag=?",
                     (str(subject or ""), str(exam_tag or "")))
        conn.executemany(
            "INSERT INTO objective_options(subject, exam_tag, question_no, "
            "option_letter, knowledge_code, knowledge_name, is_answer, created_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            [(str(subject or ""), str(exam_tag or ""), int(q), str(letter),
              str(code or ""), str(name or ""), int(bool(is_ans)), _now_str())
             for q, letter, code, name, is_ans in rows])
        conn.commit()
        return len(rows)
    finally:
        conn.close()


def get_option_kp(subject, exam_tag, db_file=None):
    """→ {question_no: {letter: (code, name, is_answer)}}；无映射返回 {}。"""
    conn = connect(db_file)
    try:
        out = {}
        for r in conn.execute(
                "SELECT question_no, option_letter, knowledge_code, "
                "knowledge_name, is_answer FROM objective_options "
                "WHERE subject=? AND exam_tag=? ORDER BY question_no, option_letter",
                (str(subject or ""), str(exam_tag or ""))):
            out.setdefault(int(r["question_no"]), {})[r["option_letter"]] = (
                r["knowledge_code"] or "", r["knowledge_name"],
                int(r["is_answer"] or 0))
        return out
    finally:
        conn.close()


def record_objective_answers(subject, exam_tag, rows, db_file=None):
    """学生客观题作答入库（过卡后纯查表写入，零 token）。
    rows: [(student_no, question_no, chosen, correct, code, name)]。
    UNIQUE(student_no, subject, exam_tag, question_no) + REPLACE → 重算幂等。
    返回写入条数。"""
    conn = connect(db_file)
    try:
        conn.executemany(
            "INSERT OR REPLACE INTO objective_answers(student_no, subject, "
            "exam_tag, question_no, chosen, correct, knowledge_code, "
            "knowledge_name, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            [(str(no), str(subject or ""), str(exam_tag or ""), int(q),
              str(chosen or ""), int(bool(correct)), str(code or ""),
              str(name or ""), _now_str())
             for no, q, chosen, correct, code, name in rows])
        conn.commit()
        return len(rows)
    finally:
        conn.close()


def kp_mastery_stats(subject="", limit=300, db_file=None):
    """客观题知识点掌握统计（画像「知识点掌握」视图数据源）：
    [(知识点名, code, 作答次数, 错误次数, 错误率%)]，错误率降序。"""
    conn = connect(db_file)
    try:
        rows = conn.execute(
            "SELECT knowledge_name, knowledge_code, COUNT(*) c, "
            "SUM(CASE WHEN correct=0 THEN 1 ELSE 0 END) wrong "
            "FROM objective_answers WHERE knowledge_name != '' "
            + ("AND subject=? " if subject else "")
            + "GROUP BY knowledge_name, knowledge_code "
            "ORDER BY wrong * 1.0 / COUNT(*) DESC, c DESC LIMIT ?",
            ((subject,) if subject else ()) + (int(limit),)).fetchall()
        out = []
        for r in rows:
            c = int(r["c"] or 0)
            wrong = int(r["wrong"] or 0)
            out.append((r["knowledge_name"], r["knowledge_code"] or "",
                        c, wrong, round(wrong * 100.0 / c, 1) if c else 0.0))
        return out
    finally:
        conn.close()


def student_kp_weak(student_no, subject="", limit=50, db_file=None):
    """单个学生的薄弱知识点（错过的，按错误次数降序）：
    [(知识点名, code, 错误次数, 最近选择)]。"""
    conn = connect(db_file)
    try:
        sql = ("SELECT knowledge_name, knowledge_code, COUNT(*) c, "
               "MAX(chosen) last_chosen FROM objective_answers "
               "WHERE student_no=? AND correct=0 AND knowledge_name != '' "
               + ("AND subject=? " if subject else "")
               + "GROUP BY knowledge_name, knowledge_code "
               "ORDER BY c DESC LIMIT ?")
        rows = conn.execute(
            sql, ((str(student_no),) + ((subject,) if subject else ())
                  + (int(limit),))).fetchall()
        return [(r["knowledge_name"], r["knowledge_code"] or "",
                 int(r["c"]), r["last_chosen"] or "") for r in rows]
    finally:
        conn.close()
