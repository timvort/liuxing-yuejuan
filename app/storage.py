# -*- coding: utf-8 -*-
"""扫描存档保留策略（v1.27.9，2026-10-29 用户定版）。

规则：
- 英语学科扫描数据【全量保留】——本地 OCR 样本收集期（喂 2000 张英语
  卡训练分类器），扫描图不可删。storage.keep_english_scans=true（默认），
  OCR 适配完成后改 false 即恢复统一策略；
- 其它学科保留「最近扫描的 N 个扫描日」（storage.retention_days，默认
  3）——按批次目录名里的【扫描日期】取最近 N 个日期，不是按当前时间
  往前推 72 小时：两周没扫之后补扫一次，更早那两个扫描日的批次照样
  保得住（不能从当前时间往前看超过三天就删除）；
- 调试图（output/debug/<时间戳>）跟随扫描批次：英语批次的调试图保留
  （调试目录不分学科，按批次时间戳与英语批次对上即豁免），其余只留
  保留日期内的；
- 录入记录（subjects/<学科>/results.json）同步：被删批次的记录连同按
  它算出的成绩表一起清除（重算即可）；英语学科记录不动。

只动「时间戳命名」（8位日期_6位时间）的批次/调试目录，其它文件与
目录一律不碰（英语模板标定图等都在保护范围内）。
"""
import json
import os
import re
import shutil

from .logutil import log_exc as _log_exc

TS_RE = re.compile(r"\d{8}_\d{6}")


def _write_json_atomic(path, data):
    """JSON 落盘：先写临时文件再 os.replace 覆盖。

    v1.30.12：旧写法 json.dump(d, open(path, "w")) 一旦中途异常（磁盘满 /
    被占用）会把原文件截成半截 JSON——整个学科的录入数据连同成绩表一起
    报废，且没有任何报错。改成「临时文件 + 原子替换」，失败时原文件完好。
    """
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, default=str)
        os.replace(tmp, path)
    except Exception:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        raise


def _dir_size(path):
    total = 0
    for dp, _dirs, fs in os.walk(path):
        for f in fs:
            try:
                total += os.path.getsize(os.path.join(dp, f))
            except OSError:
                pass
    return total


def plan(scans_dir, days, keep_english=True):
    """扫描 scans 目录 → 清理计划。

    返回 (delete_list, kept_dates, protected_ts)：
      delete_list  [(目录全路径, 学科名)] 待删批次
      kept_dates   {学科名: set(YYYYMMDD)} 各学科保留的扫描日期
      protected_ts set(完整时间戳) 英语批次时间戳（调试图豁免用）"""
    delete, kept_dates, protected_ts = [], {}, set()
    if not scans_dir or not os.path.isdir(scans_dir):
        return delete, kept_dates, protected_ts
    days = max(1, int(days))
    for name in sorted(os.listdir(scans_dir)):
        sub = os.path.join(scans_dir, name)
        if not os.path.isdir(sub):
            continue
        ts_dirs = [d for d in os.listdir(sub)
                   if TS_RE.fullmatch(d)
                   and os.path.isdir(os.path.join(sub, d))]
        if not ts_dirs:
            continue            # 英语模板/杂物目录：无批次，不动
        if keep_english and "英语" in name:
            protected_ts.update(ts_dirs)
            continue            # 英语学科全量保留
        dates = sorted({d[:8] for d in ts_dirs}, reverse=True)
        kept = set(dates[:days])
        kept_dates[name] = kept
        for d in ts_dirs:
            if d[:8] not in kept:
                delete.append((os.path.join(sub, d), name))
    return delete, kept_dates, protected_ts


def _parse_img(img, scans_dir):
    """录入记录的存档路径 → (学科名, 批次时间戳)；解析不出 → (None, ts|None)。"""
    if not img:
        return None, None
    p = str(img)
    m = TS_RE.search(p)
    ts = m.group(0) if m else None
    if scans_dir:
        try:
            rel = os.path.relpath(p, scans_dir)
            if not rel.startswith(".."):
                parts = rel.split(os.sep)
                if len(parts) >= 2 and TS_RE.fullmatch(parts[1]):
                    return parts[0], parts[1]
        except ValueError:
            pass
    return None, ts


