# -*- coding: utf-8 -*-
"""
calib_gui.py — 答题卡模板校准界面

用法：扫描一张（最好已涂了几题的）答题卡，打开本工具：
  1. 打开图片 → 自动纠偏 + 自动检测气泡网格
  2. 左侧列表选择网格，右侧按钮指定用途（考号/选择题/主观分/忽略）
  3. 需要时可“手动框选”新建网格（点左上、右下两个气泡中心）
  4. 保存模板到 templates/

坐标说明：模板里坐标是归一化的（0~1），与扫描分辨率无关。
"""
import os
import threading
import datetime
import tkinter as tk
from . import theme
from tkinter import filedialog, messagebox, simpledialog, ttk

import numpy as np
import cv2
from PIL import Image, ImageTk

from . import omr
from . import template as tmpl
from .config import load_config
from .scanner import Scanner, ScannerError


class CalibApp:
    def __init__(self, root, image_path=None, template=None, template_path=None):
        self.root = root
        self.root.title("答题卡模板校准")
        if template is not None:
            self.root.title(f"答题卡模板校准 — 编辑：{template.get('name') or ''}")
        self.cfg = load_config()

        self.img = None          # BGR 原图（纠偏后）
        self.img_rgb = None      # RGB 显示用
        self.disp = None         # ImageTk.PhotoImage
        self.scale = 1.0
        self.grids = []          # 自动检测的网格（像素）
        self.assigned = []       # 已分配用途（与 grids 对齐：None 或 role）
        self.grid_meta = []      # 与 grids 对齐：该网格对应模板里的哪个字段
        self.manual_grids = []   # 手动框选的网格
        self.template = template if template is not None else tmpl.new_template("新建模板")
        self._template_path = template_path   # 编辑已有模板时原文件路径（原地保存）
        self._editing = template is not None
        self._img_is_real = False             # False = 底图是模板自带预览图
        self.manual_mode = False
        self.manual_pts = []
        self.rect_mode = False       # 框选主观答题区模式（拖矩形，区别于点两气泡）
        self.rect_grid_mode = False  # 框选网格区域模式（拖矩形，自动识别行列）
        self.rect_start = None       # 拖动起点（原图像素坐标）
        self.rect_current = None     # 拖动中当前终点（预览用）
        self.current_page = "front"  # 当前框选哪一面 front/back
        self._scanning = False

        # ---- 布局 ----
        top = ttk.Frame(root)
        top.pack(side="top", fill="x", padx=6, pady=6)
        ttk.Button(top, text="扫描一张", command=self.scan_image).pack(side="left")
        ttk.Button(top, text="打开答题卡图", command=self.open_image).pack(side="left", padx=(6, 0))
        self.tpl_name_var = tk.StringVar(value="通用课时练习卡")
        ttk.Label(top, text="模板名:").pack(side="left", padx=(20, 4))
        ttk.Entry(top, textvariable=self.tpl_name_var, width=20).pack(side="left")
        ttk.Button(top, text="保存模板", command=self.save_template).pack(side="left", padx=10)

        mid = ttk.Panedwindow(root, orient="horizontal")
        mid.pack(fill="both", expand=True, padx=6, pady=6)

        # 左侧：网格列表 + 操作
        left = ttk.Frame(mid)
        mid.add(left, weight=1)
        ttk.Label(left, text="检测到的网格（点击选择）").pack(anchor="w")
        self.listbox = tk.Listbox(left, width=42, height=14, selectmode=tk.EXTENDED)
        self.listbox.pack(fill="both", expand=True)
        self.listbox.bind("<<ListboxSelect>>", self._on_select)

        help_txt = ("提示：\n"
                    "· 新建模板时程序会自动猜好考号/选择题/分数条；\n"
                    "  新建最好扫一张空白卡（300dpi），自动识别最准\n"
                    "· 拖框选网格：拖矩形罩住考号/选择题/主观分区域，\n"
                    "  松开后确认/修正行列数，再选用途，一步到位\n"
                    "  （浅印卡可能漏检几行几列，按实际改正即可）\n"
                    "· 选择题题号自动按行序（从上到下、从左到右），\n"
                    "  卡上印的题号只是给学生看的，不用手动填\n"
                    "· 多选网格可合并设为「选择题」（分块排版用）\n"
                    "· 主观题两种方式可共存于同一模板：\n"
                    "   分数条设为「主观分」→ 涂卡识别\n"
                    "   答题区设为「主观答题区」→ 智能阅主观题\n"
                    "· 检测错的网格可点「删除选中网格」移除")
        ttk.Label(left, text=help_txt, justify="left", foreground="#444").pack(
            fill="x", pady=(2, 0))

        ops = ttk.Frame(left)
        ops.pack(fill="x", pady=6)
        ttk.Button(ops, text="设为考号", command=lambda: self.assign("student_no")).pack(fill="x")
        ttk.Button(ops, text="设为选择题", command=lambda: self.assign("choices")).pack(fill="x")
        ttk.Button(ops, text="设为主观分", command=lambda: self.assign("sub_score")).pack(fill="x")
        ttk.Button(ops, text="忽略此网格", command=lambda: self.assign("ignore")).pack(fill="x")
        ttk.Button(ops, text="删除选中网格", command=self.delete_selected).pack(fill="x", pady=(2, 0))
        self.transpose_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(ops, text="行列互换（值沿列/题横向）",
                        variable=self.transpose_var).pack(anchor="w")
        ttk.Button(ops, text="手动点两气泡建网格",
                   command=self.toggle_manual).pack(fill="x", pady=(8, 0))
        ttk.Button(ops, text="拖框选网格(考号/选择/主观分)",
                   command=self.toggle_rect_grid_mode).pack(fill="x", pady=(4, 0))
        ttk.Button(ops, text="拖框选主观答题区(LLM用)",
                   command=self.toggle_rect_mode).pack(fill="x", pady=(4, 0))
        ttk.Button(ops, text="切换正面/背面", command=self.toggle_page).pack(fill="x")
        self.page_label = ttk.Label(ops, text="当前面：正面")
        self.page_label.pack(anchor="w")
        self.status = ttk.Label(left, text="状态：请打开答题卡图片", wraplength=320)
        self.status.pack(fill="x", pady=4)

        # 右侧：画布 + 放大镜
        right = ttk.Frame(mid)
        mid.add(right, weight=3)
        self.canvas = tk.Canvas(right, bg=theme.BG_SUBTLE, width=1000, height=820)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Button-1>", self.on_click)
        self.canvas.bind("<Motion>", self.on_motion)
        self.canvas.bind("<Configure>", self._on_resize)
        self.canvas.bind("<ButtonPress-1>", self.on_press, add="+")
        self.canvas.bind("<B1-Motion>", self.on_drag, add="+")
        self.canvas.bind("<ButtonRelease-1>", self.on_release, add="+")

        self.zoom_win = None
        self.zoom_canvas = None
        self.last_cursor = None

        if template is not None:
            self.tpl_name_var.set(template.get("name") or "模板")
        if template is not None and template.get("preview_jpg"):
            self._load_preview()
        elif image_path:
            self.load_image(image_path)
        elif template is not None:
            self.status.config(text="模板已载入（无内置预览图）。可点「打开答题卡图」"
                                   "载入底图核对，现有网格坐标不会被改动。")

    # ---------------- 直接扫描一张 ----------------
    def scan_image(self):
        if self._scanning:
            return
        self._scanning = True
        self.status.config(text="正在扫描…请确认进纸器已放好答题卡")
        from .logutil import log
        log("校准扫描开始（feeder，dpi=%s）" % self.cfg["scan"].get("dpi", 300))
        threading.Thread(target=self._scan_worker, daemon=True).start()

    def _scan_worker(self):
        def ui(fn):
            self.root.after(0, fn)
        try:
            sc = Scanner(self.cfg["scan"]["device_keyword"],
                         device_name=self.cfg["scan"].get("device_name") or None)
            try:
                images = sc.scan_images(mode="feeder",
                                        dpi=self.cfg["scan"].get("dpi", 300),
                                        color="gray",
                                        prefer_wia=bool(
                                            self.cfg["scan"].get("prefer_wia", False)))
            except Exception as feeder_err:
                # 进纸器没纸/失败 → 自动改用平板（建模板常只扫一张，放玻璃上更自然）
                msg = str(feeder_err)
                if "进纸器" in msg or "feeder" in msg.lower():
                    ui(lambda: self.status.config(
                        text="进纸器不可用，改用平板扫描…（请把卡面朝下放玻璃上）"))
                    images = sc.scan_images(mode="flatbed",
                                            dpi=self.cfg["scan"].get("dpi", 300),
                                            color="gray",
                                            prefer_wia=bool(
                                                self.cfg["scan"].get("prefer_wia", False)))
                else:
                    raise
            if not images:
                ui(lambda: messagebox.showwarning(
                    "扫描", "没有扫到图像，请检查进纸器", parent=self.root))
                return
            ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            d = self.cfg["paths"]["scans_dir"]
            os.makedirs(d, exist_ok=True)
            path = os.path.join(d, f"模板扫描_{ts}.png")
            # 注意：数据目录可能含中文（如 %LOCALAPPDATA%\本地阅卷\scans），
            # cv2.imwrite 对中文路径会静默失败，必须用 omr.save_image（imencode+tofile）
            omr.save_image(path, images[0])
            from .logutil import log
            log("校准扫描完成: %d 页, 已存 %s" % (len(images), path))
            ui(lambda: self._safe_load(path))
            ui(lambda: self.status.config(text="扫描完成，已载入并自动检测网格"))
        except ScannerError as e:
            from .logutil import log
            log("校准扫描失败(ScannerError): %s" % e)
            ui(lambda: messagebox.showerror("扫描失败", str(e), parent=self.root))
        except Exception as e:
            import traceback
            from .logutil import log
            log("校准扫描失败(异常): %s\n%s" % (e, traceback.format_exc()[-800:]))
            ui(lambda: messagebox.showerror(
                "扫描失败", f"{e}\n\n{traceback.format_exc()[-600:]}",
                parent=self.root))
        finally:
            self._scanning = False

    # ---------------- 图片加载与网格检测 ----------------
    def open_image(self):
        path = filedialog.askopenfilename(
            title="选择答题卡扫描图",
            filetypes=[("图片", "*.png *.jpg *.jpeg *.tif *.tiff *.bmp")])
        if path:
            self.load_image(path)

    def _safe_load(self, path):
        """在界面线程加载扫描图，任何异常都要弹窗，不能静默。"""
        try:
            self.load_image(path)
        except Exception as e:
            from .logutil import log_exc
            log_exc("校准载入失败", e)
            messagebox.showerror(
                "载入失败",
                f"扫描已完成，但载入图片出错：\n{e}\n\n"
                f"文件：{path}\n\n"
                f"可改用「打开答题卡图」手动打开该文件。",
                parent=self.root)

    def load_image(self, path):
        img = omr.load_image(path)
        # 纠偏失败不阻断显示：退回原图
        try:
            aligned, found = omr.align_card(img)
            if not found:
                self.status.config(text="提示：未检测到卡片外框，按原图处理（可后续手动旋转）")
        except Exception:
            aligned, found = img, False
        self.img = aligned
        self._img_is_real = True
        H, W = aligned.shape[:2]
        gray = omr.to_gray(aligned)
        if self._editing:
            # 编辑已有模板：只换底图，模板里的坐标一律保留
            self.manual_grids = []
            self._template_to_grids(W, H)
            self._refresh_listbox()
            self.redraw()
            self.status.config(text=f"已载入扫描图（{W}x{H}），显示模板原有 "
                                    f"{len(self.grids)} 个网格；坐标不会被自动改动")
            return
        # 网格检测失败也不阻断显示：可改用手动框选
        try:
            self.grids = tmpl.auto_detect_grids(gray)
        except Exception as e:
            self.grids = []
            self.status.config(text=f"自动检测网格失败（{e}），请用「手动框选网格」")
        self.assigned = [None] * len(self.grids)
        self.grid_meta = [None] * len(self.grids)
        self.manual_grids = []
        self.template = tmpl.new_template(self.tpl_name_var.get())
        self._refresh_listbox()
        self.redraw()
        self.status.config(text=f"已检测到 {len(self.grids)} 个网格（{W}x{H}），"
                                "在左侧选择网格并指定用途")
        self._auto_assign_roles()

    def _load_preview(self):
        """编辑模板且模板内自带预览图：直接当底图显示，无需再找扫描图。"""
        img = tmpl.decode_preview(self.template)
        if img is None:
            self.status.config(text="模板内置预览图解码失败，请点「打开答题卡图」")
            return
        self.img = img
        self._img_is_real = False
        H, W = img.shape[:2]
        self._template_to_grids(W, H)
        self._refresh_listbox()
        self.redraw()
        self.status.config(text=f"已载入模板内置预览图（{W}x{H}），显示 "
                                f"{len(self.grids)} 个网格；可删除/拖框补建后保存。")

    def _template_to_grids(self, W, H):
        """把模板里已有的网格定义转成画布网格（编辑时不丢原坐标）。"""
        grids, roles, meta = [], [], []
        t = self.template
        sn = t.get("grids", {}).get("student_no")
        if isinstance(sn, dict):
            grids.append(tmpl.pixel_grid_from_def(sn, W, H))
            roles.append("考号")
            meta.append({"role": "student_no"})
        ch = t.get("grids", {}).get("choices")
        chs = ch if isinstance(ch, list) else ([ch] if isinstance(ch, dict) else [])
        for d in chs:
            grids.append(tmpl.pixel_grid_from_def(d, W, H))
            roles.append("选择题")
            meta.append({"role": "choices", "def": d})
        for name, d in t.get("sub_score_grids", {}).items():
            if isinstance(d, dict):
                grids.append(tmpl.pixel_grid_from_def(d, W, H))
                roles.append("主观分")
                meta.append({"role": "sub_score", "name": name})
        self.grids, self.assigned, self.grid_meta = grids, roles, meta

    def _auto_assign_roles(self):
        """新建模板时把检测到的网格按尺寸猜用途并直接写进模板（可再改）。"""
        if not self.grids:
            return
        try:
            guesses = tmpl.auto_roles(self.grids)
        except Exception:
            return
        choice_defs = []
        strips = []
        n_sn = 0
        for i, info in enumerate(guesses):
            if not info:
                continue
            g = self.grids[i]
            try:
                if info["role"] == "student_no":
                    d = self._grid_def_pixel(
                        g, rows=g["rows"], cols=g["cols"],
                        value_axis=info["value_axis"], labels=tmpl.DEFAULT_DIGITS)
                    self.template["grids"]["student_no"] = d
                    self.assigned[i] = "考号"
                    self.grid_meta[i] = {"role": "student_no"}
                    n_sn += 1
                elif info["role"] == "choices":
                    opts = tmpl.DEFAULT_OPTIONS[:int(info["options"])]
                    d = self._grid_def_pixel(g, rows=g["rows"], cols=g["cols"],
                                             labels=list(opts))
                    d["options"] = list(opts)
                    choice_defs.append(d)
                    self.assigned[i] = "选择题"
                    self.grid_meta[i] = {"role": "choices", "def": d}
                elif info["role"] == "sub_score":
                    name = info["name"]
                    cols_n = g["cols"]
                    # 这批答题卡分数条印刷方向是左→右 25,24,…,0（恒降序）
                    d = self._grid_def_pixel(
                        g, rows=1, cols=cols_n, value_axis="cols",
                        labels=[str(v) for v in range(cols_n - 1, -1, -1)])
                    self.template["sub_score_grids"][name] = d
                    self.assigned[i] = "主观分"
                    self.grid_meta[i] = {"role": "sub_score", "name": name}
                    strips.append(name)
            except Exception:
                continue
        bits = []
        if n_sn:
            bits.append("考号×1")
        if choice_defs:
            choice_defs.sort(key=lambda b: (b["origin_y"], b["origin_x"]))
            self.template["grids"]["choices"] = choice_defs
            # 每横向一带几块：和卡面印的块数对照，能一眼看出漏检
            bands = []
            for b in choice_defs:
                if not bands or abs(b["origin_y"] - bands[-1][0]) > 2 * b["step_y"]:
                    bands.append([b["origin_y"], 1])
                else:
                    bands[-1][1] += 1
            layout = "/".join(str(x[1]) for x in bands)
            if len(bands) > 1:
                bits.append(f"选择题×{len(choice_defs)}块（各带 {layout}）")
            else:
                bits.append(f"选择题×{len(choice_defs)}块")
        if strips:
            bits.append("分数条 " + "、".join(strips) +
                        "（标签按 25→0 预填，如卡上顺序相反请重设）")
        self._refresh_listbox()
        if bits:
            self.status.config(
                text=f"已检测到 {len(self.grids)} 个网格；自动生成：" +
                     " / ".join(bits) +
                     "。蓝色=考号 绿色=选择题 红色=主观分 黄色=未指定；"
                     "不对的删掉再拖框重选即可")

    # ---------------- 列表与分配 ----------------
    def _refresh_listbox(self):
        self.listbox.delete(0, "end")
        for i, g in enumerate(self.grids):
            role = self.assigned[i] or "未指定"
            self.listbox.insert("end",
                                f"G{i}: {g['rows']}行×{g['cols']}列 [{role}]")
        for i, g in enumerate(self.manual_grids):
            note = g.get("_note", "未指定")
            self.listbox.insert("end",
                                f"M{i}: 手动 {g['rows']}行×{g['cols']}列 [{note}]")

    def _on_select(self, _evt=None):
        sel = self.listbox.curselection()
        if not sel:
            return
        idx = sel[0]
        if idx < len(self.grids):
            g = self.grids[idx]
            ox, oy = g["origin"]
            sx, sy = g["step"]
            n = len(sel)
            self.status.config(
                text=f"G{idx}: {g['rows']}行×{g['cols']}列，起点({ox:.0f},{oy:.0f})，"
                     f"步距({sx:.1f},{sy:.1f})，半径{g['radius']:.1f}px"
                     + (f"（共选{n}个，可合并设为选择题）" if n > 1 else ""))
        self.redraw()

    def assign(self, role):
        sel = self.listbox.curselection()
        if not sel:
            messagebox.showwarning("提示", "先在左侧选择一个网格")
            return

        # 把选中的索引都转成网格 dict
        def get_grid(i):
            if i < len(self.grids):
                return dict(self.grids[i])
            return dict(self.manual_grids[i - len(self.grids)])

        # 选择题支持多选合并（多块排版）
        if role == "choices" and len(sel) > 1:
            grids = [get_grid(i) for i in sel]
            if self.transpose_var.get():
                grids = [self._transpose(g) for g in grids]
            try:
                defs = self._assign_choices_multi(grids, sel)
            except Exception as e:
                messagebox.showerror("分配失败", str(e))
                return
            if not defs:
                return
            for k, i in enumerate(sel):
                meta = {"role": "choices", "def": defs[k]}
                if i < len(self.grids):
                    self.assigned[i] = "选择题"
                    self.grid_meta[i] = meta
                else:
                    gi = i - len(self.grids)
                    if 0 <= gi < len(self.manual_grids):
                        self.manual_grids[gi]["_note"] = "选择题"
                        self.manual_grids[gi]["_def"] = meta
            self._refresh_listbox()
            self.redraw()
            self.status.config(text=f"已把 {len(sel)} 个网格合并为选择题（按位置自动排序题号）")
            return

        idx = sel[0]
        g = get_grid(idx)
        if self.transpose_var.get() and role in ("choices", "sub_score", "student_no"):
            g = self._transpose(g)

        if role == "ignore":
            self.assigned[idx] = "忽略" if idx < len(self.grids) else "已忽略"
            self._refresh_listbox()
            return

        try:
            if role == "student_no":
                if not self._assign_student_no(g, idx):
                    return
                meta = {"role": "student_no"}
            elif role == "choices":
                d = self._assign_choices(g, idx)
                if d is None:
                    return
                meta = {"role": "choices", "def": d}
            else:
                name = self._assign_sub_score(g, idx)
                if name is None:
                    return
                meta = {"role": "sub_score", "name": name}
        except Exception as e:
            messagebox.showerror("分配失败", str(e))
            return
        if idx < len(self.grids):
            self.assigned[idx] = {"student_no": "考号", "choices": "选择题",
                                  "sub_score": "主观分"}.get(role, role)
            self.grid_meta[idx] = meta
        else:
            gi = idx - len(self.grids)
            if 0 <= gi < len(self.manual_grids):
                self.manual_grids[gi]["_note"] = {"student_no": "考号",
                                                  "choices": "选择题",
                                                  "sub_score": "主观分"}.get(role, role)
                self.manual_grids[gi]["_def"] = meta
        self._refresh_listbox()
        self.redraw()
        self.status.config(text="已分配，可继续选择其他网格")

    def delete_selected(self):
        """删除左侧列表中选中的网格（自动检测或手动的）。
        若该网格已分配用途，同步清除模板里的对应配置。"""
        sel = self.listbox.curselection()
        if not sel:
            messagebox.showwarning("提示", "先在左侧选择要删除的网格")
            return
        # 从后往前删，避免索引漂移
        for idx in sorted(sel, reverse=True):
            if idx < len(self.grids):
                if idx < len(self.grid_meta):
                    self._drop_meta(self.grid_meta[idx])
                del self.grids[idx]
                del self.assigned[idx]
                if idx < len(self.grid_meta):
                    del self.grid_meta[idx]
            else:
                mi = idx - len(self.grids)
                if 0 <= mi < len(self.manual_grids):
                    g = self.manual_grids[mi]
                    self._drop_meta(g.get("_def"))
                    del self.manual_grids[mi]
        self._refresh_listbox()
        self.redraw()
        self.status.config(text=f"已删除 {len(sel)} 个网格")

    def _drop_meta(self, meta):
        """按用途信息把模板里对应的字段删掉（删网格时同步）。"""
        if not meta:
            return
        role = meta.get("role")
        if role == "student_no":
            self.template["grids"].pop("student_no", None)
        elif role == "choices":
            d = meta.get("def")
            cur = self.template["grids"].get("choices")
            if isinstance(cur, dict):
                if cur is d or cur == d:
                    self.template["grids"].pop("choices", None)
            elif isinstance(cur, list):
                rem = [b for b in cur if b is not d and b != d]
                if rem:
                    self.template["grids"]["choices"] = rem if len(rem) > 1 else rem[0]
                else:
                    self.template["grids"].pop("choices", None)
        elif role == "sub_score":
            self.template["sub_score_grids"].pop(meta.get("name", ""), None)

    @staticmethod
    def _transpose(g):
        """行列互换：rows<->cols，step 互换，origin 不变。"""
        g = dict(g)
        g["rows"], g["cols"] = g["cols"], g["rows"]
        g["step"] = (g["step"][1], g["step"][0])
        return g

    def _grid_def_pixel(self, g, rows=None, cols=None, value_axis="rows", labels=None):
        ox, oy = g["origin"]
        sx, sy = g["step"]
        r = g["radius"]
        # 自制卡上检测到的可能是印刷方格的外接圆（如分数条格子），半径远大于
        # 步距的合理占比 → 涂点采样会混入格线红字，浅涂漏检。按步距收紧。
        smax = max(sx, sy)
        if smax > 8 and r > 0.38 * smax:
            r = 0.38 * smax
        return {
            "origin_x": ox, "origin_y": oy,
            "step_x": sx, "step_y": sy,
            "radius": r,
            "rows": rows or g["rows"], "cols": cols or g["cols"],
            "value_axis": value_axis,
            "value_labels": labels,
            "_pixel_mode": True,
        }

    def _assign_student_no(self, g, idx):
        dlg = _SimpleForm(self.root, "考号网格设置", [
            ("数位个数(考号有几位)", str(g["cols"])),
            ("候选值个数(通常 10)", str(g["rows"])),
            ("候选值方向（行/列）", "行"),
            ("候选值标签(逗号分隔)", "0,1,2,3,4,5,6,7,8,9"),
        ])
        if not dlg.ok:
            return False
        cols, rows, axis, labels = dlg.values
        axis = "rows" if axis.strip() in ("行", "rows") else "cols"
        # 同 _assign_sub_score：「列」方向时数位/候选值对调
        if axis == "cols":
            cols, rows = rows, cols
        self.template["grids"]["student_no"] = self._grid_def_pixel(
            g, rows=int(rows), cols=int(cols), value_axis=axis,
            labels=[x.strip() for x in labels.split(",")])
        return True

    def _merge_choices(self, defs):
        """把选择题块并入模板（多块排版保留已有块，按位置排序题号）。
        返回与实际入库对象一一对应的定义列表（去重时返回已有块）。"""
        cur = self.template["grids"].get("choices")
        if isinstance(cur, dict):
            blocks = [cur]
        elif isinstance(cur, list):
            blocks = list(cur)
        else:
            blocks = []
        W = H = 1.0
        if self.img is not None:
            H, W = self.img.shape[:2]

        def px(b):
            ox, oy = b.get("origin_x", 0.0), b.get("origin_y", 0.0)
            if not b.get("_pixel_mode"):
                ox, oy = ox * W, oy * H
            return ox, oy

        stored = []
        for d in defs:
            dx, dy = px(d)
            hit = None
            for b in blocks:
                bx, by = px(b)
                if abs(bx - dx) < 3.0 and abs(by - dy) < 3.0:
                    hit = b
                    break
            if hit is None:
                blocks.append(d)
                hit = d
            elif hit is not d:
                # 同一块区域重新框选：以新定义为准，但保留原对象（列表/删除引用不失效）
                page = hit.get("page")
                hit.clear()
                hit.update(d)
                if page:
                    hit["page"] = page
            stored.append(hit)
        blocks.sort(key=lambda b: (px(b)[1], px(b)[0]))
        self.template["grids"]["choices"] = blocks if len(blocks) > 1 else blocks[0]
        return stored

    def _assign_choices(self, g, idx):
        dlg = _SimpleForm(self.root, "选择题网格设置", [
            ("题数(行数)", str(max(g["rows"], g["cols"]))),
            ("选项数", "4"),
            ("选项(逗号分隔)", "A,B,C,D"),
        ])
        if not dlg.ok:
            return None
        questions, options_n, options = dlg.values
        # 行=题 列=选项 是默认；若用户点了行列互换则反之
        if self.transpose_var.get():
            rows, cols = int(options_n), int(questions)
        else:
            rows, cols = int(questions), int(options_n)
        opt_list = [x.strip() for x in options.split(",")]
        d = self._grid_def_pixel(g, rows=rows, cols=cols, labels=opt_list)
        d["options"] = opt_list
        return self._merge_choices([d])[0]

    def _assign_choices_multi(self, grids, idxs):
        """把多个网格（分块排版的选择题）合并为一个 choices 列表。
        所有块共享相同的选项数和选项标签；题号按块的 (y,x) 位置自动排序。"""
        dlg = _SimpleForm(self.root, f"选择题（{len(grids)}块合并）设置", [
            ("每块题数", str(max(grids[0]["rows"], grids[0]["cols"]))),
            ("选项数", "4"),
            ("选项(逗号分隔)", "A,B,C,D"),
        ])
        if not dlg.ok:
            return None
        per_block, options_n, options = dlg.values
        per_block, options_n = int(per_block), int(options_n)
        opt_list = [x.strip() for x in options.split(",")]
        defs = []
        for g in grids:
            if self.transpose_var.get():
                rows, cols = options_n, per_block
            else:
                rows, cols = per_block, options_n
            d = self._grid_def_pixel(g, rows=rows, cols=cols, labels=opt_list)
            d["options"] = opt_list
            defs.append(d)
        return self._merge_choices(defs)

    def _assign_sub_score(self, g, idx):
        # 判断是否为横向分数条（单行多列），给出更合适的默认值
        is_strip = g["rows"] == 1 and g["cols"] > 5
        if is_strip:
            # 横向分数条：1 个数位，候选值沿列方向
            default_cols = str(g["cols"])          # 候选值个数
            default_rows = "1"                      # 数位个数
            default_axis = "cols"
            # 这批答题卡分数条印刷方向是左→右 25,24,…,0（恒降序）
            default_labels = ",".join(str(i) for i in range(g["cols"] - 1, -1, -1))
        else:
            default_cols = str(g["cols"])
            default_rows = str(g["rows"])
            default_axis = "rows"
            default_labels = "0,1,2,3,4,5,6,7,8,9"
        dlg = _SimpleForm(self.root, "主观分网格设置", [
            ("大题名(如 主观1)", "主观1"),
            ("数位个数(每大题几位数)", default_rows),
            ("候选值个数(通常10；分数条=26)", default_cols),
            ("候选值方向（行/列）", "行" if default_axis == "rows" else "列"),
            ("候选值标签(逗号分隔)", default_labels),
        ])
        if not dlg.ok:
            return None
        name, cols, rows, axis, labels = dlg.values
        axis = "rows" if axis.strip() in ("行", "rows") else "cols"
        # 读取端约定：value_axis=rows 时数位=cols、候选值=rows；
        # value_axis=cols 时反过来（数位=rows、候选值=cols）。
        # 表单顺序是(数位, 候选值)，故「列」方向需对调，否则横排分数条行列颠倒。
        if axis == "cols":
            cols, rows = rows, cols
        self.template["sub_score_grids"][name] = self._grid_def_pixel(
            g, rows=int(rows), cols=int(cols), value_axis=axis,
            labels=[x.strip() for x in labels.split(",")])
        return name

    # ---------------- 手动框选 ----------------
    def toggle_manual(self):
        self.manual_mode = not self.manual_mode
        self.manual_pts = []
        self.status.config(text=("手动框选模式：请依次点击网格左上角、右下角的气泡中心"
                                 if self.manual_mode else "手动框选已取消"))

    # ---------------- 框选主观答题区（拖矩形）----------------
    def toggle_rect_mode(self):
        self.rect_mode = not self.rect_mode
        self.rect_start = None
        self.rect_current = None
        if self.rect_mode:
            self.manual_mode = False  # 互斥
            self.rect_grid_mode = False
            self.manual_pts = []
            self.status.config(text="框选主观答题区(LLM用)：只框学生书写区域，"
                                    "不要框上面的分数条！松开后填题号/满分/参考答案")
        else:
            self.status.config(text="框选主观答题区已取消")

    # ---------------- 框选网格区域（拖矩形，自动识别行列）----------------
    def toggle_rect_grid_mode(self):
        self.rect_grid_mode = not self.rect_grid_mode
        self.rect_start = None
        self.rect_current = None
        if self.rect_grid_mode:
            self.manual_mode = False
            self.rect_mode = False
            self.manual_pts = []
            self.status.config(text="框选网格区域：拖矩形罩住一个网格（如选择题某一块、"
                                    "考号区、分数条），松开后自动识别行列并选择用途")
        else:
            self.status.config(text="框选网格区域已取消")

    def toggle_page(self):
        self.current_page = "back" if self.current_page == "front" else "front"
        self.page_label.config(text=f"当前面：{'正面' if self.current_page=='front' else '背面'}")
        self.status.config(text=f"已切换到{'正面' if self.current_page=='front' else '背面'}，"
                                    f"请打开对应面的图继续框选主观答题区")

    def on_press(self, event):
        if (not self.rect_mode and not self.rect_grid_mode) or self.img is None:
            return
        self.rect_start = (event.x / self.scale, event.y / self.scale)
        self.rect_current = self.rect_start

    def on_drag(self, event):
        if (not self.rect_mode and not self.rect_grid_mode) or self.rect_start is None:
            return
        self.rect_current = (event.x / self.scale, event.y / self.scale)
        self.redraw()

    def on_release(self, event):
        if (not self.rect_mode and not self.rect_grid_mode) or self.rect_start is None or self.img is None:
            return
        p2 = (event.x / self.scale, event.y / self.scale)
        p1 = self.rect_start
        self.rect_start = None
        self.rect_current = None
        # 太小的框忽略
        if abs(p2[0]-p1[0]) < 10 or abs(p2[1]-p1[1]) < 10:
            self.redraw()
            return

        if self.rect_grid_mode:
            self._handle_rect_grid(p1, p2)
            return

        # rect_mode: 主观答题区
        dlg = _SimpleForm(self.root, "主观答题区设置", [
            ("题号(如 主观1)", "主观1"),
            ("满分", "10"),
            ("题干(可空)", ""),
            ("参考答案/评分标准(可空)", ""),
            ("所在面（正面/背面）", "正面" if self.current_page == "front" else "背面"),
        ])
        if not dlg.ok:
            self.redraw()
            return
        name, mx, prob, ans, page = dlg.values
        page = "front" if page.strip() in ("正面", "front") else "back"
        try:
            mx = float(mx)
        except ValueError:
            messagebox.showerror("错误", "满分必须是数字")
            self.redraw()
            return
        rect = tmpl.rect_from_two_points(p1, p2)
        self.template["essay_regions"][name] = {
            "rect": rect["rect"], "_pixel_mode": True,
            "max_score": mx, "problem": prob.strip(),
            "answer": ans.strip(), "page": page,
        }
        self.template["score_scheme"]["subjective_max"][name] = mx
        self.template["score_scheme"]["subjective_mode"] = "llm"
        if page == "back" and "back" not in self.template.setdefault("pages", ["front"]):
            self.template["pages"].append("back")
        self.rect_mode = False
        self.status.config(text=f"已添加主观答题区 {name}（满分{mx}，{page}面）。"
                                f"同一模板还可把分数条设为「主观分」，"
                                f"两种批改方式通用，阅卷时自由切换")
        self.redraw()

    def _handle_rect_grid(self, p1, p2):
        """拖矩形罩住一个网格区域，自动检测其中的气泡并聚类成网格。
        为保证阈值稳定，气泡在整张图上检测后按矩形过滤。"""
        x1, y1 = int(min(p1[0], p2[0])), int(min(p1[1], p2[1]))
        x2, y2 = int(max(p1[0], p2[0])), int(max(p1[1], p2[1]))
        H, W = self.img.shape[:2]
        x1, y1 = max(0, x1), max(0, y1)
        x2, y2 = min(W, x2), min(H, y2)
        if x2 - x1 < 20 or y2 - y1 < 20:
            self.status.config(text="框选区域太小")
            self.redraw()
            return
        # 在整图上检测气泡（阈值稳定），再按矩形过滤
        gray_full = omr.to_gray(self.img)
        all_bubbles = omr.find_bubbles(gray_full)
        bubbles = [b for b in all_bubbles
                   if x1 <= b[0] <= x2 and y1 <= b[1] <= y2]
        g = self._grid_from_bubbles(bubbles) if len(bubbles) >= 4 else None
        # 无论检测成功与否，都让用户确认/修正行列数（浅印/粘连会漏检）
        g = self._confirm_grid_count(g, (x1, y1, x2, y2))
        if g is None:
            self.status.config(text="已取消框选")
            self.redraw()
            return
        g["_note"] = "矩形框选"
        self.manual_grids.append(g)
        self._refresh_listbox()
        self.redraw()
        self.rect_grid_mode = False
        # 直接让用户选用途，一步到位（不用再回列表选）
        self._pick_role_for_grid(g)

    def _confirm_grid_count(self, g, rect):
        """拖框识别后让用户确认/修正行列数。
        g 为检测到的网格（None 表示检测失败），rect=(x1,y1,x2,y2) 框选范围。
        修正行列数时用检测到的首末行/列中心重新均分步距；
        检测失败时按框几何+手填行列数直接建网格。
        返回最终网格 dict，取消返回 None。"""
        dlg = tk.Toplevel(self.root)
        dlg.title("确认网格行列数")
        dlg.resizable(False, False)
        result = {"ok": False}
        det = ("该区域未检测到规则网格，请按实际行列数填写"
               if g is None else
               f"自动识别为 {g['rows']} 行 × {g['cols']} 列，与实际不符请修改")
        ttk.Label(dlg, text=det, padding=10).pack()
        frm = ttk.Frame(dlg, padding=6)
        frm.pack()
        rows_var = tk.StringVar(value=str(g["rows"]) if g else "")
        cols_var = tk.StringVar(value=str(g["cols"]) if g else "")
        ttk.Label(frm, text="行数:").grid(row=0, column=0)
        er = ttk.Entry(frm, textvariable=rows_var, width=6)
        er.grid(row=0, column=1, padx=4)
        ttk.Label(frm, text="列数:").grid(row=0, column=2)
        ttk.Entry(frm, textvariable=cols_var, width=6).grid(row=0, column=3, padx=4)

        def ok():
            try:
                r = int(rows_var.get())
                c = int(cols_var.get())
                if r < 1 or c < 1 or r * c < 2:
                    raise ValueError
            except ValueError:
                messagebox.showerror("错误", "行列数须为正整数，且行×列≥2",
                                     parent=dlg)
                return
            result["ok"] = True
            result["rows"] = r
            result["cols"] = c
            dlg.destroy()

        btns = ttk.Frame(dlg, padding=6)
        btns.pack()
        ttk.Button(btns, text="确定", width=10, command=ok).grid(
            row=0, column=0, padx=4)
        ttk.Button(btns, text="取消", width=10,
                   command=dlg.destroy).grid(row=0, column=1, padx=4)
        dlg.bind("<Return>", lambda _e: ok())
        er.focus_set()
        dlg.transient(self.root)
        dlg.grab_set()
        self.root.wait_window(dlg)
        if not result["ok"]:
            return None
        rows, cols = result["rows"], result["cols"]
        if g is None:
            # 检测失败：用框边界作为首行/末行、首列/末列中心
            x1, y1, x2, y2 = rect
            sx = (x2 - x1) / (cols - 1) if cols > 1 else 0.0
            sy = (y2 - y1) / (rows - 1) if rows > 1 else 0.0
            return {"rows": rows, "cols": cols,
                    "origin": (float(x1), float(y1)),
                    "step": (float(sx), float(sy)),
                    "radius": max(sx, sy) * 0.32 if (sx or sy) else 8.0}
        # 检测成功：修正行列数时用首末中心重新均分步距
        cc = g.pop("_cc", None)
        rc = g.pop("_rc", None)
        sx, sy = g["step"]
        if cols != g["cols"] and cc and cols > 1:
            sx = (cc[-1] - cc[0]) / (cols - 1)
        if rows != g["rows"] and rc and rows > 1:
            sy = (rc[-1] - rc[0]) / (rows - 1)
        g.update({"rows": rows, "cols": cols, "step": (float(sx), float(sy))})
        return g

    def _pick_role_for_grid(self, g):
        """拖框识别出网格后，弹框让用户选用途并直接分配。"""
        role = self._ask_role(f"已识别 {g['rows']}行×{g['cols']}列，设为：")
        if role is None:
            self.status.config(text="已取消，可在左侧手动分配该网格")
            return
        try:
            if role == "student_no":
                if not self._assign_student_no(g, -1):
                    return
                g["_note"] = "考号"
                g["_def"] = {"role": "student_no"}
            elif role == "choices":
                d = self._assign_choices(g, -1)
                if d is None:
                    return
                g["_note"] = "选择题"
                g["_def"] = {"role": "choices", "def": d}
            elif role == "sub_score":
                name = self._assign_sub_score(g, -1)
                if name is None:
                    return
                g["_note"] = "主观分"
                g["_def"] = {"role": "sub_score", "name": name}
        except Exception as e:
            messagebox.showerror("分配失败", str(e))
            return
        self._refresh_listbox()
        self.redraw()
        self.status.config(text=f"已设为{'考号' if role=='student_no' else '选择题' if role=='choices' else '主观分'}")

    @staticmethod
    def _ask_role(prompt):
        """弹一个三选一对话框，返回 'student_no'/'choices'/'sub_score' 或 None。"""
        dlg = tk.Toplevel()
        dlg.title("选择用途")
        dlg.result = None
        ttk.Label(dlg, text=prompt, padding=10).pack()
        frm = ttk.Frame(dlg, padding=6)
        frm.pack()

        def pick(r):
            dlg.result = r
            dlg.destroy()

        ttk.Button(frm, text="考号", width=12,
                   command=lambda: pick("student_no")).grid(row=0, column=0, padx=4)
        ttk.Button(frm, text="选择题", width=12,
                   command=lambda: pick("choices")).grid(row=0, column=1, padx=4)
        ttk.Button(frm, text="主观分", width=12,
                   command=lambda: pick("sub_score")).grid(row=0, column=2, padx=4)
        ttk.Button(frm, text="取消", width=12,
                   command=dlg.destroy).grid(row=1, column=1, pady=(6, 0))
        dlg.grab_set()
        dlg.wait_window()
        return dlg.result

    @staticmethod
    def _grid_from_bubbles(bubbles):
        """从一组气泡点聚类成网格定义（像素坐标）。返回 dict 或 None。"""
        import numpy as np
        # 过滤小半径噪声（数字/字母的小圆圈），用中位半径作基准
        # （避免大圆气泡把方括号误杀）
        if not bubbles:
            return None
        radii_sorted = sorted(b[2] for b in bubbles)
        med_r0 = radii_sorted[len(radii_sorted) // 2]
        bubbles = [b for b in bubbles if b[2] >= med_r0 * 0.5]
        if len(bubbles) < 4:
            return None
        pts = np.array([[b[0], b[1]] for b in bubbles], dtype=float)
        radii = np.array([b[2] for b in bubbles])
        med_r = float(np.median(radii))
        # 按 y 聚成行
        ys = pts[:, 1]
        order = np.argsort(ys)
        ys_sorted = ys[order]
        diffs = np.diff(ys_sorted)
        diffs = diffs[diffs > med_r * 0.3]
        ref_row = float(np.median(diffs)) if diffs.size else med_r * 2
        row_tol = max(ref_row * 0.6, med_r * 0.8)
        row_groups = []
        cur = [order[0]]
        for k in range(1, len(order)):
            if ys_sorted[k] - ys_sorted[k - 1] <= row_tol:
                cur.append(order[k])
            else:
                row_groups.append(cur)
                cur = [order[k]]
        row_groups.append(cur)
        row_centers = [float(np.mean(pts[rg, 1])) for rg in row_groups]
        # 按 x 聚成列（用所有点的 x）
        xs = pts[:, 0]
        x_order = np.argsort(xs)
        xs_sorted = xs[x_order]
        dxs = np.diff(xs_sorted)
        dxs = dxs[dxs > med_r * 0.3]
        ref_col = float(np.median(dxs)) if dxs.size else med_r * 2
        col_tol = max(ref_col * 0.6, med_r * 0.8)
        col_groups = []
        cur = [x_order[0]]
        for k in range(1, len(x_order)):
            if xs_sorted[k] - xs_sorted[k - 1] <= col_tol:
                cur.append(x_order[k])
            else:
                col_groups.append(cur)
                cur = [x_order[k]]
        col_groups.append(cur)
        col_centers = [float(np.mean(pts[cg, 0])) for cg in col_groups]
        nrows, ncols = len(row_centers), len(col_centers)
        if nrows < 1 or ncols < 1 or nrows * ncols < 2:
            return None
        dx = float(np.median(np.diff(col_centers))) if ncols > 1 else ref_col
        dy = float(np.median(np.diff(row_centers))) if nrows > 1 else ref_row
        return {
            "rows": nrows, "cols": ncols,
            "origin": (float(col_centers[0]), float(row_centers[0])),
            "step": (dx, dy), "radius": med_r,
            # 行列中心列表：用户修正行列数后用来重新均分步距（用完即删）
            "_cc": [float(c) for c in col_centers],
            "_rc": [float(r) for r in row_centers],
        }

    def on_click(self, event):
        if self.rect_mode or self.rect_grid_mode:
            return  # 拖矩形模式由 on_press/on_release 处理
        if not self.manual_mode or self.img is None:
            return
        ix = event.x / self.scale
        iy = event.y / self.scale
        self.manual_pts.append((ix, iy))
        if len(self.manual_pts) == 2:
            p1, p2 = self.manual_pts
            dlg = _SimpleForm(self.root, "手动网格设置", [
                ("行数", "10"), ("列数", "2"), ("用途（考号/选择题/主观分）", "主观分"),
                ("大题名(主观分用)", "主观1"),
            ])
            self.manual_pts = []
            if not dlg.ok:
                self.manual_mode = False
                return
            rows, cols, role, name = dlg.values
            rows, cols = int(rows), int(cols)
            role_map = {"考号": "student_no", "选择题": "choices", "主观分": "sub_score"}
            role = role_map.get(role.strip(), "sub_score")
            g = tmpl.grid_from_two_points(p1, p2, rows, cols)
            g["rows"], g["cols"] = rows, cols
            if role == "student_no":
                self.template["grids"]["student_no"] = dict(
                    g, value_axis="rows",
                    value_labels=[str(i) for i in range(10)])
                g["_note"] = "考号"
                g["_def"] = {"role": "student_no"}
            elif role == "choices":
                g2 = dict(g)
                g2["options"] = ["A", "B", "C", "D"]
                g2 = self._merge_choices([g2])[0]
                g2["_note"] = "选择题"
                g = g2
                g["_def"] = {"role": "choices", "def": g2}
            else:
                self.template["sub_score_grids"][name] = dict(
                    g, value_axis="rows", value_labels=[str(i) for i in range(10)])
                g["_note"] = f"主观分:{name}"
                g["_def"] = {"role": "sub_score", "name": name}
            self.manual_grids.append(g)
            self.manual_mode = False
            self._refresh_listbox()
            self.redraw()
            self.status.config(text=f"已创建手动网格（{rows}行×{cols}列）")

    # ---------------- 显示 ----------------
    def _on_resize(self, _evt=None):
        if self.img is not None:
            self.redraw()

    def redraw(self):
        if self.img is None:
            return
        try:
            self._redraw_impl()
        except Exception as e:
            # 无控制台的 exe 里 Tk 回调异常只会写 stderr（不可见）→ 弹窗暴露一次
            if not getattr(self, "_redraw_err_shown", False):
                self._redraw_err_shown = True
                import traceback
                messagebox.showerror(
                    "显示出错",
                    f"画布刷新失败（图片仍已载入）：\n{e}\n\n"
                    f"{traceback.format_exc()[-500:]}",
                    parent=self.root)

    def _redraw_impl(self):
        if self.img is None:
            return
        H, W = self.img.shape[:2]
        cw = max(200, self.canvas.winfo_width() - 10)
        ch = max(200, self.canvas.winfo_height() - 10)
        self.scale = min(cw / W, ch / H)
        disp_w, disp_h = int(W * self.scale), int(H * self.scale)
        rgb = cv2.cvtColor(self.img, cv2.COLOR_BGR2RGB)
        pil = Image.fromarray(rgb).resize((disp_w, disp_h), Image.LANCZOS)

        # 画自动检测网格
        import PIL.ImageDraw
        d = PIL.ImageDraw.Draw(pil)
        colors = {None: (200, 200, 0), "考号": (0, 0, 255),
                  "选择题": (0, 150, 0), "主观分": (220, 0, 0),
                  "忽略": (128, 128, 128), "已忽略": (128, 128, 128)}
        sel = set(self.listbox.curselection())
        for i, g in enumerate(self.grids):
            role = self.assigned[i]
            color = colors.get(role, (200, 200, 0))
            self._draw_grid(d, g, color, f"G{i}", selected=(i in sel))
        for i, g in enumerate(self.manual_grids):
            mi = i + len(self.grids)
            self._draw_grid(d, g, (0, 0, 200), f"M{i}", selected=(mi in sel))
        if self.manual_mode and len(self.manual_pts) == 1:
            x, y = self.manual_pts[0]
            d.ellipse([x * self.scale - 8, y * self.scale - 8,
                       x * self.scale + 8, y * self.scale + 8],
                      outline=(255, 0, 255), width=3)

        # 画主观答题区（手写型 essay_regions）
        for sid, reg in self.template.get("essay_regions", {}).items():
            rect = reg.get("rect")
            if not rect or len(rect) < 4:
                continue
            if reg.get("_pixel_mode"):
                x1, y1, x2, y2 = rect
            else:
                x1, y1, x2, y2 = rect[0] * W, rect[1] * H, rect[2] * W, rect[3] * H
            d.rectangle([x1 * self.scale, y1 * self.scale,
                          x2 * self.scale, y2 * self.scale],
                         outline=(160, 0, 200), width=3)
            d.text((x1 * self.scale + 2, y1 * self.scale + 2),
                   f"{sid}({reg.get('max_score', '?')})", fill=(160, 0, 200))
        # 拖动预览矩形
        if (self.rect_mode or self.rect_grid_mode) and self.rect_start and self.rect_current:
            x1, y1 = self.rect_start
            x2, y2 = self.rect_current
            color = (255, 100, 0) if self.rect_mode else (0, 120, 255)
            d.rectangle([x1 * self.scale, y1 * self.scale,
                         x2 * self.scale, y2 * self.scale],
                        outline=color, width=2)

        self.disp = ImageTk.PhotoImage(pil)
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, anchor="nw", image=self.disp)

    def _draw_grid(self, d, g, color, label, selected=False):
        ox, oy = g["origin"]
        sx, sy = g["step"]
        rows, cols = g["rows"], g["cols"]
        x0 = (ox - sx * 0.5) * self.scale
        y0 = (oy - sy * 0.5) * self.scale
        x1 = (ox + (cols - 1) * sx + sx * 0.5) * self.scale
        y1 = (oy + (rows - 1) * sy + sy * 0.5) * self.scale
        width = 5 if selected else 3
        d.rectangle([x0, y0, x1, y1], outline=color, width=width)
        if selected:
            # 选中时外加一圈白色描边，更醒目
            d.rectangle([x0 - 3, y0 - 3, x1 + 3, y1 + 3], outline=(255, 255, 255), width=2)
        d.text((x0 + 2, y0 + 2), label, fill=color)

    def on_motion(self, event):
        if self.img is None:
            return
        ix = int(event.x / self.scale)
        iy = int(event.y / self.scale)
        if ix == self.last_cursor:
            return
        self.last_cursor = ix
        # 放大镜
        H, W = self.img.shape[:2]
        half = 120
        x0 = max(0, min(W - half * 2, ix - half))
        y0 = max(0, min(H - half * 2, iy - half))
        crop = self.img[y0:y0 + half * 2, x0:x0 + half * 2]
        if crop.size == 0:
            return
        rgb = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
        pil = Image.fromarray(rgb).resize((300, 300), Image.NEAREST)
        if self.zoom_win is None:
            self.zoom_win = tk.Toplevel(self.root)
            self.zoom_win.title("放大")
            self.zoom_win.geometry("310x310")
            self.zoom_canvas = tk.Label(self.zoom_win)
            self.zoom_canvas.pack()
        self.zoom_photo = ImageTk.PhotoImage(pil)
        self.zoom_canvas.config(image=self.zoom_photo)

    # ---------------- 保存 ----------------
    def save_template(self):
        if self.img is None:
            messagebox.showwarning("提示", "请先打开答题卡图或载入模板预览")
            return
        if not self.template.get("grids") and not self.template.get("sub_score_grids"):
            messagebox.showwarning("提示", "还没有分配任何网格")
            return
        H, W = self.img.shape[:2]
        self.template["name"] = self.tpl_name_var.get() or "未命名"
        d = self.cfg["paths"]["templates_dir"]
        os.makedirs(d, exist_ok=True)
        if self._template_path:
            # 编辑已有模板：原文件、原扩展名原地保存，避免多出一份 .txt
            path = self._template_path
        else:
            # txt=UTF-8 JSON（阅卷精灵同款格式，记事本可看）
            path = os.path.join(d, self.template["name"] + ".txt")
        try:
            tmpl.normalize_pixel_grids(self.template, W, H)
            # 内置预览图：编辑模板时当底图显示，识别完全不读它。
            # 预览图当底图再保存时跳过重嵌，避免反复压缩损失清晰度
            if self._img_is_real or not self.template.get("preview_jpg"):
                try:
                    tmpl.embed_preview(self.template, self.img)
                except Exception:
                    pass
            # 嵌入印刷参考块（v1.12.0）：识别时每张卡按印刷纹理相位相关
            # 校准套准漂移，防密行距考号「0」读成「1」；旧模板无此字段不影响。
            # 已有参考块就保留（从预览图重嵌会降质）；旧模板首次带真图保存才补嵌。
            if not self.template.get("reg_patch") and self._img_is_real:
                try:
                    if not omr.embed_reg_patch(self.template,
                                               omr.to_gray(self.img)):
                        self.status.config(text="已保存（未嵌入参考块：未检测到网格）")
                except Exception as embed_err:
                    from .logutil import log_exc
                    log_exc("嵌入参考块失败", embed_err)
                    self.status.config(text="已保存（未嵌入参考块，详见日志）")
            tmpl.save_template(self.template, path)
        except Exception as e:
            import traceback
            messagebox.showerror("保存失败",
                f"模板保存出错：\n{e}\n\n{traceback.format_exc()}")
            return
        # 确认文件确实写入了
        if not os.path.exists(path):
            messagebox.showerror("保存失败",
                f"文件未创建，可能路径无写权限：\n{path}")
            return
        size_kb = os.path.getsize(path) / 1024.0
        messagebox.showinfo("完成", f"模板已{'更新' if self._template_path else '保存'}：\n"
                                    f"{path}\n（{size_kb:.0f} KB，已内置预览图，"
                                    "以后编辑不用再找扫描图）\n\n"
                                    "下一步：在主界面选择该模板，扫描并识别。")
        self.saved_callback = getattr(self, "saved_callback", None)
        self.root.destroy()


