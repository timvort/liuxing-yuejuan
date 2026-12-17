# -*- coding: utf-8 -*-
"""subjects.py —— 按学科独立保存考试数据（阅卷精灵式）。

每个学科一个目录 <数据根>/subjects/<学科>/：
  settings.json —— 标准答案、客观题分段、主观满分、模板名、主观题方式
  results.json  —— 录入数据（识别结果 omr_results + 人工修正 overrides）
切换学科即整体换一套数据；「清除录入数据」只清当前学科，其他学科不动。
名单 / 扫描仪 / LLM / 路径等仍是全局设置，不分学科。
"""
import json
import os
import re

# 学科下拉候选（首位「未分科」是兜底；subjects/ 里已有的学科会自动追加）
SUBJECT_PRESETS = ["未分科", "语文", "数学", "英语", "物理", "化学",
                   "生物", "政治", "历史", "地理"]


def safe_name(name):
    """学科名 -> 目录名（过滤 Windows 非法字符；预设学科名本来都安全）。"""
    return re.sub(r'[\\/:*?"<>|]', "_", str(name).strip()) or "未分科"


class SubjectStore:
    """学科数据存取。root 一般为 config.PROJECT_ROOT（开发目录或便携 data）。"""

    def __init__(self, root):
        self.root = os.path.join(root, "subjects")

    # ---- 设置（答案 / 客观题分段 / 主观满分 / 模板 / 主观题方式）----
    def settings_path(self, name):
        return os.path.join(self.root, safe_name(name), "settings.json")

    def load_settings(self, name):
        p = self.settings_path(name)
        if os.path.exists(p):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                pass
        return {}

    def save_settings(self, name, settings):
        p = self.settings_path(name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(settings, f, ensure_ascii=False, indent=2)

    # ---- 录入数据（识别结果 + 人工修正 + 已算好的成绩）----
    def results_path(self, name):
        return os.path.join(self.root, safe_name(name), "results.json")

    def load_results(self, name):
        """返回 (omr_results, overrides, students, report_stats)。
        无存档时 ( [], {}, [], None )。

        v1.16.0：JSON 存盘会把 choices/choice_ambiguous 的题号键（int）
        变成字符串，而算分/明细矩阵按 int 键取——重启恢复后曾因此全部
        取空（打印成绩全 0 的根因）。这里读盘时统一归一化回 int。"""
        p = self.results_path(name)
        if os.path.exists(p):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    d = json.load(f)
                return (_normalize_results(d.get("omr_results", [])),
                        d.get("overrides", {}),
                        _normalize_students(d.get("students", [])),
                        d.get("report_stats") or None)
            except Exception:
                pass
        return [], {}, [], None

    def save_results(self, name, omr_results, overrides, students=None,
                     report_stats=None):
        p = self.results_path(name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        d = {"omr_results": omr_results, "overrides": overrides}
        if students is not None:
            d["students"] = students
        if report_stats is not None:
            d["report_stats"] = report_stats
        with open(p, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, default=str)

    def clear_results(self, name):
        """只清该学科的录入数据（settings 保留）。
        v1.26.1：删不掉（文件被占用等）时改为覆写空数据——旧数据留在
        盘上会在重启/切学科时被重新读回，造成与新扫描数据重复；删除
        与覆写都失败才抛异常，由调用方明确提示。"""
        p = self.results_path(name)
        try:
            os.remove(p)
            return
        except FileNotFoundError:
            return
        except OSError:
            pass
        if os.path.exists(p):
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"omr_results": [], "overrides": {}}, f,
                          ensure_ascii=False)

    def names(self):
        """subjects/ 下已有数据目录的学科名。"""
        if not os.path.isdir(self.root):
            return []
        return sorted(d for d in os.listdir(self.root)
                      if os.path.isdir(os.path.join(self.root, d)))


def _normalize_results(results):
    """识别结果键类型归一（存盘 int 键 → str，读回来统一转回 int）。"""
    for r in results or []:
        ch = r.get("choices") or {}
        r["choices"] = {_int_key(k): v for k, v in ch.items()}
        amb = r.get("choice_ambiguous") or {}
        r["choice_ambiguous"] = {_int_key(k): list(v) if v else v
                                 for k, v in amb.items()}
        if r.get("low_confidence"):
            r["low_confidence"] = [_int_key(q) for q in r["low_confidence"]]
    return results


def _int_key(k):
    try:
        return int(k)
    except (TypeError, ValueError):
        return k


def _normalize_students(students):
    """students 里的答案明细/客观答案同样按 int 题号键归一。"""
    for s in students or []:
        s["答案明细"] = {_int_key(k): v for k, v in (s.get("答案明细") or {}).items()}
        s["客观答案"] = {_int_key(k): v for k, v in (s.get("客观答案") or {}).items()}
        s.pop("_omr", None)          # 存盘时已剔除；防旧档带回来
    return students
