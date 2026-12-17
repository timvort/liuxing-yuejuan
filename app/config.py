# -*- coding: utf-8 -*-
"""
config.py — 全局配置（路径、扫描参数、LLM 接入等）【修复版】

修复内容：
1) 打包版不再在 exe 旁边创建数据目录。
   有些电脑上 exe 所在位置没有写权限（放在其他用户的 C:\\Users\\xxx 里、
   受保护文件夹、压缩包内等），会导致启动即报 [WinError 5] 拒绝访问。
   现在打包版统一把可写数据放到：%LOCALAPPDATA%\\本地阅卷
   （即 C:\\Users\\<当前登录用户>\\AppData\\Local\\本地阅卷，一定可写）。
   首次运行会自动把 exe 旁边的 config.json 和 templates 迁移过去。
2) 修复 ensure_dirs：只创建三个数据目录，不再把 roster_path（文件路径，
   可能为空）当成目录去创建（原版会因此启动崩溃）。

额外支持：可设置环境变量 本地阅卷_DATA 指定数据目录（高级用）。
"""
import os
import sys
import json
import shutil

if getattr(sys, "frozen", False):
    EXE_DIR = os.path.dirname(sys.executable)
    _base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    # 便携模式：exe 旁存在 data 文件夹时，数据（模板/扫描图/成绩单/配置）
    # 全部存在程序目录内，整个文件夹可直接复制到其他电脑使用。
    # 否则退回 %LOCALAPPDATA%\LocalGrader（旧版是中文 %LOCALAPPDATA%\本地阅卷，
    # 已在 _migrate_once 里自动迁移过来），避免中文路径带来的各类坑。
    _portable = os.path.join(EXE_DIR, "data")
    DATA_ROOT = (os.environ.get("LOCAL_GRADER_DATA")
                 or os.environ.get("本地阅卷_DATA")
                 or (_portable if os.path.isdir(_portable)
                     else os.path.join(_base, "LocalGrader")))
    PROJECT_ROOT = DATA_ROOT
else:
    _src_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    # 源码模式也认数据目录环境变量：桌面快捷方式用 run_latest.py 跑最新源码，
    # 但把数据目录指向已积累真实模板/成绩的 dist/流星阅卷/data（见该脚本）。
    # 不设环境变量时行为不变，仍用源码目录做数据根目录。
    _data_override = (os.environ.get("LOCAL_GRADER_DATA")
                      or os.environ.get("本地阅卷_DATA"))
    PROJECT_ROOT = (os.path.abspath(_data_override) if _data_override
                    else _src_root)
    DATA_ROOT = PROJECT_ROOT   # 兼容旧调用；运行时一律用 data_root()

# 运行时取数据根目录的唯一入口。测试/调用方改 PROJECT_ROOT 后这里跟着变，
# 不会再被模块导入时算好的 DATA_ROOT 钉死（v1.16.0 学科隔离测试就踩过）。
def data_root():
    return PROJECT_ROOT

DEFAULT_CONFIG = {
    "paths": {
        "scans_dir": os.path.join(PROJECT_ROOT, "scans"),
        "output_dir": os.path.join(PROJECT_ROOT, "output"),
        "templates_dir": os.path.join(PROJECT_ROOT, "templates"),
        "roster_path": "",   # 上次导入的名单文件路径（不是目录）
    },
    "scan": {
        "device_keyword": "DR-G2090",
        "device_name": "",      # 从下拉框选中的扫描仪设备名（空=自动/关键词）
        "prefer_wia": False,    # 选中 WIA 设备时为 True
        "objective_segments": [],
        # 客观题分段设置：[{start,end,type:"单选/多选",pts,partial}, ...]，随配置记住
        "sub_max_text": "",     # 主观题满分覆盖（如 主观1:20, 主观2:30），随配置记住
        "dpi": 300,
        "color": "gray",
        "mode": "feeder",
        "dropout_red": False,   # 红色套印卡：扫彩色后取 R 通道去红底
        "faint_fallback": True,  # 淡涂兜底识别：判空题按护栏谁黑选谁，标?提醒核对
        # 传感器误报容错（佳能 DR-G2090 灰尘/卡纸误报上报 WIA -2145320958）
        # 不再做成可配置项：软件侧只有"重开会话再试一轮"这一种补救，且已
        # 扫到页就不重试、不会重复扫卡，没有需要关的场景 → gui.py 里常开。
        "no_prefix": "",        # 考号固定前缀免识别（如 00064）：前几位不识别直接补上，
                                # 名单导入后自动推断，可手改/清空（空=逐位识别）
        "stripes_fix": True,    # 固定竖条纹清除：传感器坏元/玻璃灰尘的贯穿竖纹
                                # 逐列校回纸面电平（净页/印刷竖线零改动）
    },
    "llm": {
        "enabled": False,
        "base_url": "http://127.0.0.1:11434/v1",   # Ollama 默认；vLLM 等其他服务改这里
        "model": "qwen2.5:7b",
        "api_key": "EMPTY",
        "timeout": 120,
        "temperature": 0.2,
        "max_tokens": 2048,
    },
    "stats": {
        "full_score": None,
        "bins": None,
    },
}

