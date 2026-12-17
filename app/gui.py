# -*- coding: utf-8 -*-
"""
gui.py — 本地阅卷主界面

页签：
  1. 答题卡模板   —— 管理/新建/校准模板
  2. 扫描与识别   —— 调用扫描仪 → OMR 识别 → 算分 → 结果表
  3. 成绩单       —— 生成 Excel / 打印
  4. 设置         —— 本地大模型接入、扫描仪自检
"""
import os
import sys
import re
import csv
import copy
import json
import queue
import threading
import datetime
import time
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog

from . import omr
from . import card_reread
from . import template as tmpl
from . import grading
from . import report
from .local_ocr import ocr_available
from .config import load_config, save_config, ensure_dirs
from . import theme
from .scanner import Scanner, ScannerError
from .llm_client import (LocalLLM, dpapi_protect, resolve_api_key,
                         _ENC_PREFIX)
from .calib_gui import CalibApp
from .subjects import SubjectStore, SUBJECT_PRESETS, safe_name


# 智能阅主观题服务预设：协议层全兼容（OpenAI 兼容），这里帮老师自动填地址
# 和建议的视觉模型。v1.25.7 参考物理自动阅卷（甜瓜阅卷式）重排：网络接口
# 在前、免费的排最前（智谱 GLM-4V-Flash 免费且支持图片输入）；本地 Ollama
# 等保留在后面。
LLM_SERVICE_PRESETS = [
    ("智谱GLM-4V-Flash（网络·免费推荐）", "https://open.bigmodel.cn/api/paas/v4",
     "glm-4.6v-flash"),
    ("LongCat美团龙猫（网络·免费额度）", "https://api.longcat.chat/openai/v1",
     "LongCat-2.5-Preview"),
    ("阿里云百炼Qwen-VL（网络）", "https://dashscope.aliyuncs.com/compatible-mode/v1",
     "qwen3-vl-flash"),
    ("硅基流动（网络）", "https://api.siliconflow.cn/v1",
     "Qwen/Qwen3-VL-8B-Instruct"),
    ("豆包火山方舟（网络）", "https://ark.cn-beijing.volces.com/api/v3",
     "doubao-seed-2-0-mini-260428"),
    ("智谱GLM-4V-Plus（网络·付费）", "https://open.bigmodel.cn/api/paas/v4",
     "glm-4v-plus"),
    ("DeepSeek（网络）", "https://api.deepseek.com/v1", ""),
    ("Kimi月之暗面（网络）", "https://api.moonshot.cn/v1", ""),
    ("OpenAI（网络）", "https://api.openai.com/v1", "gpt-4o"),
    ("Ollama（本地）", "http://127.0.0.1:11434/v1", "qwen2.5-vl"),
    ("vLLM（本地）", "http://127.0.0.1:8000/v1", ""),
    ("LM Studio（本地）", "http://127.0.0.1:1234/v1", ""),
    ("自定义", "", ""),
]

# 各服务预设的建议模型清单（v1.27.10）：「模型名」从手填输入框改成可编辑
# 下拉，选服务预设自动带出清单。只收支持图片输入的模型——智能阅要发答题
# 卡截图，纯文本模型填进去批改必败。清单只是建议，下拉框仍可手输任意模型；
# 想要账号真实可调的清单（智谱等按模型计费的资源包）点「拉取模型列表」。
LLM_SERVICE_MODELS = {
    "智谱GLM-4V-Flash（网络·免费推荐）": [
        "glm-5.3-flash",       # 新用户资源包 15M tokens（按账号有效期）
        "glm-5.3-flashx",      # 新用户资源包 3M tokens
        "glm-4.6v-flash",      # 免费·推荐（资源包到期后切回）
        "glm-4v-plus",
    ],
    "智谱GLM-4V-Plus（网络·付费）": [
        "glm-4v-plus", "glm-5.3-flash", "glm-5.3-flashx", "glm-4.6v-flash"],
    "LongCat美团龙猫（网络·免费额度）": ["LongCat-2.5-Preview"],
    "阿里云百炼Qwen-VL（网络）": ["qwen3-vl-flash", "qwen-vl-plus", "qwen-vl-max"],
    "硅基流动（网络）": ["Qwen/Qwen3-VL-8B-Instruct"],
    "豆包火山方舟（网络）": ["doubao-seed-2-0-mini-260428"],
    "OpenAI（网络）": ["gpt-4o", "gpt-4o-mini"],
    "Ollama（本地）": ["qwen2.5-vl"],
}


def llm_model_hint_text(model, suggested=None):
    """「模型名」输入框旁提示文案（v1.30.5 纯函数，回归可测）。
    v1.30.5 修复：换模型后提示仍显示旧「建议：xx」不更新——文案改为
    每次刷新按当前输入框/配置的模型名现生成，不再缓存旧字符串。"""
    model = str(model or "").strip()
    suggested = str(suggested or "").strip()
    if model:
        if suggested and suggested != model:
            return f"（当前模型：{model}；该服务建议：{suggested}）"
        return f"（当前模型：{model}）"
    if suggested:
        return f"（建议：{suggested}，点输入框可直接改）"
    return "（请填该服务的视觉模型名）"


def llm_progress_text(model, done=0, total=0):
    """扫描页「主观题后台批改」进度文案（v1.30.5 纯函数，回归可测）。
    模型名每次刷新现读当前配置，不再缓存——换模型后文案立即跟新。"""
    tag = f"（模型 {str(model or '').strip()}）" if str(model or "").strip() \
        else ""
    if total:
        return (f"主观题后台批改{tag}：{done}/{total}"
                "（逐张进行，完成后自动填 Z 列并保存）")
    return f"主观题后台批改{tag}：空闲"


def build_loss_summary(students, sub_max_map=None):
    """把一个班的主观题批改结果汇总成学情文本（喂给 analyze_class 生成失分建议）。
    数据全部来自本地成绩（题目得分率 + 智能阅评语摘录），不上传成绩原始数据。"""
    from collections import defaultdict
    sub_max_map = sub_max_map or {}
    scores = defaultdict(list)
    comments = defaultdict(list)
    for st in students or []:
        if st.get("缺考"):
            continue
        for sid, v in (st.get("主观明细") or {}).items():
            if v is not None:
                scores[sid].append(float(v))
        for sid, c in (st.get("主观评语") or {}).items():
            if c:
                comments[sid].append(str(c))
    if not scores:
        return ""
    lines = []
    for sid in sorted(scores):
        arr = scores[sid]
        mx = float(sub_max_map.get(sid) or 25)
        rate = 100.0 * sum(arr) / len(arr) / mx
        cmt = "；".join(comments.get(sid, [])[:5])
        lines.append(f"{sid}（满分{mx:g}）：平均得分率 {rate:.0f}%。"
                     f"批改记录摘录：{cmt or '（无评语）'}")
    return "本班主观题批改情况：\n" + "\n".join(lines)


def parse_loss_advice(text, limit=8):
    """模型返回的分析文本 → 建议条目列表（剥序号/空行/代码块，每条截 60 字）。"""
    out = []
    for ln in (text or "").splitlines():
        ln = ln.strip().lstrip("0123456789.、-）)· ").strip()
        if not ln or ln.startswith(("【", "```", "#")) or len(ln) < 6:
            continue
        out.append(ln[:60])
        if len(out) >= limit:
            break
    return out


def try_loss_advice(llm, summary):
    """生成失分建议的兜底包装：任何失败（超时/未启用/格式异常）都回退提示
    文案、绝不抛出——成绩单生成/打印不被阻塞（任务单第 3 条第 5 款）。"""
    if llm is None:
        return ["失分分析未生成（未启用大模型服务）"]
    try:
        advice = parse_loss_advice(llm.analyze_class(summary))
        return advice or ["失分分析生成失败，请稍后重试"]
    except Exception:
        return ["失分分析生成失败，请稍后重试"]


# 标记列「可见旗标」收敛（v2.2.0，2026-11-19）：
# 识别器内部的「套准双读择优」会自动选证据更完整的一侧读数——这是内部决策，
# 结果就是最终读数，让老师核对「按标称坐标读数」没有可操作性，却在红卡上
# 每张都刷屏（本批 93 张里 77 条，占提示 55%）。数据层保留旗标（历史回归
# 依赖它作锚点），只在展示层过滤。另过滤「骑在 X/X 两格之间」同标签的重复
# 噪音（straddle_top_edge 两侧同值时的 bug 产物）。
_QUIET_FLAGS = ("按标称坐标读数",)


def _visible_flags(flags, limit=3):
    """返回展示用旗标列表（已过滤内部决策噪音，最多 limit 条）。"""
    out = []
    for f in (flags or []):
        if any(k in f for k in _QUIET_FLAGS):
            continue
        # 骑在 X/X 两格之间（两侧相同）是重复噪音
        m = re.search(r"骑在 ([^/]+)/([^/]+) 两格之间", f)
        if m and m.group(1) == m.group(2):
            continue
        out.append(f)
        if len(out) >= limit:
            break
    return out


def _apply_taskbar_class_icon(root, ico_path):
    """Win11 任务栏按钮取「窗口类图标」：Tk 注册 TkTopLevel 窗口类时
    自带鹅毛笔图标，iconbitmap 只换标题栏小图标——实测主窗标题栏已是
    流星图标、任务栏仍是鹅毛笔（2026-10-28 复现）。用 SetClassLongPtr
    把本进程 TkTopLevel 类的大/小图标整体换成应用图标，主窗与所有
    弹窗的任务栏按钮一起生效。失败静默跳过（非 Windows/句柄异常）。"""
    if sys.platform != "win32" or not os.path.exists(ico_path):
        return
    try:
        import ctypes
        user32 = ctypes.windll.user32
        user32.LoadImageW.restype = ctypes.c_void_p
        user32.LoadImageW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p,
                                      ctypes.c_uint, ctypes.c_int,
                                      ctypes.c_int, ctypes.c_uint]
        hwnd = user32.GetParent(root.winfo_id())
        if not hwnd:
            return
        IMAGE_ICON, LR_LOADFROMFILE = 1, 0x10
        big = user32.LoadImageW(None, ico_path, IMAGE_ICON,
                                user32.GetSystemMetrics(11),
                                user32.GetSystemMetrics(12),
                                LR_LOADFROMFILE)      # SM_CXICON/SM_CYICON
        small = user32.LoadImageW(None, ico_path, IMAGE_ICON,
                                  user32.GetSystemMetrics(49),
                                  user32.GetSystemMetrics(50),
                                  LR_LOADFROMFILE)    # SM_CXSMICON/SM_CYSMICON
        # WM_SETICON（icontest 最小对照验证过：显式设窗口大/小图标 +
        # 类图标双管齐下，任务栏按钮才稳定跟随应用图标）
        user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                        ctypes.c_void_p, ctypes.c_void_p]
        if big:
            user32.SendMessageW(hwnd, 0x80, ctypes.c_void_p(1),
                                ctypes.c_void_p(big))     # WM_SETICON ICON_BIG
        if small:
            user32.SendMessageW(hwnd, 0x80, ctypes.c_void_p(0),
                                ctypes.c_void_p(small))   # WM_SETICON ICON_SMALL
        set_cls = getattr(user32, "SetClassLongPtrW", None)
        if set_cls is None:                    # 32 位进程兜底
            set_cls = user32.SetClassLongW
            set_cls.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
            set_cls.restype = ctypes.c_long
        else:
            set_cls.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
            set_cls.restype = ctypes.c_void_p
        if big:
            set_cls(hwnd, -14, big)            # GCLP_HICON
        if small:
            set_cls(hwnd, -34, small)          # GCLP_HICONSM
    except Exception:
        pass


class _NumEntry(ttk.Frame):
    """数值输入框：手输 + 鼠标点击/滚轮微调（2026-11-30 用户要求）。

    v2.3.0 改版曾用 ttk.Spinbox，老师机器上键盘打字不生效；改回普通
    Entry 后又想保留箭头微调。这里用 Entry + 右侧 ▲▼ 小按钮组合：
    打字走 Entry；点箭头 / 悬停滚轮 / 框内上下键按 step 增减；
    空框点箭头从最小值起算一档（题号 1 分、分值 0 分起）。"""

    def __init__(self, master, textvariable, step=1.0, minimum=None,
                 width=6, decimals=0):
        super().__init__(master)
        self.var = textvariable
        self.step = float(step)
        self.minimum = minimum
        self.decimals = decimals
        self.entry = ttk.Entry(self, textvariable=textvariable, width=width)
        self.entry.grid(row=0, column=0, rowspan=2, sticky="nsew")
        self.columnconfigure(0, weight=1)
        kw = dict(width=1, padx=0, pady=0, bd=0, relief="flat",
                  bg=theme.BG_SUBTLE, activebackground=theme.BG_HOVER,
                  highlightthickness=0, takefocus=0, cursor="hand2",
                  font=("Arial", 5), fg=theme.FG_2)
        self.up = tk.Button(self, text="▲", command=lambda: self._step(1), **kw)
        self.down = tk.Button(self, text="▼", command=lambda: self._step(-1), **kw)
        self.up.grid(row=0, column=1, sticky="ew")
        self.down.grid(row=1, column=1, sticky="ew")
        for w in (self.entry, self.up, self.down):
            w.bind("<MouseWheel>", self._wheel)
        self.entry.bind("<Up>", self._key_step)
        self.entry.bind("<Down>", self._key_step)

    def _fmt(self, v):
        if self.decimals <= 0:
            return str(int(round(v)))
        return f"{round(v, 2):g}"

    def _step(self, direction):
        try:
            cur = float(self.var.get())
        except (TypeError, ValueError):
            cur = None
        if cur is None:                       # 空框/非数字：从最小值起算一档
            cur = self.minimum if self.minimum is not None else 0.0
        new = cur + direction * self.step
        if self.minimum is not None:
            new = max(self.minimum, new)
        self.var.set(self._fmt(new))

    def _wheel(self, e):
        self._step(1 if (getattr(e, "delta", 0) or 0) > 0 else -1)
        return "break"

    def _key_step(self, e):
        self._step(1 if e.keysym == "Up" else -1)
        return "break"


class MainApp:
    def __init__(self, root):
        self.root = root
        from . import __version__, BUILD_DATE
        self.root.title(f"流星阅卷 {__version__}（{BUILD_DATE}） - 扫描识别成绩系统")
        ico = os.path.join(getattr(sys, "_MEIPASS",
                                   os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                           "assets", "meteor_melon.ico")
        if os.path.exists(ico):
            try:
                self.root.iconbitmap(ico)
                # 弹窗/预览窗等 Toplevel 默认也用应用图标，
                # 否则它们在任务栏显示 Tk 自带的鹅毛笔图标
                self.root.iconbitmap(default=ico)
            except Exception:
                pass
            _apply_taskbar_class_icon(self.root, ico)
        # v1.28.0：默认最大化打开（用户要求全屏）；个别窗口管理器不支持
        # zoomed 时回退原尺寸
        try:
            self.root.state("zoomed")
        except Exception:
            self.root.geometry("1080x720")
        self.cfg = load_config()
        ensure_dirs(self.cfg)

        self.template = None
        self.template_path = None
        self.answer_key = {int(k): v for k, v in
                           (self.cfg.get("answer_key") or {}).items()}
        self.roster = None
        self.students = []
        self.omr_results = []
        self.overrides = {}      # 考号 -> {"客观分":..,"主观分":..}
        self.report_stats = None  # 打印统计（计算成绩时算好，随学科存盘）
        self.last_scan_dir = None
        self._row_img = {}       # 结果表行 iid -> 该生扫描图路径（预览用）
        self._batch_pages = []   # 当前批次扫描图路径（预览翻页用）
        self._res_iid = {}       # id(识别结果dict) -> 结果表行 iid（主观分实时回填用）
        self._sort_col = None    # 结果表列头排序状态（v1.30.11）：None=未排序
        self._sort_desc = False

        # 学科（阅卷精灵式）：答案/客观题设置/录入数据按学科独立保存切换
        from . import config as cfgmod
        _base = cfgmod.data_root()
        self.subjects = SubjectStore(_base)
        self.subject_name = ""   # 当前学科（空=尚未初始化）
        self._scanning = False   # 扫描/识别进行中禁止切换学科
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        nb = ttk.Notebook(root)
        nb.pack(fill="both", expand=True)
        self.tab_template = ttk.Frame(nb)
        self.tab_answer = ttk.Frame(nb)
        self.tab_scan = ttk.Frame(nb)
        self.tab_report = ttk.Frame(nb)
        self.tab_portrait = ttk.Frame(nb)
        self.tab_settings = ttk.Frame(nb)
        self.nb = nb                     # 默认页签切换用（启动时落在「标准答案」）
        nb.add(self.tab_template, text="答题卡模板")
        nb.add(self.tab_answer, text="标准答案")
        nb.add(self.tab_scan, text="试卷录入")
        nb.add(self.tab_report, text="单科成绩")
        nb.add(self.tab_portrait, text="学情画像")
        nb.add(self.tab_settings, text="设置")

        # 模板/扫描仪/学科选择状态（「标准答案」页与「试卷录入」页的下拉框共享）
        self._scan_stop = threading.Event()
        # 主观题后台批改队列（v1.25.10）：扫描只裁图落盘出客观题，
        # LLM 请求由该守护线程逐张处理，期间界面/扫描不阻塞
        self._llm_queue = queue.Queue()
        self._llm_stop = threading.Event()
        self._llm_pending = {}           # id(res) -> {sid, ...} 已排队未完成
        self._llm_batches = {}           # batch_id -> {"total","done","subject","list"}
        self._llm_batch_seq = 0
        # v1.27.0：并发批改线程池（默认 3，设置页可改 1-4）。串行时每题
        # 要等上一题生成完（誊写+分步给分长输出），46 人班要等半小时以上；
        # 并发 N 路近似 N 倍提速，429 由 llm_client 退避+备用接口兜底。
        try:
            self._llm_workers = max(1, min(4, int(self.cfg["llm"].get("workers", 3))))
        except (TypeError, ValueError):
            self._llm_workers = 3
        self.scan_tpl_var = tk.StringVar()
        self.scan_dev_var = tk.StringVar()
        self.subject_var = tk.StringVar()

        self._build_template_tab()
        self._build_answer_tab()
        self._build_scan_tab()
        self._build_report_tab()
        self._build_portrait_tab()
        self._build_settings_tab()
        self._refresh_templates()
        self._auto_load_roster()
        self._refresh_devices()
        self._refresh_answer_table()   # 启动时把已保存的标答渲染进表格
        self._init_subject()           # 学科初始化（会按学科覆盖上面的答案/设置）
        # 启动默认落在「标准答案」录入页——老师开软件第一件事就是录/核对标答
        nb.select(self.tab_answer)

        # 学情画像（v1.23.0）：后台建库（建表+初始维度+知识点导入+名单同步），
        # 完成后原地转入自动备份巡检线程；不阻塞界面启动
        self._portrait_win = None
        self._portrait_stop = threading.Event()
        self._portrait_ready = threading.Event()   # 建库结束（成败都置位）
        # 后台线程（LLM 批改池 + 画像建库）在主窗口映射之后再启动
        # （v1.27.2：初始化途中先起线程会让 Win11 任务栏按钮回落到
        # Tk 自带的鹅毛笔图标，实测复现；映射后启动则正常）。
        self.root.after(600, self._start_background_threads)
        self.root.after(700, lambda: self._run_bg(self._cleanup_storage))

    def _start_background_threads(self):
        """主窗口映射后启动后台线程（LLM 批改池 + 画像建库）。
        都在用户开始扫描之前就位，不影响任何功能时序。"""
        for _i in range(getattr(self, "_llm_workers", 3)):
            threading.Thread(target=self._llm_queue_loop, daemon=True,
                             name=f"llm-grading-{_i}").start()
        self._portrait_init = threading.Thread(target=self._init_portrait_db,
                                               daemon=True)
        self._portrait_init.start()

    def _run_bg(self, fn):
        threading.Thread(target=fn, daemon=True).start()

    def _cleanup_storage(self):
        """存储清理（v1.27.9 规则改版，具体策略见 app/storage.py）：
          1) 英语学科扫描数据全量保留（storage.keep_english_scans，默认
             开）——本地 OCR 样本收集期（喂 2000 张英语卡），扫描图不可
             删；适配完成后把该开关改 false 即恢复统一策略；
          2) 其它学科保留「最近扫描的 N 个扫描日」（storage.retention_days，
             默认 3）——按批次目录名里的扫描日期取最近 N 个日期，不是按
             当前时间往前推 72 小时（两周没扫后补扫，更早的扫描日照样按
             「最近 N 个扫描日」保留）；
          3) 调试图跟随扫描批次（英语批次的调试图同享豁免）；
          4) 被删批次的录入记录连同按它算出的成绩表一起清除（英语学科
             记录不动）。
        只删「时间戳命名」的批次/调试目录，其他文件/目录一律不动。"""
        from .logutil import log, log_exc
        from .storage import cleanup_storage
        try:
            st = self.cfg.get("storage") or {}
            try:
                days = max(1, int(st.get("retention_days", 3)))
            except (TypeError, ValueError):
                days = 3
            from . import config as cfgmod
            _base = cfgmod.data_root()
            cleanup_storage(
                scans_dir=self.cfg["paths"].get("scans_dir"),
                debug_dir=os.path.join(
                    self.cfg["paths"].get("output_dir", ""), "debug"),
                subjects_dir=os.path.join(_base, "subjects"),
                days=days,
                keep_english=bool(st.get("keep_english_scans", True)),
                log=lambda msg: (log(msg),
                                 self.root.after(0, lambda: self._log(msg))),
            )
        except Exception as e:
            log_exc("存储清理失败", e)

    # ---- 学科：独立保存/切换/清除 ----
    def _init_subject(self):
        """启动时确定初始学科并载入其答案/设置/录入数据。
        旧版顶层的 answer_key / objective_segments 一次性迁移进初始学科。"""
        names = list(dict.fromkeys(SUBJECT_PRESETS + self.subjects.names()))
        for combo in ("ans_subj_combo", "scan_subj_combo"):
            if hasattr(self, combo):
                getattr(self, combo)["values"] = names
        cur = self.cfg["scan"].get("subject", "") or "未分科"
        if cur not in names:
            cur = "未分科"
        if not self.subjects.names():
            st = self.subjects.load_settings(cur)
            if not st:
                st = {}
                if self.cfg.get("answer_key"):
                    st["answer_key"] = dict(self.cfg["answer_key"])
                if self.cfg["scan"].get("objective_segments"):
                    st["objective_segments"] = self.cfg["scan"]["objective_segments"]
                if self.cfg["scan"].get("sub_max_text"):
                    st["sub_max_text"] = self.cfg["scan"]["sub_max_text"]
                if st:
                    self.subjects.save_settings(cur, st)
                    self._log(f"已把旧版答案/客观题设置迁移到学科「{cur}」")
        self._apply_subject(cur, save_previous=False)

    def _on_subject_selected(self, _evt=None):
        if self._scanning:
            self.subject_var.set(self.subject_name)
            messagebox.showwarning("提示", "正在扫描/识别，请等完成后再切换学科")
            return
        name = self.subject_var.get()
        if not name or name == self.subject_name:
            return
        self._apply_subject(name)

    def _apply_subject(self, name, save_previous=True):
        """切换到学科 name：先把当前学科落盘，再整体载入新学科的
        答案/客观题设置/主观满分/模板/录入数据。"""
        if save_previous and self.subject_name and name != self.subject_name:
            self._save_subject_state()
        self.subject_name = name
        self.subject_var.set(name)
        st = self.subjects.load_settings(name)
        self.answer_key = {}
        for k, v in (st.get("answer_key") or {}).items():
            try:
                self.answer_key[int(k)] = v
            except (TypeError, ValueError):
                pass
        self.obj_segments = [dict(s) for s in (st.get("objective_segments") or [])]
        self._obj_refresh_tree()
        self.sub_max_var.set(st.get("sub_max_text", ""))
        # 批阅大题勾选要在模板载入（触发复选框重建）之前解析好
        raw = st.get("sub_read")
        self._sub_read_sel = (set(str(x) for x in raw)
                              if isinstance(raw, (list, tuple)) and raw
                              else None)      # 旧版字符串值（全部/前N题）一律回到默认全选
        tpl_name = st.get("template", "")
        if tpl_name and tpl_name in list(self.tpl_list.get(0, "end")):
            self.scan_tpl_var.set(tpl_name)
            self._load_tpl_from_combo()
        if st.get("subjective_mode") in ("none", "omr", "llm", "fill_ocr"):
            self.subjective_mode.set(st["subjective_mode"])
        self._apply_sub_read_visibility()
        self._data_ans_sig = st.get("data_ans_sig", "")
        self._ans_nagged = False
        # 录入数据独立：换学科即换一套。v1.16.0：成绩计算结果（students）
        # 随学科存盘，重启/切换后原样恢复显示，不必再点「计算成绩」。
        (self.omr_results, self.overrides, saved_students,
         self.report_stats) = self.subjects.load_results(name)
        self.students = saved_students or []
        if (self.students and self.omr_results
                and len(self.students) == len(self.omr_results)):
            for st, res in zip(self.students, self.omr_results):
                st["_omr"] = res          # 存盘剔除的识别明细按位置回填
        self.tree.delete(*self.tree.get_children())
        self.preview_tree.delete(*self.preview_tree.get_children())
        self.preview_stats.config(text="")
        self._row_img = {}
        self._batch_pages = [r.get("_img") for r in self.omr_results
                             if r.get("_img") and os.path.exists(r["_img"])]
        self.last_scan_dir = None
        self.exam_cls.set("")
        if self.students:
            self._render_results()      # 已算好的成绩原样恢复显示
        self._refresh_class_tree()
        self._refresh_answer_table()
        # 成绩单「科目」栏联动（仍可手改）
        if name != "未分科":
            self.exam_subj.delete(0, "end")
            self.exam_subj.insert(0, name)
        self.cfg["scan"]["subject"] = name
        try:
            save_config(self.cfg)
        except Exception:
            pass
        n = len(self.omr_results)
        msg = f"当前学科：{name}（标答 {len(self.answer_key)} 题、录入 {n} 条数据）"
        if n:
            msg += "，点「计算成绩」可出分"
        self._log(msg)

    def _save_subject_state(self):
        """当前学科的答案/设置/录入数据落盘（切换学科与退出时调用）。"""
        if not self.subject_name:
            return
        st = {
            "answer_key": {str(k): v for k, v in self.answer_key.items()},
            "objective_segments": self.obj_segments,
            "sub_max_text": self.sub_max_var.get(),
            "template": self.scan_tpl_var.get(),
            "subjective_mode": self._sub_mode(),
            "sub_read": (sorted(getattr(self, "_sub_read_sel", None) or [])
                         if getattr(self, "_sub_read_sel", None) else ""),
            "data_ans_sig": getattr(self, "_data_ans_sig", ""),
        }
        try:
            self.subjects.save_settings(self.subject_name, st)
            self.subjects.save_results(
                self.subject_name,
                self._jsonable_results(self.omr_results), self.overrides,
                students=self._jsonable_students(self.students),
                report_stats=getattr(self, "report_stats", None))
        except Exception as e:
            self._log(f"⚠ 学科数据保存失败（{self.subject_name}）：{e}")

    @staticmethod
    def _jsonable_results(results):
        """识别结果去掉 aligned 图像（numpy 数组不可 JSON 化，界面也不用）。"""
        return [{k: v for k, v in r.items() if k != "aligned"} for r in results]

    @staticmethod
    def _jsonable_students(students):
        """成绩记录去掉 _omr 引用（恢复时按位置从 omr_results 回填）。"""
        return [{k: v for k, v in s.items() if k != "_omr"} for s in students]

    def _on_close(self):
        try:
            self._save_subject_state()
        except Exception:
            pass
        try:
            self._portrait_stop.set()      # 学情画像备份线程退出
        except Exception:
            pass
        self.root.destroy()

    # ---- 名单自动加载（上次导入的名单路径记在 config.json 里）----
    def _auto_load_roster(self):
        rp = self.cfg.get("paths", {}).get("roster_path", "")
        if not (rp and os.path.exists(rp)):
            # 兜底：自动识别程序目录下的 名单模板.csv（便携版 data 目录 / 源码版项目根）
            from . import config as cfgmod
            base = cfgmod.data_root()
            guess = os.path.join(base, "名单模板.csv")
            if os.path.exists(guess):
                rp = guess
                self.cfg["paths"]["roster_path"] = rp
                try:
                    save_config(self.cfg)
                except Exception:
                    pass
        if rp and os.path.exists(rp):
            try:
                self.roster = grading.Roster()
                self.roster.load(rp)
                self.roster_label.config(
                    text=f"名单：{os.path.basename(rp)}（{len(self.roster.rows)}人）")
                self._log(f"已自动加载名单：{rp}（{len(self.roster.rows)}人）")
                self._auto_no_prefix()   # 启动自动加载名单后同样推断前缀
            except Exception as e:
                self._log(f"名单自动加载失败：{e}")

    # ================= 页签1：模板 =================
    def _build_template_tab(self):
        f = self.tab_template
        left = ttk.Frame(f)
        left.pack(side="left", fill="y", padx=8, pady=8)
        ttk.Label(left, text="已有模板：").pack(anchor="w")
        self.tpl_list = tk.Listbox(left, width=40, height=14)
        self.tpl_list.pack(fill="y", expand=True)
        self.tpl_list.bind("<<ListboxSelect>>", self._on_tpl_select)
        btns = ttk.Frame(left)
        btns.pack(fill="x", pady=6)
        ttk.Button(btns, text="扫描一张并建模板", command=self.open_calib_scan).pack(fill="x")
        ttk.Button(btns, text="新建/校准模板", command=self.open_calib).pack(fill="x")
        ttk.Button(btns, text="导入模板…", command=self.import_template).pack(fill="x")
        ttk.Button(btns, text="编辑选中模板", command=self.open_calib_edit).pack(fill="x")
        ttk.Button(btns, text="删除选中模板", command=self.delete_template).pack(fill="x")

        right = ttk.Frame(f)
        right.pack(side="left", fill="both", expand=True, padx=8, pady=8)
        self.tpl_info = tk.Text(right, height=26, width=70)
        self.tpl_info.pack(fill="both", expand=True)

    def _refresh_templates(self):
        self.tpl_list.delete(0, "end")
        fns = []
        for fn, path in tmpl.list_templates(self.cfg["paths"]["templates_dir"]):
            self.tpl_list.insert("end", fn)
            fns.append(fn)
        # 「扫描与识别」页的模板下拉框与左侧列表同步
        for combo in ("scan_tpl_combo", "ans_tpl_combo"):
            if hasattr(self, combo):
                w = getattr(self, combo)
                w["values"] = fns
        if fns and self.scan_tpl_var.get() not in fns:
            self.scan_tpl_var.set("")
        self.tpl_info.delete("1.0", "end")
        self.tpl_info.insert("end",
            "模板 = 一张答题卡的版式描述（考号区/选择题区/主观分区 + 计分方案）。\n\n"
            "使用步骤：\n"
            " 1) 点「扫描一张并建模板」：直接调用扫描仪扫一张答题卡\n"
            "    （最好用空白卡，300dpi，自动识别最准；或先在扫描仪软件里\n"
            "    扫好图，点「新建/校准模板」打开那张图）；\n"
            " 2) 程序自动检测网格并自动猜好用途（考号/选择题/分数条），\n"
            "    你核对彩色框，不对的删掉再拖框重选；\n"
            " 3) 保存模板后，模板里会带一张预览图，以后点「编辑选中模板」\n"
            "    直接打开预览图，不用再找扫描图；\n"
            " 4) 回到「扫描与识别」页签选择该模板即可批量阅卡。\n\n"
            "标准卡和自制卡各做一个模板，以后直接复用。")

    def _on_tpl_select(self, _evt=None):
        sel = self.tpl_list.curselection()
        if not sel:
            return
        fn = self.tpl_list.get(sel[0])
        path = os.path.join(self.cfg["paths"]["templates_dir"], fn)
        try:
            self.template = tmpl.load_template(path)
            self.template_path = path
            self.scan_tpl_combo.set(fn)   # 扫描页下拉框同步显示当前模板
            self._adopt_template_prefix()  # 本机前缀为空时采用模板自带 00064
            self._inject_no_prefix()      # 考号前缀跟着模板走（v1.30.7：
            # 此前只有扫描页下拉路径注入，模板页列表选模板后免识别前缀
            # 不生效——2026-11-05 物理批 00064 前缀逐位识别实踩）
            self.tpl_info.delete("1.0", "end")
            shown = {k: v for k, v in self.template.items() if k != "preview_jpg"}
            if self.template.get("preview_jpg"):
                shown["preview_jpg"] = "<内置预览图，仅编辑模板时显示用>"
            self.tpl_info.insert("end", json.dumps(shown, ensure_ascii=False, indent=2))
        except Exception as e:
            messagebox.showerror("读取失败", str(e))

    def import_template(self):
        """导入模板文件：本程序 .json/.txt 直接入库；阅卷精灵导出 txt 自动转换。"""
        p = filedialog.askopenfilename(
            title="选择模板文件（本程序 .json/.txt，或阅卷精灵导出的 .txt）",
            filetypes=[("模板", "*.json *.txt"), ("所有", "*.*")])
        if not p:
            return
        try:
            t, path = tmpl.import_template_file(p, self.cfg["paths"]["templates_dir"])
        except Exception as e:
            messagebox.showerror("导入失败", str(e))
            return
        self._refresh_templates()
        ch = t.get("grids", {}).get("choices", [])
        chs = ch if isinstance(ch, list) else ([ch] if isinstance(ch, dict) else [])
        n_choice = sum(int(g.get("rows", 0)) for g in chs)
        self._log(f"已导入模板：{t.get('name')} → {path}"
                  f"（选择题 {n_choice} 题）")
        messagebox.showinfo(
            "导入完成", f"已导入模板：{t.get('name')}\n选择题 {n_choice} 题\n\n"
            "可到「标准答案」/「试卷录入」页的模板下拉框选择使用。")

    def open_calib(self):
        root2 = tk.Toplevel(self.root)
        CalibApp(root2)
        self.root.wait_window(root2)
        self._refresh_templates()

    def open_calib_scan(self):
        root2 = tk.Toplevel(self.root)
        app = CalibApp(root2)
        # 打开校准窗口后直接触发扫描（扫描完成后自动载入并检测网格）
        app.scan_image()
        self.root.wait_window(root2)
        self._refresh_templates()

    def open_calib_edit(self):
        if not self.template_path:
            messagebox.showwarning("提示", "请先选中一个模板")
            return
        try:
            t = copy.deepcopy(self.template) if self.template \
                else tmpl.load_template(self.template_path)
        except Exception:
            t = None
        root2 = tk.Toplevel(self.root)
        app = CalibApp(root2, template=t, template_path=self.template_path)
        if not (t or {}).get("preview_jpg"):
            # 旧模板没存预览图：要么打开一张对应扫描图当底图，要么直接补建/删除网格
            messagebox.showinfo(
                "提示",
                "这个模板还没有内置预览图（旧模板）。\n\n"
                "· 可点「打开答题卡图」载入对应扫描图核对网格；\n"
                "· 不打开也能拖框补建、删除网格；\n"
                "· 保存一次后预览图会存进模板，下次编辑直接显示，不用再找图。")
        self.root.wait_window(root2)
        self._refresh_templates()
        # 保存后模板文件已更新，重新读一遍
        try:
            self.template = tmpl.load_template(self.template_path)
        except Exception:
            pass

    def delete_template(self):
        sel = self.tpl_list.curselection()
        if not sel:
            return
        fn = self.tpl_list.get(sel[0])
        if messagebox.askyesno("确认", f"删除模板 {fn}？"):
            try:
                os.remove(os.path.join(self.cfg["paths"]["templates_dir"], fn))
                self._refresh_templates()
            except Exception as e:
                messagebox.showerror("删除失败", str(e))

    # ================= 页签2：标准答案 =================
    def _build_answer_tab(self):
        """大屏（1920×1080 全屏）排布：左边整块给标答表，右边一列窄栏依次放
        操作按钮 / 客观题设置 / 主观满分 / 批改方式，底部一行工作流提示。
        原来表格和按钮挤在同一个 grid 里、下方大片空白，1080P 上很难用。"""
        f = self.tab_answer
        top = ttk.LabelFrame(f, text="学科与扫描（学科决定答案/设置/录入数据独立保存）")
        top.pack(fill="x", padx=12, pady=(10, 6))
        ttk.Label(top, text="学科:").grid(row=0, column=0, padx=(8, 2), pady=6, sticky="e")
        self.ans_subj_combo = ttk.Combobox(top, width=10, state="readonly",
                                           textvariable=self.subject_var)
        self.ans_subj_combo.grid(row=0, column=1, padx=(2, 16), sticky="w")
        self.ans_subj_combo.bind("<<ComboboxSelected>>", self._on_subject_selected)
        ttk.Label(top, text="答题卡模板:").grid(row=0, column=2, padx=(0, 2), sticky="e")
        self.ans_tpl_combo = ttk.Combobox(top, width=30, state="readonly",
                                          textvariable=self.scan_tpl_var)
        self.ans_tpl_combo.grid(row=0, column=3, padx=(2, 16), sticky="w")
        self.ans_tpl_combo.bind("<<ComboboxSelected>>",
                                lambda e: self._load_tpl_from_combo())
        ttk.Label(top, text="扫描仪:").grid(row=0, column=4, padx=(0, 2), sticky="e")
        self.ans_dev_combo = ttk.Combobox(top, width=34, state="readonly",
                                          textvariable=self.scan_dev_var)
        self.ans_dev_combo.grid(row=0, column=5, padx=(2, 8), sticky="w")
        self.ans_dev_combo.bind("<<ComboboxSelected>>", self._on_dev_selected)
        ttk.Button(top, text="刷新", command=self._refresh_devices).grid(
            row=0, column=6, padx=(0, 10))
        top.columnconfigure(7, weight=1)     # 右侧吃掉多余宽度，控件不被拉开

        body = ttk.Frame(f)
        body.pack(fill="both", expand=True, padx=12, pady=6)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)

        ansf = ttk.LabelFrame(body, text="标准答案（点选项方块改答案，多选点多个；双击「标答」手输）")
        ansf.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        self.ans_frm = ttk.Frame(ansf)
        self.ans_frm.pack(fill="both", expand=True, padx=8, pady=8)
        self.ans_canvas = None       # 表格主体（v2.4.0 画布小方块版）
        self.ans_head = None         # 固定表头
        self._ans_chip_rects = {}    # (题号, 字母) -> 方块 polygon id（测试用）
        self._ans_rows = []
        self._ans_opt_cols = []
        self._build_ans_table()

        side = ttk.Frame(body)
        side.grid(row=0, column=1, sticky="ns")
        side.columnconfigure(0, weight=1, uniform="sidebtn")
        side.columnconfigure(1, weight=1, uniform="sidebtn")
        btns = [("手动输入答案", self.input_answer),
                ("扫描标准答案卡", self.scan_answer_key),
                ("从图片导答案…", self.import_answer_key),
                ("客观题知识点映射…", self.map_objective_kp_dialog),
                ("清空答案", self.clear_answer)]
        for i, (txt, cmd) in enumerate(btns):
            r, c = divmod(i, 2)
            ttk.Button(side, text=txt, command=cmd).grid(
                row=r, column=c, sticky="ew", pady=3,
                padx=(0, 6) if c == 0 else (6, 0))

        objf = ttk.LabelFrame(side, text="客观题设置（分段：题号范围 + 题型 + 分值）")
        objf.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        obj_frm = ttk.Frame(objf)
        obj_frm.pack(fill="x", padx=8, pady=(6, 2))
        self.obj_start = tk.StringVar()
        self.obj_end = tk.StringVar()
        self.obj_type = tk.StringVar(value="单选")
        self.obj_pts = tk.StringVar()
        self.obj_partial = tk.StringVar()
        # 题号/分值：手输 + 点箭头/滚轮微调（见 _NumEntry；Spinbox 在
        # 老师机器上打不了字，2026-11-30 反馈后换回组合控件）
        for r, items in enumerate([
                [("开始题号", self.obj_start, dict(step=1, minimum=1)),
                 ("结束题号", self.obj_end, dict(step=1, minimum=1))],
                [("每题分", self.obj_pts,
                  dict(step=0.5, minimum=0, decimals=1)),
                 ("部分分", self.obj_partial,
                  dict(step=0.5, minimum=0, decimals=1))]]):
            for j, (lab, var, opts) in enumerate(items):
                ttk.Label(obj_frm, text=lab).grid(row=r, column=j * 2, sticky="e",
                                                  padx=(0 if j else 0, 4), pady=2)
                _NumEntry(obj_frm, var, width=6, **opts).grid(
                    row=r, column=j * 2 + 1, sticky="w", padx=(0, 12), pady=2)
        ttk.Label(obj_frm, text="题型").grid(row=0, column=4, sticky="e", padx=(0, 4))
        ttk.Combobox(obj_frm, textvariable=self.obj_type, width=6,
                     values=["单选", "多选"], state="readonly").grid(
            row=0, column=5, sticky="w")
        ttk.Button(obj_frm, text="添加", command=self.obj_add_segment).grid(
            row=1, column=4, columnspan=2, sticky="ew", pady=2)
        cols = ("开始题号", "结束题号", "满分", "部分分", "类型")
        self.obj_tree = ttk.Treeview(objf, columns=cols, show="headings",
                                     height=4)
        for c, w in zip(cols, (78, 78, 66, 66, 66)):
            self.obj_tree.heading(c, text=c)
            self.obj_tree.column(c, width=w, anchor="center", stretch=True)
        self.obj_tree.pack(fill="x", padx=8, pady=(4, 2))
        obtn = ttk.Frame(objf)
        obtn.pack(fill="x", padx=8, pady=(2, 8))
        ttk.Button(obtn, text="删除选中", command=self.obj_del_segment).pack(
            side="left")
        ttk.Button(obtn, text="应用设置", command=self.apply_score_map).pack(
            side="right")
        self.obj_segments = list(self.cfg["scan"].get("objective_segments", []))
        self._obj_refresh_tree()

        subf = ttk.LabelFrame(side, text="主观满分（智能批改按此满分提示；空=用模板里的满分）")
        subf.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        srow = ttk.Frame(subf)
        srow.pack(fill="x", padx=8, pady=6)
        ttk.Label(srow, text="如 主观1:20, 主观2:30").grid(row=0, column=0,
                                                            sticky="w", padx=(0, 6))
        self.sub_max_var = tk.StringVar(
            value=self.cfg["scan"].get("sub_max_text", ""))
        self.sub_max_entry = ttk.Entry(srow, textvariable=self.sub_max_var, width=24)
        self.sub_max_entry.grid(row=0, column=1, sticky="we")
        srow.columnconfigure(1, weight=1)

        modef = ttk.LabelFrame(side, text="主观题批改方式")
        modef.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        self.subjective_mode = tk.StringVar(value="none")  # none/omr/llm，默认不批阅
        mrow = ttk.Frame(modef)
        mrow.pack(fill="x", padx=8, pady=(6, 2))
        for i, (val, txt) in enumerate([("none", "不批阅"), ("omr", "涂卡识别"),
                                        ("llm", "智能阅主观题"),
                                        ("fill_ocr", "本地OCR批改填空")]):
            ttk.Radiobutton(mrow, text=txt, variable=self.subjective_mode,
                            value=val, command=self._on_sub_mode_toggle).grid(
                row=i // 2, column=i % 2, sticky="w", pady=1,
                padx=(0, 8) if i % 2 == 0 else 0)
        brow = ttk.Frame(modef)
        brow.pack(fill="x", padx=8, pady=(2, 8))
        ttk.Button(brow, text="题干/评分标准…",
                   command=lambda: self._open_llm_subject_dialog(check=False)
                   ).pack(side="left")
        # 批阅大题复选框（v1.27.2）：只改某道大题就只勾那道题——未勾的
        # 分数条不读、不再报「分数未识别」打扰。仅「涂卡识别」模式下显示
        # （智能阅按答题区截图走、不批阅不读分，都用不到分数条）。
        self.sub_read_frame = ttk.Frame(brow)
        ttk.Label(self.sub_read_frame, text="批阅大题:").pack(side="left")
        self.sub_read_vars = {}
        self._sub_read_sel = None            # None=全部（默认）
        self._rebuild_sub_read_checks()

        ttk.Label(f, foreground=theme.FG_2, justify="left", text=
            "工作流（同阅卷精灵）：选学科 → 扫描只识别不算分 → 「单科成绩」页点「计算成绩」"
            "→ 勾班级 → 打印预览 → 打印；标答/客观题设置/录入数据按学科独立保存").pack(
            fill="x", padx=14, pady=(0, 8))

    # ================= 页签3：试卷录入 =================
    def _build_scan_tab(self):
        f = self.tab_scan
        top = ttk.LabelFrame(f, text="扫描设置")
        top.pack(fill="x", padx=8, pady=6)
        ttk.Label(top, text="模板:").grid(row=0, column=0, padx=4, pady=4)
        self.scan_tpl_combo = ttk.Combobox(top, width=24, state="readonly",
                                           textvariable=self.scan_tpl_var)
        self.scan_tpl_combo.grid(row=0, column=1, padx=4)
        self.scan_tpl_combo.bind("<<ComboboxSelected>>", lambda e: self._load_tpl_from_combo())
        ttk.Label(top, text="模式:").grid(row=0, column=2, padx=4)
        self.scan_mode = ttk.Combobox(top, width=8, state="readonly",
                                      values=["自动进纸(ADF)", "平板"])
        self.scan_mode.set("自动进纸(ADF)")
        self.scan_mode.grid(row=0, column=3, padx=4)
        ttk.Label(top, text="DPI:").grid(row=0, column=4, padx=4)
        self.scan_dpi = ttk.Combobox(top, width=6, state="readonly", values=["200", "300", "400", "600"])
        self.scan_dpi.set("300")
        self.scan_dpi.grid(row=0, column=5, padx=4)
        # 第4行：操作按钮独立成行——和设置挤一行时，1080 宽窗口放不下
        # 「清除录入数据」会被裁掉；也不能放 row=1（那行是扫描仪/学科选择，
        # 2026-10-25 实测叠在一起）
        ttk.Button(top, text="开始扫描", command=self.scan_and_recognize).grid(
            row=3, column=0, padx=8, pady=(2, 4), sticky="w")
        ttk.Button(top, text="停止扫描", command=self.stop_scan).grid(
            row=3, column=1, padx=4, pady=(2, 4), sticky="w")
        ttk.Button(top, text="仅识别已有图片…", command=self.recognize_images).grid(
            row=3, column=2, padx=4, pady=(2, 4), sticky="w")
        ttk.Button(top, text="清除录入数据", command=self.clear_scan_data).grid(
            row=3, column=3, padx=4, pady=(2, 4), sticky="w")
        # 计算成绩（v1.30.11）：扫描页直出分，不必切「单科成绩」页；
        # 与「单科成绩」页同一 calculate_scores 链路（重算+落盘+提示）
        ttk.Button(top, text="计算成绩", command=self.calculate_scores).grid(
            row=3, column=5, padx=(16, 4), pady=(2, 4), sticky="w")
        # 固定竖条纹清除（v1.27.3）：传感器坏元/玻璃灰尘的贯穿竖纹逐列校正
        self.stripes_fix_var = tk.BooleanVar(
            value=bool(self.cfg["scan"].get("stripes_fix", True)))
        ttk.Checkbutton(top, text="固定条纹清除",
                        variable=self.stripes_fix_var,
                        command=self._on_stripes_toggle).grid(
            row=3, column=4, padx=4, pady=(2, 4), sticky="w")
        # 主观题后台批改进度条（v1.25.11）：只在标答页选了「智能阅主观题」
        # 或「本地OCR批改填空」时才显示（见 _apply_llm_bar_visibility）
        self.llm_bar = ttk.Frame(top)
        self.llm_bar.grid(row=4, column=0, columnspan=6, sticky="w",
                          padx=8, pady=(0, 4))
        self.llm_progress_var = tk.StringVar(value="主观题后台批改：空闲")
        ttk.Label(self.llm_bar, textvariable=self.llm_progress_var,
                  foreground=theme.OK).pack(side="left")
        ttk.Button(self.llm_bar, text="停止批阅",
                   command=self.stop_llm_grading).pack(side="left",
                                                       padx=(12, 4))
        ttk.Button(self.llm_bar, text="重试失败的批改",
                   command=self.retry_failed_llm).pack(side="left")
        # 第3行：红卡开关（红色套印卡去红底）
        self.dropout_red_var = tk.BooleanVar(
            value=bool(self.cfg["scan"].get("dropout_red", False)))
        ttk.Checkbutton(
            top, text="红色套印卡(去红底)",
            variable=self.dropout_red_var,
            command=self._on_dropout_toggle).grid(row=2, column=0, padx=4,
                                                  pady=(0, 4), sticky="w")
        self.dropout_hint = ttk.Label(
            top, text="红卡模式扫彩色后取红通道：红底消失、淡黑涂点可读；"
                      "须黑/蓝笔填涂（红笔会一起消失）")
        self.dropout_hint.grid(row=2, column=1, columnspan=5, sticky="w")
        self.faint_fallback_var = tk.BooleanVar(
            value=bool(self.cfg["scan"].get("faint_fallback", True)))
        ttk.Checkbutton(
            top, text="淡涂兜底识别",
            variable=self.faint_fallback_var,
            command=self._on_faint_toggle).grid(row=2, column=6, sticky="w")
        self.faint_hint = ttk.Label(
            top, text="读出偏淡的涂点并标?号提醒核对")
        self.faint_hint.grid(row=2, column=7, columnspan=2, sticky="w")
        # 传感器误报容错不再放界面上：DR-G2090 的灰尘/卡纸误报是固件里的
        # 脏污锁存，软件侧唯一有用的补救就是「首页误报重开会话再试一轮」，
        # 而它没有"不想开"的场景（已扫到页就不重试，不会重复扫卡）。
        # 所以逻辑静默常开，见 _do_scan_* 里 retry_on_jam(enabled=True)。
        # 第2行：学科 + 扫描仪选择（只列出当前电脑检测到的设备）
        ttk.Label(top, text="扫描仪:").grid(row=1, column=0, padx=4, pady=4)
        self.scan_dev_combo = ttk.Combobox(top, width=30, state="readonly",
                                           textvariable=self.scan_dev_var)
        self.scan_dev_combo.grid(row=1, column=1, columnspan=2, padx=4, sticky="w")
        self.scan_dev_combo.bind("<<ComboboxSelected>>", self._on_dev_selected)
        ttk.Button(top, text="刷新", command=self._refresh_devices).grid(
            row=1, column=3)
        ttk.Label(top, text="学科:").grid(row=1, column=4, padx=4)
        self.scan_subj_combo = ttk.Combobox(top, width=8, state="readonly",
                                            textvariable=self.subject_var)
        self.scan_subj_combo.grid(row=1, column=5, padx=4)
        self.scan_subj_combo.bind("<<ComboboxSelected>>", self._on_subject_selected)
        self.dev_status = ttk.Label(top, text="未检测（点「刷新」检测扫描仪）")
        self.dev_status.grid(row=1, column=6, columnspan=3, sticky="w", padx=8)

        # 名单
        rfrm = ttk.Frame(f)
        rfrm.pack(fill="x", padx=8, pady=4)
        ttk.Label(rfrm, text="名单:").pack(side="left")
        self.roster_label = ttk.Label(rfrm, text="未导入名单")
        self.roster_label.pack(side="left", padx=8)
        ttk.Button(rfrm, text="导入名单…", command=self.load_roster).pack(side="left")
        # 考号固定前缀免识别（v1.27.3）：名单考号前几位全员相同时（如
        # 00064），这几位不识别、拼号直接补上，只读其余位；前缀位仍采样
        # 作校准（读出不符打旗标）。导入名单后自动按名单推断，可手改。
        ttk.Label(rfrm, text="考号前缀免识别:").pack(side="left", padx=(10, 0))
        self.no_prefix_var = tk.StringVar(
            value=str(self.cfg["scan"].get("no_prefix", "") or ""))
        self.no_prefix_ent = ttk.Entry(rfrm, textvariable=self.no_prefix_var,
                                       width=8)
        self.no_prefix_ent.pack(side="left", padx=4)
        ttk.Label(rfrm, text="（随名单自动更新；清空=逐位识别）",
                  foreground=theme.FG_2).pack(side="left")
        self.no_prefix_var.trace_add("write", self._on_no_prefix_change)
        ttk.Button(rfrm, text="打开扫描文件夹", command=self.open_scan_folder).pack(
            side="right")
        ttk.Button(rfrm, text="预览原图", command=self.preview_scan_image).pack(
            side="right", padx=(0, 6))
        ttk.Button(rfrm, text="导出明细CSV", command=self.export_detail_csv).pack(
            side="right", padx=(0, 6))
        ttk.Button(rfrm, text="一键清除异常卡", command=self.clear_abnormal_cards).pack(
            side="right", padx=(0, 6))

        # 结果表（v1.16.0：答题明细拆为逐题列，列头=数字题号，动态生成）
        resf = ttk.LabelFrame(f, text="识别结果（每扫一张实时出结果；双击行=大图综合窗"
                                      "（改学号/改分/删除都在窗内）；点客观分格/主观分 Z 格=就地改分；"
                                      "点列头=按列排序；右键行=原图/删除/重识别）")
        resf.pack(fill="both", expand=True, padx=8, pady=4)
        self._resf = resf
        self._qcols = None                 # 当前逐题列题号（None=初始单列）
        self._build_result_tree(None)

        self.log = tk.Text(f, height=8, width=100)
        self.log.pack(fill="x", padx=8, pady=6)
        self.log.config(state="disabled")

    def _sub_keys(self):
        """主观题键列表（分数条优先，无则 LLM 作文区），映射 Z1..Zn 列。"""
        t = self.template or {}
        keys = list((t.get("sub_score_grids") or {}).keys())
        if not keys:
            keys = list((t.get("essay_regions") or {}).keys())
        return keys

    def _build_result_tree(self, qnos):
        """（重）建结果表（v1.16.0 第 7 条）：基础列 + 逐题列（列头=数字题号，
        按 _obj_qset() 动态生成）；qnos=None 时用单列「答题明细」占位。
        v1.25.6：标记列移到考号后；主观分拆成 Z1..Zn 列（有分显示分，
        没涂显示 —）。列数随分段/主观题数变化，变化时销毁重建。"""
        zcols = tuple(f"Z{i + 1}" for i in range(len(self._sub_keys())))
        if (getattr(self, "tree", None) is not None
                and qnos == self._qcols and zcols == getattr(self, "_zcols", None)):
            return
        if getattr(self, "tree", None) is not None:
            self.tree.destroy()
            self._row_img = {}
            self._res_iid = {}
        # 旧滚动条也必须销毁：只删 tree 的话每次换模板/切学科都会再叠一对，
        # 底部堆出好几条滚动条（2026-11-26 用户反馈）
        for w in getattr(self, "_res_scrollbars", ()):
            try:
                w.destroy()
            except Exception:
                pass
        self._res_scrollbars = []
        base_cols = ("考号", "姓名", "班级", "客观分") + zcols \
            + ("总分", "名次")
        if qnos:
            cols = base_cols + tuple(str(q) for q in qnos) + ("标记",)
        else:
            cols = base_cols + ("答题明细", "标记")
        self._qcols = qnos
        self._zcols = zcols
        self.tree = ttk.Treeview(self._resf, columns=cols, show="headings",
                                 height=12)
        widths = {"考号": 86, "姓名": 64, "班级": 46, "客观分": 48,
                  "总分": 48, "名次": 42, "标记": 110, "答题明细": 300}
        for c in cols:
            # 点列头排序（v1.30.11）：所有列可排，同列再点反向
            self.tree.heading(c, text=c,
                              command=lambda _c=c: self._sort_results_by(_c))
            w = widths.get(c, 34)          # Z 列/逐题列 34px 紧凑
            anchor = "w" if c == "标记" else "center"
            self.tree.column(c, width=w, anchor=anchor, stretch=(c == "标记"))
        self._sort_col = None              # 重建表后排序状态复位（无箭头）
        # 先给两条滚动条让位、再放表格：表格列多时请求宽度会超过窗口，
        # pack 若先放表格会占满整行，把滚动条挤成 1px（2026-11-26 实测）
        sb = ttk.Scrollbar(self._resf, orient="vertical",
                           command=self.tree.yview)
        sb.pack(side="right", fill="y")
        hsb = ttk.Scrollbar(self._resf, orient="horizontal",
                            command=self.tree.xview)
        hsb.pack(side="bottom", fill="x")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.configure(yscrollcommand=sb.set)
        self._res_hsb = hsb
        self._res_hsb_shown = True

        def _on_xview(lo, hi):
            hsb.set(lo, hi)
            self._sync_res_hsb()

        self.tree.configure(xscrollcommand=_on_xview)
        # xscrollcommand 只在内容变化时触发；窗口/表格尺寸变化要靠 Configure
        self.tree.bind("<Configure>", lambda e: self._sync_res_hsb(), add="+")
        self.root.after_idle(self._sync_res_hsb)
        self._res_scrollbars = [sb, hsb]
        self.tree.bind("<Double-1>", self.on_row_double_click)
        self.tree.bind("<Button-1>", self._on_tree_click)
        self.tree.bind("<Button-3>", self._on_row_popup)
        if qnos:
            self.tree.tag_configure("abnormal", background=theme.DANGER_BG)

    def _sync_res_hsb(self):
        """列总宽放得下就收起结果表的横向滚动条，只在真要横滚时出现。"""
        hsb = getattr(self, "_res_hsb", None)
        if hsb is None:
            return
        try:
            if not hsb.winfo_exists():
                return
            lo, hi = self.tree.xview()
            need = float(lo) > 0.001 or float(hi) < 0.999
        except Exception:
            need = True
        shown = getattr(self, "_res_hsb_shown", False)
        if need and not shown:
            # before=tree：重排时也要先于表格占位，否则列多时又被挤成 1px
            hsb.pack(side="bottom", fill="x", before=self.tree)
            self._res_hsb_shown = True
        elif not need and shown:
            hsb.pack_forget()
            self._res_hsb_shown = False

    def _sort_results_by(self, col):
        """点列头排序（v1.30.11）：按该列当前显示值升序，同列再点反向。
        行 iid=row<i> 不动——改分/双击/右键仍按原 omr_results 下标定位，
        排序只动显示顺序；排完按新顺序重建 _batch_pages（大图窗 ←/→
        翻页跟手）。数值列（客观分/总分/名次/Z 列/逐题列）按数字排，
        「—」视为最小；其余按字符串排。"""
        if self.tree is None:
            return
        children = self.tree.get_children()
        if not children:
            return
        if getattr(self, "_sort_col", None) == col:
            self._sort_desc = not self._sort_desc
        else:
            self._sort_col = col
            self._sort_desc = False
        zcols = getattr(self, "_zcols", ())
        if (col in ("客观分", "总分", "名次") or col in zcols
                or str(col).isdigit()):
            def key(iid):
                try:
                    return float(str(self.tree.set(iid, col)).strip())
                except ValueError:
                    return float("-inf")       # 「—」/空 → 最小
        else:
            def key(iid):
                return str(self.tree.set(iid, col))
        for pos, iid in enumerate(sorted(children, key=key,
                                         reverse=self._sort_desc)):
            self.tree.move(iid, "", pos)
        for c in self.tree["columns"]:
            self.tree.heading(c, text=str(c) if c != col else
                              str(c) + (" ▼" if self._sort_desc else " ▲"))
        pages = []
        for iid in self.tree.get_children():
            p = self._row_img.get(iid)
            if p and os.path.exists(p) and p not in pages:
                pages.append(p)
        self._batch_pages = pages

    def _reset_sort_indicator(self):
        """清排序箭头（重渲染后行序已按异常置顶/名次重排，箭头不再成立）。"""
        self._sort_col = None
        if self.tree is not None:
            for c in self.tree["columns"]:
                self.tree.heading(c, text=str(c))

    def clear_scan_data(self):
        """清空当前学科的录入：识别结果表、已存结果、人工修正。
        其他学科的数据不受影响；扫描原图存档也不动。
        v1.26.1：确认框条数改按录入数据实际条数（重启后结果表可能是空的，
        旧写法按表行数会显示"清空 0 条"误导老师）；清除结果改为弹窗明确
        告知成败，存档处理失败不再静默。"""
        n = len(self.omr_results or [])
        rows = len(self.tree.get_children())
        subj = self.subject_name or "未分科"
        if not n and not rows:
            messagebox.showinfo("提示", f"学科「{subj}」当前没有录入数据")
            return
        tip = (f"（其他学科不受影响；扫描仪里的原图存档不受影响，"
               "可用「仅识别已有图片…」重新识别）")
        if self._scanning:
            tip += "\n\n注意：当前正在扫描，本批扫完的结果仍会保存进来。"
        if messagebox.askyesno(
                "清除录入数据",
                f"清空学科「{subj}」的 {n} 条录入数据？\n{tip}",
                parent=self.root):
            if self._do_clear_scan_data():
                messagebox.showinfo(
                    "已清除", f"学科「{subj}」的 {n} 条录入数据已清除。\n"
                    "现在可以重新扫描录入新一批。")

    def _do_clear_scan_data(self):
        """真正执行清除（内存 + 界面 + 学科存档）。成功返回 True；
        存档处理失败弹窗说明并返回 False（不再静默吞掉——旧数据留在
        盘上会在重启/切学科时"复活"，造成与新扫描数据重复）。"""
        subj = self.subject_name or "未分科"
        n = len(self.omr_results or [])
        self.omr_results = []
        self.students = []
        self.overrides = {}
        self.report_stats = None
        self._res_iid = {}
        self._data_ans_sig = self._ans_sig()
        self.tree.delete(*self.tree.get_children())
        self.preview_tree.delete(*self.preview_tree.get_children())
        self.preview_stats.config(text="")
        self._row_img = {}
        self._batch_pages = []
        try:
            self.subjects.clear_results(subj)
        except Exception as e:
            self._log(f"⚠ 清除录入数据失败（{subj}）：{e}")
            messagebox.showerror(
                "清除失败",
                f"学科「{subj}」的存档文件处理失败：{e}\n\n"
                "请关闭其他打开着本程序的窗口后重试，"
                "否则下次启动旧数据还会回来。")
            return False
        self._log(f"已清除学科「{subj}」的录入数据 {n} 条（其他学科不受影响）")
        return True

    # ---- 扫描图查看 ----
    def open_scan_folder(self):
        d = None
        if self.last_scan_dir and os.path.isdir(self.last_scan_dir):
            d = self.last_scan_dir
        else:
            subj = safe_name(self.subject_name or "未分科")
            d = os.path.join(self.cfg["paths"]["scans_dir"], subj)
            if not os.path.isdir(d):
                d = self.cfg["paths"]["scans_dir"]
        try:
            os.startfile(d)
        except Exception as e:
            messagebox.showerror("打开失败", f"{e}\n（{d}）")

    def preview_scan_image(self):
        """预览扫描原图：选中结果行则看该生，否则从本批第一张看起。"""
        idx = 0
        sel = self.tree.selection()
        if sel:
            p = self._row_img.get(sel[0])
            if p and not os.path.exists(p):
                messagebox.showwarning("提示", f"图片文件已不存在：\n{p}")
                return
            if p:
                idx = (self._batch_pages.index(p)
                       if p in self._batch_pages else 0)
        if not self._batch_pages:
            messagebox.showinfo(
                "提示", "还没有可预览的扫描图。\n先在「试卷录入」页扫描，"
                "或用「仅识别已有图片…」识别后预览")
            return
        self._open_image_viewer(self._batch_pages, idx)

    def _open_image_viewer(self, pages, idx=0):
        """打开/复用扫描原图预览窗（v1.31.0 单例化防卡死）。

        旧版每次调用都新建一个 _ImageViewer(Toplevel)，连开多张会叠出多个
        窗口、每个都缓存全尺寸 PIL+PhotoImage（2480×3507），内存暴涨把软件
        拖死。改为全局只保留一个：已存在就更新图片列表/索引并置前，不新建。"""
        pages = list(pages or [])
        if not pages:
            return
        idx = max(0, min(idx, len(pages) - 1))
        v = getattr(self, "_image_viewer", None)
        if v is not None and v.winfo_exists():
            v.show_pages(pages, idx)
            v.lift()
            v.focus_force()
            return
        v = _ImageViewer(self.root, pages, idx, host=self)
        self._image_viewer = v

    def export_detail_csv(self):
        """导出答题明细矩阵 CSV（v1.15.0）：每题一列（列头=题号），
        单元格=该生该题填涂字母（空=未涂，多涂多字母，低置信度带 ?）。
        须先「计算成绩」。UTF-8-SIG，Excel 直接打开不乱码。"""
        if not self.students:
            messagebox.showwarning("提示", "还没有成绩，请先点「计算成绩」")
            return
        qnos, _ = self._answer_matrix(self.students[0].get("_omr", {}))
        path = os.path.join(
            self.cfg["paths"]["output_dir"],
            "答题明细_" + datetime.datetime.now().strftime("%Y%m%d_%H%M%S") + ".csv")
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.writer(f)
                w.writerow(["考号", "姓名", "班级", *qnos, "标记"])
                for st in self.students:
                    _, cells = self._answer_matrix(st.get("_omr", {}), qnos)
                    w.writerow([st["考号"], st["姓名"], st["班级"], *cells,
                                "；".join(_visible_flags(st["flags"]))])
        except Exception as e:
            messagebox.showerror("导出失败", str(e))
            return
        self._log(f"答题明细 CSV 已导出：{path}（{len(self.students)} 人 × "
                  f"{len(qnos)} 题矩阵）")
        messagebox.showinfo("完成", "已导出：\n" + path)

    def _no_hint(self, no_, alts=None):
        """考号异常提示（只提示不改数）：不在名单时先用每列涂点候选与
        名单做模糊匹配（缺位/涂错行一体覆盖），失败再给补 0/核对提示。"""
        if not no_ or self.roster is None:
            return ""
        lens = {len(k) for k in self.roster.rows}
        if len(lens) != 1:
            return ""
        L = next(iter(lens))
        if no_ in self.roster.rows:
            return ""
        if alts and len(alts) == L:
            hits = self._fuzzy_no_candidates(alts, L)
            if hits:
                tag = "考号疑缺位" if len(no_) < L else "考号疑涂错行"
                show = "；".join(f"{no}（{name}）" for no, name in hits[:2])
                return f"{tag}：{no_}→{show}？双击修正"
        if len(no_) < L:
            cand = no_.zfill(L)
            info = self.roster.get(cand)
            if info:
                return (f"考号疑缺位：{no_}→{cand}"
                        f"（{info.get('姓名', '')}）？双击修正")
            return f"考号位数不足（{len(no_)}位）：{no_}，请核对涂卡"
        return f"考号 {no_} 不在名单，请核对涂卡或名单"

    def _fuzzy_no_candidates(self, alts, L):
        """每列涂点候选的组合里找名单命中，按证据和降序，最多 3 个。"""
        if not alts or len(alts) != L:
            return []
        alts = [[(int(d), float(r)) for d, r in a[:4]] or [(0, 0.0)]
                for a in alts]
        total = 1
        for a in alts:
            total *= len(a)
        if total > 50000:
            return []
        hits = {}
        from itertools import product
        for combo in product(*alts):
            no = "".join(str(d) for d, _ in combo)
            info = self.roster.rows.get(no)
            if info:
                hits[no] = (sum(r for _, r in combo), info.get("姓名", ""))
        return [(no, name) for no, (_, name)
                in sorted(hits.items(), key=lambda kv: -kv[1][0])[:3]]

    def _obj_qset(self):
        """客观题分段 → 识别范围题号段 [(start,end),...]；空分段返回 None
        （不过滤，45 题全读——与 v1.12.1 行为一致）。"""
        segs = [(int(s["start"]), int(s["end"])) for s in self.obj_segments
                if s.get("start") and s.get("end")
                and int(s["end"]) >= int(s["start"])]
        return segs or None

    def _on_faint_toggle(self):
        self.cfg["scan"]["faint_fallback"] = bool(self.faint_fallback_var.get())
        try:
            save_config(self.cfg)
        except Exception:
            pass
        self._log("淡涂兜底识别：" + ("开（判空的题按护栏谁黑选谁，标?提醒核对）"
                                    if self._faint_enabled() else "关（与 v1.13.0 一致）"))

    def _faint_enabled(self):
        """淡涂兜底识别开关（config 持久化，默认开）。"""
        return bool(self.cfg["scan"].get("faint_fallback", True))

    def _dropout_enabled(self):
        """红卡退色模式开关（config 持久化）。"""
        return bool(self.cfg["scan"].get("dropout_red", False))

    def _stripes_enabled(self):
        """固定竖条纹清除开关（config 持久化，默认开）。"""
        return bool(self.cfg["scan"].get("stripes_fix", True))

    def _on_stripes_toggle(self):
        self.cfg["scan"]["stripes_fix"] = bool(self.stripes_fix_var.get())
        try:
            save_config(self.cfg)
        except Exception:
            pass
        self._log("固定条纹清除：" + ("开（位置固定的贯穿竖纹自动校正，"
                                    "卡上印刷竖线不误伤）"
                                    if self._stripes_enabled()
                                    else "关（条纹原样保留）"))

    def _on_dropout_toggle(self):
        self.cfg["scan"]["dropout_red"] = bool(self.dropout_red_var.get())
        try:
            save_config(self.cfg)
        except Exception:
            pass
        self._log("红卡退色模式：" + ("开（扫描走彩色，取红通道去红底）"
                                    if self._dropout_enabled() else "关"))

    # ---- 考号固定前缀免识别（v1.27.3）----

    def _on_no_prefix_change(self, *_a):
        v = str(self.no_prefix_var.get() or "").strip()
        self.cfg["scan"]["no_prefix"] = v
        try:
            save_config(self.cfg)
        except Exception:
            pass
        self._inject_no_prefix()

    def _adopt_template_prefix(self):
        """加载模板时：本机前缀框为空、但模板自带 student_no_prefix → 回填到框。

        换电脑若 config/名单没拷全，前缀框初值为空，紧接着的 _inject_no_prefix()
        会把模板自带的 00064 用空值冲掉 → 免识别/校准全失效，00064 被逐位识别
        成 999（用户明确「00064 是免识别校准用的，别直接不识别」）。
        只在「加载模板」路径回填；用户运行期主动清空框仍保持清空（逐位识别），
        名单推断出的前缀仍优先（名单加载更权威，会覆盖模板值）。
        """
        var = getattr(self, "no_prefix_var", None)
        t = getattr(self, "template", None)
        if var is None or not t:
            return
        if str(var.get() or "").strip():
            return                      # 框已有值（配置/名单/手填），保持权威
        pre = str(t.get("student_no_prefix") or "").strip()
        if not pre:
            return
        var.set(pre)
        self.cfg.setdefault("scan", {})["no_prefix"] = pre
        try:
            save_config(self.cfg)
        except Exception:
            pass
        self._log(f"已从模板恢复考号前缀免识别：{pre}"
                  f"（本机未配置；前 {len(pre)} 位不逐位识别，避免读成乱值）")

    def _inject_no_prefix(self):
        """把前缀设置注入当前模板（recognize_card 读模板 student_no_prefix
        字段；前缀属考试/名单属性，不写入模板文件，运行期注入）。"""
        t = getattr(self, "template", None)
        if t:
            t["student_no_prefix"] = str(
                self.no_prefix_var.get() or "").strip()

    def _auto_no_prefix(self):
        """名单公共前缀自动更新「前缀免识别」框（名单导入/启动加载后调用）。

        名单权威（v1.27.3）：每次名单加载都重算公共前缀——名单考号换前缀
        （如 00064→00065）时框里的值自动跟着变；公共前缀变短（混年级名单）
        也安全，前缀越短识别的位数越多，拼号照样对。框为空 = 用户要逐位
        识别，不自动填。公共前缀须 ≥2 位且短于考号全长。"""
        var = getattr(self, "no_prefix_var", None)
        if var is None or self.roster is None or not self.roster.rows:
            return
        nos = [n for n in self.roster.rows if n.isdigit()]
        if len(nos) < 5:
            return
        pre = os.path.commonprefix(nos)
        L = max(len(n) for n in nos)
        if len(pre) < 2 or len(pre) >= L:
            return
        cur = str(var.get() or "").strip()
        if cur == pre:
            return
        if cur:
            var.set(pre)
            self._log(f"名单考号前缀变化：{cur} → {pre}，「前缀免识别」已"
                      f"自动更新（前 {len(pre)} 位不识别直接补上，只读后 "
                      f"{L - len(pre)} 位）")
            return
        var.set(pre)
        self._log(f"名单考号前 {len(pre)} 位全员相同（{pre}），已自动设为"
                  f"「前缀免识别」——这 {len(pre)} 位不识别直接补上，只读"
                  f"后 {L - len(pre)} 位；要逐位识别请清空该框（下次导入"
                  f"名单会再自动填上）")

    def _log(self, msg):
        self.log.config(state="normal")
        self.log.insert("end", msg + "\n")
        self.log.see("end")
        self.log.config(state="disabled")

    def _load_tpl_from_combo(self):
        fn = self.scan_tpl_var.get()
        if not fn:
            return
        path = os.path.join(self.cfg["paths"]["templates_dir"], fn)
        try:
            self.template = tmpl.load_template(path)
            self.template_path = path
            # 模板页左侧列表同步选中同一项
            names = list(self.tpl_list.get(0, "end"))
            if fn in names:
                self.tpl_list.selection_clear(0, "end")
                self.tpl_list.selection_set(names.index(fn))
            sm = self.template.get("score_scheme", {}).get("subjective_mode", "omr")
            if sm in ("none", "omr", "llm", "fill_ocr"):
                self.subjective_mode.set(sm)
            has_omr = bool(self.template.get("sub_score_grids"))
            has_llm = bool(self.template.get("essay_regions"))
            if has_omr and has_llm:
                sub_info = "涂卡分数条+手写答题区（阅卷时可在两种方式间自由切换）"
            elif has_omr:
                sub_info = "仅涂卡分数条（只能用「涂卡识别」读主观分）"
            elif has_llm:
                sub_info = "仅手写答题区（只能用「智能阅主观题」）"
            else:
                sub_info = "未包含主观题数据"
            self._log(f"已载入模板：{fn}（主观题方式默认：{sm}；含：{sub_info}）")
            self._adopt_template_prefix()         # 本机前缀为空时采用模板自带 00064
            self._inject_no_prefix()             # 考号前缀跟着模板走（v1.27.3）
            self._rebuild_sub_read_checks()      # 按新模板重建批阅大题复选框
            self._apply_sub_read_visibility()
        except Exception as e:
            messagebox.showerror("读取失败", str(e))

    def _ans_sig(self):
        """标答签名：识别「换了标准答案」用（题号+答案排序后序列化）。"""
        return json.dumps(sorted((int(q), v) for q, v in
                                 (self.answer_key or {}).items()),
                          ensure_ascii=False)

    def _save_answer_key(self):
        """答案键持久化到当前学科（随学科独立保存，切换/重启自动恢复）。
        v1.27.2：检测到换了标准答案且学科里还有按旧答案录的数据时，
        当场问一次「是否清除」——清除后扫描时不再拦着让老师跑去
        「试卷录入」手动清（用户反馈：换答案本来就意味着换一批数据）。"""
        sig = self._ans_sig()
        if (self.omr_results and sig != getattr(self, "_data_ans_sig", "")
                and not getattr(self, "_ans_nagged", False)):
            self._ans_nagged = True      # 本次会话最多提醒一次
            if messagebox.askyesno(
                    "标准答案已修改",
                    f"学科「{self.subject_name or '未分科'}」还有 "
                    f"{len(self.omr_results)} 条按旧答案录入的数据，"
                    "继续保留会按新答案算错分。\n\n"
                    "现在清除这些旧录入数据吗？\n"
                    "（扫描原图存档不受影响，3 天内可在 "
                    "「仅识别已有图片…」重新识别）",
                    parent=self.root):
                self._do_clear_scan_data()
                self._ans_nagged = False
                sig = self._ans_sig()
        self._data_ans_sig = sig
        self._save_subject_state()

    def _ans_nopts(self):
        """选项列数：现有标答里出现的最大字母 ∪ 当前模板网格声明的选项数
        （英语卡 36-40 七选一 A-G），至少 A-D，最多 A-G。
        v1.27.6 修：此前只看标答字母，首次录入 7 选 1 时表里只有 A-D 列，
        E/F/G 没法点（得先双击手输一个含 E~G 的答案才扩展出 7 列）。"""
        mx = 3
        for v in self.answer_key.values():
            for ch in (v or ""):
                if "A" <= ch <= "G":
                    mx = max(mx, ord(ch) - ord("A"))
        try:
            blocks = (getattr(self, "template", None) or {}).get(
                "grids", {}).get("choices")
            blocks = blocks if isinstance(blocks, list) else (
                [blocks] if blocks else [])
            for g in blocks:
                for ch in (g.get("options") or []):
                    if "A" <= ch <= "G":
                        mx = max(mx, ord(ch) - ord("A"))
        except Exception:
            pass
        return mx + 1

    # ---- 标答表（v2.4.0：画布小方块版，Treeview 做不出选中块效果）----
    _ANS_ROW_H = 36
    _ANS_HEAD_H = 30
    _ANS_CELL_W = 46
    _ANS_CHIP_W = 34
    _ANS_CHIP_H = 25

    def _ans_font(self, size=10, bold=False):
        return ("Microsoft YaHei", size, "bold" if bold else "normal")

    def _ans_col_x(self, n):
        """标答表列坐标：题号 | n 个选项格 | 标答 | 每题分 | 类型。"""
        pad = 10
        opt_xs, x = [], pad + 64
        for _ in range(n):
            opt_xs.append(x)
            x += self._ANS_CELL_W
        return opt_xs, x + 14, x + 14 + 86, x + 14 + 86 + 74

    @staticmethod
    def _round_rect(c, x1, y1, x2, y2, r, **kw):
        """Canvas 圆角矩形（smooth 多边形近似）。"""
        pts = (x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
               x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
               x1, y2, x1, y2 - r, x1, y1 + r, x1, y1)
        return c.create_polygon(pts, smooth=True, **kw)

    def _build_ans_table(self):
        """（重）建标答表画布：题号 | 一个个选项小方块 | 标答 | 每题分 | 类型。

        v2.4.0 用户要求「ABCD 是一个个的小选项块，选中效果明显」：Treeview
        只能整行着色，改自绘 Canvas——选中方块整块填青绿底白字，未选白底
        灰框，多选看色块一目了然。选项列数（4~7）变化时重建控件。"""
        n = self._ans_nopts()
        if (getattr(self, "ans_canvas", None) is not None
                and n == len(self._ans_opt_cols)):
            return
        for w in self.ans_frm.winfo_children():
            w.destroy()
        self._ans_opt_cols = list(range(n))
        self.ans_head = tk.Canvas(self.ans_frm, height=self._ANS_HEAD_H,
                                  bg=theme.BG_SUBTLE, highlightthickness=0,
                                  bd=0)
        self.ans_head.grid(row=0, column=0, sticky="ew")
        self.ans_canvas = tk.Canvas(self.ans_frm, bg=theme.BG,
                                    highlightthickness=0, bd=0)
        sb = ttk.Scrollbar(self.ans_frm, orient="vertical",
                           command=self.ans_canvas.yview)
        self.ans_canvas.configure(yscrollcommand=sb.set)
        self.ans_frm.columnconfigure(0, weight=1)
        self.ans_frm.rowconfigure(1, weight=1)
        self.ans_canvas.grid(row=1, column=0, sticky="nsew")
        sb.grid(row=1, column=1, sticky="ns")
        for _e in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.ans_canvas.bind(_e, self._ans_wheel)
        self._ans_chip_rects = {}
        self._draw_ans_head()

    def _ans_wheel(self, evt):
        step = -3 if (getattr(evt, "num", 0) == 4
                      or getattr(evt, "delta", 0) > 0) else 3
        self.ans_canvas.yview_scroll(step, "units")

    def _draw_ans_head(self):
        c = getattr(self, "ans_head", None)
        if c is None:
            return
        c.delete("all")
        n = len(self._ans_opt_cols)
        opt_xs, xans, xpts, xtyp = self._ans_col_x(n)
        yc = self._ANS_HEAD_H // 2
        f = self._ans_font(10, bold=True)
        c.create_text(10 + 32, yc, text="题号", fill=theme.FG_2, font=f)
        for i, x in enumerate(opt_xs):
            c.create_text(x + self._ANS_CELL_W // 2, yc,
                          text="ABCDEFG"[i], fill=theme.FG_2, font=f)
        for x, txt in ((xans, "标答"), (xpts, "每题分"), (xtyp, "类型")):
            c.create_text(x, yc, text=txt, fill=theme.FG_2, font=f,
                          anchor="w")
        c.create_line(0, self._ANS_HEAD_H - 1, 99999,
                      self._ANS_HEAD_H - 1, fill=theme.BORDER)

    def _draw_ans_table(self):
        """按 self._ans_rows 重画行（选项方块 + 标答/每题分/类型）。"""
        self._draw_ans_head()
        c = getattr(self, "ans_canvas", None)
        if c is None:
            return
        c.delete("all")
        self._ans_chip_rects = {}
        n = len(self._ans_opt_cols)
        opt_xs, xans, xpts, xtyp = self._ans_col_x(n)
        rh = self._ANS_ROW_H
        f = self._ans_font(10)
        rows = getattr(self, "_ans_rows", []) or []
        for i, (q, ans, pts, typ) in enumerate(rows):
            y0, yc = i * rh, i * rh + rh // 2
            if i % 2:
                c.create_rectangle(0, y0, 99999, y0 + rh,
                                   fill=theme.BG_SUBTLE, outline="")
            c.create_line(0, y0 + rh - 1, 99999, y0 + rh - 1,
                          fill=theme.BORDER_SOFT)
            c.create_text(10 + 32, yc, text=str(q), fill=theme.FG, font=f)
            for j, x in enumerate(opt_xs):
                letter = "ABCDEFG"[j]
                self._draw_ans_chip(q, letter, x, y0, letter in ans)
            tag = f"ansval_{q}"
            c.create_text(xans, yc, text=ans or "\u2014",
                          fill=theme.FG if ans else theme.FG_3,
                          font=f, anchor="w", tags=(tag,))
            c.tag_bind(tag, "<Double-1>",
                       lambda _e, q=q: self._ans_edit(q))
            c.create_text(xpts, yc, text=pts or "\u2014",
                          fill=theme.FG_2, font=f, anchor="w")
            c.create_text(xtyp, yc, text=typ, fill=theme.FG_2,
                          font=f, anchor="w")
        if not rows:
            c.create_text(320, 44, anchor="n", justify="center",
                          fill=theme.FG_3, font=f,
                          text="先在右侧「客观题设置」配好分段并点「应用设置」，\n题目会列在这里；也可以直接点选项录入")
        c.configure(scrollregion=(0, 0, 700, max(1, len(rows) * rh)))

    def _draw_ans_chip(self, q, letter, x, y0, selected):
        """一个选项小方块：选中=青绿底白字，未选=白底灰框。"""
        c = self.ans_canvas
        cw, ch = self._ANS_CHIP_W, self._ANS_CHIP_H
        x1 = x + (self._ANS_CELL_W - cw) // 2
        y1 = y0 + (self._ANS_ROW_H - ch) // 2
        x2, y2 = x1 + cw, y1 + ch
        tag = f"chip_{q}_{letter}"
        if selected:
            fill, outline, fg = theme.ACCENT, theme.ACCENT, "#FFFFFF"
        else:
            fill, outline, fg = theme.BG, theme.BORDER, theme.FG
        rect = self._round_rect(c, x1, y1, x2, y2, 6, fill=fill,
                                outline=outline, tags=(tag,))
        c.create_text((x1 + x2) // 2, (y1 + y2) // 2, text=letter,
                      fill=fg, font=self._ans_font(10, bold=selected),
                      tags=(tag,))
        c.tag_bind(tag, "<Button-1>",
                   lambda _e, q=q, L=letter: self._ans_toggle(q, L))
        self._ans_chip_rects[(q, letter)] = rect

    def _ans_toggle(self, q, letter):
        """点选项方块：切换该题标答里的这个字母（多选点多个）。"""
        cur = self.answer_key.get(q, "") or ""
        cur = (cur.replace(letter, "") if letter in cur
               else "".join(sorted(set(cur + letter))))
        if cur:
            self.answer_key[q] = cur
        else:
            self.answer_key.pop(q, None)
        self._refresh_answer_table()
        self._save_answer_key()
        self._log(f"第 {q} 题标答：{cur or '（空）'}")

    def _refresh_answer_table(self):
        """按当前答案键 + 客观题设置刷新标答表格（画布小方块）。

        v1.27.4：行来源 =「客观题分段覆盖的全部题号 ∪ 已有答案的题号」——
        应用设置后题目立即全部列出，点选项块即可录入，不必先手输。
        v2.4.0：Treeview 换自绘画布，选项做成小方块、选中明显。"""
        self._build_ans_table()
        try:
            score_map, multi_set, partial_map = self._current_objective()
        except ValueError:
            score_map, multi_set, partial_map = {}, set(), {}
        questions = sorted(set(score_map) | {int(q) for q in self.answer_key})
        self._ans_rows = [
            (q, self.answer_key.get(q, "") or "",
             f"{score_map[q]:g}" if q in score_map else "",
             "多选" if q in multi_set else "单选")
            for q in questions]
        self._draw_ans_table()

    def _exam_tag(self):
        """卷别标识（v1.29.0）：标答签名取哈希——答案一变即新卷，旧映射
        保留（换回旧答案仍能复用）。"""
        import hashlib
        return hashlib.md5(self._ans_sig().encode("utf-8")).hexdigest()[:12]

    def _record_objective_portrait(self):
        """客观题作答入库（v1.29.0）：把每个学生每题的选择按「选项→知识
        点」映射查表写入画像库。多选题以 ambiguous 全集为作答；错选记录
        该选项对应的误区知识点，正选记录本题考查知识点。零 token。
        返回写入条数（无映射返回 0）。"""
        from . import portrait_db
        if not self.students or not self.answer_key:
            return 0
        subject = self.subject_name or "未分科"
        tag = self._exam_tag()
        mapping = portrait_db.get_option_kp(subject, tag)
        if not mapping:
            return 0
        rows = []
        for st in self.students:
            no = str(st.get("考号", "") or "")
            if not no or st.get("问题卡"):
                continue          # 问题卡（未涂/不在名单/重复）不入画像库
            res = st.get("_omr") or {}
            choices = res.get("choices") or {}
            amb = res.get("choice_ambiguous") or {}
            for q_str, option_map in mapping.items():
                q = int(q_str)
                ans = str(self.answer_key.get(q, "") or "")
                ambv = amb.get(q) or amb.get(str(q)) or ""
                chosen = "".join(sorted(set(ambv))) if ambv else str(
                    choices.get(q) if q in choices else choices.get(str(q), ""))
                chosen = "".join(sorted(set(chosen)))
                correct = 1 if (chosen and chosen == ans) else 0
                code = name = ""
                if correct and any(L in option_map for L in ans):
                    # 正确=本题考查知识点（多选按答案字母任一命中）
                    code, name, _ = next(option_map[L] for L in ans
                                         if L in option_map)
                elif len(chosen) == 1 and chosen in option_map:
                    code, name, _ = option_map[chosen]  # 错选=误区知识点
                rows.append((no, q, chosen, correct, code, name))
        if rows:
            return portrait_db.record_objective_answers(
                subject, tag, rows)
        return 0

    def map_objective_kp_dialog(self):
        if not self.answer_key:
            messagebox.showinfo("客观题知识点映射", "请先录入标准答案（点选项字母）")
            return
        from .portrait_dialogs import _ObjKpDialog
        _ObjKpDialog(self.root, self)

    def _ans_edit(self, q):
        """双击「标答」格：手动输入该题答案（多选连写）。"""
        cur = self.answer_key.get(q, "") or ""
        new = simpledialog.askstring(
            "修改标答", f"第 {q} 题的标准答案（多选连写，如 BD）：",
            initialvalue=cur, parent=self.root)
        if new is None:
            return
        new = new.strip().upper()
        if not new:
            self.answer_key.pop(q, None)
        else:
            self.answer_key[q] = new
        self._refresh_answer_table()
        self._save_answer_key()
        self._log(f"已修改第 {q} 题标答为 {new or '（空）'}")

    def input_answer(self):
        win = tk.Toplevel(self.root)
        win.title("手动输入答案（每行：题号 选项，多选连写如 8 BD）")
        txt = tk.Text(win, width=36, height=14)
        txt.pack(padx=8, pady=8)
        txt.insert("1.0", "\n".join(f"{q} {self.answer_key[q]}"
                                    for q in sorted(self.answer_key)))

        def _apply():
            self.answer_key = parse_answer_key(txt.get("1.0", "end"))
            self._refresh_answer_table()
            self._save_answer_key()
            self._log(f"已应用答案：{len(self.answer_key)} 题")
            win.destroy()

        ttk.Button(win, text="应用", command=_apply).pack(pady=(0, 8))

    def clear_answer(self):
        if not self.answer_key:
            return
        if messagebox.askyesno("清空答案", "确定清空全部标准答案？"):
            self.answer_key = {}
            self._refresh_answer_table()
            self._save_answer_key()
            self._log("已清空标准答案")

    # ---- 分值划定 ----
    def _obj_refresh_tree(self):
        self.obj_tree.delete(*self.obj_tree.get_children())
        for s in self.obj_segments:
            partial = (f'{s["partial"]:g}' if s["type"] == "多选" else "—")
            self.obj_tree.insert("", "end", values=(
                s["start"], s["end"], f'{s["pts"]:g}', partial, s["type"]))
        # 开始题号自动接到已有分段后面（无分段=1）；结束题号被落下了就抬到
        # 开始题号，避免「开始 9 > 结束 8」一按添加就报错
        nxt = grading.next_segment_start(self.obj_segments)
        self.obj_start.set(str(nxt))
        try:
            end = int(self.obj_end.get())
        except (TypeError, ValueError):
            end = 0
        if end < nxt:
            self.obj_end.set(str(nxt))

    def obj_add_segment(self):
        try:
            a, b = int(self.obj_start.get()), int(self.obj_end.get())
        except ValueError:
            messagebox.showerror("客观题设置", "开始/结束题号必须是数字")
            return
        if a < 1 or b < a:
            messagebox.showerror("客观题设置", "题号范围无效（需 1 ≤ 开始 ≤ 结束）")
            return
        typ = self.obj_type.get()
        try:
            pts = float(self.obj_pts.get())
        except ValueError:
            messagebox.showerror("客观题设置", "每题分必须是数字")
            return
        if pts <= 0:
            messagebox.showerror("客观题设置", "每题分必须大于 0")
            return
        partial = 0.0
        if typ == "多选":
            try:
                partial = float(self.obj_partial.get() or 0)
            except ValueError:
                messagebox.showerror("客观题设置", "部分分必须是数字")
                return
            if partial < 0 or partial > pts:
                messagebox.showerror("客观题设置", "部分分需在 0 与每题分之间")
                return
        self.obj_segments.append({"start": a, "end": b, "type": typ,
                                  "pts": pts, "partial": partial})
        self._obj_refresh_tree()

    def obj_del_segment(self):
        sel = self.obj_tree.selection()
        if not sel:
            return
        for iid in sorted(sel, key=self.obj_tree.index, reverse=True):
            del self.obj_segments[self.obj_tree.index(iid)]
        self._obj_refresh_tree()

    def _current_objective(self):
        """从分段表 → (score_map, multi_set, partial_map)。表为空 → 全空；
        题号范围错误抛 ValueError。"""
        try:
            return grading.objective_from_segments(self.obj_segments)
        except (KeyError, TypeError, ValueError) as e:
            raise ValueError(f"客观题分段配置有误：{e}")

    def _current_sub_max_map(self):
        """读主观满分框 → {大题名: 满分}。空框返回 {}；格式错误抛 ValueError。"""
        m, err = grading.parse_sub_max_map(self.sub_max_var.get())
        if err:
            raise ValueError(err)
        return m

    def apply_score_map(self):
        try:
            score_map, multi_set, partial_map = self._current_objective()
            sub_max = self._current_sub_max_map()
        except ValueError as e:
            messagebox.showerror("客观题设置格式有误", str(e))
            return
        self.cfg["scan"]["objective_segments"] = self.obj_segments
        try:
            save_config(self.cfg)
        except Exception:
            pass
        self._save_subject_state()   # 客观题设置随学科独立保存
        if self.omr_results:
            self._process_results(self.omr_results)
        self._refresh_answer_table()
        if score_map:
            default_pts = (self.template or {}).get("score_scheme", {}).get(
                "objective_per_question", 1.0)
            # v1.30.12：顺带把「按判分同源算出的本次满分」报出来——分值配错
            # 时老师一眼就能看见（此前日志只说自定义部分合计，容易以为满分
            # 就是这个数）
            _fs = self._full_score()
            _fs_txt = f"，本次考试满分 {_fs:g} 分" if _fs else ""
            self._log(f"已应用客观题设置：{len(score_map)} 题自定义，自定义部分合计 "
                      f"{sum(score_map.values()):g} 分（未指定的题按 {default_pts:g} 分）"
                      f"{_fs_txt}")
        else:
            self._log("已清空客观题设置，客观题全部按默认分值")
        if multi_set:
            self._log(f"多选题：第 {sorted(multi_set)} 题（全对得满分，漏选得部分分，"
                      f"错选/多涂 0 分）")
        if sub_max:
            self._log(f"已应用主观满分：{ {k: v for k, v in sub_max.items()} }"
                      f"（未指定的大题按模板满分）")

    def stop_scan(self):
        """请求停止批量扫描（已扫的页照常识别出结果）。"""
        self._scan_stop.set()
        self._log("正在停止扫描…（已扫的页会照常识别）")

    # ---- 主观题后台批改队列（v1.25.10：客观题秒过卡，LLM 请求不阻塞） ----

    def _llm_names(self):
        """按 base_url 对出主/备接口的展示名（用于批改日志）。"""
        prim = (self.cfg["llm"].get("base_url") or "").rstrip("/")
        bk = (self.cfg["llm"].get("backup_base_url") or "").rstrip("/")
        pn = bn = None
        for name, url, _m in LLM_SERVICE_PRESETS:
            if url and url.rstrip("/") == prim and pn is None:
                pn = name
            if url and url.rstrip("/") == bk and bn is None:
                bn = name
        return (pn or "主接口"), (bn or "备用接口")

    def _enqueue_llm_grading(self, results, cards, only_failed=False):
        """把本批的主观题裁图排进后台队列，维度打分排到批改之后。
        返回入队的批改条数。队列条目携带所属学科与结果列表引用——完成
        后即使已切到别的学科，分数也能正确写回原学科的存档。
        v1.27.0：同一张卡的多道主观题合并为一条队列项（一次请求批完
        整卡，省每请求的系统提示词/建连/思考预热开销）；条目按卡计。
        only_failed=True（v1.25.15 重试）：只排 还没排过且未批出分的 条目。"""
        subject = self.subject_name
        self._llm_batch_seq += 1
        bid = self._llm_batch_seq
        n = 0
        for res in results:
            entries = []
            for sid, path in (res.get("essay_crops") or {}).items():
                if only_failed:
                    if (res.get("sub_scores") or {}).get(sid) is not None:
                        continue          # 已有分数的不重试
                    if sid in self._llm_pending.get(id(res), set()):
                        continue          # 还在队列里的不重复排
                m = (res.get("essay_meta") or {}).get(sid) or {}
                res["flags"].append(f"{sid} 主观题后台批改中…")
                self._llm_pending.setdefault(id(res), set()).add(sid)
                entries.append({"sid": sid, "path": path,
                                "q_text": m.get("q_text") or sid,
                                "max": m.get("max"),
                                "rubric": m.get("rubric") or ""})
            if entries:
                self._llm_queue.put({
                    "kind": "grade", "batch": bid, "subject": subject,
                    "results_list": results, "res": res, "items": entries})
                n += len(entries)
        self._llm_batches[bid] = {"total": n, "done": 0, "subject": subject,
                                  "list": results, "cards": cards,
                                  "results": results, "tokens": 0,
                                  "failed": 0, "t0": time.time(),
                                  "ts": datetime.datetime.now().strftime("%H:%M:%S")}
        if results and cards:
            self._llm_queue.put({"kind": "dims", "batch": bid,
                                 "subject": subject, "list": results,
                                 "cards": cards, "results": results})
        self.root.after(0, self._update_llm_progress)
        return n

    def retry_failed_llm(self):
        """重试失败的批改（v1.25.15）：把 当前学科里 已裁图但未批出分、
        且不在队列中的主观题 重新排队（换过模型/网络恢复后用）。"""
        if not self.omr_results:
            messagebox.showinfo("重试批改", "当前没有可重试的识别结果。")
            return
        n = self._enqueue_llm_grading(self.omr_results, None, only_failed=True)
        if n:
            self._log(f"已重新排队 {n} 条未批出的主观题（用当前设置的大模型）")
        else:
            messagebox.showinfo("重试批改", "没有需要重试的：未批出的主观题为 0。\n"
                                 "（失败的条目会在标记列注明失败原因）")

    def _update_llm_progress(self):
        """刷新扫描页的「主观题后台批改」进度标签（主线程调用）。
        v1.30.5：模型名每次刷新现读 self.cfg["llm"]["model"]——换模型
        后提示立即跟新，不再停留旧模型文案。"""
        act_t = act_d = 0
        for b in self._llm_batches.values():
            if b.get("total") and b["done"] < b["total"]:
                act_t += b["total"]
                act_d += b["done"]
        self.llm_progress_var.set(llm_progress_text(
            self.cfg["llm"].get("model"), act_d, act_t))

    def stop_llm_grading(self):
        """停止主观题后台批阅（v1.25.14）：当前这张完成后停止，
        队列里剩余的放弃（标记「已停止」，可重新识别重试）。"""
        act = sum(1 for b in self._llm_batches.values()
                  if b.get("total") and b["done"] < b["total"])
        pending = self._llm_queue.qsize()
        if not act and not pending:
            messagebox.showinfo("停止批阅", "当前没有进行中的主观题批阅。")
            return
        self._llm_stop.set()
        self._log(f"正在停止主观题批阅…（正在批改的最多 {self._llm_workers} "
                  f"张完成后停止，队列中剩余约 {pending} 张放弃，"
                  "标记列会注明）")

    def _drain_llm_queue(self):
        """非阻塞取空队列，返回被放弃的条目。"""
        rest = []
        while True:
            try:
                it = self._llm_queue.get_nowait()
                self._llm_queue.task_done()
                rest.append(it)
            except queue.Empty:
                break
        return rest

    def _llm_discard(self, items):
        """放弃的批改条目：排队标记改为「已停止」。
        v1.27.0：队列项改为按卡分组（items 列表），逐题改标记。"""
        touched = []
        for it in items:
            res = it.get("res")
            if res is None:
                continue
            for sid in [x["sid"] for x in it.get("items", [])] \
                    or ([it.get("sid")] if it.get("sid") else []):
                pend = f"{sid} 主观题后台批改中…"
                if pend in res["flags"]:
                    res["flags"].remove(pend)
                flag = f"{sid} 主观题未批改（已停止，可重新识别重试）"
                if flag not in res["flags"]:
                    res["flags"].append(flag)
                if id(res) in self._llm_pending:
                    self._llm_pending[id(res)].discard(sid)
                    if not self._llm_pending[id(res)]:
                        del self._llm_pending[id(res)]
            touched.append(it)
        if touched:
            self._persist_subject_results(touched[0]["subject"],
                                          touched[0]["results_list"])
        self._log(f"已停止主观题批阅：放弃 {len(touched)} 条")
        self._update_llm_progress()

    def _llm_queue_loop(self):
        """后台批改线程：串行逐张处理（一次一个网络请求，防并发限流）。"""
        while True:
            item = self._llm_queue.get()
            try:
                if self._llm_stop.is_set():
                    rest = self._drain_llm_queue()
                    self._llm_stop.clear()
                    self.root.after(0, self._llm_discard, [item] + rest)
                    self._update_llm_progress()
                    continue
                if item.get("kind") == "dims":
                    self._llm_run_dims(item)
                else:
                    self._llm_run_grade(item)
            except Exception as e:
                log_exc("后台主观题批改异常", e)
            finally:
                self._llm_queue.task_done()

    def _llm_run_grade(self, item):
        llm = LocalLLM(self.cfg["llm"])
        pn, bn = self._llm_names()
        llm.last_target = pn
        llm._backup_name = bn
        items = item["items"]
        t0 = time.perf_counter()
        results = [None] * len(items)
        # v1.27.9：multi_request=false 时跳过合并请求，逐题单发——
        # 2026-10-29 智谱免费档实测：合并+思考 60s/卡，关思考+单题
        # 13s/题且合并请求会漏题；3 并发单题吞吐 3.3 卡/分（100 卡约
        # 26 分钟），token 减半。默认 true 保持合并行为。
        multi = (self.cfg.get("llm") or {}).get("multi_request", True)
        try:
            if len(items) == 1 or not multi:
                for i, it in enumerate(items):
                    if not os.path.exists(it["path"]):
                        results[i] = {"score": None, "comment": "",
                                      "error": "主观题裁图文件丢失"}
                    else:
                        results[i] = llm.grade_subjective(
                            it["path"], it["q_text"], it["max"], it["rubric"])
            else:
                results = list(llm.grade_subjective_multi(items))
        except Exception as e:
            results = [None] * len(items)
        # v1.27.0：合并请求整组失败或个别题没出分 → 拆单张重试（失败
        # 半径回到一题；单张结果本来就含错误处理，异常再兜一层）
        if len(items) > 1:
            for i, (it, gr) in enumerate(zip(items, results)):
                if gr is not None and gr.get("score") is not None:
                    continue
                try:
                    if not os.path.exists(it["path"]):
                        results[i] = {"score": None, "comment": "",
                                      "error": "主观题裁图文件丢失"}
                    else:
                        results[i] = llm.grade_subjective(
                            it["path"], it["q_text"], it["max"], it["rubric"])
                except Exception as e:
                    results[i] = {"score": None, "comment": "", "error": str(e)}
        item["secs"] = time.perf_counter() - t0
        item["tokens"] = (llm.last_usage or {}).get("total_tokens")
        item["model"] = llm.last_target
        self.root.after(0, self._llm_grade_done, item, results)

    def _llm_grade_done(self, item, results):
        """批改完成（主线程）：逐题写入结果 → 更新表格 Z 列 → 落盘 →
        报进度。v1.27.0：results 与 item["items"] 对齐（同卡多题一次
        请求时一次处理整组）。"""
        res, items = item["res"], item["items"]
        ok_cnt = 0
        parts = []
        for it, gr in zip(items, results):
            sid = it["sid"]
            res["sub_scores"][sid] = gr.get("score")
            if gr.get("comment"):
                res.setdefault("essay_comments", {})[sid] = gr["comment"]
            pend = f"{sid} 主观题后台批改中…"
            if pend in res["flags"]:
                res["flags"].remove(pend)
            ok = gr.get("error") is None and gr.get("score") is not None
            if ok:
                ok_cnt += 1
            else:
                flag = f"{sid} 智能阅：{str(gr.get('error'))[:60]}" \
                       f"（可用「重试失败的批改」重试）"
                if flag not in res["flags"]:
                    res["flags"].append(flag)
            if id(res) in self._llm_pending:
                self._llm_pending[id(res)].discard(sid)
                if not self._llm_pending[id(res)]:
                    del self._llm_pending[id(res)]
            val = gr.get("score")
            parts.append(f"{sid}={'未读出' if val is None else val}")
        # 表格实时更新（仅当显示的就是这条结果所属学科时）
        if item["subject"] == self.subject_name:
            keys = self._sub_keys()
            for it, gr in zip(items, results):
                sid = it["sid"]
                if sid in keys:
                    zk = f"Z{keys.index(sid) + 1}"
                    # v1.26.1：行号一律按 结果dict → 行iid 映射找。旧写法
                    # item["results_list"].index(res) 算的是本批局部下标，
                    # 前面已有旧数据时错位；实时行又是自动 iid——两头都找不到，
                    # Z 列从不更新（主观分"批改成功却没进录入结果"的根因）。
                    iid = self._res_iid.get(id(res))
                    if iid is None or not self.tree.exists(iid):
                        idx = next((i for i, r in enumerate(self.omr_results)
                                    if r is res), None)
                        iid = f"row{idx}" if idx is not None else None
                    if iid and self.tree.exists(iid):
                        val = gr.get("score")
                        self.tree.set(iid, zk,
                                      "—" if val is None else val)
        self._persist_subject_results(item["subject"], item["results_list"])
        b = self._llm_batches.get(item["batch"])
        if b:
            b["done"] += len(items)
            b["tokens"] += item.get("tokens") or 0
            b["failed"] += len(items) - ok_cnt
            no = (res.get("student_no") or "?")
            toks = item.get("tokens")
            toks = f"{toks} tokens" if toks is not None else "tokens 未知"
            self._log(f"批改 {b['done']}/{b['total']}：{no} "
                      f"{'、'.join(parts)}　{item.get('secs', 0):.1f}s，"
                      f"{toks}（{item.get('model')}）")
            step = max(1, b["total"] // 5)
            if b["done"] >= b["total"]:
                secs = time.time() - b.get("t0", time.time())
                mm, ss = int(secs // 60), int(secs % 60)
                self._log(f"本批主观题批改完成（{item['subject']}，"
                          f"{b['ts']} 开始）：{b['total']} 题，失败 {b['failed']} 题，"
                          f"总用时 {mm}分{ss:02d}秒，共消耗 {b['tokens']} tokens")
                self._log("如需计入总分，请到「单科成绩」重新点「计算成绩」；"
                          "失败的可点「重试失败的批改」")
            elif b["done"] % step == 0:
                self._log(f"主观题后台批改进度：{b['done']}/{b['total']}")
        self._update_llm_progress()

    def _llm_run_dims(self, item):
        """学情画像维度打分（排在本批主观题之后，同样不阻塞扫描）。"""
        llm = LocalLLM(self.cfg["llm"])
        try:
            n = self._dimension_pass(llm, item["cards"], item["results"])
        except Exception as e:
            log_exc("后台维度打分异常", e)
            n = 0

        def ui():
            if n:
                self._log(f"学情画像：本批维度分已落库 {n} 条"
                          f"（「学情画像」页可查看）")
            self._persist_subject_results(item["subject"], item["list"])
            self._update_llm_progress()
        self.root.after(0, ui)

    def _persist_subject_results(self, name, results_list):
        """把批改后的识别结果落盘。当前学科走常规保存；其他学科读回其
        存档、只替换识别结果部分（保留名单/人工修正/成绩），后台批改
        期间切学科也不丢分。"""
        try:
            if name == self.subject_name:
                self._save_subject_state()
                return
            omr_r, overrides, students, stats = self.subjects.load_results(name)
            self.subjects.save_results(
                name, self._jsonable_results(results_list), overrides,
                students=students, report_stats=stats)
        except Exception as e:
            self._log(f"⚠ 主观题批改结果保存失败（{name}）：{e}")

    # ---- 标准答案卡（扫描/图片 → 自动填答案） ----
    def scan_answer_key(self):
        if not self.template:
            messagebox.showwarning("提示", "请先选择模板")
            return
        self._log("开始扫描标准答案卡…（只读第一张，需已涂好全部答案）")
        self._scanning = True
        threading.Thread(target=self._answer_key_scan_worker, daemon=True).start()

    def _answer_key_scan_worker(self):
        dropout = self._dropout_enabled()
        try:
            mode = "feeder" if self.scan_mode.get().startswith("自动") else "flatbed"
            dpi = int(self.scan_dpi.get())
            sc = self._selected_scanner()
            from .scanner import (find_bridge_exe, scan_images_bridge,
                                  retry_on_jam)
            got_pages = [0]

            def _scan_once():
                """一轮扫描：桥接优先，失败回退 WIA；返回单张图像。"""
                got = {}
                # 优先走 TWAIN 桥接（与批量扫描同一快速通道：出图规格与
                # 识别参数的调校基准一致，WIA 出的图识别率明显偏差）。
                if mode == "feeder" and find_bridge_exe():
                    import tempfile
                    try:
                        def _on_page(no, page_img):
                            got["img"] = page_img
                            got_pages[0] += 1

                        n = scan_images_bridge(
                            sc.device_keyword, out_dir=tempfile.mkdtemp(
                                prefix="key_scan_"),
                            dpi=dpi, gray=not dropout, max_pages=1,
                            page_cb=_on_page, dropout_red=dropout,
                            device_name=sc.device_name)
                        if n and got.get("img") is not None:
                            return got["img"]
                    except Exception as e:
                        self.root.after(0, self._log,
                                        f"桥接扫描不可用，回退 WIA：{e}")
                images = sc.scan_images(mode=mode, dpi=dpi,
                                        color="color" if dropout else "gray",
                                        prefer_wia=bool(
                                            self.cfg["scan"].get("prefer_wia", False)),
                                        dropout_red=dropout)
                if not images:
                    raise ScannerError("扫描没有返回任何图像。")
                got_pages[0] += 1
                return images[0]

            # 传感器误报容错（v2.2.1）：一张未收到才重试，避免重复扫卡
            img = retry_on_jam(
                _scan_once,
                enabled=True,
                got_pages=lambda: got_pages[0],
                log=lambda m: self.root.after(0, self._log, m),
                label="标准答案卡扫描")
            self.root.after(0, self._import_answer_key_from_img, img, dropout)
        except Exception as e:
            self.root.after(0, messagebox.showerror, "扫描失败", str(e))
            self.root.after(0, self._log, f"标准答案卡扫描失败：{e}")
        finally:
            self._scanning = False

    def import_answer_key(self):
        if not self.template:
            messagebox.showwarning("提示", "请先选择模板")
            return
        p = filedialog.askopenfilename(
            title="选择标准答案卡图片（拍照/扫描均可）",
            filetypes=[("图片", "*.png *.jpg *.jpeg *.tif *.tiff *.bmp")])
        if not p:
            return
        self._import_answer_key_from_img(omr.load_image(p))

    def _import_answer_key_from_img(self, img, dropout=None):
        """识别一张标准答案卡，把客观题涂点填进答案框并应用。
        dropout=None 时按图本体判断彩色红卡（去红由识别入口在对齐后
        自行完成）；显式传 True 强制按红卡阈值处理。"""
        from .image_prep import looks_color
        if dropout is None:
            dropout = looks_color(img)
        try:
            res = omr.recognize_card_autoflip(img, self.template,
                                     read_subjective=False,
                                     dropout=dropout,
                                     segments=self._obj_qset(),
                                     faint_fallback=self._faint_enabled(),
                                     stripes_fix=self._stripes_enabled())
        except Exception as e:
            messagebox.showerror("识别失败", str(e))
            return
        key = res.get("choices", {})
        # 多选题（一题多涂）不在 choices 里，从多涂表取，如 8: BD
        for q, opts in res.get("choice_ambiguous", {}).items():
            if opts:
                key[q] = "".join(opts)
        if not key:
            messagebox.showwarning(
                "未识别到答案",
                "这张卡上没读出任何选择题涂点。\n"
                "请确认：用的是当前模板对应的答题卡，且答案已用黑色笔涂满。")
            return
        blocks = self.template.get("grids", {}).get("choices", [])
        blocks = blocks if isinstance(blocks, list) else [blocks]
        total = sum(int(b.get("rows", 0)) for b in blocks)
        missing = [q for q in range(1, total + 1) if q not in key]
        amb = sorted(res.get("choice_ambiguous", {}).keys())
        self.answer_key = key
        self._refresh_answer_table()
        self._save_answer_key()
        self._log(f"标准答案卡已读出 {len(key)}/{total} 题并填入标答表，请核对")
        msg = f"已读出 {len(key)}/{total} 题，答案已填入标答表。"
        if missing:
            msg += (f"\n\n⚠ 这些题没涂或没识别出来（将按错答处理）：\n"
                    f"第 {missing} 题\n可双击标答表行手动补")
        if missing:
            messagebox.showwarning("答案已导入，请核对", msg)

    def _sub_mode(self):
        """主观题方式：none/omr/llm。"""
        return self.subjective_mode.get()

    def _grade_subjective(self):
        """是否计主观分（mode != none）。用于 grading/report 透传。"""
        return self._sub_mode() != "none"

    def _read_subjective(self):
        """recognize 时是否读主观题网格/区域（omr / llm / fill_ocr 都要读）。"""
        return self._sub_mode() in ("omr", "llm", "fill_ocr")

    def _rebuild_sub_read_checks(self):
        """按当前模板重建「批阅大题」复选框（主观1/主观2/…）。
        模板载入/切换、换学科时调用；勾选状态保留 self._sub_read_sel
        （None=全选默认）。模板没有分数条时整组隐藏。"""
        for w in self.sub_read_frame.winfo_children():
            if isinstance(w, ttk.Checkbutton):
                w.destroy()
        self.sub_read_vars = {}
        grids = (self.template or {}).get("sub_score_grids") or {}
        for sid in grids:
            on = (self._sub_read_sel is None) or (sid in self._sub_read_sel)
            v = tk.BooleanVar(value=on)
            v.trace_add("write", lambda *_: self._on_sub_read_toggle())
            self.sub_read_vars[sid] = v
            ttk.Checkbutton(self.sub_read_frame, text=sid, variable=v
                            ).pack(side="left", padx=2)
        self._apply_sub_read_visibility()

    def _apply_sub_read_visibility(self):
        """只在「涂卡识别」模式下显示批阅大题复选框。"""
        if (self._sub_mode() == "omr"
                and (self.template or {}).get("sub_score_grids")):
            self.sub_read_frame.pack(side="left", padx=(12, 0))
        else:
            self.sub_read_frame.pack_forget()
        self._apply_llm_bar_visibility()

    def _apply_llm_bar_visibility(self):
        """「试卷录入」页的后台批改条：只有标答页开了智能阅主观题或本地
        OCR 批改填空才有东西可批，涂卡识别/不批阅时整条隐藏。"""
        bar = getattr(self, "llm_bar", None)
        if bar is None or not bar.winfo_exists():
            return
        if self._sub_mode() in ("llm", "fill_ocr"):
            bar.grid()
        else:
            bar.grid_remove()

    def _on_sub_read_toggle(self):
        self._sub_read_sel = {sid for sid, v in self.sub_read_vars.items()
                              if v.get()}
        grids = set((self.template or {}).get("sub_score_grids") or {})
        if self._sub_read_sel == grids:
            self._sub_read_sel = None       # 全勾=全部（读全部分数条）
        self._save_subject_state()

    def _sub_read_ids(self):
        """要读的主观题 sid 集合；None=全部（全勾或模板未载入，与旧版
        一致）；空集=一道都不读。只在涂卡模式生效；智能阅按 essay_regions
        走，不受它影响。"""
        if self._sub_mode() != "omr":
            return None
        grids = (self.template or {}).get("sub_score_grids") or {}
        if not grids or self._sub_read_sel is None:
            return None
        return set(s for s in grids if s in self._sub_read_sel)

    def _report_is_english(self):
        """打印版式按模板分流（v1.27.8，用户定版）：主观拆列/逐题选项列/
        缩窄"-"等新版式只用于英语卡；其它模板保持旧版式，仅沿用「客观右
        加主观列」和「考号去前导0」两项通用改动。按模板名含「英语」判。"""
        name = str((self.template or {}).get("name") or "")
        return "英语" in name

    def _q_declared_opts(self):
        """模板网格逐题声明的选项数（正答率逐题出列用）：按块顺序累计行号
        映射题号（与 OMR 读数一致），七选一块（A-G）的题 → 7——36-40 即使
        这批学生只涂了 A/B 也按七选一出 A-G 列并归入正答率最后一组。
        v1.27.8：仅英语模板生效（逐题选项列是英语卡版式，其它模板保持
        A-D 旧版式）；无模板/无网格返回 {}。"""
        if not self._report_is_english():
            return {}
        out = {}
        qno = 1
        try:
            blocks = (self.template or {}).get("grids", {}).get("choices")
            blocks = blocks if isinstance(blocks, list) else (
                [blocks] if blocks else [])
            for g in blocks:
                rows = int(g.get("rows", 0))
                opts = [ch for ch in (g.get("options") or [])
                        if "A" <= ch <= "G"]
                n = max((ord(c) - 64 for c in opts), default=0)
                for q in range(qno, qno + rows):
                    out[q] = max(out.get(q, 0), n)
                qno += rows
        except Exception:
            pass
        return out

    def _graded_sub_cols(self):
        """成绩单主观拆列的题号列表（自然序）：模板主观题全集按批改
        设置过滤——涂卡模式按分数条勾选（_sub_read_sel），智能阅按
        essay_regions.grade。列数=设置里批改几道主观题。
        v1.27.12：不再限英语模板——单题主观（通用卡只批主观1）也要把
        批改题号传给统计层，主观格只写该题分（不再 "10/—"）；拆列仍只
        发生在 ≥2 题（统计层/report_pdf 认题数）。"""
        keys = self._sub_keys()
        if not keys:
            return []
        if self._sub_mode() == "fill_ocr":
            # v1.30.15：本地OCR只批**有填空几何**的主观题；
            # 作文类（无 fill_geometry）本轮不批——成绩单不该给它留列。
            regs = (self.template or {}).get("essay_regions") or {}
            return [k for k in keys
                    if (regs.get(k) or {}).get("grade", True)
                    and ((regs.get(k) or {}).get("fill_geometry") or {})
                    .get("rows")]
        if self._sub_mode() != "omr":
            regs = (self.template or {}).get("essay_regions") or {}
            return [k for k in keys
                    if (regs.get(k) or {}).get("grade", True)]
        if self._sub_read_sel is None:
            return list(keys)
        return [k for k in keys if k in self._sub_read_sel]

    def _open_llm_subject_dialog(self, check=True):
        """打开智能阅主观题设置（题干/参考答案/评分标准/满分）。
        check=True（切到智能阅模式时）：模板没答题区/大模型没启用时先弹窗
        指路，避免「点了没反应」（v1.25.6 之前只写一行日志，用户看不见）。"""
        tpl = self.template or {}
        if not tpl.get("essay_regions"):
            if check:
                messagebox.showwarning(
                    "智能阅主观题",
                    "当前模板没有「主观答题区」，智能阅无从批改。\n\n"
                    "请到「答题卡模板」页重新标定：用「拖框选主观答题区(LLM用)」"
                    "把每道主观题的答题区框出来并保存模板，然后再来这里填写"
                    "题干和评分标准。")
            return
        if check and not self.cfg.get("llm", {}).get("enabled"):
            messagebox.showwarning(
                "智能阅主观题",
                "还没有启用大模型：请先到「设置」页勾选启用并配置本地大模型"
                "（Ollama / vLLM 等，需支持视觉的模型），否则批改会失败。")
        _LLMSubjectDialog(self.root, self)

    def _on_sub_mode_toggle(self):
        """切换主观题方式：若已有识别结果则按新设置重算并刷新表格。
        智能阅模式需重新识别才能拿到评语（旧结果无 essay_comments）。"""
        if self.omr_results:
            self._process_results(self.omr_results)
        mode = self._sub_mode()
        label = {"none": "不批阅", "omr": "涂卡识别",
                 "llm": "智能阅主观题",
                 "fill_ocr": "本地OCR批改填空"}.get(mode, mode)
        self._log(f"主观题方式：{label}，已按新设置重算")
        tpl = self.template or {}
        if mode == "omr" and not tpl.get("sub_score_grids"):
            messagebox.showwarning(
                "涂卡识别", "当前模板没有「主观分」分数条网格，涂卡识别读不到"
                "主观分。\n需要在校准里把分数条设为「主观分」并保存模板。")
        if mode == "llm":
            self._open_llm_subject_dialog(check=True)
            if self.omr_results:
                self._log("提示：切到智能阅模式后需重新扫描/识别才能获取主观评语")
        if mode == "fill_ocr":
            self._check_fill_ocr_ready()
        self._apply_sub_read_visibility()

    def _check_fill_ocr_ready(self):
        """切到「本地OCR批改填空」时的前置检查（缺什么就说什么）。

        三件事必须齐：① 本地 OCR 引擎可用 ② 模板里有填空几何
        ③ 模板里填了标准答案（候选词表就是它）。
        """
        tpl = self.template or {}
        if not ocr_available():
            messagebox.showwarning(
                "本地OCR批改填空",
                "本地 OCR 引擎不可用（缺少 rapidocr 依赖）。\n\n"
                "安装：pip install -r ocr_engine/requirements.txt\n"
                "（打包版需重新打包才会带上 OCR 引擎）")
            return False
        regs = tpl.get("essay_regions") or {}
        has_geo = any((r or {}).get("fill_geometry", {}).get("rows")
                      for r in regs.values())
        if not has_geo:
            messagebox.showwarning(
                "本地OCR批改填空",
                "当前模板没有填空的格子几何，无法切格识别。\n\n"
                "需要在「答题卡模板」页给语法填空区标定每格位置"
                "（标定后写入 fill_geometry）。")
            return False
        no_key = [sid for sid, r in regs.items()
                  if (r or {}).get("fill_geometry", {}).get("rows")
                  and not (r or {}).get("answer")]
        if no_key:
            messagebox.showwarning(
                "本地OCR批改填空",
                "这些主观题没有填标准答案：%s\n\n"
                "标准答案就是本套卷子的候选词表（模板 essay_regions[区域].answer，"
                "一行一词）。没有它就不知道每格该填什么词。" % "、".join(no_key))
            return False
        self._log("本地OCR批改填空：前置检查通过")
        return True

    # ---- 扫描仪检测与选择 ----
    def _refresh_devices(self):
        # 扫描进行中禁止刷新设备：TWAIN 枚举会和桥接会话抢占扫描仪
        if self._scanning:
            self.dev_status.config(text="扫描进行中，不能刷新设备（先停止扫描）")
            self._log("⚠ 扫描进行中，已忽略「刷新」——设备枚举会抢占桥接的扫描仪会话")
            return
        # 按钮在主线程点击：立即给反馈，避免连点造成资源竞争
        self.dev_status.config(text="正在检测扫描仪…")
        def work():
            items = []
            devs = []
            diag = ""
            try:
                devs, diag = Scanner().list_devices_diag()
                items = [f"{kind}: {name}" for kind, name in devs]
            except Exception as e:
                diag = f"检测异常：{e}"
            def ui():
                for combo in ("scan_dev_combo", "ans_dev_combo"):
                    if hasattr(self, combo):
                        getattr(self, combo)["values"] = items
                if items:
                    # 自动回填抽出成纯函数 autopick_device（v2.5.0）
                    from .scanner import autopick_device
                    picked = autopick_device(
                        devs,
                        (self.cfg.get("scan") or {}).get("device_name", ""),
                        (self.cfg.get("scan") or {}).get("device_keyword", ""),
                        self.scan_dev_var.get())
                    if picked:
                        pk, pn = picked
                        self.scan_dev_var.set(f"{pk}: {pn}")
                    # 回填的同时同步「实际使用的设备」（v2.5.0）。旧版这里只改
                    # 下拉框的文字、配置里仍是旧设备名——换了扫描仪（或整个
                    # 程序文件夹拷到另一台电脑）后，下拉框明明显示新扫描仪，
                    # 扫描时却按旧设备名去找，报「WIA 未找到扫描仪」。
                    # 仍然不写盘：只有用户手动在下拉框选择才保存，否则临时
                    # 离线的扫描仪会让别的设备被自动存成默认设备。
                    if picked:
                        self.cfg["scan"]["device_name"] = pn
                        self.cfg["scan"]["prefer_wia"] = pk.upper() == "WIA"
                    self.dev_status.config(
                        text=f"已检测到 {len(items)} 台扫描仪，请在下拉框选择要用的那台")
                else:
                    self.scan_dev_var.set("")
                    self.dev_status.config(
                        text=f"未检测到扫描仪（{diag}）。\n"
                             "请确认：扫描仪已开机并连好 USB、驱动已安装。")
                    self._log(f"扫描仪检测结果：{diag}")
            self.root.after(0, ui)
        threading.Thread(target=work, daemon=True).start()

    def _on_dev_selected(self, _evt=None):
        sel = self.scan_dev_var.get()
        if not sel or ":" not in sel:
            return
        kind, name = sel.split(":", 1)
        self.cfg["scan"]["device_name"] = name.strip()
        self.cfg["scan"]["prefer_wia"] = kind.strip().upper() == "WIA"
        try:
            save_config(self.cfg)
        except Exception:
            pass
        self.dev_status.config(text=f"当前使用：{sel}")
        self._log(f"扫描仪已选择：{sel}")

    def _selected_scanner(self):
        """根据下拉框选择构造 Scanner（名称优先，其次关键词）。"""
        return Scanner(self.cfg["scan"]["device_keyword"],
                       device_name=self.cfg["scan"].get("device_name") or None)

    def load_roster(self):
        path = filedialog.askopenfilename(title="选择名单文件",
                                          filetypes=[("名单", "*.csv *.xlsx"), ("所有", "*.*")])
        if not path:
            return
        try:
            self.roster = grading.Roster()
            self.roster.load(path)
            self.roster_label.config(text=f"名单：{os.path.basename(path)}（{len(self.roster.rows)}人）")
            self.cfg["paths"]["roster_path"] = path   # 记住路径，下次启动自动加载
            try:
                save_config(self.cfg)
            except Exception:
                pass
            self._log(f"已导入名单 {len(self.roster.rows)} 人（下次启动自动加载）")
            self._auto_no_prefix()         # 名单公共前缀 → 自动填前缀免识别
            self._sync_portrait_roster()   # 学情画像：名单同步进 students 表
        except Exception as e:
            messagebox.showerror("导入失败", str(e))

    # ---- 扫描 + 识别 ----
    def scan_and_recognize(self):
        if not self.template:
            messagebox.showwarning("提示", "请先在「答题卡模板」页签或上方选择模板")
            return
        if not self.answer_key:
            messagebox.showwarning("提示", "请先在答案框输入客观题答案并点「应用答案」")
            return
        if self._scanning:
            messagebox.showwarning(
                "正在扫描", "当前已有扫描在进行。\n\n连续点「开始扫描」会同时启动"
                "两个扫描进程，互相抢占扫描仪导致回退慢速通道"
                "（先点「停止扫描」或等它完成）。")
            return
        # v1.26.1：学科里已有录入数据时先问清怎么处理——防止老师忘点
        # 「清除录入数据」导致新一批和旧数据混在一起重复（2026-10-25
        # 晚 22:34 批事故：11 条旧数据没清掉，追加后 7 名学生重复）
        if self.omr_results:
            ans = messagebox.askyesnocancel(
                "已有录入数据",
                f"学科「{self.subject_name or '未分科'}」已有 "
                f"{len(self.omr_results)} 条录入数据。\n\n"
                "【是】清除旧数据，录入新一批（换了考试／整批重扫）\n"
                "【否】保留旧数据，新扫描的追加在后面（同一场考试分几叠纸扫）\n"
                "【取消】不扫描",
                parent=self.root)
            if ans is None:
                return
            append_mode = not ans     # 【否】= 追加（v1.30.9）
            if ans and not self._do_clear_scan_data():
                return
        else:
            append_mode = False
        if append_mode:
            self._log("追加模式：扫描图沿用上一批的文件夹，不再另开新目录")
        self._log("开始扫描…（请确认进纸器已放好答题卡）")
        self._scanning = True
        threading.Thread(target=self._scan_worker, args=(append_mode,),
                         daemon=True).start()

    def _derive_append_dir(self):
        """追加模式（v1.30.9）：从既有录入结果的原图路径推导上一批扫描
        文件夹与接续页号（卡图都在一个文件夹，不再另开时间戳目录）。
        返回 (文件夹 or None, 起始页号 0 基)。文件夹须在当前学科的
        scans/<学科>/ 下；原图文件已不在（被清理）→ 不复用。"""
        scans_root = os.path.join(self.cfg["paths"]["scans_dir"],
                                  safe_name(self.subject_name or "未分科"))
        for r0 in self.omr_results or []:
            p0 = str((r0 or {}).get("_img") or "")
            if p0 and os.path.isfile(p0):
                d0 = os.path.dirname(p0)
                if os.path.isdir(d0) and d0.startswith(scans_root + os.sep):
                    page_start = 0
                    import re as _re
                    for f0 in os.listdir(d0):
                        _m = _re.match(r"page_(\d+)\.jpg$", f0)
                        if _m:
                            page_start = max(page_start, int(_m.group(1)))
                    return d0, page_start
        return None, 0

    def _scan_worker(self, append_mode=False):
        from .logutil import log, log_exc
        def ui(fn, *a):
            self.root.after(0, fn, *a)
        try:
            mode = "feeder" if self.scan_mode.get().startswith("自动") else "flatbed"
            dpi = int(self.scan_dpi.get())
            sc = self._selected_scanner()
            log("批量扫描开始: mode=%s dpi=%d 设备=%s prefer_wia=%s"
                % (mode, dpi, getattr(sc, "device_name", None),
                   self.cfg["scan"].get("prefer_wia", False)))
            ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            # 扫描图按学科分目录存档：scans/<学科>/<时间戳>/
            # v1.30.9 追加模式：沿用上一批的文件夹（从既有录入结果的原图
            # 路径推导，重启后 results.json 里的 _img 仍在），页号接着旧批
            # 最大页号续编——同一考试分几叠纸扫，卡图都在一个文件夹。
            scan_dir = None
            page_start = 0
            if append_mode:
                scan_dir, page_start = self._derive_append_dir()
                if scan_dir:
                    log("追加模式：沿用扫描文件夹 %s，页号从 %03d 续编"
                        % (scan_dir, page_start + 1))
            if not scan_dir:
                scan_dir = os.path.join(self.cfg["paths"]["scans_dir"],
                                        safe_name(self.subject_name
                                                  or "未分科"), ts)
                os.makedirs(scan_dir, exist_ok=True)
            page_no = [page_start]
            pages = self.template.get("pages", ["front"]) if self.template else ["front"]
            is_pair = len(pages) == 2
            sub_mode = self._sub_mode()
            read_sub = self._read_subjective()
            dropout = self._dropout_enabled()
            # 主观满分/客观分段在扫描开始前解析一次（识别线程要用；
            # 格式错误提前拦下，不浪费已扫的纸）
            try:
                sub_max_map = self._current_sub_max_map()
            except ValueError as e:
                ui(messagebox.showerror, "主观满分格式有误", str(e))
                return
            segments = self._obj_qset()
            faint = self._faint_enabled()
            sub_ids = self._sub_read_ids()
            stripes = self._stripes_enabled()
            debug_dir = os.path.join(self.cfg["paths"]["output_dir"],
                                     "debug", ts)

            # 识别放到后台线程池（v1.30.4 并行化）：实测单卡识别 ~1.6s、
            # 进纸 ~0.9s/页——旧版单线程必积压（扫完还要追 1 分多钟才出完
            # 行），3 路并行后跟得上进纸，边扫边出「即扫即识别」。
            # cv2 释放 GIL，真并发（与「仅识别已有图片」的 3 线程同款）。
            # v1.25.12：智能阅也实时出结果——LLM 已改后台批改，单面卡
            # 每页识别（含裁主观题图）立即出行；Z 列稍后由后台队列填分。
            rec_err = []
            done_map = {}          # 序号 -> 识别结果（收尾按序号排回稳定顺序）
            pair_buf = {}          # 双面配对缓冲（仅扫描线程访问）

            def _archive(img, no):
                """存档 JPEG（识别线程内完成，不占进纸时间；已有文件不重写）。
                追加模式页号接续旧批（page_start 续编，v1.30.9）。"""
                p = os.path.join(scan_dir,
                                 f"page_{no + page_start:03d}.jpg")
                if not os.path.exists(p):
                    import cv2
                    ok, buf = cv2.imencode(".jpg", img,
                                           [cv2.IMWRITE_JPEG_QUALITY, 92])
                    if ok:
                        buf.tofile(p)
                return p

            def _finish(no, res, img_path):
                res["_img"] = img_path   # 预览原图用
                done_map[no] = res
                ui(self._insert_live_row, res, no)

            def _job_live(no, img):
                """单面卡：识别一页。"""
                try:
                    p = _archive(img, no)
                    if sub_mode in ("llm", "fill_ocr"):
                        # 智能阅实时路径：只识别客观题+裁主观题图，
                        # LLM 批改在后台队列（扫描一页出一行）
                        # v1.30.15：fill_ocr 也要走 recognize_card_pair
                        # ——它要裁 essay_regions 的横带做本地 OCR，
                        # autoflip 那条路不处理主观答题区。
                        res = omr.recognize_card_pair(
                            img, None, self.template,
                            page_name=f"page_{no:03d}", mode=sub_mode,
                            llm_client=None,
                            essay_crop_dir=(os.path.join(scan_dir, "sub_crops")
                                            if sub_mode == "llm" else None),
                            read_subjective=read_sub,
                            dropout=dropout, segments=segments,
                            faint_fallback=faint, sub_ids=sub_ids,
                            stripes_fix=stripes)
                    else:
                        res = omr.recognize_card_autoflip(
                            img, self.template, page_name=f"page_{no:03d}",
                            read_subjective=read_sub, dropout=dropout,
                            segments=segments, faint_fallback=faint,
                            sub_ids=sub_ids, stripes_fix=stripes)
                except Exception as e:
                    log("第 %d 页识别失败: %s" % (no, e))
                    rec_err.append(no)
                    return
                _finish(no, res, p)

            def _job_pair(no, front, back):
                """双面卡：no=正面页码（奇数），back=背面图（None=缺背面）。"""
                try:
                    fp = _archive(front, no)
                    if back is not None:
                        _archive(back, no + 1)
                    res = omr.recognize_card_pair(
                        front, back, self.template, debug_dir=debug_dir,
                        page_name=f"card_{(no + 1) // 2:03d}", mode=sub_mode,
                        llm_client=None,
                        essay_crop_dir=(os.path.join(scan_dir, "sub_crops")
                                        if sub_mode == "llm" else None),
                        read_subjective=read_sub, sub_max_map=sub_max_map,
                        dropout=dropout, segments=segments,
                        faint_fallback=faint, sub_ids=sub_ids,
                        stripes_fix=stripes)
                except Exception as e:
                    log("第 %d 组识别失败: %s" % (no, e))
                    rec_err.append(no)
                    return
                _finish(no, res, fp)

            from concurrent.futures import ThreadPoolExecutor
            pool = ThreadPoolExecutor(max_workers=3)

            def _on_page(no, img):
                """每收到一页：立即投入识别线程池（扫描线程零图像处理）。
                双面模板按 正、背、正、背 页序两两配对，配齐即识别——
                旧版双面要等整批扫完才统一识别，扫 5 分钟就积压 1 分多钟。"""
                page_no[0] = no
                if is_pair:
                    if no % 2 == 1:
                        pair_buf[no] = img
                    else:
                        front = pair_buf.pop(no - 1, None)
                        if front is not None:
                            pool.submit(_job_pair, no - 1, front, img)
                else:
                    pool.submit(_job_live, no, img)
                ui(self._log, f"第 {no} 页已扫描，识别中…")

            self._scan_stop.clear()
            from .scanner import (find_bridge_exe, scan_images_bridge,
                                  retry_on_jam)

            def _scan_once():
                """一轮扫描：桥接优先，失败回退 WIA。"""
                got = None
                # ---- 通道 1：32 位 TWAIN 桥接（官方 TWAIN 驱动，~1 秒/张）----
                if find_bridge_exe():
                    try:
                        n = scan_images_bridge(
                            sc.device_keyword, out_dir=scan_dir, dpi=dpi,
                            gray=not dropout, page_cb=_on_page,
                            stop_event=self._scan_stop, dropout_red=dropout,
                            device_name=sc.device_name)
                        # 页数占位：桥接模式下图片已在识别线程里存档
                        # （page_XXX.jpg），这里只为让统计/存档检查正常
                        got = list(range(n))
                        ui(self._log, f"TWAIN 桥接扫描完成：{n} 页")
                    except Exception as e:
                        ui(self._log, f"⚠ TWAIN 桥接不可用，回退 WIA：{e}")
                # ---- 通道 2：WIA（原路径）----
                if got is None:
                    got = sc.scan_images(mode=mode, dpi=dpi,
                                         color="color" if dropout else "gray",
                                         prefer_wia=bool(
                                             self.cfg["scan"].get("prefer_wia", False)),
                                         page_cb=_on_page,
                                         stop_event=self._scan_stop,
                                         dropout_red=dropout)
                return got

            # 传感器误报容错（v2.2.1）：首页就报卡纸/脏污时重开会话再试一轮。
            # got_pages 以 page_no 为准——中途已收页就绝不重试，防止重复卡。
            images = retry_on_jam(
                _scan_once,
                enabled=True,
                got_pages=lambda: max(0, page_no[0] - page_start),
                log=lambda m: ui(self._log, m), label="批量扫描")
            # 收尾：双面奇数 leftover（缺背面）单独成卡；等识别线程池清空
            if is_pair and pair_buf:
                for _no, _img in sorted(pair_buf.items()):
                    ui(self._log, f"警告：第 {_no} 页缺背面，单独成卡")
                    _job_pair(_no, _img, None)
                pair_buf.clear()
            pool.shutdown(wait=True)
            if rec_err:
                ui(self._log, f"⚠ {len(rec_err)} 张识别失败（序号 {rec_err}），"
                              f"可用「仅识别已有图片…」重试")
            log("批量扫描完成: %d 页" % len(images))
            ui(self._log, f"扫描完成：{len(images)} 页")

            paths = []
            for i, img in enumerate(images, 1):
                p = os.path.join(scan_dir,
                                 f"page_{page_start + i:03d}.jpg")
                if os.path.exists(p):
                    paths.append(p)
                    continue
                ok, buf = cv2_imencode(img)
                if ok:
                    buf.tofile(p)
                    paths.append(p)
            self.last_scan_dir = scan_dir
            ui(self._log, f"原图已存：{scan_dir}")

            if sub_mode == "llm" and not self.cfg.get("llm", {}).get("enabled"):
                # v1.25.10：客观题不再被 LLM 配置卡住——提示后照常扫描，
                # 主观题后台批改时会逐条报错提醒
                ui(self._log, "⚠ 大模型未启用：客观题照常识别，主观题后台批改会"
                              "失败（请到「设置」页启用并保存）")
            if sub_mode == "fill_ocr":
                # v1.30.15：本地OCR批改填空——客观题照常，填空本地判；
                # 作文类主观题（无 fill_geometry 的）**不会**被批改，
                # 提醒老师别以为作文也有分。
                _n_fill = sum(1 for r in (self.template.get("essay_regions")
                                          or {}).values()
                              if (r or {}).get("fill_geometry", {}).get("rows"))
                _n_essay = sum(1 for r in (self.template.get("essay_regions")
                                           or {}).values()
                               if (r or {}).get("fill_geometry", {}).get("rows")
                               and (r or {}).get("grade") is not False)
                if _n_essay:
                    ui(self._log, "本地OCR批改填空：%d 道填空题用本地OCR判分"
                                  % _n_essay)
                if _n_fill < len([r for r in (self.template.get("essay_regions")
                                              or {}).values()
                                  if (r or {}).get("grade") is not False]):
                    ui(self._log, "⚠ 本地OCR只批填空题，作文类主观题本轮不批"
                                  "（要批作文请用「智能阅主观题」）")
            # 配对：双面模板两张一组 (front,back)；单面一张一组
            if is_pair:
                cards = []
                for i in range(0, len(paths) - 1, 2):
                    cards.append((paths[i], paths[i+1]))
                if len(paths) % 2 == 1:
                    ui(self._log, "警告：扫描页数为奇数，最后一张缺背面，单独成卡")
                    cards.append((paths[-1], None))
            else:
                cards = [(p, None) for p in paths]
            # 配对：双面模板两张一组 (front,back)；单面一张一组
            #（识别已在扫描过程中流水线完成，这里只为 LLM 维度打分队列备参数）
            if is_pair:
                cards = []
                for i in range(0, len(paths) - 1, 2):
                    cards.append((paths[i], paths[i+1]))
                if len(paths) % 2 == 1:
                    cards.append((paths[-1], None))
            else:
                cards = [(p, None) for p in paths]
            # v1.30.4：识别在线程池里并行跑完（done_map 按页序排回稳定顺序）
            results = [done_map[k] for k in sorted(done_map)]
            ui(self._log, f"已实时识别 {len(results)} 张（原图见 {scan_dir}）")
            # v1.25.10：主观题批改+学情维度打分全部排进后台队列，扫描线程
            # 立即释放（_scanning=False），期间可继续扫描/切学科/算客观题
            if sub_mode == "llm" and results:
                n = self._enqueue_llm_grading(results, cards)
                if n:
                    ui(self._log, f"客观题识别完成。主观题 {n} 条已进后台队列"
                                  f"逐张批改（完成后自动填入 Z 列并保存），"
                                  f"期间可继续扫描其他批次或学科。")
            # 阅卷精灵式：扫描完成只存结果不算分，由「单科成绩」页「计算成绩」触发
            ui(self._store_results, results)
        except ScannerError as e:
            log("批量扫描失败: %s" % e)
            ui(messagebox.showerror, "扫描失败", str(e))
            ui(self._log, f"扫描失败：{e}")
        except Exception as e:
            log_exc("批量处理失败", e)
            ui(messagebox.showerror, "处理失败", str(e))
            ui(self._log, f"处理失败：{e}")
        finally:
            try:
                pool.shutdown(wait=True)   # 异常路径也等识别线程落地，防丢卡
            except Exception:
                pass
            self._scanning = False

    def recognize_images(self):
        if not self.template:
            messagebox.showwarning("提示", "请先选择模板")
            return
        choice = messagebox.askyesnocancel(
            "识别已保存图片",
            "是＝选一个文件夹，批量识别里面全部答题卡图片\n"
            "否＝手动挑选一张或多张图片\n取消＝返回")
        if choice is None:
            return
        # v1.27.12：默认落在当前学科的扫描存档目录，不用再手动找
        init_dir = os.path.join(self.cfg["paths"]["scans_dir"],
                                safe_name(self.subject_name or "未分科"))
        if not os.path.isdir(init_dir):
            init_dir = self.cfg["paths"]["scans_dir"]
        if choice:
            folder = filedialog.askdirectory(
                title="选择答题卡图片文件夹", initialdir=init_dir)
            if not folder:
                return
            exts = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp")
            try:
                paths = sorted(
                    os.path.join(folder, f) for f in os.listdir(folder)
                    if f.lower().endswith(exts))
            except OSError as e:
                messagebox.showerror("识别失败", str(e))
                return
            if not paths:
                messagebox.showwarning(
                    "提示", "该文件夹里没有答题卡图片（png/jpg/tif/bmp）")
                return
        else:
            paths = filedialog.askopenfilenames(
                title="选择答题卡扫描图（可按住 Ctrl 多选）",
                initialdir=init_dir,
                filetypes=[("图片", "*.png *.jpg *.jpeg *.tif *.tiff *.bmp")])
            if not paths:
                return
            paths = list(paths)
        self._scanning = True
        threading.Thread(target=self._recognize_worker,
                         args=(paths,), daemon=True).start()

    def _recognize_worker(self, paths):
        def ui(fn, *a):
            self.root.after(0, fn, *a)
        try:
            results = []
            ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            sub_mode = self._sub_mode()
            read_sub = self._read_subjective()
            pages = self.template.get("pages", ["front"])
            is_pair = len(pages) == 2
            if sub_mode == "llm" and not self.cfg.get("llm", {}).get("enabled"):
                ui(self._log, "⚠ 大模型未启用：客观题照常识别，主观题后台批改会"
                              "失败（请到「设置」页启用并保存）")
            # 配对：双面模板请按 正面、背面、正面、背面 顺序选图
            if is_pair:
                cards = []
                for i in range(0, len(paths) - 1, 2):
                    cards.append((paths[i], paths[i+1]))
                if len(paths) % 2 == 1:
                    ui(self._log, "警告：选图数为奇数，最后一张缺背面，单独成卡")
                    cards.append((paths[-1], None))
            else:
                cards = [(p, None) for p in paths]
            try:
                sub_max_map = self._current_sub_max_map()
            except ValueError as e:
                ui(messagebox.showerror, "主观满分格式有误", str(e))
                return
            # 单张卡识别（线程池并行跑，cv2 释放 GIL 真并发）：
            # 不再逐张写 8MB 调试图——那是旧版"识别一张图要 1.5 秒"的主因
            def _one(card):
                i, (fp, bp) = card
                front = omr.load_image(fp)
                back = omr.load_image(bp) if bp else None
                # 仅识别已有图片：按文件本体判断是否彩色红卡（旧灰度存档
                # 保持原路径；彩色文件传 dropout=True，去红由识别入口在
                # 对齐之后自行完成——提前去红会让外框检测锁错）
                from .image_prep import looks_color
                dropout_i = looks_color(front)
                if is_pair or sub_mode in ("llm", "fill_ocr"):
                    res = omr.recognize_card_pair(
                        front, back, self.template,
                        page_name=f"img_{i:03d}", mode=sub_mode,
                        llm_client=None,
                        essay_crop_dir=(os.path.join(
                            self.cfg["paths"]["output_dir"],
                            "sub_crops", ts) if sub_mode == "llm" else None),
                        read_subjective=read_sub,
                        sub_max_map=sub_max_map, dropout=dropout_i,
                        segments=segments, faint_fallback=faint,
                        sub_ids=sub_ids,
                        stripes_fix=self._stripes_enabled())
                else:
                    res = omr.recognize_card_autoflip(front, self.template,
                                            page_name=f"img_{i:03d}",
                                            read_subjective=read_sub,
                                            dropout=dropout_i,
                                            segments=segments,
                                            faint_fallback=faint,
                                            sub_ids=sub_ids,
                                            stripes_fix=self._stripes_enabled())
                res["_img"] = fp
                return i, res

            segments = self._obj_qset()
            faint = self._faint_enabled()
            sub_ids = self._sub_read_ids()
            from concurrent.futures import ThreadPoolExecutor, as_completed
            results = [None] * len(cards)
            n_err = 0
            t0 = time.time()
            with ThreadPoolExecutor(max_workers=3) as pool:
                futs = {pool.submit(_one, c): c[0]
                        for c in enumerate(cards, 1)}
                for k, fut in enumerate(as_completed(futs), 1):
                    no = futs[fut]
                    try:
                        i, res = fut.result()
                        results[i - 1] = res
                    except Exception as e:
                        n_err += 1
                        from .logutil import log_exc
                        log_exc("已保存图片识别失败", e)
                        ui(self._log, f"第 {no} 张识别失败：{e}")
                    if k % 5 == 0 or k == len(cards):
                        ui(self._log, "已识别 %d/%d 张（用时 %.0f 秒）"
                           % (k, len(cards), time.time() - t0))
            results = [r for r in results if r is not None]
            tail = f"，{n_err} 张失败" if n_err else ""
            ui(self._log, f"识别完成：{len(results)} 张卡，用时 %.0f 秒{tail}"
               % (time.time() - t0))
            # v1.25.10：主观题批改+维度打分进后台队列（同扫描链路）
            if sub_mode == "llm" and results:
                n = self._enqueue_llm_grading(results, cards)
                if n:
                    ui(self._log, f"主观题 {n} 条已进后台队列逐张批改，"
                                  f"完成后自动填入 Z 列并保存。")
            ui(self._process_results, results, False)
        except Exception as e:
            ui(messagebox.showerror, "识别失败", str(e))
        finally:
            self._scanning = False

    def _matrix_qnos(self):
        """矩阵列的题号序列：优先客观题分段（展开区间）；未设分段时为
        模板全部题数。"""
        segs = self._obj_qset()
        if segs:
            qs = []
            for a, b in segs:
                qs.extend(range(a, b + 1))
            return sorted(qs)
        blocks = (self.template or {}).get("grids", {}).get("choices", [])
        blocks = blocks if isinstance(blocks, list) else ([blocks] if blocks else [])
        total = sum(int(b.get("rows", 0)) for b in blocks) or 50
        return list(range(1, total + 1))

    def _answer_matrix(self, res, qnos=None):
        """答题明细矩阵（v1.15.0，Excel 式）：返回 (题号列表, 单元格列表)。
        单元格=该题涂的字母（多涂多字母、低置信度带 ?、空题留白）。"""
        qnos = qnos or self._matrix_qnos()
        amb = res.get("choice_ambiguous", {})
        low = set(res.get("low_confidence") or [])
        cells = []
        for q in qnos:
            cell = ""
            if q in amb and amb[q]:
                cell = "".join(amb[q])
            elif res.get("choices", {}).get(q):
                cell = res["choices"][q]
            if cell and q in low:
                cell += "?"
            cells.append(cell)
        return qnos, cells

    def _answer_summary(self, res):
        """结果表「答题明细」列：Excel 式对位串（v1.15.0）——每个槽位对应
        一道题（列头即题号，见列标题），空题显示 ·，低置信度带 ?。
        例（1-10 题）：B D A · B A A C A C。"""
        qnos, cells = self._answer_matrix(res)
        return " ".join(c if c else "·" for c in cells)

    def _insert_live_row(self, res, no):
        """扫描过程中实时插入一行识别结果。阅卷精灵式：名次/班级统计由
        「单科成绩」页的「计算成绩」按钮按需计算；v1.26.1 起客观分扫描
        完当场显示（纯查表运算，不影响扫描速度），列顺序为
        考号|标记|姓名|班级|客观分|Z1..|总分|名次，智能阅的 Z 列显示 —
        （后台批改完成后由队列实时填分）。"""
        try:
            qnos = self._matrix_qnos()
            self._build_result_tree(qnos)
            _, cells = self._answer_matrix(res, qnos)
            no_ = str(res.get("student_no", "") or "")
            info = self.roster.get(no_) if (self.roster and no_) else {}
            flags = "；".join(_visible_flags(res.get("flags", [])))
            hint = self._no_hint(no_, res.get("student_no_alts"))
            if hint:
                flags = f"{flags}；{hint}" if flags else hint
            # 客观分当场显示（不排名不算班级统计——那是「计算成绩」的事）
            try:
                score_map, multi_set, partial_map = self._current_objective()
                obj, _detail = grading.objective_score(
                    res.get("choices") or {}, self.answer_key,
                    self.template or {}, score_map=score_map,
                    ambiguous=res.get("choice_ambiguous"),
                    multi_set=multi_set, partial_map=partial_map)
            except Exception as e:
                # v1.30.12：不再静默留空——客观分算不出来时表里是一片空白，
                # 用户无从判断是「这卡没涂」还是「算分出错」。写日志提示。
                obj = ""
                self._log(f"⚠ 实时客观分计算失败（{e}），该卡客观分暂空")
            sub = res.get("sub_scores") or {}
            zvals = [("—" if sub.get(k) is None else sub.get(k))
                     for k in self._sub_keys()]
            iid = self.tree.insert(
                "", "end",
                values=(no_, info.get("姓名", ""), info.get("班级", ""),
                        obj, *zvals, "", "", *cells, flags))
            self._res_iid[id(res)] = iid
            p = res.get("_img")
            if p:
                self._row_img[iid] = p
                if p not in self._batch_pages:
                    self._batch_pages.append(p)
            self.tree.see(self.tree.get_children()[-1])
        except Exception as e:
            self._log(f"第 {no} 张实时显示失败: {e}")

    def _store_results(self, results):
        """只保存识别结果，不算分（阅卷精灵式，按「计算成绩」才算）。
        v1.16.0：新扫描的卡【追加】到当前学科已有数据之后——只有手动
        点「清除录入数据」才清空，重扫/换批不再整体覆盖旧数据。"""
        self.omr_results = (self.omr_results or []) + list(results)
        # v1.32.0：识别完成即自动跑一遍异常卡重读（重号/单张班 → 本班缺考号）
        self._rerecognize_abnormal_cards()
        self.students = []          # 录入变了，旧成绩作废（须重新计算）
        self.report_stats = None
        self._data_ans_sig = self._ans_sig()   # 记下这批数据用的标答
        self._save_subject_state()
        self._log(f"扫描完成：新识别 {len(results)} 张，追加后共 "
                  f"{len(self.omr_results)} 张，已保存到学科"
                  f"「{self.subject_name or '未分科'}」（原图已存档）。"
                  f"算分请到「单科成绩」页点「计算成绩」按钮")

    def _merge_results(self, results):
        """把新识别的一批卡并入当前录入数据（按存档原图路径 _img 去重）。

        v1.30.12：「识别已保存图片」此前把整份 omr_results **整体覆盖**——
        选一个子文件夹重新识别，顺手把别的批次已录入的卡全抹了（而且立即
        落盘，无法撤销）；而「扫描并识别」走 _store_results 是追加。两条
        路径语义不对称，用户很难预料哪一次会清数据。

        现统一为「按 _img 路径合并」：同一张原图重新识别 → 就地替换该行
        （不产生重复行）；新原图 → 追加到末尾。返回 (合并后列表, 新增数,
        替换数)。
        """
        merged = list(self.omr_results or [])
        idx_by_img = {}
        for i, r in enumerate(merged):
            p = str(r.get("_img") or "")
            if p and p not in idx_by_img:
                idx_by_img[p] = i
        n_new = n_rep = 0
        for r in results or []:
            p = str(r.get("_img") or "")
            if p and p in idx_by_img:
                merged[idx_by_img[p]] = r
                n_rep += 1
            else:
                merged.append(r)
                if p:
                    idx_by_img[p] = len(merged) - 1
                n_new += 1
        return merged, n_new, n_rep

    def _process_results(self, results, replace=True):
        """算分 + 刷新界面 + 落盘。

        replace=True（默认，重算路径）：results 就是当前全部录入数据，
        原地替换后整体重算。
        replace=False（识别已保存图片路径）：results 只是新识别出的那一批
        → 按 _img 路径并入已有数据（见 _merge_results）后整体重算，
        不再整体覆盖抹掉别的批次。
        """
        if replace:
            self.omr_results = results
        else:
            self.omr_results, n_new, n_rep = self._merge_results(results)
            self._log(f"识别已保存图片：新增 {n_new} 张、替换同图 {n_rep} 张，"
                      f"并入后共 {len(self.omr_results)} 张")
            # v1.32.0：重新识别存量图后同样自动核查异常卡（本方法随后算分）
            self._rerecognize_abnormal_cards()
        if not self.answer_key:
            self._log("警告：未设置答案，客观分将按 0 计算")
        try:
            score_map, multi_set, partial_map = self._current_objective()
            sub_max_map = self._current_sub_max_map()
        except ValueError as e:
            messagebox.showerror("客观题设置格式有误，未重新算分", str(e))
            return
        grade_sub = self._grade_subjective()
        self.students, _ = grading.compute_all(
            self.omr_results, self.template, self.answer_key, self.roster,
            grade_subjective=grade_sub, score_map=score_map,
            sub_max_map=sub_max_map, multi_set=multi_set,
            partial_map=partial_map)
        # 应用手动修正
        for st in self.students:
            ov = self.overrides.get(st["考号"])
            if ov:
                if "客观分" in ov:
                    st["客观分"] = ov["客观分"]
                if "主观分" in ov:
                    st["主观分"] = ov["主观分"]
                st["总分"] = round(st["客观分"] + st["主观分"], 1)
        # v1.30.1：问题卡（考号未涂/不在名单/重复）标记并不计入成绩——
        # 修复（补录考号/重识别）后重算即自动计入；打印/Excel/统计口径
        # 一律不含问题卡
        abnormal = self._abnormal_index()
        for i, st in enumerate(self.students):
            if i in abnormal:
                st["问题卡"] = abnormal[i]
        self._render_results()
        # v1.16.0：打印统计（名次/对比表/正答率/分数段）计算阶段算好，
        # 随成绩存盘——打印时直接取用，不从内存现场现算
        # v1.30.1：统计口径=计入成绩的学生（不含问题卡）
        self.report_stats = grading.compute_report_stats(
            self._counted_students(), self.answer_key,
            grade_subjective=grade_sub,
            full_score=self._full_score(), roster=self.roster,
            sub_cols=self._graded_sub_cols(),
            q_opts=self._q_declared_opts())
        self._refresh_class_tree()
        # 客观题作答入库（v1.29.0）：已有「选项→知识点」映射时，把每个
        # 学生每题的选择查表写入画像库——纯数据库操作，零 token
        try:
            _n_obj = self._record_objective_portrait()
            if _n_obj:
                self._log(f"客观题作答已入画像库（{_n_obj} 条；"
                          f"「学情画像」页可查知识点掌握）")
        except Exception as e:
            self._log(f"⚠ 客观题学情入库失败：{e}")
        # v1.16.0：计算结果立即落盘（关软件/断电后原样恢复，打印从盘取数）
        self._save_subject_state()
        # 名单核对：识别出的考号有多少没匹配上名单
        if self.roster is not None:
            missing = [st["考号"] for st in self.students
                       if st["考号"] and st["考号"] not in self.roster.rows]
            if missing:
                self._log(f"警告：{len(missing)} 名学生的考号不在名单中"
                          f"（前5个：{missing[:5]}）。请检查名单文件格式或考号涂卡是否正确。")
            else:
                self._log("名单核对：所有识别的考号都已匹配到姓名 ✓")
        self._log(f"共识别 {len(self.students)} 名学生，详见上方表格")

    def _abnormal_index(self):
        """异常卡索引（v1.16.0 第 8 条）：{omr_results 下标: 异常原因}。
        考号未涂/未识别、考号不在名单、考号重复（多张卡）三种。"""
        from collections import Counter
        nos = [str(r.get("student_no", "") or "") for r in self.omr_results]
        cnt = Counter(no for no in nos if no)
        out = {}
        for i, no in enumerate(nos):
            if not no:
                out[i] = "考号未涂/未识别"
            elif self.roster is not None and no not in self.roster.rows:
                out[i] = "考号不在名单"
            elif cnt[no] > 1:
                out[i] = f"考号重复（共{cnt[no]}张卡）"
        return out

    def _render_results(self):
        """把 self.students 渲染进结果表（计算成绩与重启恢复共用）。
        v1.16.0：答题明细拆逐题列（列头=数字题号）；识别异常的卡置顶
        （行底色 + 【问题卡·未计入成绩·原因】标签，v1.30.1 改文案），
        补录考号后重算即恢复正常排序。"""
        qnos = self._matrix_qnos()
        self._build_result_tree(qnos)
        self._reset_sort_indicator()
        # v1.30.1：名次只在计入成绩的学生里排（问题卡不占名次）
        counted = self._counted_students()
        counted_ranks = report.rank_students(counted)
        rank_by_id = {}
        for st, rk in zip(counted, counted_ranks):
            rank_by_id[id(st)] = rk
        self.tree.delete(*self.tree.get_children())
        self._row_img = {}
        self._res_iid = {}
        pages = []
        abnormal = self._abnormal_index()
        # 异常行置顶（保持识别顺序），正常行按名次
        normal = [(rank_by_id.get(id(self.students[i]), 9999), i)
                  for i in range(len(self.students))
                  if i not in abnormal]
        normal.sort(key=lambda t: (t[0], t[1]))
        order = [i for i in range(len(self.students)) if i in abnormal] \
            + [i for _, i in normal]
        for i in order:
            st, res = self.students[i], (self.omr_results[i] or {})
            rk = rank_by_id.get(id(st), "—")
            mark = "；".join(_visible_flags(st["flags"]))
            hint = self._no_hint(st["考号"], (res or {}).get("student_no_alts"))
            if hint:
                mark = f"{mark}；{hint}" if mark else hint
            if i in abnormal:
                mark = f"【问题卡·未计入成绩·{abnormal[i]}】{mark}"
            # Z1..Zn：各主观题得分（有分显示分，没涂/未批显示 —）
            sub_scores = (res or {}).get("sub_scores") or {}
            zvals = []
            for k in self._sub_keys():
                v = sub_scores.get(k)
                zvals.append("—" if v is None else v)
            _, cells = self._answer_matrix(st.get("_omr", {}), qnos)
            iid = f"row{i}"
            self.tree.insert("", "end", iid=iid,
                             values=(st["考号"], st["姓名"], st["班级"],
                                     st["客观分"], *zvals, st["总分"], rk,
                                     *cells, mark),
                             tags=("abnormal",) if i in abnormal else ())
            self._res_iid[id(res)] = iid
            p = (res or {}).get("_img")
            if p:
                self._row_img[iid] = p
                if os.path.exists(p) and p not in pages:
                    pages.append(p)
        self._batch_pages = pages

    def _on_tree_click(self, event):
        """客观分/主观分 Z 列单击就地改分（v1.30.9 Z 列，v1.30.11 扩到
        客观分列）：点格原位出现输入框，回车=应用、Esc=取消、失焦=应用，
        空白=清除（客观分=恢复识别计算值，Z 格=清掉该大题分）。落库分别
        走 _apply_obj_only_fix（overrides）/ _apply_sub_only_fix（sub_scores）。
        其余列走原有选择/双击行为，不受影响。"""
        try:
            if self.tree.identify("region", event.x, event.y) != "cell":
                return
        except Exception:
            return
        iid = self.tree.identify_row(event.y)
        col = self.tree.identify_column(event.x)
        if not iid or not col.startswith("#"):
            return
        k = int(col[1:]) - 1
        zcols = getattr(self, "_zcols", ())
        n_base = 4                  # 考号/姓名/班级/客观分
        if k == 3:                  # 客观分列（v1.30.11）
            idx = self._row_index(iid)
            if idx is None or not (0 <= idx < len(self.omr_results)):
                return
            if not str((self.omr_results[idx] or {}).get("student_no") or ""):
                messagebox.showwarning(
                    "客观分", "这张卡考号未涂/未识别，请先双击行补录考号再改分。",
                    parent=self.root)
                return
            bbox = self.tree.bbox(iid, col)
            if not bbox:
                return
            self._edit_obj_cell_inplace(bbox, idx, self.tree.set(iid, col))
            return
        if not (n_base <= k < n_base + len(zcols)):
            return
        idx = self._row_index(iid)
        if idx is None or not (0 <= idx < len(self.omr_results)):
            return
        sid = self._sub_keys()[k - n_base]
        bbox = self.tree.bbox(iid, col)
        if not bbox:
            return
        cur = ((self.omr_results[idx] or {}).get("sub_scores") or {}).get(sid)
        self._edit_z_cell_inplace(bbox, idx, sid, cur)

    def _edit_z_cell_inplace(self, bbox, idx, sid, cur):
        """Z 格原位输入框（v1.30.9；v1.30.11 输入框抽成共用 _inplace_entry）。"""
        self._inplace_entry(bbox, cur, "主观分",
                            lambda v: self._apply_sub_only_fix(idx, sid, v))

    def _edit_obj_cell_inplace(self, bbox, idx, cur_disp):
        """客观分格原位输入框（v1.30.11）：初值=当前显示值（含人工覆盖）。"""
        try:
            cur = float(str(cur_disp).strip())
        except (TypeError, ValueError):
            cur = None
        self._inplace_entry(bbox, cur, "客观分",
                            lambda v: self._apply_obj_only_fix(idx, v))

    def _inplace_entry(self, bbox, cur, title, apply_fn):
        """结果表格就地输入框（v1.30.9 Z 列/v1.30.11 客观分共用）：
        回车/失焦应用、Esc 取消；空白/—=传 None（清除/恢复识别值）。"""
        x, y, w, h = bbox
        ent = tk.Entry(self.tree, justify="center")
        ent.place(in_=self.tree, x=x, y=y, width=w, height=h)
        ent.insert(0, "" if cur is None else f"{cur:g}")
        ent.icursor("end")
        ent.focus_set()
        st = {"done": False}

        def _apply(*_a):
            if st["done"]:
                return
            st["done"] = True
            raw = ent.get().strip()
            v = None
            if raw not in ("", "—", "-"):
                try:
                    v = float(raw)
                except ValueError:
                    messagebox.showwarning(
                        title, f"「{raw}」不是数字，已取消本次修改",
                        parent=self.root)
                    ent.destroy()
                    return
            apply_fn(v)
            ent.destroy()

        ent.bind("<Return>", _apply)
        ent.bind("<FocusOut>", _apply)
        ent.bind("<Escape>", lambda _e: (st.update(done=True),
                                         ent.destroy()))

    def _apply_obj_only_fix(self, idx, v):
        """客观分就地改分落库（v1.30.11）：写 overrides["客观分"]（同
        _apply_score_fix 口径，随学科存盘重启还在），重算并保存。
        v=None=清除覆盖、恢复识别计算值。返回是否真的改了。"""
        if not (0 <= idx < len(self.omr_results)):
            return False
        no = str((self.omr_results[idx] or {}).get("student_no", "") or "")
        if not no:
            return False
        ov = dict(self.overrides.get(no) or {})
        if v is None:
            if "客观分" not in ov:
                return False
            ov.pop("客观分", None)
        else:
            if ov.get("客观分") == v:
                return False
            ov["客观分"] = v
        if ov:
            self.overrides[no] = ov
        else:
            self.overrides.pop(no, None)
        self._process_results(self.omr_results)
        self._save_subject_state()
        self._log(f"已修正 {no}：客观="
                  + ("恢复识别值" if v is None else f"{v:g}"))
        return True

    def _apply_sub_only_fix(self, idx, sid, v):
        """Z 列就地改分落库（v1.30.9）：只动一个大题的 sub_scores，改了
        各题分清旧「主观总分」覆盖（同 _apply_score_fix 口径），重算并
        随学科保存。返回是否真的改了。"""
        if not (0 <= idx < len(self.omr_results)):
            return False
        res = self.omr_results[idx]
        no = str(res.get("student_no", "") or "")
        sub_scores = res.setdefault("sub_scores", {})
        cur = sub_scores.get(sid)
        if v is None:
            if cur is None:
                return False
            sub_scores.pop(sid, None)
        else:
            if v == cur:
                return False
            sub_scores[sid] = v
        ov = dict(self.overrides.get(no) or {})
        ov.pop("主观分", None)
        if ov:
            self.overrides[no] = ov
        else:
            self.overrides.pop(no, None)
        self._process_results(self.omr_results)
        self._save_subject_state()
        self._log(f"已修正 {no or '（空）'}：{sid}="
                  + ("—" if v is None else f"{v:g}"))
        return True

    def on_row_double_click(self, _evt=None):
        sel = self.tree.selection()
        if not sel:
            return
        iid = sel[0]
        # v1.30.9：双击数据行直接开「大图综合窗」（原图 + 改学号/删除本图
        # 都在窗内工具栏和右键；←/→ 可整批翻页）。v2.4.0 起改分只走本表
        # 双击对话框，预览窗不再提供改分按钮。无图或旧数据（没存档路径）
        # 退回原对话框流程。
        p = self._row_img.get(iid)
        if p and os.path.exists(p):
            pages = self._batch_pages if p in self._batch_pages else [p]
            self._open_image_viewer(
                pages, pages.index(p) if p in pages else 0)
            return
        if not self.students:
            messagebox.showwarning(
                "提示", "还没有计算过成绩，请先到「单科成绩」页点「计算成绩」")
            return
        no = str(self.tree.item(iid, "values")[0])
        # 异常行（v1.16.0 第 8 条）：双击进「补录考号」，已识别的选项保留
        idx = self._row_index(iid)
        if idx is not None and idx in self._abnormal_index():
            self._fix_student_no(idx)
            return
        self._edit_score_by_idx(idx)

    def _edit_score_by_idx(self, idx):
        """按 omr_results 下标弹「改分」对话框（v1.30.5）。
        成绩表双击走这条链路：_FixDialog → _apply_score_fix
        （overrides + sub_scores 回写 + 重算 + 落盘）。"""
        if idx is None or not (0 <= idx < len(self.omr_results)):
            return
        if not self.students:
            messagebox.showwarning(
                "提示", "还没有计算过成绩，请先到「单科成绩」页点「计算成绩」")
            return
        res = self.omr_results[idx] or {}
        no = str(res.get("student_no", "") or "")
        st_hit = None
        for st in self.students:
            if str(st["考号"]) == no:
                st_hit = st
                break
        if st_hit is None:
            messagebox.showwarning(
                "提示", f"这张卡（考号 {no or '空'}）不在当前成绩表里，"
                        "请先补录考号再改分。")
            return
        qnos, cells = self._answer_matrix(st_hit.get("_omr", {}))
        sub_items = [(k, (res.get("sub_scores") or {}).get(k))
                     for k in self._sub_keys()]
        dlg = _FixDialog(self.root, no, st_hit["客观分"], st_hit["主观分"],
                         matrix=(qnos, cells), sub_items=sub_items)
        if dlg.ok:
            self._apply_score_fix(no, res, dlg)

    def _viewer_card_idx(self, img_path):
        """预览窗口用：图片路径 → omr_results 下标（找不到返回 None）。"""
        if not img_path:
            return None
        for i, res in enumerate(self.omr_results or []):
            if (res or {}).get("_img") == img_path:
                return i
        return None

    def _apply_score_fix(self, no, res, dlg):
        """人工修正落库（v1.30.4）：客观分/主观总分走 overrides（随学科
        存盘，重启还在）；主观各题分（主观1/主观2…）直接写回该卡的
        sub_scores——Z 列、主观分求和、打印明细全部自然跟着走。改了
        各题分时清掉旧的「主观总分」覆盖，免得旧总分压住新求和。"""
        sub_scores = (res.setdefault("sub_scores", {}) if res is not None
                      else {})
        edited = False
        for sid, v in (dlg.sub_vals or {}).items():
            cur = sub_scores.get(sid)
            if v is None:
                if cur is not None:
                    sub_scores.pop(sid, None)
                    edited = True
            elif v != cur:
                sub_scores[sid] = v
                edited = True
        ov = dict(self.overrides.get(no) or {})
        ov["客观分"] = dlg.obj
        if edited:
            ov.pop("主观分", None)
            sub_note = "；".join(
                f"{sid}=" + ("—" if v is None else f"{v:g}")
                for sid, v in (dlg.sub_vals or {}).items())
        else:
            if dlg.sub_total is not None:
                ov["主观分"] = dlg.sub_total
            sub_note = f"主观={dlg.sub:g}"
        if ov:
            self.overrides[no] = ov
        else:
            self.overrides.pop(no, None)
        self._process_results(self.omr_results)
        self._save_subject_state()   # 人工修正随学科保存
        self._log(f"已修正 {no}：客观={dlg.obj:g} {sub_note}"
                  + ("（按各题求和）" if edited else ""))

    def _row_index(self, iid):
        """结果表行 iid（row<i>）→ omr_results 下标；非计算行返回 None。"""
        s = str(iid)
        if s.startswith("row") and s[3:].isdigit():
            i = int(s[3:])
            if 0 <= i < len(self.omr_results):
                return i
        return None

    def _fix_student_no(self, idx):
        """改考号（v1.16.0 补录，v1.27.3 升级）：弹出该卡原图 + 考号区放大，
        输入框预填当前识别值（开「前缀免识别」时自动补前缀、选中识别尾段），
        名单实时核对姓名；确定后成绩归位重算，已识别的选项保留不动。"""
        res = self.omr_results[idx]
        old = str(res.get("student_no", "") or "")
        expect_len = 0
        if self.roster:
            expect_len = len(next(iter(self.roster.rows), ""))
        prefix = str((getattr(self, "template", None) or {}).get(
            "student_no_prefix", "") or "")
        if not prefix:
            # v1.30.4 兜底：模板上没注入到前缀（换模板/切学科时机差）时，
            # 直接取「考号前缀免识别」框的值——补录框不再出现空输入，
            # 名单前缀（如 00064）照常预填、识别尾段照常预选中
            try:
                prefix = str(self.no_prefix_var.get() or "").strip()
            except Exception:
                prefix = ""
            if prefix:
                t = getattr(self, "template", None)
                if t is not None:
                    t["student_no_prefix"] = prefix   # 顺手补注入
        # v1.27.12：已占用的考号表（其它卡的考号）——补录撞号当场红字
        # 警告 + 二次确认。1030 物理批实踩：page_084 补录成 000642043
        # 时该号已有另一张卡，无任何提示，成绩单上两个号各挂一张、
        # 正主反而查无此人。
        taken = {}
        for _i, _r in enumerate(self.omr_results):
            if _i == idx:
                continue
            _no = str(_r.get("student_no", "") or "")
            if _no:
                taken[_no] = os.path.basename(_r.get("_img", "") or "另一张卡")
        dlg = _NoFixDialog(self.root, old, res.get("_img"), self.template,
                           self.roster, expect_len, prefix, taken=taken)
        self.root.wait_window(dlg)
        if not dlg.ok:
            return
        new = dlg.result_no
        hit = self.roster.get(new) if self.roster else {}
        res["student_no"] = new
        res.setdefault("flags", [])
        res["flags"].append(f"考号已人工补录：{old or '空'}→{new}"
                            + (f"（{hit.get('姓名', '')}）" if hit else ""))
        self._process_results(self.omr_results)
        self._save_subject_state()       # 补录立即落盘（关软件重开还在）
        self._log(f"已补录考号：{old or '空'} → {new}"
                  + (f"（{hit.get('姓名', '')}），成绩已归位" if hit else "（不在名单，仍标记异常）"))

    # ---- 单卡删除 / 重新识别 / 一键清除异常（v1.16.0 第 8 条）----
    def _on_row_popup(self, event):
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        self.tree.selection_set(iid)
        idx = self._row_index(iid)
        if idx is None:
            return
        menu = tk.Menu(self.tree, tearoff=0)
        menu.add_command(label="查看原图 / 改考号…",
                         command=lambda: self._fix_student_no(idx))
        menu.add_command(label="重新识别此卡（用存档原图）",
                         command=lambda: self._rerecognize_card(idx))
        menu.add_command(label="异常卡重读（重号/单张班，匹配缺考号）",
                         command=self._rerecognize_abnormal_cards_manual)
        menu.add_command(label="删除此卡…",
                         command=lambda: self._delete_card(idx))
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _delete_card(self, idx):
        """删除一张卡的录入数据（考号重复/录错无法挽救时用）。
        v1.30.9：返回是否删除成功（预览窗「删除本图」据此关窗）。"""
        if not (0 <= idx < len(self.omr_results)):
            return False
        res = self.omr_results[idx]
        no = str(res.get("student_no", "") or "（空）")
        name = (self.roster.get(no) or {}).get("姓名", "") if self.roster else ""
        img = res.get("_img", "")
        if not messagebox.askyesno(
                "删除此卡",
                f"确定删除这张卡的录入数据？\n\n考号：{no}"
                + (f"（{name}）" if name else "")
                + f"\n选项：{len(res.get('choices', {}))} 题"
                + (f"\n原图：{os.path.basename(img)}" if img else "")
                + "\n\n删除后算成绩/打印/导出都不再包含这张卡（存档原图不动）。"):
            return False
        del self.omr_results[idx]
        self.students = []
        self.report_stats = None
        self._process_results(self.omr_results)   # 重算并立即落盘
        self._log(f"已删除 1 张卡（考号 {no}），成绩已重算")
        return True

    def _rerecognize_card(self, idx):
        """对一张卡用存档原图重新识别（读出的选项自动填充归位）。"""
        if not (0 <= idx < len(self.omr_results)):
            return
        res = self.omr_results[idx]
        img_path = res.get("_img")
        if not img_path or not os.path.exists(img_path):
            messagebox.showwarning("重新识别", "该卡没有可用的存档原图")
            return
        from .image_prep import looks_color
        img = omr.load_image(img_path)
        dropout_i = looks_color(img)
        try:
            new = omr.recognize_card_autoflip(
                img, self.template, page_name=f"refix_{idx}",
                read_subjective=self._read_subjective(),
                dropout=dropout_i, segments=self._obj_qset(),
                faint_fallback=self._faint_enabled(),
                sub_ids=self._sub_read_ids(),
                                stripes_fix=self._stripes_enabled())
        except Exception as e:
            messagebox.showerror("重新识别失败", str(e))
            return
        # 保留人工补录的考号（重识别只刷新涂点读数）
        manual = [f for f in res.get("flags", []) if "人工补录" in f]
        if manual and new.get("student_no") != res.get("student_no"):
            new["student_no"] = res["student_no"]
            new["flags"] = [f for f in new.get("flags", [])
                            if "考号未涂" not in f] + manual
        new["_img"] = img_path
        self.omr_results[idx] = new
        self._process_results(self.omr_results)   # 刷新并立即落盘
        self._log(f"已重新识别第 {idx + 1} 张卡（考号 "
                  f"{new.get('student_no') or '（空）'}，"
                  f"{len(new.get('choices', {}))} 题），结果已保存")

    def _rerecognize_abnormal_cards(self, manual=False):
        """异常卡学号严格重读（v1.32.0，自动 + 手动两种触发）。

        查重号 / 主班之外「只有一个该班」的卡 / 考号未涂或不在名单：
        用多偏移 + 次优数位枚举重读考号，只在本班缺考号里找候选；
        精确命中且证据明显更强 → 自动改号，接近但不确定 → 只打人工
        核对提示。学生自己涂错的情况一律留给老师改。
        """
        if not self.omr_results:
            if manual:
                messagebox.showinfo("异常卡重读", "当前没有识别结果")
            return 0
        # 自动路径限 20 张：300+ 异常卡的大批若全跑 strict 重读会卡界面
        # 十几分钟；手动入口不设上限，老师可按需全量跑。
        info, changes, notes = card_reread.rerecognize_abnormal(
            self.omr_results, self.roster, self.template,
            max_targets=0 if manual else 20)
        cls = info.get("main_class") or "（名单未标班级）"
        self._log(
            f"异常卡重读：主要班级 {cls}，本批缺考 {len(info.get('absent') or [])} 人，"
            f"待核查 {len(info.get('targets') or {})} 张，自动修正 "
            f"{len(changes)} 张")
        for c in changes:
            self._log(f"  第{c['idx'] + 1}张：{c['old'] or '空'} → {c['new']}"
                      f"（{c['reason']}），请对照原图核对")
        for n in notes[:8]:
            self._log("  " + n)
        if changes or notes:
            # notes 里可能带「接近缺考号」的人工核对旗标，也要落盘
            if manual:
                self._process_results(self.omr_results)  # 手动入口立即重算
            else:
                # 自动路径：调用方随后会算分（扫描页）或正在 _process_results
                self.students = []
                self.report_stats = None
                self._save_subject_state()
        elif manual:
            messagebox.showinfo(
                "异常卡重读",
                "已核查 %d 张异常卡：%d 张自动修正，%d 条需人工核对。\n"
                "详见运行日志。" % (len(info.get("targets") or {}),
                                    len(changes), len(notes)))
        return len(changes)

    def _rerecognize_abnormal_cards_manual(self):
        """右键菜单入口：异常卡重读（结果表任意行右键）。"""
        self._rerecognize_abnormal_cards(manual=True)

    def clear_abnormal_cards(self):
        """一键清除全部异常卡（考号未涂/不在名单/重复）。"""
        abnormal = self._abnormal_index()
        if not abnormal:
            messagebox.showinfo("清除异常", "当前批次没有异常卡")
            return
        nos = [str(self.omr_results[i].get("student_no", "") or "（空）")
               for i in sorted(abnormal)]
        if not messagebox.askyesno(
                "一键清除异常卡",
                f"将清除全部 {len(abnormal)} 张异常卡：\n"
                + "、".join(nos[:10]) + ("…" if len(nos) > 10 else "")
                + "\n\n清除后算成绩/打印/导出都不再包含这些卡。确定？"):
            return
        keep = [i for i in range(len(self.omr_results)) if i not in abnormal]
        self.omr_results = [self.omr_results[i] for i in keep]
        self.students = []
        self.report_stats = None
        self._process_results(self.omr_results)
        self._log(f"已一键清除 {len(abnormal)} 张异常卡，成绩已重算")

    # ================= 页签3：成绩单 =================
    def _build_report_tab(self):
        f = self.tab_report
        top = ttk.LabelFrame(f, text="成绩单信息")
        top.pack(fill="x", padx=8, pady=8)
        ttk.Label(top, text="科目:").grid(row=0, column=0, padx=4, pady=4)
        # 科目下拉（v1.20.0）：列出软件里已有的学科，不用再手打；
        # 不锁 readonly——新学科仍可直接打字。选中=填入成绩单抬头
        # （与手打等价的现有联动；学科数据切换仍用「标准答案/试卷录入」页的学科下拉）
        self.exam_subj = ttk.Combobox(top, width=10)
        self.exam_subj.grid(row=0, column=1, padx=4)
        self.exam_subj.bind("<Button-1>", lambda _e: self._refresh_subject_list())
        ttk.Label(top, text="项目:").grid(row=0, column=2, padx=4)
        self.exam_proj = ttk.Entry(top, width=24)
        self.exam_proj.grid(row=0, column=3, padx=4)
        # 兼容旧引用（exam_cls 不再是输入控件，班级选择移到下方树形复选）
        self.exam_cls = ttk.Combobox(top, width=12, state="readonly")
        ttk.Button(top, text="计算成绩", command=self.calculate_scores).grid(
            row=1, column=0, columnspan=2, pady=6, padx=4)
        ttk.Button(top, text="生成 Excel 成绩单", command=self.gen_excel).grid(
            row=1, column=2, columnspan=2, pady=6, padx=4)
        ttk.Button(top, text="打印预览", command=self.preview_report).grid(
            row=1, column=4, pady=6, padx=4)
        ttk.Button(top, text="打印成绩单", command=self.print_report).grid(
            row=1, column=5, pady=6, padx=4)
        ttk.Button(top, text="打印错题名单", command=self.print_wrong_list).grid(
            row=1, column=6, pady=6, padx=4)

        # 打印班级：内联展开勾选面板（v1.20.0，WPS 筛选式：点箭头在行下方
        # 展开，不出独立窗口）+ 成绩核对表
        prev = ttk.LabelFrame(
            f, text="打印班级（点右侧箭头展开勾选；勾几个班打几份，"
                    "选「全部」=每个班各打一份）")
        prev.pack(fill="both", expand=True, padx=8, pady=4)
        self._prev_frm = prev              # 内联面板的父容器
        cls_frm = ttk.Frame(prev)
        cls_frm.pack(fill="x", padx=4, pady=2)
        self._cls_checked = set()          # 勾选的班级名（空=全部）
        self._cls_list = []                # 当前成绩里实际出现的班级
        self._cls_panel = None             # 内联面板（点开时创建）
        self._cls_arrow = tk.Button(cls_frm, text="▾ 班级", font=("Microsoft YaHei", 11),
                                    relief="groove", command=self._toggle_cls_panel)
        self._cls_arrow.pack(side="left", padx=4)
        self.cls_sel_var = tk.StringVar(value="已选：全部")
        ttk.Label(cls_frm, textvariable=self.cls_sel_var).pack(
            side="left", padx=10)

        pcols = ("考号", "姓名", "班级", "客观分", "主观分", "总分", "名次")
        self.preview_tree = ttk.Treeview(prev, columns=pcols, show="headings",
                                         height=8)
        pw = {"考号": 100, "姓名": 90, "班级": 70, "客观分": 70, "主观分": 70,
              "总分": 70, "名次": 60}
        for c in pcols:
            self.preview_tree.heading(c, text=c)
            self.preview_tree.column(c, width=pw[c], anchor="center")
        self.preview_tree.pack(side="left", fill="both", expand=True)
        self.preview_scroll = ttk.Scrollbar(prev, orient="vertical",
                                            command=self.preview_tree.yview)
        self.preview_scroll.pack(side="right", fill="y")
        self.preview_tree.configure(yscrollcommand=self.preview_scroll.set)
        # v1.28.0：底部说明行删除（工作流挪「标准答案」页、其余进使用
        # 说明书），整块空间留给打印预览/核对表；preview_stats 只在真有
        # 统计时出字（_render_preview_table），默认空串不占视觉
        self.preview_stats = ttk.Label(prev, text="")

    # ---- 打印班级：竖向浮动勾选面板（v1.18.0）----
    def _refresh_class_tree(self):
        """按当前成绩刷新班级列表与「已选」提示行（勾选保留仍有效的班）。"""
        self._cls_list = sorted({str(st.get("班级", "")) for st in self.students
                                 if st.get("班级")})
        self._cls_checked &= set(self._cls_list)
        self._update_cls_label()

    def _update_cls_label(self):
        if self._cls_checked:
            self.cls_sel_var.set("已选：" + "、".join(sorted(self._cls_checked)))
        else:
            self.cls_sel_var.set("已选：全部（每个班各打一份）")

    # ---- 内联展开面板（WPS 筛选式）----
    def _toggle_cls_panel(self):
        if self._cls_panel is not None and self._cls_panel.winfo_ismapped():
            self._collapse_cls_panel()
        else:
            self._expand_cls_panel()

    def _expand_cls_panel(self):
        """在按钮行正下方展开竖排勾选面板（普通 Frame，随主窗口，无弹窗）。"""
        self._collapse_cls_panel()
        classes = list(self._cls_list)
        panel = tk.Frame(self._prev_frm, bd=1, relief="solid",
                         bg=theme.BG_SUBTLE)
        # 面板放在班级行正下方、成绩核对表之前
        panel.pack(before=self.preview_tree, side="top", fill="x",
                   padx=4, pady=(0, 2))
        big = ("Microsoft YaHei", 12)
        self._cls_panel_vars = {}

        def on_toggle_all():
            # 勾「全部」=各班全勾；取消「全部」=各班全清（WPS 筛选习惯）
            for v in self._cls_panel_vars.values():
                v.set(bool(self._cls_all_var.get()))
            self._apply_panel_selection()

        def on_toggle_cls():
            if not all(v.get() for v in self._cls_panel_vars.values()):
                self._cls_all_var.set(False)
            self._apply_panel_selection()

        self._cls_all_var = tk.BooleanVar(value=not self._cls_checked)
        tk.Checkbutton(panel, text="全部（每个班各打一份）",
                       variable=self._cls_all_var, command=on_toggle_all,
                       font=big, anchor="w", bg=theme.BG_SUBTLE).grid(
            row=0, column=0, sticky="w", padx=8, pady=2)
        for i, cls in enumerate(classes, 1):
            v = tk.BooleanVar(value=not self._cls_checked or
                              cls in self._cls_checked)
            self._cls_panel_vars[cls] = v
            tk.Checkbutton(panel, text=cls, variable=v, command=on_toggle_cls,
                           font=big, anchor="w", bg=theme.BG_SUBTLE).grid(
                row=i, column=0, sticky="w", padx=24, pady=2)
        if not classes:
            tk.Label(panel, text="（还没有班级数据，先点「计算成绩」）",
                     font=big, bg=theme.BG_SUBTLE).grid(row=1, column=0, sticky="w",
                                                  padx=8, pady=4)
        self._cls_panel = panel
        self._cls_arrow.config(text="▴ 班级")
        # 点面板外任意处收起（root 层 <Button-1> 只此一处绑定，收起时统一解绑）
        self.root.bind("<Button-1>", self._on_click_outside_cls, add="+")

    def _on_click_outside_cls(self, event):
        panel = self._cls_panel
        if panel is None or not panel.winfo_ismapped():
            return
        w = event.widget
        while w is not None:
            if w is panel or w is self._cls_arrow:
                return
            parent = w.master if isinstance(w, tk.Misc) else None
            w = parent
        self._collapse_cls_panel()

    def _collapse_cls_panel(self):
        if self._cls_panel is not None:
            self._cls_panel.destroy()
            self._cls_panel = None
            try:
                self.root.unbind("<Button-1>")   # root 层仅此外部点击绑定
            except Exception:
                pass
            self._cls_arrow.config(text="▾ 班级")

    def _apply_panel_selection(self):
        """面板勾选即时生效：写回 _cls_checked 并刷新行上文字。
        全部勾 = 全选；取消某个班 = 「全部」自动去勾（WPS 筛选习惯）。"""
        if getattr(self, "_cls_all_var", None) and self._cls_all_var.get():
            self._cls_checked = set()
        else:
            self._cls_checked = {c for c, v in
                                 self._cls_panel_vars.items() if v.get()}
        self._update_cls_label()

    def _checked_classes(self):
        """勾选的班级列表；空列表=全部。"""
        return sorted(self._cls_checked) if self._cls_checked else []

    def _refresh_subject_list(self):
        """科目下拉候选（v1.20.0）：取数来源 = 学科数据存盘目录
        （subjects/<学科>/settings.json 存在的目录名，含历史学科）+ 软件预设，
        按学科名排序，当前学科排最前。只影响下拉列表，不切换学科数据。"""
        try:
            saved = set(self.subjects.names())
        except Exception:
            saved = set()
        names = sorted(saved | set(SUBJECT_PRESETS))
        cur = self.subject_name or ""
        if cur in names:
            names.remove(cur)
            names.insert(0, cur)
        self.exam_subj["values"] = names

    def calculate_scores(self):
        """阅卷精灵式：扫描时不算分，点此按钮才按当前标答与设置计算成绩。"""
        if not self.omr_results:
            messagebox.showwarning(
                "提示", "还没有识别结果，请先在「试卷录入」页扫描或识别图片")
            return
        self._process_results(self.omr_results)
        if not self.students:
            return
        self._refresh_class_tree()
        classes = sorted({str(st.get("班级", "")) for st in self.students
                          if st.get("班级")})
        msg = f"成绩计算完成：计入 {self._n_counted()} 名学生"
        n_bad = len(self.students) - self._n_counted()
        if n_bad:
            msg += f"；另有 {n_bad} 张问题卡未计入（考号未涂/不在名单/重复）" \
                   "——在结果表修复后重新点「计算成绩」即计入"
        if classes:
            shown = "、".join(classes[:8]) + ("…" if len(classes) > 8 else "")
            msg += f"，{len(classes)} 个班（{shown}）"
        # v1.27.1：本批用过智能阅、失分分析开关还没开时，指一次路
        # （功能 v1.22.0 就有，藏在打印的「页面设置」里，用户没发现过）
        if (self._llm_used()
                and not self.cfg.get("print", {}).get("llm_advice")):
            msg += ("\n\n本批使用了智能阅卷：如需在成绩单上打印"
                    "「分析本班主要失分点及建议」，\n打印时在「页面设置」"
                    "里勾选对应选项即可，每班成绩单底部自动附上")
        messagebox.showinfo("计算完成", msg + "。\n可到「单科成绩」页勾选"
                            "班级后「打印预览」/「打印成绩单」。")
        self._log(msg)

    def _counted_students(self):
        """计入成绩的学生（v1.30.1）：不含问题卡（考号未涂/不在名单/
        重复）。统计/打印/Excel/名次口径统一走这里。"""
        return [st for st in self.students if not st.get("问题卡")]

    def _n_counted(self):
        return len(self._counted_students())

    def _report_students(self):
        """按班级树勾选过滤成绩单学生；未勾选具体班 = 全部。
        v1.30.1：问题卡一律不计入（先修复再重算）。"""
        counted = self._counted_students()
        checked = self._checked_classes()
        if not checked:
            return list(counted)
        return [st for st in counted
                if str(st.get("班级", "")) in checked]

    def _full_score(self):
        """本次考试满分（客观满分 + 主观满分）；算不出返回 None。

        v1.30.12：口径与判分**完全同源**。客观满分走
        grading.objective_full_score()（标答题集 × 每题分值：分段配置 >
        模板 objective_points > objective_per_question 兜底），主观满分走
        grading.subjective_full_score()（模板 subjective_max + 界面覆盖）。
        旧口径只累加 sum(score_map.values())，未分段题按兜底分的部分被整段
        漏算——分段表为空时客观满分算成 0，成绩单满分/优秀率/及格率全线失真
        （实测 PDF 满分比真实低 35~45 分）。"""
        try:
            score_map, _, _ = self._current_objective()
        except ValueError:
            return None
        try:
            sub_map = self._current_sub_max_map()
        except ValueError:
            sub_map = {}
        total = grading.objective_full_score(self.answer_key, self.template,
                                            score_map)
        total += grading.subjective_full_score(self.template, sub_map)
        return total or None

    def _ensure_report_stats(self):
        """打印统计（v1.16.0）：计算成绩时算好随学科存盘；旧档/未算时用
        已存盘的 students 现算补齐并落盘（打印不从内存现场状态取数）。
        v1.27.7：旧格式统计（无 sub_cols 键）视为过期——重算一次出主观
        拆列版式，老师不必记得先去点「计算成绩」。
        v1.27.12：再抬一版 layout 标记（单题主观不斜杠/缩列宽）——旧存盘
        统计自动重算，不要求老师手动刷新。
        v1.30.12：layout 抬到 3——分数段算法统一（Excel/PDF 同一份）、不批
        主观时 sub_cols 一律为空、满分口径改由判分同源推导，旧存盘统计
        自动重算一次。
        v1.32.0：layout 抬到 4——逐题正答率的分母改为「本题作答人数」，
        旧存盘统计自动重算一次。"""
        if not self.students:
            return None
        if getattr(self, "report_stats", None) and \
                self.report_stats.get("all", {}).get("sub_cols") is not None \
                and self.report_stats.get("layout") == 4:
            return self.report_stats
        # v1.30.1：统计口径=计入成绩的学生（不含问题卡）
        self.report_stats = grading.compute_report_stats(
            self._counted_students(), self.answer_key,
            grade_subjective=self._grade_subjective(),
            full_score=self._full_score(), roster=self.roster,
            sub_cols=self._graded_sub_cols(),
            q_opts=self._q_declared_opts())
        self._save_subject_state()
        return self.report_stats

    def _report_blocks(self, stats):
        """按勾选班级 → [(班名, block)]，按班级号排序、每班一份不混班。
        v1.18.0：勾「全部」或一个班都不勾 = 本次成绩记录里实际出现的**每个班**
        各打一份（不再生成全年级混合大表——"全部"选择的其实是全部班级）；
        每份内的对比表仍带「全部」行反映年级整体（report_pdf 处理）。"""
        checked = self._checked_classes()
        per = stats.get("per_class", {})
        if not checked:
            checked = sorted(per.keys())
        out = []
        for cls in checked:
            if cls in per:
                out.append((cls, per[cls]))
            else:                       # 勾了但该班无统计（无有效成绩）→ 空块
                out.append((cls, {"rows": [], "compare": [], "qstats": [],
                                  "bins": [], "absent": []}))
        return out

    def _print_settings(self):
        """打印页面设置（cfg 持久化，记忆上次选择）。"""
        p = self.cfg.setdefault("print", {})
        p.setdefault("paper", "A4")
        p.setdefault("orientation", "portrait")
        p.setdefault("margin_r", 0.3)
        # v1.21.0：左边距默认调大到 1cm。旧版把默认 0.3 写进了配置——
        # 一次性迁移为 1.0（用户手动改过的其他值不受影响；主诉就是 0.3 太贴边）
        if p.get("margin_l") in (None, 0.3):
            p["margin_l"] = 1.0
        for k in ("margin_t", "margin_b"):
            p.setdefault(k, 0.2)
        p.setdefault("printer", "")
        p.setdefault("qstat_gray", 60)     # 正答率低于(%)标灰底；0=不标
        p.setdefault("llm_advice", False)  # 智能阅后成绩单底部失分分析（默认关）
        return p

    def gen_excel(self, notify=True):
        sts = self._report_students()
        if not self.students:
            messagebox.showwarning("提示", "还没有识别结果（先点「计算成绩」）")
            return None
        if not sts:
            messagebox.showwarning(
                "提示", "勾选的班级里没有学生，请检查班级勾选")
            return None
        checked = self._checked_classes()
        exam_info = {"班级": (checked[0] if len(checked) == 1 else "全部"),
                     "科目": self.exam_subj.get(),
                     "项目": self.exam_proj.get()}
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        out = os.path.join(self.cfg["paths"]["output_dir"], f"成绩单_{ts}.xlsx")
        try:
            essay_comments = {st["考号"]: st.get("主观评语", {})
                              for st in sts}
            path, stats = report.generate_excel(
                sts, self.template, self.answer_key, out,
                exam_info=exam_info, stats_cfg=self.cfg.get("stats"),
                # v1.30.12：把判分同源算出的真实满分传给 Excel——此前不传，
                # report.py 只能回落模板静态满分，导致同一批成绩 Excel 满分
                # 95、PDF 满分 135（模板静态值没跟上实际分值配置）
                full_score=self._full_score(),
                grade_subjective=self._grade_subjective(),
                sub_cols=self._graded_sub_cols(),
                q_opts=self._q_declared_opts(),
                essay_comments=essay_comments,
                show_comments=bool(self.cfg.get("report", {}).get("show_comments", False)))
            scope = exam_info["班级"]
            self._log(f"成绩单已生成：{path}（{scope}，{len(sts)} 人）")
            if notify:
                messagebox.showinfo("完成", f"成绩单已生成：\n{path}")
            return path
        except Exception as e:
            messagebox.showerror("生成失败", str(e))
            return None

    def preview_report(self):
        """打印预览（v1.21.1）：**不弹任何对话框**——直接用已保存的打印设置
        生成 PDF，随即隐藏成绩核对表、显示整页全景内嵌预览。要改打印参数走
        「打印成绩单」按钮的页面设置（保存后下次预览自动用新值）。"""
        if not self._ensure_report_stats():
            messagebox.showwarning(
                "提示", "还没有成绩。请先在「试卷录入」页扫描，再点「计算成绩」")
            return
        self._render_preview_table()
        try:
            pdf = self._gen_report_pdf(self._print_settings())
            self._show_embedded_preview(pdf)
            self._log("打印预览（软件内整页显示，用已保存的打印设置；"
                      "改纸张/边距请点「打印成绩单」里的页面设置）")
        except Exception as e:
            messagebox.showerror("预览失败", str(e))

    # ---- 软件内嵌打印预览（v1.21.0：不弹外部阅读器）----
    def _show_embedded_preview(self, pdf_path):
        """把成绩单 PDF 渲染成图片显示在软件窗口下半部分：
        隐藏成绩核对表腾出空间；底部「上一页/下一页/关闭预览」翻页；
        关闭后恢复成绩核对表。pypdfium2 渲染 + PIL + Tk（Win7 可跑）。"""
        import pypdfium2 as pdfium
        from PIL import ImageTk
        # v1.27.12：预览面板单例——再点「打印预览」直接换掉旧面板再开新的
        # （此前旧面板残留在上方、关闭按钮只够得着最新一个，出上下两截）
        _old = getattr(self, "_preview_panel", None)
        if _old is not None:
            try:
                self._pdf_doc.close()
            except Exception:
                pass
            _old.destroy()
            self._preview_panel = None
        self._pdf_doc = pdfium.PdfDocument(pdf_path)
        self._pdf_page = 0

        # 隐藏成绩核对表（腾出下半部分）
        self.preview_tree.pack_forget()
        self.preview_scroll.pack_forget()
        self.preview_stats.pack_forget()

        prev_frm = self._prev_frm
        panel = tk.Frame(prev_frm, bg=theme.BG)
        # 锚点用班级行（始终在场）；核对表控件刚被 pack_forget，不能作 before
        panel.pack(after=self._cls_arrow.master, side="top", fill="both",
                   expand=True)
        self._preview_panel = panel

        nav = tk.Frame(panel, bg=theme.BG_SUBTLE)
        nav.pack(side="top", fill="x")
        big = ("Microsoft YaHei", 12)
        tk.Button(nav, text="◀ 上一页", font=big, command=self._pdf_prev_page,
                  bg=theme.BG, fg=theme.FG, activebackground=theme.ACCENT_BG,
                  relief="solid", bd=1).pack(side="left", padx=6, pady=4)
        tk.Button(nav, text="下一页 ▶", font=big, command=self._pdf_next_page,
                  bg=theme.BG, fg=theme.FG, activebackground=theme.ACCENT_BG,
                  relief="solid", bd=1).pack(side="left", padx=6)
        self._pdf_page_label = tk.Label(nav, text="", font=big,
                                        bg=theme.BG_SUBTLE, fg=theme.FG)
        self._pdf_page_label.pack(side="left", padx=16)
        # 缩放控制（v1.22.0）：适应整页=默认全景；100/150/200% 放大后可滚动看细节
        ttk.Label(nav, text="缩放：", background=theme.BG_SUBTLE,
                  foreground=theme.FG, font=big).pack(side="left", padx=(16, 0))
        self._pdf_zoom_var = tk.StringVar(value="100%")   # v1.22.1 默认 100%
        zoom_cb = ttk.Combobox(nav, textvariable=self._pdf_zoom_var, width=8,
                               state="readonly", font=("Microsoft YaHei", 11),
                               values=["适应整页", "100%", "150%", "200%"])
        zoom_cb.pack(side="left", padx=4)
        zoom_cb.bind("<<ComboboxSelected>>", self._on_pdf_zoom)
        tk.Button(nav, text="关闭预览", font=big,
                  command=self._close_embedded_preview, bg=theme.DANGER,
                  fg="#FFFFFF", activebackground=theme.DANGER,
                  relief="flat").pack(side="right", padx=6)

        self._pdf_canvas = tk.Canvas(panel, bg=theme.VIEWER_BG,
                                     highlightthickness=0)
        self._pdf_canvas.pack(side="top", fill="both", expand=True)
        vsb = ttk.Scrollbar(panel, orient="vertical",
                            command=self._pdf_canvas.yview)
        vsb.pack(side="right", fill="y")
        self._pdf_canvas.configure(yscrollcommand=vsb.set)
        hsb = ttk.Scrollbar(panel, orient="horizontal",
                            command=self._pdf_canvas.xview)
        hsb.pack(side="bottom", fill="x")
        self._pdf_canvas.configure(xscrollcommand=hsb.set)
        self._pdf_canvas.bind("<MouseWheel>", lambda e: self._pdf_canvas.yview_scroll(
            -1 if e.delta > 0 else 1, "units"))
        self._pdf_canvas.bind("<Shift-MouseWheel>", lambda e: self._pdf_canvas.xview_scroll(
            -1 if e.delta > 0 else 1, "units"))
        self._pdf_img_ref = None           # 防 GC
        self._pdf_render_w = 0
        self._pdf_zoom = 1.0               # v1.22.1 默认 100%；None=适应整页
        self._pdf_zoom_dirty = False
        self._pdf_canvas.bind("<Configure>", self._render_pdf_page)
        self._render_pdf_page()

    def _on_pdf_zoom(self, _evt=None):
        v = self._pdf_zoom_var.get()
        self._pdf_zoom = {"100%": 1.0, "150%": 1.5, "200%": 2.0}.get(v)
        self._pdf_zoom_dirty = True
        self._pdf_canvas.yview_moveto(0)
        self._pdf_canvas.xview_moveto(0)
        self._render_pdf_page(force=True)

    def _render_pdf_page(self, _evt=None, force=False):
        """渲染当前页：**整页全景**——宽、高同时不超预览区（取较小缩放比，
        等比），一屏看全一页不用滚动（v1.21.1；此前按宽度缩放，A4 竖版一屏
        只见 1/3 页）。窗口尺寸变化自动重渲染（防抖保留）。"""
        try:
            from PIL import ImageTk
            page = self._pdf_doc[self._pdf_page]
            cw = max(300, self._pdf_canvas.winfo_width() or 300)
            ch = max(200, self._pdf_canvas.winfo_height() or 400)
            if not force and abs(cw - self._pdf_render_w) < 8                     and abs(ch - getattr(self, "_pdf_render_h", 0)) < 8                     and self._pdf_img_ref                     and not getattr(self, "_pdf_zoom_dirty", False):
                return                     # 尺寸没变不重渲染（防抖）
            self._pdf_render_w = cw
            self._pdf_render_h = ch
            self._pdf_zoom_dirty = False
            pw_pt, ph_pt = page.get_size()
            zoom = getattr(self, "_pdf_zoom", None)   # None=适应整页
            if zoom:
                # 百分比按屏幕 DPI 基准（100% ≈ 纸张实际大小），放大后可滚动
                scale = zoom * (96.0 / 72.0)
            else:
                scale = min((cw - 12) / pw_pt, (ch - 12) / ph_pt)
            pil = page.render(scale=scale).to_pil()
            self._pdf_photo = ImageTk.PhotoImage(pil.convert("RGB"))
            self._pdf_img_ref = self._pdf_photo   # 保持引用防 GC
            c = self._pdf_canvas
            c.delete("all")
            c.create_image(4, 4, anchor="nw", image=self._pdf_photo)
            c.configure(scrollregion=(0, 0, pil.width + 8, pil.height + 8))
            n = len(self._pdf_doc)
            self._pdf_page_label.config(
                text=f"第 {self._pdf_page + 1} / {n} 页")
        except Exception as e:
            self._log(f"预览渲染失败：{e}")

    def _pdf_prev_page(self):
        if self._pdf_page > 0:
            self._pdf_page -= 1
            self._pdf_canvas.yview_moveto(0)
            self._render_pdf_page(force=True)

    def _pdf_next_page(self):
        if self._pdf_page < len(self._pdf_doc) - 1:
            self._pdf_page += 1
            self._pdf_canvas.yview_moveto(0)
            self._render_pdf_page(force=True)

    def _close_embedded_preview(self):
        """关闭内嵌预览：销毁面板、恢复成绩核对表。"""
        try:
            self._pdf_doc.close()
        except Exception:
            pass
        if getattr(self, "_preview_panel", None) is not None:
            self._preview_panel.destroy()
            self._preview_panel = None
        # 恢复成绩核对表（原 pack 参数）
        self.preview_tree.pack(side="left", fill="both", expand=True)
        self.preview_scroll.pack(side="right", fill="y")
        self.preview_stats.pack(side="bottom", anchor="w", padx=4, pady=2)

    def _render_preview_table(self):
        """软件内成绩核对表（快速核对用；打印版式以 PDF 预览为准）。"""
        sts = self._report_students()
        self.preview_tree.delete(*self.preview_tree.get_children())
        if not sts:
            return
        ranks = report.rank_students(sts)
        grade_sub = self._grade_subjective()
        for st, rk in zip(sts, ranks):
            self.preview_tree.insert("", "end", values=(
                st["考号"], st["姓名"], st["班级"], st["客观分"],
                st["主观分"] if grade_sub else "—", st["总分"], rk))
        totals = [float(st["总分"]) for st in sts]
        n = len(totals)
        checked = self._checked_classes()
        cls = "、".join(checked) if checked else "全部"
        self.preview_stats.config(text=(
            f"共 {n} 人｜最高 {max(totals):g}｜最低 {min(totals):g}｜"
            f"均分 {sum(totals) / n:.1f}｜核对范围：{cls}"))

    def _llm_used(self):
        """本次成绩是否用过智能阅主观题（至少一名学生有智能阅评语）。"""
        return any(st.get("主观评语") for st in self.students)

    def _apply_loss_advice(self, blocks):
        """为每个班生成「典型失分与建议」并写进成绩块（v1.22.0 第 3 条）。
        开关已确认开启且本次用了智能阅才被调用；LLM 调用限时 60 秒、
        失败回退提示文案，不阻塞成绩单生成；结果只进本次 PDF 不写盘。"""
        from collections import defaultdict
        by_cls = defaultdict(list)
        for st in self.students:
            by_cls[str(st.get("班级", ""))].append(st)
        sub_max = dict((self.template or {}).get("score_scheme", {})
                       .get("subjective_max", {}))
        try:
            sub_max.update(self._current_sub_max_map())
        except ValueError:
            pass
        llm_cfg = dict(self.cfg.get("llm", {}))
        try:
            llm_cfg["timeout"] = min(60, max(15, int(llm_cfg.get("timeout", 60) or 60)))
        except (TypeError, ValueError):
            llm_cfg["timeout"] = 60
        llm = (LocalLLM(llm_cfg) if self.cfg.get("llm", {}).get("enabled")
               else None)
        for cls, blk in blocks:
            sts = self.students if cls == "__ALL__" else by_cls.get(cls, [])
            summary = build_loss_summary(sts, sub_max)
            if not summary:
                continue
            advice = try_loss_advice(llm, summary)
            blk["advice"] = advice
            self._log(f"{cls}失分分析：{len(advice)} 条（随成绩单打印，不存盘）")

    def _gen_report_pdf(self, settings):
        """按勾选班级生成成绩单 PDF（每班一份，不混班），返回路径。"""
        from . import report_pdf
        stats = self._ensure_report_stats()
        blocks = self._report_blocks(stats)
        # v1.22.0：失分分析开关开启时，仅当本次用了智能阅主观题才生成
        if settings.get("llm_advice"):
            if self._llm_used():
                self._apply_loss_advice(blocks)
            else:
                self._log("提示：本次未使用智能阅主观题，跳过成绩单失分分析")
        checked = self._checked_classes()
        tag = ("、".join(checked) if checked else "全部")
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        out = os.path.join(self.cfg["paths"]["output_dir"],
                           f"成绩单PDF_{tag}_{ts}.pdf")
        exam_info = {"班级": "", "科目": self.exam_subj.get(),
                     "项目": self.exam_proj.get()}
        report_pdf.build_report_pdf(blocks, stats.get("all", {}), exam_info,
                                    settings, out)
        return out

    def _persist_print_settings(self, settings):
        """打印设置落盘（记忆上次选择：纸张/方向/边距/打印机）。"""
        p = self.cfg.setdefault("print", {})
        for k in ("paper", "orientation", "margin_l", "margin_r",
                  "margin_t", "margin_b", "printer", "qstat_gray",
                  "llm_advice"):
            if k in settings:
                p[k] = settings[k]
        try:
            save_config(self.cfg)
        except Exception:
            pass

    def print_report(self):
        """打印成绩单：先弹「页面设置」（打印机/纸张/方向/边距，记忆选择），
        「确定」按设置生成 PDF 送打印机；「预览」先看后打。"""
        if not self._ensure_report_stats():
            messagebox.showwarning(
                "提示", "还没有成绩。请先在「试卷录入」页扫描，再点「计算成绩」")
            return
        self._render_preview_table()
        dlg = _PageSetupDialog(self.root, self._print_settings(), mode="print",
                               llm_used=self._llm_used())
        self.root.wait_window(dlg)
        settings = dlg.result
        if not settings:
            return
        self._persist_print_settings(settings)
        try:
            from . import report_pdf
            pdf = self._gen_report_pdf(settings)
            msg = report_pdf.print_pdf(pdf, settings.get("printer") or None)
            self._log(f"打印：{msg}（{pdf}）")     # v1.21.0：只打印不预览
        except Exception as e:
            messagebox.showerror("打印失败", str(e))

    def print_wrong_list(self):
        """打印错题名单（v1.30.2）：每道选择题按错误选项分组列出选错的学生。
        口径与成绩单一致（问题卡不计入、班级勾选过滤、缺考不算）；
        只打有答错的题，未涂空白的学生归「未涂」组列出。"""
        if not self.students:
            messagebox.showwarning(
                "提示", "还没有成绩。请先在「试卷录入」页扫描，再点「计算成绩」")
            return
        if not self.answer_key:
            messagebox.showwarning("提示", "还没有标准答案，请先在「标准答案」"
                                           "页录入客观题答案")
            return
        dlg = _PageSetupDialog(self.root, self._print_settings(), mode="print",
                               llm_used=False)
        self.root.wait_window(dlg)
        settings = dlg.result
        if not settings:
            return
        self._persist_print_settings(settings)
        try:
            from . import report_pdf
            checked = self._checked_classes()
            counted = self._counted_students()
            blocks = []
            for cls in (checked or sorted({str(st.get("班级", ""))
                                           for st in counted})):
                sts = [st for st in counted
                       if str(st.get("班级", "")) == cls]
                blocks.append((cls, grading.wrong_answer_groups(
                    sts, self.answer_key)))
            tag = ("、".join(checked) if checked else "全部")
            ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            out = os.path.join(self.cfg["paths"]["output_dir"],
                               f"错选名单_{tag}_{ts}.pdf")
            exam_info = {"科目": self.exam_subj.get(),
                         "项目": self.exam_proj.get()}
            report_pdf.build_wrong_pdf(blocks, exam_info, settings, out)
            msg = report_pdf.print_pdf(out, settings.get("printer") or None)
            self._log(f"打印错题名单：{msg}（{out}）")
        except Exception as e:
            messagebox.showerror("打印失败", str(e))

    # ================= 页签4：设置 =================
    def _build_settings_tab(self):
        f = self.tab_settings
        ver = ttk.LabelFrame(f, text="版本")
        ver.pack(fill="x", padx=8, pady=6)
        ttk.Label(ver, text="当前版本：").pack(side="left", padx=4)
        from . import __version__, BUILD_DATE
        ttk.Label(ver, text=f"{__version__}（{BUILD_DATE}）").pack(side="left")
        ttk.Label(ver, text="——窗口标题栏也会显示版本号，可据此分辨新旧版").pack(
            side="left", padx=8)
        ttk.Button(ver, text="查看更新说明", command=self.open_update_notes).pack(
            side="left", padx=12)
        ttk.Button(ver, text="使用说明书", command=self.open_manual).pack(
            side="left", padx=4)
        ttk.Button(ver, text="检查更新", command=self.check_update).pack(
            side="left", padx=4)
        # 更新状态/操作行：全程只在此页显示文字，不弹窗提醒（用户 2026-11-18 要求）。
        self.update_status = ttk.Label(ver, text="", foreground=theme.FG)
        self.update_status.pack(anchor="w", padx=6, pady=(4, 0))
        self.update_btn = ttk.Button(ver, text="立即更新", command=self.do_update)
        # 初始隐藏：只有检查出新版才显示，点了才下载替换（手动、不自动）

        llm = ttk.LabelFrame(f, text="智能阅主观题设置（网络大模型 · 免费/付费，本地 Ollama 也可）")
        llm.pack(fill="x", padx=8, pady=8)
        self.llm_enabled = tk.BooleanVar(value=self.cfg["llm"]["enabled"])
        ttk.Checkbutton(llm, text="启用大模型（网络/本地均可）",
                        variable=self.llm_enabled).grid(
            row=0, column=0, sticky="w", padx=8, pady=4)
        ttk.Label(llm, text="服务预设：").grid(row=1, column=0, sticky="w", padx=8)
        self.llm_preset = ttk.Combobox(
            llm, width=32, state="readonly",
            values=[name for name, _u, _m in LLM_SERVICE_PRESETS])
        self.llm_preset.grid(row=1, column=1, sticky="w", padx=8, pady=4)
        self.llm_preset.bind("<<ComboboxSelected>>", self._on_llm_preset)
        ttk.Label(llm, text="服务地址：").grid(row=2, column=0, sticky="w", padx=8)
        self.llm_url = ttk.Entry(llm, width=44)
        self.llm_url.insert(0, self.cfg["llm"]["base_url"])
        self.llm_url.grid(row=2, column=1, padx=8, pady=4)
        ttk.Label(llm, text="模型名:").grid(row=3, column=0, sticky="w", padx=8)
        mfrm = ttk.Frame(llm)
        mfrm.grid(row=3, column=1, sticky="w", padx=8, pady=4)
        # 模型名可编辑下拉（v1.27.10）：初始清单按当前服务地址对到预设给出
        self.llm_model = ttk.Combobox(mfrm, width=30)
        # v1.30.5：模型名一变（下拉选/手输）提示文案立刻按当前值刷新，
        # 不再停留上一次预设的「建议：xx」旧字符串
        self.llm_model.bind("<<ComboboxSelected>>",
                            lambda _e: self._refresh_llm_model_hint())
        self.llm_model.bind("<KeyRelease>",
                            lambda _e: self._refresh_llm_model_hint())
        _cur_url = (self.cfg["llm"].get("base_url") or "").strip().rstrip("/")
        for _nm, _u, _mm in LLM_SERVICE_PRESETS:
            if _u and _u.rstrip("/") == _cur_url:
                self.llm_model["values"] = LLM_SERVICE_MODELS.get(_nm, [])
                break
        self.llm_model.insert(0, self.cfg["llm"]["model"])
        self.llm_model.pack(side="left")
        self.llm_model_hint = ttk.Label(mfrm, text="（选服务预设后给出建议模型）",
                                        foreground=theme.FG_2)
        self.llm_model_hint.pack(side="left", padx=8)
        ttk.Button(mfrm, text="拉取模型列表", width=12,
                   command=self._fetch_llm_models).pack(side="left", padx=4)
        ttk.Label(llm, text="API 密钥:").grid(row=4, column=0, sticky="w", padx=8)
        self.llm_key = ttk.Entry(llm, width=44, show="*")
        self.llm_key.insert(0, resolve_api_key(self.cfg["llm"].get("api_key")))
        self.llm_key.grid(row=4, column=1, padx=8, pady=4)
        self.llm_key_hint = ttk.Label(
            llm, text="（保存后加密存盘；本地接口留空或 EMPTY）",
            foreground=theme.FG_2)
        self.llm_key_hint.grid(row=4, column=2, sticky="w", padx=4)
        ttk.Label(llm, text="超时（秒）：").grid(row=5, column=0, sticky="w", padx=8)
        self.llm_timeout = ttk.Entry(llm, width=8)
        self.llm_timeout.insert(0, str(self.cfg["llm"].get("timeout", 120)))
        self.llm_timeout.grid(row=5, column=1, sticky="w", padx=8, pady=4)
        # 并发数（v1.27.0）：同时批改几张卡，1-4。提速主杠杆——免费接口
        # 单题生成要几十秒，3 路并发约 3 倍提速；429 由退避+备用接口兜底。
        # 改完保存、重启软件生效（线程池启动时读取）。
        ttk.Label(llm, text="并发数：").grid(row=5, column=2, sticky="e", padx=8)
        wfrm = ttk.Frame(llm)
        wfrm.grid(row=5, column=3, sticky="w", padx=4, pady=4)
        self.llm_workers = ttk.Entry(wfrm, width=4)
        self.llm_workers.insert(0, str(self.cfg["llm"].get("workers", 3)))
        self.llm_workers.pack(side="left")
        ttk.Label(wfrm, text="（1-4，改后重启生效）",
                  foreground=theme.FG_2).pack(side="left", padx=6)
        # 备用接口（v1.25.12）：预设下拉选择，免手填
        ttk.Label(llm, text="备用接口预设:").grid(row=6, column=0, sticky="w", padx=8)
        bsel = ttk.Frame(llm)
        bsel.grid(row=6, column=1, columnspan=2, sticky="w", padx=8, pady=4)
        self.llm_bk_preset = ttk.Combobox(
            bsel, width=32, state="readonly",
            values=[name for name, _u, _m in LLM_SERVICE_PRESETS])
        self.llm_bk_preset.pack(side="left")
        self.llm_bk_preset.bind("<<ComboboxSelected>>", self._on_llm_bk_preset)
        self.llm_bk_enabled = tk.BooleanVar(
            value=bool(self.cfg["llm"].get("backup_enabled", False)))
        ttk.Checkbutton(bsel, text="启用备用", variable=self.llm_bk_enabled).pack(
            side="left", padx=8)
        ttk.Label(llm, text="备用地址/密钥:").grid(row=7, column=0, sticky="w", padx=8)
        bfrm = ttk.Frame(llm)
        bfrm.grid(row=7, column=1, columnspan=2, sticky="w", padx=8, pady=4)
        self.llm_bk_url = ttk.Entry(bfrm, width=32)
        self.llm_bk_url.insert(0, self.cfg["llm"].get("backup_base_url", ""))
        self.llm_bk_url.pack(side="left", padx=2)
        self.llm_bk_model = ttk.Entry(bfrm, width=24)
        self.llm_bk_model.insert(0, self.cfg["llm"].get("backup_model", ""))
        self.llm_bk_model.pack(side="left", padx=2)
        self.llm_bk_key = ttk.Entry(bfrm, width=22, show="*")
        self.llm_bk_key.insert(0, resolve_api_key(
            self.cfg["llm"].get("backup_api_key")))
        self.llm_bk_key.pack(side="left", padx=2)
        btns = ttk.Frame(llm)
        btns.grid(row=8, column=0, columnspan=3, sticky="w", padx=8, pady=4)
        self.llm_show_key = tk.BooleanVar(value=False)
        ttk.Checkbutton(btns, text="显示密钥",
                        variable=self.llm_show_key,
                        command=self._toggle_key_visibility).pack(side="left", padx=4)
        ttk.Button(btns, text="测试连接", command=self.test_llm).pack(side="left", padx=4)
        ttk.Button(btns, text="测试预处理", command=self.test_image_prep).pack(side="left", padx=4)
        ttk.Button(btns, text="从「物理自动阅卷」导入密钥",
                   command=self.import_tiangua_key).pack(side="left", padx=4)
        ttk.Button(btns, text="保存设置", command=self.save_llm_cfg).pack(side="left", padx=4)
        self.llm_status = ttk.Label(llm, text="")
        self.llm_status.grid(row=9, column=0, columnspan=3, sticky="w", padx=8, pady=4)

        dev = ttk.LabelFrame(f, text="扫描仪")
        dev.pack(fill="x", padx=8, pady=8)
        ttk.Button(dev, text="重新检测扫描仪（刷新下拉列表）", command=self.test_scanner).pack(
            anchor="w", padx=8, pady=4)
        self.settings_dev_status = ttk.Label(
            dev, text="在「扫描与识别」页的下拉框选择扫描仪；\n列表为空说明当前没检测到设备（请确认已连接并安装驱动）。")
        self.settings_dev_status.pack(anchor="w", padx=8, pady=4)

    # ================= 页签：学情画像（v1.23.0） =================
    def _build_portrait_tab(self):
        """主界面新标签：点开是入口页，大按钮弹独立 Toplevel 画像窗口。"""
        f = self.tab_portrait
        wrap = ttk.Frame(f)
        wrap.place(relx=0.5, rely=0.45, anchor="center")
        ttk.Label(wrap, text="学情画像", font=("Microsoft YaHei", 20, "bold")).pack()
        ttk.Label(wrap, justify="center", foreground=theme.FG,
                  font=("Microsoft YaHei", 11),
                  text=("按维度看学生 / 班级 / 年级的学情：雷达图（近期 vs 历史）+ 柱状图\n"
                        "数据来自「智能阅主观题」改题时 AI 顺手打的维度分，自动累积\n"
                        "可打印 PDF（发家长）、导出 Excel；画像数据库自动备份")).pack(pady=10)
        ttk.Button(wrap, text="打开学情画像窗口", command=self.open_portrait).pack(
            pady=8, ipadx=20, ipady=8)
        self.portrait_ready_var = tk.StringVar(
            value="画像数据库准备中…（首次自动建库：维度清单 + 知识点分类 + 名单同步）")
        ttk.Label(f, textvariable=self.portrait_ready_var,
                  foreground=theme.FG_3).place(relx=0.5, rely=0.9, anchor="center")

    def open_portrait(self):
        """弹出独立画像窗口；建库未完成时等就绪后自动打开（v1.24.1：全程
        不阻塞主线程——旧版在主线程 join 建库线程，而该线程建库完会常驻
        备份巡检永不退出，join 必等满超时，界面卡死 2 分钟）。"""
        if (self._portrait_win is not None
                and self._portrait_win.winfo_exists()):
            self._portrait_win.deiconify()
            self._portrait_win.lift()
            self._portrait_win.focus_force()
            return
        if not self._portrait_ready.is_set():
            self.portrait_ready_var.set(
                "画像数据库准备中…就绪后窗口自动打开（通常只需几秒）")
            self.root.after(400, self._open_portrait_when_ready)
            return
        self._portrait_win = PortraitWindow(self.root, self)

    def _open_portrait_when_ready(self):
        if (self._portrait_win is not None
                and self._portrait_win.winfo_exists()):
            return                      # 窗口已开（重复点击只留一条轮询链）
        if not self._portrait_ready.is_set():
            self.root.after(400, self._open_portrait_when_ready)
            return
        self.portrait_ready_var.set(
            "画像数据库就绪。数据来自智能阅主观题时的 AI 维度打分，自动累积。")
        self._portrait_win = PortraitWindow(self.root, self)

    def _init_portrait_db(self):
        """后台线程：建库（建表+初始维度+知识点导入+名单同步）→ 自动备份巡检。
        任何失败只记日志，绝不影响阅卷主流程。"""
        from .logutil import log, log_exc
        from . import portrait_db
        try:
            roster = self.roster.rows if self.roster else None
            n_dim, n_kp, n_stu = portrait_db.init_db(roster=roster)
            msg = (f"学情画像数据库就绪：{n_dim} 个维度 / "
                   f"{n_kp} 个知识点 / {n_stu} 名学生已同步")
            log(msg)
            self.root.after(0, lambda: self.portrait_ready_var.set(msg))
        except Exception as e:
            log_exc("学情画像建库失败", e)
            try:
                self.root.after(0, lambda: self.portrait_ready_var.set(
                    "画像数据库初始化失败（详见日志），阅卷功能不受影响"))
            except Exception:
                pass
        finally:
            self._portrait_ready.set()   # 成败都放行：窗口打开后查询自带兜底
        try:
            portrait_db.backup_loop(self._portrait_stop)
        except Exception as e:
            log_exc("学情画像备份线程异常退出", e)

    def _sync_portrait_roster(self):
        """名单变化后同步进画像库（后台小线程，绝不用弹窗打扰）。"""
        from .logutil import log
        from . import portrait_db

        def work():
            try:
                if self.roster and portrait_db.is_ready():
                    n = portrait_db.sync_roster(self.roster.rows)
                    log(f"学情画像：名单已同步（共 {n} 名学生）")
            except Exception as e:
                log(f"学情画像名单同步失败：{e}")
        threading.Thread(target=work, daemon=True).start()

    def _dimension_pass(self, llm, cards, results):
        """学情画像维度打分落库（v1.23.0 接线；v1.24.0 起委托给模块级
        dimension_pass：有挂靠知识点的题目逐题打分挂知识点，否则整卷一次）。"""
        regions = (self.template or {}).get("essay_regions") or {}
        return dimension_pass(llm, cards, results,
                              self.subject_name or "未分科", regions,
                              roster=self.roster)

    def check_update(self):
        """手动检查更新（2026-11-18）：点一次才查，结果只写在本页标签，
        绝不弹窗提醒。有新版才显示「立即更新」按钮，点了才真正下载替换。"""
        def work():
            try:
                from . import updater
                info = updater.check_update()
            except Exception as e:
                info = {"ok": False, "error": str(e)}
            self.root.after(0, lambda: self._on_update_checked(info))

        self.update_status.config(text="正在检查更新…", foreground=theme.FG)
        self.update_btn.pack_forget()
        threading.Thread(target=work, daemon=True).start()

    def _on_update_checked(self, info):
        """把检查结果写进设置页标签（不弹窗）。"""
        if info.get("ok"):
            if info.get("newer"):
                cur, latest = info.get("current", ""), info.get("latest", "")
                notes = (info.get("notes") or "").strip().replace("\n", " ")[:120]
                text = f"发现新版本 {latest}（当前 {cur}）"
                if notes:
                    text += f"：{notes}"
                text += "。点「立即更新」下载安装（会退出并自动重启，名单/成绩不受影响）。"
                self.update_status.config(text=text, foreground=theme.WARN)
                self._pending_update_zip = info.get("zip") or ""
                self.update_btn.pack(anchor="w", padx=6, pady=(2, 0))
            else:
                self.update_status.config(
                    text=f"已是最新版本（{info.get('current', '')}）。",
                    foreground=theme.OK)
        else:
            self.update_status.config(text=info.get("error", "检查更新失败"),
                                      foreground=theme.DANGER)

    def do_update(self):
        """手动点「立即更新」后才下载并准备替换，完成后弹一个确认框（这是
        用户主动点出来的，不是提醒），确定则退出并自动重启完成替换。"""
        zip_url = getattr(self, "_pending_update_zip", "")
        if not zip_url:
            messagebox.showwarning("更新", "请先点「检查更新」。")
            return

        def work():
            try:
                from . import updater
                r = updater.download_and_prepare(zip_url=zip_url)
            except Exception as e:
                r = {"ok": False, "error": str(e)}
            self.root.after(0, lambda: self._on_update_ready(r))

        self.update_status.config(text="正在下载更新并准备…", foreground=theme.FG)
        self.update_btn.pack_forget()
        threading.Thread(target=work, daemon=True).start()

    def _on_update_ready(self, r):
        if not r.get("ok"):
            self.update_status.config(text=r.get("error", "更新失败"),
                                      foreground=theme.DANGER)
            return
        bat = r.get("bat", "")
        if not bat:
            self.update_status.config(text="更新准备失败：缺少替换脚本",
                                      foreground=theme.DANGER)
            return
        self.update_status.config(text="更新已就绪，点确定后退出并自动重启完成安装…",
                                  foreground=theme.OK)
        if messagebox.askokcancel(
                "完成更新",
                "新版本已下载并准备就绪。\n\n点「确定」后软件会退出，自动替换并重新启动。\n"
                "你的名单、成绩、模板和配置全部保留。"):
            from . import updater
            updater.run_update_bat(bat)
            self.root.after(300, self.root.destroy)

    def open_manual(self):
        """用系统默认方式打开「使用说明.txt」（v1.28.0：单科成绩页底部
        说明框挪来的常驻内容——打印/版式/Excel 等操作说明都归这里）。"""
        import sys as _sys
        if getattr(_sys, "frozen", False):
            base = os.path.dirname(_sys.executable)
        else:
            base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        path = os.path.join(base, "使用说明.txt")
        if not os.path.exists(path):
            messagebox.showinfo("使用说明书",
                                "没找到「使用说明.txt」文件。\n"
                                "请确认软件文件夹里有这个文件（exe 旁边）。")
            return
        try:
            os.startfile(path)      # type: ignore[attr-defined]
        except Exception as e:
            messagebox.showerror("使用说明书", f"打开失败：{e}")

    def open_update_notes(self):
        """用系统默认方式打开「更新说明.txt」（大白话版本记录，记事本可看）。"""
        import sys as _sys
        if getattr(_sys, "frozen", False):
            base = os.path.dirname(_sys.executable)
        else:
            base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        path = os.path.join(base, "更新说明.txt")
        if not os.path.exists(path):
            messagebox.showinfo("更新说明",
                                "没找到「更新说明.txt」文件。\n"
                                "请确认软件文件夹里有这个文件（exe 旁边）。")
            return
        try:
            os.startfile(path)      # type: ignore[attr-defined]
        except Exception as e:
            messagebox.showerror("打开失败", str(e))

    def test_image_prep(self):
        """选一张图，跑图片预处理（裁黑框/空白+缩放），并排显示前后对比。
        用途：直观看到预处理对原图做了什么、省了多少 token。"""
        from PIL import Image, ImageTk
        from tkinter import Toplevel
        path = filedialog.askopenfilename(
            title="选择要预处理的图片（截图/扫描图）",
            filetypes=[("图片", "*.png *.jpg *.jpeg *.bmp"), ("所有文件", "*.*")],
        )
        if not path:
            return
        try:
            img0 = Image.open(path)
            ow, oh = img0.size
            ob = os.path.getsize(path)
        except Exception as e:
            messagebox.showerror("错误", f"无法读取原图：{e}")
            return
        self.llm_status.config(text="正在预处理…")
        self.root.update_idletasks()
        try:
            dst = LocalLLM._preprocess_image(path)
            is_temp = dst != path
            img1 = Image.open(dst)
            nw, nh = img1.size
            nb = os.path.getsize(dst)
        except Exception as e:
            messagebox.showerror("错误", f"预处理失败：{e}")
            self.llm_status.config(text="")
            return
        opx = ow * oh
        npx = nw * nh
        saved_pct = 100.0 * (opx - npx) / opx if opx else 0.0
        info = (f"原图: {ow}×{oh}（{ob / 1024:.1f} KB，{opx:,} 像素）\n"
                f"处理后: {nw}×{nh}（{nb / 1024:.1f} KB，{npx:,} 像素）\n"
                f"像素减少 {saved_pct:.1f}% → 视觉模型 token 同比节省")
        self.llm_status.config(text=info.replace("\n", "  |  "))
        self._log(f"预处理测试：{ow}×{oh} → {nw}×{nh}，省 {saved_pct:.1f}% 像素")

        win = Toplevel(self.root)
        win.title("预处理效果对比")

        def fit(img, target=400):
            w, h = img.size
            if max(w, h) > target:
                s = target / max(w, h)
                img = img.resize((max(1, round(w * s)), max(1, round(h * s))))
            return img

        a = fit(img0.convert("RGB"))
        b = fit(img1.convert("RGB"))
        pa = ImageTk.PhotoImage(a)
        pb = ImageTk.PhotoImage(b)
        row = ttk.Frame(win)
        row.pack(padx=8, pady=4)
        ttk.Label(row, text="原图").grid(row=0, column=0, padx=4)
        ttk.Label(row, text="处理后").grid(row=0, column=1, padx=4)
        la = ttk.Label(row, image=pa)
        la.grid(row=1, column=0, padx=4)
        la.image = pa
        lb = ttk.Label(row, image=pb)
        lb.grid(row=1, column=1, padx=4)
        lb.image = pb
        ttk.Label(win, text=info, justify="left").pack(padx=8, pady=6)

        def cleanup():
            if is_temp:
                try:
                    os.remove(dst)
                except OSError:
                    pass
            win.destroy()

        ttk.Button(win, text="关闭", command=cleanup).pack(pady=8)
        win.protocol("WM_DELETE_WINDOW", cleanup)

    def _on_llm_preset(self, _evt=None):
        """选服务预设 → 自动填服务地址；模型下拉带出该家建议清单，
        模型名为空时带入建议视觉模型。"""
        name = self.llm_preset.get()
        for nm, url, model in LLM_SERVICE_PRESETS:
            if nm == name:
                break
        else:
            return
        self.llm_model["values"] = LLM_SERVICE_MODELS.get(name, [])
        if url:
            self.llm_url.delete(0, "end")
            self.llm_url.insert(0, url)
        if model:
            if not self.llm_model.get().strip():
                self.llm_model.delete(0, "end")
                self.llm_model.insert(0, model)
        self._refresh_llm_model_hint(suggested=model)

    def _refresh_llm_model_hint(self, suggested=None):
        """按当前输入框模型名现生成提示文案（v1.30.5，不缓存旧字符串）。
        suggested：当前服务预设的建议模型（有则一并展示）。"""
        self.llm_model_hint.config(
            text=llm_model_hint_text(self.llm_model.get(), suggested
                                     if suggested is not None else
                                     self._llm_preset_suggested()))

    def _llm_preset_suggested(self):
        """当前选中服务预设的建议视觉模型（没有选预设返回空）。"""
        name = self.llm_preset.get()
        for nm, _url, model in LLM_SERVICE_PRESETS:
            if nm == name:
                return model
        return ""

    def _fetch_llm_models(self):
        """从服务端 /models 拉当前账号可调的模型清单填进下拉（v1.27.10）。
        智谱资源包按模型计费——下拉里看到的就是余额能烧的那批；到期换
        模型：填好地址/密钥点一下，选中即用，不用手抄模型名。"""
        url = self.llm_url.get().strip()
        if not url:
            self.llm_status.config(text="请先填服务地址再拉取模型列表")
            return
        llm = LocalLLM({"enabled": True, "base_url": url,
                        "api_key": self.llm_key.get()})
        ok, models = llm.list_models()
        if not ok:
            self.llm_status.config(text=f"拉取模型列表失败：{models}")
            self._log(f"拉取模型列表失败：{models}")
            return
        cur = self.llm_model.get().strip()
        if cur and cur not in models:
            models.insert(0, cur)       # 手填的非清单模型保留在最前
        self.llm_model["values"] = models
        info = f"已拉取 {len(models)} 个模型——点「模型名」下拉框选择"
        self.llm_status.config(text=info)
        self._log("大模型模型列表：" + "、".join(models[:15])
                  + ("…" if len(models) > 15 else ""))

    def _on_llm_bk_preset(self, _evt=None):
        """选备用接口预设 → 自动填地址/模型（v1.25.12，免手填）。"""
        name = self.llm_bk_preset.get()
        for nm, url, model in LLM_SERVICE_PRESETS:
            if nm == name:
                break
        else:
            return
        self.llm_bk_url.delete(0, "end")
        self.llm_bk_url.insert(0, url)
        self.llm_bk_model.delete(0, "end")
        self.llm_bk_model.insert(0, model)
        self.llm_bk_enabled.set(bool(url))

    def _toggle_key_visibility(self):
        show = "" if self.llm_show_key.get() else "*"
        self.llm_key.config(show=show)
        self.llm_bk_key.config(show=show)

    def test_llm(self):
        llm = LocalLLM({
            "enabled": True,
            "base_url": self.llm_url.get(),
            "model": self.llm_model.get(),
            "api_key": self.llm_key.get(),
        })
        ok, info = llm.check_connection()
        # 部分兼容服务不提供 /models 列表（返回 404/405）——只要服务器有响应
        # 就算连上，提示确认模型名即可，不算失败（v1.22.0）
        if not ok and ("HTTP 404" in info or "HTTP 405" in info):
            ok = True
            info = "连接成功，但该服务不返回模型列表，请确认模型名填写正确"
        self.llm_status.config(text=info)
        self._log(f"大模型连接测试：{info}")

    def save_llm_cfg(self):
        self.cfg["llm"]["enabled"] = bool(self.llm_enabled.get())
        self.cfg["llm"]["base_url"] = self.llm_url.get().strip()
        self.cfg["llm"]["model"] = self.llm_model.get().strip()
        # 密钥落盘加密（v1.25.7，DPAPI 绑定当前 Windows 用户）；已加密的原样存
        key = self.llm_key.get().strip()
        if key and not key.startswith(_ENC_PREFIX):
            try:
                key = dpapi_protect(key)
            except Exception:
                pass          # 加密失败退回明文，不影响使用
        self.cfg["llm"]["api_key"] = key
        # 备用接口（密钥同样 DPAPI 加密落盘）
        self.cfg["llm"]["backup_enabled"] = bool(self.llm_bk_enabled.get())
        self.cfg["llm"]["backup_base_url"] = self.llm_bk_url.get().strip()
        self.cfg["llm"]["backup_model"] = self.llm_bk_model.get().strip()
        bk = self.llm_bk_key.get().strip()
        if bk and not bk.startswith(_ENC_PREFIX):
            try:
                bk = dpapi_protect(bk)
            except Exception:
                pass
        self.cfg["llm"]["backup_api_key"] = bk
        try:
            self.cfg["llm"]["timeout"] = int(float(self.llm_timeout.get().strip()))
        except ValueError:
            pass
        try:
            self.cfg["llm"]["workers"] = max(
                1, min(4, int(float(self.llm_workers.get().strip()))))
        except ValueError:
            pass
        save_config(self.cfg)
        # v1.30.5：保存后立即按新配置刷新提示（进度标签 + 模型名提示）
        self._update_llm_progress()
        self._refresh_llm_model_hint()
        messagebox.showinfo("完成", "设置已保存到 config.json（密钥已加密存盘）")

    def import_tiangua_key(self):
        """从「物理自动阅卷」（甜瓜阅卷式项目）导入已配好的网络接口密钥。
        该项目的密钥用 DPAPI+其应用名熵加密，本机同用户可直接解出，再按本
        应用的熵重新加密落盘；接口按 base_url 对到本应用的预设。"""
        import glob
        cands = []
        for base in (os.path.dirname(cfgmod.PROJECT_ROOT),
                     os.path.dirname(os.path.dirname(os.path.dirname(
                         os.path.abspath(__file__)))),
                     os.path.dirname(os.path.dirname(os.path.dirname(
                         os.path.abspath(sys.executable)))),
                     os.path.dirname(cfgmod.__file__)):
            cands.append(os.path.join(base, "物理自动阅卷", "config.json"))
        src = next((c for c in cands if os.path.exists(c)), None)
        if not src:
            src = filedialog.askopenfilename(
                title="选择「物理自动阅卷」的 config.json",
                filetypes=[("config.json", "config.json"), ("所有文件", "*.*")])
            if not src:
                return
        try:
            with open(src, "r", encoding="utf-8") as f:
                scfg = json.load(f)
        except Exception as e:
            messagebox.showerror("导入失败", f"读取 {src} 失败：{e}")
            return
        from .llm_client import dpapi_unprotect as _un
        providers = scfg.get("providers") or {}
        got = []
        for pk, pv in providers.items():
            enc = (pv or {}).get("api_key_enc") or ""
            if not enc:
                continue
            try:
                plain = _un(enc, entropy="绿宝网阅")
            except Exception:
                continue          # 解不开（非本机/换用户）的跳过
            url = (pv.get("base_url") or "").strip()
            model = (pv.get("model") or "").strip()
            got.append((pk, url, model, plain))
        if not got:
            messagebox.showwarning(
                "导入失败", "「物理自动阅卷」的 config.json 里没有可解密的密钥"
                "（可能没配过网络接口，或在别的 Windows 用户下加密的）。")
            return
        # 默认取该项目当前选中的主接口；按 base_url 对到本应用预设并填表
        cur = scfg.get("provider")
        pick = next((g for g in got if g[0] == cur), got[0])
        _pk, url, model, plain = pick
        self.llm_key.delete(0, "end")
        self.llm_key.insert(0, plain)
        if url:
            self.llm_url.delete(0, "end")
            self.llm_url.insert(0, url)
        if model:
            self.llm_model.delete(0, "end")
            self.llm_model.insert(0, model)
        for name, u, _m in LLM_SERVICE_PRESETS:
            if u and u.rstrip("/") == url.rstrip("/"):
                self.llm_preset.set(name)
                break
        # 备用接口一并导入（该项目配了豆包备用）
        bk = scfg.get("provider_backup") or {}
        if (bk.get("enabled") and bk.get("base_url")
                and bk.get("api_key_enc")):
            try:
                bk_plain = _un(bk["api_key_enc"], entropy="绿宝网阅")
                self.llm_bk_enabled.set(True)
                self.llm_bk_url.delete(0, "end")
                self.llm_bk_url.insert(0, bk["base_url"])
                self.llm_bk_model.delete(0, "end")
                self.llm_bk_model.insert(0, bk.get("model") or "")
                self.llm_bk_key.delete(0, "end")
                self.llm_bk_key.insert(0, bk_plain)
            except Exception:
                pass                  # 备用密钥解不开就不管，主接口已够用
        self.llm_enabled.set(True)
        self.llm_status.config(
            text=f"已从「物理自动阅卷」导入密钥（主接口 {_pk}"
                 f"{'，含备用接口' if bk.get('enabled') else ''}）。"
                 f"点「测试连接」验证后记得「保存设置」。")
        self._log(f"已导入「物理自动阅卷」的网络接口密钥（主接口 {_pk}），"
                  f"请测试连接后保存")

    def test_scanner(self):
        self.settings_dev_status.config(text="正在检测扫描仪…")
        def work():
            try:
                devs, diag = Scanner().list_devices_diag()
                text = ("；".join(f"{k}:{n}" for k, n in devs) if devs
                        else f"未发现设备（{diag}）")
            except Exception as e:
                text = f"检测失败：{e}"
            def ui():
                self.settings_dev_status.config(text=text)
                self._refresh_devices()
                self._log(f"扫描仪检测：{text}")
            self.root.after(0, ui)
        threading.Thread(target=work, daemon=True).start()


# ======================= 学情画像（v1.23.0 一期骨架） =======================
# 图表全部 tkinter Canvas 手绘（铁律：不引入新绘图库，Win7 兼容）；
# 绘制函数只依赖 create_* 方法，不绑定真 Canvas（mock 测试可注入假画布）。

_RADAR_MAX = 5          # 维度分 1~5，雷达图满分 5


def radar_axis_points(cx, cy, r, n):
    """n 边雷达图各轴端点（从正上方起顺时针；tk Canvas y 向下也成立）。"""
    import math
    pts = []
    for i in range(n):
        ang = -math.pi / 2 + 2 * math.pi * i / n
        pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    return pts


def _short(name, limit=7):
    name = str(name)
    return name if len(name) <= limit else name[:limit] + "…"


def _score_color(v):
    """柱状图配色：≥3.5 绿（强）、2.5~3.4 橙（中）、<2.5 红（弱）。"""
    if v is None:
        return "#9e9e9e"
    return "#4caf50" if v >= 3.5 else ("#ff9800" if v >= 2.5 else "#e53935")


def draw_radar(canvas, cx, cy, r, names, recent, history, title="维度雷达图"):
    """雷达图：近期（蓝色实心）vs 历史（灰色虚线）双线对比。
    recent/history: {维度名: 均分}（缺项用历史值或 3 分兜底）。
    返回 create_polygon 顶点数（mock 断言「雷达图有输出」用）。"""
    n = len(names)
    if n < 3:
        canvas.create_text(cx, cy, text=f"{title}\n（维度数据不足 3 项，先扫卡智能阅积累）",
                           font=("Microsoft YaHei", 12), fill=theme.FG_2)
        return 0

    def val(d, name):
        v = d.get(name)
        if v is None:
            v = history.get(name, 3.0)
        return max(0.0, min(_RADAR_MAX, float(v)))

    # 同心环 + 轴线
    for k in range(1, _RADAR_MAX + 1):
        ring = radar_axis_points(cx, cy, r * k / _RADAR_MAX, n)
        canvas.create_polygon(ring, outline=theme.BORDER, fill="")
    axes = radar_axis_points(cx, cy, r, n)
    for ax, ay in axes:
        canvas.create_line(cx, cy, ax, ay, fill=theme.BORDER)
    # 轴标签（维度短名）+ 满分刻度
    for i, (name, (ax, ay)) in enumerate(zip(names, axes)):
        kx, ky = cx + (ax - cx) * 1.16, cy + (ay - cy) * 1.16
        anc = "center"
        if abs(ay - cy) < 4:
            anc = "w" if ax > cx else "e"
        elif ay < cy:
            anc = "n" if abs(ax - cx) < 4 else "center"
        else:
            anc = "s" if abs(ax - cx) < 4 else "center"
        canvas.create_text(kx, ky, text=_short(name), anchor=anc,
                           font=("Microsoft YaHei", 10), fill=theme.FG)
    lx, ly = cx, cy - r - 26
    canvas.create_text(lx, ly, text=title, font=("Microsoft YaHei", 12, "bold"))

    def poly(d, **kw):
        pts = []
        for name, (ax, ay) in zip(names, axes):
            v = val(d, name) / _RADAR_MAX
            pts.extend((cx + (ax - cx) * v, cy + (ay - cy) * v))
        canvas.create_polygon(pts, **kw)
        return pts

    if history:
        poly(history, outline=theme.FG_3, fill="", dash=(4, 3))
    pts = poly(recent, outline=theme.ACCENT, fill=theme.ACCENT, stipple="gray50")
    # 近期分数标注在轴外侧
    for name, (ax, ay) in zip(names, axes):
        v = val(recent, name)
        canvas.create_text(cx + (ax - cx) * 1.05, cy + (ay - cy) * 1.05,
                           text=f"{v:.1f}", font=("Microsoft YaHei", 9),
                           fill=theme.ACCENT)
    # 图例
    gx, gy = cx + r * 0.55, cy - r - 8
    canvas.create_rectangle(gx, gy - 7, gx + 14, gy + 7, fill=theme.ACCENT,
                            stipple="gray50", outline=theme.ACCENT)
    canvas.create_text(gx + 20, gy, text="近期", anchor="w",
                       font=("Microsoft YaHei", 10))
    canvas.create_line(gx + 70, gy, gx + 84, gy, fill=theme.FG_3, dash=(4, 3))
    canvas.create_text(gx + 90, gy, text="历史", anchor="w",
                       font=("Microsoft YaHei", 10))
    return len(pts) // 2


def draw_bars(canvas, x, y, w, names, values, title="维度柱状图", row_h=26,
              name_w=170, vmax=_RADAR_MAX):
    """横向柱状图（维度名左、条右、值在条端），哪强哪弱一眼看出。
    返回 (首行矩形, 绘制的条数)。"""
    canvas.create_text(x, y - 10, text=title, anchor="w",
                       font=("Microsoft YaHei", 12, "bold"))
    bars = []
    for i, name in enumerate(names):
        v = values.get(name)
        ry = y + i * row_h
        canvas.create_text(x, ry + row_h / 2, text=_short(name, 9), anchor="w",
                           font=("Microsoft YaHei", 10))
        bx = x + name_w
        bw = max(2.0, w - name_w - 46)
        canvas.create_rectangle(bx, ry + 4, bx + bw, ry + row_h - 6,
                                outline=theme.BORDER, fill=theme.BG_SUBTLE)
        if v is not None:
            frac = max(0.0, min(1.0, float(v) / vmax))
            rect = (bx + 1, ry + 5, bx + 1 + max(2, (bw - 2) * frac),
                    ry + row_h - 7)
            canvas.create_rectangle(*rect, fill=_score_color(v), outline="")
            canvas.create_text(rect[2] + 6, ry + row_h / 2,
                               text=f"{float(v):.1f}", anchor="w",
                               font=("Microsoft YaHei", 10, "bold"),
                               fill=theme.FG)
            bars.append(rect)
        else:
            canvas.create_text(bx + 8, ry + row_h / 2, text="暂无数据",
                               anchor="w", font=("Microsoft YaHei", 9),
                               fill=theme.FG_3)
    return (bars[0] if bars else None), len(bars)


def draw_dim_table(canvas, x, y, w, names, recent, history, row_h=24):
    """维度明细小表：维度 / 近期 / 历史 / 变化（近-史，▲进步 ▼退步）。"""
    cols = [("维度", x, w - 240), ("近期", x + w - 240, 60),
            ("历史", x + w - 180, 60), ("变化", x + w - 120, 120)]
    canvas.create_rectangle(x, y, x + w, y + row_h, fill=theme.INFO_BG, outline="")
    for label, cx0, cw in cols:
        canvas.create_text(cx0 + 4, y + row_h / 2, text=label, anchor="w",
                           font=("Microsoft YaHei", 10, "bold"))
    for i, name in enumerate(names):
        ry = y + row_h * (i + 1)
        if i % 2 == 0:
            canvas.create_rectangle(x, ry, x + w, ry + row_h,
                                    fill=theme.BG_SUBTLE, outline="")
        rv, hv = recent.get(name), history.get(name)
        canvas.create_text(x + 4, ry + row_h / 2, text=_short(name, 12),
                           anchor="w", font=("Microsoft YaHei", 10))
        canvas.create_text(x + w - 236, ry + row_h / 2,
                           text="—" if rv is None else f"{rv:.1f}",
                           font=("Microsoft YaHei", 10))
        canvas.create_text(x + w - 176, ry + row_h / 2,
                           text="—" if hv is None else f"{hv:.1f}",
                           font=("Microsoft YaHei", 10))
        if rv is not None and hv is not None:
            d = rv - hv
            mark = "持平" if abs(d) < 0.05 else (f"▲{d:+.1f}" if d > 0
                                                else f"▼{d:+.1f}")
            canvas.create_text(x + w - 116, ry + row_h / 2, text=mark,
                               font=("Microsoft YaHei", 10),
                               fill=_score_color(3.5 + d) if abs(d) >= 0.05
                               else theme.FG_2)
        else:
            canvas.create_text(x + w - 116, ry + row_h / 2, text="—",
                               font=("Microsoft YaHei", 10))


# ======================= 公式排版引擎（v1.24.0 题目录入预览） =======================
# 不引入新依赖（铁律 3）：$..$ 公式段用 Canvas 手绘的 LaTeX 子集排版——
# 分数上下叠+横线、根号+上划线、上下标升降、希腊字母/运算符转 Unicode。
# 排版函数只依赖 measurer（量字宽）与 create_*，mock 测试可注入假画布。

MATH_SYMBOLS = {
    "pi": "π", "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ",
    "theta": "θ", "phi": "φ", "varphi": "φ", "omega": "ω", "lambda": "λ",
    "mu": "μ", "rho": "ρ", "sigma": "σ", "tau": "τ", "epsilon": "ε",
    "eta": "η", "kappa": "κ", "nu": "ν", "xi": "ξ", "psi": "ψ", "chi": "χ",
    "Delta": "Δ", "Omega": "Ω", "Sigma": "Σ", "Phi": "Φ", "Theta": "Θ",
    "Lambda": "Λ", "Gamma": "Γ", "Pi": "Π",
    "times": "×", "cdot": "·", "div": "÷", "pm": "±", "mp": "∓",
    "le": "≤", "leq": "≤", "ge": "≥", "geq": "≥", "ne": "≠", "neq": "≠",
    "approx": "≈", "equiv": "≡", "propto": "∝", "sim": "∼",
    "infty": "∞", "angle": "∠", "perp": "⊥", "parallel": "∥",
    "in": "∈", "notin": "∉", "subset": "⊂", "supset": "⊃",
    "cup": "∪", "cap": "∩", "emptyset": "∅",
    "because": "∵", "therefore": "∴",
    "Rightarrow": "⇒", "Leftarrow": "⇐", "rightarrow": "→",
    "leftarrow": "←", "leftrightarrow": "↔",
    "circ": "°", "degree": "°",
    "left": "", "right": "", ",": " ", ";": " ", "!": "",
}

# 常用公式按钮（点一下插进光标处；老师不用学写法）
FORMULA_BUTTONS = [
    ("分数", "\\frac{}{}"), ("根号", "\\sqrt{}"), ("平方", "^2"),
    ("立方", "^3"), ("下标", "_{}"), ("角度", "\\angle"),
    ("度", "^\\circ"), ("π", "\\pi"), ("×", "\\times"), ("÷", "\\div"),
    ("±", "\\pm"), ("≤", "\\le"), ("≥", "\\ge"), ("≠", "\\ne"),
    ("≈", "\\approx"), ("无穷", "\\infty"),
]


def parse_dollars(text):
    """把 Markdown+LaTeX 文本切成 [('text'|'math', 内容), ...] 片段。
    美元符号成对包裹才算公式（孤立的 $ 按普通文本处理）。"""
    parts, buf, i, text = [], [], 0, str(text or "")
    n = len(text)
    while i < n:
        if text[i] == "$":
            j = text.find("$", i + 1)
            if j > i:
                if buf:
                    parts.append(("text", "".join(buf)))
                    buf = []
                parts.append(("math", text[i + 1:j]))
                i = j + 1
                continue
        buf.append(text[i])
        i += 1
    if buf:
        parts.append(("text", "".join(buf)))
    return parts


def _shift_ops(ops, dx, dy):
    out = []
    for op in ops:
        if op[0] == "t":
            out.append(("t", op[1] + dx, op[2] + dy) + op[3:])
        else:
            out.append(("l", op[1] + dx, op[2] + dy, op[3] + dx, op[4] + dy))
    return out


def _atom(txt, measurer, size, bold=False):
    """一个不可再分的文字块（box）。ops 坐标相对 (左端, 基线)。"""
    return {"w": float(measurer(txt, int(max(6, round(size))))),
            "asc": size * 0.78, "desc": size * 0.25,
            "ops": [("t", 0.0, 0.0, txt, size, bold)]}


def _hcat(boxes):
    w = sum(b["w"] for b in boxes)
    asc = max([b["asc"] for b in boxes] + [0.0])
    desc = max([b["desc"] for b in boxes] + [0.0])
    ops, x = [], 0.0
    for b in boxes:
        ops.extend(_shift_ops(b["ops"], x, 0.0))
        x += b["w"]
    return {"w": w, "asc": asc, "desc": desc, "ops": ops}


def _frac_box(num, den, size):
    """分数：分子在上、横线居中、分母在下（LaTeX \\frac）。"""
    gap = size * 0.10
    w = max(num["w"], den["w"]) + size * 0.25
    bar_y = size * 0.36                       # 横线在基线上方
    num_dy = -(bar_y + gap + num["desc"])     # 分子基线
    den_dy = -(bar_y - gap - den["asc"])      # 分母基线
    ops = _shift_ops(num["ops"], (w - num["w"]) / 2, num_dy)
    ops += _shift_ops(den["ops"], (w - den["w"]) / 2, den_dy)
    ops.append(("l", 0.0, -bar_y, w, -bar_y))
    desc = max(den_dy + den["desc"], size * 0.18)
    return {"w": w, "asc": bar_y + gap + num["desc"] + num["asc"],
            "desc": desc, "ops": ops}


def _script_box(base, script, mode, size):
    """上标/下标（x^2、a_1）：字号缩到 62%，基线上抬/下移。"""
    dy = -(size * 0.42) if mode == "sup" else size * 0.20
    x = base["w"] + size * 0.05
    ops = list(base["ops"]) + _shift_ops(script["ops"], x, dy)
    return {"w": x + script["w"],
            "asc": max(base["asc"],
                       0.0 if dy >= 0 else -dy + script["asc"]),
            "desc": max(base["desc"],
                        0.0 if dy <= 0 else dy + script["desc"]),
            "ops": ops}


def _sqrt_box(inner, measurer, size, bold=False):
    """根号：√ 前缀 + 被开方式上方一条上划线（LaTeX \\sqrt）。"""
    rad = _atom("√", measurer, size * 1.15, bold)
    pad = size * 0.12
    ops = _shift_ops(rad["ops"], 0.0, -size * 0.10)
    ops += _shift_ops(inner["ops"], rad["w"], 0.0)
    top = -(inner["asc"] + pad)
    ops.append(("l", rad["w"] * 0.92, top, rad["w"] + inner["w"], top))
    return {"w": rad["w"] + inner["w"],
            "asc": inner["asc"] + pad + 1.5,
            "desc": max(rad["desc"], inner["desc"]), "ops": ops}


_MATH_MACRO_RE = None      # 惰性编译（避免模块导入时依赖 re）


def _parse_math(s, measurer, size, bold=False):
    """LaTeX 子串 → 一个 box。支持 \\frac{}{}、\\sqrt{}（含 [n] 次方根跳过）、
    ^{}/^单字、_{}/_单字、{...} 分组、符号宏（MATH_SYMBOLS）、未知宏原样显示。"""
    global _MATH_MACRO_RE
    if _MATH_MACRO_RE is None:
        import re
        _MATH_MACRO_RE = re.compile(r"\\([a-zA-Z]+)")
    boxes, i, n = [], 0, len(s or "")

    def parse_operand(i):
        # 取一个操作数：{..} 组、\宏（含 frac/sqrt 递归）、单字符或连续普通串
        if i < n and s[i] == "{":
            depth, j = 1, i + 1
            while j < n and depth:
                if s[j] == "{":
                    depth += 1
                elif s[j] == "}":
                    depth -= 1
                j += 1
            inner = s[i + 1:j - 1] if depth == 0 else s[i + 1:j]
            return _parse_math(inner, measurer, size, bold), j
        if i < n and s[i] == "\\":
            m = _MATH_MACRO_RE.match(s, i)
            if m:
                return _macro_box(m.group(1), m.end(), measurer, size, bold)
        j = i
        while j < n and s[j] not in "\\^_{}":
            j += 1
        if j == i:
            j = i + 1
        return _atom(s[i:j], measurer, size, bold), j

    def _macro_box(name, i, measurer, size, bold):
        if name == "frac":
            num, i = parse_operand(i)
            den, i = parse_operand(i)
            return _frac_box(num, den, size), i
        if name == "sqrt":
            if i < n and s[i] == "[":          # \sqrt[3]{x} 的根指数：跳过
                j = s.find("]", i)
                i = (j + 1) if j != -1 else n
            inner, i = parse_operand(i)
            return _sqrt_box(inner, measurer, size, bold), i
        return _atom(MATH_SYMBOLS.get(name, name), measurer, size, bold), i

    while i < n:
        c = s[i]
        if c == "\\":
            m = _MATH_MACRO_RE.match(s, i)
            if m:
                box, i = _macro_box(m.group(1), m.end(), measurer, size, bold)
                boxes.append(box)
                continue
            boxes.append(_atom(c, measurer, size, bold))
            i += 1
            continue
        if c in "^_":
            base = boxes.pop() if boxes else _atom("", measurer, size, bold)
            script, i = parse_operand(i + 1)
            boxes.append(_script_box(base, script,
                                     "sup" if c == "^" else "sub", size))
            continue
        if c == "{":
            grp, i = parse_operand(i)
            boxes.append(grp)
            continue
        if c == " ":
            boxes.append(_atom(" ", measurer, size, bold))
            i += 1
            continue
        box, i = parse_operand(i)
        boxes.append(box)
    return _hcat(boxes)


def draw_rich_text(canvas, x, y, w, text, measurer, size=13,
                   family="Microsoft YaHei", max_h=None):
    """Markdown+LaTeX 富文本排印（题目录入预览区）。$..$ 公式段走
    _parse_math（分数/根号/上下标真实排版），普通段逐字折行；# 开头行
    按标题放大加粗、**忽略星号**。返回占用高度 px。"""
    cur_y = float(y)
    for raw_line in str(text or "").splitlines() or [""]:
        fsize, bold = size, False
        if raw_line.strip().startswith("#"):
            fsize, bold = size + 3, True
        boxes = []
        for kind, content in parse_dollars(raw_line):
            content = content.replace("**", "")
            if kind == "math":
                boxes.append(_parse_math(content, measurer, fsize, bold))
            else:
                for ch in content:
                    boxes.append(_atom(ch, measurer, fsize, bold))
        # 折行（公式整块不内拆；超宽独行溢出显示）
        line_boxes, cur, cx = [], [], 0.0
        for b in boxes:
            if cur and b["w"] > 1 and cx + b["w"] > w and b["w"] <= w:
                line_boxes.append(cur)
                cur, cx = [], 0.0
            cur.append(b)
            cx += b["w"]
        line_boxes.append(cur)
        for lb in line_boxes:
            asc = max([b["asc"] for b in lb] + [fsize * 0.6])
            desc = max([b["desc"] for b in lb] + [fsize * 0.25])
            base = cur_y + asc
            xx = float(x)
            for b in lb:
                for op in b["ops"]:
                    if op[0] == "t":
                        canvas.create_text(
                            xx + op[1], base + op[2] + op[4] * 0.38,
                            text=op[3], anchor="w",
                            font=(family, max(6, int(round(op[4]))),
                                  "bold" if op[5] else "normal"),
                            fill=theme.FG)
                    else:
                        canvas.create_line(xx + op[1], base + op[2],
                                           xx + op[3], base + op[4],
                                           fill=theme.FG)
                xx += b["w"]
            cur_y = base + desc + fsize * 0.5
            if max_h is not None and cur_y - y > max_h:
                return cur_y - y
    return cur_y - y


# ======================= 维度打分落库（v1.23.0 一期 + v1.24.0 知识点挂靠） =======================

def dimension_pass(llm, cards, results, subject, regions, roster=None,
                   db_file=None):
    """智能阅完成后给每张卡打维度分并落库。v1.24.0：当前科目 30 天内录入
    且挂靠了知识点的题目→逐题调用 AI，维度分挂到对应知识点名下（知识点
    画像由此出数）；没有这类题目→保持一期「整卷一次调用」的行为。
    维度清单读 portrait.db 现行清单（「维度维护」改完即生效），读不到回退
    内置初始清单。任何失败只往该卡 flags 记一句，绝不改 sub_scores。"""
    from . import portrait_db
    dims, questions = None, []
    try:
        if portrait_db.is_ready(db_file):
            rows = portrait_db.dimension_tuples(db_file)
            if rows:
                dims = portrait_db.dimensions_for_subject(subject, all_dims=rows)
            questions = portrait_db.latest_questions(subject, db_file=db_file)
    except Exception:
        dims, questions = None, []

    q_parts, r_parts = [], []
    for sid, reg in (regions or {}).items():
        prob = (reg.get("problem") or "").strip()
        q_parts.append(f"{sid} {prob}".strip() if prob else sid)
        ans = "\n".join(
            x.strip() for x in (reg.get("answer") or "", reg.get("rubric") or "")
            if x.strip())
        if ans:
            r_parts.append(f"{sid}：{ans}")
    whole_question = "；".join(q_parts) or "（整卷主观题）"
    whole_rubric = "\n".join(r_parts)
    detail = "智能阅：" + "、".join(regions) if regions else "智能阅"

    n_ok = 0
    for (fp, _bp), res in zip(cards, results):
        no = str(res.get("student_no") or "").strip()
        if not no or not os.path.exists(fp):
            continue
        try:
            info = roster.get(no) if roster else {}
            if questions:
                for q in questions:
                    qtext = (f"【{q['region']}】{q['title']}".strip()
                             if q.get("region") else q["title"])
                    dim = llm.grade_dimensions(
                        fp, qtext or "（题目见答题区）", subject,
                        q.get("answer") or "", dimensions=dims)
                    if dim.get("error"):
                        res.setdefault("flags", []).append(
                            f"学情画像维度分未成（{q.get('region') or '题目'}）："
                            f"{str(dim['error'])[:50]}")
                        continue
                    n_ok += portrait_db.record_ai_dimensions(
                        no, subject, dim,
                        source_detail=(f"智能阅：{q.get('region') or ''}（挂靠 "
                                       f"{q.get('knowledge_name') or q['knowledge_code']}）"),
                        class_hint=(info or {}).get("班级", ""),
                        knowledge_code=q["knowledge_code"], db_file=db_file)
            else:
                dim = llm.grade_dimensions(fp, whole_question, subject,
                                           whole_rubric, dimensions=dims)
                if dim.get("error"):
                    res.setdefault("flags", []).append(
                        f"学情画像维度分未成：{str(dim['error'])[:60]}")
                    continue
                n_ok += portrait_db.record_ai_dimensions(
                    no, subject, dim, source_detail=detail,
                    class_hint=(info or {}).get("班级", ""), db_file=db_file)
        except Exception as e:
            res.setdefault("flags", []).append(f"学情画像维度打分异常：{e}")
    return n_ok


def build_portrait_pdf(out_path, header_lines, pages):
    """学情画像 PDF（A4 纵向，reportlab，与成绩单同链路字体）。
    header_lines: [标题, 副标题行...]；pages: [("dims", 标题, 画像dict), ...,
    ("kp", 标题, 画像dict)]；页元组可带第 4 个元素=本页专属页眉
    [标题, 副标题...]（v1.30.0 班级批量打印用——每页带学生姓名考号，
    不带则用全局 header_lines）。返回 out_path。"""
    import math
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas as pdfcanvas
    from . import report_pdf
    W, H = A4
    font = report_pdf._ensure_font()
    c = pdfcanvas.Canvas(out_path)
    for pi, page in enumerate(pages):
        kind, title, data = page[0], page[1], page[2]
        hdr = page[3] if len(page) > 3 and page[3] else header_lines
        if pi:
            c.showPage()
        c.setFont(font, 16)
        c.drawCentredString(W / 2, H - 20 * mm, hdr[0])
        c.setFont(font, 9)
        c.setFillColorRGB(0.45, 0.45, 0.45)
        for i, ln in enumerate(hdr[1:], 1):
            c.drawCentredString(W / 2, H - (26 + i * 5) * mm, ln)
        c.setFillColorRGB(0, 0, 0)
        y0 = H - 48 * mm
        if kind == "dims":
            names = data["dims"]
            cx, cy, r = W / 2, y0 - 62 * mm, 56 * mm
            c.setFont(font, 12)
            c.drawCentredString(cx, cy + r + 12 * mm, title + " · 维度雷达图")
            n = len(names)

            def axis(rr):
                pts = []
                for i in range(n):
                    ang = -math.pi / 2 + 2 * math.pi * i / n
                    pts.append((cx + rr * math.cos(ang),
                                cy + rr * math.sin(ang)))
                return pts

            for k in range(1, _RADAR_MAX + 1):
                p = c.beginPath()
                ap = axis(r * k / _RADAR_MAX)
                p.moveTo(*ap[0])
                for q in ap[1:]:
                    p.lineTo(*q)
                p.close()
                c.setStrokeColorRGB(0.8, 0.8, 0.8)
                c.drawPath(p, stroke=1, fill=0)
            axes = axis(r)
            for ax, ay in axes:
                c.line(cx, cy, ax, ay)
            c.setStrokeColorRGB(0.95, 0.95, 0.95)
            recent = data.get("recent") or {}
            history = data.get("history") or {}

            def val(d, nm):
                v = d.get(nm)
                return max(0.0, min(_RADAR_MAX, float(v if v is not None
                                                      else history.get(nm, 3))))

            def poly_pts(d):
                return [(cx + (ax - cx) * val(d, nm) / _RADAR_MAX,
                         cy + (ay - cy) * val(d, nm) / _RADAR_MAX)
                        for nm, (ax, ay) in zip(names, axes)]

            if history:
                pp = poly_pts(history)
                p = c.beginPath()
                p.moveTo(*pp[0])
                for q in pp[1:]:
                    p.lineTo(*q)
                p.close()
                c.setStrokeColorRGB(0.5, 0.5, 0.5)
                c.setDash(3, 2)
                c.drawPath(p, stroke=1, fill=0)
                c.setDash()
            pp = poly_pts(recent)
            p = c.beginPath()
            p.moveTo(*pp[0])
            for q in pp[1:]:
                p.lineTo(*q)
            p.close()
            c.setFillColorRGB(0.24, 0.55, 1.0)
            try:
                c.setFillAlpha(0.25)
            except Exception:
                pass
            c.drawPath(p, stroke=0, fill=1)
            c.setFillAlpha(1)
            c.setStrokeColorRGB(0.12, 0.44, 0.92)
            c.drawPath(p, stroke=1, fill=0)
            for nm, (ax, ay) in zip(names, axes):
                anc = "c"
                if abs(ay - cy) < 1e-6:
                    anc = "l" if ax > cx else "r"
                elif ay > cy:
                    anc = "n" if abs(ax - cx) < 1e-6 else "c"
                else:
                    anc = "s" if abs(ax - cx) < 1e-6 else "c"
                tx, ty = cx + (ax - cx) * 1.14, cy + (ay - cy) * 1.14
                c.setFont(font, 8)
                c.setFillColorRGB(0.2, 0.2, 0.2)
                c.drawCentredString(tx, ty - 2, _short(nm))
            c.setFont(font, 8)
            c.setFillColorRGB(0.12, 0.44, 0.92)
            for nm, (ax, ay) in zip(names, axes):
                c.drawCentredString(cx + (ax - cx) * 1.02, cy + (ay - cy) * 1.02,
                                    f"{val(recent, nm):.1f}")
            # 明细表
            ty = cy - r - 18 * mm
            c.setFont(font, 10)
            c.setFillColorRGB(0, 0, 0)
            c.drawString(15 * mm, ty, title + " · 维度明细（近期 vs 历史）")
            ty -= 7 * mm
            rows = [("维度", "近期", "历史", "变化")] + [
                (nm,
                 "—" if recent.get(nm) is None else f"{recent[nm]:.1f}",
                 "—" if history.get(nm) is None else f"{history[nm]:.1f}",
                 "—" if (recent.get(nm) is None or history.get(nm) is None)
                 else f"{recent[nm] - history[nm]:+.1f}")
                for nm in names]
            for ri, row in enumerate(rows):
                c.setFont(font, 10 if ri == 0 else 9)
                if ri == 0:
                    c.setFillColorRGB(0.93, 0.95, 0.98)
                    c.rect(15 * mm, ty - 2 * mm, W - 30 * mm, 7 * mm,
                           stroke=0, fill=1)
                    c.setFillColorRGB(0, 0, 0)
                c.drawString(17 * mm, ty, row[0])
                c.drawString(W - 75 * mm, ty, row[1])
                c.drawString(W - 55 * mm, ty, row[2])
                c.drawString(W - 35 * mm, ty, row[3])
                ty -= 7 * mm
        elif kind == "kp":
            kp = data.get("kp") or []
            c.setFont(font, 12)
            c.drawString(15 * mm, y0, title + " · 知识点掌握度（均分 1~5）")
            ty = y0 - 10 * mm
            c.setFont(font, 9)
            if not kp:
                c.drawString(15 * mm, ty, "（暂无知识点挂靠数据——知识点级分析 "
                                          "随题目挂靠知识点后逐步积累）")
            for code, name, avg, cnt in kp[:22]:
                c.setFillColorRGB(0.15, 0.15, 0.15)
                c.drawString(17 * mm, ty, _short(name, 16))
                c.setFillColorRGB(*{"#4caf50": (0.30, 0.69, 0.31),
                                    "#ff9800": (1.0, 0.60, 0.0),
                                    "#e53935": (0.90, 0.22, 0.21)}.get(
                    _score_color(avg), (0.6, 0.6, 0.6)))
                c.rect(80 * mm, ty - 1 * mm, (W - 80 * mm - 30 * mm)
                       * max(0.0, min(1.0, float(avg or 0) / _RADAR_MAX)),
                       5 * mm, stroke=0, fill=1)
                c.setFillColorRGB(0.15, 0.15, 0.15)
                c.drawString(W - 26 * mm, ty, f"{float(avg):.1f}（{cnt}条）")
                ty -= 8 * mm
                if ty < 18 * mm:
                    break
    c.save()
    return out_path


def export_portrait_excel(out_path, header_lines, data, rows, kp=None):
    """导出画像 Excel（openpyxl 直写，项目既有依赖；不引入 pandas）。
    data: query_portrait 结果；rows: 评价明细；kp: 知识点聚合。返回 out_path。"""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook()
    ws = wb.active
    ws.title = "画像汇总"
    bold = Font(bold=True)
    ws.append([header_lines[0]])
    ws.append(header_lines[1:])
    ws.append([])
    ws.append(["维度", "近期均分", "历史均分", "变化"], )
    for cell in ws[ws.max_row]:
        cell.font = bold
    for nm in data.get("dims") or []:
        r_, h_ = (data.get("recent") or {}).get(nm), \
                 (data.get("history") or {}).get(nm)
        ws.append([nm,
                   "" if r_ is None else r_,
                   "" if h_ is None else h_,
                   "" if (r_ is None or h_ is None) else round(r_ - h_, 2)])
    ws.append([])
    ws.append([f"统计口径：{data.get('n_students', 0)} 名学生 / "
               f"{data.get('n_records', 0)} 条评价记录"])
    ws2 = wb.create_sheet("评价明细")
    ws2.append(["时间", "学号", "姓名", "班级", "年级", "科目", "维度",
                "分（1-5）", "知识点编号", "来源", "备注"])
    for cell in ws2[ws2.max_row]:
        cell.font = bold
    for r in rows or []:
        ws2.append([r.get("created_at"), r.get("student_id"), r.get("name"),
                    r.get("class_name"), r.get("grade_name"), r.get("subject"),
                    r.get("dim"), r.get("score"), r.get("knowledge_code"),
                    r.get("source"), r.get("source_detail")])
    if kp:
        ws3 = wb.create_sheet("知识点")
        ws3.append(["编号", "知识点", "均分", "记录数"])
        for cell in ws3[ws3.max_row]:
            cell.font = bold
        for code, name, avg, cnt in kp:
            ws3.append([code, name, avg, cnt])
    wb.save(out_path)
    return out_path


class PortraitWindow(tk.Toplevel):
    """学情画像独立窗口（v1.23.0）：选范围/科目/内容/近期口径 → 雷达图+
    柱状图预览 → 打印 PDF / 导出 Excel；自动备份设置入口。"""

    SCOPE_MAP = {"单个学生": "student", "班级": "class",
                 "年级": "grade", "全校": "school"}
    RECENT_MAP = {"近一个月": ("month", 1), "近5次": ("times", 5),
                  "近10次": ("times", 10)}
    CONTENT_MAP = {"整体画像": "overall", "学科画像": "subject",
                   "知识点画像": "knowledge", "全部": "all"}

    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        from . import __version__
        self.title(f"学情画像（流星阅卷 {__version__}）")
        self.geometry("1020x760")
        self.transient(parent)
        self._pages = []
        self._page_no = 0
        self._data = None
        self._pdf_pages = []
        big = ("Microsoft YaHei", 12)
        mid = ("Microsoft YaHei", 11)

        top = ttk.LabelFrame(self, text="生成条件")
        top.pack(fill="x", padx=8, pady=6)
        row1 = ttk.Frame(top)
        row1.pack(fill="x", padx=6, pady=4)
        ttk.Label(row1, text="范围：", font=mid).pack(side="left")
        self.scope_var = tk.StringVar(value="单个学生")
        self.scope_cb = ttk.Combobox(row1, textvariable=self.scope_var,
                                     values=list(self.SCOPE_MAP), state="readonly",
                                     width=8, font=mid)
        self.scope_cb.pack(side="left", padx=(0, 12))
        self.scope_cb.bind("<<ComboboxSelected>>", lambda e: self._refresh_targets())
        ttk.Label(row1, text="选择：", font=mid).pack(side="left")
        self.target_var = tk.StringVar()
        self.target_cb = ttk.Combobox(row1, textvariable=self.target_var,
                                      state="readonly", width=22, font=mid)
        self.target_cb.pack(side="left", padx=(0, 12))
        ttk.Label(row1, text="科目：", font=mid).pack(side="left")
        self.subject_var = tk.StringVar(value="全部")
        self.subject_cb = ttk.Combobox(row1, textvariable=self.subject_var,
                                       width=10, font=mid)
        self.subject_cb.pack(side="left", padx=(0, 12))
        ttk.Label(row1, text="内容：", font=mid).pack(side="left")
        self.content_var = tk.StringVar(value="整体画像")
        self.content_cb = ttk.Combobox(row1, textvariable=self.content_var,
                                       values=list(self.CONTENT_MAP),
                                       state="readonly", width=10, font=mid)
        self.content_cb.pack(side="left", padx=(0, 12))
        self.content_cb.bind("<<ComboboxSelected>>",
                             lambda e: self._toggle_kp_row())
        ttk.Label(row1, text="近期口径：", font=mid).pack(side="left")
        self.recent_var = tk.StringVar(value="近一个月")
        self.recent_cb = ttk.Combobox(row1, textvariable=self.recent_var,
                                      values=list(self.RECENT_MAP),
                                      state="readonly", width=9, font=mid)
        self.recent_cb.pack(side="left")

        row2 = ttk.Frame(top)
        row2.pack(fill="x", padx=6, pady=(0, 6))
        ttk.Button(row2, text="生成画像", command=self._generate).pack(
            side="left", padx=6, ipadx=10, ipady=2)
        ttk.Button(row2, text="打印PDF", command=self._print_pdf).pack(
            side="left", padx=6, ipadx=10, ipady=2)
        ttk.Button(row2, text="按班级批量打印…",
                   command=self._batch_print_dialog).pack(
            side="left", padx=6, ipadx=10, ipady=2)
        ttk.Button(row2, text="导出Excel", command=self._export_excel).pack(
            side="left", padx=6, ipadx=10, ipady=2)
        ttk.Button(row2, text="自动备份设置", command=self._backup_dialog).pack(
            side="left", padx=6, ipadx=10, ipady=2)

        # v1.24.0 数据维护四按钮（手动改分/题目录入/合并学情文件/维度维护）
        row3 = ttk.Frame(top)
        row3.pack(fill="x", padx=6, pady=(0, 6))
        ttk.Label(row3, text="数据维护：", font=mid).pack(side="left")
        ttk.Button(row3, text="手动改分/补录", command=self._manual_score_dialog).pack(
            side="left", padx=4, ipadx=6, ipady=2)
        ttk.Button(row3, text="知识点掌握", command=self._kp_mastery_dialog).pack(
            side="left", padx=4, ipadx=6, ipady=2)
        ttk.Button(row3, text="题目录入", command=self._question_entry_dialog).pack(
            side="left", padx=4, ipadx=6, ipady=2)
        ttk.Button(row3, text="合并学情文件", command=self._merge_dialog).pack(
            side="left", padx=4, ipadx=6, ipady=2)
        ttk.Button(row3, text="维度维护", command=self._dimension_dialog).pack(
            side="left", padx=4, ipadx=6, ipady=2)

        # 知识点选择行（内容=知识点画像 时显示；不选=汇总全部知识点）
        self.kp_sel = {"code": "", "name": ""}
        self.kp_row = ttk.Frame(top)
        ttk.Label(self.kp_row, text="知识点：", font=mid).pack(side="left")
        ttk.Button(self.kp_row, text="选择知识点…",
                   command=self._pick_kp).pack(side="left", padx=4)
        ttk.Button(self.kp_row, text="不选（汇总全部）",
                   command=self._clear_kp).pack(side="left", padx=4)
        self.kp_lbl = ttk.Label(self.kp_row, font=mid,
                                text="（不选=按知识点汇总全部挂靠数据）")
        self.kp_lbl.pack(side="left", padx=6)

        prev = ttk.LabelFrame(self, text="画像预览（雷达图：近期 vs 历史；柱状图：近期各维度）")
        prev.pack(fill="both", expand=True, padx=8, pady=4)
        self.canvas = tk.Canvas(prev, bg="white", highlightthickness=0)
        self.canvas.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(prev, orient="vertical", command=self.canvas.yview)
        sb.pack(side="right", fill="y")
        self.canvas.configure(yscrollcommand=sb.set)
        self.status_var = tk.StringVar(
            value="选好范围和口径，点「生成画像」。数据来自智能阅主观题时的 AI 维度打分。")
        ttk.Label(self, textvariable=self.status_var, font=mid).pack(
            fill="x", padx=10, pady=2)

        bottom = ttk.Frame(self)
        bottom.pack(fill="x", padx=8, pady=6)
        ttk.Button(bottom, text="◀ 上一页", command=lambda: self._turn(-1)).pack(
            side="left", padx=6, ipadx=8)
        ttk.Button(bottom, text="下一页 ▶", command=lambda: self._turn(1)).pack(
            side="left", padx=6, ipadx=8)
        self.page_var = tk.StringVar(value="第 1/1 页")
        ttk.Label(self, textvariable=self.page_var, font=big).pack(
            side="left", padx=14)
        ttk.Button(bottom, text="关闭窗口", command=self.destroy).pack(
            side="right", padx=6, ipadx=10)

        self._fill_subjects()
        self._refresh_targets()

    # ---- 条件下拉 ----
    def _fill_subjects(self):
        from . import portrait_db
        from .subjects import SUBJECT_PRESETS
        try:
            used = set(portrait_db.evaluation_subjects())
        except Exception:
            used = set()
        used |= {s for s in SUBJECT_PRESETS if s != "未分科"}
        if self.app.subject_name and self.app.subject_name != "未分科":
            used.add(self.app.subject_name)
        self.subject_cb["values"] = ["全部"] + sorted(used)

    def _refresh_targets(self):
        from . import portrait_db
        scope = self.SCOPE_MAP.get(self.scope_var.get(), "student")
        vals = []
        try:
            if scope == "student":
                vals = [f"{no} {name}" for no, name, _ in portrait_db.list_students()]
            elif scope == "class":
                vals = portrait_db.list_classes()
            elif scope == "grade":
                # v1.24.0：年级真正生效（名单带「年级」列或学情合并带年级才有）
                vals = portrait_db.list_grades()
        except Exception:
            vals = []
        if scope == "school" or not vals:
            vals = ["全部"]
        self.target_cb["values"] = vals
        self.target_var.set(vals[0] if vals else "")

    def _collect(self):
        """读条件区 → (scope, target, subject, recent, content)。"""
        scope = self.SCOPE_MAP.get(self.scope_var.get(), "student")
        target = self.target_var.get()
        if scope == "student" and " " in target:
            target = target.split(" ", 1)[0]
        if scope == "school" or (scope == "grade" and target == "全部"):
            target = ""
        subject = self.subject_var.get()
        if subject == "全部":
            subject = ""
        recent, n = self.RECENT_MAP.get(self.recent_var.get(), ("month", 1))
        content = self.CONTENT_MAP.get(self.content_var.get(), "overall")
        return scope, target, subject, (recent, n), content

    # ---- v1.24.0 知识点选择 ----
    def _toggle_kp_row(self):
        if self.CONTENT_MAP.get(self.content_var.get()) == "knowledge":
            self.kp_row.pack(fill="x", padx=6, pady=(0, 6))
        else:
            self.kp_row.pack_forget()

    def _pick_kp(self):
        dlg = _KnowledgePicker(self, default_subject=self.subject_var.get())
        self.wait_window(dlg)
        if getattr(dlg, "result", None):
            code, name = dlg.result
            self.kp_sel.update(code=code, name=name)
            self.kp_lbl.config(text=f"已选：{name}（含下级知识点）")

    def _clear_kp(self):
        self.kp_sel.update(code="", name="")
        self.kp_lbl.config(text="（不选=按知识点汇总全部挂靠数据）")

    # ---- 生成 / 翻页 / 导出 ----
    def _generate(self):
        from . import portrait_db
        scope, target, subject, recent, content = self._collect()
        pages = []          # [("dims"/"kp", 标题, data), ...]
        subj_lbl = subject or (self.app.subject_name
                               if self.app.subject_name != "未分科" else "")
        try:
            if content in ("overall", "all"):
                pages.append(("dims", "整体画像（跨学科综合）",
                              portrait_db.query_portrait(
                                  scope, target, "", recent[0], recent[1],
                                  content="overall")))
            if content in ("subject", "all") and subj_lbl:
                pages.append(("dims", f"学科画像 · {subj_lbl}",
                              portrait_db.query_portrait(
                                  scope, target, subj_lbl, recent[0],
                                  recent[1], content="subject")))
            if content in ("knowledge", "all"):
                code = self.kp_sel.get("code") or ""
                if code:
                    # v1.24.0：选了知识点 → 该知识点（含下级）的维度画像
                    # + 下级知识点掌握度明细两页
                    nm = self.kp_sel.get("name") or code
                    pages.append(("dims", f"知识点画像 · {nm}",
                                  portrait_db.query_portrait(
                                      scope, target, subject, recent[0],
                                      recent[1], content="overall",
                                      knowledge_code=code)))
                    pages.append(("kp", f"知识点画像 · {nm}",
                                  portrait_db.query_portrait(
                                      scope, target, subject, recent[0],
                                      recent[1], content="knowledge",
                                      knowledge_code=code)))
                else:
                    pages.append(("kp", "知识点画像",
                                  portrait_db.query_portrait(
                                      scope, target, subject, recent[0],
                                      recent[1], content="knowledge")))
        except Exception as e:
            messagebox.showerror("生成失败", f"查询画像数据出错：{e}", parent=self)
            return
        if not pages:
            messagebox.showinfo("提示", "请先选择要生成的内容", parent=self)
            return
        self._pages = pages
        self._page_no = 0
        d0 = pages[0][2]
        if not d0["dims"] and not d0["kp"]:
            self.status_var.set(
                "还没有维度分数据：用「智能阅主观题」扫一批卡，AI 会自动按维度打分落库。")
        else:
            self.status_var.set(
                f"已生成：{d0['n_students']} 名学生 / {d0['n_records']} 条评价记录"
                f"（近期口径：{self.recent_var.get()}）")
        self._render()

    def _turn(self, delta):
        if not self._pages:
            return
        self._page_no = max(0, min(len(self._pages) - 1,
                                   self._page_no + delta))
        self._render()

    def _render(self):
        """当前页画到 Canvas（dims 页=雷达+柱状+明细表；kp 页=知识点条形）。"""
        cv = self.canvas
        cv.delete("all")
        if not self._pages:
            cv.create_text(480, 200, text="（点「生成画像」查看）",
                           font=("Microsoft YaHei", 14), fill=theme.FG_3)
            self.page_var.set("第 1/1 页")
            return
        self.page_var.set(f"第 {self._page_no + 1}/{len(self._pages)} 页")
        kind, title, data = self._pages[self._page_no]
        cv.configure(scrollregion=(0, 0, 980, 1400))
        cv.create_text(490, 26, text=title,
                       font=("Microsoft YaHei", 15, "bold"))
        if kind == "dims":
            names = data["dims"]
            draw_radar(cv, 250, 300, 170, names, data["recent"],
                       data["history"], "维度雷达图（1~5 分）")
            draw_bars(cv, 520, 150, 420, names, data["recent"],
                      "近期各维度得分（绿=强 橙=中 红=弱）")
            draw_dim_table(cv, 60, 560, 860, names, data["recent"],
                           data["history"])
        else:
            kp = data.get("kp") or []
            if not kp:
                cv.create_text(490, 220, text="暂无知识点挂靠数据\n"
                              "（题目挂靠知识点后，这里按知识点看掌握度）",
                              justify="center", font=("Microsoft YaHei", 13),
                              fill=theme.FG_2)
                return
            names = [f"{nm}" for _c, nm, _a, _n in kp][:22]
            vals = {nm: a for _c, nm, a, _n in kp}
            draw_bars(cv, 60, 120, 860, names, vals,
                      "知识点掌握度（均分 1~5，按薄弱在前）", row_h=30, name_w=260)

    def _header_lines(self):
        scope_cn = self.scope_var.get()
        target = self.target_var.get()
        subj = self.subject_var.get()
        who = target if target and target != "全部" else scope_cn
        return [f"学情画像 · {who}",
                f"科目：{subj} ｜ 内容：{self.content_var.get()} ｜ "
                f"近期口径：{self.recent_var.get()} ｜ "
                f"生成时间：{datetime.datetime.now():%Y-%m-%d %H:%M}"]

    def _print_pdf(self):
        if not self._pages:
            self._generate()
            if not self._pages:
                return
        from . import portrait_db
        try:
            out_dir = os.path.join(self.app.cfg["paths"]["output_dir"],
                                   "portrait")
            os.makedirs(out_dir, exist_ok=True)
            ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            out = os.path.join(out_dir, f"学情画像_{ts}.pdf")
            build_portrait_pdf(out, self._header_lines(), self._pages)
        except Exception as e:
            messagebox.showerror("打印失败", f"生成 PDF 出错：{e}", parent=self)
            return
        try:
            os.startfile(out)      # type: ignore[attr-defined]
        except Exception:
            pass
        messagebox.showinfo("已生成 PDF", f"画像 PDF 已生成：\n{out}\n"
                            "（已用默认阅读器打开，可直接打印）", parent=self)

    def _export_excel(self):
        if not self._pages:
            self._generate()
            if not self._pages:
                return
        from . import portrait_db
        scope, target, subject, recent, _content = self._collect()
        try:
            rows = portrait_db.export_rows(scope, target, subject)
            d0 = self._pages[0][2]
            out_dir = os.path.join(self.app.cfg["paths"]["output_dir"],
                                   "portrait")
            os.makedirs(out_dir, exist_ok=True)
            ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            out = os.path.join(out_dir, f"学情画像_{ts}.xlsx")
            export_portrait_excel(out, self._header_lines(), d0, rows,
                                  kp=(d0.get("kp") or None))
        except Exception as e:
            messagebox.showerror("导出失败", f"导出 Excel 出错：{e}", parent=self)
            return
        try:
            os.startfile(out)      # type: ignore[attr-defined]
        except Exception:
            pass
        messagebox.showinfo("已导出", f"Excel 已导出：\n{out}", parent=self)

    def _backup_dialog(self):
        _BackupDialog(self)

    def _batch_print_dialog(self):
        """v1.30.0：按班级批量出画像（树形勾选学生 → 合一 PDF → 直打）。"""
        from .portrait_dialogs import _BatchPortraitDialog
        _BatchPortraitDialog(self, self)

    # ---- v1.24.0 数据维护四入口 ----
    def _manual_score_dialog(self):
        _ManualScoreDialog(self)

    def _question_entry_dialog(self):
        _QuestionEntryDialog(self)

    def _merge_dialog(self):
        _MergeDialog(self)

    def _kp_mastery_dialog(self):
        from .portrait_dialogs import _KpMasteryDialog
        _KpMasteryDialog(self, self)

    def _dimension_dialog(self):
        _DimensionManageDialog(self)

    def _refresh_after_data_change(self):
        """改分/合并/维度维护之后：下拉数据刷新，下次生成即用新数据。"""
        try:
            self._fill_subjects()
            self._refresh_targets()
        except Exception:
            pass


class _BackupDialog(tk.Toplevel):
    """自动备份设置小对话框：开关 + 间隔分钟 + 立即备份一次。"""

    def __init__(self, parent):
        super().__init__(parent)
        self.title("学情画像 · 自动备份设置")
        self.resizable(False, False)
        self.transient(parent)
        from . import portrait_db
        self.pdb = portrait_db
        st = portrait_db.get_backup_settings()
        big = ("Microsoft YaHei", 11)
        frm = ttk.Frame(self)
        frm.pack(padx=16, pady=12)
        self.enabled_var = tk.BooleanVar(value=st["enabled"])
        ttk.Checkbutton(frm, text="开启自动备份（后台定时复制 portrait.db 到 "
                                  "backup 目录）",
                        variable=self.enabled_var).grid(
            row=0, column=0, columnspan=3, sticky="w", pady=4)
        ttk.Label(frm, text="备份间隔（分钟）：", font=big).grid(
            row=1, column=0, sticky="w", pady=4)
        self.interval_var = tk.IntVar(value=st["interval_minutes"])
        ttk.Spinbox(frm, from_=1, to=1440, textvariable=self.interval_var,
                    width=8).grid(row=1, column=1, sticky="w")
        self.status = ttk.Label(frm, text=f"上次备份：{st['last_backup'] or '（还没备份过）'}",
                                foreground=theme.FG_2)
        self.status.grid(row=2, column=0, columnspan=3, sticky="w", pady=4)
        btns = ttk.Frame(frm)
        btns.grid(row=3, column=0, columnspan=3, pady=(4, 0))
        ttk.Button(btns, text="保存", command=self._save).pack(
            side="left", padx=6)
        ttk.Button(btns, text="立即备份一次", command=self._backup_now).pack(
            side="left", padx=6)
        ttk.Button(btns, text="关闭", command=self.destroy).pack(
            side="left", padx=6)

    def _save(self):
        try:
            iv = max(1, int(self.interval_var.get()))
        except Exception:
            iv = 60
        self.pdb.set_backup_settings(self.enabled_var.get(), iv)
        self.status.config(text="已保存（后台线程每 30 秒检查一次，到点自动备份）")

    def _backup_now(self):
        out = self.pdb.do_backup()
        if out:
            self.status.config(text=f"已备份 → {os.path.basename(out)}")
        else:
            self.status.config(text="备份失败（看日志/目录权限）")


class _ManualScoreDialog(tk.Toplevel):
    """手动改分/补录（v1.24.0 第 1 条）：学生+科目+维度打 1~5 分，
    存 evaluations（source='教师手动'）。改分=写一条新流水（画像按时间
    聚合即时生效）；没评过的维度直接打分即补录。"""

    def __init__(self, parent):
        super().__init__(parent)
        self.title("学情画像 · 手动改分 / 补录")
        self.resizable(False, False)
        self.transient(parent)
        from . import portrait_db
        self.pdb = portrait_db
        big = ("Microsoft YaHei", 11)
        frm = ttk.Frame(self)
        frm.pack(padx=14, pady=10)

        ttk.Label(frm, text="学生（输入学号/姓名可过滤）：",
                  font=big).grid(row=0, column=0, columnspan=2, sticky="w")
        self.stu_var = tk.StringVar()
        self.stu_cb = ttk.Combobox(frm, textvariable=self.stu_var,
                                   width=34, font=big)
        self.stu_cb.grid(row=1, column=0, columnspan=2, sticky="w", pady=(0, 6))
        try:
            self._all_students = portrait_db.list_students()
        except Exception:
            self._all_students = []
        self.stu_cb["values"] = [f"{no} {nm}（{cls}）" if cls else f"{no} {nm}"
                                 for no, nm, cls in self._all_students]
        self.stu_cb.bind("<KeyRelease>", self._on_stu_key)

        ttk.Label(frm, text="科目：", font=big).grid(
            row=2, column=0, sticky="w")
        subj = (parent.app.subject_name
                if getattr(parent, "app", None)
                and parent.app.subject_name != "未分科" else "数学")
        self.subj_var = tk.StringVar(value=subj)
        self.subj_cb = ttk.Combobox(frm, textvariable=self.subj_var,
                                    width=16, font=big)
        self.subj_cb.grid(row=2, column=1, sticky="w")
        try:
            used = set(portrait_db.evaluation_subjects())
        except Exception:
            used = set()
        used |= {s for s in SUBJECT_PRESETS if s != "未分科"}
        self.subj_cb["values"] = sorted(used)
        self.subj_cb.bind("<<ComboboxSelected>>", lambda e: self._fill_dims())

        ttk.Label(frm, text="维度：", font=big).grid(
            row=3, column=0, sticky="w")
        self.dim_var = tk.StringVar()
        self.dim_cb = ttk.Combobox(frm, textvariable=self.dim_var,
                                   width=30, font=big, state="readonly")
        self.dim_cb.grid(row=3, column=1, sticky="w")
        self._fill_dims()

        ttk.Label(frm, text="分数（1~5）：", font=big).grid(
            row=4, column=0, sticky="w")
        self.score_var = tk.IntVar(value=3)
        ttk.Spinbox(frm, from_=1, to=5, textvariable=self.score_var,
                    width=6, font=big).grid(row=4, column=1, sticky="w")

        ttk.Label(frm, text="备注（可空）：", font=big).grid(
            row=5, column=0, sticky="w")
        self.note_var = tk.StringVar()
        ttk.Entry(frm, textvariable=self.note_var, width=28).grid(
            row=5, column=1, sticky="w")

        self.info = ttk.Label(frm, text="选好学生/科目/维度后这里显示已有分数",
                              foreground=theme.FG_2, wraplength=380)
        self.info.grid(row=6, column=0, columnspan=2, sticky="w", pady=(6, 2))
        for w in (self.stu_cb, self.subj_cb, self.dim_cb, self.score_var):
            if isinstance(w, ttk.Combobox):
                w.bind("<<ComboboxSelected>>", lambda e: self._show_history())
            else:
                w.trace_add("write", lambda *_: self._show_history())
        self.stu_cb.bind("<KeyRelease>", self._on_stu_key)

        btns = ttk.Frame(frm)
        btns.grid(row=7, column=0, columnspan=2, pady=(6, 0))
        ttk.Button(btns, text="保存", command=self._save).pack(
            side="left", padx=6)
        ttk.Button(btns, text="关闭", command=self.destroy).pack(
            side="left", padx=6)

    def _on_stu_key(self, _evt=None):
        self._filter_students()
        self._show_history()

    def _filter_students(self, _evt=None):
        kw = self.stu_var.get().strip()
        if not kw:
            vals = [f"{no} {nm}（{cls}）" if cls else f"{no} {nm}"
                    for no, nm, cls in self._all_students]
        else:
            vals = [f"{no} {nm}（{cls}）" if cls else f"{no} {nm}"
                    for no, nm, cls in self._all_students
                    if kw in no or kw in nm or kw in cls]
        self.stu_cb["values"] = vals[:200]

    def _fill_dims(self):
        from . import portrait_db
        try:
            rows = portrait_db.dimension_tuples()
            dims = portrait_db.dimensions_for_subject(self.subj_var.get(),
                                                      all_dims=rows)
        except Exception:
            dims = []
        self.dim_cb["values"] = dims
        if dims and self.dim_var.get() not in dims:
            self.dim_var.set(dims[0])

    def _student_no(self):
        v = self.stu_var.get().strip()
        return v.split(" ", 1)[0] if v else ""

    def _show_history(self):
        no, subj, dim = self._student_no(), self.subj_var.get(), self.dim_var.get()
        if not (no and subj and dim):
            return
        try:
            hist = self.pdb.manual_dimension_history(no, subj, dim)
        except Exception:
            hist = []
        if not hist:
            self.info.config(text=f"{dim}：还没有记录，直接打分即为补录")
        else:
            h = hist[0]
            self.info.config(text=f"{dim}：已有 {len(hist)} 条，最近 "
                                  f"{h['score']} 分（{h['source']}，"
                                  f"{h['created_at']}）")

    def _save(self):
        no, subj, dim = self._student_no(), self.subj_var.get(), self.dim_var.get()
        if not no or not subj or not dim:
            messagebox.showwarning("缺条件", "请先选好学生、科目和维度", parent=self)
            return
        try:
            sc = int(self.score_var.get())
        except Exception:
            sc = 0
        if not 1 <= sc <= 5:
            messagebox.showwarning("分数", "分数必须是 1~5", parent=self)
            return
        try:
            self.pdb.record_manual_dimension(
                no, subj, dim, sc,
                source_detail=self.note_var.get().strip() or "教师手动")
        except Exception as e:
            messagebox.showerror("保存失败", str(e), parent=self)
            return
        self.info.config(text=f"已保存：{no} {subj} {dim} = {sc} 分"
                             "（画像按时间聚合，重新生成即可看到）")
        win = self.master
        refresh = getattr(win, "_refresh_after_data_change", None)
        if refresh:
            refresh()


class _KnowledgePicker(tk.Toplevel):
    """知识点选择器（v1.24.0）：按科目+关键字搜学科网知识点分类，
    双击行或点「确定」返回 (编号, 名称)。"""

    def __init__(self, parent, default_subject=""):
        super().__init__(parent)
        self.title("选择知识点（搜索学科网知识点分类）")
        self.geometry("560x460")
        self.transient(parent)
        self.result = None
        from . import portrait_db
        self.pdb = portrait_db
        big = ("Microsoft YaHei", 11)
        top = ttk.Frame(self)
        top.pack(fill="x", padx=8, pady=6)
        ttk.Label(top, text="科目：", font=big).pack(side="left")
        self.subj_var = tk.StringVar(value="全部")
        try:
            subjects = portrait_db.knowledge_subjects()
        except Exception:
            subjects = []
        init = "全部"
        if default_subject and default_subject != "全部":
            for s in subjects:
                if default_subject in s:        # 物理 → 初中物理/高中物理
                    init = s
                    break
        self.subj_var.set(init)
        self.subj_cb = ttk.Combobox(top, textvariable=self.subj_var,
                                    values=["全部"] + subjects,
                                    state="readonly", width=14, font=big)
        self.subj_cb.pack(side="left", padx=(2, 10))
        self.subj_cb.bind("<<ComboboxSelected>>", lambda e: self._search())
        self.kw_var = tk.StringVar()
        ttk.Entry(top, textvariable=self.kw_var, width=16).pack(side="left")
        self.kw_var.trace_add("write", lambda *_: self._search())
        ttk.Button(top, text="搜索", command=self._search).pack(
            side="left", padx=4)

        cols = ("科目", "编号", "名称")
        self.tree = ttk.Treeview(self, columns=cols, show="headings", height=16)
        for c, w in zip(cols, (110, 110, 300)):
            self.tree.heading(c, text=c)
            self.tree.column(c, width=w, anchor="w")
        self.tree.pack(fill="both", expand=True, padx=8, pady=4)
        self.tree.bind("<Double-1>", lambda e: self._ok())

        btns = ttk.Frame(self)
        btns.pack(pady=6)
        ttk.Button(btns, text="确定", command=self._ok).pack(
            side="left", padx=8, ipadx=12)
        ttk.Button(btns, text="取消", command=self.destroy).pack(
            side="left", padx=8, ipadx=12)
        self._search()

    def _search(self):
        self.tree.delete(*self.tree.get_children())
        subj = self.subj_var.get()
        try:
            rows = self.pdb.search_knowledge_points(
                self.kw_var.get().strip(), "" if subj == "全部" else subj)
        except Exception:
            rows = []
        for s, code, name in rows:
            self.tree.insert("", "end", values=(s, code, name))

    def _ok(self):
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("选择知识点", "先在列表里点一行（可输入关键字过滤）",
                                parent=self)
            return
        _s, code, name = self.tree.item(sel[0], "values")
        self.result = (code, name)
        self.destroy()


class _QuestionEntryDialog(tk.Toplevel):
    """题目录入（v1.24.0 第 2 条，甜瓜式截图录入）：题目+答案解析支持
    Markdown 文字 + $LaTeX$ 公式，旁边预览区实时渲染成印刷体（分数上下叠、
    根号上划线、上下标升降）；常用公式按钮一键插入光标处；截图可从文件选
    或直接粘贴剪贴板；知识点从学科网分类里选，落 questions 表。"""

    def __init__(self, parent):
        super().__init__(parent)
        self.title("题目录入（截图 + Markdown/LaTeX，AI 打分自动挂靠知识点）")
        self.geometry("1000x760")
        self.transient(parent)
        from . import portrait_db
        self.pdb = portrait_db
        self.kp = None                 # (code, name)
        self.image_path = ""
        self._photo_ref = None
        self._focus_text = None
        self._fonts = {}
        big = ("Microsoft YaHei", 11)

        left = ttk.Frame(self)
        left.pack(side="left", fill="both", expand=True, padx=6, pady=6)
        # 科目 / 答题区
        r0 = ttk.Frame(left)
        r0.pack(fill="x", pady=2)
        ttk.Label(r0, text="科目：", font=big).pack(side="left")
        subj = (parent.app.subject_name
                if getattr(parent, "app", None)
                and parent.app.subject_name != "未分科" else "数学")
        self.subj_var = tk.StringVar(value=subj)
        try:
            used = set(portrait_db.evaluation_subjects())
        except Exception:
            used = set()
        used |= {s for s in SUBJECT_PRESETS if s != "未分科"}
        self.subj_cb = ttk.Combobox(r0, textvariable=self.subj_var,
                                    values=sorted(used), width=12, font=big)
        self.subj_cb.pack(side="left", padx=(2, 12))
        ttk.Label(r0, text="答题区/题号：", font=big).pack(side="left")
        regions = ((getattr(parent, "app", None) and parent.app.template
                    or {}).get("essay_regions") or {})
        self.region_var = tk.StringVar(
            value=list(regions)[0] if regions else "主观1")
        self.region_cb = ttk.Combobox(
            r0, textvariable=self.region_var, width=10, font=big,
            values=list(regions) + ["题1", "题2", "题3", "题4", "题5"])
        self.region_cb.pack(side="left")
        # 截图
        r1 = ttk.Frame(left)
        r1.pack(fill="x", pady=2)
        ttk.Button(r1, text="选择题目截图…", command=self._pick_image).pack(
            side="left", padx=(0, 6))
        ttk.Button(r1, text="粘贴剪贴板截图", command=self._paste_image).pack(
            side="left", padx=(0, 6))
        self.img_lbl = ttk.Label(r1, text="（截图可选；文字公式在下面输入）",
                                 foreground=theme.FG_2, wraplength=300)
        self.img_lbl.pack(side="left")
        # 题目文字
        ttk.Label(left, text="题目（Markdown 文字，公式用 $ $ 包裹 LaTeX）",
                  font=big).pack(anchor="w", pady=(6, 0))
        self.title_text = tk.Text(left, height=6, font=("Consolas", 11))
        self.title_text.pack(fill="x")
        # 常用公式按钮
        frow = ttk.Frame(left)
        frow.pack(fill="x", pady=3)
        ttk.Label(frow, text="常用公式：").pack(side="left")
        for label, snippet in FORMULA_BUTTONS:
            ttk.Button(frow, text=label, width=4,
                       command=lambda s=snippet: self._insert_formula(s)).pack(
                side="left", padx=1)
        # 解析文字
        ttk.Label(left, text="答案解析（含考察知识点说明，公式同样 $ $ 包裹）",
                  font=big).pack(anchor="w", pady=(6, 0))
        self.answer_text = tk.Text(left, height=7, font=("Consolas", 11))
        self.answer_text.pack(fill="x")
        for t in (self.title_text, self.answer_text):
            t.bind("<FocusIn>", lambda e, t=t: setattr(self, "_focus_text", t))
            t.bind("<KeyRelease>", lambda e: self._preview())
        self._focus_text = self.title_text
        # 知识点
        krow = ttk.Frame(left)
        krow.pack(fill="x", pady=4)
        ttk.Label(krow, text="挂靠知识点：", font=big).pack(side="left")
        ttk.Button(krow, text="选择知识点…", command=self._pick_kp).pack(
            side="left", padx=4)
        self.kp_lbl = ttk.Label(krow, text="（必选：AI 打分时把维度分挂到它名下）",
                                foreground=theme.FG_2, wraplength=300)
        self.kp_lbl.pack(side="left")
        # 按钮
        brow = ttk.Frame(left)
        brow.pack(fill="x", pady=4)
        ttk.Button(brow, text="保存入库", command=self._save).pack(
            side="left", padx=6, ipadx=10)
        ttk.Button(brow, text="清空", command=self._clear).pack(
            side="left", padx=6)
        ttk.Button(brow, text="关闭", command=self.destroy).pack(
            side="left", padx=6)

        # 预览区
        right = ttk.LabelFrame(self, text="预览（公式实时渲染成印刷体，跟原题对得上就行）")
        right.pack(side="left", fill="both", expand=True, padx=6, pady=6)
        self.canvas = tk.Canvas(right, bg="white", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        sb = ttk.Scrollbar(right, orient="vertical", command=self.canvas.yview)
        sb.pack(side="right", fill="y")
        self.canvas.configure(yscrollcommand=sb.set)
        self._last_cw = 0
        self.canvas.bind("<Configure>", self._on_conf)
        self.title_text.insert(
            "1.0", "## 题目\n例：已知力 $F=\\frac{m \\times v^{2}}{r}$，"
            "求向心加速度 $a$。（在下面接着写题干）\n")
        self.answer_text.insert(
            "1.0", "## 解析\n$\\sqrt{a^{2}+b^{2}}$ 由牛顿第二定律 $F=ma$，"
            "代入 $a=\\frac{F}{m}$ 得……\n考察知识点：见右侧「挂靠知识点」。\n")
        self._preview()

    # ---- 字宽测量（预览排版用） ----
    def _measure(self, txt, size):
        import tkinter.font as tkfont
        f = self._fonts.get(size)
        if f is None:
            f = tkfont.Font(family="Microsoft YaHei", size=int(size))
            self._fonts[size] = f
        return f.measure(txt)

    def _on_conf(self, evt):
        """窗口铺开/拉伸后按实际宽度重排预览（首绘时画布还是 1px 宽）。"""
        if abs(evt.width - self._last_cw) > 40:
            self._last_cw = evt.width
            self._preview()

    # ---- 截图 ----
    def _qdir(self):
        from . import portrait_db
        base = os.path.dirname(os.path.abspath(portrait_db.default_db_path()))
        qdir = os.path.join(base, "questions")
        os.makedirs(qdir, exist_ok=True)
        return qdir

    def _pick_image(self):
        path = filedialog.askopenfilename(
            parent=self, title="选择题目截图",
            filetypes=[("图片", "*.png *.jpg *.jpeg *.bmp"),
                       ("所有文件", "*.*")])
        if not path:
            return
        try:
            import shutil
            stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            ext = os.path.splitext(path)[1].lower() or ".png"
            dst = os.path.join(self._qdir(), f"题目_{stamp}{ext}")
            shutil.copy(path, dst)
            self.image_path = dst
            self.img_lbl.config(text=os.path.basename(dst))
            self._preview()
        except Exception as e:
            messagebox.showerror("截图", f"复制截图失败：{e}", parent=self)

    def _paste_image(self):
        try:
            from PIL import ImageGrab
            img = ImageGrab.grabclipboard()
            if img is None:
                messagebox.showinfo("粘贴截图",
                                    "剪贴板里没有图片（先用截图工具截一张）",
                                    parent=self)
                return
            stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            dst = os.path.join(self._qdir(), f"题目_{stamp}.png")
            img.save(dst)
            self.image_path = dst
            self.img_lbl.config(text=os.path.basename(dst))
            self._preview()
        except Exception as e:
            messagebox.showerror("粘贴截图", f"读取剪贴板失败：{e}", parent=self)

    # ---- 知识点 ----
    def _pick_kp(self):
        dlg = _KnowledgePicker(self, default_subject=self.subj_var.get())
        self.wait_window(dlg)
        if dlg.result:
            self.kp = dlg.result
            self.kp_lbl.config(text=f"已选：{dlg.result[1]}（{dlg.result[0]}）")

    # ---- 公式插入 ----
    def _insert_formula(self, snippet):
        t = self._focus_text or self.title_text
        t.focus_set()
        pos = t.index("insert")
        t.insert(pos, snippet)
        # 光标挪进第一个空花括号（\frac{}{} → 落在分子里）
        import re as _re
        m = _re.search(r"\{\}", snippet)
        if m:
            t.mark_set("insert", f"{pos}+{m.start() + 1}c")
        self._preview()

    # ---- 预览 ----
    def _preview(self):
        cv = self.canvas
        cv.delete("all")
        y = 16.0
        title = self.title_text.get("1.0", "end").strip("\n")
        answer = self.answer_text.get("1.0", "end").strip("\n")
        if not (title or answer or self.image_path):
            cv.create_text(240, 60, text="（左边输入题目/解析，这里实时预览）",
                           fill=theme.FG_3, font=("Microsoft YaHei", 12))
            return
        cw = max(300, cv.winfo_width() - 20)
        if title:
            y += draw_rich_text(cv, 12, y, cw, title, self._measure, size=14) + 10
        if answer:
            y += draw_rich_text(cv, 12, y, cw, answer, self._measure, size=13) + 10
        if self.image_path and os.path.exists(self.image_path):
            try:
                from PIL import Image, ImageTk
                img = Image.open(self.image_path)
                if img.mode not in ("RGB", "L"):
                    img = img.convert("RGB")
                scale = min(1.0, (cw - 8) / img.width)
                if scale < 1.0:
                    img = img.resize((max(1, int(img.width * scale)),
                                      max(1, int(img.height * scale))))
                self._photo_ref = ImageTk.PhotoImage(img)
                cv.create_image(12, y + 4, image=self._photo_ref, anchor="nw")
                y += img.height + 12
            except Exception:
                cv.create_text(12, y, text=f"（截图预览失败：{self.image_path}）",
                               anchor="w", fill=theme.FG_3)
        cv.configure(scrollregion=(0, 0, cw, max(y, 400)))

    # ---- 保存 ----
    def _save(self):
        subj = self.subj_var.get().strip()
        title = self.title_text.get("1.0", "end").strip()
        answer = self.answer_text.get("1.0", "end").strip()
        if not self.kp:
            messagebox.showwarning("缺知识点",
                                   "请先「选择知识点」——AI 打分时把维度分挂到它名下",
                                   parent=self)
            return
        if not (title.strip() or answer.strip() or self.image_path):
            messagebox.showwarning("缺内容", "题目/解析/截图至少填一样", parent=self)
            return
        try:
            code, name = self.kp
            qid = self.pdb.add_question(
                subj, self.region_var.get().strip(), title, answer,
                code, name, self.image_path)
        except Exception as e:
            messagebox.showerror("保存失败", str(e), parent=self)
            return
        messagebox.showinfo(
            "已入库", f"题目已保存（编号 {qid}）。\n下次「智能阅主观题」扫卡时，"
            f"AI 会把维度分挂到「{name}」名下，\n知识点画像即可出数。", parent=self)
        self._clear()

    def _clear(self):
        self.title_text.delete("1.0", "end")
        self.answer_text.delete("1.0", "end")
        self.image_path = ""
        self.kp = None
        self.img_lbl.config(text="（截图可选；文字公式在下面输入）")
        self.kp_lbl.config(text="（必选：AI 打分时把维度分挂到它名下）")
        self._preview()


class _MergeDialog(tk.Toplevel):
    """合并学情文件（v1.24.0 第 3 条）：选外部 Excel/CSV（本软件导出的
    评价明细格式，或同列名的表）→ 合并进当前 portrait.db；按
    学生+科目+维度+日期+分数完全相同判重跳过（重复导入同一文件不翻倍）。"""

    def __init__(self, parent):
        super().__init__(parent)
        self.title("合并学情文件（Excel/CSV → 画像数据库）")
        self.geometry("640x420")
        self.transient(parent)
        self.win = parent          # PortraitWindow（合并后刷新下拉）
        self.files = []
        big = ("Microsoft YaHei", 11)
        frm = ttk.Frame(self)
        frm.pack(fill="both", expand=True, padx=10, pady=8)
        r = ttk.Frame(frm)
        r.pack(fill="x", pady=4)
        ttk.Button(r, text="选择文件…（可多选 Excel/CSV）",
                   command=self._pick).pack(side="left", padx=4)
        ttk.Button(r, text="开始合并", command=self._merge).pack(
            side="left", padx=8, ipadx=8)
        self.file_lbl = ttk.Label(frm, text="还没选文件", font=big,
                                  foreground=theme.FG_2, wraplength=560)
        self.file_lbl.pack(fill="x", pady=4)
        ttk.Label(frm, text="支持的列（本软件「导出Excel」的评价明细直接可用）：\n"
                            "时间、学号（考号）、姓名、班级、年级、科目、维度、"
                            "分（1-5）、知识点编号、来源、备注",
                  foreground=theme.FG_2, wraplength=560).pack(fill="x")
        self.log = tk.Text(frm, height=12, state="disabled",
                           font=("Microsoft YaHei", 10))
        self.log.pack(fill="both", expand=True, pady=6)

    def _say(self, msg):
        self.log.config(state="normal")
        self.log.insert("end", msg + "\n")
        self.log.see("end")
        self.log.config(state="disabled")
        self.update_idletasks()

    def _pick(self):
        paths = filedialog.askopenfilenames(
            parent=self, title="选择学情文件（可多选）",
            filetypes=[("学情文件", "*.xlsx *.csv"), ("所有文件", "*.*")])
        if not paths:
            return
        self.files = list(paths)
        self.file_lbl.config(text="\n".join(os.path.basename(p) for p in self.files))

    def _merge(self):
        from . import portrait_db
        if not self.files:
            messagebox.showinfo("合并学情文件", "先「选择文件…」", parent=self)
            return
        tot = {"imported": 0, "skipped": 0, "students": 0}
        for p in self.files:
            self._say(f"— {os.path.basename(p)}")
            try:
                rows, bad = portrait_db.parse_evaluations_file(p)
            except Exception as e:
                self._say(f"  ✗ 读取失败：{e}")
                continue
            self._say(f"  解析 {len(rows)} 条记录"
                      + (f"（另有 {bad} 行学号/维度/分数不全，已跳过）" if bad else ""))
            try:
                r = portrait_db.merge_evaluations(rows)
            except Exception as e:
                self._say(f"  ✗ 合并失败：{e}")
                continue
            for k in tot:
                tot[k] += r[k]
            self._say(f"  ✓ 导入 {r['imported']} 条 / 跳过重复 "
                      f"{r['skipped']} 条 / 新增学生 {r['students']} 人")
        self._say(f"== 完成：共导入 {tot['imported']} 条，跳过重复 "
                  f"{tot['skipped']} 条，新增学生 {tot['students']} 人 ==")
        messagebox.showinfo(
            "合并完成", f"导入 {tot['imported']} 条 / 跳过重复 {tot['skipped']} 条\n"
            f"新增学生 {tot['students']} 人。\n回画像窗口点「生成画像」即可看到合并数据。",
            parent=self)
        refresh = getattr(self.win, "_refresh_after_data_change", None)
        if refresh:
            refresh()


class _DimensionManageDialog(tk.Toplevel):
    """维度清单维护（v1.24.0 第 3 条）：查看/新增/改名/改层级/删除维度。
    改完 dimensions 表立即生效（AI 打分清单、手动改分下拉、画像聚合都读它）；
    有历史记录的维度删除=隐藏（is_active=0），历史数据保留。"""

    def __init__(self, parent):
        super().__init__(parent)
        self.title("维度清单维护（通用 / 理科专属 / 文科专属）")
        self.geometry("640x460")
        self.transient(parent)
        from . import portrait_db
        self.pdb = portrait_db
        self.win = parent
        big = ("Microsoft YaHei", 11)
        # 新增行
        add = ttk.Frame(self)
        add.pack(fill="x", padx=10, pady=6)
        ttk.Label(add, text="新增维度：", font=big).pack(side="left")
        self.name_var = tk.StringVar()
        ttk.Entry(add, textvariable=self.name_var, width=22).pack(
            side="left", padx=4)
        self.layer_var = tk.StringVar(value="通用")
        ttk.Combobox(add, textvariable=self.layer_var,
                     values=list(portrait_db.VALID_LAYERS), state="readonly",
                     width=9, font=big).pack(side="left", padx=4)
        ttk.Button(add, text="添加", command=self._add).pack(
            side="left", padx=6)

        cols = ("层级", "维度名", "适用", "记录数", "状态")
        wrapf = ttk.Frame(self)
        wrapf.pack(fill="both", expand=True, padx=10, pady=4)
        self.tree = ttk.Treeview(wrapf, columns=cols, show="headings")
        for c, w in zip(cols, (90, 240, 60, 60, 60)):
            self.tree.heading(c, text=c)
            self.tree.column(c, width=w, anchor="w")
        self.tree.column("记录数", anchor="center")
        self.tree.column("状态", anchor="center")
        sb = ttk.Scrollbar(wrapf, orient="vertical", command=self.tree.yview)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.configure(yscrollcommand=sb.set)

        btns = ttk.Frame(self)
        btns.pack(pady=6)
        ttk.Button(btns, text="改名", command=self._rename).pack(
            side="left", padx=6)
        ttk.Button(btns, text="改层级", command=self._relayer).pack(
            side="left", padx=6)
        ttk.Button(btns, text="删除", command=self._delete).pack(
            side="left", padx=6)
        ttk.Button(btns, text="关闭", command=self.destroy).pack(
            side="left", padx=6)
        self.status = ttk.Label(self, text="", foreground=theme.FG_2)
        self.status.pack(pady=2)
        self._reload()

    def _reload(self):
        self.tree.delete(*self.tree.get_children())
        try:
            rows = self.pdb.list_dimensions()
        except Exception as e:
            messagebox.showerror("读取失败", str(e), parent=self)
            return
        for d in rows:
            self.tree.insert("", "end", iid=str(d["id"]),
                             values=(d["layer"], d["name"], d["subject"],
                                     d["n_evals"],
                                     "生效" if d["is_active"] else "已隐藏"))

    def _sel(self):
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("维度维护", "先在列表里点一个维度", parent=self)
            return None
        return int(sel[0])

    def _add(self):
        try:
            self.pdb.add_dimension(self.name_var.get(), self.layer_var.get())
        except ValueError as e:
            messagebox.showwarning("新增维度", str(e), parent=self)
            return
        self.name_var.set("")
        self.status.config(text="已添加（AI 打分清单 / 手动改分下拉 / 画像即时生效）")
        self._reload()
        self._refresh_win()

    def _rename(self):
        did = self._sel()
        if did is None:
            return
        cur = self.tree.item(str(did), "values")[1]
        nm = simpledialog.askstring("改维度名", "新的维度名：", initialvalue=cur,
                                    parent=self)
        if not nm:
            return
        try:
            self.pdb.rename_dimension(did, nm)
        except ValueError as e:
            messagebox.showwarning("改名", str(e), parent=self)
            return
        self.status.config(text=f"已改名 → {nm}（历史记录跟着新名出数）")
        self._reload()
        self._refresh_win()

    def _relayer(self):
        did = self._sel()
        if did is None:
            return
        cur = self.tree.item(str(did), "values")[0]
        layer = simpledialog.askstring(
            "改层级", "层级（通用 / 理科专属 / 文科专属）：",
            initialvalue=cur, parent=self)
        if not layer:
            return
        try:
            self.pdb.set_dimension_layer(did, layer.strip())
        except ValueError as e:
            messagebox.showwarning("改层级", str(e), parent=self)
            return
        self.status.config(text=f"已改为「{layer.strip()}」")
        self._reload()
        self._refresh_win()

    def _delete(self):
        did = self._sel()
        if did is None:
            return
        vals = self.tree.item(str(did), "values")
        if not messagebox.askyesno("删除维度",
                                   f"确定删除「{vals[1]}」吗？", parent=self):
            return
        how = self.pdb.delete_dimension(did)
        if how == "soft":
            self.status.config(text="该维度有历史评价：已隐藏（历史数据保留可查）")
        else:
            self.status.config(text="已删除（无历史记录）")
        self._reload()
        self._refresh_win()

    def _refresh_win(self):
        refresh = getattr(self.win, "_refresh_after_data_change", None)
        if refresh:
            refresh()


class _ImageViewer(tk.Toplevel):
    """扫描原图预览窗口：滚轮缩放、拖动平移、上一张/下一张、打开所在文件夹。
    v1.30.5：传 host（主窗口）时提供「改学号 / 删除本图」入口——按钮 +
    画布右键菜单，走成绩表同款对话框与落库链路（_fix_student_no /
    _delete_card）。v2.4.0 按用户要求撤掉「改分数」按钮（改分走成绩表
    双击），标题栏在「扫描原图预览」后显示识别到的学号与姓名。"""

    def __init__(self, parent, paths, index=0, host=None):
        super().__init__(parent)
        self._ident = ""             # 标题栏显示的 学号/姓名
        self.title("扫描原图预览（滚轮缩放，拖动平移，←/→ 翻页）")
        self.geometry("1024x760")
        self.paths = list(paths)
        self.idx = max(0, min(index, len(self.paths) - 1))
        self.host = host
        self.zoom = 0.0            # 0 = 适应窗口
        self.off = [0, 0]
        self._pil = None
        self._photo = None
        self._drag = None
        self._img_id = None
        self._rot180 = False       # v1.31.0 预览旋转 180°（仅显示，不改存档）
        # v1.31.0：窗口关闭时清掉 host 的单例引用，下次再开能新建
        if host is not None:
            self.bind("<Destroy>", lambda _e: self._on_destroy())

        top = ttk.Frame(self)
        top.pack(fill="x")
        ttk.Button(top, text="◀ 上一张", command=self.prev_page).pack(
            side="left", padx=4, pady=4)
        ttk.Button(top, text="下一张 ▶", command=self.next_page).pack(side="left")
        if host is not None:
            # v2.4.0（用户要求）：改学号做成常驻按钮放左侧——别让人右键找
            ttk.Button(top, text="改学号…", command=self.fix_student_no).pack(
                side="left", padx=(12, 4))
        ttk.Button(top, text="适应窗口", command=self.fit_window).pack(
            side="left", padx=4)
        ttk.Button(top, text="100%", command=lambda: self.set_zoom(1.0)).pack(
            side="left")
        ttk.Button(top, text="旋转180°", command=self.rotate_180).pack(
            side="left", padx=4)   # v1.31.0 仅旋转显示，不改存档
        if host is not None:
            ttk.Button(top, text="删除本图…", command=self.delete_card).pack(
                side="right", padx=4)
        ttk.Button(top, text="打开所在文件夹", command=self.open_folder).pack(
            side="right", padx=4)
        # v2.4.0（用户反馈「显示不全」）：信息行单独占第二行——此前挤在
        # 按钮行中间，文件名一长就把右侧「删除本图/打开所在文件夹」挤出窗口
        self.info = ttk.Label(self, text="", anchor="w")
        self.info.pack(fill="x", padx=10, pady=(0, 4))

        self.canvas = tk.Canvas(self, bg=theme.VIEWER_BG, highlightthickness=0,
                                takefocus=1)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self.canvas.bind("<Button-4>", self._on_wheel)
        self.canvas.bind("<Button-5>", self._on_wheel)
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        # 键盘翻页：只绑窗口层（bindtags 会把子控件的事件带上来；
        # 若同时在画布上绑定会一次触发两次、一跳两页）
        self.bind("<Left>", lambda _e: self.prev_page())
        self.bind("<Right>", lambda _e: self.next_page())
        self.bind("<Configure>", self._on_configure)
        # 打开即适应窗口（v1.13.0）：首图加载时画布还没完成布局（1×1），
        # fit 只能按 200×200 最小值算 → 图缩在左上角，要手点"适应窗口"。
        # 等首个带实际尺寸的 <Configure> 事件再做一次适应，只触发一次；
        # 翻页走 _load()→fit_window() 的既有路径，不受影响。
        self._fit_pending = True
        # v1.30.5：画布右键 → 改学号/改分（与成绩表链路一致）
        self.canvas.bind("<Button-3>", self._on_popup)
        self._load()

    # ---- v1.31.0 单例复用 / 旋转 / 销毁 ----
    def _on_destroy(self):
        """窗口关闭时清掉 host 里的单例引用，避免持有已销毁 Toplevel。"""
        if self.host is not None and getattr(self.host, "_image_viewer", None) is self:
            self.host._image_viewer = None

    def show_pages(self, paths, index=0):
        """复用本窗口切换到新的一批图（不新建 Toplevel，防多窗口卡死）。"""
        self.paths = list(paths)
        self.idx = max(0, min(index, len(self.paths) - 1))
        self._load()

    def rotate_180(self):
        """把当前图旋转 180° 显示（仅视觉，翻页/重开复位，不改磁盘文件）。
        倒着扫描的卡用它在预览里正过来看，配合识别端的自动翻身。"""
        self._rot180 = not self._rot180
        self._load()

    # ---- 改学号 / 删除本图（v1.30.5，host 提供时启用） ----
    def _card_idx(self):
        """当前图 → 主窗口 omr_results 下标；无 host 或找不到返回 None。"""
        if self.host is None:
            return None
        return self.host._viewer_card_idx(self.paths[self.idx])

    def _apply_info(self):
        """把「页码/文件名」+「主观分」+缩放比例拼到顶栏中间那一行。
        v2.4.0：学号/姓名只在标题栏显示（用户要求）；缩放比例也走这里——
        此前 _render 直接覆写整行文本，会把信息冲掉。"""
        parts = [getattr(self, "_base_info", ""),
                 getattr(self, "_card_info", "")]
        z = getattr(self, "zoom", 0) or 0
        if z:
            parts.append(f"{int(z * 100)}%")
        self.info.config(text="　".join(p for p in parts if p))

    def _apply_title(self):
        """标题栏：扫描原图预览 · 学号:xxx 姓名:yyy（缩放/翻页提示保留）。"""
        ident = getattr(self, "_ident", "")
        self.title("扫描原图预览" + (f" · {ident}" if ident else "")
                   + "（滚轮缩放，拖动平移，←/→ 翻页）")

    def _refresh_card_info(self):
        """刷新标题栏与顶栏中间信息（翻页、改学号都走这里）。

        v2.4.0（用户要求）：「考号+姓名」只在窗口标题栏显示，顶栏中间那行
        不再重复（只留页码/文件名/主观分/缩放）。名单没导入时退回成绩行
        姓名；都找不到显示「姓名:—」。整行每次重建，改一次学号不会重复堆叠。"""
        self._card_info = ""
        self._ident = ""
        if self.host is not None:
            i = self._card_idx()
            results = self.host.omr_results or []
            if i is not None and i < len(results):
                res = results[i] or {}
                no = str(res.get("student_no") or "")
                name = ""
                roster = getattr(self.host, "roster", None)
                rows = getattr(roster, "rows", None) or {}
                info = rows.get(no) or {}
                name = str(info.get("姓名") or "")
                if not name:
                    for st in (getattr(self.host, "students", None) or []):
                        if str(st.get("考号") or "") == no:
                            name = str(st.get("姓名") or "")
                            break
                subs = res.get("sub_scores") or {}
                sub_txt = "；".join(
                    f"{k}=" + ("—" if v is None else f"{v:g}")
                    for k, v in subs.items()) if subs else ""
                # 学号/姓名只进标题栏；中间行留主观分（有才显示）
                self._card_info = sub_txt
                self._ident = f"学号:{no or '空'} 姓名:{name or '—'}"
        self._apply_info()
        self._apply_title()

    def fix_student_no(self):
        """改学号：与成绩表右键「查看原图 / 改考号」同款对话框与落库。"""
        i = self._card_idx()
        if i is None:
            messagebox.showinfo(
                "提示", "这张图没有对应的识别记录（可能是未识别的页），"
                        "无法改学号。", parent=self)
            return
        self.host._fix_student_no(i)
        self._refresh_card_info()

    def delete_card(self):
        """删除本图录入数据（v1.30.9）：host._delete_card（确认+重算+落盘）
        成功后关窗——记录已删，图片仍留在存档文件夹。"""
        i = self._card_idx()
        if i is None:
            messagebox.showinfo(
                "提示", "这张图没有对应的识别记录（可能是未识别的页），"
                        "无法删除。", parent=self)
            return
        if self.host._delete_card(i):
            self.destroy()

    def _on_popup(self, event):
        if self.host is None:
            return
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(label="改学号…", command=self.fix_student_no)
        menu.add_command(label="删除本图…", command=self.delete_card)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    # ---- 翻页 ----
    def prev_page(self):
        if self.idx > 0:
            self.idx -= 1
            self._load()

    def next_page(self):
        if self.idx < len(self.paths) - 1:
            self.idx += 1
            self._load()

    def open_folder(self):
        try:
            os.startfile(os.path.dirname(self.paths[self.idx]))
        except Exception as e:
            messagebox.showerror("打开失败", str(e), parent=self)

    # ---- 视图 ----
    def _on_configure(self, _evt=None):
        if self._fit_pending:
            if self.canvas.winfo_width() > 80:   # 布局已就位
                self._fit_pending = False
                self.fit_window()
            return
        if self.zoom == 0:
            self.fit_window()

    def _load(self):
        self.canvas.focus_set()          # 键盘翻页焦点就位
        path = self.paths[self.idx]
        try:
            import cv2
            from PIL import Image
            bgr = omr.load_image(path)          # 兼容中文路径
            self._pil = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
            if self._rot180:
                self._pil = self._pil.transpose(Image.ROTATE_180)
        except Exception as e:
            self._base_info = f"图片读取失败：{e}"
            self._card_info = ""
            self._ident = ""
            self._apply_info()
            self._apply_title()
            return
        w, h = self._pil.size
        self._base_info = (f"{self.idx + 1}/{len(self.paths)}　"
                           f"{os.path.basename(path)}　{w}×{h}px")
        self._refresh_card_info()   # 翻页即换学号/姓名，不必回成绩表对
        self.fit_window()

    def fit_window(self):
        if self._pil is None:
            return
        cw = max(200, self.canvas.winfo_width() or 1000)
        ch = max(200, self.canvas.winfo_height() or 700)
        w, h = self._pil.size
        self.zoom = min(cw / w, ch / h)
        self.off = [(cw - w * self.zoom) / 2, (ch - h * self.zoom) / 2]
        self._render()

    def set_zoom(self, z):
        if self._pil is None:
            return
        w, h = self._pil.size
        cw = max(200, self.canvas.winfo_width() or 1000)
        ch = max(200, self.canvas.winfo_height() or 700)
        # 限制放大后尺寸 ≤ 6000px 长边（PhotoImage 内存），且以画布中心为基准
        z = max(min(z, 6000.0 / max(w, h)), 0.05)
        cx, cy = cw / 2, ch / 2
        f = z / self.zoom if self.zoom else 1.0
        self.off = [cx - (cx - self.off[0]) * f, cy - (cy - self.off[1]) * f]
        self.zoom = z
        self._render()

    def _on_wheel(self, evt):
        if self._pil is None:
            return
        step = 1.25 if (evt.num == 4 or getattr(evt, "delta", 0) > 0) else 0.8
        # 以光标为锚点缩放
        cw = max(200, self.canvas.winfo_width())
        ch = max(200, self.canvas.winfo_height())
        mx, my = evt.x, evt.y
        z = max(min(self.zoom * step, 6000.0 / max(self._pil.size)), 0.05)
        f = z / self.zoom if self.zoom else 1.0
        self.off = [mx - (mx - self.off[0]) * f, my - (my - self.off[1]) * f]
        self.zoom = z
        self._render()

    def _on_press(self, evt):
        self._drag = [evt.x, evt.y, self.off[0], self.off[1]]

    def _on_drag(self, evt):
        if not self._drag:
            return
        self.off = [self._drag[2] + evt.x - self._drag[0],
                    self._drag[3] + evt.y - self._drag[1]]
        self._render()

    def _render(self):
        if self._pil is None:
            return
        from PIL import Image, ImageTk
        w, h = self._pil.size
        tw, th = max(1, int(w * self.zoom)), max(1, int(h * self.zoom))
        disp = self._pil.resize((tw, th), Image.BILINEAR if self.zoom < 0.9
                                else Image.NEAREST)
        self._photo = ImageTk.PhotoImage(disp)
        self.canvas.delete("all")
        self._img_id = self.canvas.create_image(
            self.off[0], self.off[1], anchor="nw", image=self._photo)
        self._apply_info()       # 拼「页码+学号姓名+缩放」，不再覆写整行


def parse_answer_key(text):
    """解析答案文本：每行「题号 选项」，支持空格/逗号/冒号分隔。"""
    key = {}
    import re
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = re.split(r"[\s,，:：]+", line)
        parts = [p for p in parts if p]
        if len(parts) < 2:
            continue
        try:
            q = int(float(parts[0]))
        except ValueError:
            continue
        key[q] = parts[1].upper()
    return key


class _PageSetupDialog(tk.Toplevel):
    """页面设置对话框（v1.16.0，对齐阅卷精灵）：打印机（含状态/设为默认）、
    纸张格式、方向、打印边距（厘米）、「确定」「预览」两个按钮。
    设置由调用方持久化（cfg["print"]），下次打开保持上次选择。
    关闭后 self.result 为设置 dict 或 None（取消）。"""

    def __init__(self, parent, settings, mode="print", llm_used=False):
        super().__init__(parent)
        self.title("页面设置")
        self.result = None
        self.settings = settings          # 调用方持有（cfg["print"]，_ok 时回写）
        self.mode = mode                  # print=只打印 / preview=只预览（v1.21.0）
        self.llm_used = llm_used          # 本次是否用了智能阅（失分分析开关用）
        frm = ttk.Frame(self, padding=10)
        frm.pack()

        # ---- 打印机 ----
        pf = ttk.LabelFrame(frm, text="打印机")
        pf.grid(row=0, column=0, columnspan=2, sticky="we", pady=(0, 6))
        from . import report_pdf
        printers, default = report_pdf.list_printers()
        names = [n for n, _s, _d in printers]
        remembered = self.settings.get("printer")
        # 换电脑后记忆名（旧电脑的打印机）往往不在本机列表里：readonly 下拉框
        # 显示一个不存在的名字、老师还改不了（values 里没有）→ 换打印机连不上。
        # 按本机实际列表解析：记忆名在本机才用它，否则回退系统默认/第一台。
        init_printer, _note = report_pdf.resolve_printer(remembered)
        self.printer_var = tk.StringVar(value=init_printer or "")
        self.printer_combo = ttk.Combobox(pf, textvariable=self.printer_var,
                                          values=names or ["（未检测到打印机）"],
                                          width=44, state="readonly")
        self.printer_combo.grid(row=0, column=0, columnspan=2, padx=4, pady=4)
        self.dev_btn = ttk.Button(pf, text="设为默认", command=self._set_default)
        self.dev_btn.grid(row=0, column=2, padx=4)
        status = "，".join(f"{n}（默认）" if d else n for n, _s, d in printers[:6])
        ttk.Label(pf, text=("已检测到：" + status) if printers
                  else "未检测到系统打印机（仍可生成 PDF 预览）").grid(
            row=1, column=0, columnspan=3, sticky="w", padx=4)

        # ---- 纸张 / 方向 ----
        pp = ttk.LabelFrame(frm, text="纸张与方向")
        pp.grid(row=1, column=0, sticky="nw", pady=(0, 6))
        ttk.Label(pp, text="纸张格式:").grid(row=0, column=0, padx=4, pady=4)
        self.paper_var = tk.StringVar(value=self.settings.get("paper", "A4"))
        ttk.Combobox(pp, textvariable=self.paper_var, width=8, state="readonly",
                     values=["A4", "B5", "32开"]).grid(row=0, column=1, padx=4)
        ttk.Label(pp, text="方向:").grid(row=1, column=0, padx=4, pady=4)
        self.orient_var = tk.StringVar(
            value="纵向" if not str(self.settings.get("orientation",
                                                      "portrait")).startswith("land")
            else "横向")
        ttk.Combobox(pp, textvariable=self.orient_var, width=8, state="readonly",
                     values=["纵向", "横向"]).grid(row=1, column=1, padx=4)

        # ---- 边距 ----
        mf = ttk.LabelFrame(frm, text="打印边距（厘米）")
        mf.grid(row=1, column=1, sticky="nw", padx=(8, 0), pady=(0, 6))
        self.margin_vars = {}
        for i, (key, label, dft) in enumerate((
                ("margin_l", "左", 1.0), ("margin_r", "右", 0.3),
                ("margin_t", "顶", 0.2), ("margin_b", "底", 0.2))):
            ttk.Label(mf, text=label).grid(row=i // 2, column=(i % 2) * 2,
                                           padx=4, pady=4)
            v = tk.StringVar(value=str(self.settings.get(key, dft)))
            self.margin_vars[key] = v
            ttk.Entry(mf, textvariable=v, width=6).grid(
                row=i // 2, column=(i % 2) * 2 + 1, padx=4, pady=4)

        # ---- 正答率标灰阈值（v1.19.0）----
        qf = ttk.LabelFrame(frm, text="正答率底纹")
        qf.grid(row=2, column=0, columnspan=2, sticky="w", pady=(0, 6))
        ttk.Label(qf, text="正答率低于(%)标灰底：").grid(row=0, column=0,
                                                        padx=4, pady=4)
        self.qstat_var = tk.StringVar(
            value=str(self.settings.get("qstat_gray", 60)))
        ttk.Entry(qf, textvariable=self.qstat_var, width=6).grid(
            row=0, column=1, padx=4, pady=4)
        ttk.Label(qf, text="（填 0 或留空 = 不标底纹）").grid(
            row=0, column=2, padx=4, pady=4)
        # 失分分析开关（v1.22.0）：默认关；本次没用智能阅时灰掉并提示。
        # v1.27.1 文案改成大白话（用户原话「分析班级主要的失分点及建议」）
        self.llm_advice_var = tk.BooleanVar(
            value=bool(self.settings.get("llm_advice", False)))
        adv_text = "分析本班主要失分点及建议（成绩单底部，需用过智能阅卷）"
        adv_cb = ttk.Checkbutton(qf, text=adv_text,
                                 variable=self.llm_advice_var)
        adv_cb.grid(row=1, column=0, columnspan=3, sticky="w",
                    padx=4, pady=(0, 4))
        if not self.llm_used:
            adv_cb.state(["disabled"])
            ttk.Label(qf, text="（本次未使用智能阅卷）",
                      foreground=theme.FG_3).grid(row=1, column=3, sticky="w")

        btns = ttk.Frame(frm)
        btns.grid(row=2, column=0, columnspan=2, pady=6)
        # v1.21.0：按钮功能分开——打印模式只有「确定/取消」（点确定送打印机）；
        # 预览模式点「确定」直接进软件内预览（不再有单独"预览"按钮）
        ttk.Button(btns, text="确定",
                   command=lambda: self._ok(self.mode)).pack(
            side="left", padx=8)
        ttk.Button(btns, text="取消", command=self.destroy).pack(side="left")
        self.grab_set()
        self.bind("<Return>", lambda _e: self._ok())
        self.bind("<Escape>", lambda _e: self.destroy())

    def _set_default(self):
        name = self.printer_var.get()
        try:
            from . import report_pdf
            report_pdf.set_default_printer(name)
            messagebox.showinfo("页面设置", f"已把「{name}」设为系统默认打印机",
                                parent=self)
        except Exception as e:
            messagebox.showerror("失败", f"设置默认打印机失败：{e}", parent=self)

    def _ok(self, action="print"):
        try:
            margins = {k: float(v.get()) for k, v in self.margin_vars.items()}
            if any(v < 0 or v > 5 for v in margins.values()):
                raise ValueError("边距需在 0~5 厘米之间")
        except ValueError as e:
            messagebox.showerror("页面设置", f"边距格式有误：{e}", parent=self)
            return
        try:
            qstat = float(self.qstat_var.get().strip() or 0)
        except ValueError:
            qstat = 0.0
        self.result = {
            "action": action,            # print=送打印机 / preview=打开预览
            "printer": self.printer_var.get(),
            "paper": self.paper_var.get(),
            "orientation": ("landscape" if self.orient_var.get() == "横向"
                            else "portrait"),
            "qstat_gray": max(0.0, qstat),
            "llm_advice": bool(self.llm_advice_var.get()),
            **margins,
        }
        self.settings.update({k: v for k, v in self.result.items()
                              if k != "action"})   # 记忆本次选择（cfg["print"]）
        self.destroy()


def _pick_screen_region(parent):
    """全屏半透明遮罩 + 拖拽框选 → 返回截图临时文件路径；取消返回 None。
    v1.25.9：移植甜瓜阅卷（物理自动阅卷）的「截图出题干/答案/细则」流程。
    实现要点：先抓整屏校准 DPI 缩放（窗口坐标可能是虚拟像素），遮罩销毁
    后再从整屏图里裁选区，避免遮罩自己入镜。"""
    from PIL import ImageGrab
    import tempfile
    sw, sh = parent.winfo_screenwidth(), parent.winfo_screenheight()
    ov = tk.Toplevel(parent)
    ov.overrideredirect(True)
    ov.attributes("-topmost", True)
    ov.attributes("-alpha", 0.25)
    ov.geometry(f"{sw}x{sh}+0+0")
    ov.configure(cursor="cross", bg="black")
    cv = tk.Canvas(ov, cursor="cross", bg="black", highlightthickness=0)
    cv.pack(fill="both", expand=True)
    st = {"x0": None, "y0": None, "rect": None, "box": None}

    def _press(e):
        st["x0"], st["y0"] = e.x, e.y

    def _move(e):
        if st["x0"] is None:
            return
        if st["rect"]:
            cv.delete(st["rect"])
        st["rect"] = cv.create_rectangle(st["x0"], st["y0"], e.x, e.y,
                                         outline=theme.CROP_GUIDE, width=2)

    def _release(e):
        if st["x0"] is None:
            return
        if abs(e.x - st["x0"]) < 6 or abs(e.y - st["y0"]) < 6:
            return                     # 误触：太小当取消
        st["box"] = (min(st["x0"], e.x), min(st["y0"], e.y),
                     max(st["x0"], e.x), max(st["y0"], e.y))
        ov.destroy()

    def _cancel(_e=None):
        ov.destroy()

    cv.bind("<ButtonPress-1>", _press)
    cv.bind("<B1-Motion>", _move)
    cv.bind("<ButtonRelease-1>", _release)
    ov.bind("<Escape>", _cancel)
    ov.bind("<Button-3>", _cancel)
    ov.wait_visibility()
    ov.update()
    parent.wait_window(ov)
    box = st["box"]
    if not box:
        return None
    time.sleep(0.2)                    # 等遮罩从屏幕上消失再抓图
    full = ImageGrab.grab(all_screens=True)
    sx = full.width / float(sw)
    sy = full.height / float(sh)
    box = (int(box[0] * sx), int(box[1] * sy),
           int(box[2] * sx), int(box[3] * sy))
    img = full.crop(box)
    import tempfile
    fd = tempfile.NamedTemporaryFile(suffix=".png", delete=False,
                                     prefix="yujuan_snip_")
    fd.close()
    img.save(fd.name)
    return fd.name


class _LLMSubjectDialog(tk.Toplevel):
    """智能阅主观题设置（v1.25.6）：每道主观题的 题干/参考答案/评分标准/满分。

    存模板 essay_regions：problem（题干）、answer（参考答案）、rubric（评分
    标准，参考 物理自动阅卷 的题库字段拆分）、max_score（满分）。保存即写回
    模板文件，智能阅批改时题干进题目、参考答案+评分标准合并进评分栏。"""

    def __init__(self, parent, app):
        super().__init__(parent)
        self.title("智能阅主观题 · 题干 / 参考答案 / 评分标准")
        self.app = app
        self.ok = False
        self.rows = []          # (sid, 题干Text, 参考答案Text, 评分标准Text, 满分Entry)
        frm = ttk.Frame(self, padding=10)
        frm.pack(fill="both", expand=True)
        regions = (app.template or {}).get("essay_regions") or {}
        if not regions:
            ttk.Label(frm, text="当前模板没有主观答题区，无可设置的内容。").pack()
            ttk.Button(frm, text="关闭", command=self.destroy).pack(pady=8)
            return
        ttk.Label(frm, text="批改时把这些文字连同答题区截图一起发给大模型；"
                            "留空的部分按常规分步给分评判。").pack(anchor="w")
        self.status = ttk.Label(frm, text="提示：点「截图识别」可把试卷/教辅上的题目"
                                          "框下来，AI 自动转写题干/参考答案/评分标准",
                                foreground=theme.FG_2)
        self.status.pack(anchor="w", pady=(0, 2))
        for sid in regions:
            reg = regions[sid] or {}
            lf = ttk.LabelFrame(frm, text=f"{sid}")
            lf.pack(fill="x", pady=5)
            ttk.Label(lf, text="题干:").grid(row=0, column=0, sticky="ne",
                                            padx=4, pady=2)
            t1 = tk.Text(lf, width=56, height=2)
            t1.insert("1.0", reg.get("problem") or "")
            t1.grid(row=0, column=1, padx=4, pady=2)
            ttk.Label(lf, text="参考答案:").grid(row=1, column=0, sticky="ne",
                                                padx=4, pady=2)
            t2 = tk.Text(lf, width=56, height=2)
            t2.insert("1.0", reg.get("answer") or "")
            t2.grid(row=1, column=1, padx=4, pady=2)
            ttk.Label(lf, text="评分标准:").grid(row=2, column=0, sticky="ne",
                                                padx=4, pady=2)
            t3 = tk.Text(lf, width=56, height=2)
            t3.insert("1.0", reg.get("rubric") or "")
            t3.grid(row=2, column=1, padx=4, pady=2)
            ttk.Label(lf, text="满分:").grid(row=3, column=0, sticky="e",
                                            padx=4, pady=2)
            e = ttk.Entry(lf, width=8)
            e.insert(0, str(reg.get("max_score") or ""))
            e.grid(row=3, column=1, sticky="w", padx=4, pady=2)
            btns = ttk.Frame(lf)
            btns.grid(row=3, column=2, rowspan=4, sticky="n", padx=4)
            grade_var = tk.BooleanVar(value=reg.get("grade") is not False)
            ttk.Checkbutton(btns, text="批改这题", variable=grade_var).pack(
                anchor="w")
            ttk.Button(btns, text="截图识别…",
                       command=lambda s=sid, a=t1, b=t2, c=t3:
                       self._snip_fill(s, a, b, c)).pack(pady=2, fill="x")
            ttk.Button(btns, text="✨生成细则",
                       command=lambda s=sid, a=t1, b=t2, c=t3, m=e:
                       self._gen_rubric(s, a, b, c, m)).pack(pady=2, fill="x")
            self.rows.append((sid, t1, t2, t3, e, grade_var))
        btns = ttk.Frame(frm)
        btns.pack(fill="x", pady=(8, 0))
        ttk.Button(btns, text="保存", command=self._save).pack(side="left",
                                                               padx=6,
                                                               ipadx=10)
        ttk.Button(btns, text="取消", command=self.destroy).pack(side="left")

    def _snip_fill(self, sid, t_problem, t_answer, t_rubric):
        """截图识别（v1.25.9，移植甜瓜阅卷）：框选试卷/教辅题目 → 视觉模型
        转写 → 按【题目】【参考答案】【评分细则】分区填入三个框。
        框里已有内容时询问追加（分次截长题）还是覆盖。"""
        cfg = dict(self.app.cfg.get("llm") or {})
        llm = LocalLLM(cfg)
        if not llm.base_url:
            messagebox.showwarning("截图识别", "请先到「设置」页配置大模型"
                                   "（网络/本地均可）并保存。", parent=self)
            return
        if not resolve_api_key(cfg.get("api_key")) and not (
                cfg.get("base_url") or "").startswith("http://127.0.0.1"):
            messagebox.showwarning("截图识别", "网络接口需要 API 密钥：请到"
                                   "「设置」页填密钥（或点「从「物理自动阅卷」"
                                   "导入密钥」）。", parent=self)
            return
        # 藏起主窗和弹窗再框选，避免遮住要截的内容
        self.withdraw()
        self.master.withdraw()
        try:
            path = _pick_screen_region(self.master)
        finally:
            self.master.deiconify()
            self.deiconify()
            self.lift()
            self.focus_force()
        if not path:
            self.status.config(text="已取消截图识别")
            return
        self.status.config(text="正在识别截图中的题目内容（题目/参考答案/评分细则）…")

        def work():
            try:
                text = llm.parse_document(path)
                sections = llm.doc_parse_sections(text)
                err = None if sections else "未识别到【题目】【参考答案】【评分细则】分区"
            except Exception as e:
                sections, err = None, str(e)

            def ui():
                try:
                    os.remove(path)
                except OSError:
                    pass
                if err:
                    self.status.config(text=f"截图识别失败：{err[:90]}")
                    self._log(f"截图识别失败（{sid}）：{err}")
                    return
                self._fill_sections(sid, sections, t_problem, t_answer,
                                    t_rubric)
            self.after(0, ui)
        threading.Thread(target=work, daemon=True).start()

    def _fill_sections(self, sid, sections, t_problem, t_answer, t_rubric):
        """识别结果填充三框：已有内容时问 追加/覆盖/放弃。"""
        mapping = (("题目", t_problem), ("参考答案", t_answer),
                   ("评分细则", t_rubric))
        has_existing = any(w.get("1.0", "end").strip() for _k, w in mapping)
        append = False
        if has_existing:
            ret = messagebox.askyesnocancel(
                "追加还是覆盖",
                "题干/参考答案/评分标准框里已有内容：\n\n"
                "「是」＝追加到现有内容后面（分次截图录长内容时选这个）\n"
                "「否」＝覆盖现有内容\n"
                "「取消」＝放弃本次识别结果", parent=self)
            if ret is None:
                self.status.config(text="已取消本次识别结果填入")
                return
            append = bool(ret)
        filled = []
        for key, w in mapping:
            body = sections.get(key)
            if not body:
                continue
            old = w.get("1.0", "end").rstrip()
            if append and old:
                w.delete("1.0", "end")
                w.insert("1.0", old + "\n" + body)
            else:
                w.delete("1.0", "end")
                w.insert("1.0", body)
            filled.append(key)
        action = "追加" if append else ("覆盖" if has_existing else "填充")
        self.status.config(text=f"截图识别完成，已{action}：{'、'.join(filled)}"
                                f"（请核对后使用/保存）")
        self._log(f"截图识别（{sid}）完成：已{action} {'、'.join(filled)}")
        # 识别完没评分细则 → 顺手问是否 AI 生成
        if filled and not t_rubric.get("1.0", "end").strip() and (
                t_problem.get("1.0", "end").strip()
                or t_answer.get("1.0", "end").strip()):
            if messagebox.askyesno("未检测到评分细则",
                                   "本次识别没有评分细则。是否用题目和参考答案"
                                   "自动生成评分标准？（生成后可手动修改）",
                                   parent=self):
                self._gen_rubric(sid, t_problem, t_answer, t_rubric, None)

    def _gen_rubric(self, sid, t_problem, t_answer, t_rubric, e_max):
        """✨生成细则：题目+参考答案(+老师口述分值) → AI 生成
        【精简参考答案】+【评分细则】（v1.25.9，移植甜瓜阅卷）。"""
        problem = t_problem.get("1.0", "end").strip()
        ref = t_answer.get("1.0", "end").strip()
        if not problem and not ref:
            messagebox.showwarning("生成评分细则",
                                   "题干和参考答案都还是空的：先手填或点"
                                   "「截图识别」导入。", parent=self)
            return
        hint = simpledialog.askstring(
            "生成评分细则",
            "向 AI 描述分值/给分点（可留空）\n例：第一问4分，第二问6分，"
            "第三问4分；最后结果1分", parent=self)
        if hint is None:
            return
        max_score = ""
        if e_max is not None:
            max_score = e_max.get().strip()
        cfg = dict(self.app.cfg.get("llm") or {})
        llm = LocalLLM(cfg)
        if not llm.base_url:
            messagebox.showwarning("生成评分细则", "请先到「设置」页配置大模型。",
                                   parent=self)
            return
        self.status.config(text="正在生成评分细则…（结合题目和参考答案）")

        def work():
            try:
                text = llm.generate_rubric(problem, ref, max_score or "25",
                                           hint)
                sections = llm.rubric_gen_sections(text)
                err = None if sections else "未解析到【精简参考答案】【评分细则】分区"
            except Exception as e:
                sections, err = None, str(e)

            def ui():
                if err:
                    self.status.config(text=f"生成失败：{err[:90]}")
                    self._log(f"评分细则生成失败（{sid}）：{err}")
                    return
                if sections.get("精简参考答案"):
                    t_answer.delete("1.0", "end")
                    t_answer.insert("1.0", sections["精简参考答案"])
                if sections.get("评分细则"):
                    t_rubric.delete("1.0", "end")
                    t_rubric.insert("1.0", sections["评分细则"])
                self.status.config(text=f"评分细则已生成（{sid}），"
                                        f"参考答案已替换为精简版，请核对修改")
                self._log(f"已生成评分细则（{sid}），请核对后保存")
            self.after(0, ui)
        threading.Thread(target=work, daemon=True).start()

    def _save(self):
        regions = self.app.template.setdefault("essay_regions", {})
        for sid, t1, t2, t3, e, grade_var in self.rows:
            reg = regions.setdefault(sid, {})
            reg["problem"] = t1.get("1.0", "end").strip()
            reg["answer"] = t2.get("1.0", "end").strip()
            reg["rubric"] = t3.get("1.0", "end").strip()
            reg["grade"] = bool(grade_var.get())   # False=扫描时跳过此题
            ms = e.get().strip()
            if ms:
                try:
                    reg["max_score"] = (int(ms) if "." not in ms
                                        else float(ms))
                except ValueError:
                    pass
        p = getattr(self.app, "template_path", None)
        if p and os.path.exists(p):
            try:
                with open(p, "w", encoding="utf-8") as f:
                    json.dump(self.app.template, f, ensure_ascii=False, indent=2)
                self.app._log(f"已保存主观题题干/评分标准到模板 "
                              f"{os.path.basename(p)}")
            except Exception as ex:
                messagebox.showerror("保存失败", f"模板写入失败：{ex}",
                                     parent=self)
                return
        self.ok = True
        self.destroy()


class _NoFixDialog(tk.Toplevel):
    """改考号对话框（v1.27.3）：显示该卡存档原图的考号区放大图 + 整卡
    原图（缩放适配屏幕），考号输入框预填当前识别值——开「前缀免识别」
    时自动补前缀并选中识别尾段（直接输入即覆盖），名单实时核对姓名。
    用法：dlg = _NoFixDialog(...); wait_window; dlg.ok / dlg.result_no"""

    def __init__(self, parent, old, img_path, template, roster,
                 expect_len, prefix, taken=None):
        super().__init__(parent)
        self.title("改考号 / 补录考号")
        self.ok = False
        self.result_no = None
        self.roster = roster
        self.taken = taken or {}      # {已占用考号: 另一张卡图片名}
        self.transient(parent)
        self.grab_set()

        frm = ttk.Frame(self, padding=8)
        frm.pack(fill="both", expand=True)

        # ---- 顶部：当前识别值 + 输入框 + 实时名单核对 ----
        topf = ttk.Frame(frm)
        topf.pack(fill="x")
        ttk.Label(topf, text=f"当前识别：「{old or '（空）'}」"
                  + (f"（名单考号 {expect_len} 位）" if expect_len else "")
                  ).pack(side="left")
        ttk.Label(topf, text="   正确考号:").pack(side="left")
        prefill = str(old or "")
        sel_lo = 0
        if prefix:
            if prefill and not prefill.startswith(prefix):
                prefill = prefix + prefill
            elif not prefill:
                prefill = prefix
            sel_lo = len(prefix)
        self.var = tk.StringVar(value=prefill)
        ent = ttk.Entry(topf, textvariable=self.var, width=16)
        ent.pack(side="left", padx=4)
        ent.icursor(len(prefill))
        ent.selection_range(sel_lo, "end")   # 识别尾段预选中：输入即覆盖
        ent.bind("<Return>", lambda _e: self._ok())
        ent.focus_set()
        self.name_lb = ttk.Label(topf, text="")
        self.name_lb.pack(side="left", padx=8)
        self.var.trace_add("write", self._check_name)
        self._check_name()

        # ---- 图：考号区放大（按模板网格裁剪，最多 3 倍）+ 整卡原图 ----
        import numpy as np
        img = None
        if img_path and os.path.exists(img_path):
            import cv2
            img = cv2.imdecode(np.fromfile(img_path, dtype=np.uint8),
                               cv2.IMREAD_COLOR)
        crop = None
        if img is not None and template:
            g = (template.get("grids") or {}).get("student_no") or {}
            try:
                H, W = img.shape[:2]
                ox = float(g.get("origin_x", 0.0))
                oy = float(g.get("origin_y", 0.0))
                sx = float(g.get("step_x", 0.04))
                sy = float(g.get("step_y", 0.014))
                cols = int(g.get("cols", 9))
                rows = int(g.get("rows", 10))
                rr = float(g.get("radius", 0.008))
                x0 = max(0, int((ox - 1.2 * rr) * W) - 4)
                x1 = min(W, int((ox + (cols - 1) * sx + 1.2 * rr) * W) + 5)
                y0 = max(0, int((oy - 1.8 * rr) * H) - 4)
                y1 = min(H, int((oy + (rows - 1) * sy + 1.8 * rr) * H) + 5)
                if x1 - x0 > 40 and y1 - y0 > 20:
                    crop = img[y0:y1, x0:x1]
            except Exception:
                crop = None

        from PIL import Image, ImageTk
        self._photos = []          # 防 PhotoImage 被垃圾回收

        def _to_photo(bgr, target_w, max_h, max_scale):
            import cv2
            rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            pil = Image.fromarray(rgb)
            scale = min(target_w / pil.width, max_h / pil.height, max_scale)
            scale = max(0.03, scale)
            if abs(scale - 1.0) > 0.01:
                pil = pil.resize((max(1, int(pil.width * scale)),
                                  max(1, int(pil.height * scale))))
            ph = ImageTk.PhotoImage(pil)
            self._photos.append(ph)
            return ph

        sw = max(560, min(860, self.winfo_screenwidth() - 120))
        sh = self.winfo_screenheight()
        if crop is not None:
            ttk.Label(frm, text="考号区（放大）：").pack(anchor="w")
            ttk.Label(frm, image=_to_photo(crop, sw, 220, 3.0)).pack(
                anchor="w", pady=(0, 6))
        if img is not None:
            ttk.Label(frm, text="原图：").pack(anchor="w")
            ttk.Label(frm, image=_to_photo(img, sw, int(sh * 0.45), 1.0)
                      ).pack(anchor="w")
        else:
            ttk.Label(frm, text=f"（原图不存在或未存档：{img_path or '无'}）",
                      foreground=theme.DANGER).pack(anchor="w")

        bf = ttk.Frame(frm)
        bf.pack(fill="x", pady=(8, 0))
        ttk.Button(bf, text="确定", command=self._ok).pack(side="right")
        ttk.Button(bf, text="取消", command=self.destroy).pack(
            side="right", padx=6)

    def _check_name(self, *_a):
        v = self.var.get().strip()
        hit = self.roster.get(v) if (self.roster and v) else {}
        # v1.27.12：目标考号已挂在另一张卡上——红字醒目提示（此前静默
        # 放行，两个号各挂一张卡、正主从成绩单上消失）
        if v and v in self.taken:
            self.name_lb.config(
                text=("⚠ 该考号已分给另一张卡（%s）" % self.taken[v]),
                foreground=theme.DANGER)
            return
        if v and hit:
            self.name_lb.config(
                text=("✓ " + str(hit.get("姓名", ""))
                      + (" " + str(hit.get("班级", ""))
                         if hit.get("班级", "") else "")).strip(),
                foreground=theme.OK)
        elif v:
            self.name_lb.config(text="不在名单", foreground=theme.DANGER)
        else:
            self.name_lb.config(text="", foreground=theme.FG_2)

    def _ok(self):
        v = self.var.get().strip()
        if not v:
            messagebox.showwarning("考号为空", "请输入考号（或点「取消」）",
                                   parent=self)
            return
        if v in self.taken:
            if not messagebox.askyesno(
                    "考号撞号",
                    "考号「%s」已经分给另一张卡（%s）。\n确定要再分配一张吗？"
                    "（同名次/统计会出现两张同号卡）" % (v, self.taken[v]),
                    parent=self):
                return
        if self.roster and v not in self.roster.rows:
            if not messagebox.askyesno(
                    "考号不在名单",
                    f"考号「{v}」不在名单中。\n仍要按此考号保存吗？",
                    parent=self):
                return
        self.result_no = v
        self.ok = True
        self.destroy()


class _FixDialog(tk.Toplevel):
    def __init__(self, parent, no, obj, sub, matrix=None, sub_items=None):
        """sub_items: [(主观题id, 当前各题分或 None)]——v1.30.4 起逐题改分
        （改的是各题分，Z 列/主观总分/打印明细全跟着走）；「主观总分」框
        仅在没动各题分时生效（旧口径的总分覆盖）。"""
        super().__init__(parent)
        self.title(f"修正 {no}")
        self.ok = False
        frm = ttk.Frame(self, padding=10)
        frm.pack()
        if matrix:
            qnos, cells = matrix
            # 答题明细矩阵（v1.15.0）：上题号下填涂两行对应，10 题一行折行
            mfrm = ttk.LabelFrame(frm, text="答题明细矩阵（上=题号，下=填涂；"
                                            "空=未涂，?=低置信度）")
            mfrm.grid(row=0, column=0, columnspan=2, sticky="we", pady=(0, 6))
            per_row = 10
            for start in range(0, len(qnos), per_row):
                qs_ = qnos[start:start + per_row]
                cs_ = cells[start:start + per_row]
                r0 = start // per_row * 2
                for k, q in enumerate(qs_):
                    ttk.Label(mfrm, text=str(q), width=3, anchor="center",
                              foreground=theme.FG_2).grid(row=r0, column=k, padx=1)
                for k, c in enumerate(cs_):
                    ttk.Label(mfrm, text=c or "·", width=3, anchor="center",
                              font=("", 10, "bold")).grid(row=r0 + 1, column=k,
                                                          padx=1)
        ttk.Label(frm, text="客观分:").grid(row=1, column=0, padx=4, pady=4)
        self.e_obj = ttk.Entry(frm, width=10)
        self.e_obj.insert(0, str(obj))
        self.e_obj.grid(row=1, column=1, padx=4)
        # 主观各题逐题框（v1.30.4）：空=未识别/清除该题分
        self.sub_entries = []
        r = 2
        for sid, cur in (sub_items or []):
            ttk.Label(frm, text=f"{sid}:").grid(row=r, column=0, padx=4,
                                                pady=4)
            e = ttk.Entry(frm, width=10)
            if cur is not None:
                e.insert(0, str(cur))
            e.grid(row=r, column=1, padx=4)
            self.sub_entries.append((sid, e))
            r += 1
        ttk.Label(frm, text="主观总分:").grid(row=r, column=0, padx=4, pady=4)
        self.e_sub = ttk.Entry(frm, width=10)
        self.e_sub.insert(0, str(sub))
        self.e_sub.grid(row=r, column=1, padx=4)
        if self.sub_entries:
            ttk.Label(frm, text="（改了上面单题分就按各题求和，总分框不生效）",
                      foreground=theme.FG_2).grid(row=r, column=2, padx=4,
                                                 sticky="w")
        r += 1
        btns = ttk.Frame(frm)
        btns.grid(row=r, column=0, columnspan=2, pady=6)
        ttk.Button(btns, text="确定", command=self._ok).pack(side="left", padx=4)
        ttk.Button(btns, text="取消", command=self.destroy).pack(side="left")
        self.grab_set()

    def _ok(self):
        try:
            self.obj = float(self.e_obj.get())
        except ValueError:
            return
        self.sub_vals = {}
        for sid, e in self.sub_entries:
            t = e.get().strip()
            if not t:
                self.sub_vals[sid] = None
                continue
            try:
                self.sub_vals[sid] = float(t)
            except ValueError:
                return
        t = self.e_sub.get().strip()
        try:
            self.sub_total = float(t) if t else None
        except ValueError:
            return
        self.sub = (self.sub_total if self.sub_total is not None
                    else sum(v for v in self.sub_vals.values()
                             if v is not None))
        self.ok = True
        self.destroy()


def cv2_imencode(img):
    import cv2
    return cv2.imencode(".png", img)


def _acquire_single_instance():
    """Windows 命名互斥：同一台电脑同时只允许开一个流星阅卷。
    两个实例同时读写同一份学科数据会互相覆盖／把已清除的旧数据写回
    （2026-10-25 录入重复事故的教训）。已存在其他实例返回 False；
    非 Windows 或系统调用不可用时放行（不影响启动）。"""
    if sys.platform != "win32":
        return True
    try:
        import ctypes
        ERROR_ALREADY_EXISTS = 183
        global _single_instance_mutex
        _single_instance_mutex = ctypes.windll.kernel32.CreateMutexW(
            None, False, "Local\\LiuxingYuejuan_SingleInstance")
        return ctypes.windll.kernel32.GetLastError() != ERROR_ALREADY_EXISTS
    except Exception:
        return True


_single_instance_mutex = None


def _ensure_desktop_shortcut():
    """打包版启动时自建/纠正桌面快捷方式。Win11 任务栏按钮的图标只认
    「按 exe 路径匹配到的桌面快捷方式」的图标——窗口图标/类图标/exe
    内嵌图标都不看，没有快捷方式时必现 Tk 鹅毛笔（2026-10-28 冷缓存
    实测复现）。build_exe.py 只在打包机上建，zip 解压到别的电脑就没有，
    这里补上（OneDrive 重定向桌面由 GetFolderPath 拿真路径）。
    本机 %LOCALAPPDATA% 记「已验证」标记 + 快捷方式仍存在时直接跳过，
    不拖慢日常启动；失败静默（不影响使用，任务栏可能仍是鹅毛笔）。"""
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return
    # v2.0.1：桌面快捷方式改为指向源码入口 run_latest.py，改代码立即生效。
    # 若这台机器上源码入口和 venv 都在（exe 就在 <源码>/dist/流星阅卷/），
    # 打包版启动不要再把它抢回 exe；换台机器只有 exe 时仍走下面的旧逻辑。
    try:
        _exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        _src = os.path.dirname(os.path.dirname(_exe_dir))
        if (os.path.exists(os.path.join(_src, "run_latest.py"))
                and os.path.exists(os.path.join(_src, "venv-TIM-WORK",
                                                "Scripts", "pythonw.exe"))):
            return
    except Exception:
        pass
    try:
        import subprocess
        exe = os.path.abspath(sys.executable)
        # 常见桌面位置里快捷方式还在、且本机验证过它指向本 exe → 秒回
        lnk_name = "流星阅卷.lnk"
        desk_candidates = [os.path.join(os.environ.get("USERPROFILE", ""),
                                        "Desktop")]
        one_drive = os.environ.get("OneDrive", "")
        if one_drive:
            desk_candidates.append(os.path.join(one_drive, "Desktop"))
            desk_candidates.append(os.path.join(one_drive, "桌面"))
        lnk_seen = any(os.path.exists(os.path.join(d, lnk_name))
                       for d in desk_candidates if d)
        if lnk_seen:
            marker = os.path.join(os.environ.get("LOCALAPPDATA", ""),
                                  "流星阅卷", "_shortcut_ok.txt")
            try:
                with open(marker, "r", encoding="utf-8") as f:
                    if f.read().strip() == exe:
                        return
            except OSError:
                pass
        script = (
            "$exe='%s';"
            "$desk=[Environment]::GetFolderPath('Desktop');"
            "$lnk=Join-Path $desk '%s';"
            "$ws=New-Object -ComObject WScript.Shell;"
            "if(Test-Path -LiteralPath $lnk){"
            "$t=$ws.CreateShortcut($lnk).TargetPath;"
            "if($t -eq $exe){ 'ok'; exit }"
            "}"
            "$s=$ws.CreateShortcut($lnk);"
            "$s.TargetPath=$exe;"
            "$s.WorkingDirectory=Split-Path -Parent $exe;"
            "$s.IconLocation=$exe+',0';"
            "$s.Description='流星阅卷 - 扫描识别成绩系统';"
            "$s.Save(); 'created'"
        ) % (exe, lnk_name)
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command", script],
            capture_output=True, text=True, timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode == 0 and ("ok" in r.stdout or "created" in r.stdout):
            appdata = os.environ.get("LOCALAPPDATA")
            if appdata:
                marker_dir = os.path.join(appdata, "流星阅卷")
                os.makedirs(marker_dir, exist_ok=True)
                with open(os.path.join(marker_dir, "_shortcut_ok.txt"),
                          "w", encoding="utf-8") as f:
                    f.write(exe)
    except Exception:
        pass


def run():
    # 打包 exe：不设显式 AUMID，保持默认（exe 路径），任务栏按目标路径匹配
    # 桌面快捷方式（_ensure_desktop_shortcut 自建，带流星图标）→ 按钮图标正确。
    # 源码运行（pythonw run_latest.py / python app/gui.py）：必须设显式 AUMID，
    # 并且开始菜单里要有带同名 AUMID 的快捷方式，任务栏才会用它的流星图标；
    # 缺任一条就回落成 Python 图标或 Tk 鹅毛笔。详见 app/taskbar_icon.py。
    if sys.platform == "win32" and not getattr(sys, "frozen", False):
        try:
            from . import taskbar_icon
            taskbar_icon.set_process_aumid()
        except Exception:
            pass
    if not _acquire_single_instance():
        root = tk.Tk()
        root.withdraw()
        messagebox.showwarning(
            "流星阅卷已在运行",
            "本程序已经开着一个窗口了（请看任务栏）。\n\n"
            "同时开两个会互相覆盖录入数据，请先用已开的那个窗口。")
        return
    _ensure_desktop_shortcut()
    root = tk.Tk()
    from . import theme
    theme.apply(root)          # 仿 Qoder 亮色配色，必须在建控件前调用
    MainApp(root)
    root.mainloop()


if __name__ == "__main__":
    run()
