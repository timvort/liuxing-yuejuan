# -*- coding: utf-8 -*-
"""
grading.py — 成绩计算：客观题对答案、主观题分数汇总、总分、班级统计

数据流：扫描 -> OMR 识别（omr.recognize_card）-> 这里算分 -> report 出成绩单
"""
import os
import csv
import json
import datetime
import numpy as np


class Roster:
    """名单：考号 -> {姓名, 班级}。支持 CSV / xlsx。"""

    def __init__(self):
        self.rows = {}          # 考号(str) -> dict

    def load(self, path):
        ext = os.path.splitext(path)[1].lower()
        if ext in (".xlsx", ".xlsm", ".xls"):
            self._load_xlsx(path)
        else:
            self._load_csv(path)

    def _load_csv(self, path):
        # Excel 中文版「另存为 CSV(逗号分隔)」默认是 GBK/ANSI 编码，而名单模板
        # 是 UTF-8：先按 utf-8-sig 解，解不开再回退 GBK，两种来源都能导入。
        with open(path, "rb") as f:
            raw = f.read()
        rows = None
        for enc in ("utf-8-sig", "gbk"):
            try:
                text = raw.decode(enc)
                # 从 Excel 粘贴出来的名单是 Tab 分隔，另存的 CSV 是逗号分隔：
                # 按表头行自动判断分隔符。
                first_line = text.splitlines()[0] if text.splitlines() else ""
                delim = "\t" if "\t" in first_line else ","
                rows = list(csv.reader(text.splitlines(), delimiter=delim))
                break
            except UnicodeDecodeError:
                continue
        if rows is None:
            raise ValueError("名单 CSV 编码无法识别（请用 UTF-8 或重新另存）")
        it = iter(rows)
        header = [h.strip() for h in next(it, [])]
        # 找到列（注意不能用 `col("考号") or col("学号")`：考号在第 0 列时
        # 索引 0 为假值会误判缺列——项目自带模板正是考号在第一列）
        def col(name):
            for i, h in enumerate(header):
                if h in (name, name.lower(), name.upper()):
                    return i
            return None
        i_no = col("考号")
        if i_no is None:
            i_no = col("学号")
        i_name, i_cls = col("姓名"), col("班级")
        i_grade = col("年级")      # v1.24.0 学情画像：名单可加「年级」列（可空）
        if i_no is None or i_name is None:
            raise ValueError("名单 CSV 需要包含「考号」「姓名」列（可加「班级」）")
        for line in it:
                if not line or not line[i_no].strip():
                    continue
                self.rows[str(line[i_no]).strip()] = {
                    "姓名": str(line[i_name]).strip(),
                    "班级": str(line[i_cls]).strip() if i_cls is not None and i_cls < len(line) else "",
                    "年级": str(line[i_grade]).strip() if i_grade is not None and i_grade < len(line) else "",
                }

    def _load_xlsx(self, path):
        from openpyxl import load_workbook
        wb = load_workbook(path, read_only=True)
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
        if not rows:
            return
        header = [str(c).strip() if c is not None else "" for c in rows[0]]

        # 同 _load_csv：考号在第 0 列时不能走 `or` 短路（索引 0 为假值）
        def col(name):
            for i, h in enumerate(header):
                if name in h:
                    return i
            return None
        i_no = col("考号")
        if i_no is None:
            i_no = col("学号")
        i_name, i_cls = col("姓名"), col("班级")
        i_grade = col("年级")      # v1.24.0 学情画像：名单可加「年级」列（可空）
        if i_no is None or i_name is None:
            raise ValueError("名单 xlsx 需要包含「考号」「姓名」列（可加「班级」）")
        for r in rows[1:]:
            no = str(r[i_no]).strip() if r[i_no] is not None else ""
            if not no:
                continue
            self.rows[no] = {
                "姓名": str(r[i_name]).strip() if r[i_name] is not None else "",
                "班级": str(r[i_cls]).strip() if i_cls is not None and r[i_cls] is not None else "",
                "年级": str(r[i_grade]).strip() if i_grade is not None and r[i_grade] is not None else "",
            }

    def get(self, student_no):
        return self.rows.get(str(student_no).strip(), {})


def parse_score_map(text):
    """解析分值文本（「划定分值」）。条目「题号或范围:分值」，如：
        1-40:1, 41-45:2     ← 1~40 题每题 1 分，41~45 题每题 2 分
        5:2  12=1.5         ← 单题指定；= 与 : 等价
    条目间分隔：空格 / 逗号 / 分号（中英文均可）。范围闭区间。
    返回 ({题号: 分值}, None)；格式错误时返回 (None, 错误说明)。"""
    import re
    text = (text or "").strip()
    if not text:
        return {}, None
    text = re.sub(r"\s*([:：=])\s*", r"\1", text)   # 允许「12: 1.5」这类空格
    pts = {}
    for part in re.split(r"[,，;；\s]+", text):
        if not part:
            continue
        m = re.match(r"^(\d+)(?:-(\d+))?[:：=](\d+(?:\.\d+)?)$", part)
        if not m:
            return None, f"看不懂的条目「{part}」——应为「题号或范围:分值」，如 41-45:2"
        a, b = int(m.group(1)), int(m.group(2) or m.group(1))
        v = float(m.group(3))
        if b < a:
            return None, f"范围起止颠倒：「{part}」"
        for q in range(a, b + 1):
            pts[q] = v
    return pts, None