_migrated = False


def _copy_tree(src, dst):
    """拷贝目录内容（跳过已存在的目标，避免覆盖）。"""
    if not os.path.isdir(src):
        return
    os.makedirs(dst, exist_ok=True)
    for name in os.listdir(src):
        s = os.path.join(src, name)
        d = os.path.join(dst, name)
        if os.path.isdir(s):
            if not os.path.exists(d):
                shutil.copytree(s, d)
        else:
            if not os.path.exists(d):
                shutil.copy2(s, d)


def _migrate_once():
    r"""打包版首次运行：
    1) 若旧数据目录 %LOCALAPPDATA%\本地阅卷 存在，把 config.json /
       templates / scans / output 整体迁到新目录 %LOCALAPPDATA%\LocalGrader，
       避免用户数据（模板、扫描件）丢失；
    2) 把 exe 旁边的 config.json / templates 迁移到数据目录。"""
    global _migrated
    if _migrated or not getattr(sys, "frozen", False):
        return
    _migrated = True
    try:
        # 0) 旧中文目录 -> 新英文目录
        old_root = os.path.join(_base, "本地阅卷")
        if old_root != PROJECT_ROOT and os.path.isdir(old_root):
            cfg_src = os.path.join(old_root, "config.json")
            if os.path.exists(cfg_src) and not os.path.exists(
                    os.path.join(PROJECT_ROOT, "config.json")):
                os.makedirs(PROJECT_ROOT, exist_ok=True)
                shutil.copy2(cfg_src, os.path.join(PROJECT_ROOT, "config.json"))
            _copy_tree(os.path.join(old_root, "templates"),
                       os.path.join(PROJECT_ROOT, "templates"))
            _copy_tree(os.path.join(old_root, "scans"),
                       os.path.join(PROJECT_ROOT, "scans"))
            _copy_tree(os.path.join(old_root, "output"),
                       os.path.join(PROJECT_ROOT, "output"))
        os.makedirs(PROJECT_ROOT, exist_ok=True)
        # 1) config.json
        cfg_new = os.path.join(PROJECT_ROOT, "config.json")
        if not os.path.exists(cfg_new):
            src = os.path.join(EXE_DIR, "config.json")
            if os.path.exists(src):
                shutil.copy2(src, cfg_new)
        # 2) templates
        tpl_new = os.path.join(PROJECT_ROOT, "templates")
        if not os.path.isdir(tpl_new) or not os.listdir(tpl_new):
            src = os.path.join(EXE_DIR, "templates")
            if os.path.isdir(src):
                os.makedirs(tpl_new, exist_ok=True)
                for fn in os.listdir(src):
                    if fn.lower().endswith(".json"):
                        shutil.copy2(os.path.join(src, fn),
                                     os.path.join(tpl_new, fn))
    except Exception:
        # v1.30.12：不再完全静默——迁移失败（无模板/无默认配置）会让打包版
        # 启动后一片空白，用户无从判断是「没模板」还是「程序坏了」。
        # 写进日志.txt（打包版无控制台，用户可把文件发来定位）。
        try:
            import traceback
            from .logutil import log
            log("配置迁移失败：%s\n%s"
                % (sys.exc_info()[1], traceback.format_exc()[-600:]))
        except Exception:
            pass   # 日志绝不影响启动


def config_path():
    _migrate_once()
    return os.path.join(PROJECT_ROOT, "config.json")


def _reanchor_paths(cfg):
    """数据目录一律锚定到当前 PROJECT_ROOT，防止 config.json 里残留
    其他电脑（旧用户目录）的绝对路径导致启动即报拒绝访问。"""
    cfg["paths"]["scans_dir"] = os.path.join(PROJECT_ROOT, "scans")
    cfg["paths"]["output_dir"] = os.path.join(PROJECT_ROOT, "output")
    cfg["paths"]["templates_dir"] = os.path.join(PROJECT_ROOT, "templates")


def load_config():
    _migrate_once()
    p = config_path()
    if os.path.exists(p):
        with open(p, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        # 合并默认值
        merged = json.loads(json.dumps(DEFAULT_CONFIG))
        def deep_merge(dst, src):
            for k, v in src.items():
                if isinstance(v, dict) and isinstance(dst.get(k), dict):
                    deep_merge(dst[k], v)
                else:
                    dst[k] = v
        deep_merge(merged, cfg)
        _reanchor_paths(merged)
        return merged
    return json.loads(json.dumps(DEFAULT_CONFIG))


def save_config(cfg):
    _migrate_once()
    _reanchor_paths(cfg)
    p = config_path()
    with open(p, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def ensure_dirs(cfg=None):
    cfg = cfg or load_config()
    # 只创建三个数据目录；roster_path 是文件路径，跳过
    for key in ("scans_dir", "output_dir", "templates_dir"):
        os.makedirs(cfg["paths"][key], exist_ok=True)
