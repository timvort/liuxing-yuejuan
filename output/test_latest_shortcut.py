# -*- coding: utf-8 -*-
"""回归：桌面快捷方式跑最新源码，且数据仍取 dist/流星阅卷/data。

跑法：
    venv-TIM-WORK/Scripts/python.exe output/test_latest_shortcut.py
"""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = os.path.join(ROOT, "venv-TIM-WORK", "Scripts", "python.exe")
DATA = os.path.join(ROOT, "dist", "流星阅卷", "data")
LNK = os.path.join(os.environ.get("USERPROFILE", ""), "Desktop",
                   "流星阅卷.lnk")

fails = []


def expect(ok, msg):
    print(("PASS  " if ok else "FAIL  ") + msg)
    if not ok:
        fails.append(msg)


expect(os.path.exists(os.path.join(ROOT, "run_latest.py")),
       "源码入口 run_latest.py 存在")

# 1) 快捷方式目标（缺 pylnk3 时跳过，不判 FAIL）
try:
    import pylnk3
    link = pylnk3.parse(LNK)
    target = (link.path or "").lower()
    args = link.arguments or ""
    expect(target.endswith("pythonw.exe"),
           f"快捷方式目标是 venv 的 pythonw.exe（实际 {link.path}）")
    expect("run_latest.py" in args,
           f"快捷方式参数带 run_latest.py（实际 {args}）")
    expect("流星阅卷.exe" not in target,
           "快捷方式不再直接指向打包 exe")
except ImportError:
    print("SKIP  未安装 pylnk3，跳过 .lnk 目标检查")
except Exception as e:
    expect(False, f"无法读取桌面快捷方式：{e}")

# 2) 源码模式确实把数据目录切到 dist，而不是源码空目录
code = (
    "import os,sys;sys.path.insert(0,%r);"
    "import run_latest;"
    "from app import config;"
    "print(config.PROJECT_ROOT)" % ROOT
)
r = subprocess.run([PY, "-c", code], cwd=ROOT, capture_output=True,
                   text=True, timeout=30)
got = (r.stdout or "").strip().splitlines()[-1] if r.stdout.strip() else ""
expect(os.path.normcase(got) == os.path.normcase(DATA),
       f"源码启动的数据目录 = dist/流星阅卷/data（实际 {got!r}）")

print()
if fails:
    print("FAIL %d 项" % len(fails))
    for f in fails:
        print("  - " + f)
    sys.exit(1)
print("ALL PASS")