def subjective_max_for(template, sid, sub_max_map=None):
    """某道主观题的满分（**满分唯一口径**）。

    来源优先级（与 subjective_full_score 一致）：
        界面「主观满分」覆盖 > 模板 essay_regions[区域].max_score
        > 模板 score_scheme.subjective_max[区域]
    找不到返回 None（调用方自己决定怎么处理，不猜）。

    为什么要单独抽出来：智能阅（llm）和本地 OCR 填空（fill_ocr）
    两条批改路径都要取同一道题的满分——**口径必须同源**，
    各自写一遍迟早漂移。
    """
    reg = ((template or {}).get("essay_regions") or {}).get(sid) or {}
    scheme = (template or {}).get("score_scheme", {}) or {}
    for v in ((sub_max_map or {}).get(sid),
              reg.get("max_score"),
              (scheme.get("subjective_max") or {}).get(sid)):
        if v is None:
            continue
        try:
            return float(v)
        except (TypeError, ValueError):
            continue
    return None


def fill_score(detail, template, sub_max_map=None, sid="主观1"):
    """语法填空「逐题给分」的得分（**填空判分口径唯一实现**）。

    detail: {题号: {"status": "correct"/"wrong"/"blank"/"review", ...}}
            —— 由 ocr_engine.fuzzy_match.judge 产出（那是**逐格**口径）
    template / sub_max_map / sid：取满分用（同 subjective_max_for）

    规则：英语语法填空是**逐题给分**（一题一个空，对 1 题给 1 题的分），
    不是「全对才给分」——
        每题分 = 该题满分 ÷ 题数
        得分   = 对的题数 × 每题分
    空白（未作答）0 分；错 0 分；低置信判错也 0 分（用户裁定：
        「本身对学生书写就有要求，写的不行判错没问题」）。

    返回 (得分, 每题分, 题数)。满分取不到时返回 (None, None, 题数)——
    **不猜**，让调用方跳过这道题（宁可少给分也不给错分）。
    """
    detail = detail or {}
    n_q = len(detail)
    if not n_q:
        return None, None, 0
    mx = subjective_max_for(template, sid, sub_max_map)
    if mx is None:
        return None, None, n_q
    per_q = mx / n_q
    n_ok = sum(1 for v in detail.values()
               if (v or {}).get("status") == "correct")
    return round(n_ok * per_q, 2), per_q, n_q


def objective_score(choices, answer_key, template, score_map=None,
                    ambiguous=None, multi_set=None, partial_map=None):
    """按答案计算客观分。answer_key: {题号: 选项}，多选题为多字母（如 "BD"）。
    score_map: {题号: 分值}（界面「客观题设置」解析得到），优先生效；
    未指定的题用模板 objective_points / objective_per_question 兜底。
    ambiguous: {题号: [选项,...]}（omr 的一题多涂表，如 {8: ['B','D']}）。
    multi_set/partial_map: 多选题号与每题部分分（阅卷精灵规则）：
        多选题 全对=满分；漏选（所选都是对的但不满）=该题部分分；有错选或未涂=0。
        单选题一题多涂=0 分（可双击结果表人工改）。"""
    scheme = template.get("score_scheme", {})
    default_pts = scheme.get("objective_per_question", 1.0)
    pts_map = dict(scheme.get("objective_points", {}))
    if score_map:
        pts_map.update({str(q): v for q, v in score_map.items()})
    multi_set = multi_set or set()
    partial_map = partial_map or {}
    score = 0.0
    detail = {}
    for q, ans in answer_key.items():
        q = int(q)
        pts = float(pts_map.get(str(q), default_pts))
        stu = choices.get(q)
        amb = (ambiguous or {}).get(q)
        if q in multi_set:
            ans_set = set(str(ans))
            stu_set = set(amb) if amb else ({stu} if stu else set())
            if stu_set and stu_set == ans_set:
                score += pts
                detail[q] = pts
            elif stu_set and stu_set < ans_set:
                partial = float(partial_map.get(q, 0.0))
                score += partial
                detail[q] = partial
            else:
                detail[q] = 0.0
            continue
        if amb and len(amb) > 1:
            detail[q] = 0.0       # 单选题一题多涂不得分
            continue
        if stu == ans:
            score += pts
            detail[q] = pts
        else:
            detail[q] = 0.0
    return round(score, 1), detail


def objective_full_score(answer_key, template, score_map=None):
    """客观题满分——与 objective_score 判分**完全同源**（同一套每题分值口径）。

    每题分值优先级：分段配置（score_map）> 模板 objective_points >
    objective_per_question 兜底；题集 = 标答里实际设了答案的题（没设标答的题
    不参与判分，学生也拿不到分 → 不计入满分）；标答为空时退回分段题集。

    v1.30.12 修复：旧口径只累加分段表覆盖的题（sum(score_map.values())），
    未分段题按 objective_per_question 兜底的那部分被整段漏算——分段表为空
    时客观满分直接算成 0，成绩单满分/优秀率/及格率全线失真（实测差 35~45 分）。
    """
    scheme = (template or {}).get("score_scheme", {}) or {}
    default_pts = float(scheme.get("objective_per_question", 1.0) or 0)
    pts_map = {}
    for q, v in (scheme.get("objective_points") or {}).items():
        try:
            pts_map[str(q)] = float(v)
        except (TypeError, ValueError):
            continue
    for q, v in (score_map or {}).items():
        try:
            pts_map[str(q)] = float(v)
        except (TypeError, ValueError):
            continue
    qs = []
    for q in (answer_key or {}):
        try:
            qs.append(int(q))
        except (TypeError, ValueError):
            continue
    if not qs:                      # 没标答 → 退回分段覆盖的题集
        for q in (score_map or {}):
            try:
                qs.append(int(q))
            except (TypeError, ValueError):
                continue
    return sum(pts_map.get(str(q), default_pts) for q in qs)


