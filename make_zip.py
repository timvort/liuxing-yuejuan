# -*- coding: utf-8 -*-
"""
make_zip.py — 用 Python zipfile 打包发布目录为 zip。

为什么不用 Windows 自带 tar：bsdtar 会把中文文件名按 GBK 编码却标记成 UTF-8，
导致解压软件里中文文件名乱码（◆◆◆）。Python zipfile 按 zip 规范以 UTF-8
写入文件名并设置 UTF-8 标志位，Bandizip / WinRAR / 资源管理器都能正确显示。

用法：python make_zip.py [发布目录] [目标zip] [--with-data]
默认：发布包/本地阅卷 -> 本地阅卷_打包.zip（只打程序包）。
程序自带模板；换新电脑只需拷一个「名单模板.csv」到 data/ 即可，明细见
程序包 data/ 里的占位说明。

--with-data：额外生成 流星阅卷_便携数据.zip。★平时不要用——只在需要把
  本机「历史成绩/画像」搬到另一台电脑时才打（2026-11-18 用户裁定）。
  这个包里的 config.json 绝不能拷到新电脑（带旧扫描仪/打印机名→连不上）。
打完的程序包自动拷一份到桌面，只是方便自己找；传文件到另一台电脑要
手动拷（U 盘/微信/网盘等）。不假设任何云同步。
数据包不自动拷桌面，避免把用不上的东西同步过去。
"""
import os
import shutil
import sys
import zipfile

# data/ 里不进便携数据包的大件：扫描原图存档（可再生自重扫）与调试产物
DATA_EXCLUDES = ("scans", "output")
DATA_ZIP_NAME = "流星阅卷_便携数据.zip"
# 程序包里 data/ 的占位说明文件。注意：光靠 zip 空目录条目 "data/" 不可靠——
# Windows 资源管理器/部分解压工具会丢弃空目录，导致新电脑解压后没有 data，
# 用户得手动新建（2026-11-18 实踩）。放一个真文件进去，任何工具都会建出 data。
DATA_PLACEHOLDER_NAME = "data/放数据到这个文件夹.txt"
DATA_PLACEHOLDER = (
    "这个 data 文件夹放「流星阅卷」的个人数据。\n"
    "\n"
    "★ 换新电脑只需要拷一样东西：把「名单模板.csv」放进本文件夹\n"
    "  （文件名别改），第一次打开程序会自动认名单、自动算出考号前缀，\n"
    "  3 个答题卡模板程序里已经带了，不用另外拷。\n"
    "\n"
    "别拷 config.json：它记着旧电脑的扫描仪/打印机名字，拷过去新电脑\n"
    "反而认不到打印机。成绩、画像库、扫描图在新电脑上从零开始即可。\n"
    "\n"
    "本文件只是占位，用来保证解压程序包时 data 文件夹一定存在，可以删除。\n"
)
DATA_NOTE = (
    "流星阅卷 便携数据包【一般不需要，只在搬历史成绩时才用】\n"
    "\n"
    "★ 平时换新电脑只需拷「名单模板.csv」一个文件到 exe 旁的 data 文件夹：\n"
    "  程序自带模板，名单放进去会自动加载、自动推断考号前缀，其它都不用拷。\n"
    "\n"
    "只有要把这台电脑已经录入的历史成绩/学情画像一起搬过去时，才用这个包：\n"
    "解压后把里面的 subjects（成绩）、portrait.db（画像）拷进 data 覆盖同名。\n"
    "\n"
    "⚠ 这个包里的 config.json 请不要拷到新电脑——它记着旧电脑的扫描仪/打印机\n"
    "  名字，拷过去会导致新电脑认不到打印机。模板程序里已自带，也无需拷。\n"
    "\n"
    "不含：scans 扫描原图存档（体积大；不影响算分与打印成绩单）。\n"
    "提醒：大模型密钥绑定电脑加密，新电脑请到「设置」页重新粘贴并保存。\n"
)


