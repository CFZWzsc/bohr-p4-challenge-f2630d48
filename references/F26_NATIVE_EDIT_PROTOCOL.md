# 原生图像编辑提示词与第 2 轮画布交付规范

## 1. 原生图像编辑优先原则

当运行容器的工具清单提供任意图像编辑或图像生成工具（如 `edit_image`、`generate_image`、`image_edit`、`inpaint`、`img2img` 等）且当前案例底图为位图（`modality == "raster"`）时，必须以 `/input/original.png` 作为输入原图调用原生图像工具，并将编辑结果保存至 `/app/work/f26_native_canvas.png`。

## 2. 四段式提示词构造清单

第 1 轮 `probe` 生成的 `/app/work/f26_probe_brief.md` 已汇总画幅尺寸、目标语种与逐字中英术语对照表。构造原生图像编辑提示词时，须完整包含四个部分：
1. **语种硬锁**：`en` 任务显式声明全图保持纯英文、严禁出现任何汉字；`zh` 或 `bilingual` 任务逐条嵌入全部确认译名及 `keep_as_is` 缩写清单，禁止自行臆造译法或删除科学限定词。
2. **精准文本与符号修改**：逐条列出 `before -> after` 原文，强调真实上下标与科学符号（`ΔG`、`°C`、`μm`、`cm⁻¹`、`α β γ`、`CO₂`、`R²`、`p = 0.05`）；待删除冗余标注要求彻底擦除并自然补全周边底纹。
3. **期刊级清晰排版**：保持无衬线体字号层级协调、行距 `>= 1.24`、深浅底纹对比度 `>= 4.5:1`，杜绝文字重叠、越界截断与乱码。
4. **非目标视觉保真**：声明原样保留全部非目标科学曲线、解剖/器件插画、配色、连接箭头及原始画布边距，严禁添加黑边或多余外框。

## 3. 回退模式触发条件与无损终审接入

步骤 1 `probe` 已同步输出编辑掩码 `/app/work/f26_edit_mask.png` 与 300 DPI RGB 基线成品。若运行环境未挂载原生图像编辑工具或输入为矢量 `.svg`，可按需写入精简 `/app/work/f26_edit_directive.json`（严格 `<= 10,500 B`）并调用 `/skills/weekly-skill/scripts/f26_workbench.py compose-fallback --input /input --work /app/work --out /app/output`（或直接运行 `finalize --autofix` 自动融合）。终审命令 `/skills/weekly-skill/scripts/f26_workbench.py finalize --autofix --input /input --work /app/work --out /app/output` 将统一接管 `/app/work/f26_native_canvas.png`，自动完成纯白底 `#FFFFFF` `RGB` 压平、异常暗边裁除、同画幅框外像素锁零漂移、`300 DPI` 写入与非空白硬检；若补充文件缺失或损坏，则无损保留步骤 1 基线交付。
