# -*- coding: utf-8 -*-
"""portrait_dialogs.py — 学情画像·客观题知识点映射与掌握视图（v1.29.0；
v1.30.0 加 Word 试卷直读与班级批量打印）。

_ObjKpDialog：两种进卷方式——①「读取 Word 试卷」（docx→PDF→整页图喂
视觉模型，Equation 公式原样可见，粘贴必丢公式的问题绕开）；②粘贴整卷
选择题文字 → AI 一次调用生成每题每个选项对应的知识点（候选限定学科
知识点清单，防自造名词）→ 可双击改 → 保存到画像库 objective_options。
保存后过卡按学生选择查表入库（objective_answers），零 token——这是与
逐生送分析的韵味差别：映射是「每卷一次」，作答入库是「纯查表」。

_KpMasteryDialog：纯读画像库出表——整体薄弱知识点排行 + 按考号查单个
学生的薄弱点。生成画像时只调库，不再耗 token。

_BatchPortraitDialog（v1.30.0）：按班级批量出学情画像——树形勾选学生
（默认全选，可只挑一部分）→ 逐生按口径出画像页合成一个 PDF（每页页眉
带姓名考号）→ GDI 直打默认打印机或仅生成 PDF 核对。
"""
import os
import shutil
import tempfile
import threading
import datetime
import tkinter as tk
from . import theme
from tkinter import ttk, messagebox, filedialog

from .llm_client import LocalLLM


