# -*- coding: utf-8 -*-
"""trae_selfcheck.py — 一键自检（供人工 / AI 工具复核）。

用法：python output/trae_selfcheck.py          （全量，约 3~6 分钟）
     python output/trae_selfcheck.py --quick   （只跑静态检查与关键回归，约 1 分钟）

v1.30.12 重写
-------------
原先这个脚本把「版本号 = 1.30.5」「模板 MD5 = 某常量」「49 页 A/B 变化
16/7/7」「归类 28/2」全写死，产品每迭代一次就整体失效——实测 FAIL 11/19，
其中大部分是**脚手架过期**（旧模板名 `通用答题卡.json` 早已改名、批次按
保留策略轮换后不存在、文档搬了家），不是产品坏了。

现在改成两类检查：
  1) 静态检查（快、不依赖外部数据）：版本号、模板完整性、模块可导入、
     判分不变量、文档索引；
  2) 动态检查：跑 output/run_all_tests.py 全量回归并汇总。

缺数据时如实说明「跳过 + 为什么」，不再「假装跑过」。

输出格式沿用：每项 [PASS]/[FAIL]，最后一行机器可读总结
    RESULT: PASS x/y
"""
import glob
import hashlib
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "output"))

RESULTS = []
EXTRA_RESULTS = []
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

# 子进程默认按系统 ANSI(GBK) 输出，测试里的 ✓/✅ 会让读取端抛
# UnicodeDecodeError，把「实际通过」报成 FAIL（2026-11-26 实测）。
SP_ENV = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1",
          "QT_QPA_PLATFORM": "offscreen"}


def sprun(cmd, timeout=600):
    return subprocess.run(cmd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace",
                          timeout=timeout, cwd=ROOT, env=SP_ENV)


def check(name, fn):
    try:
        detail = fn()
        RESULTS.append((name, True, detail))
        print(f"[PASS] {name}" + (f" —— {detail}" if detail else ""))
    except Exception as e:
        RESULTS.append((name, False, str(e)))
        print(f"[FAIL] {name} —— {e}")


def check_extra(name, fn):
    """追加检查：证据照打，但 RESULT 总结行只按主项算（保持旧格式兼容）。"""
    try:
        detail = fn()
        EXTRA_RESULTS.append((name, True, detail))
        print(f"[PASS][追加] {name}" + (f" —— {detail}" if detail else ""))
    except Exception as e:
        EXTRA_RESULTS.append((name, False, str(e)))
        print(f"[FAIL][追加] {name} —— {e}")


# ---------------------------------------------------------------- 静态检查

def c_version():
    """版本号：不低于 v1.30.13 下限，且 BUILD_DATE 格式正确。

    用「≥ 下限」而不是「== 某个数」：产品每修一次 bug 就要递增版本号，
    写死会让这条自检每次迭代都红。
    """
    from vutil import v_at_least
    from app import __version__, BUILD_DATE
    assert v_at_least(__version__, "1.30.13"), \
        f"__version__={__version__}，应 ≥ 1.30.13"
    assert len(BUILD_DATE) == 10 and BUILD_DATE[4] == "-" and BUILD_DATE[7] == "-", \
        f"BUILD_DATE={BUILD_DATE!r}，应为 YYYY-MM-DD"
    return f"app/__init__.py = {__version__} ({BUILD_DATE})"


