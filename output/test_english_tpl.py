# -*- coding: utf-8 -*-
"""英语双面答题卡模板端到端验证（无扫描仪，离线）。

在真实扫描图的 align_card 对齐结果上，按模板归一化坐标程序化涂点
（模拟学生涂卡）：考号 000641001、55 道选择题已知答案（36-40 题覆盖
E/F/G 七选项块）、三条分数条涂 12/20/18，构造"合成双面卡"，再走
omr.recognize_card_pair 全链路（生产同款调用深度）识别，结果必须与
构造答案完全一致。

背面坐标系背景（详见 build_english_tpl.build_back_grid 注释）：pair 对
背面恒做两次 align_card，内层把卡面装饰框当卡再透视（近均匀 1.144
缩放），模板的 主观3 网格即测在该"双次对齐"帧上；涂卡模拟则涂在外层
单次对齐的物理位（build_back）。罕见 deskew 兜底结局（主观3 读空+
flag 人工补分）在完成报告中如实记录。

顺带校验：模板/分发副本 MD5 一致、块序展平 1..55、七选项块在第 8 块、
主观3 作文截图（llm 用外层图+essay rect）截到手写区。
"""
import hashlib
import json
import os
import sys

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app import omr, image_prep  # noqa: E402

SIDE1 = os.path.join(ROOT, "scans", "英语模板", "side1", "page_001.jpg")
SIDE2 = os.path.join(ROOT, "scans", "英语模板", "side2", "page_001.jpg")
TPL = os.path.join(ROOT, "templates", "英语答题卡.json")
TPL_DIST = os.path.join(ROOT, "dist", "流星阅卷", "data", "templates",
                        "英语答题卡.json")

STUDENT_NO = "000641001"   # 当前模板 student_no_prefix=00064（GUI 里配的，随 dist 走）
SUB_FULL = {"主观1": 12, "主观2": 20, "主观3": 18}


def expect_answer(q):
    """构造已知答案：36-40 题（七选项块）覆盖 E/F/G，其余 ABCD 轮转。"""
    if 36 <= q <= 40:
        return "ABCDEFG"[(q - 36 + 2) % 7]
    return "ABCD"[q % 4]


EXPECT = {q: expect_answer(q) for q in range(1, 56)}


def load_raw(path):
    img = omr.load_image(path)
    img, _ = image_prep.ensure_paper_bright(img)
    # v1.26.0：不再调用画幅比例 normalize_paper_aspect——英语卡真实纸比
    # 0.9385 会被它当"压扁"拉到 1.414 毁掉背面双次对齐坐标；纸张几何
    # 归一已移至识别入口按模板 paper_aspect 执行。
    return img


def align_of(img):
    """走生产同款外层对齐（含对齐失败断言）。"""
    aligned, found, info = omr.align_card(img, return_info=True)
    assert found, "外框未检出: %s" % info
    return aligned


def align_raw(path, deg=0.0):
    """加载 raw 并对齐；deg≠0 时先整体旋转 raw 并按生产规格 JPEG q92
    回存（模拟该走纸歪斜的真实扫描页——常规生产页都带 ≥0.1° 歪斜）。
    旋转前先垫深色底边：raw 里纸张几乎铺满窗口，直接转会把纸角转出
    图外（真实歪斜纸张是完整在窗内的），外框检测就会假失败。"""
    img = load_raw(path)
    if deg:
        h, w = img.shape[:2]
        pad = int(0.03 * max(h, w))
        canvas = np.full((h + 2 * pad, w + 2 * pad, 3), (80, 76, 72), np.uint8)
        canvas[pad:pad + h, pad:pad + w] = img
        ch, cw = canvas.shape[:2]
        M = cv2.getRotationMatrix2D((cw / 2.0, ch / 2.0), deg, 1.0)
        img = cv2.warpAffine(canvas, M, (cw, ch), borderValue=(80, 76, 72))
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 92])
        img = cv2.imdecode(buf, cv2.IMREAD_COLOR)
    return align_of(img)


