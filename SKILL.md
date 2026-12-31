---
name: sci-figure-bilingual-studio
description: 面向科研插图错字勘误、科学公式上下标规范、标题换行擦除与中英双语精排的三阶段原生生图优先工作台。第 1 轮 probe 仅提取画幅几何与逐字中英词表并标记 status="partial"；第 2 轮优先调用运行环境原生图像编辑/生图工具直出高保真改稿，仅在容器无生图工具或矢量 SVG 场景下写入精简指令并执行 compose-fallback；第 3 轮 finalize 完成 300 DPI 纯白底 RGB 非空白核验、可选 OCR 与逐词术语审计、前后对比图、SHA-256 修订报告及契约完备 result.json 后立即自然收束。
---

# 科研插图原生生图优先与双语排版三阶段工作台

本工作台针对科研机制图、算法流程图与矢量示意图的文字修正及中英双语转换任务，坚持**原生图像编辑优先、确定性矢量/位图回退兜底、终审全项校验**的三阶段流水线。在严格保持原图曲线、机理插画、配色体系、箭头拓扑与留白比例的前提下，精准完成错字勘误、公式与单位规范（`ΔG`, `°C`, `μm`, `cm⁻¹`, `α β γ`, `CO₂`, `R²`, `p = 0.05`）、标题均衡折行、冗余阈值擦除与确认词表翻译。最终回复使用简明准确的**中文**，图面文案严格遵守目标语种。

- **唯一命令行入口**：`/skills/weekly-skill/scripts/f26_workbench.py`（子命令：`probe` / `compose-fallback` / `finalize` / `safe`）
- **专题文档**（仅遇疑难边界按需查阅）：
  - `references/F26_NATIVE_EDIT_PROTOCOL.md`：原生图像编辑四段提示词与画布规范
  - `references/F26_TYPOGRAPHY_AND_SVG_SPEC.md`：无缺字多脚本字库、WCAG 对比度与 SVG 二维避让
  - `references/F26_CONTRACT_AND_FAULT_GUIDE.md`：四拓扑发现、多形态输出契约与三态容错
- **策略配置**：`assets/f26_label_schema.json`、`assets/f26_typography_policy.json`

## 严格执行纪律（零空转、零截断、自然收束）

1. **禁止源码翻查与冗余命令**：严禁阅读或 `grep` `/skills/weekly-skill/scripts/*.py` 与 `SUBMISSION.md`；严禁运行 `ls`/`cat`/`find` 或自写 `python3 -c` 脚本探查目录、像素或结果文件；严禁对纯文本环境中的 `.png` 二进制图调用 `read_file`。
2. **禁止单次超大写入**：任意单次 `write_file` 字节数必须严格控制为 **`<= 10,500 B`**（建议 `<= 8,000 B`），严禁手写冗长全量 JSON 导致输出截断。
3. **语种与词表绝对守恒**：
   - `en` 目标图严禁因中文题面将图内任何文字改为汉字；
   - `zh` / `bilingual` 目标图必须逐条逐字执行词表译名，并原样保留 `keep_as_is` 缩写（如 `CNN`、`GPU`、`DICOM`、`MRI`、`3D Dice`），严禁擅删科学限定词或拆断小数/单位。
4. **全链路统一路径参数**：每条命令均显式携带 `--input /input --work /app/work --out /app/output`（引擎内置四拓扑与沙箱同级 `input` 自动发现）。

## 第 1 轮｜几何探测与逐字术语表提取（`probe`）

```bash
python3 -B /skills/weekly-skill/scripts/f26_workbench.py probe --input /input --work /app/work --out /app/output
```

第 1 轮**只做精准测绘，不执行粗暴位图涂抹**：
- 自动兼容 `/input/case.json`、`/input/input.json`、`environment/cases/*/input.json` 与直通 `/input/original.png` + `/input/task.md` 四类输入拓扑；
- 测定原图精确画幅 `(W, H)`、DPI、色彩模式、底色与模态（`raster` / `svg` / `label_table`）；
- 无损抽取全部中英术语对照、原样保留缩写清单及 `task.md` 修订指令（消除多余反引号与重复无框词条）；
- 动态探测运行环境视觉能力并产出：
  - `/app/work/f26_term_table.json`：结构化词表、修订指令、保留项与契约槽位；
  - `/app/work/f26_probe_brief.md`（`<= 4,400 B`）：画幅规格、逐字术语对照表、即用型原生图像编辑提示词及回退指令模板；
  - `/app/output/result.json`（标记 **`status="partial"`**，显式未完结，必须进入第 2 轮）。

## 第 2 轮｜强制优先原生生图/编辑，仅在无原生工具或 SVG 时回退

先调用一次 `read_file` 通读 `/app/work/f26_probe_brief.md`，核对目标语种、完整中英对照表与全部修订条目，随后按运行环境工具能力择一执行：

