# -*- coding: utf-8 -*-
"""scanpick —— 回归脚本的「真实扫描件」定位器。

背景：dist/流星阅卷/data/scans 下的批次按保留策略（storage.retention_days）
轮换，旧批次会被删掉。回归脚本若把批次目录名写死（如 20261017_160423），
数据一转这条回归就无声失效——脚本本身还"跑过了"，但断言的东西早就不存在
（历史上 test_llm_mock / test_autoflip_pdf 就栽在这上面）。

这里统一改成「按需在现存批次里挑」：
  pick_batches()             → 现存批次 [(批次名, [页路径...]), ...]
  pick_page_with_ink()       → 找一个「所有主观答题区都有笔迹」的页
                              （智能阅对空白答题区会跳过批改，空白页测不了
                                「两题都调模型」这条）
找不到就返回 None，由调用方决定跳过还是报错——不再假装跑过。
"""
import glob
import json
import os


def _scan_root(subj="物理"):
    return os.path.join("dist", "流星阅卷", "data", "scans", subj)


def pick_batches(subj="物理", max_batches=0):
    """现存扫描批次 [(批次名, [页路径...]), ...]（按批次名排序）。"""
    root = _scan_root(subj)
    if not os.path.isdir(root):
        return []
    out = []
    for d in sorted(os.listdir(root)):
        pages = sorted(glob.glob(os.path.join(root, d, "page_*.jpg")))
        if pages:
            out.append((d, pages))
            if max_batches and len(out) >= max_batches:
                break
    return out


def pick_page_with_ink(template_path, subj="物理", max_batches=0,
                       max_pages=60):
    """找一个「每个 essay_region 都有笔迹」的真实扫描页；找不到返回 None。"""
    from app import omr

    if not os.path.isfile(template_path):
        return None
    tpl = json.load(open(template_path, encoding="utf-8"))
    regions = tpl.get("essay_regions") or {}
    if not regions:
        return None
    for _batch, pages in pick_batches(subj, max_batches):
        for p in pages[:max_pages]:
            try:
                img = omr.load_image(p)
                ok = True
                for _sid, reg in regions.items():
                    crop = omr.crop_region(img, reg["rect"])
                    if omr.crop_is_blank(crop):
                        ok = False
                        break
            except Exception:
                continue
            if ok:
                return p
    return None
