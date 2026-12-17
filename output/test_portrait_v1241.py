# -*- coding: utf-8 -*-
"""v1.24.1 回归：点「打开学情画像窗口」卡死修复。

旧版 bug：open_portrait 在 UI 主线程 join 建库线程（timeout=120），而该线程
建库完成后原地转入 backup_loop 巡检、永不退出 → join 必等满 120 秒，
整个界面卡死 2 分钟（用户实测「点进去再点独立窗口就卡死」）。

修复：主线程零阻塞 —— _portrait_ready 事件 + after(400ms) 轮询，
就绪后自动开窗；建库失败也置位放行（窗口查询自带 try/except 兜底）。

全链路不动用户数据（临时 SQLite 库）。
"""
import os
import sys
import time
import tempfile
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

TMP = tempfile.mkdtemp(prefix="portrait_v1241_")
DB = os.path.join(TMP, "portrait.db")
os.environ["PORTRAIT_DB"] = DB

from vutil import v_at_least  # noqa: E402
from app import __version__, portrait_db
from app.gui import MainApp, PortraitWindow


def expect(cond, msg):
    if not cond:
        raise AssertionError(msg)
    print("  ✓", msg)


print("-- 0. 版本 --")
expect(v_at_least(__version__, "1.29.0"),
           f"版本号 1.29.0：实际 {__version__}")

print("-- 1. 建库（模拟后台初始化未完成期间点按钮） --")
# 不 init_db：先让画像库处于「未就绪」状态，等价于启动后立刻点按钮
expect(not portrait_db.is_ready(), "临时库未建 → 未就绪")

import tkinter as tk
root = tk.Tk()
root.withdraw()


class _FakeMain:
    """只挂 MainApp 的开窗方法，避开整个主界面构建；行为与真身一致。"""
    open_portrait = MainApp.open_portrait
    _open_portrait_when_ready = MainApp._open_portrait_when_ready
    subject_name = "物理"
    roster = None


app = _FakeMain()
app.root = root
app._portrait_win = None
app._portrait_ready = threading.Event()
app.portrait_ready_var = tk.StringVar(value="画像数据库准备中…")

print("-- 2. 未就绪时点按钮：必须立即返回、不卡界面、不建窗 --")
t0 = time.time()
app.open_portrait()                       # 旧版：这里卡死 120 秒
elapsed = time.time() - t0
expect(elapsed < 2.0, f"open_portrait 立即返回（{elapsed:.2f}s，旧版卡 120s）")
expect(app._portrait_win is None, "未就绪不建窗")
expect("准备" in app.portrait_ready_var.get(),
       f"状态栏提示等待建库：「{app.portrait_ready_var.get()}」")
expect(bool(root.tk.call('after', 'info')), "已排定 after 轮询，就绪后自动开窗")

print("-- 3. 建库就绪后：轮询自动开窗（无需再点） --")
portrait_db.init_db(db_file=DB, knowledge_dir=None, roster=None)
app._portrait_ready.set()
deadline = time.time() + 8
while app._portrait_win is None and time.time() < deadline:
    root.update()
    time.sleep(0.05)
expect(app._portrait_win is not None and app._portrait_win.winfo_exists(),
       "就绪后窗口由 after 轮询自动打开")
expect("就绪" in app.portrait_ready_var.get(),
       f"状态栏提示已就绪：「{app.portrait_ready_var.get()}」")

print("-- 4. 重复点击：只聚焦现有窗口，不开第二个 --")
app.open_portrait()
root.update()
wins = [w for w in root.winfo_children() if isinstance(w, PortraitWindow)]
expect(len(wins) == 1, f"窗口始终只有 1 个：{len(wins)}")

print("-- 5. 已就绪时点按钮：直接开窗（等价第二次启动） --")
app._portrait_win.destroy()
app._portrait_win = None
t0 = time.time()
app.open_portrait()
expect(time.time() - t0 < 2.0 and app._portrait_win is not None
       and app._portrait_win.winfo_exists(), "就绪状态直接建窗，无等待")

app._portrait_win.destroy()
root.destroy()
print("\n全部通过 ✅  (v1.24.1 卡死修复回归)")
