# 容器原生图像编辑引导、视觉质检与局部锁回贴手册

## 1. 路径判别与脱敏环境核查

面对包含渐变卡片、复杂生物插画、多层阴影或抗锯齿图标的位图原稿（`/input/original.png`），只要运行环境实际挂载了图像编辑/生图能力，首选方案即是以原图为底图调用原生模型完成修订。调用 `/skills/weekly-skill/scripts/figtype_cli.py analyze --case /input/case.json --work /app/work` 后，需同步核对：
- 当前工具清单是否提供可直接调用的图像生成或局部重绘函数；
- `/app/work/prompt_blueprint.md` 中已脱敏汇总的容器 `environment/resources.yaml`、`environment/common/` 脚本摘要及有效生图环境变量名（探测逻辑严格排除 `ANTIGRAVITY_*` 与 `*_DIR`/`*_PATH`/`*_HOME`/`*_ROOT` 等非生图目录变量，且绝不回显任何口令明文）。

若两者均未提供图像编辑能力（纯文本与本地 Shell 环境），则无需继续翻找工具，直接转入离线确定性精排引擎 `figtype_cli.py typeset`。

## 2. 四区块逐字提示词结构

`/app/work/prompt_blueprint.md` 已汇总无截断的任务要求、字体层级与全量词表。构造生图/编辑提示词时，须完整覆盖四个区块：
1. **语种硬锁**：英文图稿必须明确声明保持全图英文、严禁将任何单词改写为汉字；中文或中英双语图稿必须将蓝图内全部确认译名及 `keep_as_is` 缩写清单逐条嵌入，不删减限定语、不臆造新译名。
2. **精准修改与无痕擦除**：逐项给出 `修改前 -> 修改后` 原文，点明真实上下标与希腊/数学符号（`ΔG`, `°C`, `μm`, `cm⁻¹`, `α β γ`, `CO₂`, `R²`, `p = 0.05`），对冗余阈值标注要求彻底擦除并按周边底纹自然补齐。
3. **期刊级可读性**：匹配原图无衬线字体与视觉层级（正文相当于 7–9 pt，面板角标加粗，行距不低于 1.24），保证标签与背景对比度 `>= 4.5:1`，无重影、无遮挡、无越界截断。
4. **非目标区域零扰动**：声明保留全部未改动曲线、器官/器件插画、配色体系、箭头拓扑以及原图固有的画布白边，切勿添加黑边或异色装饰框。

## 3. 产后规范化（`polish`）与对齐安全区域锁（`lock`）

将原生模型生成图存至 `/app/work/raw_edit.png` 后，立即运行：
```bash
python3 -B /skills/weekly-skill/scripts/figtype_cli.py polish --case /input/case.json --raw /app/work/raw_edit.png --out /app/output/figure.png
```
`polish` 依次执行：透明通道压平为纯白 `#FFFFFF` RGB、写入 `300 DPI` 分辨率元数据、仅裁除模型附带的异常黑边或比例畸变留白条（严格保护原图正常白边）、基于全分辨率像素差分检测单字母级微小改动簇、扫描画布外缘 2px 墨迹裁切风险，并在本地 OCR 可用时复核英文漏出汉字、未译词条及旧错字残留。

若 `qa_alerts` 出现告警，优先执行 1 轮定向重绘，或针对单个极小公式框用 `typeset --base /app/output/figure.png` 做微创修补。对于局部定点勘误，若文字已准确但非目标背景出现轻微重绘漂移，可执行：
```bash
python3 -B /skills/weekly-skill/scripts/figtype_cli.py lock --case /input/case.json --candidate /app/output/figure.png --auto-diff --feather 3 --out /app/output/figure.png
```
`lock` 仅在纵横比误差 `<= 4%` 且全局像素漂移可控时，用内收羽化遮罩把目标修改簇合成回原图（框外漂移严格归零）；当画幅比例或全局版式已发生变化时自动跳过，避免出现重影。
