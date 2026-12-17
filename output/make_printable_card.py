# -*- coding: utf-8 -*-
"""生成可打印的 A4 练习测试答题卡（解决新电脑没有实体答题卡的问题）。

产物（output/打印答题卡/）：
  流星练习测试卡_空白_A4.png / .pdf   —— 空白卡，打印后即可用「扫描一张并建模板」建模板
  示例_标准答案卡.png                  —— 已涂标准答案，可用「从图片导答案…」直接导出答案
  示例_学生卡_2026000x.png             —— 已涂的学生卡，用于扫描阅卡全流程测试
  测试打印_答案卡+学生卡.pdf           —— 测试用三页合订
同时把配套模板存到 templates/流星练习测试卡.json（坐标按外框归一化，
与 align_card 透视矫正后的坐标系一致），并做两级验证：
  1) 生成图直接识别；
  2) 模拟扫描（加纸边+旋转+透视+JPEG 压缩）后识别。
"""
import os
import sys
import json
import numpy as np
import cv2
from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app import omr, template as tmpl, grading

# ---------------- 版面常量（A4 @300dpi） ----------------
W, H = 2480, 3508
FX, FY = 88, 88                 # 外框左上（外框即 align_card 检测目标）
FW, FH = W - 2 * FX, H - 2 * FY  # 2304 x 3332

FONT = "C:/Windows/Fonts/msyh.ttc"
FONT_B = "C:/Windows/Fonts/msyhbd.ttc"

# 考号：9 数位 × 10 行(0-9)
NO_COLS, NO_DIGITS = 9, 10
NO_OX, NO_OY = 1600, 390
NO_DX, NO_DY, NO_R = 72, 42, 16
# 选择题：3 块 × 15 题 × 4 选项
CH_BLOCKS_X = [100, 870, 1640]
CH_OY, CH_DX, CH_DY, CH_R = 940, 66, 54, 17
CH_ROWS = 15
OPTS = ["A", "B", "C", "D"]
# 主观题：2 大题，各 2 数位 × 10 行
SUB_X = [300, 1300]
SUB_OY, SUB_DX, SUB_DY, SUB_R = 1970, 64, 46, 15


def _font(path, size):
    return ImageFont.truetype(path, size)


