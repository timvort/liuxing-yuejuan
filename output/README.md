# output/ —— 脚本与实验产物

这个目录同时装着两种东西，**分开对待**：

| 位置 | 内容 | 入库 | 能不能删 |
|---|---|---|---|
| `output/*.py` | 回归测试脚本、一次性诊断脚本、构建脚本 | ✅ 入库 | 不能删（是测试资产） |
| `output/*.txt` / `*.md` | 自检运行记录、报告 | ✅ 入库 | 可清 |
| `output/标准答案_key.json` | `test_multi_select.py` 的标答输入 | ❌ 不入库 | **不能删**（测试会挂） |
| `output/pilot_fill/` | OCR 训练样本（cells/bands/标注） | ❌ 不入库 | **不能删**（`test_ocr_v6rec.py` 的输入件） |
| `output/phys_card_calib_20261104/` | 物理卡标定图 | ❌ 不入库 | **不能删**（`test_v1306.py` 的输入件） |
| `output/diag_phys1030/` | 空白题诊断脚本 + 裁图 | 只入库 .py | 裁图可删 |
| `output/_archive/` | 历史实验产物的归档位（**当前为空**） | ❌ 不入库 | 可整个删 |

## `_archive/` 里曾经是什么

v1.30.12 整理时从 `output/` 顶层挪进来的实验产物（约 254 MB），
**已于 2026-11-10 按「备份只留最新」清理完毕**，目录保留为空位：

```
_archive/
├─ images/        202 张散落调试图（dbg_*/diag_*/today_check_*）
├─ misc/          标定中间数据（*.json/*.h/*.cpp）、生成的样例 PDF
├─ logs/          历史自检运行记录（selfcheck_*.txt 等）
├─ bench_llm/     大模型批改基准测试产物（42M）
├─ selftest/      自检生成的中间件（68M）
├─ dirty_cards/   脏卡场景生成的调试图（12M）
├─ debug_1016e/   调试输出
├─ diag_sub23/    主观题 2/3 诊断
├─ diag_20261105/ 标定诊断
└─ general_audit_20261105/ 通用卡审计
```

这些都是**一次性排查产物**，删掉不影响任何测试
（清理前已核对：所有回归测试的输入件都在 `_archive/` 之外）。
以后再有实验产物往这里放，仍可直接整个删。

## 回归测试约定

1. 文件名 `test_*.py` 会被 `output/run_all_tests.py` 收进全量回归。
2. **版本断言一律用下限比较**，不要写死版本号：
   ```python
   from vutil import v_at_least
   expect(v_at_least(__version__, "1.30.11"), f"版本号 ≥ 1.30.11（实际 {__version__}）")
   ```
   产品每修一次 bug 就要递增版本号，写死会让一批回归集体罢工。
3. **依赖真实扫描件的脚本动态取批次**，不要钉死批次目录名：
   ```python
   from scanpick import pick_batches, pick_page_with_ink
   ```
   `scans/` 与 `dist/.../scans/` 下的批次按保留策略轮换，写死批次会让这条
   回归在某台机器上无声失效（断言的东西早就不存在了）。
4. **缺数据时打印 `SKIP` 并 `sys.exit(0)`**，不要抛异常——缺数据不是 bug。
5. 新脚本一律带模块 docstring 写清「这条测什么、依赖什么、怎么跑」。

## 常用命令

