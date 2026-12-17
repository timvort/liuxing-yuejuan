# -*- coding: utf-8 -*-
"""本地 OCR 引擎统一接口（PP-OCRv6 单行识别主路 + RapidOCR 全管线兜底
+ 单词格分类器扩展位）。

依赖（独立安装见 requirements.txt）：
    rapidocr>=3        # PP-OCRv6 rec onnx（模型随包，单词格主路）
    rapidocr-onnxruntime onnxruntime opencv-python-headless numpy

用法：
    from ocr_engine import OcrEngine
    eng = OcrEngine()                     # 首次调用才加载模型（约 1s）
    eng.ocr(img)                          # 全图：[{text,box,conf}]
    eng.word(cell)                        # 单词格：整格一行文本（v6 主路）
    eng.grade_fill(cell, ["anxious"])     # 填空判分：精确匹配才给分
    eng.essay_text(img)                   # 作文整段转文字（送 LLM 评分用）

样本回流（越用越准的机制）：
    eng.set_dataset_dir(path) 后，每次 grade_fill 带 confirm=True 的调用
    会把（格图、识别文本、标答、是否判对）落盘成训练样本；攒够样本后跑
    train_cell_classifier.py 训练小分类器，models/ 下出现模型即自动启用。
"""
import json
import os
import re
import threading
import time

import cv2
import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))


def imread_cn(path):
    """Windows 中文路径读图（cv2.imread 不支持非 ASCII 路径）。"""
    try:
        data = np.fromfile(path, dtype=np.uint8)
        img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    except Exception:
        return None
    return img


def imwrite_cn(path, img):
    ok, buf = cv2.imencode(os.path.splitext(path)[1] or ".png", img)
    if ok:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "wb") as f:
            f.write(buf.tobytes())
    return ok


def normalize_word(txt):
    """填空答案归一：去标点/全半角空格、转小写、常见易混字符统一。
    判分口径与老师手工阅卷一致：字母序列完全相同才算对。"""
    if not txt:
        return ""
    t = str(txt)
    # 全角→半角字母（学生手写扫描常见）与常见替代符
    reps = {"ｏ": "o", "ａ": "a", "ｅ": "e", "ｓ": "s", "ｉ": "i",
            "ｌ": "l", "０": "0", "１": "1"}
    for k, v in reps.items():
        t = t.replace(k, v)
    t = re.sub(r"[^A-Za-z0-9'-]", "", t)
    t = t.lower().strip("'-")
    # 去题号前缀：格图常带印刷题号（56-65），归一后如 "58w"→"w"
    t = re.sub(r"^\d{1,2}(?=[a-z])", "", t)
    return re.sub(r"^\d{1,2}$", "", t)


def close_match(a, b):
    """二级容错（v1.30.5，vs 手涂分对照的结论）：归一后精确不中时，
    按「老师手工阅卷实际可接受」的近似形态给分。只放宽判分，不动识别：
    - 词尾恰多/少一个 s（connect↔connects，OCR 常把词尾 s 读重成
      "connectss"，三单漏读/多读老师一般不扣）——短词（<3）不放宽；
    - has/have been 互通（三单形式两可，"hasbee" 这类截断不在此列，
      单字母缺失一律不放宽——那会把真错放进来）。
    """
    if not a or not b or a == b:
        return a == b and bool(a)
    if len(b) >= 3 and a.endswith("s") and a[:-1] == b:
        return True
    if len(a) >= 3 and b.endswith("s") and b[:-1] == a:
        return True
    if a in ("hasbeen", "havebeen") and b in ("hasbeen", "havebeen"):
        return True
    return False


def match_answers(rec_norm, cands):
    """识别归一文 vs 可接受答案归一列表：精确命中任一，或与任一
    close_match 二级容错。"""
    if not rec_norm:
        return False
    if rec_norm in cands:
        return True
    return any(close_match(rec_norm, c) for c in cands)