def subjective_full_score(template, sub_max_map=None):
    """主观题满分合计：模板 subjective_max 各题满分，界面「主观满分」覆盖优先。

    只统计模板 subjective_max 里声明的大题——compute_student 加主观分时
    同样只认这些大题，口径一致（界面填了模板没有的大题不生效）。
    """
    scheme = (template or {}).get("score_scheme", {}) or {}
    total = 0.0
    for sid, mx in (scheme.get("subjective_max") or {}).items():
        v = (sub_max_map or {}).get(sid)
        try:
            total += float(mx if v is None else v)
        except (TypeError, ValueError):
            continue
    return total


def compute_student(omr, template, answer_key, roster=None, grade_subjective=True,
                    score_map=None, sub_max_map=None, multi_set=None,
                    partial_map=None):
    """单个学生的最终成绩。grade_subjective=False 时不计主观分（主观分按 0）。
    sub_max_map: {大题id: 满分}（可选，界面「主观满分」传入），封顶优先生效。
    multi_set/partial_map: 多选题号与部分分（见 objective_score）。"""
    scheme = template.get("score_scheme", {})
    obj, detail = objective_score(omr.get("choices", {}), answer_key, template,
                                  score_map=score_map,
                                  ambiguous=omr.get("choice_ambiguous"),
                                  multi_set=multi_set,
                                  partial_map=partial_map)

    sub = 0.0
    sub_detail = {}
    if grade_subjective:
        for sid, mx in scheme.get("subjective_max", {}).items():
            v = omr.get("sub_scores", {}).get(sid)
            if v is None:
                sub_detail[sid] = None
                continue
            mx = float((sub_max_map or {}).get(sid) or mx)
            v = min(v, mx)
            sub += v
            sub_detail[sid] = v

    info = {}
    no = omr.get("student_no", "")
    if roster is not None:
        info = roster.get(no)

    return {
        "考号": no,
        "姓名": info.get("姓名", ""),
        "班级": info.get("班级", ""),
        "客观分": round(obj, 1),
        "主观分": round(sub, 1),
        "总分": round(obj + sub, 1),
        "答案明细": detail,
        "主观明细": sub_detail,
        "客观答案": omr.get("choices", {}),
        # v1.27.3：多选题完整涂卡集合随成绩存盘（choice_ambiguous），
        # 正答率统计要用；存盘时 _omr 被剔除，靠它重启后仍能正确重算
        "客观多涂": omr.get("choice_ambiguous", {}),
        "flags": omr.get("flags", []),
        "主观评语": omr.get("essay_comments", {}),
        "缺考": False,
        "_omr": omr,
    }


def parse_sub_max_map(text):
    """解析主观题满分文本（「主观满分」框）。条目「大题名:满分」，如：
        主观1:20, 主观2:30    ← 冒号/等号均可，中英文标点均可
    返回 ({大题名: 满分}, None)；格式错误时返回 (None, 错误说明)。"""
    import re
    text = (text or "").strip()
    if not text:
        return {}, None
    text = re.sub(r"\s*([:：=])\s*", r"\1", text)
    out = {}
    for part in re.split(r"[,，;；\s]+", text):
        if not part:
            continue
        m = re.match(r"^([^:：=]+)[:：=](\d+(?:\.\d+)?)$", part)
        if not m:
            return None, f"看不懂的条目「{part}」——应为「大题名:满分」，如 主观1:20"
        out[m.group(1).strip()] = float(m.group(2))
    return out, None


def parse_multi_text(text):
    """解析多选设置文本（「多选题号」框）。格式：
        8,12        ← 多选题 8、12（部分分按 0）
        8,12:3      ← 多选题 8、12，漏选部分分 3 分
        36-40:3     ← 支持范围；中英文逗号/冒号均可
    返回 (题号集合, 部分分)；空文本 → (set(), 0.0)。格式错误抛 ValueError。"""
    if not text or not text.strip():
        return set(), 0.0
    s = text.strip().replace("：", ":").replace("，", ",")
    partial = 0.0
    if ":" in s:
        head, _, tail = s.partition(":")
        tail = tail.strip()
        if tail:
            try:
                partial = float(tail)
            except ValueError:
                raise ValueError(f"多选部分分格式有误：「{tail}」——应为数字，如 3")
            if partial < 0:
                raise ValueError("多选部分分不能为负数")
        s = head.strip()
    qs = set()
    for part in s.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            if "-" in part:
                a, _, b = part.partition("-")
                qs.update(range(int(a), int(b) + 1))
            else:
                qs.add(int(part))
        except ValueError:
            raise ValueError(f"多选题号格式有误：「{part}」——应为题号或范围，如 8 或 36-40")
    return qs, partial


def objective_from_segments(segments):
    """按段配置（阅卷精灵式）→ (score_map, multi_set, partial_map)。
    segments: [{"start":1,"end":40,"type":"单选","pts":1.0,"partial":0},
               {"start":41,"end":45,"type":"多选","pts":5.0,"partial":3.0}, ...]
    后面的段覆盖前面的段对同一题号的设置。"""
    score_map, multi_set, partial_map = {}, set(), {}
    for seg in segments:
        typ = str(seg.get("type", ""))
        pts = float(seg.get("pts", 0))
        is_multi = typ.startswith("多")
        partial = float(seg.get("partial", 0.0)) if is_multi else 0.0
        for q in range(int(seg["start"]), int(seg["end"]) + 1):
            score_map[q] = pts
            if is_multi:
                multi_set.add(q)
                partial_map[q] = partial
    return score_map, multi_set, partial_map


