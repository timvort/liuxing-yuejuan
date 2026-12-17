# 英语填空本地 OCR —— 主程序接线（v1.30.15 已实施）

> 状态：**已接线并验证通过**（2026-11-11）。
>
> 起因变了：原计划是「等分类器攒够 5000 条样本再接线」，
> 但用户实况「**每次练习填空题答案都不一样，我一次最多喂几百份**」
> 否掉了分类器路线 → 改走「开放识别 + 候选词典 + 模糊匹配」，
> **零训练、换卷即时可用**，于是直接接线。
>
> 再加一条用户裁定：「**本身对学生书写就有要求，写的不行判错没问题**」
> → 取消「低置信留白等复核」，低置信也判错，但打标记供抽查。
>
> 本文保留原施工图的**缺口分析**（仍然成立），
> 并把「实施步骤」改成「实施记录」——写清实际怎么做的、验证在哪。

---

## 0. 前置条件（已作废，但结论留档）

| 条件 | 原判定方法 | 原状（2026-11-11 上午） | 现状（v1.30.15） |
|---|---|---|---|
| 样本 ≥ 5000 条 | `train_cell_classifier.load_dataset()` 返回的第二值 | 2627 条，未达标 | **不适用**（不再需要训练） |
| 模型已用满样本重训 | `models/cell_clf.json` 的 `n_samples` | 2627（过渡模型） | 同上 |
| 组内交叉验证达标 | `output/verify_ocr_clf.py`【A】栏 ≥ 60% | 82.0% ✅ | 同上 |
| 目标卷每词 ≥ 20 条 | 按批次看最少的那个词 | 达标 ✅ | 同上 |

> ⚠ **总数达标 ≠ 换卷子能准**（结论仍成立，留档）：
> `output/exp_why_not_total.py` 实测 —— 目标卷的词模型里一个都没有 → 准确率 **0.0%**；
> 总样本 18 → 428 → 4118，目标卷准确率**纹丝不动**（67.5%）。
> 分类器靠**见过这个词**才能认出来，每次练习都是新词组 → 这条路在真实场景下走不通。
>
> **这就是「不训练也能接线」的原因**：模糊匹配只靠编辑距离，
> 不需要模型见过这个词。

---

## 1. 接线点在哪（已核实，仍然成立）

主程序批改主观题的**唯一**入口是 `app/omr.py::recognize_card_pair()`，
`mode` 四选一（v1.30.15 起）：

| mode | 行为 | 与本项目关系 |
|---|---|---|
| `none` | 不批主观分 | — |
| `omr` | 读**印刷分数条**（涂卡型主观分） | 与本地 OCR 无关 |
| `llm` | 按 `essay_regions` 截图 → 送大模型批改 | 作文走这条 |
| **`fill_ocr`** | **按 `fill_geometry` 切格 → 本地 OCR → 模糊匹配判分** | **语法填空走这条（v1.30.15 新增）** |

英语答题卡模板 `templates/英语答题卡.json` 的 `essay_regions`：

```
主观1  rect=[0.062, 0.45, 0.94, 0.522]  max=15
        problem='语法填空（56-65， 每题1.5分）'  page=front
```

**这正是语法填空横带**——`output/pilot_fill/cell_geom.json` 的 `band_rect`
与模板 `rect` **完全一致**（已用 `output/migrate_fill_geometry.py --check` 校验）。
所以「主观1 = 语法填空横带」是既有事实，不需要新增模板概念。

---

## 2. 原先核实的 4 个缺口 → 现在的解法

| # | 缺口 | 原状 | 现在的解法（v1.30.15） |
|---|---|---|---|
| 1 | **每格的候选词典** | 模板 `answer` 为空 | 老师填 `essay_regions["主观1"]["answer"]`（一行一词），`parse_fill_answers()` 拆；**整卷所有题的答案汇总成候选词表** `paper_candidates`（只用单题候选是循环论证） |
| 2 | **每格的几何** | 几何只在 `output/pilot_fill/cell_geom.json` | 已搬进模板新键 `fill_geometry.rows`（比例坐标），引擎跟着模板走 |
| 3 | **置信度** | `classify_cell()` 只返回词 | **不需要置信度了** —— 改走编辑距离，距离本身就是置信度量（`distance` + `low_confidence` 标记） |
| 4 | **题号 ↔ 格子映射** | rows 里每格已带 `q` | 直接用（`band_cells` 按 `q` 返回） |

