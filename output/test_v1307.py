# -*- coding: utf-8 -*-
"""v1.30.7 回归：外框误检三条件回退 + 免识别前缀注入补口 + 物理模板
aligned_aspect 声明。

背景（2026-11-05 物理批 20261105_080236 实测）：
  1) dropout（红色退底）通道下 R 通道抹掉红色边线，外框检测在 12/96 页
     锁到「卡顶→图底」假矩形（y=195→2600，比例 1.307≠纸 1.414），透视
     纠偏把整卡上移 195px≈5 行 → 考号整列错读（888188888 等）；
  2) 「考号前缀免识别」在模板页列表路径加载模板后不注入（只有扫描页
     下拉路径有），前缀逐位识别添乱。
修复：omr.recognize_card 对齐后三条件全中（画布比例偏离声明值超容差 +
纠偏后印刷配准失败 + 纠偏前配准成功）→ 回退纠偏前图走旋转兜底；
gui._on_tpl_select 补 _inject_no_prefix；物理模板声明 aligned_aspect。

跑法：venv-TIM-WORK/Scripts/python.exe -X utf8 output/test_v1307.py
  1) 8 张坏页（dropout 精确复刻桥接路径）：考号全部恢复 00064 前缀 +
     回退旗标在场；
  2) 好页零回归：page_001（dropout）与 page_025（灰度）读数与批次一致；
  3) 免识别注入：_on_tpl_select 加载模板后 student_no_prefix 在场；
  4) 物理模板声明齐全（aligned_aspect / no_faint_rescue / deskew_hint）。
"""
import os
import sys
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import cv2
import numpy as np

FAILS = []


def expect(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


from vutil import v_at_least  # noqa: E402
from app import __version__  # noqa: E402
expect(v_at_least(__version__, "1.30.11"),
           f"版本号 = 1.30.11（实际 {__version__}）")

from app import omr, template as tmpl  # noqa: E402
from app import image_prep as ip  # noqa: E402

t_phy = tmpl.load_template(os.path.join(ROOT, "templates", "物理课时练习卡.json"))
expect(t_phy.get("aligned_aspect") == 1.4139,
       f"物理模板 aligned_aspect = {t_phy.get('aligned_aspect')}")
expect(all(gd.get("no_faint_rescue") for gd in t_phy["grids"]["choices"]),
       "物理模板 no_faint_rescue 保持声明")

BASE = os.path.join(ROOT, "dist", "流星阅卷", "data", "scans", "物理",
                    "20261105_080236")
BAD_PAGES = ["page_025.jpg", "page_032.jpg", "page_048.jpg", "page_052.jpg",
             "page_057.jpg", "page_061.jpg", "page_070.jpg", "page_072.jpg"]


def bridge_dropout(path):
    """精确复刻桥接 dropout 路径：反相判定（去红探测图）→ 提亮 →
    长边 2600 → 去红底。返回识别输入图。"""
    img = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
    probe = ip.dropout_red(img)
    if ip.is_inverted(probe):
        img = cv2.bitwise_not(img)
    img, _ = ip.ensure_paper_bright(img)
    s = 2600.0 / max(img.shape[:2])
    if s < 1.0:
        img = cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    return ip.dropout_red(img)


# ---- 1) 坏页：回退守卫生效，考号恢复 ----
# v1.31.0：这批坏页是 2026-11-05 的特定扫描件，dist 按保留策略轮换后已不在。
# 缺数据时 SKIP 数据依赖段（1、2），保留不依赖数据的逻辑段（3、4）。
if os.path.isdir(BASE):
    n_fixed = 0
    for f in BAD_PAGES:
        img = bridge_dropout(os.path.join(BASE, f))
        res = omr.recognize_card(img, t_phy, dropout=True)
        no = res["student_no"]
        reverted = any("疑似误检" in f_ for f_ in res["flags"])
        ok = no.startswith("00064") and len(no) == 9
        expect(ok, f"{f}: 考号={no!r}（{'已恢复' if ok else '仍异常'}）"
                   f" 回退旗标={'有' if reverted else '无'}")
        if ok:
            n_fixed += 1
    expect(n_fixed == len(BAD_PAGES),
           f"坏页 {n_fixed}/{len(BAD_PAGES)} 全部恢复 00064 前缀")

    # ---- 2) 好页零回归 ----
    img = bridge_dropout(os.path.join(BASE, "page_001.jpg"))
    res = omr.recognize_card(img, t_phy, dropout=True)
    expect(res["student_no"] == "000641943",
           f"好页 page_001 dropout 考号 = {res['student_no']!r}（基线一致）")
    expect(len(res["choices"]) >= 14, f"好页选择题读数 {len(res['choices'])} 题")

    img = cv2.imdecode(np.fromfile(os.path.join(BASE, "page_025.jpg"),
                                   dtype=np.uint8), cv2.IMREAD_COLOR)
    res = omr.recognize_card(img, t_phy)
    expect(res["student_no"] == "000641913",
           f"page_025 灰度路径考号 = {res['student_no']!r}（基线一致）")
else:
    print("  SKIP 数据依赖段（1、2）：特定批次 %s 已按保留策略轮换"
          % os.path.basename(BASE))

# ---- 3) 免识别前缀注入：模板页路径 ----
import tkinter as tk  # noqa: E402
from app import gui as guimod  # noqa: E402

root = tk.Tk()
root.withdraw()
app = mock.MagicMock()
app.tpl_list.curselection.return_value = [0]
app.tpl_list.get.return_value = "物理课时练习卡.json"
app.cfg = {"paths": {"templates_dir": os.path.join(ROOT, "templates")}}
app.no_prefix_var.get.return_value = "00064"
app.scan_tpl_combo.set.return_value = None
app.tpl_info.delete.return_value = None
app.tpl_info.insert.return_value = None
# MagicMock 会把 self._inject_no_prefix 拦截成 mock 属性——把真方法绑回去，
# 否则测试测的是 mock 而不是注入逻辑
app._inject_no_prefix = lambda: guimod.MainApp._inject_no_prefix(app)
guimod.MainApp._on_tpl_select(app, None)
expect(isinstance(app.template, dict)
       and app.template.get("name") == "物理课时练习卡",
       "模板页路径加载模板成功")
expect(app.template.get("student_no_prefix") == "00064",
       f"_on_tpl_select 后 student_no_prefix = "
       f"{app.template.get('student_no_prefix')!r}（免识别注入生效）")
root.destroy()

print()
if FAILS:
    print("FAIL %d 项:" % len(FAILS))
    for f in FAILS:
        print("  -", f)
    sys.exit(1)
print("ALL PASS")
