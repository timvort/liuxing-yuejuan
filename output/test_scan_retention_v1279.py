# -*- coding: utf-8 -*-
"""v1.27.9 回归：扫描存档保留策略（app/storage.py）。

规则（2026-10-29 用户定版）：
- 英语学科全量保留（OCR 样本收集期），其它学科保留最近 N 个【扫描日】；
- 不按当前时间往前推：9 月的批次只要还在「最近 3 个扫描日」内就保留；
- 调试图/录入记录跟随同一策略；英语的调试图与记录不动。

运行：venv-TIM-WORK/Scripts/python.exe output/test_scan_retention_v1279.py
"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.storage import cleanup_storage, plan

PASS = []


def mk(path):
    os.makedirs(path, exist_ok=True)
    return path


def batch(root, sub, ts, n_img=2):
    d = mk(os.path.join(root, "scans", sub, ts))
    for i in range(1, n_img + 1):
        open(os.path.join(d, "page_%03d.jpg" % i), "w").write("x" * 1024)
    json.dump({"pages": n_img}, open(os.path.join(d, "done.json"), "w"))
    return d


def test_recent_scan_days_not_wallclock():
    """核心：保留「最近 3 个扫描日」，9 月旧批次在列内必须活下来。"""
    root = mk(os.path.join(tempfile.mkdtemp(), "data"))
    for ts in ("20260901_090000", "20260915_100000", "20261020_090000",
               "20261028_090000", "20261029_100000"):
        batch(root, "物理", ts)
    delete, kept, _ = plan(os.path.join(root, "scans"), days=3)
    kept_dirs = [os.path.basename(p) for p, s in delete if s == "物理"]
    assert kept_dirs == ["20260901_090000", "20260915_100000"], kept_dirs
    assert kept["物理"] == {"20261020", "20261028", "20261029"}, kept
    print("PASS  按扫描日保留：删 9/01、9/15，保 10/20（已超 3 天墙钟但属最近 3 个扫描日）")


def test_english_kept_and_misc_untouched():
    """英语批次（再老也留）+ 非时间戳目录（英语模板等）不动。"""
    root = mk(os.path.join(tempfile.mkdtemp(), "data"))
    old_en = batch(root, "英语", "20260601_090000")
    tpl = mk(os.path.join(root, "scans", "英语模板"))
    open(os.path.join(tpl, "side1.jpg"), "w").write("x")
    misc = mk(os.path.join(root, "scans", "物理", "sub_crops"))
    open(os.path.join(misc, "a.png"), "w").write("x")
    res = cleanup_storage(scans_dir=os.path.join(root, "scans"),
                          debug_dir=os.path.join(root, "debug"),
                          subjects_dir=os.path.join(root, "subjects"),
                          days=3, keep_english=True)
    assert os.path.isdir(old_en), "英语旧批次被删"
    assert os.path.isfile(os.path.join(tpl, "side1.jpg"))
    assert os.path.isfile(os.path.join(misc, "a.png"))
    assert "20260601_090000" in res["protected_ts"]
    print("PASS  英语全量保留；英语模板/非批次目录不动")


def test_debug_and_records_follow():
    """调试图与录入记录跟随：英语批次调试图保留，被删批次记录清除。"""
    root = mk(os.path.join(tempfile.mkdtemp(), "data"))
    batch(root, "英语", "20260601_090000")
    batch(root, "物理", "20260901_090000")     # 将被删（第 4 老的扫描日）
    batch(root, "物理", "20261029_100000")
    batch(root, "物理", "20261028_090000")
    batch(root, "物理", "20261020_090000")
    dbg = mk(os.path.join(root, "debug"))
    for ts in ("20260601_090000", "20260901_090000", "20261020_090000"):
        mk(os.path.join(dbg, ts))
    subs = mk(os.path.join(root, "subjects"))
    phys = os.path.join(subs, "物理")
    mk(phys)
    img = lambda ts: os.path.join(root, "scans", "物理", ts, "page_001.jpg")
    json.dump({
        "omr_results": [
            {"student_no": "1", "_img": img("20260901_090000")},
            {"student_no": "2", "_img": img("20261020_090000")},
            {"student_no": "3", "_img": "D:\\别处\\图.jpg"},   # 解析不出：保守保留
        ],
        "students": [{"x": 1}], "report_stats": {"a": 1},
    }, open(os.path.join(phys, "results.json"), "w", encoding="utf-8"))
    en = os.path.join(subs, "英语")
    mk(en)
    en_img = os.path.join(root, "scans", "英语", "20260601_090000", "page_001.jpg")
    json.dump({"omr_results": [{"student_no": "9", "_img": en_img}],
               "students": [{"y": 2}]},
              open(os.path.join(en, "results.json"), "w", encoding="utf-8"))

    cleanup_storage(scans_dir=os.path.join(root, "scans"),
                    debug_dir=dbg, subjects_dir=subs,
                    days=3, keep_english=True)
    # 调试图：英语的留、被删批次的删、保留日内的留
    assert os.path.isdir(os.path.join(dbg, "20260601_090000"))
    assert not os.path.exists(os.path.join(dbg, "20260901_090000"))
    assert os.path.isdir(os.path.join(dbg, "20261020_090000"))
    # 物理记录：过期清、保留日留、解析不出的留；成绩表作废
    d = json.load(open(os.path.join(phys, "results.json"), encoding="utf-8"))
    nos = [r["student_no"] for r in d["omr_results"]]
    assert nos == ["2", "3"], nos
    assert d["students"] == [] and d["report_stats"] is None
    # 英语记录整档不动
    e = json.load(open(os.path.join(en, "results.json"), encoding="utf-8"))
    assert len(e["omr_results"]) == 1 and e["students"] == [{"y": 2}]
    print("PASS  调试图/录入记录跟随策略；英语调试图与记录不动")


def test_flag_off_restores_uniform():
    """keep_english_scans=false：英语恢复统一「最近 N 个扫描日」策略。"""
    root = mk(os.path.join(tempfile.mkdtemp(), "data"))
    for ts in ("20260501_090000", "20260601_090000", "20261025_090000",
               "20261029_100000"):
        batch(root, "英语", ts)
    res = cleanup_storage(scans_dir=os.path.join(root, "scans"),
                          debug_dir=os.path.join(root, "debug"),
                          subjects_dir=os.path.join(root, "subjects"),
                          days=3, keep_english=False)
    assert res["protected_ts"] == set()
    # 4 个扫描日只留最近 3 个：删 5/01；6/01 虽是两个月前，但属
    # 「最近 3 个扫描日」——照样保留（不按当前时间往前推）
    assert not os.path.exists(
        os.path.join(root, "scans", "英语", "20260501_090000"))
    for ts in ("20260601_090000", "20261025_090000", "20261029_100000"):
        assert os.path.isdir(os.path.join(root, "scans", "英语", ts)), ts
    print("PASS  开关关闭后英语与其它学科同规则（适配完成后可用）")


if __name__ == "__main__":
    test_recent_scan_days_not_wallclock()
    test_english_kept_and_misc_untouched()
    test_debug_and_records_follow()
    test_flag_off_restores_uniform()
    print("\n4/4 passed")