def parse_numbered_answers(text, first_no, last_no):
    """整带识别文本 → {题号: 该题作答文本}（band_answers 的纯解析半边）。

    规则：按 first_no..last_no 顺序扫描印刷题号，每个号取「本号之后到
    下一个被识别出的题号之前」这段当它的作答——出格书写的词尾、粘连
    的题号（"significantly65"、"56placing"）都能切开。
    题号识别兜底：整号（如 58）没读出来时认单个尾数字 8（印刷数字偶发
    被读漏首位，"…reconized 8 which"）——两侧须非数字非字母，防吞学生
    词里的形近字符（b→8 等）。某个号连兜底都没有 → 该题为 ""（调用方
    进复核），不挪用别人的段。
    """
    text = str(text or "").lower()
    found = []                       # (no, seg_start, end)
    pos = 0
    for no in range(first_no, last_no + 1):
        m = re.compile(r"(?<![0-9])%d(?![0-9])" % no).search(text, pos)
        if not m and no >= 10:
            m = re.compile(r"(?<![0-9a-z])%d(?![0-9a-z])"
                           % (no % 10)).search(text, pos)
        if m:
            found.append((no, m.start(), m.end()))
            pos = m.end()
    out = {no: "" for no in range(first_no, last_no + 1)}
    for i, (no, _s, end) in enumerate(found):
        seg_end = found[i + 1][1] if i + 1 < len(found) else len(text)
        seg = text[end:seg_end]
        seg = re.sub(r"^[^a-z]+|[^a-z']+$", "", seg.lower())
        out[no] = seg.strip()
    return out


