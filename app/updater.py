# -*- coding: utf-8 -*-
"""手动更新：设置页点「检查更新」→ 拉公开分发仓版本清单 → 有新版则下载更新包
→ 生成替换脚本 → 软件退出后由脚本覆盖程序文件并自动重启。

与「物理自动阅卷」的区别（用户 2026-11-18 要求）：
  * 只在设置页手动点按钮触发，**不自动检查、不弹窗提醒**；
  * 本程序是「文件夹式」（exe + _internal + templates + data），不是单 exe，
    故替换脚本按清单逐项覆盖程序文件，但**绝不动 data/**（名单/成绩/模板/
    配置/画像库全在里面）；更新包默认只放变化的文件（通常是 exe，约 10MB），
    不重复下发 271MB 的 _internal。

分发仓（公开，仅含发布包 zip 与 latest.json；不含代码/学生数据/密钥）：
  https://gitee.com/timvort/liuxing-yuejuan-dist
代码仓 liuxing-yuejuan 保持私有。
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

MANIFEST_URL = "https://gitee.com/timvort/liuxing-yuejuan-dist/raw/master/latest.json"
UPDATE_DIR_NAME = "update"
EXE_NAME = "流星阅卷.exe"
# data/ 下的东西（名单/成绩/配置/模板/画像/扫描图）绝不覆盖——替换脚本以此为准。
PROTECTED_TOP = ("data",)


def _vkey(v):
    """版本号 → 数字元组（v2.0.1 → (2,0,1)），逐位比；解析不出按 (0,)。"""
    nums = tuple(int(x) for x in re.findall(r"\d+", str(v) or ""))
    return nums or (0,)


def version_gt(a, b):
    return _vkey(a) > _vkey(b)


def current_version():
    from . import __version__
    return __version__


def fetch_manifest(timeout=15):
    req = urllib.request.Request(MANIFEST_URL, headers={
        "User-Agent": "LiuxingYuejuan-Updater",
        "Cache-Control": "no-cache",  # Gitee raw 有 CDN 缓存，强制回源
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def check_update(timeout=15):
    """只由用户点按钮时调用。返回 dict(ok/newer/latest/notes/zip/current)。
    任何网络异常转成 ok=False——手动检查失败只在该页显示一行字，不打断。"""
    cur = current_version()
    try:
        m = fetch_manifest(timeout=timeout)
    except Exception as e:
        return {"ok": False, "error": "检查更新失败（离线或清单不可达）：%s" % e,
                "current": cur}
    latest = str(m.get("version") or "").strip()
    if not latest:
        return {"ok": False, "error": "清单格式错误（缺 version）", "current": cur}
    return {"ok": True, "current": cur, "latest": latest,
            "newer": version_gt(latest, cur),
            "notes": str(m.get("notes") or ""),
            "zip": str(m.get("zip") or ""),
            "checked_at": time.strftime("%Y-%m-%d %H:%M:%S")}


def is_frozen():
    return bool(getattr(sys, "frozen", False))


def app_dir():
    """程序根目录：打包时是 exe 所在目录；源码模式为可写临时目录。"""
    if is_frozen():
        return Path(sys.executable).parent
    # 源码模式仅供测试替换逻辑，用项目根的 _update_smoke 目录，不碰真实程序。
    return Path(__file__).resolve().parent.parent / "_update_smoke"


def update_dir():
    return app_dir() / UPDATE_DIR_NAME


def _safe_members(z):
    """列出 zip 里要覆盖的条目（相对路径），过滤掉绝对路径/../越界/受保护 data/。"""
    out = []
    for info in z.infolist():
        name = info.filename.replace("\\", "/")
        if not name or name.endswith("/"):
            continue                       # 目录条目由 copy 时按需创建
        parts = [p for p in name.split("/") if p not in ("", ".")]
        if any(p == ".." for p in parts):
            continue                       # 防目录穿越
        if parts and parts[0] in PROTECTED_TOP:
            continue                       # 绝不覆盖 data/
        out.append((info, "/".join(parts)))
    return out


def prepare_update(zip_path, dry_run=False):
    """校验更新包、解出待覆盖文件、生成替换脚本。不执行替换（等程序退出后由 bat 做）。"""
    if not is_frozen() and not dry_run:
        return {"ok": False, "error":
                "当前以源码方式运行，不支持自更新；请用 git pull 更新源码"}
    root = app_dir()
    udir = update_dir()
    udir.mkdir(parents=True, exist_ok=True)
    unpack = udir / "unpacked"
    if unpack.exists():
        shutil.rmtree(unpack, ignore_errors=True)
    unpack.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(zip_path) as z:
            members = _safe_members(z)
            if not members:
                return {"ok": False, "error": "更新包里没有可更新的文件"}
            if not any(os.path.basename(rel) == EXE_NAME for _i, rel in members):
                return {"ok": False, "error": "更新包里没有 %s" % EXE_NAME}
            for info, rel in members:
                dst = unpack / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                with z.open(info) as src, open(dst, "wb") as f:
                    shutil.copyfileobj(src, f)
            files = [rel for _i, rel in members]
    except zipfile.BadZipFile:
        return {"ok": False, "error": "下载的包已损坏，请重试更新"}
    if dry_run:
        return {"ok": True, "dry_run": True, "files": files, "unpack": str(unpack)}

    exe = root / EXE_NAME
    # 替换脚本：逐项 copy。exe 单独重试 10 次（等本进程退出解锁），其它文件 copy 一次。
    # GBK+CRLF：中文路径在 cmd（cp936）按 ANSI 解析。
    bat = root / "更新程序.bat"
    fail_note = root / "更新失败.txt"
    lines = [
        "@echo off\r\n",
        "title Updating LiuxingYuejuan\r\n",
        "set TRY=0\r\n",
        'if exist "%s" del "%s"\r\n' % (fail_note, fail_note),
        ":retry\r\n",
        "%SystemRoot%\\System32\\ping.exe -n 3 127.0.0.1 >nul\r\n",
        'copy /y "%s" "%s"\r\n' % (unpack / EXE_NAME, exe),
        "if not errorlevel 1 goto replaced\r\n",
        "set /a TRY+=1\r\n",
        "if %TRY% geq 10 goto failed\r\n",
        "goto retry\r\n",
        ":failed\r\n",
        '>"%s" echo 更新失败：等待 20 秒后仍无法替换 %s。\r\n' % (fail_note, EXE_NAME),
        '>>"%s" echo 处理：关闭所有 流星阅卷 窗口后双击本目录「更新程序.bat」重试。\r\n' % fail_note,
        "exit /b 1\r\n",
        ":replaced\r\n",
    ]
    for rel in files:
        if os.path.basename(rel) == EXE_NAME:
            continue                       # exe 上面已替换
        src = unpack / rel
        dst = root / rel
        lines.append('if not exist "%s" md "%s"\r\n' % (dst.parent, dst.parent))
        lines.append('copy /y "%s" "%s" >nul\r\n' % (src, dst))
    lines += [
        'start "" "%s"\r\n' % exe,
        'rmdir /s /q "%s"\r\n' % udir,
        'del "%~f0"\r\n',
    ]
    bat.write_text("".join(lines), encoding="gbk", errors="ignore")
    return {"ok": True, "bat": str(bat), "files": files, "exe": str(exe)}


def download_and_prepare(zip_url=None, timeout=600, dry_run=False):
    """检查更新（或直接用给定 URL）→ 下载 → prepare_update。"""
    if not zip_url:
        info = check_update(timeout=30)
        if not info.get("ok"):
            return info
        if not info.get("newer"):
            return {"ok": False, "error": "已是最新版本（v%s）" % info["current"],
                    "up_to_date": True}
        zip_url = info.get("zip") or ""
        if not zip_url:
            return {"ok": False, "error": "清单缺少下载地址"}
    udir = update_dir()
    udir.mkdir(parents=True, exist_ok=True)
    zip_path = udir / "update.zip"
    req = urllib.request.Request(zip_url, headers={
        "User-Agent": "LiuxingYuejuan-Updater", "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=timeout) as r, open(zip_path, "wb") as f:
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
    return prepare_update(str(zip_path), dry_run=dry_run)


def run_update_bat(bat_path):
    """隐藏窗口运行替换脚本（脚本等 2 秒再替换，本程序先退出）。"""
    subprocess.Popen(
        ["cmd", "/c", bat_path],
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        cwd=str(Path(bat_path).parent))


def manual_update_from_zip(zip_path):
    """离线更新：把本地更新包拷进来后，用它直接 prepare（仍需点「完成更新」触发 bat）。"""
    if not os.path.exists(zip_path):
        return {"ok": False, "error": "找不到更新包：%s" % zip_path}
    return prepare_update(zip_path)
