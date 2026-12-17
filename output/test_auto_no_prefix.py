# -*- coding: utf-8 -*-
"""_auto_no_prefix 名单权威更新逻辑测试（假对象直调，不弹 GUI）。"""
import os
import sys
import io
import types

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import gui as guimod


class FakeVar:
    def __init__(self, v):
        self._v = v

    def get(self):
        return self._v

    def set(self, v):
        self._v = v


def make(rows, cur):
    roster = types.SimpleNamespace(rows=rows)
    obj = types.SimpleNamespace(
        no_prefix_var=FakeVar(cur), roster=roster,
        _log=lambda m: prints.append(m))
    return obj


prints = []


def run(rows, cur):
    global prints
    prints = []
    obj = make(rows, cur)
    guimod.MainApp._auto_no_prefix(obj)
    return obj.no_prefix_var.get(), list(prints)


def roster(prefix, n=30, width=9):
    # 尾段跨位散开（步长434），保证公共前缀恰为 prefix
    tails = [f"{i:0{width - len(prefix)}d}"
             for i in range(0, 10 ** (width - len(prefix)), 434)][:n]
    return {prefix + t: {"姓名": "x"} for t in tails}


# 1. 前缀变化 00064 → 00065：自动更新
v, logs = run(roster("00065"), "00064")
assert v == "00065", v
assert any("前缀变化" in m for m in logs), logs
print("1. 00064→00065 自动更新 ✓")

# 2. 框空 + 名单有公共前缀 → 填充
v, logs = run(roster("00064"), "")
assert v == "00064", v
print("2. 空框自动填充 ✓")

# 3. 一致 → 不动
v, logs = run(roster("00064"), "00064")
assert v == "00064" and not logs
print("3. 一致时零动作 ✓")

# 4. 混年级名单（00064+00065）→ 公共前缀缩短为 0006，照样更新
rows = roster("00064", 15)
rows.update(roster("00065", 15))
v, logs = run(rows, "00064")
assert v == "0006", v
assert any("前缀变化" in m for m in logs)
print("4. 混年级 → 缩短为 0006 并更新 ✓")

# 5. 公共前缀不足 2 位（首位 1-9 散开）→ 不设不动
rows = {f"{(i % 9) + 1}{i:08d}": {} for i in range(30)}
v, logs = run(rows, "00064")
assert v == "00064", v
print("5. 前缀过短不动 ✓")

# 6. 框空 + 公共前缀不足 2 位 → 保持空
v, logs = run({f"{(i % 9) + 1}{i:08d}": {} for i in range(30)}, "")
assert v == ""
print("6. 空框+过短保持空 ✓")

print("全部通过")
