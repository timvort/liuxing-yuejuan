# -*- coding: utf-8 -*-
"""v1.18.0 智能阅主观题 mock 试跑（任务单第 6 条第 4 款）。

走真实 recognize_card_pair mode=llm 链路：v2 模板（含新 essay_regions）裁
page_001.jpg 两张答题图 → 假 LLM 返回固定分数（主观1=22、主观2=18）→
断言 sub_scores 正确落进结果、essay_comments 有内容、题面参数带题干。
另断言 _parse_grade_response 对【JSON】行格式的兼容。
真实 API 试改由用户在设置页填 key 后进行（见完成报告指引），本脚本不联网。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from app import omr
from app.template import load_template
from app.llm_client import LocalLLM


def expect(cond, msg):
    if not cond:
        raise AssertionError(msg)
    print("  ✓", msg)


print("-- mock 智能阅主观题（recognize_card_pair mode=llm）--")


class FakeLLM:
    """假视觉模型：按题干关键词回固定分，记录每次调用参数供断言。"""

    def __init__(self):
        self.calls = []

    def grade_subjective(self, image, question, max_score, rubric):
        import cv2
        self.calls.append({"question": question, "max_score": max_score,
                           "rubric": rubric, "img_shape": image.shape[:2]})
        score = 22 if "主观1" in question else 18
        return {"score": score,
                "comment": f"mock 评语：{question} 得 {score} 分",
                "error": None}


tpl = load_template("templates/通用课时练习卡.json")
# 本测试验证批改机制本身：现行模板可能带用户当场的按题关闭（grade=False，
# v1.25.11）与当次考试满分，测试前统一打开并记下满分期望
for _reg in tpl["essay_regions"].values():
    _reg["grade"] = True
MAX1 = tpl["essay_regions"]["主观1"].get("max_score", 25)
MAX2 = tpl["essay_regions"]["主观2"].get("max_score", 25)
expect(bool(tpl.get("essay_regions")), "模板 essay_regions 已写入（第1条）")
expect(set(tpl["essay_regions"]) == {"主观1", "主观2"}, "两个答题区：主观1/主观2")
expect(tpl["essay_regions"]["主观1"]["rect"] == [0.0591, 0.378, 0.9526, 0.644]
       and tpl["essay_regions"]["主观2"]["rect"] == [0.0591, 0.6691, 0.9526, 0.94],
       "rect 与任务单坐标一致")

# 用两区都有笔迹的页面：v1.25.11 起空白答题区跳过批改（省 token），
# 空白页会让主观2 不调用模型。
# v1.30.12：原来钉死 20261017_160423/page_012.jpg，但 dist 批次按保留策略
# 轮换后该批已删，脚本直接 FileNotFoundError。改成在现存批次里动态找一个
# 「两个答题区都有笔迹」的页（scanpick）。
from scanpick import pick_page_with_ink
_page = pick_page_with_ink("templates/通用课时练习卡.json")
if _page is None:
    print("SKIP 智能阅段：dist 里没有「两区都有笔迹」的物理扫描页"
          "（dist 数据已轮换，需补一份真实扫描存档）")
    sys.exit(0)
print("测试底图:", _page)
img = omr.load_image(_page)
fake = FakeLLM()
res = omr.recognize_card_pair(img, None, tpl, page_name="mock", mode="llm",
                              llm_client=fake, read_subjective=True)
expect(res["sub_scores"].get("主观1") == 22,
       f"主观1 分数落盘：{res['sub_scores'].get('主观1')}（应 22）")
expect(res["sub_scores"].get("主观2") == 18,
       f"主观2 分数落盘：{res['sub_scores'].get('主观2')}（应 18）")
expect(len(res.get("essay_comments", {})) == 2
       and all(res["essay_comments"].values()),
       "essay_comments 两题都有内容")
expect(not [f for f in res["flags"] if "智能阅" in f or "LLM" in f],
       f"无智能阅异常 flags: {res['flags']}")
expect(len(fake.calls) == 2, "假模型被调用 2 次（每个答题区一次）")
c1, c2 = fake.calls
expect(c1["max_score"] == MAX1 and c2["max_score"] == MAX2,
       f"满分取模板 essay_regions（主观1={MAX1}/主观2={MAX2}，"
       "essay 区未填时回落 subjective_max=25）")
expect(c1["img_shape"][0] > 600 and c1["img_shape"][1] > 2000,
       f"裁图尺寸正常（{c1['img_shape']}）")
expect("主观1" in c1["question"] and "主观2" in c2["question"],
       f"题面含题号：{c1['question']!r}")

# problem 组合：填了题干 → question=「题号+题干」
tpl2 = load_template("templates/通用课时练习卡.json")
tpl2["essay_regions"]["主观1"]["problem"] = "计算物体加速度（写公式）"
fake2 = FakeLLM()
omr.recognize_card_pair(img, None, tpl2, mode="llm", llm_client=fake2,
                        read_subjective=True)
expect(fake2.calls[0]["question"] == "主观1 计算物体加速度（写公式）",
       f"题干组合进题面：{fake2.calls[0]['question']!r}")

# 旧模板 problem 缺失 → .get 兜底
tpl3 = load_template("templates/通用课时练习卡.json")
for reg in tpl3["essay_regions"].values():
    reg.pop("problem", None)
fake3 = FakeLLM()
omr.recognize_card_pair(img, None, tpl3, mode="llm", llm_client=fake3,
                        read_subjective=True)
expect(fake3.calls[0]["question"] == "主观1", "旧模板无 problem 用题号兜底")

print("-- _parse_grade_response 兼容【JSON】行 --")
text = ("【学生答案誊写】\nv=at，F=ma\n\n【评分结果】\n总得分：8 / 10 分\n"
        "分步得分：\n1. 公式正确 4分\n2. 代入正确 4分\n\n【复核提示】\n数字4可能看错\n"
        '【JSON】{"score": 8, "total": 10, "confidence": 0.9}')
gr = LocalLLM._parse_grade_response(text, 25)
expect(gr["score"] == 8.0 and gr["error"] is None,
       f"【JSON】行解析：score={gr['score']}")
expect("总得分：8 / 10 分" in gr["comment"],
       "comment 取【评分结果】段")
gr2 = LocalLLM._parse_grade_response('{"score": 5, "comment": "老格式"}', 25)
expect(gr2["score"] == 5.0 and gr2["comment"] == "老格式",
       "旧纯 JSON 格式仍兼容")

print("✅ 智能阅主观题 mock 试跑全部通过")


print("-- v1.22.0 失分分析（第 3 条）--")
from app.gui import build_loss_summary, parse_loss_advice, try_loss_advice
from app import report_pdf

sts_fake = [
    {"缺考": False, "班级": "19班",
     "主观明细": {"主观1": 20, "主观2": 12},
     "主观评语": {"主观1": "公式对但代入错", "主观2": "第二问未受力分析"}},
    {"缺考": False, "班级": "19班",
     "主观明细": {"主观1": 10, "主观2": 18}, "主观评语": {}},
    {"缺考": True, "班级": "19班", "主观评语": {}},   # 缺考不计入
]
summary = build_loss_summary(sts_fake, {"主观1": 25, "主观2": 25})
expect("主观1" in summary and "得分率 60%" in summary,
       f"汇总含题号与得分率: {summary.splitlines()[-2][:40]}…")
expect("公式对但代入错" in summary, "汇总含评语摘录")
expect(build_loss_summary([{"缺考": False, "主观明细": {}, "主观评语": {}}]) == "",
       "无主观数据返回空串")

ADVICE_TEXT = """本班典型失分：
1. 受力分析不完整，常见漏重力或摩擦力方向判断错。
2. 公式记忆模糊，代入数据时单位换算出错较多。
3. 第二问综合分析能力弱，过程分流失严重。

