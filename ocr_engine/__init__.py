# -*- coding: utf-8 -*-
"""流星阅卷·本地 OCR 引擎（独立功能包）

设计定位（2026-10-29 用户定版）：
- 可独立安装、独立使用：不装流星阅卷也能跑英文 OCR（见 README.md）；
- 阅卷侧接入：英语卡语法填空（主观1）逐格识别/作文（主观2/3）整段
  转文字，供大模型评分——识别在本地，评分才走网络。

后端两级：
1. RapidOCR（PP-OCRv4 检测+识别，onnxruntime CPU）——开箱即用，
   印刷体/半手写可用；手写单词精确匹配率低（2026-10-28 试点实测
   26%），只做基线与预标注；
2. 单词格小分类器（规划中）——用老师批改确认过的填空格样本训练
   （每张英语卡 10 格，2000 张≈2 万样本，喂一周即可），训练后
   engine.classify_cell 优先走分类器。样本在批改确认时自动落盘
   （log_sample），无需老师额外标注成本。
"""
from .engine import OcrEngine, normalize_word, close_match, match_answers, parse_numbered_answers

__all__ = ["OcrEngine", "normalize_word", "close_match",
           "match_answers", "parse_numbered_answers"]
