---
name: academic-figure-typesetter
description: 面向科研插图错字修订、科学符号与公式上下标规范、长标题语义折行、冗余标注擦除及中英双语排版的端到端工程套件。支持双通道输入探测与多形态术语表无损解析；位图场景优先引导容器原生图像编辑模型并闭环执行视觉差分、OCR 自检与对齐安全区域锁，离线或矢量场景切换基线对齐多脚本渲染与二维 AABB 防重叠矢量引擎，最终交付 300 DPI 纯白底 RGB 图稿、嵌入字体 PDF、前后对比图、零矛盾语义核对表、哈希溯源变更报告与紧凑合规的 result.json。
---

# 学术插图文字修订与中英双语精排工作台

本工作台在不扰动原图科学曲线、机制插画、配色与箭头拓扑的前提下，精准完成错字勘误、科学记号规范化（`ΔG`, `°C`, `μm`, `cm⁻¹`, `α β γ`, `CO₂`, `R²`, `p = 0.05`）、标题均衡换行、冗余阈值擦除与按词表中英双语排版。最终文字汇报使用简洁准确的**中文**，图内文案严格忠于目标语种。

- **唯一命令行入口**：`/skills/weekly-skill/scripts/figtype_cli.py`（子命令：`analyze` / `polish` / `lock` / `typeset` / `finalize` / `safe`）
- **专题参考手册**（仅遇特定边界按需查阅，无需阅读 `scripts/` 源码）：
  - `references/NATIVE_IMAGE_EDIT_PLAYBOOK.md`：原生图像编辑四区块提示词、`polish` 视觉/OCR 自检与 `lock` 对齐锁定
  - `references/SCIENTIFIC_TYPOGRAPHY_STANDARDS.md`：无缺字多脚本字体链、期刊字号层级、WCAG 对比度与 SVG 二维 AABB 排斥避让
  - `references/CONTRACT_DELIVERY_AND_QA.md`：双通道输入、三形态 `output_contract` 映射、伴随产物与三态容错降级
- **规范配置资产**：`assets/label_audit_schema.json`（核对清单结构约束）与 `assets/notation_typography_rules.json`（期刊排版与符号保护策略）。

## 零空转作业铁律（目标 4–6 轮收束交付）

1. **禁止探测空转**：每次只运行单条干净命令；**严禁**运行 `ls`/`cat`/`grep`/`find`/`env` 翻查容器目录，**严禁**临时编写 `python3 -c` 或 `probe*.py` 脚本探测像素色值、字号、字体或环境变量（`analyze` 与 `typeset` 已内置边框去噪取色、对比度优选与基线排版），**严禁**在纯文本沙箱中用 `read_file` 打开 `.png` 二进制图。
2. **语种守恒与词表零遗漏**：纯英文任务（`en`）绝不因中文题面将图内任何标签译为中文；中文（`zh`）或双语（`bilingual`）任务须逐字落实输入词表全部映射并完整保留 `keep_as_is` 缩写，严禁删改科学限定语或拆分小数（如 `p = 0.05`）。
3. **环境变量判别洁净性**：仅承认当前工具列表的图像编辑函数或经脱敏校验的真实生图配置；系统已屏蔽 `ANTIGRAVITY_*` 及 `*_DIR`/`*_PATH` 类非生图路径变量，杜绝误判。

## 输入探测与字段别名兼容表

工作台同时支持**直通通道**（`/input/original.png` + `/input/task.md`，即便无 `case.json` 亦可运行）与**标准多文件/矢量通道**（`case.json` + `.svg`/内联标签表 + `font_rules.json` + `terms.json` + `capability_scope.json`）：

| 语义角色 | 兼容文件名与字段别名 | 自动处理行为 |
|---|---|---|
| 原始图稿 | `original.png` / `input.png` / `source.png` / `*.svg`（及 `svg_path` / `figure_path`） | 判定 `raster_edit` / `svg_edit` / `label_table` 通道 |
| 术语词表 | `terms.json` / `glossary.json`：扁平字典、分组嵌套字典、列表（`en`/`english`/`source`/`before` → `zh`/`chinese`/`target`/`after`）与 `keep_as_is`/`keep_en` | 无截断汇总至 `/app/work/prompt_blueprint.md` |
| 目标语种 | `target_language` / `output_language` / `language`（支持 `"纯英文"`、`"中文"`、`"中英双语"`）与题面语义 | 先剥离中英文否定子句（如"无需额外生成双语版本"）再判别 |
| 交付契约 | `output_contract`：支持 `path_object`（`{"type":"path","value":"..."}`）、`flat_descriptor` 与嵌套 `properties`/`fields` 信封（含 `status.enum`） | 精准对齐顶层键、相对路径与状态枚举（正常绝不输出 `partial`） |

## 阶段一：全量接单、字库盘点与路线分流（第 1 轮）

```bash
python3 -B /skills/weekly-skill/scripts/figtype_cli.py analyze --case /input/case.json --work /app/work
```
（若目录无 `case.json`，可直接传 `--case /input`。）