def draw_card(fill=None):
    """fill=None 画空白卡；否则 {'student_no':'020260001','choices':{q:'A'},
    'subs':{'主观1':12,'主观2':8}}"""
    fill = fill or {}
    img = np.full((H, W, 3), 255, dtype=np.uint8)
    # 外框（内缩 88px，普通打印机可打印）
    cv2.rectangle(img, (FX, FY), (FX + FW, FY + FH), (0, 0, 0), 5)

    def bubble(cx, cy, r, filled):
        cv2.circle(img, (int(cx), int(cy)), r, (0, 0, 0), 3)
        if filled:
            cv2.circle(img, (int(cx), int(cy)), r - 5, (0, 0, 0), -1)

    # ---- 几何：考号 ----
    no = fill.get("student_no", "")
    for c in range(NO_COLS):
        for v in range(NO_DIGITS):
            cx = FX + NO_OX + c * NO_DX
            cy = FY + NO_OY + v * NO_DY
            bubble(cx, cy, NO_R, v == int(no[c]) if c < len(no) else False)

    # ---- 几何：选择题 ----
    choices = fill.get("choices", {})
    for bi, bx in enumerate(CH_BLOCKS_X):
        for row in range(CH_ROWS):
            q = bi * CH_ROWS + row + 1
            for oi in range(4):
                cx = FX + bx + oi * CH_DX
                cy = FY + CH_OY + row * CH_DY
                bubble(cx, cy, CH_R, choices.get(q) == OPTS[oi])

    # ---- 几何：主观题 ----
    subs = fill.get("subs", {})
    for si, sid in enumerate(["主观1", "主观2"]):
        ox = SUB_X[si]
        s = str(int(subs.get(sid, 0))).zfill(2) if sid in subs else ""
        for col in range(2):
            for v in range(10):
                cx = FX + ox + col * SUB_DX
                cy = FY + SUB_OY + v * SUB_DY
                bubble(cx, cy, SUB_R, bool(s) and v == int(s[col]))

    # 缺考标记框
    cv2.rectangle(img, (FX + 300, FY + 2470), (FX + 346, FY + 2516), (0, 0, 0), 3)

    # 手写区横线（浅灰，OMR 二值化不会拾取）
    for i in range(6):
        y = FY + 2680 + i * 100
        cv2.line(img, (FX + 300, y), (FX + 2000, y), (215, 215, 215), 2)

    # ---- 文字（PIL 中文） ----
    pil = Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
    d = ImageDraw.Draw(pil)

    def text(x, y, s, size, anchor="la", bold=False, gray=0):
        f = _font(FONT_B if bold else FONT, size)
        d.text((x, y), s, font=f, fill=(gray,) * 3, anchor=anchor)

    text(FW // 2 + FX, FY + 60, "流星阅卷 · 练习测试答题卡", 84, anchor="ma", bold=True)
    text(FX + 60, FY + 190, "姓名：____________    班级：____________", 34)
    text(FX + 1450, FY + 180,
         "注意：请用黑色签字笔填涂，涂满涂黑；修改请擦干净。", 28, gray=90)

    # 考号区
    text(FX + NO_OX - 30, FY + NO_OY - 112, "考  号（从左到右依次填涂）", 36, bold=True)
    for c in range(NO_COLS):
        text(FX + NO_OX + c * NO_DX, FY + NO_OY - 26, str(c + 1), 26, anchor="ms")
    for v in range(NO_DIGITS):
        text(FX + NO_OX - 38, FY + NO_OY + v * NO_DY, str(v), 28, anchor="rm")

    # 选择题区
    text(FX + 60, FY + 830, "一、选择题（1—45 题，每题只涂一个选项）", 40, bold=True)
    for bi, bx in enumerate(CH_BLOCKS_X):
        for oi in range(4):
            text(FX + bx + oi * CH_DX, FY + CH_OY - 40, OPTS[oi], 28, anchor="ms")
        for row in range(CH_ROWS):
            q = bi * CH_ROWS + row + 1
            text(FX + bx - 48, FY + CH_OY + row * CH_DY, str(q), 30, anchor="rm")

    # 主观题区
    text(FX + 60, FY + 1755, "二、主观题得分（十位、个位分别填涂）", 40, bold=True)
    for si, sid in enumerate(["主观1", "主观2"]):
        ox = SUB_X[si]
        text(FX + ox - 20, FY + SUB_OY - 110, sid, 36, bold=True)
        for col, lab in enumerate(["十位", "个位"]):
            text(FX + ox + col * SUB_DX, FY + SUB_OY - 30, lab, 24, anchor="ms")
        for v in range(10):
            text(FX + ox - 36, FY + SUB_OY + v * SUB_DY, str(v), 26, anchor="rm")

    text(FX + 366, FY + 2492, "缺考标记（缺考考生涂黑）", 30)
    text(FX + 300, FY + 2610, "三、主观题书写区", 36, bold=True)
    text(FX + FW - 30, FY + FH - 30, "LX-T45-A4 v1", 26, anchor="rs", gray=130)

    return cv2.cvtColor(np.array(pil), cv2.COLOR_RGB2BGR)


# ---------------- 模板（坐标按外框归一化） ----------------
def build_template():
    t = tmpl.new_template("流星练习测试卡")
    mn = min(FW, FH)
    t["grids"]["student_no"] = {
        "origin_x": round(NO_OX / FW, 6), "origin_y": round(NO_OY / FH, 6),
        "step_x": round(NO_DX / FW, 6), "step_y": round(NO_DY / FH, 6),
        "radius": round(NO_R / mn, 6), "rows": NO_DIGITS, "cols": NO_COLS,
        "value_axis": "rows", "value_labels": [str(i) for i in range(10)],
        "page": "front",
    }
    blocks = []
    for bx in CH_BLOCKS_X:
        blocks.append({
            "origin_x": round(bx / FW, 6), "origin_y": round(CH_OY / FH, 6),
            "step_x": round(CH_DX / FW, 6), "step_y": round(CH_DY / FH, 6),
            "radius": round(CH_R / mn, 6), "rows": CH_ROWS, "cols": 4,
            "options": OPTS, "value_labels": OPTS, "page": "front",
        })
    t["grids"]["choices"] = blocks
    for si, sid in enumerate(["主观1", "主观2"]):
        t["sub_score_grids"][sid] = {
            "origin_x": round(SUB_X[si] / FW, 6), "origin_y": round(SUB_OY / FH, 6),
            "step_x": round(SUB_DX / FW, 6), "step_y": round(SUB_DY / FH, 6),
            "radius": round(SUB_R / mn, 6), "rows": 10, "cols": 2,
            "value_axis": "rows", "value_labels": [str(i) for i in range(10)],
            "page": "front",
        }
    t["score_scheme"].update({
        "objective_per_question": 1.0,
        "subjective_max": {"主观1": 20, "主观2": 20},
        "full_score": 45 + 40,
        "subjective_mode": "omr",
    })
    return t


# ---------------- 模拟扫描（纸边 + 旋转 + 透视 + JPEG） ----------------
def simulate_scan(img, angle=0.5, seed=1):
    rng = np.random.default_rng(seed)
    m = 150
    canvas = np.full((H + 2 * m, W + 2 * m, 3), 255, dtype=np.uint8)
    canvas[m:m + H, m:m + W] = img
    HH, WW = canvas.shape[:2]
    M = cv2.getRotationMatrix2D((WW / 2, HH / 2), angle, 1.0)
    out = cv2.warpAffine(canvas, M, (WW, HH), flags=cv2.INTER_LINEAR,
                         borderValue=(255, 255, 255))
    j = int(rng.uniform(6, 18))
    src = np.float32([[j, j], [WW - j, j * 0.5], [WW - j * 0.5, HH - j], [j * 0.5, HH - j]])
    dst = np.float32([[0, 0], [WW, 0], [WW, HH], [0, HH]])
    out = cv2.warpPerspective(out, cv2.getPerspectiveTransform(src, dst),
                              (WW, HH), flags=cv2.INTER_LINEAR,
                              borderValue=(255, 255, 255))
    ok, buf = cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return cv2.imdecode(buf, cv2.IMREAD_COLOR)


# ---------------- 主流程 ----------------
def main():
    rng = np.random.default_rng(7)
    key = {q: str(rng.choice(OPTS)) for q in range(1, 46)}

    cards = {
        "空白卡": (draw_card(None), None),
        "标准答案卡": (draw_card({"student_no": "000000000",
                                  "choices": {int(q): a for q, a in key.items()},
                                  "subs": {}}), None),
    }
    # 学生卡1：考号 20260001，错 5 题，主观 12+8
    s1 = {q: (a if i >= 5 else "A" if a != "A" else "B")
          for i, (q, a) in enumerate(key.items())}
    cards["学生卡1"] = (draw_card({"student_no": "20260001", "choices": s1,
                                   "subs": {"主观1": 12, "主观2": 8}}),
                        {"no": "20260001", "wrong": 5, "subs": {"主观1": 12, "主观2": 8}})
    # 学生卡2：考号 20260002，第 7/23 题漏涂，主观 20+15
    s2 = dict(key)
    s2.pop(7), s2.pop(23)
    cards["学生卡2"] = (draw_card({"student_no": "20260002", "choices": s2,
                                   "subs": {"主观1": 20, "主观2": 15}}),
                        {"no": "20260002", "wrong": 2, "subs": {"主观1": 20, "主观2": 15}})

    out_dir = os.path.join(ROOT, "output", "打印答题卡")
    os.makedirs(out_dir, exist_ok=True)

    # 模板保存（template.py 会校验结构）+ 存 templates/
    tpl = build_template()
    tpl_path = os.path.join(ROOT, "templates", "流星练习测试卡.json")
    tmpl.save_template(tpl, tpl_path)
    print("模板已保存:", tpl_path)

    paths = {}
    for name, (img, _) in cards.items():
        p = os.path.join(out_dir, f"示例_{name}.png" if name != "空白卡"
                         else os.path.join(out_dir, "流星练习测试卡_空白_A4.png"))
        omr.save_image(p, img)
        paths[name] = p

    def save_pdf(src_png, dst_pdf):
        from reportlab.lib.pagesizes import A4
        from reportlab.pdfgen import canvas as rl_canvas
        c = rl_canvas.Canvas(dst_pdf, pagesize=A4)
        c.drawImage(src_png, 0, 0, A4[0], A4[1])
        c.showPage()
        c.save()

    save_pdf(paths["空白卡"], os.path.join(out_dir, "流星练习测试卡_空白_A4.pdf"))

    # ---- 验证 1：生成图直接识别 ----
    print("\n===== 验证 1：生成图直接识别 =====")
    ok_all = True
    for name, (img, expect) in cards.items():
        if name == "空白卡":
            continue
        res = omr.recognize_card(img, json.loads(json.dumps(tpl)), page_name=name)
        ok_all &= _check(name, res, key, expect)

    # ---- 验证 2：模拟扫描后识别 ----
    print("\n===== 验证 2：模拟扫描（纸边+0.5°旋转+透视+JPEG85）=====")
    for name, (img, expect) in cards.items():
        if name == "空白卡":
            continue
        sim = simulate_scan(img, angle=0.5, seed=hash(name) % 100)
        res = omr.recognize_card(sim, json.loads(json.dumps(tpl)), page_name=name + "_sim")
        ok_all &= _check(name + "(模拟扫描)", res, key, expect)

    # 空白卡：模拟扫描后应识别为全空、无崩溃
    sim_blank = simulate_scan(omr.load_image(paths["空白卡"]), angle=-0.7, seed=99)
    res_b = omr.recognize_card(sim_blank, json.loads(json.dumps(tpl)), page_name="blank_sim")
    n_filled = sum(1 for v in res_b["choices"].values() if v)
    blank_ok = (not res_b["student_no"] and n_filled == 0
                and all(v is None for v in res_b["sub_scores"].values()))
    print(f"空白卡(模拟扫描): 考号={res_b['student_no']!r} 已涂选择题={n_filled} → "
          f"{'✅' if blank_ok else '❌'}")
    ok_all &= blank_ok

    # 合订 PDF（测试打印用：答案卡+两张学生卡）
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas as rl_canvas
    pdf = os.path.join(out_dir, "测试打印_答案卡+学生卡.pdf")
    c = rl_canvas.Canvas(pdf, pagesize=A4)
    for name in ["标准答案卡", "学生卡1", "学生卡2"]:
        c.drawImage(paths[name], 0, 0, A4[0], A4[1])
        c.showPage()
    c.save()
    print(f"\n产物目录: {out_dir}")
    print("✅ 全部验证通过" if ok_all else "❌ 存在验证失败项，见上方输出")
    return 0 if ok_all else 1


def _check(name, res, key, expect):
    ok = True
    if expect:
        no_ok = res["student_no"] == expect["no"]
        n_wrong = sum(1 for q, a in key.items() if res["choices"].get(q) != a)
        # 漏涂题既不等于 key 也算"错"，但识别结果应为 None
        n_blank = sum(1 for q, a in key.items() if res["choices"].get(q) is None)
        sub_ok = all(res["sub_scores"].get(k) == v for k, v in expect["subs"].items())
        score_ok = n_wrong == expect["wrong"]
        ok = no_ok and sub_ok and score_ok
        print(f"{name}: 考号={res['student_no']}({'✅' if no_ok else '❌期望' + expect['no']}) "
              f"错/漏涂={n_wrong}(期望{expect['wrong']}, 其中漏涂{n_blank}) "
              f"主观={res['sub_scores']}({'✅' if sub_ok else '❌'}) "
              f"→ {'✅' if ok else '❌'}")
    else:
        n_ok = sum(1 for q, a in key.items() if res["choices"].get(q) == a)
        ok = n_ok == 45
        print(f"{name}: 标准答案 45 题识别 {n_ok}/45 → {'✅' if ok else '❌'}")
    return ok


if __name__ == "__main__":
    sys.exit(main())