class _SimpleForm(tk.Toplevel):
    """简单的多字段输入弹窗。"""

    def __init__(self, parent, title, fields):
        super().__init__(parent)
        self.title(title)
        self.ok = False
        self.entries = []
        self.values = []
        frm = ttk.Frame(self, padding=10)
        frm.pack(fill="both", expand=True)
        for label, default in fields:
            ttk.Label(frm, text=label).grid(sticky="w", pady=2)
            var = tk.StringVar(value=default)
            e = ttk.Entry(frm, textvariable=var, width=36)
            e.grid(sticky="we", pady=2)
            self.entries.append(var)
        btns = ttk.Frame(frm)
        btns.grid(sticky="e", pady=(10, 0))
        ttk.Button(btns, text="确定", command=self._ok).pack(side="left", padx=4)
        ttk.Button(btns, text="取消", command=self._cancel).pack(side="left")
        self.grab_set()
        self.wait_window()

    def _ok(self):
        self.ok = True
        self.values = [v.get() for v in self.entries]
        self.destroy()

    def _cancel(self):
        self.destroy()


def run(image_path=None):
    root = tk.Tk()
    theme.apply(root)
    CalibApp(root, image_path)
    root.mainloop()


if __name__ == "__main__":
    import sys
    path = sys.argv[1] if len(sys.argv) > 1 else None
    run(path)