def next_segment_start(segments):
    """下一段建议开始题号：接在已有分段最大结束题号之后；无分段 → 1。
    老师连续添加分段时不用每次手改题号。"""
    ends = []
    for seg in segments or ():
        try:
            ends.append(int(seg.get("end")))
        except (TypeError, ValueError, AttributeError):
            continue
    return max(ends) + 1 if ends else 1


def parse_objective_config(text):
    """解析客观题设置（「客观题设置」框），阅卷精灵式按段添加，每行一段：
        题号 单选/多选 每题分 [部分分]
    例如：
        1-40 单选 1
        41-45 多选 5 部分3
    题号支持单题（8）或范围（41-45）；部分分仅多选有效，写「部分3」或直接「3」。
    返回 (score_map {题号:分}, multi_set {题号}, partial_map {题号:部分分})。
    空文本 → ({}, set(), {})。格式错误抛 ValueError（带行号）。"""
    import re
    score_map, multi_set, partial_map = {}, set(), {}
    if not text or not text.strip():
        return score_map, multi_set, partial_map
    for lineno, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        tokens = [t for t in re.split(r"[\s，,]+", line) if t]
        if len(tokens) < 3:
            raise ValueError(f"第 {lineno} 行不完整：「{line}」——应为 "
                             f"题号 单选/多选 每题分 [部分分]，如 41-45 多选 5 部分3")
        rng, typ, score_tok = tokens[0], tokens[1], tokens[2]
        try:
            if "-" in rng:
                a, _, b = rng.partition("-")
                qs = list(range(int(a), int(b) + 1))
            else:
                qs = [int(rng)]
        except ValueError:
            raise ValueError(f"第 {lineno} 行题号有误：「{rng}」——应为 8 或 41-45")
        if not qs:
            raise ValueError(f"第 {lineno} 行题号范围为空")
        if typ.startswith("多"):
            is_multi = True
        elif typ.startswith("单"):
            is_multi = False
        else:
            raise ValueError(f"第 {lineno} 行题型有误：「{typ}」——应为 单选 或 多选")
        try:
            pts = float(score_tok)
        except ValueError:
            raise ValueError(f"第 {lineno} 行分值有误：「{score_tok}」——应为数字")
        partial = 0.0
        extra = tokens[3:]
        if extra:
            if not is_multi:
                raise ValueError(f"第 {lineno} 行：单选题没有部分分——"
                                 f"部分分只对多选有效")
            if len(extra) == 2 and extra[0].startswith("部分"):
                p_tok = extra[1]                       # 「部分 3」分写
            elif len(extra) == 1:
                p_tok = extra[0]                       # 「部分3」或裸数字
            else:
                raise ValueError(f"第 {lineno} 行多了多余内容：「{' '.join(extra)}」——"
                                 f"每行最多为：题号 单选/多选 每题分 部分分")
            try:
                partial = float(str(p_tok).replace("部分", ""))
            except ValueError:
                raise ValueError(f"第 {lineno} 行部分分有误：「{p_tok}」——如 部分3 或 3")
        for q in qs:
            score_map[q] = pts
            if is_multi:
                multi_set.add(q)
                partial_map[q] = partial
    return score_map, multi_set, partial_map


def compute_all(omr_results, template, answer_key, roster=None,
                missing_as_absent=True, grade_subjective=True, score_map=None,
                sub_max_map=None, multi_set=None, partial_map=None):
    """
    批量算分。
    omr_results: [omr dict, ...]
    grade_subjective: 是否计主观分（False 时主观分按 0）。
    score_map: {题号: 分值}（可选，见 objective_score）。
    sub_max_map: {大题id: 满分}（可选，见 compute_student）。
    multi_set/partial_map: 多选题号与部分分（可选，见 objective_score）。
    返回 (students, absent_list)
    """
    students = []
    absent = []
    for omr in omr_results:
        no = omr.get("student_no", "")
        st = compute_student(omr, template, answer_key, roster,
                             grade_subjective=grade_subjective,
                             score_map=score_map, sub_max_map=sub_max_map,
                             multi_set=multi_set, partial_map=partial_map)
        if not no:
            st["缺考"] = True if missing_as_absent else False
        students.append(st)
    return students, absent


# ---------------- 班级统计 ----------------

