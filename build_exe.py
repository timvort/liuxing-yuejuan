# -*- coding: utf-8 -*-
"""重新打包 exe，并保留便携版数据（config.json / 名单 / 模板 / 扫描记录）。

用法：python build_exe.py
流程：
  1) 备份 dist/流星阅卷/data（便携数据，时间戳目录保留最近 3 份）；
  2) PyInstaller 打包（会清空 dist；任何失败都会在 finally 还原数据）；
  3) 还原便携数据；
  4) 同步 templates/*.json 和 名单模板.csv 到便携目录；
  5) 种子 config：名单路径指向便携目录内的名单（自动加载生效）。
"""
import os
import shutil
import subprocess
import sys
import json

ROOT = os.path.dirname(os.path.abspath(__file__))
DIST = os.path.join(ROOT, "dist", "流星阅卷")
DATA = os.path.join(DIST, "data")
# 机器相关目录按机器命名（%COMPUTERNAME%）：桌面双向同步到另一台电脑时
# 各机各写各的目录，不再互相覆盖/产生"副本"冲突文件
MACHINE = os.environ.get("COMPUTERNAME", "default")
BUILD = os.path.join(ROOT, "build-" + MACHINE)


def _backup_dirs():
    """按时间排列的既有备份目录（新→旧）。"""
    if not os.path.isdir(BUILD):
        return []
    return sorted(
        (os.path.join(BUILD, d) for d in os.listdir(BUILD)
         if d.startswith("_data_backup_")),
        reverse=True)


