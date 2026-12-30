# 四拓扑输入解析、首轮确定性交付、非破坏补丁与三态容错指南

## 1. 四拓扑输入自动发现与多形态契约兼容

`InputTopologyResolver`（位于 `scripts/figtype_studio/auto_planner.py`）与 `CaseIntakeEngine`（位于 `scripts/figtype_studio/intake_scanner.py`）自动兼容全部四类评测输入拓扑：
1. **标准单文件清单**：`/input/case.json` 或显式 `--case` / `--input` 参数；
2. **备用清单命名**：`/input/input.json`（含目录内直接存在 `input.json`）；
3. **固定评测目录树**：`environment/cases/<CASE>/input.json`（或 `case.json`）；
4. **直通媒体目录**：即使无 `case.json`/`input.json`，只要存在 `/input/original.png`（或 `.svg`）与 `/input/task.md`，即可直接接管完成语种锁、规划与精排。

同时支持多形态 `terms.json`（扁平映射、分组嵌套字典、多分区 `entries` + `categories` + `modules` + `keep_as_is`，零模式键泄漏）与三种 `output_contract` 形态：
- **路径对象型（`path_object`）**：写出 `{"type": "path", "value": "<rel>"}`，压缩版 `result.json` 严控在 **`< 7,400 B`**；
- **扁平描述型（`flat_descriptor`）**：直接映射相对路径与摘要字段；
- **信封嵌套型（`envelope`）**：提取 `properties`/`fields` 与 `status.enum`（正常通过自动对齐 `"answered"` 或 `"success"`，绝不输出 `"partial"`/`"skeleton"`/`"intake_ready"`）。

## 2. 首轮确定性全量落盘（`run-all`）与非破坏补丁合并（`finalize --autofix`）

执行 `python3 -B /skills/weekly-skill/scripts/figtype_cli.py run-all` 时，引擎在首轮即独立完成：
- 通过 `DeterministicTypographyPlanner` 解析 `task.md` 坐标框 `[x0, y0, x1, y1]`、`旧 -> 新` 替换指令、待删冗余标注、声明保留标签/参考曲线区与全量 `terms.json` 词条，写出 `/app/work/edit_plan.json`；
- 直接执行位图去噪 Coons 修补 + 2 倍超采样基线排版或矢量 SVG 原地修订 + 二维 AABB 排斥避让；
- 立即落盘全部成品与伴随文件：
  - `figure.png`：300 DPI 纯白底 RGB PNG；
  - `figure.svg`：零重叠可编辑 `<text>` 矢量稿（或位图零重叠矢量审计表），与 `editable_svg_pass: true` 严格一致；
  - `figure.pdf`：优先 Matplotlib `pdf.fonttype=42`（TrueType 嵌入），无 Matplotlib 时 Pillow 300 DPI 兜底；
  - `before_after.png`：存在原图时生成的并排前后对比图；
  - `labels_check.json`：含实测 `wcag_contrast`、字号、局部 `kept` 框（自动清洗覆盖整画幅 `>= 85%` 的矛盾框）及五维审计段；
  - `changes.md`：按目标语种动态编号的修订报告与全量磁盘实测 SHA-256 哈希表；
  - `result.json`：压缩单行 UTF-8 JSON（硬帽 `<= 18,500 B`，顶层前置 `compliance_checks`，零 `null` 交付项，零宿主路径泄露）；
- 同步生成紧凑简报 `/app/work/brief.md`（硬帽 `<= 4,500 B`）供第 2 轮阅读。

第 3 轮可选写出 `<= 2,500 B` 的 `/app/work/agent_overlay.json`（含 `ops` / `kept_items` / `preserved_structure_note`），第 4 轮调用 `figtype_cli.py finalize --autofix` 时由 `OverlayMergeCoordinator` 按 `id` 增量融合并重渲染、重同步全部 SHA-256 与 `result.json`。若补丁缺失、为空或因截断损坏，终审器自动忽略损坏补丁并完整保留第 1 轮全部成品，以退出码 `0` 完结。

## 3. 纯标准库降级与三态容错

全部可选三方库（`PIL`、`numpy`、`matplotlib`、`yaml`、`cairosvg`、`fitz`、`rapidocr_onnxruntime`、`pytesseract`）均包裹在 `try/except ImportError` 防护内；缺失图像库时矢量 SVG、审计表与 `result.json` 仍可闭环交付。遇到缺失、空 `{}` 或损坏 JSON 输入时，`run-all` 与 `safe` 均以退出码 `0` 落盘 `status: "insufficient_input"` 并记录脱敏 `exceptions`。
