# -*- coding: utf-8 -*-
"""
yjjl_import.py — 阅卷精灵模板导出文件导入（.txt/.###，GBK JSON）

阅卷精灵格式：
  外层 [{Id, Name, Context(转义JSON)}]
  Context.Pages.A1.Graphs = {guid: 图形}
    Type=Number  考号数字框（Index=数位，Text=数字字符）
    Type=Object  选择框（Index=题号，Text=选项字母）
    Type=Score   主观分框（ScoreName=大题号，ScoreIndex=格位序号）
    Type=LocationImage/LocationImageOut  定位文字块/搜索区
  坐标 = 模板页像素 @ 模板 Dpi（通常 200）；页面 Size "宽, 高"

转换后生成我们的模板 JSON（坐标归一化 0~1，带 anchors/page_size 供锚点配准）。
分数条值方向：x 递增 = 分值递减（25 在最左、0 在最右，与卡面一致）。
"""
import json
import os
import sys
import collections

from . import template as tmpl


def _rect(g):
    r = g.get("RectangleF") or {}
    return (float(r.get("X", 0)), float(r.get("Y", 0)),
            float(r.get("Width", 0)), float(r.get("Height", 0)))


def load_context(path):
    """读 .txt/.### 文件 → Context dict（自动识别编码）。"""
    raw = open(path, "rb").read()
    for enc in ("gbk", "utf-8"):
        try:
            outer = json.loads(raw.decode(enc))
            if isinstance(outer, list) and outer and "Context" in outer[0]:
                return json.loads(outer[0]["Context"]), outer[0].get("Name", "")
            # 可能已是内层格式
            if "Pages" in outer:
                return outer, ""
        except Exception:
            continue
    raise ValueError("无法解析文件——不是阅卷精灵模板导出格式")