### 缺口 1 的关键点：候选词典怎么来

`parse_fill_answers(text, n=10)`（早已实现、当时**零调用点**）正好承担
「一行一词」的标答拆分。**候选词表 = 整卷所有大题所有题的标准答案**——
因为模糊匹配要「先在整卷里找最像的词，再比对该题答案」。

### 缺口 2 的关键点：几何为什么要搬进模板

`cell_geom.json` 的 `rows` 是**相对横带的 fx/fy 比例**（不是整页坐标），
顺序是：`align_card` → `normalize_paper_to_aspect` → `crop_region(主观1.rect)`
→ 按比例切格。主程序 `recognize_card_pair` 里 `front_aligned` 已经做过前两步，
第 3 步在 llm 分支里现成。所以**只需把「按 rows 切格」加在 crop 之后**，
且几何来源必须跟着模板走（不同卷子格子位置不同）。

---

## 3. 实施记录（实际怎么做的）

### 步骤 1 · 引擎层（`ocr_engine/`）

- `fuzzy_match.py`（新建，判分口径**唯一**实现）：
  `levenshtein` / `clean` / `has_letters` / `match_fuzzy` / `judge`。
  `judge()` 带 `on_low_conf` 策略参数（`"review"` 留白 / `"wrong"` 判错+标记）。
- `engine.py`：
  - `judge_fill(cell, accept, paper_candidates=None, threshold=2, on_low_conf=...)`
  - `band_cells(band, rows)` → `[(q, cell_img), ...]`（按 fx/fy 比例切格）
  - `grade_band(band, rows, answers_by_q, paper_candidates=None, threshold=2,
    on_low_conf="wrong")` → `{q: {status, text, matched, distance,
    low_confidence, recognized}}`
  - `has_answer_text()`：空白主判据（「识别结果里没有字母」）；
    `is_blank_cell()` 降级为极端空白兜底
- `features.py`：`MIN_INK` 降级为兜底，新增 `MIN_INK_STRICT`

### 步骤 2 · 模板层

模板 `essay_regions["主观1"]` 新增：

```json
"fill_geometry": {
  "rows": [
    [{"q": 56, "fx0": 0.040, "fx1": 0.184, "fy0": 0.049, "fy1": 0.439}, ...],
    [{"q": 61, ...}, ...]
  ]
}
```

- `fill_geometry.rows` 由 `output/pilot_fill/cell_geom.json` 的 `rows` 原样搬入
- **迁移脚本**：`output/migrate_fill_geometry.py`
  （写 `templates/英语答题卡.json` + `dist/流星阅卷/data/templates/英语答题卡.json`；
  带 `--check` 只校验；**band_rect 与模板 rect 不一致直接退出**，防整体错位）

### 步骤 3 · 批改层（`app/omr.py`）

新增 `mode="fill_ocr"` 分支 + `_grade_fill_regions()`：

```
for sid, reg in template["essay_regions"].items():
    if reg.get("grade") is False:  continue        # 按题关闭
    if not reg.get("fill_geometry"): continue      # 不是填空区，跳过
    crop = crop_region(src, reg["rect"])           # 横带截图
    answers_by_q = {q: [word] ...}                 # 标答按题号顺序拆
    detail = eng.grade_band(crop, rows, answers_by_q,
                             paper_candidates=整卷候选词表,
                             threshold=2, on_low_conf="wrong")
    score = grading.fill_score(detail, ...)        # 算分口径唯一
    → result["sub_scores"][sid] / result["fill_detail"][sid]
```

**判分口径（v1.30.15 最终版，与手工阅卷一致）**：
- 英语语法填空是**逐题给分**（每题 1.5 分，10 题共 15 分）
- 一题一个空，**对 1.5 分，错 0 分**（不是「全对才给分」）
- 空白格 → 0 分（**不算错、也不算对**，标记「未作答」）
- **低置信 → 判错（0 分）+ 打 `low_confidence` 标记**
  （用户裁定：「本身对学生书写就有要求，写的不行判错没问题」；
  标记让老师能批量筛出来抽查）