def make_zip(src_dir, dst_zip, excludes=("data",)):
    """excludes: 顶层目录/文件名列表，这些不进发行包（默认排除 data/ 便携
    用户数据——名单/扫描图/学科数据属本机数据，不随程序包分发，走数据包）。"""
    if os.path.exists(dst_zip):
        os.remove(dst_zip)
    with zipfile.ZipFile(dst_zip, "w", zipfile.ZIP_DEFLATED) as z:
        # 程序包自带 data/ 目录。zip 的空目录条目会被资源管理器等解压工具
        # 丢掉（2026-11-18 实踩：用户解压后没 data，只能手动新建再把数据拷
        # 进去）。改为写入一个真实占位文件，任何解压工具都会建出 data 文件夹。
        # 有 data 目录，config.py frozen 分支才判成「便携版」，数据落在 exe
        # 旁、模板能被 _migrate_once 迁进去；没有就掉到 %LOCALAPPDATA%。
        z.writestr(DATA_PLACEHOLDER_NAME, DATA_PLACEHOLDER)
        for root, dirs, files in os.walk(src_dir):
            rel_root = os.path.relpath(root, src_dir)
            top = rel_root.split(os.sep)[0]
            if rel_root != "." and top in excludes:
                dirs[:] = []
                continue
            for f in files:
                full = os.path.join(root, f)
                rel = os.path.relpath(full, src_dir)
                if rel.split(os.sep)[0] in excludes:
                    continue
                z.write(full, rel)
    return os.path.getsize(dst_zip)


def make_data_zip(data_dir, dst_zip):
    """便携数据包：data/ 里换电脑必需的小件（名单/模板/成绩/设置/画像库），
    排除 scans/、output/。zip 内附便携数据说明。"""
    if not os.path.isdir(data_dir):
        raise FileNotFoundError(f"找不到便携数据目录：{data_dir}")
    if os.path.exists(dst_zip):
        os.remove(dst_zip)
    with zipfile.ZipFile(dst_zip, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("便携数据说明.txt", DATA_NOTE)
        for root, dirs, files in os.walk(data_dir):
            rel_root = os.path.relpath(root, data_dir)
            top = rel_root.split(os.sep)[0]
            if rel_root != "." and top in DATA_EXCLUDES:
                dirs[:] = []
                continue
            for f in files:
                if f == "日志.txt":
                    continue
                full = os.path.join(root, f)
                rel = os.path.relpath(full, data_dir)
                if rel.split(os.sep)[0] in DATA_EXCLUDES:
                    continue
                z.write(full, rel)
    return os.path.getsize(dst_zip)


def desktop_dir():
    """当前用户桌面（方便取用的位置，不假设云同步）。"""
    home = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    return os.path.join(home, "Desktop")


def copy_to_desktop(path):
    """zip 拷到桌面（方便本机取用；带去另一台电脑需手动拷贝）。
    失败不抛（桌面被同步占用等），返回提示文本。"""
    try:
        dst = os.path.join(desktop_dir(), os.path.basename(path))
        shutil.copy2(path, dst)
        return f"已拷到桌面：{dst}"
    except Exception as e:
        return f"⚠ 拷到桌面失败（{e}），请手动从项目根复制"


if __name__ == "__main__":
    base = os.path.dirname(os.path.abspath(__file__))
    argv = [a for a in sys.argv[1:] if a != "--with-data"]
    with_data = "--with-data" in sys.argv
    src = argv[0] if argv else os.path.join(base, "发布包", "本地阅卷")
    dst = argv[1] if len(argv) > 1 else os.path.join(base, "流星阅卷_打包.zip")
    n = make_zip(src, dst)
    print("zip written:", dst, "%.1f MB" % (n / 1048576.0))
    print(copy_to_desktop(dst))
    if with_data:
        ddst = os.path.join(base, DATA_ZIP_NAME)
        m = make_data_zip(os.path.join(src, "data"), ddst)
        print("data zip written:", ddst, "%.1f MB" % (m / 1048576.0))
        print("（数据包默认不拷桌面；换新电脑只需拷名单，别拷这个包里的 config.json）")
