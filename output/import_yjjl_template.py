# -*- coding: utf-8 -*-
"""阅卷精灵模板导入器：通用答题卡模板.txt（GBK JSON）→ 我们的模板 JSON。

阅卷精灵格式（已解析）：
  外层 [{Id, Name, Context(转义JSON)}]，Context = {Pages:{A1:{Graphs,Size}}, Dpi, ...}
  Graphs: 348 个图形，每个带 RectangleF(像素@模板Dpi)/Property(Index,Value,BlockIndex,...)/Type:
    LocationImage      定位文字块（通用/请在/无效），Anchor=中心点
    LocationImageOut   定位搜索区
    Number ×90         考号数字框（Index=数位1-9，Value=0-9）
    Object ×200        选择框（Index=题号，Value=A/B/C/D，BlockIndex=块）
    Score  ×52         主观分框（ScoreName=大题，Value=数字0-25）
  页面 1655×2325 @200DPI；坐标为模板页绝对像素。

转换策略：按组聚类成我们的网格（origin/step/radius 归一化到 0~1 相对模板页），
识别时由 align_card 把扫描图对齐到整页（我们的对齐基准同为"卡片外框=整页"）。
"""
import json
import sys
import os
import collections

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app import template as tmpl


def rect(g):
    r = g.get("RectangleF") or {}
    return float(r.get("X", 0)), float(r.get("Y", 0)), float(r.get("Width", 0)), float(r.get("Height", 0))


def load_yjjl(path):
    raw = open(path, "rb").read().decode("gbk", errors="replace")
    outer = json.loads(raw)
    return json.loads(outer[0]["Context"])


