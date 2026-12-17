# 流星阅卷 · 本地 OCR 引擎（独立功能包）

离线英文 OCR：填空题单词格识别、作文整段转文字。可脱离流星阅卷单独
安装使用，也可被主程序调用（`app/local_ocr.py` 桥接）。

## 独立安装（约 300MB）

双击 `install_standalone.bat`（需要 Python 3.10+）。装完桌面出现
「英文OCR」，双击打开小窗口选图识别。

命令行：

    ocr_engine\venv\Scripts\python ocr_engine\standalone.py 图片.png [更多图...]
    ocr_engine\venv\Scripts\python ocr_engine\standalone.py --gui      # 小窗口
    ocr_engine\venv\Scripts\python ocr_engine\standalone.py --watch 目录  # 监视目录自动识别

纯 Python 用法：

    from ocr_engine import OcrEngine
    eng = OcrEngine()
    eng.ocr(img)          # 全图 → [{text, box, conf}]
    eng.word(cell)        # 单词格 → 一行文本
    eng.grade_fill(cell, ["anxious"])   # 填空判分（精确匹配）
    eng.essay_text(img)   # 作文 → 整段文字

## 阅卷侧集成（v1.30.15 起已接入主程序）

主程序新增第四种批改模式 **`fill_ocr`（本地OCR批改填空）**：

```
扫描页 → 对齐 → crop_region(essay_regions["主观1"].rect)  裁横带
       → band_cells(band, 模板 fill_geometry.rows)         按比例切 10 格
       → 逐格 word()（PP-OCRv6 rec）+ fuzzy_match.judge()  模糊匹配判分
       → grading.fill_score()：逐题给分（每题分 = 满分 ÷ 题数）
```

- **语法填空（主观1，56-65 共 10 空）**：标答在「智能阅主观题设置」
  主观1 的参考答案栏按行录入 10 个词（`parse_fill_answers` 拆，一行一词）；
  几何在模板 `essay_regions["主观1"].fill_geometry.rows`（比例坐标，随模板走）。
  判分走**模糊匹配**（整卷候选词表 + 编辑距离阈值 2），
  **低置信也判错但打 `low_confidence` 标记**（用户裁定：
  「本身对学生书写就有要求，写的不行判错没问题」）。
- **作文（主观2/3）**：`essay_text()` 本地转文字后交给大模型评分——
  识别在本地，评分才走网络。

> ⚠ `none` / `omr` / `llm` 三条原有路径**一字未改**（`output/test_fill_ocr.py`
> 有源码级断言盯着）。

## 越用越准（样本回流机制）

老师每次在阅卷界面**确认**填空判分（或用 collect_fill_samples.py 批量
预采集），格图+识别文本+标答自动落盘 `dataset/`（manifest.tsv）。攒到
5000 条（约 500 张卡）后：

    ocr_engine\venv\Scripts\python ocr_engine\train_cell_classifier.py

训练单词格小分类器（词典受限识别：只在本卷 10 个标答词里选，比通用
OCR 开放识别稳得多）。产出 `models/cell_clf.json` 后引擎自动改走
分类器，无需改主程序。注意：通用 OCR 模型本身不会在线自学习——
「自动变准」靠这套 样本落盘→定期重训 机制。

### v1.30.13 实测数据（重要）

| 项 | 数值 |
|---|---|
| 样本量 | **2627 条**（423 张英语卡；20261029 批 10 格/卡，20261103 两批 6 格/卡） |
| 开放识别基线（RapidOCR v6 逐格） | **20.7%** |
| 词典受限分类器（**组内**分组交叉验证） | **82.0%** |
| 提升 | **3.97 倍** |
| 真·跨词典（换一套卷子，词典全不认识） | **0.0%**（词典受限的必然结果，见下） |
| 留一法自评（偏乐观，仅供参考） | 84.0% |
| 端到端实测（**打包版**模型，400 格抽样，候选 = 该卷完整词典） | 分类器 **85.0%** vs 开放识别 8.8%，分类器 0 次放弃 |