class _ObjKpDialog(tk.Toplevel):
    """客观题选项→知识点一次性映射对话框（文字粘贴 / Word 试卷两条路）。"""

    def __init__(self, parent, app):
        super().__init__(parent)
        self.title("客观题知识点映射（每卷一次；保存后过卡零 token）")
        self.app = app
        self.geometry("980x700")
        self.transient(parent)
        self._doc_images = []          # Word 试卷整页图（读取后非空）
        self._doc_dir = ""             # 页图临时目录（关窗清理）
        frm = ttk.Frame(self, padding=8)
        frm.pack(fill="both", expand=True)
        big = ("Microsoft YaHei", 11)
        ttk.Label(frm, font=big, justify="left", text=(
            "两种进卷方式（二选一，Word 优先——公式不丢）：\n"
            "① 点「读取 Word 试卷」选 .docx/.doc：自动转整页图片喂视觉模型，"
            "公式、图示原样可见（需本机装 Word）；\n"
            "② 或把整卷选择题文字粘贴到下面。点「AI 分析」后每题每个选项的"
            "知识点一次生成（只这一次耗 token）。\n"
            "正确选项=考查知识点，错误选项=误区知识点。双击表格「知识点」可改；"
            "保存后过卡自动按学生选择入库。")).pack(anchor="w", pady=(0, 4))
        self.txt = tk.Text(frm, height=12, wrap="word")
        self.txt.pack(fill="both", expand=False)
        btns = ttk.Frame(frm)
        btns.pack(fill="x", pady=4)
        ttk.Button(btns, text="读取 Word 试卷",
                   command=self._load_docx).pack(side="left")
        ttk.Button(btns, text="AI 分析各选项知识点",
                   command=self._ai_analyze).pack(side="left", padx=8)
        ttk.Button(btns, text="保存映射", command=self._save).pack(
            side="left", padx=8)
        ttk.Button(btns, text="关闭", command=self.destroy).pack(side="left")
        self.status = ttk.Label(frm, text="", foreground=theme.OK)
        self.status.pack(fill="x")
        cols = ("题号", "选项", "知识点", "正确答案")
        self.tree = ttk.Treeview(frm, columns=cols, show="headings", height=14)
        for c, w in zip(cols, (60, 60, 560, 80)):
            self.tree.heading(c, text=c)
            self.tree.column(c, width=w, anchor="center")
        self.tree.pack(fill="both", expand=True, pady=(4, 0))
        self.tree.bind("<Double-1>", self._edit_kp)
        self._ai_done = None
        self._db = None
        from . import portrait_db
        self.pdb = portrait_db
        subject = app.subject_name or "未分科"
        existing = portrait_db.get_option_kp(subject, app._exam_tag())
        if existing:
            self._fill_from_db(existing)
            self.status.config(
                text=f"本卷已有映射 {sum(len(v) for v in existing.values())} 条"
                     "（可增改后重新保存）")

    # ---- 表格填充 ----
    def _row_insert(self, no, letter, kp, ans):
        self.tree.insert("", "end", values=(no, letter, kp, ans))

    def _fill_from_db(self, mapping):
        for q in sorted(mapping):
            for letter in sorted(mapping[q]):
                _code, name, is_ans = mapping[q][letter]
                self._row_insert(q, letter, name, "✓" if is_ans else "")

    def _fill_from_ai(self, result):
        answer_by_no = {int(q): str(v) for q, v in
                        self.app.answer_key.items()}
        self.tree.delete(*self.tree.get_children())
        for item in result["questions"]:
            no = item["no"]
            ans = answer_by_no.get(no, "")
            for o in item["options"]:
                self._row_insert(no, o["letter"], o["kp"],
                                 "✓" if o["letter"] == ans else "")

    def _edit_kp(self, _e=None):
        iid = self.tree.focus()
        if not iid:
            return
        try:
            col = self.tree.identify_column(
                self.tree.winfo_pointerx() - self.tree.winfo_rootx())
        except Exception:
            col = "#3"
        ci = int(col[1:]) - 1 if col.startswith("#") else -1
        if ci != 2:                       # 只开放双击改「知识点」列
            return
        import tkinter.simpledialog as sd
        vals = list(self.tree.item(iid, "values"))
        new = sd.askstring("改知识点", "知识点名称：",
                           initialvalue=vals[2], parent=self)
        if new is not None and new.strip():
            vals[2] = new.strip()
            self.tree.item(iid, values=vals)

    # ---- 读取 Word 试卷（v1.30.0） ----
    def _load_docx(self):
        """选 docx → Word COM 转 PDF → 整页 PNG（worker 线程，几秒钟）。"""
        path = filedialog.askopenfilename(
            parent=self, title="选 Word 试卷（选择题部分）",
            filetypes=[("Word 文档", "*.docx *.doc"), ("所有文件", "*.*")])
        if not path:
            return
        self.status.config(text="读取 Word 试卷中…（转 PDF + 出页图，几秒钟）",
                           foreground=theme.WARN)
        from . import docx_paper

        def worker():
            try:
                doc_dir = tempfile.mkdtemp(prefix="kp_paper_")
                imgs = docx_paper.paper_page_images(path, doc_dir)
                self._doc_dir = doc_dir
                self._doc_images = imgs
                n = len(imgs)
                msg = (f"已读取 {n} 页试卷图，点「AI 分析各选项知识点」"
                       "（视觉模型读题，公式不丢）")
            except Exception as e:
                self._doc_images = []
                msg = f"err:{e}"
            self.after(0, lambda: self._docx_done(msg))
        threading.Thread(target=worker, daemon=True).start()

    def _docx_done(self, msg):
        if msg.startswith("err:"):
            self._doc_images = []
            self.status.config(text="", foreground=theme.OK)
            messagebox.showwarning("读取 Word 试卷", msg[4:], parent=self)
            return
        self.status.config(text=msg, foreground=theme.OK)

    def destroy(self):
        if self._doc_dir:
            shutil.rmtree(self._doc_dir, ignore_errors=True)
        tk.Toplevel.destroy(self)

    # ---- AI 分析 ----
    def _ai_analyze(self):
        text = self.txt.get("1.0", "end")
        images = list(self._doc_images or [])
        if not images and not text.strip():
            messagebox.showwarning(
                "客观题知识点映射",
                "先粘贴整卷选择题文字，或点「读取 Word 试卷」选文档", parent=self)
            return
        app = self.app
        subject = app.subject_name or "未分科"
        questions = sorted((int(q), str(v)) for q, v in app.answer_key.items())
        kp_names = self.pdb.kp_name_list(subject)
        llm = LocalLLM({**app.cfg.get("llm", {}), "enabled": True})
        if not llm.base_url:
            messagebox.showwarning(
                "客观题知识点映射", "大模型没配置：请到「设置」页配好并保存",
                parent=self)
            return
        if images and text.strip():
            self.status.config(
                text="已按「Word 试卷」方式分析（粘贴的文字忽略；要按文字"
                     "分析请先关窗重开）", foreground=theme.WARN)
        else:
            self.status.config(
                text="分析中…（一次调用；模型慢时几十秒，请等提示）",
                foreground=theme.WARN)
        self._ai_done = None

        def worker():
            try:
                if images:
                    self._ai_done = llm.map_objective_kp_pages(
                        images, questions, subject, kp_names)
                else:
                    self._ai_done = llm.map_objective_kp(
                        text, questions, subject, kp_names)
            except Exception as e:
                self._ai_done = (False, str(e))
        threading.Thread(target=worker, daemon=True).start()

        def poll():
            if self._ai_done is None:
                self.after(300, poll)
                return
            ok, payload = self._ai_done
            if not ok:
                self.status.config(text=f"分析失败：{payload}",
                                   foreground=theme.DANGER)
                return
            self._fill_from_ai(payload)
            n = sum(len(x["options"]) for x in payload["questions"])
            self.status.config(
                text=f"已生成 {len(payload['questions'])} 题 / "
                     f"{n} 个选项的知识点（可双击改），记得点「保存映射」",
                foreground=theme.OK)
        self.after(300, poll)

    # ---- 保存 ----
    def _save(self):
        app = self.app
        subject = app.subject_name or "未分科"
        tag = app._exam_tag()
        rows, seen = [], set()
        for iid in self.tree.get_children():
            no, letter, kp, _ans = self.tree.item(iid, "values")
            q, letter = int(no), str(letter)
            if (q, letter) in seen or not kp:
                continue
            seen.add((q, letter))
            code = self.pdb.kp_code_by_name(kp)
            ans = str(app.answer_key.get(q, "") or "")
            rows.append((q, letter, code, kp, 1 if letter == ans else 0))
        if not rows:
            messagebox.showwarning("保存映射", "表格是空的（先 AI 分析或手填）",
                                   parent=self)
            return
        n = self.pdb.set_option_kp(subject, tag, rows)
        self.status.config(text=f"已保存 {n} 条映射（本卷）。过卡后点「计算成绩」"
                                "即自动按学生选择入库", foreground=theme.OK)
        messagebox.showinfo(
            "保存映射",
            f"已保存 {n} 条「选项→知识点」映射（本卷）。\n"
            "以后过这张卷：点「计算成绩」即自动按学生选择入画像库，零 token。",
            parent=self)