def cleanup_storage(scans_dir, debug_dir=None, subjects_dir=None,
                    days=3, keep_english=True, log=None):
    """按模块 docstring 规则执行清理，返回统计 dict（可读性日志经 log 回调）。"""
    delete, kept_dates, protected_ts = plan(scans_dir, days, keep_english)

    n_dirs = freed = 0
    for full, _sub in delete:
        try:
            freed += _dir_size(full)
            shutil.rmtree(full, ignore_errors=True)
            n_dirs += 1
        except OSError:
            continue

    # 调试图：英语批次时间戳豁免；其余按「全部学科保留日期的并集」
    n_dbg = 0
    kept_all = set().union(*kept_dates.values()) if kept_dates else set()
    if debug_dir and os.path.isdir(debug_dir):
        for d in os.listdir(debug_dir):
            if not TS_RE.fullmatch(d):
                continue
            if d in protected_ts or d[:8] in kept_all:
                continue
            full = os.path.join(debug_dir, d)
            if os.path.isdir(full):
                try:
                    freed += _dir_size(full)
                    shutil.rmtree(full, ignore_errors=True)
                    n_dbg += 1
                except OSError:
                    continue

    # 录入记录：英语学科 results.json 整个跳过；其余按本学科保留日期过滤
    n_rec = 0
    if subjects_dir and os.path.isdir(subjects_dir):
        for name in os.listdir(subjects_dir):
            if keep_english and "英语" in name:
                continue
            rp = os.path.join(subjects_dir, name, "results.json")
            if not os.path.isfile(rp):
                continue
            try:
                with open(rp, encoding="utf-8") as f:
                    d = json.load(f)
                recs = d.get("omr_results") or []
                kept = kept_dates.get(name)

                def _expired(r):
                    subj, ts = _parse_img(r.get("_img"), scans_dir)
                    if ts is None:
                        return False            # 解析不出：保守保留
                    if ts in protected_ts:
                        return False
                    if subj is None:
                        # 学科解析不出：按全部保留日期的并集兜底
                        return not (ts[:8] in kept_all)
                    if subj != name:
                        ref = kept_dates.get(subj)
                        return False if ref is None else ts[:8] not in ref
                    if kept is None:
                        return False            # 学科已无批次目录：不动
                    return ts[:8] not in kept

                keep_idx = [i for i, r in enumerate(recs) if not _expired(r)]
                if len(keep_idx) < len(recs):
                    n_rec += len(recs) - len(keep_idx)
                    d["omr_results"] = [recs[i] for i in keep_idx]
                    # v1.30.12：只删被删批次**对应的那几行**成绩表，其余保留。
                    # 旧写法 d["students"] = [] 把整份成绩表清空——3 条记录过期
                    # 就把 3 个人的成绩全抹了（模块 docstring 承诺的是「被删
                    # 批次的记录连同按它算出的成绩表一起清除」）。
                    # students[i] 与 omr_results[i] 按位置一一对应（存盘时同序
                    # 写出，见 gui._save_subject_state / 恢复时按位置回填 _omr）。
                    stus = d.get("students") or []
                    if len(stus) <= len(recs):
                        d["students"] = [stus[i] for i in keep_idx
                                         if i < len(stus)]
                    else:
                        # 长度对不上（异常存档）：按考号兜底匹配，认不出就清空
                        alive = {str(recs[i].get("student_no") or "")
                                 for i in keep_idx}
                        d["students"] = [s for s in stus
                                         if str(s.get("考号") or "") in alive]
                    # 人工改分（overrides 按考号存）里属于被删卡片的也一并清掉
                    ov = d.get("overrides")
                    if ov:
                        alive = {str(recs[i].get("student_no") or "")
                                 for i in keep_idx}
                        d["overrides"] = {k: v for k, v in ov.items()
                                         if str(k) in alive}
                    d["report_stats"] = None   # 统计按旧学生集算的，需重算
                    _write_json_atomic(rp, d)
            except Exception as e:
                # v1.30.12：不再静默吞掉——清理失败要能被看见（打包版无控制台）
                _log_exc("存储清理：读写 %s 失败" % rp, e)
                continue

    if log and (n_dirs or n_dbg or n_rec):
        log("存储清理：英语扫描全量保留；其它学科各保留最近 %d 个扫描日"
            "——删除 %d 个批次目录 + %d 个调试目录（约 %.0f MB），"
            "清除 %d 条过期录入记录"
            % (days, n_dirs, n_dbg, freed / 1048576.0, n_rec))
    return {"n_dirs": n_dirs, "n_dbg": n_dbg, "n_rec": n_rec,
            "freed": freed, "kept_dates": kept_dates,
            "protected_ts": protected_ts}