def class_stats(students, full_score=None, stats_cfg=None):
    """
    统计指标，返回 dict。口径参考阅卷精灵成绩单：
      考试人数 最高分 最低分 优秀率 及格率 低分率 均分 前10/30/50均分
      客观均分 主观均分 分数段人数 缺考名单

    v1.30.12 满分口径（此前两处失真）：
      ① 用户手动设置 stats_cfg["full_score"] 优先——这是唯一的人工纠正
         入口，旧逻辑只在「调用方没传满分」时才读它，而 report.py 总是
         传模板静态满分，导致手动纠正永久失效；
      ② 其次用调用方传入的 full_score（GUI 按判分同源口径算出的真实满分）；
      ③ 都没有 → 判不出满分（None），三率显示「—」。
         旧逻辑拿全场最高分冒充满分（max(scores)）：分数 [60,50,40] 时满分
         被算成 60、优秀率 33.3%，三率全线失真，满分栏显示的还是某个
         学生的分数。
    """
    stats_cfg = stats_cfg or {}
    scores = [s["总分"] for s in students if not s["缺考"]]
    if not scores:
        return {"考试人数": 0}

    manual = stats_cfg.get("full_score")
    if manual:
        full_score = manual
    try:
        full_score = float(full_score) if full_score else None
    except (TypeError, ValueError):
        full_score = None

    n = len(scores)
    arr = np.array(scores, dtype=float)
    top_n = lambda k: float(np.mean(np.sort(arr)[-min(k, n):])) if n else 0.0

    def rate(cmp_fn):
        if not full_score:
            return None          # 判不出满分 → 不给假的三率
        return round(100.0 * sum(1 for s in scores if cmp_fn(s)) / n, 1)

    bins = stats_cfg.get("bins") or [
        ("优秀", lambda s: s >= 0.85 * full_score),
        ("及格", lambda s: s >= 0.60 * full_score),
        ("低分", lambda s: s < 0.40 * full_score),
    ]
    obj_scores = [s["客观分"] for s in students if not s["缺考"]]
    sub_scores = [s["主观分"] for s in students if not s["缺考"]]

    absent_names = [s["姓名"] or s["考号"] for s in students if s["缺考"]]

    return {
        "考试人数": n,
        "最高分": float(np.max(arr)),
        "最低分": float(np.min(arr)),
        "优秀率": rate(bins[0][1]),
        "及格率": rate(bins[1][1]),
        "低分率": rate(bins[2][1]),
        "均分": round(float(np.mean(arr)), 2),
        "前10均分": round(top_n(10), 2),
        "前30均分": round(top_n(30), 2),
        "前50均分": round(top_n(50), 2),
        "客观均分": round(float(np.mean(obj_scores)), 2) if obj_scores else 0.0,
        "主观均分": round(float(np.mean(sub_scores)), 2) if sub_scores else 0.0,
        "分数段": _score_bins(arr, full_score),
        "缺考": absent_names,
        "满分": full_score,
    }