```bash
# 全量回归（脚本自动发现 + app.selftest）
venv-TIM-WORK/Scripts/python.exe output/run_all_tests.py

# 单跑一个
venv-TIM-WORK/Scripts/python.exe output/test_report_sub_split_v1277.py

# 本轮修复的专项验证
venv-TIM-WORK/Scripts/python.exe output/verify_fix1.py   # 满分链 / 分数段 / sub_cols
venv-TIM-WORK/Scripts/python.exe output/verify_fix2.py   # storage 裁剪 / 合并语义

# 英语 OCR 链路（v1.30.13）
venv-TIM-WORK/Scripts/python.exe output/test_ocr_v13013.py    # 采集/特征/分类器/打包接线
venv-TIM-WORK/Scripts/python.exe output/verify_ocr_clf.py     # 严格分组交叉验证（真实水平）
venv-TIM-WORK/Scripts/python.exe output/derive_fill_keys.py   # 按批次反推填空标答
venv-TIM-WORK/Scripts/python.exe output/clean_ocr_dataset.py   # 清理孤儿图（--delete 才真删）
venv-TIM-WORK/Scripts/python.exe output/exp_why_not_total.py  # 实验：为什么不能只看总样本数

# 英语填空模糊匹配（v1.30.14，主路线）
venv-TIM-WORK/Scripts/python.exe output/test_fuzzy_match.py   # 模糊匹配判分回归
venv-TIM-WORK/Scripts/python.exe output/exp_fuzzy_match.py    # 模糊匹配 + 拒识阈值
venv-TIM-WORK/Scripts/python.exe output/exp_fuzzy_match2.py   # 前缀匹配/分层/阈值对比
venv-TIM-WORK/Scripts/python.exe output/exp_gt_confusion.py   # 人工真值 → 混淆矩阵
venv-TIM-WORK/Scripts/python.exe output/exp_band_vs_cell.py   # 整带 vs 逐格识别
```

## 共用小工具

- `vutil.py` —— 版本号比较（`v_at_least`）
- `scanpick.py` —— 真实扫描件定位（`pick_batches` / `pick_page_with_ink`）
- `derive_fill_keys.py` —— 英语填空标答反推（多数票 + 人工校正表，
  按批次生成 `output/pilot_fill/key_<批次>.json`）
- `clean_ocr_dataset.py` —— 清理 `ocr_engine/dataset/imgs` 里没被
  manifest 引用的孤儿图（重采后旧图会堆积）
- `exp_why_not_total.py` —— 用真实数据做四组实验，说明**总样本数不能代表
  模型好使**：模型按词典分组，各组各训各的。实测（2627 条 / 2 个词典组）：
  ① 目标卷的词模型里一个都没有 → 准确率 0%；② 准确率跟着「目标卷每词
  攒多少条」走（每词 20 条 → 82%）；③ 给别的卷子加样本，目标卷准确率
  纹丝不动（总数涨 228 倍）；④ 训练样本总数相同，分配方式不同准确率
  差 4.8 倍。**换卷子必须重新攒样本。**

## v1.30.14 · 模糊匹配实验（换卷即时可用那条路）

用户实况是「每次练习填空题答案都不一样，一次最多喂几百份」→
分类器路线作废，改走「开放识别 + 模糊匹配 + 拒识阈值」。

- `exp_fuzzy_match.py` —— 模糊匹配（编辑距离最近邻）+ 按距离分层。
  实测：开放识别原样 9.2% → 清洗后 16.7% → 模糊匹配 70.4%；
  距离≤2 覆盖 48.2% 的格子，该层 97.7% 匹配到正确词。
- `exp_fuzzy_match2.py` —— 前缀匹配 / 分层 / 阈值对比。
  ⚠ 前缀匹配**反而更差**（33.9% vs 70.4%）——短词 'a' 被 'as' 吃掉，
  别用。
- `exp_gt_confusion.py` —— **人工标注真值 → 混淆矩阵**（最重要的一份）。
  真值是逐页看原图 `output/_fuzzy_check/band_*.png` 手工标的
  （82 格 / 14 页；答对 34、答错 32、空白 16）。
  ⚠ manifest 第 4 列「判对」是「识别 vs 标准答案」，**不是**「学生答对没有」，
  拿它当真值会把「识别错了」也算成「学生答错」。
  实测：精确匹配 70.7%；模糊匹配阈值≤1 → **97.4%**、≤2 → 95.7%，**漏判 0**。
- `exp_band_vs_cell.py` —— 整带识别 vs 逐格识别。
  实测只差 2 个点（49.6% → 51.7%）→ **切分方式不是瓶颈**。
  字符级误认统计：w→v 36、u→i 32、a→n 26… 全是手写体形近字误认，
  是通用 OCR 的天花板。

