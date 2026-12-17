# -*- coding: utf-8 -*-
"""回归：换电脑 config/名单没拷全时，模板自带的 00064 前缀不能被空值冲掉。

用户现象：00064 是免识别校准用的，换电脑后被逐位识别成 999。
根因：前缀框初值来自 config.scan.no_prefix（本机为空）；加载模板后
_inject_no_prefix() 用空值覆盖模板自带 student_no_prefix=00064 →
免识别/校准全失效，前缀位参与逐位识别 → 出错。
修法：加载模板时先 _adopt_template_prefix()：框空则采用模板自带前缀并回填，
框已有值（配置/名单/手填）则保持权威；用户运行期主动清空仍可逐位识别。

用假对象直调，不弹 GUI。
    venv-TIM-WORK/Scripts/python.exe output/test_adopt_template_prefix.py
"""
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import gui as guimod  # noqa: E402

FAILS = []


def check(cond, msg):
    if cond:
        print("  OK  " + msg)
    else:
        print("  FAIL " + msg)
        FAILS.append(msg)


class FakeVar:
    def __init__(self, v):
        self._v = v

    def get(self):
        return self._v

    def set(self, v):
        self._v = v


def obj(var_val, tpl_prefix, saved=None):
    return types.SimpleNamespace(
        no_prefix_var=FakeVar(var_val),
        template={"student_no_prefix": tpl_prefix},
        cfg={"scan": {"no_prefix": saved if saved is not None else var_val}},
        _log=lambda m: None,
    )


def main():
    adopt = guimod.MainApp._adopt_template_prefix
    inject = guimod.MainApp._inject_no_prefix

    # 1. 框空（config 没拷）+ 模板自带 00064 → 回填框，注入后模板仍有 00064
    o = obj("", "00064")
    adopt(o)
    check(o.no_prefix_var.get() == "00064", "框空 → 采用模板自带的 00064")
    inject(o)
    check(o.template["student_no_prefix"] == "00064",
          "注入后模板前缀未被空值冲掉（关键回归）")
    check(o.cfg["scan"]["no_prefix"] == "00064", "回填值写回配置持久化")

    # 2. 框已有值（名单推断 00065）→ 模板 00064 不得覆盖名单权威
    o = obj("00065", "00064")
    adopt(o)
    check(o.no_prefix_var.get() == "00065", "框有值 → 模板前缀不覆盖")
    inject(o)
    check(o.template["student_no_prefix"] == "00065", "注入用的是框里的名单值")

    # 3. 用户运行期主动清空框（想逐位识别）→ 不回填模板值
    o = obj("", "00064")
    o.cfg["scan"]["no_prefix"] = ""     # 用户手清后 save_config 已写空
    inject(o)                            # 运行期走的是 inject，不经过 adopt
    check(o.template["student_no_prefix"] == "", "主动清空 → 模板前缀置空、逐位识别")

    # 4. 框空 + 模板也无前缀 → 保持空，不臆造
    o = obj("", "")
    adopt(o)
    check(o.no_prefix_var.get() == "", "模板无前缀 → 保持空")

    # 5. 模板对象为 None → 安全返回
    o = obj("", "00064")
    o.template = None
    adopt(o)                             # 不应抛异常
    check(True, "无模板时安全返回")

    if FAILS:
        print("\nFAIL %d 项" % len(FAILS))
        sys.exit(1)
    print("\nALL PASS")


if __name__ == "__main__":
    main()
