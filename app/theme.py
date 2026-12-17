# -*- coding: utf-8 -*-
"""全局配色：仿 Qoder 亮色主题（白底 + 浅灰分隔 + 青绿点缀）。

为什么集中在这里：以前颜色散在 gui.py 里写死（76 处），改一处配色要翻
半个文件，还容易漏。2026-11-26 用户要求「整体配色和 UI 仿照 Qoder」，
所以：颜色常量 + ttk/tk 两套控件的样式统一由 apply() 负责，gui.py 只
从本模块取常量。

只动颜色，不动字体和布局尺寸（除表格行高）——避免连带把排版搞乱。
"""
import tkinter as tk
from tkinter import ttk

# ---- 调色板（Qoder 亮色） ----
BG = "#FFFFFF"           # 窗口/控件底
BG_SUBTLE = "#F6F8FA"    # 分组底、表头、交替行
BG_HOVER = "#EEF2F5"     # 悬停
FG = "#1F2329"           # 主文字
FG_2 = "#57606A"         # 次要文字
FG_3 = "#8C959F"         # 提示/禁用文字
BORDER = "#D0D7DE"       # 分隔线/控件边框
BORDER_SOFT = "#E6EAEE"  # 更浅的分隔
ACCENT = "#00A67E"       # 青绿主色（选中、进度条）
ACCENT_DARK = "#0B5F49"  # 青绿上的文字
ACCENT_BG = "#E3F2EC"    # 选中底
DANGER = "#C0342B"
DANGER_BG = "#FDECEA"
OK = "#1A7F37"
WARN = "#B0720B"        # 需要留意但不算错误（如"发现新版本"）
INFO_BG = "#EDF3F8"      # 画布上的浅色行带
VIEWER_BG = "#E9ECEF"    # 原图/扫描件预览底（白纸要能看出边界）

# 扫描原图上的选框颜色（原来在深底上用亮青，浅底要换成压得住的色）
CROP_GUIDE = "#00866B"

# 自绘勾选图标必须挂模块级引用：PhotoImage 被 GC 后控件会变空白
_CHECK_IMG_REFS = []