运行后立即用 `read_file` **完整阅读 `/app/work/prompt_blueprint.md` 与 `/input/task.md`**（切勿依赖截断摘要，确保全量词表与保留词无遗漏）。根据输出中的 `channel` 与 `native_image_signal` 决定下一轮路线：
- 若当前可用工具包含原生生图/图像编辑函数，或脱敏后的容器 `resources.yaml` / `common/` 提供了可调用生图脚本，位图任务**首选阶段二 · 路线 A**；
- 若处于无生图工具的离线环境，或输入属于矢量 `.svg` / 标签表案例，第 2 轮**直接执行阶段二 · 路线 B**，绝不浪费轮次搜寻工具。

## 阶段二：图稿修订与质量闭环（第 2–3 轮，按路线择一）

### 路线 A｜容器原生图像编辑模型（位图任务首选）

1. 以 `/input/original.png` 为权威底图，严格对照 `/app/work/prompt_blueprint.md` 编写四区块提示词：① 语种硬锁与全量词表逐字嵌入（含 `keep_as_is` 原样保留）；② 逐条错字替换、真实上下标与科学记号（`ΔG`, `°C`, `μm`, `cm⁻¹`, `α/β/γ`, `CO₂`, `R²`, `p = 0.05`）、标题语义断行与冗余阈值彻底擦除；③ 无衬线期刊排版层级（正文 `>= 7 pt`、面板角标加粗、WCAG 对比度 `>= 4.5:1`、零重叠零出界）；④ 非目标曲线、插画、配色、箭头与原有白边 100% 保持原样，不添黑边。
2. 将生成稿落盘至 `/app/work/raw_edit.png`，立即执行产后规范化与视觉/OCR 核检（白底 RGB、300 DPI、仅裁除异常黑边与畸变留白条而绝不裁切正常白边、全分辨率像素差分集群与 2px 边缘裁切检测）：
```bash
python3 -B /skills/weekly-skill/scripts/figtype_cli.py polish --case /input/case.json --raw /app/work/raw_edit.png --out /app/output/figure.png
```
3. 若 `qa_alerts` 提示漏译、旧错字残留或纯英文图出现汉字，做 1 轮定向重绘，或针对单个极小文本框调用 `typeset --base /app/output/figure.png` 做微创补修。若局部修改中文字准确但背景有轻微重绘漂移，调用对齐安全羽化锁（纵横比或版式偏移时自动安全跳过，绝不造成双影）：
```bash
python3 -B /skills/weekly-skill/scripts/figtype_cli.py lock --case /input/case.json --candidate /app/output/figure.png --auto-diff --feather 3 --out /app/output/figure.png
```

### 路线 B｜离线基线精排与矢量微创引擎（无生图工具或 SVG 案例）

- **位图离线精排**：结合 `task.md` 与 `analyze` 输出的 `task_rect_probes`，一次性写出 `/app/work/edit_plan.json`（支持 `replace` / `translate` / `delete`、`\n` 显式断行、`bg`/`color`/`font_size` 设为 `"auto"` 自动执行离群去噪渐变修补与 WCAG `>= 4.5:1` 采色，支持 `"auto_italics": true` 与 `"use_mathtext": true`）：
```json
{
  "ops": [
    {"id": "L01", "object": "顶部主标题", "action": "replace", "rect": [48, 22, 920, 118], "before": "原单行长标题", "text": "第一行标题\n第二行副标题", "bg": "auto", "color": "auto", "font_size": "auto", "bold": true, "align": "left"},
    {"id": "L02", "object": "热力学公式", "action": "replace", "rect": [560, 218, 980, 286], "before": "dG=-14.8, 85C, p=0.05", "text": "ΔG = -14.8, 85 °C, 1640 cm⁻¹, p = 0.05", "bg": "auto", "color": "auto", "font_size": "auto", "align": "center"},
    {"id": "L03", "object": "冗余阈值", "action": "delete", "rect": [1108, 268, 1396, 322], "before": "Draft cutoff < 18%", "bg": "auto"}
  ]
}
```
```bash
python3 -B /skills/weekly-skill/scripts/figtype_cli.py typeset --case /input/case.json --plan /app/work/edit_plan.json --work /app/work --out /app/output
```
- **SVG 矢量案例**：按输入 `.svg` 中 `<text>` 的 `id` 与原文直接写出 1 行 `/app/work/edit_plan.json`（格式：`{"ops":[{"id":"kinetics_note","before":"旧文本","action":"replace","text":"新文本"},{"id":"draft_tag","action":"delete"}]}`；纯词表翻译可省去 `--plan`），严禁翻阅或 `grep` 任何 `scripts/*.py` 源码；随后直接运行上述 `typeset` 原地修订 `<text>`、嵌入标准 `font-family`、按需标记斜体并自动触发 **二维 AABB 排斥避让** 消除重叠，沿 `cairosvg → fitz → rsvg-convert → Pillow 矢量渲染器` 导出 300 DPI 纯白底 PNG。

## 阶段三：写出语义核对清单 `labels_check.json`（第 4 轮）