def c_templates():
    """三个答题卡模板：存在、必需键齐全、计分方案结构正常。

    不比 MD5 常量——模板会随标定调整变，写死 MD5 只会制造假失败。
    """
    import copy
    names = ["通用课时练习卡.json", "物理课时练习卡.json", "英语答题卡.json"]
    info = []
    for n in names:
        p = os.path.join("templates", n)
        assert os.path.isfile(p), f"缺模板 templates/{n}"
        d = json.load(open(p, encoding="utf-8"))
        for key in ("grids", "score_scheme"):
            assert key in d, f"{n} 缺 {key}"
        scheme = d["score_scheme"]
        for key in ("objective_points", "subjective_max", "objective_per_question"):
            assert key in scheme, f"{n}.score_scheme 缺 {key}"
        q = sum(int(b.get("rows", 0)) for b in
                (d["grids"].get("choices") if isinstance(
                    d["grids"].get("choices"), list)
                 else ([d["grids"]["choices"]] if d["grids"].get("choices") else [])))
        info.append(f"{n.replace('.json', '')}={q}题")
    # dist 便携包里的模板应与仓库内一致（有 dist 时才查）
    dist_dir = os.path.join("dist", "流星阅卷", "data", "templates")
    if os.path.isdir(dist_dir):
        h = lambda p: hashlib.md5(open(p, "rb").read()).hexdigest().upper()
        for n in names:
            a = os.path.join("templates", n)
            b = os.path.join(dist_dir, n)
            if os.path.isfile(b):
                assert h(a) == h(b), f"templates/{n} 与 dist 副本 MD5 不一致"
    return "、".join(info)


def c_modules():
    """app.* 全部可导入（打包漏文件/语法错误会在这里暴露）。"""
    import importlib
    names = sorted(os.path.basename(f)[:-3] for f in glob.glob("app/*.py")
                   if not os.path.basename(f).startswith("__"))
    bad = []
    for n in names:
        try:
            importlib.import_module("app." + n)
        except Exception as e:
            bad.append(f"{n}: {e}")
    assert not bad, "模块导入失败：" + "；".join(bad)
    return f"{len(names)} 个模块全部可导入"


def c_grading_invariants():
    """判分不变量：满分与判分同源、手动纠正优先、分数段只有一套算法。

    这三条是 v1.30.12 修完的三个核心口径，锁在这里防止以后被改回去。
    """
    from app import grading

    # ① 满分与 objective_score 同源
    tpl = {"score_scheme": {"objective_per_question": 1.0,
                            "objective_points": {"1": 3.0}}}
    key = {"1": "A", "2": "B"}
    opts = {1: "A", 2: "B"}
    got, _ = grading.objective_score(opts, key, tpl)
    full = grading.objective_full_score(key, tpl, {})
    assert abs(got - full) < 1e-9, \
        f"全对实得 {got} ≠ 满分 {full}（满分必须与判分同源）"

    # ② 用户手动设置的满分压过一切
    st = grading.class_stats(
        [{"考号": "1", "姓名": "a", "缺考": False, "客观分": 50,
          "主观分": 0, "总分": 50}],
        full_score=95.0, stats_cfg={"full_score": 135.0})
    assert st["满分"] == 135.0, f"手动满分被忽略（得到 {st['满分']}）"

    # ③ 分数段：Excel / PDF 两侧逐段一致（同一份算法）
    scores = [135, 120, 118, 100, 95, 60]
    bins = grading._score_bins(scores, 135)
    segs = grading._score_segments(scores, 135)
    assert [f"{k}:{v}人" for k, v in bins.items()] == list(segs), \
        f"Excel/PDF 分数段不一致：{bins} vs {segs}"

    # ④ 判不出满分时不再拿最高分冒充满分
    st2 = grading.class_stats(
        [{"考号": "1", "姓名": "a", "缺考": False, "客观分": 60,
          "主观分": 0, "总分": 60}],
        full_score=None, stats_cfg={})
    assert st2["满分"] is None, f"仍拿最高分当满分（{st2['满分']}）"
    return "满分同源 / 手动优先 / 分数段单一口径 / 不冒充满分"


def c_docs_index():
    """文档索引：docs/ 结构在位，根目录不再堆历史版本文档。"""
    for p in ("docs/README.md", "docs/架构与数据流.md", "docs/history"):
        assert os.path.exists(p), f"缺 {p}"
    hist = len(glob.glob("docs/history/*"))
    loose = [f for f in glob.glob("*.md")
             if not f.startswith("README")]
    assert not loose, f"根目录还有散落的版本文档：{loose}"
    # 面向使用者的两份必须留在根目录（程序内按钮直接按路径打开）
    for p in ("使用说明.txt", "更新说明.txt"):
        assert os.path.isfile(p), f"缺根目录 {p}（程序内按钮按路径打开它）"
    return f"history/ 归档 {hist} 份，根目录无散落版本文档"


