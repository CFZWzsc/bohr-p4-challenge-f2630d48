# 多脚本无缺字字库、科学排版与矢量 SVG 避让规范

## 1. 无缺字字体回退链与基线上下标

`scripts/f26_core/f26_glyph_craft.py` 中的 `GlyphFontBank` 自动发现系统与 Matplotlib 可用字库并读取 FreeType 码位表，按中文无衬线（`Noto Sans CJK SC` / `WenQuanYi` / `Microsoft YaHei`）、拉丁无衬线（`DejaVu Sans` / `Liberation Sans` / `Arial`）与数学符号字库分层选字。当个别字体缺少 Unicode 上下标码位（如 `₀..₉`、`⁻¹`）时，引擎自动降级为缩放基线偏移绘制，杜绝任何方框缺字（tofu）。对外交付清单仅输出字体文件名，绝不暴露宿主机绝对路径。

## 2. 小数与单位防拆断及 WCAG 自动选色

- **原子防拆断**：`atomic_wrap_lines` 将 `p = 0.05`、`R² = 0.96`、`3D Dice ≥ 0.92`、`85 °C`、`10 μm`、`1640 cm⁻¹` 与 `ΔG = -14.8 kJ·mol⁻¹` 视为不可分割原子，并遵守中文行首避头标点。
- **局部底纹恢复与对比度**：位图回退合成器仅对目标框外缘采样，自动区分纯色底纹与一维线性渐变底纹进行平滑恢复（零涂抹、零框外像素扰动），并按 WCAG 2.1 相对亮度锁定 `>= 4.5:1` 的高对比字色，以 2 倍超采样抗锯齿绘制。

## 3. SVG 原地修订与二维 AABB 排斥避让

`SvgSurgicalEngine` 在不引入 `<image>` 伪矢量节点的前提下原地更新 `<text>` 与双语多行 `<tspan>`，随后通过迭代二维轴对齐包围盒（AABB）排斥算法消除短标签变成长中文/双语标签后的碰撞与画布越界，保证 `overlap_pairs == 0`、`clipped_texts == 0`、`editable_svg_pass == true`。光栅导出依次尝试 `cairosvg → fitz（非汉字矢量）→ rsvg-convert → 内置 2 倍超采样 Pillow 矢量渲染器`。