> **必须用分组交叉验证看数字**：留一法里每条样本都参与了自己类质心的
> 计算，自评会虚高约 10 个百分点。`output/verify_ocr_clf.py` 是严格版。
>
> **两种切分的含义不同**：
> - **组内**（按页留出，同一套卷子）= 上线后能指望的水平 → **82.0%**
> - **真·跨词典**（整套卷子留出，且该词典在别处根本没有）= 换卷子时的
>   水平 → **0%**。候选词不在模型里，**必须退回开放识别**（`word()`），
>   不能硬分类。→ **换一套卷子 = 必须重新攒样本重训**
>
> ⚠ **看跨批次明细，别看跨批次合计**：留出一批时，若另一批**共用同一套
> 词典**（同一套卷子扫两次），词典其实还在训练集里 → 准确率当然高。
> 2026-11-10 实测：合计 70.0% 看着不错，拆开看真跨词典其实 **0/410**。
>
> ⚠ **端到端 85.0% 是「样本内」数字**（这 400 格就是训练样本），
> 对外报数字一律用上面的**交叉验证 82.0%**。

### ⚠ 三个踩过的坑（都在 v1.30.13 修掉了）

**1. 采集脚本读错几何键 → 采集 0 条**
`cell_geom.json` 里是 `rows`（2 行 × 5 格，坐标是**相对横带**的比例），
早期版本读 `geom.get("cells")` 恒为空列表，循环一次都不进，manifest
连文件都不生成。采集脚本已改为：读 `rows` → 对齐 → 切主观1横带 →
按比例切格。

**2. 同一张卡版式被不同卷子复用 → 标答必须按批次给**
20261029 批是 56-65 十题全作答，20261103 两批只有 56-61 六题
（62-65 印了空下划线没人写）。用一套标答打所有批次 → 后两批 62-65
的标签全是「学生答错了 techniques」的**假负样本**。
现在按批次名自动找 `output/pilot_fill/key_<批次>.json`；没标答的题
**直接跳过**不采集。

**3. 采集时用了分类器 → 标签全被污染**
`grade_fill` 内部优先走 `classify_cell`，而分类器是按**某套卷子的词典**
训出来的——拿 A 卷词典去认 B 卷的格子，每格都被判成 A 卷的词。
实测：混采后两批 2292 条样本标签全错，**判对率 0%**。
修法：`grade_fill(..., use_clf=False)` 让采集只用开放识别。

### 词典受限的正确实现：按词典分组 + 候选限定

分类器不能只有一个全局模型——**每套卷子有自己的词典**。现在：

- 训练时**按词典分组**（词典相同的批次合并，样本互相增强），每组各训各的质心
- 推理时 `classify_cell(cell, candidates=[该题候选词])` **只在候选里选**，
  并自动选用「候选所属词典组」的质心

换卷子时若候选词不在模型里 → 返回 `None` → 自动退回 `word()`（开放识别）。

### 批量采集（v1.30.13）

    python ocr_engine/collect_fill_samples.py <扫描批次目录>
    python ocr_engine/collect_fill_samples.py --fresh 批次1 批次2 批次3   # 多批次连采

- 标答**自动按批次找** `output/pilot_fill/key_<批次名>.json`；
  想手动指定用 `--key=路径.json`。
- 用 `output/derive_fill_keys.py` 生成/维护标答（多数票 + 人工校正表）。
- 样本文件名带**批次名**（`pre_<批次>_page_001_56_<ts>.png`），不同批次
  的 `page_001` 不会撞名，交叉验证按组切分才准。
- **`--fresh` 只重置「本次要采的这几个批次」在 manifest 里的行**，
  其它批次的样本原样保留（早期版本删整表 → 重采一个批次会把其它批次
  的样本全冲掉）。要清空整表用 `--fresh-all`。
- 重采产生的孤儿图用 `output/clean_ocr_dataset.py --delete --fast` 清
  （PowerShell .NET 批量删，4333 张约 12 秒；Python 逐个删在本机只有
  ~9 张/分钟）。

### 攒到 5000 条的 SOP（**2026-11-11 已改口径**）

