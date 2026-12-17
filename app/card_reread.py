# -*- coding: utf-8 -*-
"""异常卡学号严格重读（v1.32.0）。

触发场景（用户 2026-11-17 第 2 条）：
  1. 两张卡识别成同一个学号 —— 其中一张多半是尾号读错；
  2. 「主要班级」（本次识别卡数最多的班）之外某班只有 1 张卡 ——
     也可能是尾号串到别的班，或学生自己涂错；
  3. 顺带处理考号未涂 / 不在名单（本来就进不了成绩，重读无损失）。

重读口径：
  - 只在**本班缺考学号**里找候选（用户明确要求「重点匹配当前主要班级缺考人员」）；
  - 严格 = 在考号网格上做 ±1 行 × ±0.25 列的多偏移重读，再从每个数位
    的墨迹比例里枚举次优候选，用「证据分」跟原读数比较；
  - 只有候选**精确等于某个缺考学号**且证据明显更强时才自动改号并打旗标；
    只是接近（汉明距离 1）时**不改号**，只打「请人工核对」旗标——
    学生自己涂错的情况必须留给老师定夺。

本模块不依赖 GUI，可直接单测；真正的图像重读走 omr 的同一套前置流程
（recognize_card(return_aligned=True)），避免口径漂移。
"""
import os
from collections import Counter

from . import omr

# 多偏移重读的搜索范围（行/列单位，跟网格 step 相乘）
_DY = (-1.0, -0.75, -0.5, -0.25, 0.0, 0.25, 0.5, 0.75, 1.0)
_DX = (-0.25, 0.0, 0.25)
# 每个数位最多枚举几个次优候选（组合数会指数涨，必须封顶）
_TOP_PER_DIGIT = 3
_MAX_COMBOS = 2048
# 自动改号的证据门槛：候选比原读数高 15% 且绝对高 0.20
_AUTO_RATIO = 1.15
_AUTO_MARGIN = 0.20


def _cls_of(no, rows):
    info = rows.get(str(no)) or {}
    return str(info.get("班级") or "")


def analyze_targets(omr_results, roster):
    """算出本次的「主要班级 + 缺考号 + 需要重读的卡」。

    返回 dict:
      main_class: 卡数最多的班名（名单没写班级时为 ""）
      absent:     [缺考学号]（主要是本班，名单无班级时为全部未出现的号）
      targets:    {下标: 原因}
      class_counts: {班名: 卡数}
    """
    rows = (roster.rows if roster is not None else {}) or {}
    results = list(omr_results or [])
    nos = [str((r or {}).get("student_no") or "") for r in results]
    cnt = Counter(n for n in nos if n)
    cls_cnt = Counter()
    for n in nos:
        if n and n in rows:
            c = _cls_of(n, rows)
            if c:
                cls_cnt[c] += 1
    main_class = cls_cnt.most_common(1)[0][0] if cls_cnt else ""

    present = set(n for n in nos if n)
    absent = []
    for no in rows:
        if no in present:
            continue
        if main_class and _cls_of(no, rows) != main_class:
            continue
        absent.append(no)

    targets = {}
    for i, no in enumerate(nos):
        if not no:
            targets[i] = "考号未涂/未识别"
        elif rows and no not in rows:
            targets[i] = "考号不在名单"
        elif cnt[no] > 1:
            targets[i] = "考号重复（共%d张卡）" % cnt[no]
    # 主班之外「只有一个该班」的卡：尾号串班的高发形态
    if main_class and cls_cnt.get(main_class, 0) >= 2:
        for cls, n_card in cls_cnt.items():
            if cls == main_class or n_card != 1:
                continue
            for i, no in enumerate(nos):
                if no and no in rows and _cls_of(no, rows) == cls:
                    targets.setdefault(i, "本班仅1张卡（%s）" % cls)
    return {"main_class": main_class, "absent": absent,
            "targets": targets, "class_counts": dict(cls_cnt),
            "present": present}


def _digit_score(cols, prefix_len, digits):
    """某个具体学号在当前偏移下的证据分（各数位墨迹比例之和）。"""
    total = 0.0
    for j, ch in enumerate(digits):
        p = prefix_len + j
        if p >= len(cols):
            return 0.0
        ratios = cols[p].get("ratios") or []
        if not ch.isdigit() or int(ch) >= len(ratios):
            return 0.0
        total += float(ratios[int(ch)])
    return total