def convert(path, out_path=None):
    ctx = load_yjjl(path)
    page = ctx["Pages"]["A1"]
    PW, PH = map(float, page["Size"].split(","))
    dpi = float(ctx.get("Dpi", 200))
    graphs = page["Graphs"]

    numbers = [g for g in graphs.values() if g["Type"] == "Number"]
    objects = [g for g in graphs.values() if g["Type"] == "Object"]
    scores = [g for g in graphs.values() if g["Type"] == "Score"]
    anchors = [g for g in graphs.values() if g["Type"] == "LocationImage"]

    t = tmpl.new_template(os.path.splitext(os.path.basename(path))[0] + "_导入")
    t["dpi"] = int(dpi)
    mn = min(PW, PH)

    # ---- 考号：Index=数位(1..n)，Value=数字 ----
    by_digit = collections.defaultdict(list)
    for g in numbers:
        p = g["Property"]
        by_digit[p["Index"]].append((p["Value"], rect(g)))
    digits = sorted(by_digit)
    labels = sorted(v for v, _ in by_digit[digits[0]])
    # 数位沿 x（Index 递增），候选值沿 y（labels 排序后的行）
    x0s = []
    for d in digits:
        cells = by_digit[d]
        x0s.append(min(cx + cw / 2 for _, (cx, cy, cw, ch) in cells))
    y0s = {}
    for v, (cx, cy, cw, ch) in by_digit[digits[0]]:
        y0s[v] = cy + ch / 2
    rows = [y0s[v] for v in labels]
    t["grids"]["student_no"] = {
        "origin_x": round(x0s[0] / PW, 6), "origin_y": round(rows[0] / PH, 6),
        "step_x": round((x0s[-1] - x0s[0]) / max(len(x0s) - 1, 1) / PW, 6),
        "step_y": round((rows[-1] - rows[0]) / max(len(rows) - 1, 1) / PH, 6),
        "radius": round(by_digit[digits[0]][0][1][3] * 0.7 / mn, 6),  # 红框高×0.7（学生笔迹常超框）
        "rows": len(labels), "cols": len(digits),
        "value_axis": "rows", "value_labels": labels, "page": "front",
    }

    # ---- 选择题：题号连续走查分块（换列/换带/行距异常即断块）----
    qcells = collections.defaultdict(dict)  # q -> {选项: rect}
    for g in objects:
        p = g["Property"]
        qcells[p["Index"]][p["Value"]] = rect(g)
    qs_all = sorted(qcells)
    # 每题锚点 = 最小 x 选项的左上
    anchor = {}
    for q in qs_all:
        o0 = min(qcells[q], key=lambda o: qcells[q][o][0])
        x, y, w_, h_ = qcells[q][o0]
        anchor[q] = (x, y)
    blocks = []
    cur = [qs_all[0]]
    for prev, nxt in zip(qs_all, qs_all[1:]):
        px, py = anchor[prev]
        nx, ny = anchor[nxt]
        same_block = (abs(nx - px) < 100 and 0 < ny - py < 60)
        if same_block:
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
            for o, (cx, cy, cw, ch) in qcells[q].items():
                centers[(q, o)] = (cx + cw / 2, cy + ch / 2)
        q0, q1 = centers[(qs[0], opts[0])], centers[(qs[-1], opts[0])]
        o0, o1 = centers[(qs[0], opts[0])], centers[(qs[0], opts[-1])]
        ch_grids.append({
            "origin_x": round(q0[0] / PW, 6), "origin_y": round(q0[1] / PH, 6),
            "step_x": round((o1[0] - o0[0]) / max(len(opts) - 1, 1) / PW, 6),
            "step_y": round((q1[1] - q0[1]) / max(len(qs) - 1, 1) / PH, 6),
            "radius": round(qcells[qs[0]][opts[0]][3] * 0.7 / mn, 6),
            "rows": len(qs), "cols": len(opts),
            "options": opts, "value_labels": opts, "page": "front",
        })
    # 按块的首题号排序（作者号权威；y 抖动不可靠）
    order = {id(g): min(qs) for g, qs in zip(ch_grids, blocks)}
    ch_grids.sort(key=lambda g: order[id(g)])
    t["grids"]["choices"] = ch_grids

    # ---- 主观分：ScoreName 分组，Value=数字 ----
    by_sub = collections.defaultdict(list)
    for g in scores:
        p = g["Property"]
        by_sub[p["ScoreName"]].append((p["Value"], rect(g)))
    for sid, cells_ in by_sub.items():
        vals = sorted({v for v, _ in cells_}, key=lambda x: float(x))
        c = {v: (cx + cw / 2, cy + ch / 2) for v, (cx, cy, cw, ch) in cells_}
        # 判断数字沿 x 还是 y（多数条形分数条沿 x）
        xs = [c[v][0] for v in vals]
        ys = [c[v][1] for v in vals]
        along_x = (max(ys) - min(ys)) <= (max(xs) - min(xs))
        first, last = c[vals[0]], c[vals[-1]]
        n = max(len(vals) - 1, 1)
        if along_x:
            gdef = {
                "origin_x": round(first[0] / PW, 6), "origin_y": round(first[1] / PH, 6),
                "step_x": round((last[0] - first[0]) / n / PW, 6), "step_y": 0.0,
                "rows": 1, "cols": len(vals), "value_axis": "cols",
            }
        else:
            gdef = {
                "origin_x": round(first[0] / PW, 6), "origin_y": round(first[1] / PH, 6),
                "step_x": 0.0, "step_y": round((last[1] - first[1]) / n / PH, 6),
                "rows": len(vals), "cols": 1, "value_axis": "rows",
            }
        gdef.update({"radius": round(cells_[0][1][3] * 0.7 / mn, 6),
                     "value_labels": vals, "page": "front"})
        sid2 = sid if str(sid).startswith("主观") else f"主观{sid}"
        t["sub_score_grids"][sid2] = gdef
        mx = max(float(v) for v in vals)
        t["score_scheme"]["subjective_max"][sid2] = mx

    t["score_scheme"]["full_score"] = None
    # 页面尺寸 + 定位点（锚点相对坐标系的基准；ImageBase64 = "0101…|宽,高" 的
    # 1-bit 像素串，1=墨，行优先）
    t["page_size"] = [PW, PH]
    t["anchors"] = []
    for g in anchors:
        r = g.get("RectangleF") or {}
        b64 = g.get("ImageBase64") or ""
        if "|" in b64:
            px_str, _, wh = b64.rpartition("|")
            try:
                w_, h_ = map(float, wh.split(","))
                t["anchors"].append({
                    "x": float(r.get("X", 0)) + float(r.get("Width", 0)) / 2,
                    "y": float(r.get("Y", 0)) + float(r.get("Height", 0)) / 2,
                    "w": w_, "h": h_, "patch": px_str,
                })
            except Exception:
                pass
    n_choice = sum(g["rows"] for g in ch_grids)
    print(f"导入：考号 {len(digits)} 位 | 选择题 {n_choice} 题（{len(ch_grids)} 块）"
          f" | 主观 {[k for k in t['sub_score_grids']]} | 定位点 {len(t['anchors'])} 个")
    if out_path is None:
        out_path = os.path.join(ROOT, "templates",
                                os.path.splitext(os.path.basename(path))[0] + ".json")
    tmpl.save_template(t, out_path)
    print("已保存:", out_path)
    return t


if __name__ == "__main__":
    src = sys.argv[1] if len(sys.argv) > 1 else \
        r"C:\Users\f1234\Desktop\通用答题卡模板.txt.###"
    convert(src)
