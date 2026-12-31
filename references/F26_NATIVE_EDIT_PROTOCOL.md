# 原生图像编辑提示词与第 2 轮画布交付规范

## 1. 原生图像编辑优先原则

当运行容器的工具清单提供任意图像编辑或图像生成工具（如 `edit_image`、`generate_image`、`image_edit`、`inpaint`、`img2img` 等）且当前案例底图为位图（`modality == "raster"`）时，必须以 `/input/original.png` 作为输入原图调用原生图像工具，并将编辑结果保存至 `/app/work/f26_native_canvas.png`。

## 2. 四段式提示词构造清单

第 1 轮 `probe` 生成的 `/app/work/f26_probe_brief.md` 已汇总画幅尺寸、目标语种与逐字中英术语对照表。构造原生图像编辑提示词时，须完整包含四个部分：
1. **语种硬锁**：`en` 任务显式声明全图保持纯英文、严禁出现任何汉字；`zh` 或 `bilingual` 任务逐条嵌入全部确认译名及 `keep_as_is` 缩写清单，禁止自行臆造译法或删除科学限定词。
2. **精准文本与符号修改**：逐条列出 `before -> after` 原文，强调真实上下标与科学符号（`ΔG`、`°C`、`μm`、`cm⁻¹`、`α β γ`、`CO₂`、`R²`、`p = 0.05`）；待删除冗余标注要求彻底擦除并自然补全周边底纹。
3. **期刊级清晰排版**：保持无衬线体字号层级协调、行距 `>= 1.24`、深浅底纹对比度 `>= 4.5:1`，杜绝文字重叠、越界截断与乱码。
4. **非目标视觉保真**：声明原样保留全部非目标科学曲线、解剖/器件插画、配色、连接箭头及原始画布边距，严禁添加黑边或多余外框。

## 3. 回退模式触发条件与终审接入

仅当当前运行容器未挂载任何原生图像编辑工具（例如纯命令行与文件沙箱）或输入底图为矢量 `.svg` 时，才写入精简 `/app/work/f26_edit_directive.json`（严格 `<= 10,500 B`）并调用 `/skills/weekly-skill/scripts/f26_workbench.py compose-fallback --input /input --work /app/work --out /app/output`。终审命令 `finalize` 将统一接管 `/app/work/f26_native_canvas.png`，自动完成纯白底 `#FFFFFF` `RGB` 压平、异常暗边裁除、`300 DPI` 写入与非空白硬检。
