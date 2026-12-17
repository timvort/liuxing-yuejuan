# -*- coding: utf-8 -*-
"""清理 ocr_engine/dataset/imgs 里没有被 manifest 引用的孤儿图。

为什么需要：采集脚本用时间戳命名图片，重采时旧的图不会被覆盖，
会一直占磁盘（一次全量采集约 100MB）。本脚本只删「manifest 里
没有引用」的那些图，不碰有效样本。

用法：
    venv-TIM-WORK/Scripts/python.exe output/clean_ocr_dataset.py            # 只报告
    venv-TIM-WORK/Scripts/python.exe output/clean_ocr_dataset.py --delete    # 真删（慢）
    venv-TIM-WORK/Scripts/python.exe output/clean_ocr_dataset.py --delete --fast
        # --fast 走 PowerShell 的 .NET File.Delete：4333 张约 12 秒，
        # 不带 --fast 的 Python os.remove 在本机被环境拖到 ~9 张/分钟。

⚠ 删不掉的（报「访问被拒绝」）：先 Rename-Item 改名再删——改名不受影响。
"""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATASET = os.path.join(ROOT, "ocr_engine", "dataset")
IMGS = os.path.join(DATASET, "imgs")
MANIFEST = os.path.join(DATASET, "manifest.tsv")


def delete_fast(paths):
    """走 PowerShell .NET File.Delete 批量删（比 Python 快 ~500 倍）。

    两点必须注意：
    - 路径清单写临时文件再让 PowerShell 读——几千个长路径直接拼进命令行
      会超 Windows 32767 字符的命令行长度上限（WinError 206）。
    - 用 `-File` 传参而不是 `-Command`：`-Command` 后面跟的额外参数在
      PS 5.1 里会被当成命令文本追加，$args 拿不到。
    """
    if not paths:
        return 0
    import tempfile
    lst = tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False,
                                     encoding="utf-8")
    ps1 = tempfile.NamedTemporaryFile(mode="w", suffix=".ps1", delete=False,
                                      encoding="utf-8")
    try:
        lst.write("\n".join(paths))
        lst.close()
        ps1.write(
            "$ErrorActionPreference='SilentlyContinue'\n"
            "$n=0\n"
            "foreach($f in [IO.File]::ReadAllLines($args[0])){\n"
            "  if($f -and [IO.File]::Exists($f)){\n"
            "    try{ [IO.File]::Delete($f); $n++ }catch{}\n"
            "  }\n"
            "}\n"
            "Write-Output $n\n")
        ps1.close()
        r = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
             "-File", ps1.name, lst.name],
            capture_output=True, text=True)
        try:
            return int((r.stdout or "0").strip().splitlines()[-1])
        except (ValueError, IndexError):
            return 0
    finally:
        for p in (lst.name, ps1.name):
            try:
                os.unlink(p)
            except OSError:
                pass


def main():
    if not os.path.isdir(IMGS):
        print("没有 imgs 目录:", IMGS)
        return
    referenced = set()
    if os.path.exists(MANIFEST):
        with open(MANIFEST, encoding="utf-8") as f:
            for ln in f:
                ln = ln.strip()
                if not ln:
                    continue
                referenced.add(os.path.basename(ln.split("\t")[0]))
    files = [f for f in os.listdir(IMGS)
             if os.path.isfile(os.path.join(IMGS, f))]
    orphans = [f for f in files if f not in referenced]
    size = 0
    for f in orphans:
        try:
            size += os.path.getsize(os.path.join(IMGS, f))
        except OSError:
            pass
    print("imgs 共 %d 张，被 manifest 引用 %d 张，孤儿 %d 张（%.1f MB）"
          % (len(files), len(files) - len(orphans), len(orphans), size / 2 ** 20))
    if not orphans:
        print("没有孤儿图。")
        return
    if "--delete" not in sys.argv:
        print("加 --delete 才会真删。")
        return
    if "--fast" in sys.argv:
        n = delete_fast([os.path.join(IMGS, f) for f in orphans])
        print("已删除 %d 张孤儿图（fast）" % n)
        left = len([f for f in os.listdir(IMGS)
                    if f not in referenced
                    and os.path.isfile(os.path.join(IMGS, f))])
        if left:
            print("⚠ 还剩 %d 张没删掉（多为「访问被拒绝」——"
                  "先 Rename-Item 改名再删）" % left)
        return
    # 逐个删（批量删可能被运行环境拦下）
    ok = 0
    for f in orphans:
        try:
            os.remove(os.path.join(IMGS, f))
            ok += 1
        except OSError as e:
            print("  跳过 %s: %s" % (f, e))
    print("已删除 %d 张孤儿图" % ok)


if __name__ == "__main__":
    main()
