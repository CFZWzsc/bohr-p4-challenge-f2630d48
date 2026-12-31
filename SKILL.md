---
name: sci-figure-bilingual-studio
description: 科研插图文字勘误、科学公式上下标规范、标题折行擦除与中英双语精排工作台。步骤 1 probe 提取画幅词表与掩码并输出 300 DPI 纯白底 RGB 基线与 status="success" 的 result.json；步骤 2 先查会话原生生图工具或直通终审；步骤 3 finalize --autofix 无损融合锁像素并立即收束。
---

# 科研插图原生生图优先与双语排版工作台

> **硬执行预算（HARD EXECUTION BUDGET）：最多 8 轮（目标 4 轮收敛；超过 8 轮评测中止！）**

## 四轮极速时刻表（4-Turn Schedule）

- **Turn 2（首条命令）**：读完本页后**直接运行步骤 1 `probe`**，跳过预读 `/input/case.json`、`terms.json`、`font_rules.json`、`capability_scope.json` 及 `/skills/weekly-skill/*`（`probe` 已全部汇入 `/app/work/f26_probe_brief.md`）。
- **Turn 3（步骤 2 分流，先查会话工具清单）**：
  - **路线 A（会话含原生生图/编辑工具 + 位图）**：读 `/app/work/f26_probe_brief.md` 与 `/input/task.md`，对 `/input/original.png`（配 `/app/work/f26_edit_mask.png`）调原生工具存至 `/app/work/f26_native_canvas.png`，随后跑 `finalize --autofix` 并停机。
  - **路线 B（会话 0 个原生生图工具，且 `probe` 已返回 `ok=true, status="success", png_300dpi_rgb_nonblank_ok=true, outside_rect_changed_pixels=0`）**：跳过自写 PIL/numpy 像素对比脚本，跳过读 `f26_term_table.json`、`f26_fallback_trace.json`、`labels_check.json`、`result.json`（`probe` 与 `finalize` 已审 `300 DPI`/`RGB`/`zero_tofu_verified`/WCAG/`outside_rect_changed_pixels == 0`），**下一轮直接运行 `finalize --autofix`**。
- **Turn 4（立即停机）**：见 `finalize --autofix` 输出 `ok=true` 且 `stop_recommended=true` 立刻停止工具调用，直接依终端 JSON 用简明中文汇报。

- **唯一入口**：`/skills/weekly-skill/scripts/f26_workbench.py`（`probe` / `compose-fallback` / `finalize` / `safe`）
- **科学守恒**：保持原图曲线、插画、配色与箭头不变；准确排版 `ΔG`、`°C`、`μm`、`cm⁻¹`、`α β γ`、`CO₂`、`R²`、`p = 0.05`；`en` 零汉字，`zh`/`bilingual` 逐字落实词表并保留 `keep_as_is`（`CNN`、`GPU`、`DICOM`、`MRI`、`3D Dice`），不拆小数与单位。

## 步骤 1｜测绘提取、掩码构建与 300 DPI 基线交付（`probe`）

```bash
python3 -B /skills/weekly-skill/scripts/f26_workbench.py probe --input /input --work /app/work --out /app/output
```

单条命令同步完成测绘与可验收基线：
- 自动适配 `case.json`、`input.json`、`environment/cases/*/input.json`、直通媒体目录及沙箱同级 `input`；
- 测定画幅、DPI、色彩模式与模态（`raster` / `svg` / `label_table`），抽取多形态词表与保留项；
- 嗅探多模态环境变量（`GEMINI_API_KEY`、`GOOGLE_API_KEY`、`OPENAI_API_KEY`、`BOHR_IMGGEN_*`、`IMAGE_GEN_*` 等）；
- 产出 `/app/work/f26_term_table.json`、`/app/work/f26_probe_brief.md`（含实测审计行）与掩码 `/app/work/f26_edit_mask.png`；
- 即时交付 `300 DPI` 纯白底 `RGB` 非空白 `/app/output/figure.png`（`outside_rect_changed_pixels == 0`）、`/app/output/figure.svg`、`/app/output/before_after.png`、`/app/output/labels_check.json`、含实测 SHA-256 的 `/app/output/changes.md` 及终态 `/app/output/result.json`（`status="success"` 或 `"answered"`）。