def import_yjjl(path, out_path=None, name=None, save=True):
    """导入阅卷精灵模板导出文件。返回 (模板 dict, 信息 dict)。
    save=False 时不落盘（load_template 探测格式用）。"""
    ctx, src_name = load_context(path)
    page = ctx["Pages"]["A1"]
    PW, PH = map(float, page["Size"].split(","))
    graphs = page["Graphs"]
    mn = min(PW, PH)

    numbers = [g for g in graphs.values() if g["Type"] == "Number"]
    objects = [g for g in graphs.values() if g["Type"] == "Object"]
    scores = [g for g in graphs.values() if g["Type"] == "Score"]
    anchors = [g for g in graphs.values() if g["Type"] == "LocationImage"]
    if not numbers or not objects:
        raise ValueError("模板里没有找到考号数字框或选择题框（Number/Object 图形为空）")

    t = tmpl.new_template(name or (src_name or "阅卷精灵导入") + "_导入")
    t["dpi"] = int(ctx.get("Dpi", 200))
    t["page_size"] = [PW, PH]

    # ---- 考号：按 Index(数位) 聚合，每数位内按 y 排列候选值 0-9 ----
    by_digit = collections.defaultdict(list)   # 数位 -> [(值字符, cx, cy)]
    for g in numbers:
        p = g["Property"]
        x, y, w, h = _rect(g)
        by_digit[p["Index"]].append((p.get("Text", p.get("Value", "")), x + w / 2, y + h / 2, h))
    digits = sorted(by_digit)
    d0 = digits[0]
    cells0 = sorted(by_digit[d0], key=lambda c: c[2])   # 按 y 排
    labels = [c[0] for c in cells0]
    x0s = [min(cx for _, cx, cy, h in by_digit[d]) for d in digits]
    y0 = min(cy for _, cx, cy, h in by_digit[digits[0]])
    y1 = max(cy for _, cx, cy, h in by_digit[digits[0]])
    r_h = max(h for _, cx, cy, h in by_digit[digits[0]])
    t["grids"]["student_no"] = {
        "origin_x": round(x0s[0] / PW, 6), "origin_y": round(cells0[0][2] / PH, 6),
        "step_x": round((x0s[-1] - x0s[0]) / max(len(digits) - 1, 1) / PW, 6),
        "step_y": round((cells0[-1][2] - cells0[0][2]) / max(len(labels) - 1, 1) / PH, 6),
        "radius": round(r_h * 0.7 / mn, 6),
        "rows": len(labels), "cols": len(digits),
        "value_axis": "rows", "value_labels": labels, "page": "front",
    }

    # ---- 选择题：题号连续走查分块（换列/换带即断块）----
    qcells = collections.defaultdict(dict)   # q -> {选项: (cx, cy, h)}
    for g in objects:
        p = g["Property"]
        x, y, w, h = _rect(g)
        qcells[p["Index"]][p.get("Text", p.get("Value", ""))] = (x + w / 2, y + h / 2, h)
    qs_all = sorted(qcells)
    anchor = {}
    for q in qs_all:
        o0 = min(qcells[q], key=lambda o: qcells[q][o][0])
        anchor[q] = qcells[q][o0][:2]
    blocks, cur = [], [qs_all[0]]
    for prev, nxt in zip(qs_all, qs_all[1:]):
        px, py = anchor[prev]
        nx, ny = anchor[nxt]
        if abs(nx - px) < 100 and 0 < ny - py < 60:
            cur.append(nxt)
        else:
            blocks.append(cur)
            cur = [nxt]
    blocks.append(cur)

    ch_grids = []
    for qs in blocks:
        qs = sorted(qs)
        opts = sorted(qcells[qs[0]])
        centers = {}
        for q in qs:
            for o, (cx, cy, h) in qcells[q].items():
                centers[(q, o)] = (cx, cy)
        q0 = centers[(qs[0], opts[0])]
        q1 = centers[(qs[-1], opts[0])]
        o0 = centers[(qs[0], opts[0])]
        o1 = centers[(qs[0], opts[-1])]
        r_h = max(qcells[q][o][2] for q in qs for o in qcells[q])
        ch_grids.append({
            "origin_x": round(q0[0] / PW, 6), "origin_y": round(q0[1] / PH, 6),
            "step_x": round((o1[0] - o0[0]) / max(len(opts) - 1, 1) / PW, 6),
            "step_y": round((q1[1] - q0[1]) / max(len(qs) - 1, 1) / PH, 6),
            "radius": round(r_h * 0.7 / mn, 6),
            "rows": len(qs), "cols": len(opts),
            "options": opts, "value_labels": opts, "page": "front",
        })
    # 按首题号排序（题号权威；y 抖动不可靠）
    order = {id(g): min(qs) for g, qs in zip(ch_grids, blocks)}
    ch_grids.sort(key=lambda g: order[id(g)])
    t["grids"]["choices"] = ch_grids

    # ---- 主观分条：ScoreName 分组，按 x 排序赋值 25→0（左=满分，右=0）----
    by_sub = collections.defaultdict(list)
    for g in scores:
        p = g["Property"]
        x, y, w, h = _rect(g)
        by_sub[p.get("ScoreName", "1")].append((x + w / 2, y + h / 2, h))
    for sid in sorted(by_sub):
        cells_ = sorted(by_sub[sid])
        n = len(cells_)
        vals = list(range(25, -1, -1))[:n]     # x 递增 = 值 25→0
        first, last = cells_[0], cells_[-1]
        nn = max(n - 1, 1)
        gdef = {
            "origin_x": round(first[0] / PW, 6), "origin_y": round(first[1] / PH, 6),
            "step_x": round((last[0] - first[0]) / nn / PW, 6), "step_y": 0.0,
            "radius": round(max(h for _, _, h in cells_) * 0.7 / mn, 6),
            "rows": 1, "cols": n, "value_axis": "cols",
            "value_labels": [str(v) for v in vals], "page": "front",
        }
        sid2 = sid if str(sid).startswith("主观") else "主观" + str(sid)
        t["sub_score_grids"][sid2] = gdef
        t["score_scheme"]["subjective_max"][sid2] = 25

    # ---- 定位点 ----
    t["anchors"] = []
    for g in anchors:
        x, y, w, h = _rect(g)
        b64 = g.get("ImageBase64") or ""
        patch = ""
        wh = "%g,%g" % (w, h)
        if "|" in b64:
            px_str, _, wh = b64.rpartition("|")
            patch = px_str
            try:
                wh = "%g,%g" % map(float, wh.split(","))
            except Exception:
                pass
        t["anchors"].append({
            "x": x + w / 2, "y": y + h / 2, "w": w, "h": h, "patch": patch,
        })

    n_choice = sum(g["rows"] for g in ch_grids)
    if save:
        if out_path is None:
            out_path = os.path.join(
                os.path.dirname(os.path.abspath(__file__)), "..", "templates",
                (name or src_name or "阅卷精灵导入") + ".json")
        out_path = os.path.normpath(out_path)
        tmpl.save_template(t, out_path)
    info = {
        "考号位数": len(digits), "选择题": n_choice, "块数": len(ch_grids),
        "主观题": list(t["sub_score_grids"]), "定位点": len(t["anchors"]),
        "路径": out_path,
    }
    return t, info


if __name__ == "__main__":
    src = sys.argv[1] if len(sys.argv) > 1 else \
        r"C:\Users\f1234\Desktop\1111.txt"
    t, info = import_yjjl(src)
    print(info)