def main():
    # 1) 备份便携数据 —— v1.27.5 修正（2026-10-29 数据事故）：
    #    旧逻辑「先删上一次备份再备份」+「PyInstaller 失败不还原」，导致
    #    PyInstaller 半路失败（COLLECT 会删 dist\流星阅卷，连带删掉其中
    #    的 data）时，唯一的好备份被随后的坏备份覆盖。现改为：
    #    ① 备份目录带时间戳，新备份成功后才清理更旧的（保留最近 3 份）；
    #    ② 打包/编译阶段任何失败都在 finally 里把数据原样还原回 dist。
    import time as _time
    had_data = os.path.isdir(DATA)
    backup = os.path.join(BUILD, "_data_backup_"
                          + _time.strftime("%Y%m%d_%H%M%S"))
    if had_data:
        os.makedirs(os.path.dirname(backup), exist_ok=True)
        shutil.copytree(DATA, backup)
        print("已备份便携数据 →", backup)
        for old in _backup_dirs()[3:]:        # 保留最近 3 份
            shutil.rmtree(old, ignore_errors=True)

    try:
        # 2) 打包
        subprocess.check_call([sys.executable, "-m", "PyInstaller",
                               "流星阅卷.spec", "--noconfirm",
                               "--workpath", BUILD], cwd=ROOT)

        # 2.5) 编译 32 位 TWAIN 桥接（失败不阻塞打包，运行时自动回退 WIA）
        csc = os.path.join(os.environ.get("SystemRoot", "C:\Windows"), "Microsoft.NET", "Framework", "v4.0.30319", "csc.exe")
        src = os.path.join(ROOT, "tools", "twain_bridge.cs")
        if os.path.exists(csc) and os.path.exists(src):
            out_exe = os.path.join(DIST, "twain_bridge.exe")
            cmd = (csc + ' /nologo /platform:x86 /unsafe /optimize+ /out:"' + out_exe
                   + '" /r:System.Drawing.dll "' + src + '"')
            r = subprocess.run(cmd, capture_output=True, text=True)
            if r.returncode == 0 and os.path.exists(out_exe):
                print("TWAIN 桥接编译成功 →", out_exe)
            else:
                print("⚠ TWAIN 桥接编译失败（不影响打包，扫描将走 WIA）：",
                      (r.stderr or r.stdout)[:300])

        # 2.6. 兜底：直连打印要的 mfc140u.dll 必须在 _internal/pythonwin/ 里
        #      （与 win32ui.pyd 同目录）。spec 已显式加进 binaries；万一被
        #      PyInstaller 的系统 DLL 过滤规则丢掉，这里补拷一份并告警——
        #      缺了它，没装 MFC 运行库的电脑上打印直接失败（2026-12-11 事故）。
        mfc_dst = os.path.join(DIST, "_internal", "pythonwin", "mfc140u.dll")
        if not os.path.isfile(mfc_dst):
            mfc_src = os.path.join(
                os.environ.get("SystemRoot", r"C:\Windows"), "System32", "mfc140u.dll")
            if os.path.isfile(mfc_src):
                os.makedirs(os.path.dirname(mfc_dst), exist_ok=True)
                shutil.copy2(mfc_src, mfc_dst)
                print("⚠ spec 未带上 mfc140u.dll，已手工补拷 →", mfc_dst)
            else:
                print("⚠ 本机也没有 mfc140u.dll：打包版在没装 MFC 运行库的电脑上"
                      "将无法直连打印")
        else:
            print("MFC 运行库已随包 →", mfc_dst)
    finally:
        # 3) 还原便携数据（失败也还原——COLLECT 删 dist 会连 data 一起删掉）
        if had_data and os.path.isdir(backup):
            shutil.copytree(backup, DATA, dirs_exist_ok=True)
            print("已还原便携数据")

    # 4) 同步模板 + 名单（模板 .json 与新 .txt 都同步）
    #    v2.0.1 起：模板除放进 data/templates 外，也放一份到 exe 旁的
    #    templates/ ——这样「程序包」zip 解压出来就自带全部答题卡模板，
    #    换电脑只拷程序包也能正常录标答/扫描（首次启动由
    #    config._migrate_once 把 exe 旁模板迁进 data/templates）。
    #    用户 2026-11-18 明确：模板不用担心隐私，可随程序分发。
    app_tpl = os.path.join(DIST, "templates")
    os.makedirs(app_tpl, exist_ok=True)
    os.makedirs(os.path.join(DATA, "templates"), exist_ok=True)
    for f in os.listdir(os.path.join(ROOT, "templates")):
        if f.endswith((".json", ".txt")):
            src_tpl = os.path.join(ROOT, "templates", f)
            shutil.copy2(src_tpl, os.path.join(app_tpl, f))
            shutil.copy2(src_tpl, os.path.join(DATA, "templates", f))
    roster = os.path.join(ROOT, "名单模板.csv")
    if os.path.exists(roster):
        shutil.copy2(roster, os.path.join(DATA, "名单模板.csv"))
    # 大白话更新说明（v1.19.0）：放 exe 旁边，「查看更新说明」按钮打开的就是它
    notes = os.path.join(ROOT, "更新说明.txt")
    if os.path.exists(notes):
        shutil.copy2(notes, os.path.join(DIST, "更新说明.txt"))
        print("已同步更新说明.txt →", os.path.join(DIST, "更新说明.txt"))
    manual = os.path.join(ROOT, "使用说明.txt")
    if os.path.exists(manual):
        shutil.copy2(manual, os.path.join(DIST, "使用说明.txt"))
        print("已同步使用说明.txt →", os.path.join(DIST, "使用说明.txt"))
    # 学科网知识点分类 md（学情画像库首次启动自动导入；已存在则覆盖更新）
    ksrc = os.path.join(ROOT, "学情画像资料", "学科网知识点分类")
    if os.path.isdir(ksrc):
        kdst = os.path.join(DIST, "学情画像资料", "学科网知识点分类")
        os.makedirs(kdst, exist_ok=True)
        import glob as _glob
        n_kp = 0
        for f in _glob.glob(os.path.join(ksrc, "知识点分类_*.md")):
            shutil.copy2(f, kdst)
            n_kp += 1
        print(f"已同步知识点分类（{n_kp} 科）→", kdst)

    # 4b. 同步本地 OCR 引擎（v1.30.13）：英语填空分类器
    #     - models/cell_clf.json：训练好的分类器（必须同步，否则打包版
    #       的 classify_cell 永远退回通用 OCR）
    #     - dataset/：训练样本，几千张图（~1G），**默认不同步**——
    #       体积太大且只在训练时用；要用打包版重训的话从源码目录跑即可。
    #     - 引擎 .py 已进 PyInstaller PYZ（见 流星阅卷.spec 的 hiddenimports）
    ocr_src = os.path.join(ROOT, "ocr_engine")
    ocr_dst = os.path.join(DATA, "ocr_engine")
    if os.path.isdir(ocr_src):
        os.makedirs(ocr_dst, exist_ok=True)
        msrc = os.path.join(ocr_src, "models")
        if os.path.isdir(msrc):
            mdst = os.path.join(ocr_dst, "models")
            os.makedirs(mdst, exist_ok=True)
            for f in os.listdir(msrc):
                if f.endswith(".json"):
                    shutil.copy2(os.path.join(msrc, f),
                                 os.path.join(mdst, f))
            print("已同步 OCR 分类器模型 →", mdst)

    # 5) 种子 config：名单路径、客观题分段（只补缺失项，不覆盖用户已改的）
    cfg_p = os.path.join(DATA, "config.json")
    cfg = {}
    if os.path.exists(cfg_p):
        try:
            cfg = json.load(open(cfg_p, encoding="utf-8"))
        except Exception:
            cfg = {}
    paths = cfg.setdefault("paths", {})
    if not paths.get("roster_path") or not os.path.exists(paths.get("roster_path", "")):
        paths["roster_path"] = os.path.join(DATA, "名单模板.csv")
    if not cfg.get("answer_key"):
        src_cfg_p = os.path.join(ROOT, "config.json")
        try:
            src = json.load(open(src_cfg_p, encoding="utf-8"))
            if src.get("answer_key"):
                cfg["answer_key"] = src["answer_key"]
        except Exception:
            pass
    scan = cfg.setdefault("scan", {})
    if not scan.get("objective_segments"):
        src_cfg_p = os.path.join(ROOT, "config.json")
        try:
            src = json.load(open(src_cfg_p, encoding="utf-8"))
            if src.get("scan", {}).get("objective_segments"):
                scan["objective_segments"] = src["scan"]["objective_segments"]
        except Exception:
            pass
    with open(cfg_p, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    print("完成 →", DIST)

    # 6) 桌面快捷方式（v2.0.1 起）：指向源码入口 run_latest.py——
    #    以后改代码立即生效，不必每次重新打包；数据仍取 dist/流星阅卷/data。
    #    图标沿用打包版 exe 的流星图标，保证任务栏按钮图标正确。
    try:
        sys.path.insert(0, ROOT)
        from tools.make_desktop_shortcut import create as create_shortcut
        for lnk in create_shortcut():
            print("桌面快捷方式已指向源码最新版 →", lnk)
    except Exception as e:
        print("⚠ 桌面快捷方式创建失败（不影响使用）:", e)


if __name__ == "__main__":
    main()