完整方案与结论见 `docs/方案_英语填空本地OCR定稿.md`。

## v1.30.15 · fill_ocr 接线（本地 OCR 判分进主程序）

用户裁定「本身对学生书写就有要求，写的不行判错没问题」
→ 取消「拒识留白」，低置信也判错但打 `low_confidence` 标记供抽查。

- `exp_no_reject.py` —— **量化取消拒识的代价**（三条口径对照，
  82 格人工标注真值）：现有精确匹配（同样不拒识）漏判 **24**、准确率
  69.5%；模糊匹配≤2 + 全判漏判 **5**、准确率 **90.2%**、误给分 2。
  原本会留白的 35 格里真·答对只有 **5** 格 → **相对现状是净胜**。
- `migrate_fill_geometry.py` —— 把 `output/pilot_fill/cell_geom.json` 的
  `rows` 迁进模板 `essay_regions["主观1"].fill_geometry`（含 dist 副本同步）。
  带 `--check` 只校验；**band_rect 与模板 rect 不一致直接退出**（防整体错位）。
- `test_fill_ocr.py` —— fill_ocr 接线回归：模板几何 / 算分口径唯一 /
  **none·omr·llm 三条旧路径源码未动** / 打包依赖齐全。
- `verify_fill_ocr.py` —— 端到端：真实英语卡上跑通（切 10 格 → 逐题判分 → 出分）。
  ⚠ 找批次要用 `output/scanpick.py::pick_batches(subj="英语")` ——
  `output/pilot_fill/bands` 里装的是**裁好的横带图**，不是整页扫描件，
  拿它跑 `align_card` 找不到卡框会全跳过（踩过）。
- `launcher.py --ocr-check` —— **打包版本地OCR自检**：真跑一次
  PP-OCRv6 rec 加载 + 推理 + 判分（rapidocr 是懒加载的，静态分析收不全，
  打包后必须真跑一次确认能用）。

## v1.30.16 · 本地 OCR 准确率实测 & 「训练能不能提高」定论

用户问「本地 OCR 识别准确率怎么样，我能训练提高吗」→ 实测后定论：
**训练这条路对「每次答案都不一样」的场景没用（跨卷 0/410）**，
但有两条**免训练**的路，已落地一条。

- `exp_ocr_final.py` —— 主实验：准确率三层 + Oracle 上界 + 训练路线对照。
- `exp_train_vs_fuzzy.py` —— 训练 vs 模糊匹配（识别层/判分层分开测；
  分类器「认词更准但判分灾难」的根因）。
- `exp_label_noise.py` —— 标签噪声 79.3%（真 bug，但不是主因）。
- `exp_prep_tuning.py` / `exp_mask_holdout.py` —— 遮题号比例扫描 + 留出验证。
- `exp_rec_model.py` —— rec_small vs rec_medium（两个模型**要分进程跑**，
  本机 7.8GB 内存装不下两个 onnx 会话）。
- `exp_confuse_holdout.py` —— 混淆感知距离（结论：不上，留出不稳定）。
- ★ `exp_mask_algo_select.py` —— **遮题号算法 6 变体正面对比**（采用
  「合并块+单窄块」：更好 8 格 / 更差 0 格）。
- ★ `exp_safe_mask_verify.py` —— 安全自适应逐格明细 + 削到手写 0 格。
- ★ `exp_safe_vs_fixed_diff.py` —— B 卷逐格判分差异溯源（净 +8 格）。
- ★ `test_ocr_accuracy_v13016.py` —— 回归断言：遮题号唯一来源、
  **不许把 MASK_QNUM_RATIO 改回 0.18**、判分口径唯一、
  **不许把 classify_cell 接进判分链路**。
- ⚠ **固定 0.18 已否决**：会削掉学生手写首字母
  （`pilot_fill/cells/page_017/62.png` → `techniques` 变 `echniques`）。
  完整方案见 `docs/方案_本地OCR准确率与训练可行性.md`。