> ⚠ **用户实况：「每次练习填空题答案都不一样，我一次最多喂几百份。」**
>
> 这句话把「攒够 5000 条总数」的门槛**直接否掉了**：
> 模型按词典分组训，而每次练习都是新词组 —— 攒总数永远攒不到，
> 攒到了也对新卷子没用（真·跨词典实测 0%）。
>
> **现在的口径是「按卷看」**：每套卷子单独看它自己的候选词各有几条样本。
> 一套 10 词的卷子每词 20 条 = 200 条就够 —— 一次几百份绰绰有余。
>
> 另一条**不需要攒样本、换卷即时可用**的路：
> **开放识别 + 模糊匹配 + 拒识阈值**（`ocr_engine/fuzzy_match.py`）。
> 实测 82 格人工真值上：阈值≤1 准确率 **97.4%**、漏判 0；
> 覆盖率 44.7%（阈值≤1）/ 56.7%（≤2）/ 69.6%（≤3）。
> 完整方案与全部实测数据见 `docs/方案_英语填空本地OCR定稿.md`。
>
> 自动化任务也改了口径：「英语OCR样本计数」→「英语填空OCR：按卷检查样本覆盖」，
> 每天 9:00 按卷报告缺哪个卷的哪个词，不再报总数。

分类器训练是**一次性全量重训**（读整个 manifest 重建模型），没有增量
学习这回事——所以「攒够跑一次」正是它的工作方式。

新扫一批英语卡后的流程：

    # 1) 采集（没标答也能采，标签会退化为自证，但识别词列是真 OCR 结果）
    venv-TIM-WORK/Scripts/python.exe ocr_engine/collect_fill_samples.py --fresh \
        dist/流星阅卷/data/scans/英语/<新批次>

    # 2) 按批次反推标答（多数票，落在 output/pilot_fill/key_<批次>.json）
    venv-TIM-WORK/Scripts/python.exe output/derive_fill_keys.py

    # 3) **人工看一眼 key_<批次>.json 对不对**（多数票会被 OCR 误读带偏，
    #    拿不准的题写进 derive_fill_keys.py 的 MANUAL 表）

    # 4) 用标答重采这一批（--fresh 只重置这一批，别的批次不受影响）
    venv-TIM-WORK/Scripts/python.exe ocr_engine/collect_fill_samples.py --fresh \
        dist/流星阅卷/data/scans/英语/<新批次>

    # 5) 清孤儿图
    venv-TIM-WORK/Scripts/python.exe output/clean_ocr_dataset.py --delete --fast

> ⚠ **总数达标 ≠ 换卷子能准**。模型是**按词典分组**的：真正决定效果的
> 是「下次要用的那套卷子」自己攒了多少条。总数 5000 条但新卷子一条样本
> 都没有，照样是 0%（真·跨词典实测）。
>
> 这不是拍脑袋的说法，`output/exp_why_not_total.py` 用真实数据做了四组
> 实验（可复跑）：
>
> | 实验 | 结果 |
> |---|---|
> | 词典门 | 目标卷的词模型里一个都没有 → 准确率 **0.0%** |
> | 词级覆盖 | 每词 1 条 → 51.8%，每词 20 条 → **82.1%**（跟着词级样本量走） |
> | 边际收益 | 给别卷加样本：总数 18 → 428 → 4118，目标卷准确率 **纹丝不动**（67.5%） |
> | 分配方式 | 训练样本**总数相同**（1549），全给目标卷 82.9% vs 只拿 1/10 → 17.2%，**差 4.8 倍** |
>
> **所以门槛是两条，不是一条**：
> ① 总数 ≥ 5000 —— 保证「有得训」（必要条件）
> ② 目标卷每词 ≥ 20 条 —— 保证「这卷能认准」（充分条件）
>
> 实操：总数是**全局累计**的，新卷子来了要把「每词 ≥ 20 条」单独满足，
> 之前攒的别卷样本**帮不上忙**。

### 训练脚本与推理共用一份特征

特征提取在 `ocr_engine/features.py`（HOG，64×32，9 分箱），
训练脚本与 `engine.classify_cell` 都从这里导入——口径漂移是分类器
「训好了却不生效」的最常见原因，所以强制同源。

### 样本不够门槛时怎么训

默认门槛 5000 条（那是「稳」的门槛，不是「能跑」的门槛）。样本不足时
训练脚本只报数；要先用现有样本训一版：

    python ocr_engine/train_cell_classifier.py --min 2627