def strict_candidates(gray, template, expected_ids, original_no=""):
    """多偏移 + 次优数位枚举，返回与缺考号相关的候选。

    gray: 已对齐的灰度图（ndarray）
    expected_ids: 本班缺考学号（只在这些号里找）
    返回 (auto_no, near_list, debug)：auto_no 为可自动采纳的学号或 ""；
    near_list 为 [(学号, 汉明距离)]，只供人工核对提示。
    """
    expected = [str(x) for x in (expected_ids or []) if str(x)]
    if gray is None or not expected or not template:
        return "", [], {"readings": 0}
    grid = (template.get("grids") or {}).get("student_no")
    if not grid:
        return "", [], {"readings": 0}
    prefix = str(template.get("student_no_prefix") or "").strip()
    npre = len(prefix) if prefix and len(prefix) < int(grid.get("cols", 0)) else 0
    cap = 210.0 if template.get("_dropout") else 170.0

    scores = {}                      # 学号 -> 最高证据分
    readings = 0
    for dy in _DY:
        for dx in _DX:
            g2 = dict(grid)
            g2["origin_y"] = float(grid["origin_y"]) + dy * float(grid["step_y"])
            g2["origin_x"] = float(grid["origin_x"]) + dx * float(grid["step_x"])
            try:
                cols, _mat = omr.read_digits_grid(gray, g2, cap=cap)
            except Exception:
                continue
            readings += 1
            vals = [c.get("value") for c in cols]
            # 前缀是模板级常量（名单全员相同），读不出来/读得花都不影响
            # 尾段重读；只要求尾段各位读全。
            if any(v is None for v in vals[npre:]):
                continue
            tail_len = len(cols) - npre
            # ① 本次偏移直接读出的号
            sid = (prefix + "".join(vals[npre:])) if npre else "".join(vals)
            scores[sid] = max(scores.get(sid, 0.0),
                              _digit_score(cols, npre, sid[npre:]))
            # ② 逐位数次优候选组合（读整块错位/骑线时最优值未必是真值）
            choices = []
            for p in range(npre, len(cols)):
                ratios = cols[p].get("ratios") or []
                pairs = sorted(enumerate(ratios), key=lambda t: -t[1])[:_TOP_PER_DIGIT]
                choices.append([str(i) for i, _ in pairs if float(_) > 0.0] or ["0"])
            n_combo = 1
            for ch in choices:
                n_combo *= len(ch)
            if n_combo > _MAX_COMBOS:
                continue
            import itertools
            for combo in itertools.product(*choices):
                tail = "".join(combo)
                if len(tail) != tail_len:
                    continue
                sid2 = prefix + tail
                sc = _digit_score(cols, npre, tail)
                if sc > scores.get(sid2, 0.0):
                    scores[sid2] = sc

    orig = str(original_no or "")
    orig_score = scores.get(orig, 0.0)
    auto_no = ""
    best = (-1.0, "")
    for no in expected:
        sc = scores.get(no, 0.0)
        if sc > best[0]:
            best = (sc, no)
    # 精确命中缺考号，且证据明显强于原读数 → 自动改号
    if best[1] and best[0] >= _AUTO_MARGIN and (
            not orig or best[0] > orig_score * _AUTO_RATIO + _AUTO_MARGIN):
        auto_no = best[1]
    # 只接近（尾段差 1 位）→ 提示人工，绝不自动改
    near = []
    if not auto_no and orig:
        t_orig, t_exp = orig[npre:], None
        for no in expected:
            t_exp = no[npre:]
            if len(t_orig) != len(t_exp):
                continue
            dist = sum(a != b for a, b in zip(t_orig, t_exp))
            if 0 < dist <= 1 and scores.get(no, 0.0) >= _AUTO_MARGIN:
                near.append((no, dist))
    near.sort(key=lambda t: (t[1], -scores.get(t[0], 0.0)))
    return auto_no, near, {"readings": readings, "best": best[1],
                           "best_score": round(best[0], 3),
                           "orig_score": round(orig_score, 3)}


