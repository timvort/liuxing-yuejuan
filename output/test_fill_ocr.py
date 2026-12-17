# -*- coding: utf-8 -*-
"""v1.30.15 英语语法填空「本地OCR批改」接线回归。

背景（2026-11-11 用户裁定 + 实况）：
    「每次练习填空题答案都不一样，我一次最多喂几百份」
    → 分类器路线作废 → 走「开放识别 + 候选词典 + 模糊匹配」。
    「本身对学生书写就有要求，写的不行判错没问题」
    → 取消拒识留白：低置信也判错，但打 low_confidence 标记供抽查。

本文件守住的不变量：
  1. 几何随模板走（fill_geometry 在模板里，不在代码里写死）；
  2. 算分口径唯一：app/grading.py::fill_score / subjective_max_for；
  3. fill_ocr 是**新增**分支，none/omr/llm 三条现有路径一行没改；
  4. 没填标准答案 → 不猜分（sub_scores=None + flag）；
  5. GUI 模式白名单含 fill_ocr，且前置检查能说清缺什么。

用法：venv-TIM-WORK/Scripts/python.exe output/test_fill_ocr.py
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

FAILS = []


def expect(cond, msg):
    if cond:
        print("  [OK]   %s" % msg)
    else:
        print("  [FAIL] %s" % msg)
        FAILS.append(msg)


def _src(rel):
    return open(os.path.join(ROOT, rel), encoding="utf-8").read()


print("=== v1.30.15 语法填空本地OCR接线回归 ===")
print()

# ---------- 1. 模板几何 ----------
print("【1】模板几何：fill_geometry 随模板走")
tpl_path = os.path.join(ROOT, "templates", "英语答题卡.json")
expect(os.path.exists(tpl_path), "英语模板存在")
with open(tpl_path, encoding="utf-8") as f:
    tpl = json.load(f)

reg = (tpl.get("essay_regions") or {}).get("主观1") or {}
rows = ((reg.get("fill_geometry") or {}).get("rows")) or []
expect(len(rows) > 0, "模板 essay_regions[主观1].fill_geometry.rows 非空")
qs = sorted(int(d["q"]) for r in rows for d in r)
expect(len(qs) == len(set(qs)), "题号不重复（%d 格）" % len(qs))
expect(all(all(k in d for k in ("fx0", "fx1", "fy0", "fy1"))
           for r in rows for d in r),
       "每格都有 fx0/fx1/fy0/fy1 比例坐标")
expect(all(0.0 <= d["fx0"] < d["fx1"] <= 1.0 and
           0.0 <= d["fy0"] < d["fy1"] <= 1.0
           for r in rows for d in r),
       "fx/fy 都在 0~1 且 fx0<fx1、fy0<fy1（相对坐标，与分辨率无关）")
expect(bool(reg.get("rect")), "主观1 有 rect（横带位置）")
expect("主观1" in (tpl.get("essay_regions") or {}),
       "主观1 在 essay_regions 里")

# 几何不写死在代码里
eng_src = _src("ocr_engine/engine.py")
omr_src = _src("app/omr.py")
expect("def band_cells(self, band, rows)" in eng_src,
       "engine.band_cells 的 rows 由调用方传入（不内置坐标）")
expect('"q": 56' not in eng_src and "'q': 56" not in eng_src,
       "engine.py 没有写死题号坐标")
expect('reg.get("fill_geometry")' in omr_src,
       "omr.py 从模板读 fill_geometry（几何随模板走）")
expect('reg.get("fill_geometry")' not in eng_src,
       "engine.py 不自己读模板（只接受 rows 参数）")

# ---------- 2. 算分口径唯一 ----------
print()
print("【2】算分口径唯一（铁律）")
from app.grading import fill_score, subjective_max_for   # noqa: E402

mx = subjective_max_for(tpl, "主观1")
expect(mx is not None and mx > 0, "主观1 满分可取：%s" % mx)
expect(subjective_max_for(tpl, "主观1", {"主观1": 20}) == 20.0,
       "界面「主观满分」覆盖优先")

d = {56: {"status": "correct"}, 57: {"status": "correct"},
     58: {"status": "wrong"}, 59: {"status": "blank"}}
s, per, n = fill_score(d, tpl, None, sid="主观1")
expect(n == 4, "题数 %d" % n)
expect(abs(per - mx / 4) < 1e-6, "每题分 = 满分/题数 = %.4f" % per)
expect(abs(s - 2 * per) < 1e-6, "得分 = 对题数 × 每题分 = %.2f" % s)
expect(fill_score({}, tpl, None, sid="主观1")[0] is None,
       "空明细 → 不猜分（None）")
expect(fill_score(d, {}, None, sid="主观1")[0] is None,
       "取不到满分 → 不猜分（None）")
expect(fill_score(d, tpl, None, sid="不存在")[0] is None,
       "未知大题 id → 不猜分（None）")

# report.py / report_pdf.py 不自己另写填空分段
for name in ("app/report.py", "app/report_pdf.py"):
    src = _src(name)
    expect("def fill_score" not in src and "def subjective_max_for" not in src,
           "%s 不另写一份填空算分（口径唯一）" % name)

# ---------- 3. 标答解析 ----------
print()
print("【3】标答解析：一行一词")
from app.local_ocr import parse_fill_answers   # noqa: E402

ans = parse_fill_answers("without\nspiritual\nconnects\nhas been\ncaused", n=10)
expect(len(ans) == 10, "补齐到 n=10 位（实际 %d）" % len(ans))
expect(ans[:5] == ["without", "spiritual", "connects", "has been", "caused"],
       "前 5 位是拆出的词：%s" % ans[:5])
expect(ans[3] == "has been", "多词答案保留空格：%r" % ans[3])
expect(all(x == "" for x in ans[5:]),
       "不足的位置补空串（该空不判分，不是判错）")
expect(parse_fill_answers("", n=10) == [""] * 10, "空标答 → 10 个空串")
expect(parse_fill_answers("a\nb\nc", n=10)[:3] == ["a", "b", "c"],
       "n 参数只控制补齐，不影响拆词")

# ---------- 4. 引擎接口 ----------
print()
print("【4】引擎接口：band_cells / grade_band")
from ocr_engine.engine import OcrEngine   # noqa: E402

expect(hasattr(OcrEngine, "band_cells"), "引擎有 band_cells")
expect(hasattr(OcrEngine, "grade_band"), "引擎有 grade_band")
import inspect  # noqa: E402
expect("on_low_conf" in inspect.signature(OcrEngine.grade_band).parameters,
       "grade_band 有 on_low_conf（策略可透传）")

# 用一张纯色图验证切格几何（不依赖 OCR）
import numpy as np   # noqa: E402
eng0 = OcrEngine()
band = np.full((100, 600, 3), 255, dtype=np.uint8)
cells = eng0.band_cells(band, rows)
expect(len(cells) == len(qs), "切出 %d 格" % len(cells))
expect([q for q, _ in cells] == sorted(qs), "切格题号有序且与模板一致")
expect(all(c.size > 0 for _, c in cells), "每格都有像素（没切空）")

# ---------- 5. fill_ocr 是新增分支，现有三条路径没动 ----------
print()
print("【5】现有 none/omr/llm 路径未受影响")
expect('if mode == "omr" and read_subjective:' in omr_src,
       "omr 分支原样保留")
expect('elif mode == "llm" and (llm_client is not None or essay_crop_dir):'
       in omr_src, "llm 分支原样保留")
expect('# mode == "none" 或 read_subjective=False' in omr_src,
       "none 分支原样保留")
expect('elif mode == "fill_ocr" and read_subjective:' in omr_src,
       "fill_ocr 是新增的 elif 分支")
expect(omr_src.count('mode == "fill_ocr"') == 1,
       "fill_ocr 分支只出现一次（不重复接线）")
expect("def _grade_fill_regions(" in omr_src, "_grade_fill_regions 实现存在")
expect("from .grading import fill_score" in omr_src,
       "_grade_fill_regions 复用 grading.fill_score（不另写算分）")
expect("on_low_conf=\"wrong\"" in omr_src,
       "主线路径用 on_low_conf='wrong'（用户裁定：写的不行判错没问题）")

# GUI 白名单
gui_src = _src("app/gui.py")
expect('("fill_ocr", "本地OCR批改填空")' in gui_src,
       "GUI 模式单选框有「本地OCR批改填空」")
expect(gui_src.count('"fill_ocr"') >= 5,
       "GUI 各处白名单都含 fill_ocr（%d 处）" % gui_src.count('"fill_ocr"'))
expect("def _check_fill_ocr_ready(" in gui_src, "GUI 有前置检查")

# ---------- 6. 没标答不猜分 ----------
print()
print("【6】没标准答案 → 不猜分")
expect("没填标准答案" in omr_src, "模板没填标答时写 flag 提示")
expect("取不到满分，语法填空未批改" in omr_src, "取不到满分时写 flag 提示")
expect('result["sub_scores"][sid] = None' in omr_src,
       "异常路径 sub_scores 置 None（不是 0 分）")

# ---------- 7. 打包可行性 ----------
print()
print("【7】打包依赖：rapidocr 必须在 exe 里")
from app.local_ocr import ocr_available   # noqa: E402
avail = ocr_available()
print("  本机 OCR 可用：%s" % avail)
expect(avail is not None, "ocr_available() 可调用")
build_src = ""
for cand in ("build_exe.py", "流星阅卷.spec"):
    p = os.path.join(ROOT, cand)
    if os.path.exists(p):
        build_src += _src(cand.replace("/", os.sep))
expect("rapidocr" in build_src,
       "打包脚本已收集 rapidocr 依赖（否则 exe 里跑不了 fill_ocr）")

print()
print("FAILED: %d" % len(FAILS) if FAILS else "ALL PASS")
sys.exit(1 if FAILS else 0)