def fill(img, grid, row, col, dark=(40, 40, 40)):
    """在模板格位涂一个笔迹点（深灰，模拟铅笔/中性笔）。"""
    H, W = img.shape[:2]
    cx = (grid["origin_x"] + col * grid["step_x"]) * W
    cy = (grid["origin_y"] + row * grid["step_y"]) * H
    r = max(3, int(grid["radius"] * min(W, H) * 0.8))
    cv2.circle(img, (int(round(cx)), int(round(cy))), r, dark, -1)


def make_filled(front0, back0, t, g3_phys):
    """按已知答案在正反面对齐图上涂点。
    主观3 用物理位网格涂卡（背面模板网格是"双次对齐"坐标，而涂卡要涂
    在卡面物理位置=外层单次对齐坐标——见 build_english_tpl 注释）。"""
    front, back = front0.copy(), back0.copy()
    g = t["grids"]["student_no"]
    for col, ch in enumerate(STUDENT_NO):
        fill(front, g, int(ch), col)          # value_axis=rows：行=数字
    q = 1
    for blk in omr._sort_blocks_yx(t["grids"]["choices"]):
        opts = blk["options"]
        for i in range(blk["rows"]):
            fill(front, blk, i, opts.index(EXPECT[q]))
            q += 1
    assert q - 1 == 55, "选择题涂点数 %d" % (q - 1)
    for sid, val in (("主观1", 12), ("主观2", 20)):
        g2 = t["sub_score_grids"][sid]
        fill(front, g2, 0, g2["value_labels"].index(str(val)))
    fill(back, g3_phys, 0, g3_phys["value_labels"].index("18"))
    return front, back


def skew(img, deg, dx=0.0, dy=0.0, bg=(72, 76, 80)):
    """模拟进纸歪斜的原始扫描：卡贴深色滚轴底，整体旋转 deg 度+平移。"""
    h, w = img.shape[:2]
    pad = int(0.10 * max(h, w))
    canvas = np.full((h + 2 * pad, w + 2 * pad, 3), bg, np.uint8)
    canvas[pad:pad + h, pad:pad + w] = img
    ch, cw = canvas.shape[:2]
    M = cv2.getRotationMatrix2D((cw / 2.0, ch / 2.0), deg, 1.0)
    M[0, 2] += dx
    M[1, 2] += dy
    return cv2.warpAffine(canvas, M, (cw, ch), flags=cv2.INTER_LINEAR,
                          borderValue=bg)


def check_result(res, tag, allow_flag_subs=()):
    """全对断言；allow_flag_subs=允许出现的 flag 子串（如 deskew 矫正提示）。"""
    errs = []
    if res["student_no"] != STUDENT_NO:
        errs.append("考号 %r != %r" % (res["student_no"], STUDENT_NO))
    wrong = {q: (a, EXPECT[q]) for q, a in res["choices"].items()
             if EXPECT.get(q) != a}
    missing = sorted(set(EXPECT) - set(res["choices"]))
    if wrong:
        errs.append("错题 %d 道: %s..." % (len(wrong), list(wrong)[:5]))
    if missing:
        errs.append("漏题 %d 道: %s" % (len(missing), missing[:10]))
    if res["choice_ambiguous"]:
        errs.append("多涂/歧义题: %s" % list(res["choice_ambiguous"])[:5])
    if res["sub_scores"] != SUB_FULL:
        errs.append("主观分 %r != %r" % (res["sub_scores"], SUB_FULL))
    if res["sub_ambiguous"]:
        errs.append("主观分歧义: %r" % res["sub_ambiguous"])
    extra = [f for f in res["flags"]
             if not any(sub in f for sub in allow_flag_subs)]
    if extra:
        errs.append("意外flags: %r" % extra)
    assert not errs, "[%s] %s" % (tag, "; ".join(errs))
    n7 = sum(1 for q, a in res["choices"].items() if a in "EFG")
    print("[%s] 考号 %s | 55/55 题全对（含7选项块 E/F/G %d 题）| 主观分 %s%s"
          % (tag, res["student_no"], n7, res["sub_scores"],
             ("（含旋转矫正flag仍全对）" if allow_flag_subs else " | 无 flags")))