class _KpMasteryDialog(tk.Toplevel):
    """知识点掌握视图：纯读画像库 objective_answers 出表。"""

    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.title("学情画像 · 知识点掌握（客观题，读库出表零 token）")
        self.geometry("860x560")
        self.transient(parent)
        frm = ttk.Frame(self, padding=8)
        frm.pack(fill="both", expand=True)
        row = ttk.Frame(frm)
        row.pack(fill="x")
        ttk.Label(row, text="科目:").pack(side="left")
        self.subj = ttk.Entry(row, width=10)
        self.subj.insert(0, app.subject_name or "未分科")
        self.subj.pack(side="left", padx=4)
        ttk.Button(row, text="刷新统计", command=self._refresh).pack(
            side="left", padx=8)
        ttk.Label(row, text="    学生薄弱（考号）:").pack(side="left")
        self.no_var = tk.StringVar()
        ttk.Entry(row, textvariable=self.no_var, width=12).pack(side="left")
        ttk.Button(row, text="查薄弱", command=self._weak).pack(
            side="left", padx=4)
        cols = ("知识点", "作答次数", "错误次数", "错误率%")
        self.tree = ttk.Treeview(frm, columns=cols, show="headings", height=16)
        for c, w in zip(cols, (460, 90, 90, 90)):
            self.tree.heading(c, text=c)
            self.tree.column(c, width=w, anchor="center")
        self.tree.pack(fill="both", expand=True, pady=(6, 0))
        self.info = ttk.Label(frm, text="", foreground=theme.FG_2)
        self.info.pack(fill="x", pady=(4, 0))
        self._refresh()

    def _refresh(self):
        from . import portrait_db
        rows = portrait_db.kp_mastery_stats(self.subj.get().strip())
        self.tree.delete(*self.tree.get_children())
        for name, code, c, wrong, pct in rows:
            self.tree.insert("", "end", values=(name, c, wrong, pct))
        self.info.config(text=f"共 {len(rows)} 个知识点（按错误率降序；"
                              "数据来自过卡自动入库的客观题作答）")

    def _weak(self):
        from . import portrait_db
        no = self.no_var.get().strip()
        if not no:
            messagebox.showinfo("学生薄弱", "请输入考号", parent=self)
            return
        rows = portrait_db.student_kp_weak(no, self.subj.get().strip())
        if not rows:
            messagebox.showinfo(
                "学生薄弱", f"考号 {no} 在该科目下没有错题记录（或没入库）",
                parent=self)
            return
        top = tk.Toplevel(self)
        top.title(f"{no} · 薄弱知识点")
        top.geometry("620x420")
        txt = tk.Text(top, wrap="word", font=("Microsoft YaHei", 11))
        txt.pack(fill="both", expand=True)
        for i, (name, _code, c, chosen) in enumerate(rows, 1):
            txt.insert("end", f"{i}. {name}（错 {c} 次，最近选 {chosen}）\n")
        txt.config(state="disabled")


