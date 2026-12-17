# -*- coding: utf-8 -*-
"""一键发布更新：打最新 exe → 组装「仅程序文件」更新包 → 上传公开分发仓
→ 写 latest.json。已装用户到「设置」页点「检查更新」即可手动升级。

设计要点（用户 2026-11-18 要求：像物理自动阅卷一样更新，但手动点、不弹窗）：
  * 更新包**只含 exe**（约 10MB，代码改动全在 exe 内嵌的 PYZ 里），不含
    271MB 的 _internal 与任何 data/——既绕开 Gitee 单附件 100MB 限制，下载又快；
  * 若某次改了 dependencies/模型（_internal 变化）或模板，用命令行参数指定：
        python publish_update.py --include _internal templates
    程序会把这些目录也打进更新包（_internal 约 271MB，Gitee 单附件上限
    100MB，超限时脚本会明确报错并提示拆分/改走完整包）。
  * 分发仓公开，只放更新包 zip 与 latest.json；OWNER 用环境变量 GITEE_OWNER 指定。

用法：python publish_update.py [--include 目录名 ...] [--notes "说明"] [--no-build]
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import uuid
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

DIST_REPO = "liuxing-yuejuan-dist"
OWNER = os.environ.get("GITEE_OWNER") or "your-gitee-name"
EXE_NAME = "流星阅卷.exe"


def gitee_token():
    for line in open(os.path.expanduser("~/.git-credentials"), encoding="utf-8", errors="ignore"):
        if "gitee.com" in line:
            m = __import__("re").search(r"https://([^:]+):([^@]+)@gitee\.com", line)
            if m:
                return m.group(2)
    raise SystemExit("未找到 Gitee 凭据（~/.git-credentials）")


def gitee(path, form=None, method=None):
    token = gitee_token()
    url = "https://gitee.com/api/v5" + path
    data = None
    if form is not None:
        f = dict(form); f["access_token"] = token
        data = urllib.parse.urlencode(f).encode()
    else:
        url += ("&" if "?" in path else "?") + "access_token=" + token
    req = urllib.request.Request(url, data=data, method=method or ("POST" if form is not None else "GET"))
    return json.load(urllib.request.urlopen(req, timeout=120))


def ensure_dist_repo():
    try:
        r = gitee(f"/repos/{OWNER}/{DIST_REPO}")
    except Exception:
        print("创建公开分发仓库 …")
        gitee("/user/repos", {"name": DIST_REPO, "private": "false", "auto_init": "true",
              "description": "流星阅卷 发布分发（仅 exe 更新包与版本清单）"})
        time.sleep(3)
        r = gitee(f"/repos/{OWNER}/{DIST_REPO}")
    if r.get("private"):
        tok = gitee_token()
        data = urllib.parse.urlencode({"private": "false", "name": DIST_REPO}).encode()
        req = urllib.request.Request(
            f"https://gitee.com/api/v5/repos/{OWNER}/{DIST_REPO}?access_token={tok}",
            data=data, method="PATCH",
            headers={"Content-Type": "application/x-www-form-urlencoded"})
        urllib.request.urlopen(req, timeout=30)
        print("分发仓库已改为公开")
    else:
        print("分发仓库已存在（公开）")


def build_exe():
    """走项目已验证的 build_exe.py（自带数据备份/还原），返回 dist 下 exe。"""
    from app import __version__
    exe = ROOT / "dist" / "流星阅卷" / EXE_NAME
    if not exe.exists():
        raise SystemExit("找不到 dist/流星阅卷/%s，请先跑 build_exe.py" % EXE_NAME)
    print("使用现有打包产物 %s（%s，%.1fMB）" % (
        exe, __version__, exe.stat().st_size / 1048576))
    return exe


def make_update_zip(ver, exe_path, include):
    """组装更新包：exe 必带；include 指定的目录按需加入；data 永远排除。"""
    zip_path = ROOT / ("流星阅卷_更新包_v%s.zip" % ver)
    items = [(exe_path, EXE_NAME)]
    for d in include:
        if d in ("data",) or d.lower().startswith(".."):
            raise SystemExit("禁止把 %s 打进更新包（用户数据不能覆盖）" % d)
        src = ROOT / "dist" / "流星阅卷" / d
        if not src.exists():
            raise SystemExit("要包含的目录不存在：%s" % src)
        for f in sorted(src.rglob("*")):
            if f.is_file():
                items.append((f, str(Path(d) / f.relative_to(src))))
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for src, rel in items:
            z.write(str(src), rel.replace("\\", "/"))
    mb = zip_path.stat().st_size / 1048576
    print("更新包：%s（%.1fMB，%d 个文件）" % (zip_path.name, mb, len(items)))
    if mb > 95:
        raise SystemExit("更新包 %.1fMB 超过 Gitee 单附件 100MB 上限；"
                         "请去掉 _internal 或拆分发布" % mb)
    return zip_path


def unique_asset_name(ver, existing_names):
    base = "LiuxingYuejuan_v%s.zip" % ver
    names = set(existing_names or [])
    if base not in names:
        return base
    n = 2
    while ("LiuxingYuejuan_v%s-r%d.zip" % (ver, n)) in names:
        n += 1
    return "LiuxingYuejuan_v%s-r%d.zip" % (ver, n)


def upload_release_asset(ver, zip_src: Path):
    token = gitee_token()
    try:
        rel = gitee(f"/repos/{OWNER}/{DIST_REPO}/releases/tags/v{ver}")
    except Exception:
        rel = None
    if not isinstance(rel, dict) or not rel.get("id"):
        rel = gitee(f"/repos/{OWNER}/{DIST_REPO}/releases",
                    {"tag_name": f"v{ver}", "name": f"v{ver}",
                     "target_commitish": "master", "body": f"流星阅卷 更新包 v{ver}"})
    rid = rel["id"]
    fn = zip_src.name
    boundary = uuid.uuid4().hex
    body = (f'--{boundary}\r\n'
            f'Content-Disposition: form-data; name="file"; filename="{fn}"\r\n'
            f'Content-Type: application/zip\r\n\r\n').encode() + \
        zip_src.read_bytes() + f'\r\n--{boundary}--\r\n'.encode()
    print("上传 %s（%.1fMB，视网速可能要几分钟）……" % (fn, zip_src.stat().st_size / 1048576))
    req = urllib.request.Request(
        f"https://gitee.com/api/v5/repos/{OWNER}/{DIST_REPO}/releases/"
        f"{rid}/attach_files?access_token={token}",
        data=body, method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    urllib.request.urlopen(req, timeout=1800)
    rel = gitee(f"/repos/{OWNER}/{DIST_REPO}/releases/tags/v{ver}")
    assets = rel.get("assets") or rel.get("release_assets") or []
    dl = next((a.get("browser_download_url") for a in assets
               if fn in (a.get("name") or a.get("path") or "")), None)
    if not dl:
        raise SystemExit(f"附件上传后未取到下载地址（release {rid}）")
    return dl


def push_latest_json(manifest: dict):
    token = gitee_token()
    tmp = Path(__import__("tempfile").mkdtemp(prefix="liuxing_distjson_"))
    try:
        url = f"https://{OWNER}:{token}@gitee.com/{OWNER}/{DIST_REPO}.git"
        subprocess.run(["git", "-c", "credential.helper=", "clone", url, str(tmp)],
                       check=True, capture_output=True)
        (tmp / "latest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        ident = ["git", "-c", f"user.name={OWNER}", "-c", "user.email=dist@noreply.gitee.com"]
        subprocess.run(ident + ["add", "-A"], cwd=str(tmp), check=True, capture_output=True)
        cp = subprocess.run(ident + ["commit", "-m", "update latest.json"],
                            cwd=str(tmp), capture_output=True, text=True)
        if cp.returncode != 0 and "nothing to commit" not in (cp.stdout + cp.stderr):
            raise SystemExit("commit 失败：" + cp.stderr[:200])
        subprocess.run(["git", "-c", "credential.helper=", "push", "origin", "master"],
                       cwd=str(tmp), check=True, capture_output=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--include", nargs="*", default=[],
                    help="额外打进更新包的目录（如 templates _internal）；data 禁止")
    ap.add_argument("--notes", default="", help="更新说明（缺省取最近一次 git 提交信息）")
    ap.add_argument("--no-build", action="store_true", help="不重新打包，直接用现有 dist exe")
    args = ap.parse_args()

    from app import __version__
    ver = __version__.lstrip("v")
    if not args.no_build:
        print("== 打包最新 exe ==")
        subprocess.run([sys.executable, "build_exe.py"], cwd=str(ROOT), check=True)
    exe = build_exe()
    print("== 组装更新包 ==")
    zip_path = make_update_zip(ver, exe, args.include)
    print("== 上传公开分发仓 ==")
    ensure_dist_repo()
    try:
        rel = gitee(f"/repos/{OWNER}/{DIST_REPO}/releases/tags/v{ver}")
    except Exception:
        rel = None
    rel = rel if isinstance(rel, dict) else {}
    existing = [a.get("name") for a in (rel.get("assets") or rel.get("release_assets") or [])]
    final_name = unique_asset_name(ver, existing)
    if final_name != zip_path.name:
        zip_path = zip_path.rename(zip_path.with_name(final_name))
        print("同版本重发：附件改用 %s" % final_name)
    dl = upload_release_asset(ver, zip_path)
    notes = args.notes or subprocess.run(
        ["git", "log", "-1", "--pretty=%B"], cwd=str(ROOT),
        capture_output=True, text=True, encoding="utf-8").stdout.strip()
    print("== 写版本清单 ==")
    push_latest_json({"version": ver, "zip": dl, "notes": notes})
    print("\n" + "=" * 56)
    print("✅ v%s 已发布；用户到「设置」页点「检查更新」即可手动升级" % ver)
    print("下载直链:", dl)
    print("=" * 56)


if __name__ == "__main__":
    main()
