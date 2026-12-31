# 四拓扑输入发现、输出契约映射与三态容错指南

## 1. 输入拓扑与沙箱同级发现

`scripts/f26_core/f26_probe_stage.py` 中的 `resolve_case_source` 自动适配五类常见输入布局，无需代理执行 `ls` 或 `find` 探路：
1. `/input/case.json` 或显式 `--input <file>`；
2. `/input/input.json`（含目录下直接放置 `input.json`）；
3. `environment/cases/<CASE>/input.json` 或 `case.json`；
4. 无清单直通媒体目录（存在 `original.png` / `original.svg` 与 `task.md`）；
5. 本地沙箱同级回退（当默认 `/input` 不存在时自动探测 `<work>/../../input`）。

## 2. 三阶段产物与多形态 `output_contract` 对齐

- **第 1 轮 `probe`**：写入 `/app/work/f26_term_table.json`、`/app/work/f26_probe_brief.md`（`<= 4,400 B`）及显式非终态 `/app/output/result.json`（`status="partial"`）。
- **第 2 轮原生生图 / `compose-fallback`**：暂存高分辨率成图至 `/app/work/f26_native_canvas.png`（矢量任务同步暂存 `/app/work/f26_vector_canvas.svg`），并在回退路径写入 `/app/work/f26_fallback_trace.json`。
- **第 3 轮 `finalize`**：产出 `300 DPI` 纯白底 `RGB` 非空白 `figure.png`、零重叠 `figure.svg`、并排对照 `before_after.png`、`labels_check.json`、可选 OCR 抽检记录 `/app/work/f26_ocr_audit.json`、带实测 SHA-256 的 `changes.md`，以及严格对齐 `output_contract`（支持路径对象型、扁平描述型与嵌套信封型 `status.enum`）且紧凑在 `100..18,500 B` 内的终态 `result.json`（`status="success"` 或 `"answered"`）。

## 3. 三态异常安全降级

`scripts/f26_workbench.py` 的 `main()` 配备顶层 `try/except` 守卫。遇到缺失路径、空 `{}` 配置、损坏截断 JSON 或缺少底图与标签源时，均以退出码 `0` 诚实写出 `status="insufficient_input"`，零崩溃、零编造画面、零宿主路径泄露。