def c_selftest():
    """无扫描仪自检：合成卡 → 识别 → 算分 → 校验。"""
    r = sprun([sys.executable, "-m", "app.selftest"])
    out = (r.stdout or "") + (r.stderr or "")
    assert r.returncode == 0 and "自检通过" in out, \
        f"rc={r.returncode}，输出尾部：{out[-200:]}"
    return "合成卡识别/算分/纠偏全部正常"


def c_regression_all():
    """全量回归：output/run_all_tests.py（47 个脚本 + selftest）。"""
    r = sprun([sys.executable, "output/run_all_tests.py"], timeout=3600)
    out = (r.stdout or "") + (r.stderr or "")
    line = [ln for ln in out.splitlines() if ln.startswith("RESULT:")]
    assert r.returncode == 0 and line, \
        f"rc={r.returncode}；失败项：" + "；".join(
            ln for ln in out.splitlines() if ln.startswith("FAIL"))
    return line[-1].strip()


def c_new_fixes():
    """v1.30.12 本轮修复的专项验证（满分链 / storage 裁剪 / 合并语义）。"""
    for f in ("output/verify_fix1.py", "output/verify_fix2.py"):
        r = sprun([sys.executable, f])
        out = (r.stdout or "") + (r.stderr or "")
        assert r.returncode == 0, f"{f} 失败：" + out[-300:]
    return "verify_fix1 / verify_fix2 全通过"


def c_ocr_clf():
    """v1.30.13 英语 OCR 链路专项（采集几何 / 特征同源 / 分类器 / 打包接线）。

    缺样本时跳过（还没采集过英语扫描件不算失败）——样本是数据不是代码。
    """
    r = sprun([sys.executable, "output/test_ocr_v13013.py"], timeout=900)
    out = (r.stdout or "") + (r.stderr or "")
    if "SKIP" in out and r.returncode == 0:
        return "英语 OCR 链路：样本未就绪，跳过"
    assert r.returncode == 0, "test_ocr_v13013.py 失败：" + out[-400:]
    return "英语 OCR 链路（采集/特征/分类器/打包）全通过"


def main():
    quick = "--quick" in sys.argv
    print(f"== 流星阅卷 v1.30.13 复核自检（{'quick' if quick else 'full'}）==")

    check("版本号与构建日期", c_version)
    check("答题卡模板完整性", c_templates)
    check("模块可导入", c_modules)
    check("判分不变量", c_grading_invariants)
    check("文档索引", c_docs_index)
    check("回归 selftest", c_selftest)
    check_extra("v1.30.12 专项验证", c_new_fixes)
    check_extra("v1.30.13 英语OCR链路专项", c_ocr_clf)
    if not quick:
        check("全量回归（脚本自动发现 + selftest）", c_regression_all)

    ok = sum(1 for _, p, _ in RESULTS if p)
    extra_ok = sum(1 for _, p, _ in EXTRA_RESULTS if p)
    print("\n各检查项：")
    for name, p, d in RESULTS:
        print(f"  {'PASS' if p else 'FAIL'}  {name}")
    if EXTRA_RESULTS:
        print("追加检查（不计入上面主项）：")
        for name, p, d in EXTRA_RESULTS:
            print(f"  {'PASS' if p else 'FAIL'}  {name}")
    print(f"\nRESULT: {'PASS' if ok == len(RESULTS) else 'FAIL'} {ok}/{len(RESULTS)}")
    if EXTRA_RESULTS:
        print(f"追加项: {'PASS' if extra_ok == len(EXTRA_RESULTS) else 'FAIL'} "
              f"{extra_ok}/{len(EXTRA_RESULTS)}")
    good = ok == len(RESULTS) and extra_ok == len(EXTRA_RESULTS)
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