### 路线 1（位图场景强制首选）｜调用容器原生图像编辑 / 生图工具
只要你当前可用的工具清单暴露了任意原生图像编辑或生图工具（例如 `edit_image`、`generate_image`、`image_edit`、`inpaint`、`img2img` 等），且当前案例为位图原稿（`modality == "raster"`），**必须优先以 `/input/original.png` 为底图调用该原生图像工具**：
- 将 `/app/work/f26_probe_brief.md` 中的**语种硬锁、逐字术语表、精准修正/擦除项、期刊无衬线可读性及非目标图形 100% 保真约束**完整写入提示词；
- 将原生编辑后的高清成图直接保存至 **`/app/work/f26_native_canvas.png`**；
- 如需补充额外标签核验备注，可按需写入精简 `/app/work/f26_edit_directive.json`（`<= 8,000 B`），随后直接进入第 3 轮 `finalize`。

### 路线 2（仅限无原生图像工具的纯 Shell 沙箱，或 SVG 矢量原稿）｜结构化指令 + `compose-fallback`
**仅当**当前运行环境未提供任何原生图像编辑/生图工具，或原稿属于矢量 `.svg` 模态时：
1. 使用 `write_file` 写出精简且经你逐条复核的 `/app/work/f26_edit_directive.json`（严格 **`<= 8,000 B`**，绝不超过 `10,500 B`），确认每条 `before -> after` 文本、`action`（`translated` / `corrected` / `wrapped` / `deleted`）、目标框 `rect`、字重/对齐与 `kept_items`：
   ```json
   {
     "mode": "fallback",
     "directives": [{"id": "L01", "action": "translated", "rect": [80, 28, 1320, 108], "before": "Original Label", "after": "确认中文译名", "bold": true, "align": "center"}],
     "kept_items": [{"id": "K01", "before": "CNN", "after": "CNN", "bbox": [540, 225, 860, 285]}]
   }
   ```
2. 执行确定性合成器，将成品暂存至 `/app/work/f26_native_canvas.png`（SVG 同步输出零重叠 `/app/work/f26_vector_canvas.svg`）：
   ```bash
   python3 -B /skills/weekly-skill/scripts/f26_workbench.py compose-fallback --input /input --work /app/work --out /app/output
   ```

## 第 3 轮｜终审校对、伴随产物封装与立即自然停止（`finalize`）

```bash
python3 -B /skills/weekly-skill/scripts/f26_workbench.py finalize --input /input --work /app/work --out /app/output
```

终审器自动完成全链路验收与封装：
1. **画布规范与非空白硬检**：接管 `/app/work/f26_native_canvas.png`（无论来自原生生图工具还是回退合成器），压平透明通道为 `#FFFFFF` 纯白底 `RGB`、自动裁除生图附带异常黑边、内嵌 **`300 DPI`** 元数据，并通过前景占比、亮度方差与边缘能量核验非空白（`png_300dpi_rgb_nonblank_ok: true`）；
2. **逐词术语与可选 OCR 审计**：对照 `f26_term_table.json` 与 `f26_edit_directive.json` 逐条校验译名覆盖率、原样保留缩写、纯英文零汉字守卫及可选本地 OCR 抽检（写入 `/app/work/f26_ocr_audit.json`，缺失 OCR 依赖时安静跳过不报错）；
3. **全套交付物与契约落盘**：写出 `/app/output/figure.png`、零重叠可编辑矢量 `/app/output/figure.svg`、高清并排对比图 `/app/output/before_after.png`、语义核查表 `/app/output/labels_check.json`、含实测 SHA-256 校验表的 `/app/output/changes.md`，以及对齐 `output_contract` 且状态为 **`"success"`**（或契约枚举 `"answered"`）的紧凑 `/app/output/result.json`。

**停机铁律**：一旦终端输出 `"ok": true` 且 `"stop_recommended": true`（`"next_action": "STOP_AND_REPLY_CONCISELY"`），**立刻停止一切工具调用**（禁止再做任何目录或文件复查），直接用简洁准确的中文向用户汇报修订内容、执行模式与交付清单。

## 质量红线与三态容错速查

| 校验项 | 通过标准 | 降级与自愈行为 |
|---|---|---|
| 画幅与色彩 | `300 DPI`、纯白底 `#FFFFFF` `RGB`、非空白（方差与边缘能量双通过） | 自动压平透明通道、补写 `300 DPI`、裁除异常暗边 |
| 文本与术语 | 拼写/单位/上下标精准；`en` 零汉字；`zh`/`bilingual` 100% 落实词表并保留 `keep_as_is` | 核查清单零残留反引号、零重复 `bbox: null`、无全画幅伪保留框 |
| 矢量与对比度 | SVG `overlap_pairs == 0` 且零裁切；回退排版 WCAG `>= 4.5:1`、零豆腐块 | 迭代二维 AABB 排斥解碰撞；FreeType 基线对齐防缺字 |
| 缺损输入容错 | 缺失/空 `{}`/损坏配置或缺少底图与标签源时绝不臆造画面 | 顶层 `try/except` 保障退出码 `0` 并诚实落盘 `insufficient_input` |
