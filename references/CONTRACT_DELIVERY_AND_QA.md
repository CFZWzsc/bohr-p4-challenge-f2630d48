# 双通道输入解析、契约交付与三态容错审计指南

## 1. 双通道输入与多形态契约兼容

`CaseIntakeEngine`（位于 `scripts/figtype_studio/intake_scanner.py`）支持两类运行输入模式：
1. **直通位图通道**：即使目录内没有 `case.json`，只要存在 `/input/original.png` 与 `/input/task.md`（以及可选的 `font_rules.json`、`terms.json`、`capability_scope.json`），即可自动识别为位图修订任务并完成语种锁与蓝图生成。
2. **标准多文件与矢量通道**：读取 `case.json`、`original.png` 或 `.svg` 源码、内联标签表及任意形态的 `terms.json`（扁平映射、分组嵌套字典、列表对象及 `keep_as_is` 保留词清单）。

对于 `output_contract`，契约解析器统一兼容三种结构：
- **路径对象型（`path_object`）**：如 `{"figure": {"type": "path", "value": "figure.png"}}`，结果按 `{"type": "path", "value": "<rel>"}` 写出，并将 `result.json` 压紧在 **`7,400 B` 以内**且在顶层前置 `compliance_checks`；
- **扁平描述型（`flat_descriptor`）**：直接映射相对路径或摘要字段；
- **信封嵌套型（`envelope`）**：自动提取 `properties`/`fields` 内的路径字段与 `status.enum`（如 `["answered", "partial", "insufficient_input"]`），正常通过时自动对齐为 `"answered"` 或 `"success"`，绝不误判为 `"partial"`。

## 2. 完整交付物清单与防矛盾核查规则

执行 `figtype_cli.py finalize --case /input/case.json --work /app/work --out /app/output --autofix` 后，输出目录将同步落盘并交叉核验：
- **`figure.png`（或契约指定路径）**：300 DPI 纯白底 RGB PNG，非空画幅；
- **`figure.pdf`**：优先使用 Matplotlib `pdf.fonttype=42`（TrueType 嵌入）导出出版级 PDF（在 `changes.md` 中如实标注 `vector / 300-dpi-embedded`），若无 Matplotlib 则以 Pillow 300 DPI PDF 兜底；
- **`figure.svg`**：在所有正常案例（含矢量图与位图任务）均直接落盘至输出目录 `/app/output/figure.svg`（矢量案例为原地修订图，位图案例为零重叠可编辑 `<text>` 审计表），确保 `editable_svg_pass: true` 与磁盘实有文件严格一致；
- **`before_after.png`**：当原图与修订图均存在时生成并排对比图（标注 Original / 原图 vs Revised / 修订稿）；
- **`labels_check.json`**：严格匹配 `assets/label_audit_schema.json`，自动从 `work/typeset_report.json` 回填实测 `wcag_contrast`、`font_size_px` 与换行指标，并涵盖 `visual_audit`、`vector_audit`、`typography_audit`、`glossary_audit` 与 `ocr_audit`。保留的 `keep_as_is` 缩写与模块标签应逐项给出局部 `bbox`；若出现覆盖整画幅 `>= 85%` 的矛盾 `kept` 框则自动清洗为 `null` 配 `scope: "non_target_canvas"`；
- **`changes.md`**：按目标语种动态生成准确标题（英文 / 中文 / 双语）与连续章节号（无词表时为 `1/2/3`，有词表时为 `1/2/3/4`），汇总中英词表映射、逐项实测 WCAG 对比度以及全部磁盘成品的精确 SHA-256 哈希；
- **`result.json`**：前置 `compliance_checks`、`deliverables` 自动剔除未产出键（零 `null` 交付项）、零宿主绝对路径泄露、硬上限严格不超过 **`18,000 B`**（超大字段走结构化压缩，绝不做破坏 JSON 语法的原始字节截断）。

## 3. 纯标准库降级与三态容错（`safe`）

全部可选第三方库（`PIL`、`numpy`、`matplotlib`、`yaml`、`cairosvg`、`fitz`、`rapidocr_onnxruntime`、`pytesseract`）均受 `try/except ImportError` 保护；即使完全缺失图像库，矢量 SVG 修订、核查表与 `result.json` 仍可正常闭环。遇到缺失文件、空对象 `{}` 或损坏 JSON 时，`figtype_cli.py safe` 或 `finalize --autofix` 均以退出码 `0` 诚实落盘 `status: "insufficient_input"` 并记录 `exceptions`。
