# -*- coding: utf-8 -*-
"""流星阅卷 ↔ 本地 OCR 引擎（ocr_engine/）桥接。

主程序不硬依赖 OCR 包：引擎缺失/依赖未装时 get_engine() 返回 None，
调用方静默退回原有路径（智能阅走 LLM 截图、涂卡走分数条），装了
才启用本地识别。独立安装见 ocr_engine/README.md。

用法（GUI/批改侧）：
    from app.local_ocr import get_engine, parse_fill_answers
    eng = get_engine()                      # None=未安装
    if eng:
        ok, rec = eng.grade_fill(cell_img, answers)
"""
import os
import re

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_OCR_DIR = os.path.join(_ROOT, "ocr_engine")

_engine = None
_tried = False


def _find_ocr_dir():
    """定位 ocr_engine 目录（源码运行 / 打包版两种布局）。

    打包版布局：<dist>/data/ocr_engine/（由 build_exe.py 同步）
    源码布局：<项目根>/ocr_engine/
    打包版 exe 在 <dist>/流星阅卷.exe 时，_ROOT 是 PyInstaller 临时解包
    目录，源码布局找不到——所以多试几个候选路径。
    """
    cands = [_OCR_DIR]
    try:
        import sys
        if getattr(sys, "frozen", False):
            base = os.path.dirname(sys.executable)
            cands.insert(0, os.path.join(base, "data", "ocr_engine"))
            cands.append(os.path.join(base, "ocr_engine"))
        else:
            cands.append(os.path.join(_ROOT, "data", "ocr_engine"))
    except Exception:
        pass
    for c in cands:
        if os.path.isdir(c):
            return c
    return _OCR_DIR


def ocr_available():
    return get_engine() is not None


def get_engine(dataset_dir=None):
    """懒加载单例。ocr_engine 依赖装在主程序 venv（pip install -r
    ocr_engine/requirements.txt）或系统 Python 时可用；失败只试一次。"""
    global _engine, _tried
    if _tried:
        return _engine
    _tried = True
    ocr_dir = _find_ocr_dir()
    try:
        import sys
        if _ROOT not in sys.path:
            sys.path.insert(0, _ROOT)
        # 打包版：ocr_engine 在 <dist>/data/ocr_engine/，不在 PyInstaller
        # 解包目录里。把它的**父目录**放进 sys.path，import ocr_engine
        # 才能命中（包名是 ocr_engine，父目录才是 import 根）。
        parent = os.path.dirname(ocr_dir)
        if os.path.isdir(ocr_dir) and parent not in sys.path:
            sys.path.insert(0, parent)
        from ocr_engine import OcrEngine
        # 模型目录随包走（models/cell_clf.json）
        models_dir = os.path.join(ocr_dir, "models")
        _engine = OcrEngine(models_dir=models_dir,
                            dataset_dir=dataset_dir
                            or os.path.join(ocr_dir, "dataset"))
    except Exception:
        _engine = None
    return _engine


def parse_fill_answers(text, n=10):
    """主观1 参考答案文本 → 10 个词的列表。推荐一行一词；兼容「1. 词」
    序号前缀与逗号/顿号/分号连写（序号前缀在任意位置都当分隔点）。
    不足 n 位补空串（该空不判分），超出截断。"""
    t = str(text or "").strip()
    if not t:
        return [""] * n
    t = re.sub(r"(?<![A-Za-z0-9-])\d{1,2}\s*[.、)）:：]\s*", "\n", t)
    words = []
    for ln in t.splitlines():
        for part in re.split(r"[,，;；、]", ln):
            part = part.strip().strip("-")
            if not part:
                continue
            if re.fullmatch(r"\d{1,2}", part):
                continue          # 残留题号（如「3, gone」拆出的 3）
            words.append(part)
    return (words + [""] * n)[:n]