class OcrEngine:
    """线程安全（模型只读；样本落盘加锁）。所有方法吃 BGR ndarray 或路径。"""

    def __init__(self, models_dir=None, dataset_dir=None):
        self.models_dir = models_dir or os.path.join(_HERE, "models")
        self.dataset_dir = dataset_dir
        self._eng = None
        self._rec_v6 = None         # rapidocr3 PP-OCRv6 rec-only（单词格主路）
        self._rec_v6_tried = False
        self._clf = None            # 单词格分类器（训练后存在才加载）
        self._lock = threading.Lock()

    # ---------- 基础 ----------
    def _rapid(self):
        if self._eng is None:
            from rapidocr_onnxruntime import RapidOCR
            self._eng = RapidOCR()
        return self._eng

    def _v6_rec(self):
        """PP-OCRv6 rec-only（rapidocr 3.x 官方 onnx，模型随包、零转换）。

        2026-11-01 基准（180 手写填空格，vs RapidOCR v4 全管线）：
        精确匹配 35.2% → 58.1%，非空 86.7% → 98.9%，0.05s/格。跑不动
        或没装 rapidocr 3.x 时返回 None，word() 退回 v4 全管线。"""
        if not self._rec_v6_tried:
            self._rec_v6_tried = True
            try:
                from rapidocr import OCRVersion, RapidOCR
                rec = RapidOCR(
                    params={"Rec.ocr_version": OCRVersion.PPOCRV6})
                # 模型在首次预测才真正加载（构造惰性）——白图预热一次，
                # onnxruntime 缺失等问题在这里暴露，别留到判分时才炸
                warm = np.full((48, 320, 3), 255, np.uint8)
                rec(warm, use_det=False, use_cls=False, use_rec=True)
                self._rec_v6 = rec
            except Exception:
                self._rec_v6 = None
        return self._rec_v6

    @staticmethod
    def _prep_cell(img, upscale=3, adaptive=True):
        """填空格预处理（2026-10-28 试点口径）：遮印刷题号区、
        去印刷下划线（长横线形态学）、放大喂识别。返回 BGR 图。

        ⚠ 遮题号区用 features 里的**唯一来源**（训练/推理同口径）：
          - adaptive=True（默认）→ features.qnum_mask_cut()：
            **按内容定宽**，只遮印刷题号、绝不削学生手写。
            实测（A 卷 66 格人工真值）：字符级 81.7% / 词级完全 40.9% /
            带数字率 13.6% / 判分 92.4%，且**削到手写 0 格**。
          - adaptive=False → features.MASK_QNUM_RATIO 固定比例（0.12，
            = v1.30.15 行为），留作对照与回退开关。
          固定 18% 曾被否决：会削掉手写首字母
          （output/pilot_fill/cells/page_017/62.png → 'techniques' 变
          'echniques'），A 卷字符级 80.2% → 78.6%，是净损失。
          详见 docs/方案_本地OCR准确率与训练可行性.md。
        """
        from ocr_engine.features import MASK_QNUM_RATIO, qnum_mask_cut
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) \
            if img.ndim == 3 else img
        gray = gray.copy()
        th, tw = gray.shape
        if adaptive:
            cut = qnum_mask_cut(gray)
        else:
            cut = int(tw * MASK_QNUM_RATIO)
        if cut:
            gray[:, :cut] = 255
        binv = (gray < 200).astype(np.uint8) * 255
        hk = cv2.getStructuringElement(cv2.MORPH_RECT, (tw // 6, 1))
        hline = cv2.morphologyEx(binv, cv2.MORPH_OPEN, hk)
        gray[hline > 0] = 255
        big = cv2.resize(gray, None, fx=upscale, fy=upscale,
                         interpolation=cv2.INTER_CUBIC)
        return cv2.cvtColor(big, cv2.COLOR_GRAY2BGR)

    @staticmethod
    def _to_img(src):
        if isinstance(src, str):
            return imread_cn(src)
        if isinstance(src, np.ndarray):
            return src
        raise TypeError("OCR 输入须为 BGR ndarray 或图片路径")

    def ocr(self, src, min_conf=0.0):
        """全图 OCR：返回 [{text, box[[x,y]×4], conf}]，按置信度过滤。"""
        img = self._to_img(src)
        if img is None:
            return []
        res, _ = self._rapid()(img)
        out = []
        for box, txt, conf in (res or []):
            if conf is not None and conf < min_conf:
                continue
            out.append({"text": txt, "box": np.array(box).tolist(),
                        "conf": round(float(conf or 0), 3)})
        return out

    # ---------- 单词格（填空题） ----------
    def word(self, cell, upscale=3):
        """单词格 → 一行文本。

        主路：PP-OCRv6 rec-only（单行识别，跳过检测——填空格本就是单行
        裁切，2026-11-01 基准精确匹配 58.1% vs v4 全管线 35.2%）；
        预处理：遮印刷题号区 + 去印刷下划线 + 放大（300dpi 手写笔画
        细节喂识别器）。rapidocr 3.x 不可用或识别为空时退回 v4 全管线
        （同一张预处理图）。"""
        img = self._to_img(cell)
        if img is None:
            return ""
        big = self._prep_cell(img, upscale=upscale)
        rec = self._v6_rec()
        if rec is not None:
            try:
                r = rec(big, use_det=False, use_cls=False, use_rec=True)
                txt = "".join(r.txts) if getattr(r, "txts", None) else ""
                if txt.strip():
                    return re.sub(r"\s+", " ", str(txt)).strip()
            except Exception:
                pass                    # v6 路径任何异常都退回 v4
        try:
            res, _ = self._rapid()(big)
            if not res:
                # 放大失败兜底：原图再试一次（极小格偶发）
                res, _ = self._rapid()(img)
        except Exception:
            return ""                   # v4 后端也没装：给空串不抛
        if not res:
            return ""
        items = sorted(res, key=lambda r: min(p[0] for p in r[0]))
        return re.sub(r"\s+", " ", "".join(
            str(t) for _, t, _ in items)).strip()

    @staticmethod
    def is_blank_cell(cell):
        """该格是否空白（学生没作答）。

        ⚠ 2026-11-11：**墨迹量判据已降级为兜底**，主判据改成
        「开放识别结果里没有字母」。

        为什么改（拿人工标注真值实测得出）：
        - 空白格的墨迹不是 0，而是 79~931 px（残留的印刷下划线 + 纸纹），
          原 MIN_INK=60 根本判不住 → 空白格全被当「有墨」，
          进了训练集、判分时给出「学生答了 X」这种根本不存在的作答。
        - 墨迹量分布是**连续单峰**（P5=519 → P99=7510），
          找不到能同时低漏判、低误杀的分界（实测误杀 1~22%）。
        - 空白格的开放识别输出是 '' / '_' / ';' / '59' / '50' / '二'
          ——**全是数字或符号，没有字母**。用这个判据实测 15/16 正确、
          **误杀 0**。

        空白必须能被认出来——否则会给学生记一个他根本没写的词。
        """
        img = OcrEngine._to_img(cell)
        if img is None:
            return True
        from ocr_engine.features import prep_cell, MIN_INK_STRICT
        gray = prep_cell(img)
        if gray is None:
            return True
        # 极端空白（连一点墨都没有）→ 直接判空白，不浪费一次 OCR
        if int((gray < 200).sum()) < MIN_INK_STRICT:
            return True
        # 其余情况交给调用方：识别一次，看结果里有没有字母
        # （见 judge_fill —— 墨迹量判不住真空白，2026-11-11 实测）
        return False

    @staticmethod
    def has_answer_text(rec_text):
        """识别结果里有没有「像作答」的字母。

        空白格判据（2026-11-11 实测）：空白格的开放识别输出是
        '' / '_' / ';' / '59' / '50' / '二' —— 全是数字或符号，
        **没有一个字母**。用这个判空白比墨迹量可靠：
            墨迹量阈值 → 空白误判 0~30%、有墨误杀 1~22%（不可用）
            无字母判据 → 15/16 正确、误杀 0（可用）
        """
        from ocr_engine.fuzzy_match import has_letters
        return has_letters(rec_text)

    def judge_fill(self, cell, accept, paper_candidates=None, threshold=2,
                   on_low_conf="review"):
        """填空格判分（**模糊匹配口径**）——换卷子立刻能用，不需训练。

        适用于「每次练习的答案都不一样」的场景（2026-11-11 用户实况）：
        分类器要靠见过这个词才能认出来，而每次都是新词组；
        模糊匹配只靠编辑距离，**不需要模型见过这个词**。

        accept:          该题的接受答案列表（标准答案，可多个变体）
        paper_candidates:整卷候选词表（推荐给！只用单题候选是循环论证，
                        实测会得到假的 100%）
        threshold:       拒识阈值——超过就按 on_low_conf 处置
        on_low_conf:     "review" 留白等老师复核（保守）；
                        "wrong"  直接判错并打 low_confidence 标记
                        （用户裁定「本身对学生书写就有要求，写的不行判错
                        没问题」→ 解除「宁可留白不要判错」的前提）

        返回 dict：{status, text, matched, distance, low_confidence}
          status: blank(未作答) / correct(对) / wrong(错) / review(不敢判)
        """
        from ocr_engine.fuzzy_match import judge
        rec = self.word(cell)
        return judge(rec, accept, paper_candidates=paper_candidates,
                     threshold=threshold, on_low_conf=on_low_conf)

    def classify_cell(self, cell, candidates=None):
        """单词格小分类器（训练后自动启用）：词典受限识别，比通用 OCR 稳。
        models/cell_clf.json 存在时优先走分类器，否则退回 word()。

        candidates（可选）：**本卷该题的候选词列表**。
        给了就只在候选里选——这才是「词典受限」的正解：
        同一张卡版式会被不同卷子复用（2026-11-10 实测：20261029 批
        56-65 十题、20261103 批 56-61 六题，词典完全不同），全局单模型
        必然跨卷污染——拿 A 卷的词典去认 B 卷的格子，每格都会被判成
        A 卷的某个词。限定候选后这个问题消失。
        不给 candidates 时退化为「在模型词典全体里选」——只适合
        单一词典的场景。

        v1.30.13 实现：HOG 特征 + 词典受限最近质心。相似度过低时
        返回 None，交给 word() 兜底——宁可用通用 OCR 的结果，也别给个错的。
        """
        meta = self._load_clf()
        if meta is None:
            return None
        img = self._to_img(cell)
        if img is None:
            return None
        try:
            from ocr_engine.features import feature
            feat = feature(img)
            if feat is None:
                return None
            centroids = meta.get("centroids") or {}
            labels = meta.get("labels") or []
            groups = meta.get("groups") or {}
            if candidates:
                # 限定候选：候选词归一后与模型标签匹配（模型标签是
                # 归一化后的词，候选也要归一才能对上）
                wanted = []
                for c in candidates:
                    cn = normalize_word(c)
                    if not cn:
                        continue
                    for lab in labels:
                        if normalize_word(lab) == cn and lab not in wanted:
                            wanted.append(lab)
                if not wanted:
                    return None      # 候选词模型没见过 → 交给 word()
                pool = wanted
                # v1.30.13：优先用「候选所属的词典组」的质心——
                # 组内质心是用该卷子的样本训的，比全局质心准得多；
                # 找不到对应组时才退回全局。
                cents = None
                for g in groups.values():
                    if set(pool) <= set(g.get("label_set") or []):
                        cents = g.get("centroids")
                        break
                if not cents:
                    cents = centroids
            else:
                pool = list(labels)
                cents = centroids
            if not cents:
                return None
            best, best_s = None, -2.0
            for lab in pool:
                cen = cents.get(lab)
                if cen is None:
                    continue
                s = float(np.dot(feat, np.asarray(cen, np.float32)))
                if s > best_s:
                    best, best_s = lab, s
            if best is None:
                return None
            thr = float(meta.get("min_similarity", 0.0))
            if best_s < thr:
                return None
            return best
        except Exception:
            return None

    def _load_clf(self):
        """加载 models/cell_clf.json（只加载一次，模型只读）。"""
        if self._clf is not None:
            return self._clf
        if self._clf is False:
            return None
        clf_meta = os.path.join(self.models_dir, "cell_clf.json")
        if not os.path.exists(clf_meta):
            self._clf = False
            return None
        try:
            with open(clf_meta, encoding="utf-8") as f:
                meta = json.load(f)
            if not meta.get("centroids"):
                self._clf = False
                return None
            self._clf = meta
            return meta
        except Exception:
            self._clf = False
            return None

    def grade_fill(self, cell, answers, confirm=False, tag="", use_clf=True):
        """填空格判分（精确匹配口径，与手工阅卷一致）。

        answers: 该格可接受答案列表（通常 1 个，同义多答案可多个）。
        返回 (ok: bool, recognized: str)。
        confirm=True：老师已确认这格的判分（批改界面里人工核过），
        样本落盘供分类器训练——这是「越用越准」的数据来源。

        use_clf=False：**只用开放识别**（绕过分类器）。
        采集训练样本时必须用它——分类器是「按某套卷子的词典」训出来的，
        拿它去认另一套卷子的格子，会把每格都判成旧词典里的词，
        采出来的样本标签全是错的（2026-11-10 实测踩过：两套卷子混采，
        后两批 2292 条样本标签全错，判对率 0%）。"""
        rec = self.classify_cell(cell, candidates=answers) if use_clf else None
        if rec is None:
            rec = self.word(cell)
        norm = normalize_word(rec)
        cands = [normalize_word(a) for a in answers if normalize_word(a)]
        ok = match_answers(norm, cands)
        if confirm:
            self._log_sample(cell, rec, cands, ok, tag)
        return ok, rec

    # ---------- 整带识别（按印刷题号切分） ----------
    def band_cells(self, band, rows):
        """语法填空横带 → [(题号, 格子小图), ...]。

        band: 主观区横带截图（BGR/gray）
        rows: 模板 essay_regions[区域]["fill_geometry"]["rows"]
              —— [[{q,fx0,fx1,fy0,fy1}, ...], ...]，fx/fy 是**占横带
              宽/高的比例**（不是整页坐标）。

        比例坐标是刻意的：横带先由 reg["rect"] 从整页裁出，再按比例切格，
        几何随模板走（不同卷子格子位置不同），不随扫描分辨率变。
        """
        img = self._to_img(band)
        if img is None or not rows:
            return []
        H, W = img.shape[:2]
        out = []
        for row in rows:
            for d in (row or []):
                try:
                    q = int(d["q"])
                    x1, x2 = int(float(d["fx0"]) * W), int(float(d["fx1"]) * W)
                    y1, y2 = int(float(d["fy0"]) * H), int(float(d["fy1"]) * H)
                except (KeyError, TypeError, ValueError):
                    continue
                if x2 <= x1 or y2 <= y1:
                    continue
                cell = img[y1:y2, x1:x2]
                if cell.size == 0:
                    continue
                out.append((q, cell.copy()))
        return out

    def grade_band(self, band, rows, answers_by_q, paper_candidates=None,
                   threshold=2, on_low_conf="wrong"):
        """语法填空横带 → {题号: 判分明细}。

        answers_by_q: {题号: [该题接受答案,...]}（标准答案）
        paper_candidates: 整卷候选词表（**给了才能判**——只用单题候选
                        是循环论证，实测会得到假的 100%）
        threshold / on_low_conf: 透传给 fuzzy_match.judge（判分口径唯一）

        返回 {题号: {status, text, matched, distance, low_confidence,
                      recognized}}，status 取 blank/correct/wrong/review。
        """
        from ocr_engine.fuzzy_match import judge
        out = {}
        for q, cell in self.band_cells(band, rows):
            accept = answers_by_q.get(q) or []
            rec = self.word(cell)
            j = judge(rec, accept, paper_candidates=paper_candidates,
                      threshold=threshold, on_low_conf=on_low_conf)
            j["recognized"] = rec
            out[q] = j
        return out

    def grade_band_hybrid(self, band, rows, answers_by_q, paper_candidates=None,
                          threshold=2, on_low_conf="wrong"):
        """整行优先 + 逐格兜底的填空判分（v2.0.0 周期内小改动）。

        为什么要混合：一行 5 个词一起识别，长答案不会被格子边界切断
        （实测第 63 题「To strengthen」逐格 0/55、整行 26/55）；但检测器
        偶尔把邻格残字并进来（`hen inviting`），这时逐格反而更准。

        选择规则（**不拿本题标答挑结果**，避免循环论证）：
          1. 整行结果精确命中「整卷候选词表」（距离 0）→ 直接用，不跑逐格；
          2. 否则对该格跑一遍 word()，两边都只跟**整卷候选词表**比编辑距离
             （候选来自老师录的全卷标答，不是这一题的答案），取更近的那个；
          3. 距离平手用整行（整行有上下文，长词更完整）。

        2026-11-17 实批 55 张 × 10 格：逐格 62.7% → 整行 68.5% →
        混合 74.0%；逐格识别调用数从 550 降到 298（整行精确即跳过）。

        返回沿用 grade_band 的明细 dict，另加 `source`（"row"/"cell"）
        供人工复核看这一格用了哪条识别路径。判分仍只走 fuzzy_match.judge。
        """
        from ocr_engine.fuzzy_match import clean, judge, levenshtein

        spans = {}
        for row in (rows or []):
            for d in (row or []):
                try:
                    spans[int(d["q"])] = (float(d["fx0"]), float(d["fx1"]))
                except (KeyError, TypeError, ValueError):
                    continue
        qs = sorted(set(int(q) for q in (answers_by_q or {})) | set(spans))
        band_ans = (self.band_answers(band, qs[0], qs[-1], spans=spans)
                    if qs and spans else {})
        cells = dict(self.band_cells(band, rows))
        pool = [clean(c) for c in (paper_candidates or []) if clean(c)]

        def _distance(txt):
            r = clean(txt)
            if not r or not pool:
                return 99
            return min(levenshtein(r, p) for p in pool)

        out = {}
        for q, accept in (answers_by_q or {}).items():
            q = int(q)
            rec = str(band_ans.get(q) or "")
            source = "row"
            d_band = _distance(rec)
            if d_band != 0:                  # 整行已精确命中就不必再跑逐格
                rec_cell = self.word(cells[q]) if q in cells else ""
                if _distance(rec_cell) < d_band:
                    rec, source = rec_cell, "cell"
            j = judge(rec, accept, paper_candidates=paper_candidates,
                      threshold=threshold, on_low_conf=on_low_conf)
            j["recognized"] = rec
            j["source"] = source
            out[q] = j
        return out

    def band_answers(self, img, first_no=56, last_no=65, spans=None):
        """整条主观横带 → {题号: 识别文本}（2026-11-01 用户方案）。

        不按格切图——格框窄，长答案（was recognized / significant…）
        写出格就被切掉词尾，怎么识别都读不全。整带「检测→逐框识别」，
        再把各框按阅读序拼回。题号与作答的切分：
        - spans 给了（模板几何：每题空格的 x 跨度，占带宽比例；多行共
          用同一组列跨度，题号键按行优先排序）→ 按列界做几何切分：检
          测框横跨几列就在列界切开子图重识别，各归各题。印刷题号与手
          写粘连（"recognized8"）时文本法会串段（实踩），几何法免疫。
        - 不给 → 回退题号文本扫描（parse_numbered_answers）。

        img: 整条横带图（BGR ndarray 或路径）。
        返回 {题号: 小写文本}；某题没识别出来时值为 ""（调用方进复核）。
        """
        img = self._to_img(img)
        if img is None:
            return {no: "" for no in range(first_no, last_no + 1)}
        boxes = []                      # (cy, x0, x1, text)  像素坐标
        H, W = img.shape[:2]
        rec = self._v6_rec()
        if rec is not None:
            try:
                # 两段式：直接调全管线返回的 TextRecOutput 不带框坐标
                #（行序还原必需几何），先 det 拿框再逐框 rec
                det = rec(img, use_det=True, use_cls=False, use_rec=False)
                polys = None if det is None else det.boxes
                if polys is not None:
                    for bx in polys:
                        arr = np.asarray(bx, dtype=float)
                        px0, py0 = int(arr[:, 0].min()), int(arr[:, 1].min())
                        px1, py1 = int(arr[:, 0].max()), int(arr[:, 1].max())
                        crop = img[max(0, py0 - 4):py1 + 4,
                                   max(0, px0 - 4):px1 + 4]
                        r = rec(crop, use_det=False, use_cls=False,
                                use_rec=True)
                        t = "".join(r.txts)                             if getattr(r, "txts", None) else ""
                        if t:
                            boxes.append((float(arr[:, 1].mean()),
                                          px0, px1, str(t), py0, py1))
            except Exception:
                boxes = []
        if not boxes:
            try:
                res, _ = self._rapid()(img)     # v4 兜底（带框）
                for bx, t, _c in (res or []):
                    ys = [p[1] for p in bx]
                    xs = [p[0] for p in bx]
                    boxes.append((sum(ys) / len(ys), min(xs), max(xs),
                                  str(t), int(min(ys)), int(max(ys))))
            except Exception:
                pass
        if not boxes:
            return {no: "" for no in range(first_no, last_no + 1)}

        if spans:
            # ---- 几何切分：列跨度→列界；框跨几列就切开子图重识别 ----
            qs = sorted(spans)
            cols = sorted({(round(spans[q][0], 4), round(spans[q][1], 4))
                           for q in qs})
            row_size = len(cols)            # 每行题数 = 列数
            n_rows = len(qs) // row_size    # 行数
            # 列界（像素）：相邻列空格跨度的中点
            bounds = [0] + [int((cols[i][1] + cols[i + 1][0]) / 2 * W)
                            for i in range(len(cols) - 1)] + [W]
            # 行号：cy 排序后按最大的 n_rows-1 个间隙切开（上→下=行序）
            order = sorted(range(len(boxes)), key=lambda i: boxes[i][0])
            gaps = sorted(range(len(order) - 1),
                          key=lambda i: boxes[order[i + 1]][0]
                          - boxes[order[i]][0], reverse=True)[:n_rows - 1]
            cut_at = sorted(gaps)          # 排序序列里的切点位置
            per_q = {q: [] for q in qs}                 # q -> [(x0, text)]
            ri, members = 0, []
            for k, bi in enumerate(order):
                if cut_at and ri < len(cut_at) and k > cut_at[ri]:
                    ri += 1
                members.append((min(ri, n_rows - 1), bi))
            for ri, bi in members:
                cy, px0, px1, t, py0, py1 = boxes[bi]
                # 框覆盖的列区间
                cols_hit = [ci for ci in range(len(cols))
                            if px1 > bounds[ci] and px0 < bounds[ci + 1]]
                if not cols_hit:
                    continue
                if len(cols_hit) == 1:
                    q = qs[ri * row_size + cols_hit[0]]
                    per_q[q].append((px0, t))
                    continue
                # 跨列框——先试框内文本按题号切（框内文本连续，粘连号
                # "significantly65"、读漏首位 "…zed 8 which" 都可解析；
                # 几何切点会腰斩骑线词 "significa|ntly"，只作回退）
                exp = [qs[ri * row_size + ci] for ci in cols_hit]
                seg = parse_numbered_answers(t, exp[0], exp[-1])
                if all(seg.get(q) for q in exp[1:]) and not seg.get(exp[0]):
                    # 首题的印刷号没读出来：它的作答=文本头到下一题号
                    m = re.search(r"(?<![0-9])%d(?![0-9])" % exp[1],
                                  t.lower())
                    seg[exp[0]] = t[:m.start()] if m else t
                if all(seg.get(q) for q in exp):
                    for q in exp:
                        per_q[q].append((px0, seg[q]))
                    continue
                # 回退：按列界切子图重识别（子图用框的 y——整带高度会把
                # 字压扁成垃圾；按交叠区切，不是整列 territory）
                for ci in cols_hit:
                    lo, hi = bounds[ci], bounds[ci + 1]
                    ov0, ov1 = max(px0, lo), min(px1, hi)
                    if ov1 - ov0 < 0.03 * W:
                        continue          # 擦边碎片：det 重叠噪声不重识别
                    sub = img[max(0, py0 - 6):py1 + 6,
                              max(0, int(ov0) - 6):int(ov1) + 6]
                    try:
                        r2 = rec(sub, use_det=False, use_cls=False,
                                 use_rec=True)
                        st = "".join(r2.txts) \
                            if getattr(r2, "txts", None) else ""
                    except Exception:
                        st = t            # 重识别失败退整框文本
                    if st:
                        per_q[qs[ri * row_size + ci]].append((ov0, st))
            out = {}
            for q in qs:
                txt = " ".join(t for _x, t in sorted(per_q[q])).strip()
                # 剥印刷题号胶：填空作答是单词，数字一律非作答（首尾胶
                # 之外，中段粘连的 "n58 which" 也剥）
                txt = re.sub(r"\d+", "", txt)
                txt = re.sub(r"\s+", " ", txt).strip()
                out[q] = txt
            return out

        # ---- 无几何：行聚类 + x 拼接 + 题号文本扫描 ----
        items = [(cy, lx, t) for cy, lx, _px1, t, _y0, _y1 in boxes]
        items.sort(key=lambda d: d[0])
        rows, cur = [], [items[0]]
        for it in items[1:]:
            if it[0] - cur[-1][0] <= 40:
                cur.append(it)
            else:
                rows.append(cur)
                cur = [it]
        rows.append(cur)
        parts = []
        for row in rows:
            parts.extend(t for _y, _x, t in sorted(row, key=lambda d: d[1]))
        text = " ".join(parts).lower()
        return parse_numbered_answers(text, first_no, last_no)

    # ---------- 作文 ----------
    def essay_text(self, img, upscale=2):
        """作文区域 → 整段文字（供大模型评分）。手写整段识别以「可评分」
        为目标而非逐字全对：按行框排序拼行，保留段落换行。"""
        img = self._to_img(img)
        if img is None:
            return ""
        big = cv2.resize(img, None, fx=upscale, fy=upscale,
                         interpolation=cv2.INTER_CUBIC)
        res, _ = self._rapid()(big)
        if not res:
            return ""
        items = []
        for box, txt, conf in res:
            ys = [p[1] for p in box]
            items.append({"y": sum(ys) / len(ys), "x": min(p[0] for p in box),
                          "t": str(txt)})
        items.sort(key=lambda d: (d["y"], d["x"]))
        # 行聚类：y 差 < 行高一半归同一行
        lines, cur, last_y = [], [], None
        for it in items:
            if last_y is None or abs(it["y"] - last_y) <= 18 * upscale:
                cur.append(it)
            else:
                lines.append(cur)
                cur = [it]
            last_y = it["y"]
        if cur:
            lines.append(cur)
        return "\n".join(
            " ".join(t["t"] for t in sorted(line, key=lambda d: d["x"]))
            for line in lines)

    # ---------- 样本回流 ----------
    def set_dataset_dir(self, path):
        self.dataset_dir = path

    def _log_sample(self, cell, recognized, answers, ok, tag):
        if not self.dataset_dir:
            return
        try:
            with self._lock:
                mf = os.path.join(self.dataset_dir, "manifest.tsv")
                os.makedirs(os.path.join(self.dataset_dir, "imgs"), exist_ok=True)
                name = "%s_%d.png" % (tag or "cell", int(time.time() * 1000))
                imwrite_cn(os.path.join(self.dataset_dir, "imgs", name), cell)
                with open(mf, "a", encoding="utf-8") as f:
                    f.write("\t".join([
                        "imgs/%s" % name, recognized,
                        "|".join(answers), "1" if ok else "0",
                        time.strftime("%Y-%m-%d %H:%M:%S")]) + "\n")
        except Exception:
            pass    # 样本落盘失败不影响判分

    # ---------- 自检 ----------
    def selfcheck(self):
        """安装自检：合成一张印刷英文图，OCR 应能读回。"""
        img = np.full((120, 900, 3), 255, np.uint8)
        cv2.putText(img, "English OCR Ready 123", (20, 80),
                    cv2.FONT_HERSHEY_SIMPLEX, 2.2, (0, 0, 0), 5)
        got = " ".join(r["text"] for r in self.ocr(img))
        low = got.lower()
        ok = ("english" in low and "ocr" in low) or ("ready" in low)
        return {"ok": bool(ok), "text": got}