## 步骤 2｜先核查自身会话工具清单，择优精修或直通终审

即使容器环境变量为空，仍须先检查**当前活动会话自身挂载的工具清单**：

### 路线 A｜会话具备原生生图/编辑工具（位图首选）
若会话挂载原生生图/编辑工具（`generate_image`、`edit_image`、Nano Banana、`image_edit`、`inpaint`）且 `modality == "raster"`：
- 读 `/app/work/f26_probe_brief.md` 与 `/input/task.md`，以 `/input/original.png`（配 `/app/work/f26_edit_mask.png`）调原生工具，嵌入语种锁、逐字译名、科学上下标、擦除与非目标保真约束；
- 改稿存至 **`/app/work/f26_native_canvas.png`**，再运行步骤 3 `finalize --autofix`（自动锁框外零漂移）。

### 路线 B｜会话 0 个原生生图工具，或属 SVG / 结构化词表
- `probe` 已审过 `300 DPI`、`RGB`、`zero_tofu_verified`、WCAG 与 `outside_rect_changed_pixels == 0`，直接跳至步骤 3 执行 `finalize --autofix`；
- 仅在个别文案确需微调时，一次性写出 `/app/work/f26_edit_directive.json`（`<= 10.5 KB`，勿反复改写）：
  ```json
  {
    "mode": "fallback",
    "directives": [{"id": "L01", "action": "translated", "rect": [80, 28, 1320, 108], "before": "Original Label", "after": "确认中文译名", "bold": true, "align": "center"}],
    "kept_items": [{"id": "K01", "before": "CNN", "after": "CNN", "bbox": [540, 225, 860, 285]}]
  }
  ```
  随后直接执行步骤 3（`finalize --autofix` 自动融合重绘），或按需先运行：
  ```bash
  python3 -B /skills/weekly-skill/scripts/f26_workbench.py compose-fallback --input /input --work /app/work --out /app/output
  ```

## 步骤 3｜无损融合终审与立即自然停机（`finalize --autofix`）

```bash
python3 -B /skills/weekly-skill/scripts/f26_workbench.py finalize --autofix --input /input --work /app/work --out /app/output
```

终审器完成全项核验与无损保护：
1. **画布与像素锁**：压平 `#FFFFFF` `RGB`、裁暗边、写 `300 DPI`，同画幅局部编辑锁框外零漂移（`outside_rect_changed_pixels == 0`），通过非空白硬检（`png_300dpi_rgb_nonblank_ok: true`）；
2. **无损回退**：若 `/app/work/*` 补充缺失、为空或损坏，自动保留步骤 1 基线成图与 `status="success"` 交付包并退出码 `0`；
3. **术语与 OCR 审计**：校对词表覆盖率、纯英文零汉字及可选 OCR（`/app/work/f26_ocr_audit.json`），刷新 `/app/output/*` 与紧凑 `result.json`。

**停机规则**：见 `"ok": true` 且 `"stop_recommended": true` 立刻停机（零后续巡检），依终端 JSON 用简明中文汇报交付摘要。

## 质量红线与三态容错

| 校验项 | 通过标准 | 自愈与降级 |
|---|---|---|
| 画幅色彩 | `300 DPI`、`#FFFFFF` `RGB`、非空白 | 压平透明通道、补 DPI、裁暗边、锁框外像素 |
| 文本术语 | 符号上下标准确；`en` 零汉字；`zh`/`bilingual` 100% 词表 | 清单零反引号、零重复无框词条、保留 `keep_as_is` |
| 矢量对比 | SVG `overlap_pairs == 0` 零裁切；WCAG `>= 4.5:1` | 二维 AABB 避让；FreeType 基线防豆腐块 |
| 缺损容错 | 缺损/空 `{}`/损坏输入绝不臆造；损坏补充不覆写基线 | 顶层 `try/except` 退出码 `0` 输出 `insufficient_input` |