class _BatchPortraitDialog(tk.Toplevel):
    """按班级批量生成/打印学情画像（v1.30.0）。

    树形勾选（默认全选，点行切换 ☑/☐）→ 每名学生按所选内容（综合/
    学科/两者）与近期口径出画像页 → 合成一个 PDF（每页页眉带姓名考号，
    build_portrait_pdf 的四元组页）→「打印」走 report_pdf.print_pdf 的
    GDI 直打链路（不拉起 PDF 阅读器），或「仅生成 PDF」先核对。
    没有任何画像数据的学生跳过并在结果里点名。
    """

    CONTENT_CHOICES = ["综合+学科（两页）", "仅综合（跨学科）", "仅学科"]
    RECENT_CHOICES = ["近一个月", "近5次", "近10次"]
    RECENT_MAP = {"近一个月": ("month", 1), "近5次": ("times", 5),
                  "近10次": ("times", 10)}

    def __init__(self, parent, portrait_win):
        super().__init__(parent)
        self.pwin = portrait_win
        self.app = portrait_win.app
        self.title("学情画像 · 按班级批量打印")
        self.geometry("560x640")
        self.transient(parent)
        frm = ttk.Frame(self, padding=8)
        frm.pack(fill="both", expand=True)
        big = ("Microsoft YaHei", 11)

        row = ttk.Frame(frm)
        row.pack(fill="x", pady=2)
        ttk.Label(row, text="班级：", font=big).pack(side="left")
        self.cls_var = tk.StringVar()
        self.cls_cb = ttk.Combobox(row, textvariable=self.cls_var,
                                   state="readonly", width=12, font=big)
        self.cls_cb.pack(side="left", padx=(0, 10))
        self.cls_cb.bind("<<ComboboxSelected>>",
                         lambda e: self._load_students())
        ttk.Label(row, text="内容：", font=big).pack(side="left")
        self.content_var = tk.StringVar(value=self.CONTENT_CHOICES[0])
        ttk.Combobox(row, textvariable=self.content_var, state="readonly",
                     values=self.CONTENT_CHOICES, width=14,
                     font=big).pack(side="left", padx=(0, 10))
        ttk.Label(row, text="近期口径：", font=big).pack(side="left")
        self.recent_var = tk.StringVar(
            value=portrait_win.recent_var.get()
            if getattr(portrait_win, "recent_var", None) else "近一个月")
        ttk.Combobox(row, textvariable=self.recent_var, state="readonly",
                     values=self.RECENT_CHOICES, width=9,
                     font=big).pack(side="left")

        row2 = ttk.Frame(frm)
        row2.pack(fill="x", pady=2)
        ttk.Label(row2, text="科目：", font=big).pack(side="left")
        self.subj_var = tk.StringVar(value="全部")
        subj_values = list(getattr(portrait_win, "subject_cb", {})
                           .cget("values")) or ["全部"]
        ttk.Combobox(row2, textvariable=self.subj_var, width=10,
                     values=subj_values, font=big).pack(side="left")
        ttk.Label(row2, foreground=theme.FG_3,
                  text="（「仅学科」时科目须选具体的；=全部→只有综合页）"
                  ).pack(side="left", padx=8)

        tools = ttk.Frame(frm)
        tools.pack(fill="x", pady=(4, 2))
        ttk.Button(tools, text="全选",
                   command=lambda: self._set_all(True)).pack(
            side="left", padx=4)
        ttk.Button(tools, text="全不选",
                   command=lambda: self._set_all(False)).pack(
            side="left", padx=4)
        ttk.Label(tools, text="点学生行切换勾选",
                  foreground=theme.FG_3).pack(side="left", padx=8)

        cols = ("勾选", "考号", "姓名")
        self.tree = ttk.Treeview(frm, columns=cols, show="headings",
                                 height=18)
        for c, w in zip(cols, (50, 150, 150)):
            self.tree.heading(c, text=c)
            self.tree.column(c, width=w, anchor="center")
        self.tree.pack(fill="both", expand=True, pady=(4, 4))
        self.tree.bind("<Button-1>", self._toggle_row)

        btns = ttk.Frame(frm)
        btns.pack(fill="x", pady=4)
        self.btn_print = ttk.Button(btns, text="打印到默认打印机",
                                    command=lambda: self._run(print_it=True))
        self.btn_print.pack(side="left", padx=6, ipadx=8)
        self.btn_pdf = ttk.Button(btns, text="仅生成 PDF（核对用）",
                                  command=lambda: self._run(print_it=False))
        self.btn_pdf.pack(side="left", padx=6, ipadx=8)
        ttk.Button(btns, text="关闭", command=self.destroy).pack(
            side="left", padx=6)
        self.status = ttk.Label(frm, text="", foreground=theme.OK,
                                wraplength=520)
        self.status.pack(fill="x")

        self._load_classes()

    # ---- 学生树 ----
    def _load_classes(self):
        from . import portrait_db
        try:
            classes = portrait_db.list_classes()
        except Exception:
            classes = []
        self.cls_cb["values"] = classes
        if classes:
            self.cls_var.set(classes[0])
            self._load_students()
        else:
            self.status.config(
                text="画像库里还没有班级名单（先同步名单/扫卡出数据）",
                foreground=theme.DANGER)

    def _load_students(self):
        from . import portrait_db
        cls = self.cls_var.get()
        self.tree.delete(*self.tree.get_children())
        try:
            students = [(no, nm) for no, nm, cl
                        in portrait_db.list_students() if cl == cls]
        except Exception:
            students = []
        for no, nm in students:
            self.tree.insert("", "end", iid=f"{no}|{nm}",
                             values=("☑", no, nm), tags=("on",))
        self.status.config(
            text=f"{cls} 共 {len(students)} 人（默认全选；点行切换勾选）")

    def _toggle_row(self, event):
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        on = "on" in (self.tree.item(iid, "tags") or ())
        vals = list(self.tree.item(iid, "values"))
        vals[0] = "☐" if on else "☑"
        self.tree.item(iid, values=vals,
                       tags=("off",) if on else ("on",))
        return "break"          # 不进入选中态，纯当勾选框用

    def _set_all(self, on):
        for iid in self.tree.get_children():
            vals = list(self.tree.item(iid, "values"))
            vals[0] = "☑" if on else "☐"
            self.tree.item(iid, values=vals,
                           tags=("on",) if on else ("off",))

    def _selected(self):
        out = []
        for iid in self.tree.get_children():
            if "on" in (self.tree.item(iid, "tags") or ()):
                vals = self.tree.item(iid, "values")
                out.append((str(vals[1]), str(vals[2])))
        return out

    # ---- 批量生成（worker 线程：逐生查库 + 合 PDF + 直打） ----
    def _run(self, print_it):
        students = self._selected()
        if not students:
            messagebox.showinfo("按班级批量打印", "请先勾选学生", parent=self)
            return
        cls = self.cls_var.get()
        subj = self.subj_var.get()
        if subj == "全部":
            subj = ""
        content = self.content_var.get()
        recent, recent_n = self.RECENT_MAP.get(self.recent_var.get(),
                                               ("month", 1))
        # 内容→页组合（与主窗口「生成画像」同一套 query_portrait 口径）
        want_overall = content != "仅学科"
        want_subject = content != "仅综合（跨学科）" and bool(subj)
        if not (want_overall or want_subject):
            messagebox.showinfo(
                "按班级批量打印",
                "内容选了「仅学科」但科目是「全部」：请先选具体科目，"
                "或把内容改成「综合+学科」/「仅综合」", parent=self)
            return
        self.btn_print.config(state="disabled")
        self.btn_pdf.config(state="disabled")
        self.status.config(
            text=f"生成中…（{len(students)} 名学生，逐人查库合 PDF）",
            foreground=theme.WARN)
        threading.Thread(target=self._worker, daemon=True,
                         args=(students, cls, subj, want_overall,
                               want_subject, recent, recent_n,
                               print_it)).start()

    def _worker(self, students, cls, subj, want_overall, want_subject,
                recent, recent_n, print_it):
        """逐生出页 → 合一个 PDF（每页页眉带姓名考号）→ 需要时直打。"""
        from . import portrait_db, report_pdf
        from .gui import build_portrait_pdf
        pages, skipped = [], []
        subj_lbl = subj or "全部（综合）"
        for no, name in students:
            header = [
                f"学情画像 · {no} {name}",
                f"班级：{cls} ｜ 科目：{subj_lbl} ｜ 口径："
                f"{self.recent_var.get()} ｜ 生成时间："
                f"{datetime.datetime.now():%Y-%m-%d %H:%M}"]
            try:
                d_overall = (portrait_db.query_portrait(
                    "student", no, "", recent, recent_n, content="overall")
                    if want_overall else None)
                d_subject = (portrait_db.query_portrait(
                    "student", no, subj, recent, recent_n, content="subject")
                    if want_subject else None)
            except Exception:
                skipped.append(f"{name}（查询失败）")
                continue
            if ((d_overall is None or not d_overall.get("n_records"))
                    and (d_subject is None
                         or not d_subject.get("n_records"))):
                skipped.append(name)      # 一点数据都没有，不出空白画像页
                continue
            if d_overall is not None:
                pages.append(("dims", "整体画像（跨学科综合）",
                              d_overall, header))
            if d_subject is not None:
                pages.append(("dims", f"学科画像 · {subj}",
                              d_subject, header))
        if not pages:
            self.after(0, lambda: self._done(
                False, f"{cls} 勾选的学生都没有画像数据"
                "（用「智能阅主观题」扫一批卡后自动积累）", None))
            return
        out_dir = os.path.join(self.app.cfg["paths"]["output_dir"],
                               "portrait")
        os.makedirs(out_dir, exist_ok=True)
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        out = os.path.join(out_dir, f"学情画像_班级批量_{cls}_{ts}.pdf")
        try:
            build_portrait_pdf(
                out, [f"学情画像 · {cls}", f"生成时间：{ts}"], pages)
        except Exception as e:
            self.after(0, lambda: self._done(
                False, f"生成 PDF 失败：{e}", None))
            return
        print_msg = ""
        if print_it:
            try:
                report_pdf.print_pdf(out)
                print_msg = "，已发送到默认打印机"
            except Exception as e:
                print_msg = f"；打印失败（{e}），可点「仅生成 PDF」核对后手打"
        n_stu = len(students) - len(skipped)
        msg = (f"已生成 {out}\n（{n_stu} 名学生 / {len(pages)} 页"
               f"{print_msg}）"
               + (f"；跳过无数据：{'、'.join(skipped)}" if skipped else ""))
        self.after(0, lambda: self._done(True, msg, out))

    def _done(self, ok, msg, out_path):
        self.btn_print.config(state="normal")
        self.btn_pdf.config(state="normal")
        if not ok:
            self.status.config(text=msg, foreground=theme.DANGER)
            messagebox.showwarning("按班级批量打印", msg, parent=self)
            return
        self.status.config(text=msg.replace("\n", " "), foreground=theme.OK)
        if out_path and messagebox.askyesno(
                "按班级批量打印", msg + "\n\n要同时打开这个 PDF 核对吗？",
                parent=self):
            try:
                os.startfile(out_path)      # type: ignore[attr-defined]
            except Exception:
                pass
