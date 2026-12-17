# -*- coding: utf-8 -*-
"""验证 config 的旧中文目录 -> 新英文目录自动迁移（模拟 frozen 环境）。"""
import os
import sys
import tempfile
import shutil

# v1.30.12：本脚本从项目根目录挪到 output/（根目录只留代码与当前面向用户的
# 文档），跑的时候 cwd 不一定是项目根，得自己把根目录加进 sys.path
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

tmp = tempfile.mkdtemp(prefix="migtest_")
old = os.path.join(tmp, "本地阅卷")
os.makedirs(os.path.join(old, "templates"))
os.makedirs(os.path.join(old, "scans"))
os.makedirs(os.path.join(old, "output"))
with open(os.path.join(old, "config.json"), "w", encoding="utf-8") as f:
    f.write('{"scan":{"device_keyword":"DR-G2090"}}')
with open(os.path.join(old, "templates", "my_tpl.json"), "w", encoding="utf-8") as f:
    f.write("{}")
with open(os.path.join(old, "scans", "a.png"), "wb") as f:
    f.write(b"x")
with open(os.path.join(old, "output", "b.xlsx"), "wb") as f:
    f.write(b"x")

os.environ["LOCALAPPDATA"] = tmp
sys.frozen = True
sys.executable = os.path.join(tmp, "fake", "本地阅卷.exe")

for m in list(sys.modules):
    if m == "app" or m.startswith("app."):
        del sys.modules[m]

from app import config

# 真实程序里 gui 启动第一行就是 load_config()，这里同样先触发迁移再检查
config.load_config()

root = config.PROJECT_ROOT
print("DATA_ROOT:", config.DATA_ROOT)
print("config.json 迁入:", os.path.exists(os.path.join(root, "config.json")))
print("模板迁入:", os.path.exists(os.path.join(root, "templates", "my_tpl.json")))
print("扫描件迁入:", os.path.exists(os.path.join(root, "scans", "a.png")))
print("输出迁入:", os.path.exists(os.path.join(root, "output", "b.xlsx")))
print("锚定扫描目录:", config.load_config()["paths"]["scans_dir"])
shutil.rmtree(tmp, ignore_errors=True)
