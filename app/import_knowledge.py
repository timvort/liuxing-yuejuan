# -*- coding: utf-8 -*-
"""import_knowledge.py — 学科网知识点分类导入（v1.23.0 一期骨架，任务单第四节）

扫描「学情画像资料/学科网知识点分类/」下 29 科 `知识点分类_*.md`，按缩进
层级解析 编号/名称/父编号，整体重写入 knowledge_points 表（重复执行=覆盖
重导，幂等）。md 行样例（全角括号，两级缩进 2 空格）：

    - 力学（zsd18195）
      - 长度和时间的测量（zsd18203）

用法：
    python -m app.import_knowledge                # 导入默认 portrait.db
    python -m app.import_knowledge --db 路径      # 指定库文件
    python -m app.import_knowledge --force        # 已有数据也强制重导
"""
import os
import re
import sys
import glob
import sqlite3

_LINE_RE = re.compile(r"^(\s*)-\s*(.+?)[（(]\s*zsd(\d+)\s*[）)]\s*$")


def subject_from_filename(path):
    """知识点分类_初中物理.md → 初中物理（取不到返回文件名去扩展名）。"""
    stem = os.path.splitext(os.path.basename(path))[0]
    return stem.split("_", 1)[1].strip() if "_" in stem else stem


def parse_knowledge_md(path):
    """单科 md → [(科目, code, 名称, 父code), ...]。缩进 2 空格一级，
    顶级 parent_code=''；格式不合的行（标题/引言）自动跳过。"""
    subject = subject_from_filename(path)
    rows = []
    parent_by_depth = {}
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            m = _LINE_RE.match(line.rstrip("\n"))
            if not m:
                continue
            indent, name, num = m.group(1), m.group(2).strip(), m.group(3)
            depth = len(indent) // 2
            code = "zsd" + num
            rows.append((subject, code, name, parent_by_depth.get(depth - 1, "")))
            parent_by_depth[depth] = code
    return rows


def import_all(knowledge_dir, db_file=None, force=False):
    """整个目录一键导入/重新导入。返回 (科目数, 知识点条数)。
    表里已有数据且未 force → 跳过（返回现有计数）。"""
    from . import portrait_db
    path = db_file or portrait_db.default_db_path()
    files = sorted(glob.glob(os.path.join(knowledge_dir, "知识点分类_*.md")))
    if not files:
        return 0, 0
    conn = sqlite3.connect(path, timeout=15)
    try:
        conn.executescript(portrait_db.SCHEMA)
        n_old = conn.execute("SELECT COUNT(*) FROM knowledge_points")\
                   .fetchone()[0]
        if n_old and not force:
            n_subj = conn.execute(
                "SELECT COUNT(DISTINCT subject) FROM knowledge_points")\
                       .fetchone()[0]
            return n_subj, n_old
        conn.execute("DELETE FROM knowledge_points")
        total = 0
        for fp in files:
            rows = parse_knowledge_md(fp)
            if not rows:
                continue
            conn.executemany(
                "INSERT INTO knowledge_points(subject, code, name, parent_code) "
                "VALUES (?,?,?,?)", rows)
            total += len(rows)
        conn.commit()
        n_subj = conn.execute(
            "SELECT COUNT(DISTINCT subject) FROM knowledge_points")\
                   .fetchone()[0]
        return n_subj, total
    finally:
        conn.close()


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    db = None
    force = "--force" in argv
    if "--db" in argv:
        try:
            db = argv[argv.index("--db") + 1]
        except IndexError:
            print("用法：python -m app.import_knowledge [--db 库文件] [--force]")
            return 2
    from . import portrait_db
    kdir = portrait_db.default_knowledge_dir()
    if not os.path.isdir(kdir):
        print(f"知识点目录不存在：{kdir}")
        return 2
    target = db or portrait_db.default_db_path()
    portrait_db.init_db(db_file=target, knowledge_dir=None)   # 先确保建库
    n_subj, n_pts = import_all(kdir, db_file=target, force=force)
    print(f"知识点分类导入完成：{n_subj} 科 / {n_pts} 条 → {target}")
    return 0 if n_subj > 0 else 2


if __name__ == "__main__":
    sys.exit(main())