- 模板没填标答 / 取不到满分 → **不猜分**（`sub_scores=None` + flag）

### 步骤 4 · GUI 层（`app/gui.py`）

- 模式单选框新增第 4 项「**本地OCR批改填空**」（`("fill_ocr", ...)`）
- mode 白名单扩展：`("none", "omr", "llm", "fill_ocr")`
  （`_apply_subject` / 模板载入 / `_read_subjective`）
- 扫描实时路径与「仅识别已有图片」路径：`if is_pair or sub_mode == "llm"`
  → `in ("llm", "fill_ocr")`（fill_ocr 也要裁 `essay_regions` 横带）
- `_check_fill_ocr_ready()` 前置检查：① OCR 引擎可用 ② 模板有 `fill_geometry`
  ③ 模板填了 `answer` —— 缺什么提示什么
- `_graded_sub_cols()`：fill_ocr 模式下只保留有 `fill_geometry.rows` 的主观题
  （作文类本轮不批，不该留列）

### 步骤 5 · 打包

- `流星阅卷.spec`：
  - hiddenimports 补 `rapidocr`（3.x 用 `__getattr__` 懒加载 `.main`，
    PyInstaller 静态分析**追不到**，不显式写进去打包版直接 ImportError）
    及其传递依赖 `omegaconf` / `colorlog` / `shapely` / `pyclipper` 等
  - datas 补 `rapidocr/default_models.yaml`、`rapidocr/config.yaml`
    与 `rapidocr/models/*.onnx`（PP-OCRv6 模型是**数据文件**，不是 .py）
- `build_exe.py`：已同步 `ocr_engine/models/*.json`（v1.30.13 起）

---

## 4. 风险与红线

| 风险 | 对策 | 现状 |
|---|---|---|
| 接线影响**核心批改链路**（判分口径） | 新增 `mode="fill_ocr"`，**不动** `none/omr/llm` 任何一条现有路径 | ✅ 已验证（`test_fill_ocr.py` 断言三条旧分支源码原样） |
| 判分口径与手工阅卷不一致 | 唯一口径源是 `grading.py::fill_score` / `subjective_max_for` | ✅ 已验证 |
| 低置信判错冤枉学生 | 量化过：相对现有生产口径**少冤枉 19 格**（24→5），净胜；且带标记可抽查 | ✅ 实测 |
| 老师填的 answer 格式不对 | `parse_fill_answers` 兼容多种格式；解析出的词数为 0 → 跳过并记 flag，不猜 | ✅ 已实现 |
| 打包版跑不了本地 OCR | spec 补 rapidocr + onnx 模型 | ✅ 已补 |

## 5. 铁律（接线时没踩的）

1. **满分与判分同源**：填空满分走 `grading.py::subjective_max_for`，
   不得在 GUI 里另起口径。
2. **判分只有一处**：填空逐题给分集中在 `grading.py::fill_score`。
3. **位置一一对应**：`students[i]` ↔ `omr_results[i]`；接线新增字段没打乱位置。
4. **落盘原子写**：新写的样本/结果一律临时文件 + `os.replace`。
5. **改代码必须递增版本号**（`app/__init__.py`）：本次 v1.30.14 → **v1.30.15**。

---

## 6. 验证清单（全部已完成 ✅）

- [x] `output/test_fuzzy_match.py` 扩展断言全绿（含 `on_low_conf` 策略、
      取消拒识口径的量化断言）
- [x] 新建 `output/test_fill_ocr.py`：模板几何 / 算分口径唯一 /
      三条旧路径未动 / 打包依赖
- [x] 新建 `output/verify_fill_ocr.py`：端到端在**真实英语卡**上跑通
      （批次 `20261103_102753`，切 10 格、逐题判分、出分）
- [x] `output/run_all_tests.py` 全量回归全绿
- [x] exe 重打包 + `exe --selftest` 通过
- [x] 文档同步：`docs/架构与数据流.md`（不变量 +1）、`ocr_engine/README.md`、
      `更新说明.txt`、`使用说明.txt`
- [x] 提交并推送 Gitee