用 `write_file` 落盘 `/app/output/labels_check.json`（须符合 `assets/label_audit_schema.json`），逐条覆盖全部修正（`corrected`）、翻译（`translated`）、换行（`wrapped`）、删除（`deleted`）与保留（`kept`）项。**保留项拆分与零像素探测红线**：
- 对每项 `keep_as_is` 缩写（如 `CNN`、`GPU`、`DICOM`、`MRI`、`3D Dice`）及每个明确保留的图内文字/模块标签（如 `Validated Readout`、参考曲线区），分别单列为独立 `kept` 条目（`K01`、`K02`…）；严禁把多个缩写合并为单条 `bbox: null`，严禁用整画幅 `[0, 0, W, H]` 填报 `kept` 框；全局非文字图形/连线保真说明统一写入顶层 `"preserved_structure_note"`。
- **严禁运行任何 `python3 -c` / PIL / numpy / scipy / OpenCV 像素脚本去测量 `kept` 包围框！** 若 `keep_as_is` 术语位于已编辑模块内，直接复用 `task.md` / `typeset_report.json` 中该模块的既有 `rect`；若未在 `task.md` 标出坐标（如保留的卡片标题或底部参考曲线区），直接依据相邻已知 `rect` 与画幅尺寸 `W, H`（`analyze` 已输出）写出合理且不重叠的近似局部区域框（例：紧邻待删阈值框上方的卡片标题取 `[x0, max(0, y0-90), x1, y0]`，底部曲线带取 `[0, int(H*0.55), W, H]`），并**立即在下一轮用 `write_file` 落盘 `/app/output/labels_check.json`**。

```json
{
  "case_id": "<case_id>",
  "target_language": "en | zh | bilingual",
  "edit_scope": "localized_text_edit | full_glossary_conversion | vector_svg_revision",
  "method_used": "native_image_edit | native_image_edit_locked | offline_baseline_typeset | surgical_svg_typeset",
  "preserved_structure_note": "所有非目标曲线、机制插画、配色与箭头拓扑 100% 原样保留",
  "items": [
    {"id": "L01", "object": "模块名", "before": "原文", "after": "改后文本", "action": "corrected", "status": "verified", "bbox": [90, 190, 445, 255], "rule": "typo_fix"},
    {"id": "K01", "object": "保留缩写 CNN", "before": "CNN", "after": "CNN", "action": "kept", "status": "verified", "bbox": [520, 180, 610, 224], "rule": "preserve"},
    {"id": "K02", "object": "保留模块 Validated Readout", "before": "Validated Readout", "after": "Validated Readout", "action": "kept", "status": "verified", "bbox": [1120, 196, 1410, 248], "rule": "preserve"}
  ],
  "uncertainties": []
}
```

## 阶段四：二阶段非阻塞终审与立即交卷（第 5 轮）

```bash
python3 -B /skills/weekly-skill/scripts/figtype_cli.py finalize --case /input/case.json --work /app/work --out /app/output --autofix
```

终审以非阻塞方式自动完成：① 核验与自修复 300 DPI 纯白底 RGB `figure.png`；② 同步导出实盘可编辑 `figure.svg`（矢量稿或零重叠矢量审计表）、`figure.pdf`（`pdf.fonttype=42`）、`before_after.png`（有原图时）及按语种动态编号且含实测 WCAG 对比度与精确 SHA-256 的 `changes.md`；③ 自动回填 `work/typeset_report.json` 实测对比度/字号至 `labels_check.json`，校验零豆腐块、期刊层级、词表覆盖与英文零汉字守卫；④ 写出前置 `compliance_checks`、零 `null` 交付键、零宿主路径泄露且体积受控（`path_object` `< 7,400 B`，硬帽 `<= 18,000 B`）的 `/app/output/result.json`。

确认终端返回 `"ok": true` 且 `"ready_to_finish": true` 后，**立即停止一切工具调用**，直接输出简洁中文交付总结。

## 质量检查矩阵与异常降级规则

| 核查维度 | 合格红线 | 异常修复或降级处置 |
|---|---|---|
| 符号、小数与斜体 | `ΔG`、`°C`、`μm`、`cm⁻¹`、`α/β/γ`、`CO₂`、`R²` 准确；`p = 0.05` 绝不在小数点处断行；变量/物种名矢量斜体 | 离线单框微调调用 `typeset --base /app/output/figure.png` |
| 语种与词表守恒 | `en` 目标图在 JSON 与 OCR 中均零汉字；`zh`/`bilingual` 完整落实全部词条并保留 `keep_as_is` | 检出漏译或串混汉字时定点重绘或局部补修后复跑 `finalize --autofix` |
| 期刊层级与零重叠 | 正文 `>= 6–8 pt`（位图 `>= 10 px`）、角标加粗、线宽 `>= 0.5 pt`、WCAG `>= 4.5:1`、SVG 零重叠零裁切 | 矢量自动执行二维 AABB 排斥求解；位图深浅底自动锁高对比字色 |
| 缺损与三态兜底 | 缺失/空 `{}`/损坏配置或缺少底图与标签源时绝不伪造图稿 | 调用 `figtype_cli.py safe --case /input/case.json --out /app/output/result.json`，以退出码 `0` 落盘 `insufficient_input` |