教学建议：加强受力分析专项训练；规范解题步骤书写。
【JSON】{"score": 0}"""
parsed = parse_loss_advice(ADVICE_TEXT)
expect(len(parsed) >= 3, f"解析出 {len(parsed)} 条建议（剥序号/空行）")
expect(all(not p[0].isdigit() for p in parsed), "条目已剥序号")

class FakeLLM2:
    def analyze_class(self, text):
        return ADVICE_TEXT

advice = try_loss_advice(FakeLLM2(), summary)
expect(advice == parsed, "try_loss_advice 成功路径返回解析条目")

class FakeTimeout:
    def analyze_class(self, text):
        raise TimeoutError("simulated timeout")

advice2 = try_loss_advice(FakeTimeout(), summary)
expect(advice2 == ["失分分析生成失败，请稍后重试"],
       f"超时/异常回退提示文案不抛出: {advice2}")
expect(try_loss_advice(None, summary)[0].startswith("失分分析未生成"),
       "未启用大模型回退提示")

# 渲染:advice 进块 → PDF 底部显示
blk = {"rows": [], "compare": [], "qstats": [], "bins": [], "absent": [],
       "advice": advice}
import tempfile as _tf
outp = os.path.join(_tf.gettempdir(), "test_advice.pdf")
report_pdf.build_report_pdf(
    [("19班", blk)], {"rows": [], "compare": [], "qstats": [], "bins": [],
                      "absent": []},
    {"科目": "物理", "项目": "测试"},
    {"paper": "A4", "orientation": "portrait", "margin_l": 1.0,
     "margin_r": 0.3, "margin_t": 0.2, "margin_b": 0.2}, outp)
import pypdfium2 as pdfium
tp2 = pdfium.PdfDocument(outp)[0].get_textpage().get_text_bounded()
expect("本班典型失分与建议" in tp2, "PDF 底部渲染标题")
expect(any("受力分析" in l for l in tp2.splitlines()), "建议条目在 PDF 中")
try:
    os.remove(outp)
except OSError:
    pass
print("✅ v1.22.0 失分分析测试全部通过")
