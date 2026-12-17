# -*- coding: utf-8 -*-
"""回归：标记列提示收敛（v2.2.0）。

锁定：内部决策旗标（按标称坐标读数）与骑在 X/X 同标签重复噪音不展示；
真异常提示（重涂/骑线/异常卡重读/低置信）必须保留。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app.gui import _visible_flags

PASS, FAIL = [], []


def check(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name + ((" | " + str(extra)) if extra else ""))


def main():
    quiet_no = "考号按标称坐标读数（印刷套准平移对考号区不适用，证据更完整的一侧已采用——请核对考号）"
    quiet_block = "第6-10题块按标称坐标读数（印刷套准平移对该块不适用，证据更完整的一侧已采用）"
    dup = "考号第6位涂点骑在 1/1 两格之间，按墨迹上沿判为 1——请对照原图核对"
    real_straddle = "考号第9位涂点骑在 7/8 两格之间，按墨迹上沿判为 7——请对照原图核对"
    real_faint = "考号第6位涂点骑线/偏淡（读作1），请对照原图核对"
    real_reread = "异常卡重读：原号000641999→000641934（匹配本班缺考号）"
    real_lowconf = "含1道低置信度题目（答题明细带?号）"

    got = _visible_flags([quiet_no, quiet_block, dup, real_straddle, real_faint])
    check("内部决策旗标被过滤", quiet_no not in got and quiet_block not in got, got)
    check("X/X 重复噪音被过滤", dup not in got, got)
    check("真·骑两格保留", real_straddle in got)
    check("骑线/偏淡保留", real_faint in got)

    got2 = _visible_flags([real_reread, real_lowconf, quiet_no])
    check("异常卡重读保留", real_reread in got2)
    check("低置信题目保留", real_lowconf in got2)
    check("过滤后内部旗标不在", quiet_no not in got2)

    # limit 生效
    many = [real_straddle, real_faint, real_reread, real_lowconf]
    check("limit=3 生效", len(_visible_flags(many, limit=3)) == 3)

    # 全是噪音 → 空
    check("全噪音返回空", _visible_flags([quiet_no, quiet_block, dup]) == [])

    print("\n结果: %d PASS, %d FAIL" % (len(PASS), len(FAIL)))
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
