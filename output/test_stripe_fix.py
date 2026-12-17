# -*- coding: utf-8 -*-
"""fix_stripe_defects 单元测试（v1.27.3）：
① 净页 bitwise 零改动；② 暗/亮窄带清除；③ 填涂点穿过条纹仍保持暗度；
④ 卡上印刷竖线（不满幅）不误伤；⑤ 宽阴影带不碰；⑥ 幂等；⑦ 接线后
recognize_card 在带条纹合成卡上读数恢复。"""
import os
import sys

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.image_prep import fix_stripe_defects            # noqa: E402
from app import omr                                      # noqa: E402
from app.selftest import build_synthetic_template        # noqa: E402


def expect(cond, msg):
    if not cond:
        raise AssertionError(msg)


def paper(H=2600, W=1839, level=225):
    return np.full((H, W), level, np.uint8)


def col_dev(g, x0, x1):
    prof = np.percentile(g[::4], 85, axis=0).astype(np.float32)
    u8 = np.clip(prof, 0, 255).astype(np.uint8)
    base = cv2.medianBlur(u8.reshape(1, -1), 97).ravel().astype(np.float32)
    return float((base - prof)[x0:x1].mean())


# ① 净页零改动
clean = paper()
out, n = fix_stripe_defects(clean)
expect(n == 0 and out is clean, f"净页应零改动（n={n}）")

# ② 暗窄带清除（dev≈35、宽6px、贯穿整幅）
img = paper()
img[:, 1200:1206] = (225 - 35)
out, n = fix_stripe_defects(img)
g = cv2.cvtColor(out, cv2.COLOR_BGR2GRAY) if out.ndim == 3 else out
expect(n == 6, f"暗带6列应被检出（n={n}）")
expect(abs(col_dev(g, 1195, 1210)) < 8, f"校正后残余dev应<8（{col_dev(g, 1195, 1210):.1f}）")

# 亮窄带
img2 = paper()
img2[:, 800:806] = 250
out2, n2 = fix_stripe_defects(img2)
g2 = cv2.cvtColor(out2, cv2.COLOR_BGR2GRAY) if out2.ndim == 3 else out2
expect(n2 == 6, f"亮带6列应被检出（n={n2}）")
expect(abs(col_dev(g2, 795, 810)) < 8, f"亮带校正后残余dev应<8（{col_dev(g2, 795, 810):.1f}）")

# ③ 填涂点穿过条纹：校正后仍暗（相对纸面）
img3 = paper()
img3[:, 1200:1206] = (225 - 35)
img3[1000:1200, 1195:1211] = 90        # 深涂点骑在条纹上
out3, _ = fix_stripe_defects(img3)
g3 = cv2.cvtColor(out3, cv2.COLOR_BGR2GRAY) if out3.ndim == 3 else out3
mark = float(np.mean(g3[1100:1150, 1197:1203]))
expect(mark < 140, f"条纹上的涂点校正后应仍暗（{mark:.0f}）")

# ④ 印刷竖线（只占卡面中部 60% 高度，边距干净）不误伤
img4 = paper()
img4[500:2100, 1500:1503] = 80         # 印刷竖线
out4, n4 = fix_stripe_defects(img4)
expect(n4 == 0, f"印刷竖线不应被当作条纹（n={n4}）")
g4 = cv2.cvtColor(out4, cv2.COLOR_BGR2GRAY) if out4.ndim == 3 else out4
expect(float(np.mean(g4[1000:1010, 1500:1503])) < 120, "印刷竖线原样保留")

# ⑤ 宽阴影带（200px）不碰
img5 = paper()
img5[:, 900:1100] = (225 - 20)
out5, n5 = fix_stripe_defects(img5)
expect(n5 == 0, f"宽带不应触碰（n={n5}）")

# ⑥ 幂等：校正过的图再过一遍零改动
out6, n6 = fix_stripe_defects(out)
expect(n6 == 0 and out6 is out, "校正后应幂等（第二次判不出带）")

# ⑦ 端到端：合成卡 + 贯穿条纹 → 开清除读数恢复
tpl = build_synthetic_template()
tpl["auto_align"] = False
from app import template as tmpl_mod          # noqa: E402
base_card = omr.make_synthetic_card(NO := "0060040112",
                                    choices={i + 1: "ABCD"[(i * 7 + 3) % 4]
                                             for i in range(50)},
                                    sub_scores={"主观1": 12, "主观2": 20})
tmpl_mod.normalize_pixel_grids(tpl, base_card.shape[1], base_card.shape[0])
ref = omr.recognize_card(base_card, tpl, read_subjective=True)
expect(ref["student_no"] == NO and len(ref["choices"]) == 50,
       f"合成卡基准应正常（{ref['student_no']} / {len(ref['choices'])}题）")
striped = base_card.copy()
striped[:, 1300:1305] = np.clip(
    striped[:, 1300:1305].astype(int) - 45, 0, 255).astype(np.uint8)
r_off = omr.recognize_card(striped, tpl, read_subjective=True,
                           stripes_fix=False)
r_on = omr.recognize_card(striped, tpl, read_subjective=True,
                          stripes_fix=True)
print(f"  条纹卡 关清除: 考号={r_off['student_no']!r} 选择={len(r_off['choices'])}题 "
      f"主观={r_off['sub_scores']}")
print(f"  条纹卡 开清除: 考号={r_on['student_no']!r} 选择={len(r_on['choices'])}题 "
      f"主观={r_on['sub_scores']} flags={[f for f in r_on['flags'] if '条纹' in f]}")
expect(r_on["student_no"] == NO, f"开清除考号应恢复（{r_on['student_no']}）")
expect(len(r_on["choices"]) == 50, f"开清除选择题应恢复（{len(r_on['choices'])}）")
expect(any("条纹" in f for f in r_on["flags"]), "开清除应带条纹旗标")

print("fix_stripe_defects 单元测试全部通过")