## 识别后端（2026-11-01 更新）

| 路径 | 引擎 | 用途 |
|---|---|---|
| **填空主观1 主路：整行识别** | PP-OCRv6 det+rec（rapidocr 3.x 官方 onnx，模型随包零转换） | `band_answers()`——横带**横切成上下两块**（上 5 题一块、下 5 题一块，中缝留 6% 重叠）整行识别，按印刷题号 56…65 切分出各题作答。18 卡基准：自动给分代理 33.9%（按格切）→ **45.6%**；按格切会把写出格的长答案（was recognized / significant…）切掉词尾 |
| 单词格 | PP-OCRv6 rec 单行识别 | `word()`/`grade_fill()`（单格确认/补录场景）；180 格基准精确匹配 57.5%（v4 全管线 35.2%），0.06s/格 |
| 全图兜底 | RapidOCR（PP-OCRv4 检测+识别） | `ocr()`/`essay_text()`；v6 不可用时 `band_answers()`/`word()` 也退回此路 |
| 单词格分类器 | 自训练小分类器 | `models/cell_clf.json` 存在后 `grade_fill()` 优先走它 |

用法（填空 10 空，用户方案）：

    band = 剪出主观1横带图（BGR）
    H = band.shape[0]
    top = band[:int(H * 0.53)]          # 上块：56-60（中缝留 6% 重叠）
    bot = band[int(H * 0.47):]          # 下块：61-65
    ans = {**eng.band_answers(top, 56, 60), **eng.band_answers(bot, 61, 65)}
    # ans[56..65] = 各题识别文本；空串=该题题号没读出 → 进复核

旧环境升级：主程序 venv 里 `pip install -U rapidocr onnxruntime`（≥3.0）
即可启用 v6 主路；不装则维持原 v4 行为。

## 目录

    engine.py                  统一接口（v6 rec 主路 + v4 兜底 + 分类器）
    features.py                特征提取（训练/推理唯一来源：HOG 64×32）
    fuzzy_match.py             模糊匹配判分口径**唯一**实现（judge 入口）
    standalone.py              独立工具（命令行/小窗口/监视目录）
    collect_fill_samples.py    扫描批次 → 填空格训练样本（需 --key 标答）
    train_cell_classifier.py   分类器训练（样本 ≥5000 条启用）
    requirements.txt           独立安装依赖（~400MB 含 onnx 模型）
    dataset/                   样本落盘（manifest.tsv + imgs/）
    models/                    训练产物（cell_clf.json）

## 打包版（v1.30.13 / v1.30.15）

`ocr_engine` 已进 PyInstaller 包（`流星阅卷.spec` 的 hiddenimports），
分类器模型由 `build_exe.py` 同步到 `dist/流星阅卷/data/ocr_engine/models/`。
`app/local_ocr.py` 的 `_find_ocr_dir()` 会自动定位源码布局与打包版布局。

> **训练样本（dataset/）默认不同步进包**——几千张图约 1G，且只在训练时用；
> 要在打包版重训，从源码目录跑训练脚本即可。

⚠ **v1.30.15 补的打包依赖（不加 exe 里就跑不了本地 OCR）**：

| 东西 | 为什么要进包 | 怎么进的 |
|---|---|---|
| `rapidocr` 包本身 | `from rapidocr import RapidOCR` 是**懒加载**（`__getattr__` 动态 `import_module`），PyInstaller 静态分析追不到 → 不显式写 hiddenimports 就直接 ImportError | `流星阅卷.spec` 的 `hiddenimports` |
| `rapidocr/default_models.yaml`、`config.yaml` | 模型路由表；位置按 `Path(__file__).parents[1]` 解析 → 必须落在 `<_internal>/rapidocr/` | `流星阅卷.spec` 的 `datas` |
| `rapidocr/models/*.onnx`（约 31MB） | PP-OCRv6 模型是**数据文件**不是 .py；缺了引擎会去网上下载（离线直接失败） | `流星阅卷.spec` 的 `datas` |
| `omegaconf` / `colorlog` / `shapely` / `pyclipper` / `onnxruntime` | rapidocr 的传递依赖 | hiddenimports |