def score_segments(scores, full=None, step=10.0):
    """分数段（统一口径，v1.30.12）：绝对 10 分一段，边界含上不含下。

    返回 [{"hi":上界, "lo":下界, "n":人数, "label": "(100-90]"}, ...]，
    高段在前，空段不出现。Excel（_score_bins）与 PDF（_score_segments）
    共用这一份算法——旧版本两套算法互相矛盾：同一批分数
    [135,120,118,100,95,60]，Excel 给 {54-63:1, 90-99:2, 108-117:2,
    126-135:1}，PDF 给 [(100-90]:2人, (60-50]:1人]；且 Excel 的桶标签与
    实际分数对不上（满分 95 时 92 分被标成「81-90」、上界 99 越过满分 95）。

    段宽固定 10 分（不随满分缩放），故两侧标签逐字一致。
    full 缺省时按最高分自适应（只影响显示，不参与三率判定）。
    """
    if scores is None:
        return []
    vals = [float(s) for s in list(scores)]
    if not vals:
        return []
    seg = max(1.0, float(step or 10.0))
    top = max([float(full or 0.0)] + vals)
    if top <= 0:
        return []
    hi0 = int(-(-top // seg)) * seg          # 向上取整到段边界
    out = []
    hi = hi0
    while hi > 0:
        nxt = hi - seg
        n = sum(1 for s in vals if nxt < s <= hi)
        if n:
            out.append({"hi": float(hi), "lo": float(nxt), "n": n,
                        "label": f"({_fmt(hi)}-{_fmt(nxt)}]"})
        hi = nxt
    return out


def _score_bins(scores, full):
    """分数段（Excel 侧）——与 PDF 侧同一份算法（见 score_segments）。"""
    return {seg["label"]: seg["n"] for seg in score_segments(scores, full)}


def per_question_stats(students, answer_key, questions, q_opts=None):
    """
    每道选择题统计：正答率 + 各选项被选比例（成绩单上的「正答率 A B C D」表）。
    返回 {题号: {'正答率': %, 'A': %, ...}}

    v1.27.3：改按「实际涂卡集合」统计，与 objective_score 判分同源——学生每题
    的涂卡先取 choice_ambiguous（一题多涂时记录的完整集合；对多选题是正常
    形态），无记录再退回 choices 的单字母。此前拿 choices 里单个「最黑」字母
    与标答比全等，多选题（标答 AD、学生涂 A+D）永远比不中，正答率恒 0
    （2026-10-28 物理批 3 道多选题全 0 的根因），选项比例也漏计了非最黑字母。
    单选题一题多涂按判分规则计 0 分，集合比对下自然不计入正答（旧逻辑若
    最黑字母恰为标答会误计 1 人）。

    v1.27.6：选项字母动态化——统计范围 = 标答出现过的字母 ∪ 学生涂过的
    字母（最少 A-D，最多 A-G），英语卡 36-40 七选一的 E/F/G 选项比例
    不再丢失；qstats 行元素数 = 2 + 选项数，PDF/Excel 端按行长渲染。
    v1.27.7：选项列改逐题——每题只出自己用到的字母（该题标答 ∪ 该题
    涂卡，最少 A-D），A-D 题不再拖着全卷用到的 E/F/G 空列。
    v1.27.7b：q_opts={题号: 模板声明选项数}——七选一的题（答题卡印了
    A-G）即使这批学生只涂了 A/B 也按 7 列出、正答率表归入最后一组。

    v1.32.0（用户裁定）：正答率/选项比例的分母改成「本题作答人数」
    ——未涂卡的学生不进分母。此前分母是全体考试人数，单选题的
    A+B+C+D 合计会小于 100%（45 人批第 4 题 5 人未涂 → 只有 89%），
    用户要求「既然是正答率，加起来就该是 100%」。改后：
      - 单选题：A+B+C+D 恒等于 100%（四舍五入误差 ≤1 个百分点；
        一题多涂的学生每个涂点都进选项列，可能略超 100%）；
        没有多涂时「正答率」等于标答那一列的百分比；
        有一题多涂时它是 0 分，故正答率会略低于标答列——判分同源，不误计；
      - 多选题：分母同样是「至少涂了一个选项的人数」，但一人可涂多个
        选项，所以 A/B/C/D 各列相加会 >100%——这是多选的正常形态，
        只有「正答率」（整集合与标答全等）才是答对比例；
      - 整题无人作答 → 分母 0，该行各百分比一律 0，PDF 仍显示「无人作答」。
    空白学生不进分母只影响统计呈现，不影响判分/得分（空白仍计 0 分）。
    """
    def _by_q(d, q):
        """按题号取值，兼容 int/str 键（成绩 JSON 存盘后 int 键变字符串）。"""
        if not d:
            return None
        v = d.get(q)
        if v is None:
            v = d.get(str(q))
        return v

    per_q_letters = {}
    for q in questions:
        ql = set()
        key = str(_by_q(answer_key, q) or "")
        ql |= {ch for ch in key if "A" <= ch <= "G"}
        for s in students:
            if s["缺考"]:
                continue
            amb = _by_q(s.get("客观多涂")
                        or (s.get("_omr") or {}).get("choice_ambiguous"), q)
            if amb is not None:
                ql |= {str(ch) for ch in amb if "A" <= str(ch) <= "G"}
            else:
                ans = _by_q(s.get("客观答案"), q)
                ql |= {ch for ch in str(ans or "") if "A" <= ch <= "G"}
        per_q_letters[q] = ql

    out = {}
    for q in questions:
        if not any(not s["缺考"] for s in students):
            continue
        key = set(str(_by_q(answer_key, q) or ""))
        # 本题选项列：模板声明数 ∪ 标答 ∪ 该题涂卡，最少 A-D
        ql = per_q_letters.get(q) or set()
        declared = int((q_opts or {}).get(q, 0) or 0)
        q_nopts = min(7, max(4, declared,
                             max((ord(c) - 64 for c in ql), default=4)))
        opts = [chr(65 + i) for i in range(q_nopts)]
        counts = {o: 0 for o in opts}
        correct = 0
        answered = 0              # v1.32.0：本题实际涂了卡的人数（空白不进分母）
        for s in students:
            if s["缺考"]:
                continue
            amb = _by_q(s.get("客观多涂")
                        or (s.get("_omr") or {}).get("choice_ambiguous"), q)
            if amb is not None:
                picked = {str(ch) for ch in amb}
            else:
                ans = _by_q(s.get("客观答案"), q)
                picked = {ch for ch in str(ans) if ch} if ans else set()
            if not picked:
                continue          # 未涂：不进正答率/选项比例的分母
            answered += 1
            for ch in picked:            # 每个涂点各计一人次（多选 A+D → A、D 各+1）
                if ch in counts:
                    counts[ch] += 1
            if picked == key:
                correct += 1
        denom = answered or 1     # 无人作答 → 全 0，不除零
        if not answered:
            correct = 0
        row = {"正答率": round(100.0 * correct / denom, 1)}
        for o in opts:
            row[o] = round(100.0 * counts[o] / denom, 1)
        row["答案"] = _by_q(answer_key, q) or ""
        out[q] = row
    return out


def wrong_answer_groups(students, answer_key):
    """错题名单（v1.30.2「打印错题名单」）：每道选择题按错误选项分组列出
    选错的学生。返回 [题目dict, ...]（只含有答错的题）：
        {"题号", "答案", "total", "wrong",
         "groups": [(组键, [姓名...]), ...]}

    作答取法与 per_question_stats 同源：客观多涂（choice_ambiguous）优先、
    退回客观答案单字母、缺考跳过、int/str 题号键兼容；与标答集合全等=答对。
    组键 = 涂卡集合排序连写（单选 "A"、多涂/多选 "AB"），空涂="未涂"；
    组排序：字母串字典序在前、"未涂"恒最后。姓名空回退考号。
    """
    def _by_q(d, q):
        if not d:
            return None
        v = d.get(q)
        if v is None:
            v = d.get(str(q))
        return v

    total = sum(1 for s in students if not s["缺考"])
    out = []
    for q in sorted(int(k) for k in answer_key):
        key = set(str(_by_q(answer_key, q) or ""))
        if not key:
            continue
        groups = {}
        wrong = 0
        for s in students:
            if s["缺考"]:
                continue
            amb = _by_q(s.get("客观多涂")
                        or (s.get("_omr") or {}).get("choice_ambiguous"), q)
            if amb is not None:
                picked = {str(ch) for ch in amb}
            else:
                ans = _by_q(s.get("客观答案"), q)
                picked = {ch for ch in str(ans) if ch} if ans else set()
            if picked and picked == key:
                continue                     # 答对
            gk = "".join(sorted(picked)) or "未涂"
            groups.setdefault(gk, []).append(s["姓名"] or s["考号"])
            wrong += 1
        if not wrong:
            continue
        gkeys = sorted(k for k in groups if k != "未涂")
        if "未涂" in groups:
            gkeys.append("未涂")
        out.append({
            "题号": q,
            "答案": "".join(sorted(key)),
            "total": total,
            "wrong": wrong,
            "groups": [(k, groups[k]) for k in gkeys],
        })
    return out


# ---------------- 打印成绩单统计（v1.16.0：计算阶段算好随成绩存盘）----------------

def _fmt(v):
    """成绩数字显示：整数不带小数点，小数保留一位。"""
    if isinstance(v, (int, float)):
        return f"{v:g}"
    return str(v)


def _topn_avg(scores, n):
    if not scores:
        return 0.0
    arr = sorted(scores, reverse=True)[:min(n, len(scores))]
    return round(sum(arr) / len(arr), 2)


def _score_segments(scores, full, step=10.0):
    """分数段（PDF 侧，字符串）——与 Excel 侧同一份算法（见 score_segments）。"""
    return [f"{seg['label']}:{seg['n']}人"
            for seg in score_segments(scores, full, step)]


def _sub_natural_key(k):
    """主观题号自然排序键：「主观2」<「主观10」（按数字比，不按字符串比）。"""
    import re
    return [(0, int(t)) if t.isdigit() else (1, t)
            for t in re.split(r"(\d+)", str(k))]


def _sub_cell(detail, narrow=False, only=None):
    """主观明细 → 逐题分「/」连写：两题 {主观1:12, 主观2:8} → "12/8"，
    一题 → "12"，英语卡三题 → "7.5/7/20"；未读到分的题：拆列版式（英语
    卡）用 "-"（v1.27.7 由 — 缩窄），斜杠旧版式（其它模板）保持 "—"；
    明细为空（未批主观/缺考）→ ""。
    only（v1.27.12）：只写这些题号——单题主观的模板（通用卡只批主观1）
    明细里躺着的未批题（主观2=None）不再拼出 "10/—"，直接写 "10"。"""
    d = detail or {}
    if only:
        d = {k: d.get(k) for k in only}
    if not d:
        return ""
    miss = "-" if narrow else "—"
    return "/".join(miss if v is None else _fmt(v)
                    for _, v in sorted(d.items(),
                                       key=lambda kv: _sub_natural_key(kv[0])))


def _class_block(students, year_rank_map, class_rank_map, answer_key,
                 grade_subjective=True, full_score=None, roster=None,
                 cls_filter=None, sub_cols=None, q_opts=None):
    """一个班级（或全部）的打印统计块。students 须为该范围内全部学生。

    v1.17.0：①rows 的班名次/年名次合并进同一格（如 25/33）——v1.16.0
    拆成 6 个元素而表格只有 5 列，年名次被画到越界位置、视觉上粘在
    下一栏考号前面（用户实打印错位现象的根因）；②qstats 题号格式改
    「1. D」（一题一行版式用）；③缺考名单改按「本班总名单 − 有成绩
    学生」计算（cls_filter=该班名；"全部"块传 None 算全年级名单差集）。
    v1.27.7：sub_cols=批改的主观题号列表（自然序）时，主观按题拆成
    N 小列（0 分写 0、未读到写 -，列数=批改题数），块里带 sub_cols
    供 PDF/Excel 认列；sub_cols=None（旧调用/旧存档）保持「主观」
    斜杠连写格，5/6 列旧版式不变。"""
    present = [s for s in students if not s["缺考"]]
    ordered = sorted(present, key=lambda s: -s["总分"])

    def _rank_cell(s):
        cr = str(class_rank_map.get(s["考号"], "") or "")
        yr = str(year_rank_map.get(s["考号"], "") or "")
        if cr and yr:
            return f"{cr}/{yr}"
        return cr or yr

    # v1.27.5 主观列：本块有主观分时在「客观」右侧加「主观」格（逐题分「/」
    # 连写，如 "12/8"）；列随数据有无，无主观分保持 5 列旧版式。
    if sub_cols is None:
        split_sub = False            # 旧调用兜底：斜杠版式不变
        sub_cols = []
    else:
        sub_cols = [str(c) for c in sub_cols]
        # v1.27.12：拆列只属多题主观（英语卡按题拆 N 小列）。单题主观
        # （通用卡只批主观1）不拆列也不斜杠——主观格只写该题分（"17"，
        # 明细里躺着的未批题 主观2=None 不再拼出 "17/—"），列宽同步缩窄
        # （report_pdf 认块里的 sub_cols 缩列宽）。
        split_sub = bool(grade_subjective and len(sub_cols) >= 2)
    has_sub = split_sub or any(s.get("主观明细") for s in present)
    rows = []
    for s in ordered:
        row = [s["考号"], s["姓名"], _fmt(s["客观分"])]
        if split_sub:
            d = s.get("主观明细") or {}
            row += ["-" if d.get(c) is None else _fmt(d[c])
                    for c in sub_cols]
        elif has_sub:
            row.append(_sub_cell(s.get("主观明细"), only=sub_cols or None))
        row += [_fmt(s["总分"]), _rank_cell(s)]
        rows.append(row)
    totals = [float(s["总分"]) for s in present]
    objs = [float(s["客观分"]) for s in present]
    subs = [float(s["主观分"]) for s in present]
    compare = []
    if present:
        compare = [
            len(present),
            _fmt(max(totals)), _fmt(min(totals)),
            _fmt(round(sum(objs) / len(objs), 2)),
            _fmt(round(sum(subs) / len(subs), 2)) if grade_subjective
            else "—",   # v1.27.8：不批主观时占位符恒「—」（v1.27.7 的
                        # 缩窄"-"只在拆列版式出现，而拆列必在批主观时）
            _fmt(round(sum(totals) / len(totals), 2)),
            _fmt(_topn_avg(totals, 10)), _fmt(_topn_avg(totals, 30)),
            _fmt(_topn_avg(totals, 50)),
        ]
    questions = sorted(int(q) for q in answer_key)
    qstats = []
    qs = per_question_stats(present, answer_key, questions,
                                  q_opts=q_opts)
    for q in questions:
        st = qs.get(q)
        if not st:
            continue
        # v1.22.1：题号格式「1D」（去点去空格）；全部百分比取整。
        # 注意用 half-up 四舍五入（floor(v+0.5)）——Python round 是银行家舍入，
        # round(56.5)=56 会与常规"四舍五入"期望（57）差 1。
        import math
        def _pct(v):
            return f"{math.floor(float(v) + 0.5)}%"
        # 选项列 = 统计行里除「正答率/答案」外的键（A..G 字母序，4~7 个）
        opt_keys = sorted(k for k in st if k not in ("正答率", "答案"))
        qstats.append([f"{q}{st.get('答案', '')}", _pct(st['正答率'])]
                      + [_pct(st[k]) for k in opt_keys])
    # 缺考名单（v1.17.0）：本班总名单 − 本次有成绩记录的学生，逐一列出。
    # 只看成绩表里的"缺考=True"不够——那是空考号废卡；名单缺考必须
    # 拿名单对照（用户第 3 条：名单里有但查无成绩的学生）。
    absent = [s["姓名"] or s["考号"] for s in students if s["缺考"]]
    if roster is not None:
        got = {str(s["考号"]) for s in present if s["考号"]}
        for no, info in roster.rows.items():
            if no in got:
                continue
            info_cls = str(info.get("班级", "") or "")
            if cls_filter is None or info_cls == cls_filter:
                absent.append(info.get("姓名") or no)
    return {
        "rows": rows,
        "has_sub": has_sub,
        # v1.27.12：单题主观也带 sub_cols（供 PDF 缩主观列宽）；
        # 多题=拆列认列，无主观题批改时仍空
        # v1.30.12：不批主观时 sub_cols 一律为空——此前 grade_subjective=False
        # 且只有 1 道主观题时仍返回 ["主观1"]，与上一行注释自相矛盾，
        # 也让 PDF 误按「单题主观」把主观列缩窄（回归 test_report_sub_split_v1277
        # 的 test_grade_off 捕获）。
        "sub_cols": sub_cols if (grade_subjective
                                  and (split_sub or len(sub_cols) == 1)) else [],
        "compare": compare,
        "qstats": qstats,
        "bins": _score_segments(totals, full_score),
        "absent": absent,
    }


def compute_report_stats(students, answer_key, grade_subjective=True,
                         full_score=None, roster=None, sub_cols=None,
                         q_opts=None):
    """打印成绩单用的全部统计（v1.16.0）：计算成绩阶段调用并随成绩存盘，
    打印直接取用不现算。v1.17.0 加 roster（名单）——缺考名单按
    「本班总名单 − 有成绩学生」计算。v1.27.7 加 sub_cols（批改的主观
    题号列表，自然序）——主表主观按题拆 N 小列；None 保持斜杠旧版式。

    名次口径：年名次=全部学生按总分竞争排名（同分同名次）；
    班名次=班内竞争排名。重复考号按各自记录分别占名次（与结果表一致）。
    返回：
    {
      "per_class": {班名: block},
      "all": block,                 # 见 _class_block
      "full_score": 满分,
    }"""
    # 年名次：全部学生竞争排名
    present = [s for s in students if not s["缺考"]]
    total_sorted = sorted([s["总分"] for s in present], reverse=True)
    year_rank = {}
    for i, t in enumerate(total_sorted, 1):
        year_rank.setdefault(t, i)
    year_rank_map = {s["考号"]: year_rank[s["总分"]] for s in present}

    classes = sorted({str(s.get("班级", "")) for s in present if s.get("班级")})
    per_class = {}
    for cls in classes:
        cls_students = [s for s in students if str(s.get("班级", "")) == cls]
        cls_sorted = sorted([s["总分"] for s in cls_students if not s["缺考"]],
                            reverse=True)
        cr = {}
        for i, t in enumerate(cls_sorted, 1):
            cr.setdefault(t, i)
        class_rank_map = {s["考号"]: cr[s["总分"]] for s in cls_students
                          if not s["缺考"]}
        per_class[cls] = _class_block(cls_students, year_rank_map,
                                      class_rank_map, answer_key,
                                      grade_subjective=grade_subjective,
                                      full_score=full_score,
                                      roster=roster, cls_filter=cls,
                                      sub_cols=sub_cols, q_opts=q_opts)
    all_block = _class_block(students, year_rank_map,
                             {k: "" for k in year_rank_map}, answer_key,
                             grade_subjective=grade_subjective,
                             full_score=full_score, roster=roster,
                             cls_filter=None, sub_cols=sub_cols,
                             q_opts=q_opts)
    # v1.32.0：layout 抬到 4——逐题正答率/选项比例改按「本题作答人数」
    # 作分母（旧的按全体考试人数），旧档自动重算一次。
    return {"per_class": per_class, "all": all_block,
            "full_score": full_score, "layout": 4}
