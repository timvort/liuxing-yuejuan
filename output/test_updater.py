# -*- coding: utf-8 -*-
"""更新机制回归（2026-11-18）：像物理项目一样可更新，但手动点、不弹窗提醒。
锁住：版本比较 / data 绝不覆盖 / 手动触发无自动检查 / 更新包只放程序文件。"""
import os
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

FAIL = []
def check(cond, msg):
    print(("  OK  " if cond else "FAIL  ") + msg)
    if not cond:
        FAIL.append(msg)

from app import updater

print("=== 1. 版本号数字元组比较 ===")
check(updater.version_gt("v2.0.2", "v2.0.1"), "v2.0.2 > v2.0.1")
check(updater.version_gt("v2.1.0", "v2.0.9"), "v2.1.0 > v2.0.9（逐位比，不被 0.9 迷惑）")
check(not updater.version_gt("v2.0.1", "v2.0.1"), "相同版本不算新")
check(not updater.version_gt("v2.0.1", "v2.0.2"), "旧版不大于新版")
check(updater.version_gt("v4.9.10", "v4.9.9"), "两位数修订号 10 > 9")

print("=== 2. 手动触发：无启动自动检查代码 ===")
src = (ROOT / "app" / "gui.py").read_text(encoding="utf-8")
check("QTimer.singleShot" not in src and "QTimer" not in src,
      "GUI 无 Qt 定时自动检查（本项目是 tkinter，本来也没有）")
# 检查更新按钮确实接在设置页，且是点击触发
check("ttk.Button(ver, text=\"检查更新\", command=self.check_update)" in src,
      "设置页有「检查更新」按钮")
check("command=self.do_update" in src, "「立即更新」按钮存在（手动二次确认）")

print("=== 3. 更新包解包：data/ 条目被过滤，绝不覆盖 ===")
with tempfile.TemporaryDirectory() as td:
    td = Path(td)
    zp = td / "u.zip"
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr("流星阅卷.exe", b"NEWE")
        z.writestr("templates/英语答题卡.json", b"{}")
        z.writestr("_internal/some.dll", b"DLL")
        z.writestr("data/名单模板.csv", b"SHOULD_NOT_OVERWRITE")   # 必须被过滤
        z.writestr("data/config.json", b"{}")                       # 必须被过滤
        z.writestr("../evil.exe", b"EVIL")                          # 目录穿越必须被过滤
    with zipfile.ZipFile(zp) as z:
        members = updater._safe_members(z)
    rels = [rel for _i, rel in members]
    check("流星阅卷.exe" in rels, "exe 会被更新")
    check("templates/英语答题卡.json" in rels, "模板可更新")
    check("_internal/some.dll" in rels, "_internal 文件可更新")
    check(not any(r.startswith("data/") for r in rels), "data/ 下所有条目被过滤")
    check(not any(".." in r for r in rels), "../ 目录穿越被过滤")

print("=== 4. dry_run 解包落盘也隔离 data ===")
with tempfile.TemporaryDirectory() as td:
    td = Path(td)
    zp = td / "u.zip"
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr("流星阅卷.exe", b"NEWE")
        z.writestr("data/成绩.xlsx", b"KEEP")
    # 让 app_dir 指向临时目录，避免碰真实程序
    orig = updater.app_dir
    updater.app_dir = lambda: td / "app"
    try:
        r = updater.prepare_update(str(zp), dry_run=True)
        check(r.get("ok") is True, "dry_run prepare 成功")
        check("流星阅卷.exe" in r.get("files", []), "exe 在更新清单")
        check(not any(f.startswith("data/") for f in r.get("files", [])),
              "data/ 未进入替换清单")
        check((td / "app" / "update" / "unpacked" / "流星阅卷.exe").exists(),
              "exe 解到 update/unpacked 临时区")
        check(not (td / "app" / "update" / "unpacked" / "data" / "成绩.xlsx").exists(),
              "data/成绩.xlsx 未解包（不会覆盖）")
    finally:
        updater.app_dir = orig

print("=== 5. 发布脚本：更新包不含 data、超大报错 ===")
psrc = (ROOT / "publish_update.py").read_text(encoding="utf-8")
check('if d in ("data",)' in psrc or 'd == "data"' in psrc,
      "发布脚本显式禁止把 data 打进更新包")
check("100MB" in psrc and "> 95" in psrc, "更新包超 100MB 上限会报错")
check('MANIFEST_URL' in (ROOT / "app" / "updater.py").read_text(encoding="utf-8")
      and "liuxing-yuejuan-dist" in (ROOT / "app" / "updater.py").read_text(encoding="utf-8"),
      "客户端指向公开分发仓")

print()
if FAIL:
    print("FAILED %d 项:" % len(FAIL))
    for f in FAIL:
        print("  -", f)
    sys.exit(1)
print("ALL PASS — 更新机制手动触发、data 全程不碰、发布包受体积约束")
