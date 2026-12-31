# 四拓扑输入发现、输出契约映射与三态容错指南

## 1. 输入拓扑与沙箱同级发现

`scripts/f26_core/f26_probe_stage.py` 中的 `resolve_case_source` 自动适配五类常见输入布局，一步定位全部输入素材：
1. `/input/case.json` 或显式 `--input <file>`；
2. `/input/input.json`（含目录下直接放置 `input.json`）；
3. `environment/cases/<CASE>/input.json` 或 `case.json`；
4. 无清单直通媒体目录（存在 `original.png` / `original.svg` 与 `task.md`）；
5. 本地沙箱同级回退（当默认 `/input` 不存在时自动探测 `<work>/../../input`）。

## 2. 三阶段产物与多形态 `output_contract` 对齐

- **步骤 1 `probe`**：写入 `/app/work/f26_term_table.json`、`/app/work/f26_probe_brief.md`（`<= 4,400 B`）与局部编辑掩码 `/app/work/f26_edit_mask.png`，并直接产出 300 DPI 纯白底 RGB 基线 `figure.png`、`figure.svg`、`before_after.png`、`labels_check.json`、`changes.md` 及终态合规 `/app/output/result.json`（`status="success"` 或契约枚举 `"answered"`）。
- **步骤 2 原生生图优先 / 按需指令微调**：原生图像编辑将成图保存至 `/app/work/f26_native_canvas.png`；纯命令行或矢量微调可写出精简 `/app/work/f26_edit_directive.json`（`<= 8,000 B`）并由 `compose-fallback` 或 `finalize --autofix` 融合。
- **步骤 3 `finalize --autofix`**：无损融合升级画布或修订指令（同画幅局部修订锁定非目标区像素零漂移），并在 `/app/work/*` 补充缺失或损坏时完整保留步骤 1 基线成品；持续核验 `300 DPI` 纯白底 `RGB` 非空白 `figure.png`、零重叠 `figure.svg`、并排对照 `before_after.png`、`labels_check.json`、可选 OCR 记录 `/app/work/f26_ocr_audit.json`、带实测 SHA-256 的 `changes.md`，以及严格对齐 `output_contract` 且紧凑在 `100..18,500 B` 内的终态 `result.json`（`status="success"` 或 `"answered"`）。

## 3. 三态异常安全降级

`scripts/f26_workbench.py` 的 `main()` 配备顶层 `try/except` 守卫。遇到缺失路径、空 `{}` 配置、损坏截断 JSON 或缺少底图与标签源时，均以退出码 `0` 诚实写出 `status="insufficient_input"`，零崩溃、零编造画面、零宿主路径泄露。
