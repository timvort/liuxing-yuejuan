# -*- coding: utf-8 -*-
"""v1.29.0 回归：客观题「选项→知识点」映射 + 过卡入库 + 掌握统计。

设计（用户定稿）：映射是「每卷一次」的 LLM 调用（候选限定学科知识点
清单，防自造名词）；过卡后学生选择查表入库（objective_answers），零
token；画像「知识点掌握」视图纯读库出表。

测试（PORTRAIT_DB 指向临时库，不碰真实画像库）：
1. portrait_db 读写回路：映射替换式写入、作答 REPLACE 幂等、统计聚合、
   学生薄弱清单。
2. map_objective_kp：打桩 LocalLLM.chat 返回混排 JSON → 解析出每题每选
   项映射；空文本/坏 JSON 走报错分支。
3. 入库语义：多选题以 ambiguous 全集为作答。
"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

TMP = os.path.join(tempfile.mkdtemp(), "portrait.db")
os.environ["PORTRAIT_DB"] = TMP

FAILS = []


def expect(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


from app import portrait_db  # noqa: E402
from app.llm_client import LocalLLM  # noqa: E402

# ---- 1) DB 读写回路 ----
portrait_db.set_option_kp("物理", "tagX", [
    (5, "A", "zsd1", "牛顿第二定律", 1),
    (5, "B", "zsd2", "受力分析漏重力", 0),
    (5, "C", "", "摩擦力方向判断", 0),
])
m = portrait_db.get_option_kp("物理", "tagX")
expect(m.get(5, {}).get("B") == ("zsd2", "受力分析漏重力", 0),
       "映射读取（含 code/name/是否正确项）")
portrait_db.set_option_kp("物理", "tagX", [(5, "A", "zsd1", "牛顿第二定律", 1)])
m2 = portrait_db.get_option_kp("物理", "tagX")
expect(list(m2.get(5, {})) == ["A"], "替换式写入（旧选项行清除）")

rows = [
    ("642001", 5, "A", 1, "zsd1", "牛顿第二定律"),
    ("642002", 5, "B", 0, "zsd2", "受力分析漏重力"),
    ("642003", 5, "A", 1, "zsd1", "牛顿第二定律"),
]
n1 = portrait_db.record_objective_answers("物理", "tagX", rows)
portrait_db.record_objective_answers("物理", "tagX", rows[:1])   # 重算幂等
stats = portrait_db.kp_mastery_stats("物理")
by_name = {r[0]: r for r in stats}
expect(n1 == 3, f"入库 {n1} 条")
expect(by_name["牛顿第二定律"][2] == 2 and by_name["牛顿第二定律"][3] == 0,
       "正确项统计（重算不重复计）")
expect(by_name["受力分析漏重力"][3] == 1
       and by_name["受力分析漏重力"][4] == 100.0,
       "错选误区知识点统计")
weak = portrait_db.student_kp_weak("642002", "物理")
expect(weak and weak[0][0] == "受力分析漏重力" and weak[0][2] == 1,
       "学生薄弱清单")
expect(portrait_db.student_kp_weak("642001", "物理") == [],
       "全对学生薄弱清单为空")

# ---- 2) map_objective_kp（打桩 chat）----
llm = LocalLLM({"enabled": True, "base_url": "http://x", "model": "m"})
canned = ('前面啰嗦一句。{"questions":[{"no":5,"options":['
          '{"letter":"A","kp":"牛顿第二定律"},'
          '{"letter":"B","kp":"受力分析漏重力"},'
          '{"letter":"C","kp":"摩擦力方向判断"},'
          '{"letter":"D","kp":"牛顿第二定律"}]},'
          '{"no":99,"options":[{"letter":"A","kp":"超纲题"}]}]}')
llm.chat = lambda messages, temperature=None, max_tokens=None: canned
ok, payload = llm.map_objective_kp(
    "5. 如图…A. xx B. xx C. xx D. xx", [(5, "A"), (7, "C")], "物理",
    ["牛顿第二定律", "受力分析漏重力", "摩擦力方向判断"])
expect(ok and len(payload["questions"]) == 1,
       "解析混排 JSON 且过滤清单外语题号（99 丢弃）")
expect(payload["questions"][0]["options"][1]["kp"] == "受力分析漏重力",
       "选项知识点原样保留")
llm.chat = lambda messages, temperature=None, max_tokens=None: "这不是JSON"
ok, err = llm.map_objective_kp("文本", [(5, "A")], "物理", [])
expect(not ok, f"坏返回走报错分支")
ok, err = llm.map_objective_kp("   ", [(5, "A")], "物理", [])
expect(not ok, "空文本直接报错不打模型")

# ---- 3) 记录行构造语义（多选以 ambiguous 全集为作答）----
ans_key = {6: "BD"}
choices = {6: "B"}
amb = {6: ["B", "D"]}
chosen = "".join(sorted(set(amb.get(6) or ""))) or str(choices.get(6, ""))
expect(chosen == "BD" and chosen == ans_key[6], "多选作答=ambiguous 全集")
expect(1 if chosen == ans_key[6] else 0, "多选全对判对")

print("----")
if FAILS:
    print("FAIL %d 项" % len(FAILS))
    sys.exit(1)
print("全部通过")
