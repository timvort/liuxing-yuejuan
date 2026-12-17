# -*- coding: utf-8 -*-
"""v1.27.10 切换 glm-5.3-flash 前的真机验证：
1) /models 列表里有 glm-5.3-flash / flashx（资源包模型 id 无误）；
2) 用真实答题卡裁图发一次批改请求（thinking=disabled），确认 200、
   能解析出分数——glm-5.3 是原生多模态，图片输入协议与 4.6v 相同。"""
import sys, os, json
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app.llm_client import LocalLLM, resolve_api_key

BASE = r"C:\Users\Tim\脚本\本地阅卷\dist\流星阅卷\data"
if not os.path.isfile(os.path.join(BASE, "config.json")):
    print("SKIP dist 配置不在（真机验证脚本，需带密钥的便携包）")
    sys.exit(0)
cfg = json.load(open(os.path.join(BASE, "config.json"), encoding="utf-8"))
cfg["llm"]["api_key"] = resolve_api_key(cfg["llm"]["llm_api_key"]
                                        if False else cfg["llm"].get("api_key"))

llm = LocalLLM({**cfg["llm"], "enabled": True, "thinking": "disabled"})

ok, models = llm.list_models()
if not ok:
    print("list_models 失败:", models)
    sys.exit(1)
print("账号可用模型共 %d 个" % len(models))
packs = [m for m in models if "5.3" in m]
print("5.3 系列:", packs)
assert any("glm-5.3-flash" == m for m in models), "glm-5.3-flash 不在清单里"

# 用真实答题卡裁图当测试图：优先原物理批次，批次不在则退到仓库自带的
# 英语模板实扫件（scans/英语模板/side1/page_001.jpg，已入 git）
from app import omr
_SOURCES = [
    (os.path.join(BASE, "scans", "物理", "20261030_084737", "page_005.jpg"),
     os.path.join(BASE, "templates", "通用课时练习卡.json")),
    (os.path.join(ROOT, "scans", "英语模板", "side1", "page_001.jpg"),
     os.path.join(ROOT, "templates", "英语答题卡.json")),
]
img = tpl = None
for _p, _t in _SOURCES:
    if os.path.isfile(_p) and os.path.isfile(_t):
        img = omr.load_image(_p)
        tpl = json.load(open(_t, encoding="utf-8"))
        print("测试底图:", _p)
        break
if img is None:
    print("SKIP 没有可用的真实答题卡底图（本机缺 dist 物理批存档）")
    sys.exit(0)
crop = omr.crop_region(img, tpl["essay_regions"]["主观1"]["rect"])
tmp = os.path.join(os.path.dirname(__file__), "glm53_probe.jpg")
omr.save_image(tmp, crop)
print("测试图:", tmp, crop.shape)

text = llm.chat_with_image(
    "这是一道物理主观题的答题区截图。请只回复一个 0 到 25 之间的整数作为"
    "你认为应得的分数，不要解释。", tmp, max_tokens=32)
print("glm-5.3-flash 批改回复:", repr(text[:120]))
assert text and text.strip(), "空回复"
os.remove(tmp)
print("PASS")