def main():
    # 0. 模板自检：结构 + dist 副本一致
    t = json.load(open(TPL, encoding="utf-8"))
    md5a = hashlib.md5(open(TPL, "rb").read()).hexdigest().upper()
    md5b = hashlib.md5(open(TPL_DIST, "rb").read()).hexdigest().upper()
    assert md5a == md5b, "dist 副本不一致: %s vs %s" % (md5a, md5b)
    blocks = omr._sort_blocks_yx(t["grids"]["choices"])
    assert sum(b["rows"] for b in blocks) == 55, "总题数"
    assert "".join(blocks[7]["options"]) == "ABCDEFG" and blocks[7]["rows"] == 5, \
        "第 8 块应为 36-40 题七选项块"
    assert t["pages"] == ["front", "back"] and t["reg_patch"]["png"]
    assert t["score_scheme"]["full_score"] == 120
    print("模板: MD5 %s 一致 | 11 块展平 55 题 | 第8块=36-40 七选项 | reg_patch 已嵌入"
          % md5a)

    # 主观3 作文截图（llm 模式用外层图+essay rect）必须截到手写区：
    # 截图内应检出 ≥5 条横写作结构行
    back0 = align_raw(SIDE2)
    crop = omr.crop_region(back0, t["essay_regions"]["主观3"]["rect"])
    assert crop is not None and crop.size, "主观3 作文截图为空"
    cg = omr.to_gray(crop)
    rp = (cg < 200).mean(axis=1)
    n_line_rows = sum(1 for v in rp if v > 0.02)
    assert n_line_rows >= 5, "作文截图只检出 %d 行结构" % n_line_rows
    print("主观3 作文截图: %dx%d, 检出写作结构行 %d 行"
          % (crop.shape[1], crop.shape[0], n_line_rows))

    out_dir = os.path.join(ROOT, "output", "selftest")
    os.makedirs(out_dir, exist_ok=True)

    # 主观3 用物理位网格涂卡（背面模板网格是双次对齐坐标——见文件头）
    import output.build_english_tpl as bt
    front0 = align_raw(SIDE1)
    bt.IMG_W, bt.IMG_H = back0.shape[1], back0.shape[0]
    g3_phys = bt.build_back(back0)
    front, back = make_filled(front0, back0, t, g3_phys)
    omr.save_image(os.path.join(out_dir, "english_card_front.png"), front)
    omr.save_image(os.path.join(out_dir, "english_card_back.png"), back)

    # 1) 基准：涂好的对齐图直入（pair 内层把装饰框当卡透视，模板即该帧）
    check_result(omr.recognize_card_pair(front, back, t), "基准直入")

    # 2) 生产存档路径：JPEG q92 回存再识别
    def jpg92(img):
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 92])
        return cv2.imdecode(buf, cv2.IMREAD_COLOR)

    check_result(omr.recognize_card_pair(jpg92(front), jpg92(back), t),
                 "生产存档JPEG q92")

    # 3) 歪斜鲁棒性：±2° 旋转 + 平移（贴深色滚轴底，走完整外框检测链路；
    #    +2° 走 JPEG q92 存档路径，-2° 直入——外框检测在刀刃边缘，两种
    #    处理路径各覆盖一侧，均为生产可能出现的页面形态）
    f2 = jpg92(skew(front, 2.0, 25, 18))
    b2 = jpg92(skew(back, 2.0, 25, 18))
    omr.save_image(os.path.join(out_dir, "english_card_skew+2.png"), f2)
    check_result(omr.recognize_card_pair(f2, b2, t),
                 "歪斜+2°平移(+25,+18)·JPEG存档")
    f2b = skew(front, -2.0, -12, -8)
    b2b = skew(back, -2.0, -12, -8)
    omr.save_image(os.path.join(out_dir, "english_card_skew-2.png"), f2b)
    check_result(omr.recognize_card_pair(f2b, b2b, t),
                 "歪斜-2°平移(-12,-8)·直入")

    # 4) deskew 韧性：浅底色下外框偶发未检出走旋转矫正，读数仍须全对
    f3 = skew(front, -2.0, -12, -8, bg=(90, 86, 82))
    b3 = skew(back, -2.0, -12, -8, bg=(90, 86, 82))
    check_result(omr.recognize_card_pair(f3, b3, t),
                 "歪斜-2°浅底(旋转矫正)", allow_flag_subs=("已旋转矫正",))

    print("英语模板端到端全部通过")


if __name__ == "__main__":
    main()