def reread_one(img_path, template, expected_ids, original_no="",
               dropout=None):
    """对一张卡做严格重读。返回 dict（不抛异常，失败时 ok=False）。"""
    out = {"ok": False, "auto_no": "", "near": [], "read_no": "",
           "reason": "", "debug": {}}
    if not img_path or not os.path.exists(img_path):
        out["reason"] = "没有可用的存档原图"
        return out
    try:
        from .image_prep import looks_color
        img = omr.load_image(img_path)
        d = dropout
        if d is None:
            d = bool(looks_color(img))
        # v2.4.0：不再预转换——彩色原图交给识别入口，对齐后再去红
        tpl = dict(template or {})
        tpl["_dropout"] = bool(d)
        res = omr.recognize_card_autoflip(
            img, tpl, read_subjective=False, return_aligned=True,
            dropout=d)
        gray = res.pop("_aligned_gray", None)
        out["read_no"] = str(res.get("student_no") or "")
        auto_no, near, debug = strict_candidates(
            gray, tpl, expected_ids, original_no=original_no)
        out.update(ok=True, auto_no=auto_no, near=near, debug=debug)
    except Exception as e:
        out["reason"] = "%s: %s" % (type(e).__name__, e)
    return out


def rerecognize_abnormal(omr_results, roster, template, do_read=None,
                         max_targets=0, target_idxs=None):
    """对整个结果集跑一遍异常卡重读（纯逻辑，GUI 与测试共用）。

    do_read(img_path, template, expected, original_no) -> dict；
    缺省用 reread_one，测试可注入假实现。
    max_targets: >0 时最多重读这么多张（大批量验证抽样用），均匀取样；
                 默认 0 = 全部。
    返回 (info, changes, notes)：
      info = analyze_targets 的结果；changes = [{idx, old, new, reason, debug}]；
      notes = 需要人工核对的文字提示。
    """
    info = analyze_targets(omr_results, roster)
    changes, notes = [], []
    targets = info["targets"]
    if not targets or not info["absent"] or not template:
        return info, changes, notes
    reader = do_read or reread_one
    expected = list(info["absent"])
    idxs = sorted(targets) if target_idxs is None else [
        i for i in target_idxs if i in targets]
    if max_targets and len(idxs) > max_targets:
        step = len(idxs) / float(max_targets)
        idxs = [idxs[min(len(idxs) - 1, int(i * step))]
                for i in range(max_targets)]
        idxs = sorted(set(idxs))
        notes.append("异常卡共 %d 张，本次抽样重读 %d 张"
                     % (len(targets), len(idxs)))
    for idx in idxs:
        res = omr_results[idx] if 0 <= idx < len(omr_results) else None
        if not isinstance(res, dict):
            continue
        old = str(res.get("student_no") or "")
        try:
            r = reader(res.get("_img"), template, expected, old)
        except Exception as e:
            notes.append("第%d张卡重读失败：%s" % (idx + 1, e))
            continue
        if not r.get("ok"):
            notes.append("第%d张卡未重读：%s" % (idx + 1, r.get("reason", "未知原因")))
            continue
        new = str(r.get("auto_no") or "")
        # 自动改号只接受「本来就是异常号」且新号当前无人占用
        if new and new != old and new not in info["present"]:
            res["student_no"] = new
            info["present"].discard(old)
            info["present"].add(new)
            expected = [x for x in expected if x != new]
            detail = r.get("debug") or {}
            res.setdefault("flags", []).append(
                "异常卡重读：原号%s→%s（匹配本班缺考号，%s；证据 %.2f→%.2f，"
                "请对照原图核对）" % (old or "空", new, targets[idx],
                                   detail.get("orig_score", 0),
                                   detail.get("best_score", 0)))
            changes.append({"idx": idx, "old": old, "new": new,
                            "reason": targets[idx], "debug": detail})
        elif r.get("near"):
            near_txt = "、".join(x[0] for x in r["near"][:3])
            res.setdefault("flags", []).append(
                "异常卡重读提示：学号%s 接近本班缺考号 [%s]，重读未能确认，"
                "请人工核对是否学生涂错" % (old or "空", near_txt))
            notes.append("第%d张卡：学号%s 疑似缺考号 [%s]（未自动改）"
                         % (idx + 1, old or "空", near_txt))
    return info, changes, notes