def _make_check_indicators(root):
    """画一对勾选框图标：未选=白底灰框，选中=青绿底白勾。

    clam 主题选中态画的是一个「✕」，用户反馈像“取消/关闭”，要求换成
    对勾（2026-11-26）。clam 的指示器是 C 层画的，只能整元素替换成图片。
    图片尺寸随 DPI 缩放，右侧留透明间距把文字推开。"""
    from PIL import Image, ImageDraw, ImageTk
    try:
        scale = max(1.0, float(root.winfo_fpixels("1i")) / 96.0)
    except Exception:
        scale = 1.0
    px = max(13, min(24, int(round(14 * scale))))
    gap = max(4, int(round(5 * scale)))
    radius = max(2, int(round(3 * scale)))

    def box(fill, outline):
        im = Image.new("RGBA", (px + gap, px), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        try:
            d.rounded_rectangle([0, 0, px - 1, px - 1], radius=radius,
                                fill=fill, outline=outline, width=1)
        except Exception:
            d.rectangle([0, 0, px - 1, px - 1], fill=fill, outline=outline)
        return im

    def checked(fill):
        im = box(fill, fill)
        d = ImageDraw.Draw(im)
        d.line([(0.24 * px, 0.52 * px), (0.43 * px, 0.71 * px),
                (0.77 * px, 0.30 * px)], fill="#FFFFFF",
               width=max(2, int(round(2 * scale))), joint="curve")
        return im

    out = {
        "off": box("#FFFFFF", BORDER),
        "off_active": box(BG_HOVER, ACCENT),
        "off_disabled": box(BG_SUBTLE, BORDER_SOFT),
        "on": checked(ACCENT),
        "on_disabled": checked("#B7D8CE"),
    }
    photos = {}
    for key, im in out.items():
        photo = ImageTk.PhotoImage(im)
        _CHECK_IMG_REFS.append(photo)      # 不清空：重复 apply 时旧图仍被引用
        photos[key] = photo
    return photos


def apply(root):
    """给 root 应用亮色主题。必须在创建任何 ttk 控件之前调用一次。

    非 Windows / 样式名不存在都按分支静默跳过，不影响启动。
    """
    root.configure(bg=BG)
    # 经典 tk 控件（Text/Listbox/Canvas/Menu/Frame…）没有 ttk 那样的样式层，
    # 只能靠 option_add 设默认色；显式传了 bg/fg 的控件仍然自己说了算。
    for pat, val in (
        ("*Background", BG),
        ("*Foreground", FG),
        ("*TopLevel*Background", BG),
        ("*Frame*Background", BG),
        ("*Label*Background", BG),
        ("*Label*Foreground", FG),
        ("*Button*Background", BG_SUBTLE),
        ("*Button*Foreground", FG),
        ("*Button*activeBackground", BG_HOVER),
        ("*Checkbutton*Background", BG),
        ("*Radiobutton*Background", BG),
        ("*Entry*Background", BG),
        ("*Entry*Foreground", FG),
        ("*Entry*selectBackground", ACCENT),
        ("*Entry*selectForeground", "#FFFFFF"),
        ("*Text*Background", BG),
        ("*Text*Foreground", FG),
        ("*Text*insertBackground", FG),
        ("*Text*selectBackground", ACCENT),
        ("*Text*selectForeground", "#FFFFFF"),
        ("*Listbox*Background", BG),
        ("*Listbox*Foreground", FG),
        ("*Listbox*selectBackground", ACCENT),
        ("*Listbox*selectForeground", "#FFFFFF"),
        ("*Menu*Background", BG),
        ("*Menu*Foreground", FG),
        ("*Menu*activeBackground", ACCENT_BG),
        ("*Menu*activeForeground", ACCENT_DARK),
        ("*Menu*disabledForeground", FG_3),
        ("*Scale*Background", BG),
        ("*Scale*troughColor", BG_SUBTLE),
        ("*Canvas*Background", BG),
        ("*TCombobox*Listbox*Background", BG),
        ("*TCombobox*Listbox*Foreground", FG),
        ("*TCombobox*Listbox*selectBackground", ACCENT),
        ("*TCombobox*Listbox*selectForeground", "#FFFFFF"),
        ("*HighlightBackground", ACCENT),
        ("*HighlightColor", ACCENT),
        ("*SelectBackground", ACCENT),
        ("*InsertBackground", FG),
        ("*activeBackground", BG_HOVER),
        ("*disabledForeground", FG_3),
    ):
        try:
            root.option_add(pat, val)
        except Exception:
            pass

    try:
        style = ttk.Style(root)
    except Exception:
        return
    try:
        style.theme_use("clam")   # 只有 clam 能完整控制这些颜色
    except Exception:
        pass

    c = style.configure
    m = style.map
    c(".", background=BG, foreground=FG, fieldbackground=BG,
      bordercolor=BORDER, lightcolor=BG, darkcolor=BG, troughcolor=BG_SUBTLE,
      focuscolor=ACCENT, arrowcolor=FG_2,
      selectbackground=ACCENT, selectforeground="#FFFFFF")
    m(".", bordercolor=[("focus", ACCENT)], lightcolor=[("focus", BG)],
      darkcolor=[("focus", BG)], focuscolor=[("focus", ACCENT)])

    c("TFrame", background=BG)
    c("TLabel", background=BG, foreground=FG)
    c("TLabelframe", background=BG, bordercolor=BORDER, relief="solid",
      borderWidth=1)
    c("TLabelframe.Label", background=BG, foreground=FG_2)
    c("TSeparator", background=BORDER)
    c("TPanedwindow", background=BG)
    c("TPane", background=BG)

    c("TButton", background=BG_SUBTLE, foreground=FG, bordercolor=BORDER,
      lightcolor=BG_SUBTLE, darkcolor=BG_SUBTLE, focuscolor=ACCENT,
      padding=[10, 5], relief="solid", borderWidth=1)
    m("TButton",
      background=[("disabled", BG_SUBTLE), ("pressed", ACCENT_BG),
                  ("active", BG_HOVER)],
      foreground=[("disabled", FG_3), ("pressed", ACCENT_DARK)],
      bordercolor=[("active", ACCENT), ("pressed", ACCENT)],
      lightcolor=[("disabled", BG_SUBTLE), ("pressed", ACCENT_BG),
                  ("active", BG_HOVER)],
      darkcolor=[("disabled", BG_SUBTLE), ("pressed", ACCENT_BG),
                 ("active", BG_HOVER)])

    for cls in ("TEntry", "TCombobox", "TSpinbox"):
        c(cls, fieldbackground=BG, background=BG, foreground=FG,
          bordercolor=BORDER, lightcolor=BG, darkcolor=BG,
          arrowcolor=FG_2, insertcolor=FG, padding=[5, 3])
        m(cls, bordercolor=[("focus", ACCENT), ("hover", ACCENT)],
          lightcolor=[("focus", BG), ("hover", BG)],
          darkcolor=[("focus", BG), ("hover", BG)],
          fieldbackground=[("readonly", BG_SUBTLE)],
          foreground=[("disabled", FG_3)])

    c("TCheckbutton", background=BG, foreground=FG)
    c("TRadiobutton", background=BG, foreground=FG)
    for cls in ("TCheckbutton", "TRadiobutton"):
        m(cls, background=[("active", BG)], foreground=[("disabled", FG_3)],
          indicatorcolor=[("selected", ACCENT), ("active", ACCENT_BG)])

    # 勾选框选中态换成「青色底 + 白勾」（clam 默认是 ✕，见 _make_check_indicators）
    try:
        imgs = _make_check_indicators(root)
        try:
            style.element_create(
                "Qoder.Checkbutton.indicator", "image", imgs["off"],
                ("disabled", "selected", imgs["on_disabled"]),
                ("selected", imgs["on"]),
                ("disabled", imgs["off_disabled"]),
                ("pressed", imgs["off_active"]),
                ("active", imgs["off_active"]))
        except tk.TclError:
            pass                    # 同进程二次 apply：元素已建，沿用旧图
        style.layout("TCheckbutton", [
            ("Checkbutton.padding", {"sticky": "nswe", "children": [
                ("Qoder.Checkbutton.indicator", {"side": "left", "sticky": ""}),
                ("Checkbutton.focus", {"side": "left", "sticky": "w",
                                       "children": [
                    ("Checkbutton.label", {"sticky": "nswe"})]})]})])
    except Exception:
        pass                        # 缺 Pillow / 老 Tk：保留 clam 默认，不影响使用

    c("Treeview", background=BG, fieldbackground=BG, foreground=FG,
      bordercolor=BORDER, rowheight=26, relief="flat")
    c("Treeview.Heading", background=BG_SUBTLE, foreground=FG_2,
      bordercolor=BORDER, lightcolor=BG_SUBTLE, darkcolor=BG_SUBTLE,
      relief="flat", padding=[6, 5])
    m("Treeview", background=[("selected", ACCENT_BG)],
      foreground=[("selected", ACCENT_DARK)])
    m("Treeview.Heading", background=[("active", BG_HOVER)],
      foreground=[("active", FG)])

    c("TNotebook", background=BG, bordercolor=BORDER, tabmargins=[8, 6, 8, 0])
    c("TNotebook.Tab", background=BG_SUBTLE, foreground=FG_2,
      bordercolor=BORDER, lightcolor=BG_SUBTLE, darkcolor=BG_SUBTLE,
      padding=[14, 6], focuscolor=BG)
    m("TNotebook.Tab",
      background=[("selected", BG), ("active", BG_HOVER)],
      foreground=[("selected", ACCENT_DARK)],
      bordercolor=[("selected", BORDER)],
      lightcolor=[("selected", BG)],
      darkcolor=[("selected", BG_SUBTLE)],
      expand=[("selected", [1, 1, 1, 0])])

    c("Horizontal.TProgressbar", troughcolor=BG_SUBTLE, background=ACCENT,
      bordercolor=BORDER, lightcolor=ACCENT, darkcolor=ACCENT,
      thickness=10)
    c("Vertical.TScrollbar", background=BORDER, troughcolor=BG,
      bordercolor=BG, lightcolor=BORDER, darkcolor=BORDER, arrowcolor=FG_2)
    c("Horizontal.TScrollbar", background=BORDER, troughcolor=BG,
      bordercolor=BG, lightcolor=BORDER, darkcolor=BORDER, arrowcolor=FG_2)
    for cls in ("Vertical.TScrollbar", "Horizontal.TScrollbar"):
        m(cls, background=[("active", ACCENT), ("pressed", ACCENT_DARK)],
          arrowcolor=[("pressed", "#FFFFFF")])
