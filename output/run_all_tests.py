# -*- coding: utf-8 -*-
"""全量回归跑批器：逐个跑 output/test_*.py + app.selftest，汇总 PASS/FAIL。

运行：python output/run_all_tests.py
"""
import glob
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
PY = sys.executable
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass
# 子进程默认按系统 ANSI(GBK) 编码 stdout，测试里的 ✓/▶ 会直接抛
# UnicodeEncodeError 变成假 FAIL；统一强制 UTF-8，读取端也按 UTF-8 解。
ENV = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1",
       "QT_QPA_PLATFORM": "offscreen"}


def run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace",
                          timeout=600, cwd=ROOT, env=ENV)


def tail_of(r):
    lines = [ln for ln in ((r.stdout or "") + (r.stderr or "")).strip()
             .splitlines() if ln.strip()]
    return (lines[-1] if lines else "")[:110]


TESTS = sorted(glob.glob("output/test_*.py"))
rows = []
for t in TESTS:
    try:
        r = run([PY, t])
        rows.append((t, r.returncode == 0, tail_of(r)))
    except subprocess.TimeoutExpired:
        rows.append((t, False, "TIMEOUT"))

# app.selftest
try:
    r = run([PY, "-m", "app.selftest"])
    rows.append(("app.selftest", r.returncode == 0, tail_of(r)))
except subprocess.TimeoutExpired:
    rows.append(("app.selftest", False, "TIMEOUT"))

n_ok = sum(1 for _, ok, _ in rows if ok)
for t, ok, tail in rows:
    print(("PASS " if ok else "FAIL ") + os.path.basename(t) + "  | " + tail)
print("-" * 60)
print(f"RESULT: PASS {n_ok}/{len(rows)}")
sys.exit(0 if n_ok == len(rows) else 1)
