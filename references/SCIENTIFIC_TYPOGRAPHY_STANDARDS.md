# 科研插图双语排版、期刊字号层级与矢量避让规范

## 1. 无缺字多脚本字体链与基线对齐

同一条科研注释经常混排汉字、英文字母、希腊字母与上下标（例如 `宽带隙钙钛矿 ΔG = -14.8 kJ·mol⁻¹ (85 °C, 1640 cm⁻¹, p = 0.05)`）。单一字库常导致方框缺字（tofu）或上下标错位。

`scripts/figtype_studio/typeface_metrics.py` 中的 `FontRegistry` 通过静态系统路径、Matplotlib 内置字库、`font_manager` 与 `fc-list` 发现可用字库，并读取 FreeType 真实码位表（`FT2Font.get_charmap()`）按脚本建立优先级回退链：
- **中文无衬线**：`Noto Sans CJK SC` → `Source Han Sans SC` → `WenQuanYi Zen Hei` → `Microsoft YaHei` → `SimHei`
- **拉丁无衬线**：`DejaVu Sans` → `Liberation Sans` → `Arial` → `Helvetica` → `Noto Sans`
- **数学与符号**：`DejaVu Sans` → `STIXGeneral` → `Cambria` → `Segoe UI Symbol`

绘制阶段先按字符归属与码位覆盖切分连续字形段（`ScriptSpan`），再统一按 FreeType 真实基线指标（`anchor="ls"` + `getmetrics()`）排版，保障化学下标（`FAPbI₃`、`CO₂`）下沉、幂次上标与度符号（`cm⁻¹`、`R²`、`°C`）自然上扬，同时对外报告仅展示字体文件名，绝不暴露宿主机绝对目录。

## 2. 期刊视觉层级与科学记号保护

参照 Nature / Science 等顶级期刊制图标准（配置见 `assets/notation_typography_rules.json`）：
- **字号与线宽下限**：印刷正文对应 `7–9 pt`（最低不低于 `6 pt`，位图渲染底线 `>= 10 px`），多栏子图角标（`a, b, c` 或 `A, B, C`）采用加粗无衬线体，图元描边线宽不低于 `0.5 pt`，多行与双语行距不低于 `1.24`。
- **WCAG 2.1 可读对比度**：自动采色按相对亮度对比度择优并强制满足 `>= 4.5:1`；深色标题条（如 `#1B4F72`）自动锁定高对比纯白字 `#FFFFFF`，浅色卡片锁定深灰黑 `#141C28`。
- **小数与单位原子粘连**：换行器自动粘连小数点（`p = 0.05`、`R² = 0.992` 绝不在 `.` 处折断）、比较表达式（`ΔG = -14.8`、`β ≥ 0.80`）以及数值与单位（`85 °C`、`10 μm`、`1640 cm⁻¹`），中文严格遵守避头标点，中英括号标题优先在左括号前净断行。
- **正斜体规范**：统计学变量（*p*, *n*, *R*²）及生物双名法物种名（如 *E. coli*）在矢量模式下自动嵌入 `<tspan font-style="italic">`，热力学增量符号 `Δ`、化学元素及 SI 单位保持正体。

## 3. 矢量 SVG 微创编辑与二维 AABB 排斥避让

当英文短标签替换为较长的中文或中英双语标签时，相邻 `<text>` 极易发生碰撞。`VectorSvgTypesetter` 在原地更新文字并嵌入标准 `font-family` 后，会自动调用 `AabbRepulsionSolver` 计算所有文本包围盒的二维轴对齐碰撞量，沿最小穿透方向迭代推离并约束在 `viewBox` 安全边距内，确保最终矢量图满足零重叠（`overlap_pairs == 0`）、零越界裁切（`clipped_texts == 0`）且不含伪装的 `<image>` 栅格节点；光栅导出则依次尝试 `cairosvg → fitz（非汉字矢量）→ rsvg-convert → 增强 Pillow 矢量渲染器`。
