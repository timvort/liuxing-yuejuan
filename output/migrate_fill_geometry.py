# -*- coding: utf-8 -*-
"""把语法填空的每格几何搬进答题卡模板（fill_geometry）。

为什么几何要进模板（不是留在 output/ 里）：
    - 几何是**卡版式**的属性（哪一格对应第几题、占横带多少比例），
      换套卷子格子位置就变 → 必须跟着模板走，不能写死在代码里；
    - output/pilot_fill/cell_geom.json 是**试点标定产物**，不在 git 跟踪的
      运行数据里，打包版根本没有 → 主程序不能从那里读。

写进模板 essay_regions[区域]["fill_geometry"]["rows"]，格式：
    "rows": [[{"q":56,"fx0":..,"fx1":..,"fy0":..,"fy1":..}, ...], ...]

用法：
    python output/migrate_fill_geometry.py            # 迁移到模板
    python output/migrate_fill_geometry.py --check    # 只校验，不写
"""
import json
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GEOM = os.path.join(ROOT, "output", "pilot_fill", "cell_geom.json")
TPL = os.path.join(ROOT, "templates", "英语答题卡.json")
DIST_TPL = os.path.join(ROOT, "dist", "流星阅卷", "data", "templates",
                        "英语答题卡.json")
REGION = "主观1"


def main():
    check_only = "--check" in sys.argv
    if not os.path.exists(GEOM):
        print("SKIP: 找不到几何标定文件", GEOM)
        sys.exit(0)
    with open(GEOM, encoding="utf-8") as f:
        geom = json.load(f)
    rows = geom.get("rows")
    if not rows:
        print("SKIP: cell_geom.json 里没有 rows（几何未标定）")
        sys.exit(0)

    with open(TPL, encoding="utf-8") as f:
        tpl = json.load(f)
    reg = (tpl.get("essay_regions") or {}).get(REGION)
    if reg is None:
        print("SKIP: 模板里没有 essay_regions[%s]" % REGION)
        sys.exit(0)

    band_rect = geom.get("band_rect")
    if band_rect and list(reg.get("rect") or []) != list(band_rect):
        print("⚠ 横带 rect 与模板 %s.rect 不一致：几何 %s vs 模板 %s"
              % (REGION, band_rect, reg.get("rect")))
        print("   几何是相对横带的比例，rect 不一致会整体错位——先核对再迁移。")
        if not check_only:
            sys.exit(1)

    old = (reg.get("fill_geometry") or {}).get("rows")
    if old == rows:
        print("模板已有同样的 fill_geometry，无需改动")
    elif check_only:
        print("CHANGED: 模板 fill_geometry 与标定文件不一致")
        sys.exit(1)
    else:
        reg.setdefault("fill_geometry", {})["rows"] = rows
        with open(TPL, "w", encoding="utf-8") as f:
            json.dump(tpl, f, ensure_ascii=False, indent=2)
        print("已写入 %s：essay_regions[%s].fill_geometry.rows（%d 行）"
              % (os.path.basename(TPL), REGION, len(rows)))

    # dist 副本也同步（打包后的运行副本）
    if os.path.exists(DIST_TPL):
        with open(DIST_TPL, encoding="utf-8") as f:
            dt = json.load(f)
        dreg = (dt.get("essay_regions") or {}).get(REGION)
        if dreg is not None:
            dreg.setdefault("fill_geometry", {})["rows"] = rows
            with open(DIST_TPL, "w", encoding="utf-8") as f:
                json.dump(dt, f, ensure_ascii=False, indent=2)
            print("已同步 dist 副本")
    else:
        print("（dist 副本不存在，打包时会自动同步 templates/）")

    print("几何：%d 格" % sum(len(r) for r in rows))


if __name__ == "__main__":
    main()
