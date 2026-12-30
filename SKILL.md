---
name: academic-figure-typesetter
description: 面向科研插图文字勘误、科学公式上下标规范、标题语义换行、冗余标注清除与中英双语精排的首轮确定性工程套件。单条 run-all 命令自动适配四类输入拓扑并即时落盘 300 DPI 纯白底 RGB figure.png、零重叠可编辑 figure.svg、嵌入字体 figure.pdf、before_after.png、实测 WCAG 核对表 labels_check.json、SHA-256 校验 changes.md、压缩版 result.json 及轻量 brief.md；支持可选原生图像编辑或微型补丁非破坏融合。
---

# 科研插图首轮确定性修订与双语精排工作台

本工作台在不扰动原图科学曲线、机理插画、配色体系与箭头拓扑的前提下，完成错字修正、科学记号与上下标规范化（`ΔG`, `°C`, `μm`, `cm⁻¹`, `α β γ`, `CO₂`, `R²`, `p = 0.05`）、长标题均衡折行、冗余阈值擦除与按词表中英双语排版。最终总结使用简洁准确的**中文**，图内文案严格忠于目标语种。

- **唯一命令行入口**：`/skills/weekly-skill/scripts/figtype_cli.py`（核心子命令：`run-all` / `finalize` / `polish` / `lock` / `typeset` / `analyze` / `safe`）
- **专题参考手册**（仅遇边界按需查阅，无需阅读 `scripts/` 源码）：
  - `references/NATIVE_IMAGE_EDIT_PLAYBOOK.md`：原生图像编辑四区块提示词、`polish` 视觉/OCR 自检与 `lock` 羽化区域锁
  - `references/SCIENTIFIC_TYPOGRAPHY_STANDARDS.md`：无缺字多脚本字体链、期刊字号层级、WCAG 对比度与二维 AABB 排斥避让
  - `references/CONTRACT_DELIVERY_AND_QA.md`：四拓扑输入发现、三形态契约映射、首轮落盘与非破坏补丁合并、三态降级
- **规范配置资产**：`assets/label_audit_schema.json` 与 `assets/notation_typography_rules.json`。

## 四轮零空转硬纪律（防超长输出截断）

1. **禁止探测空转**：每次只执行单条干净命令；严禁使用 `ls`/`cat`/`grep`/`find`/`env` 翻查目录，严禁编写 `python3 -c` 或 `probe*.py` 像素脚本测量颜色、字号或保留框坐标，严禁在纯文本环境用 `read_file` 打开 `.png` 二进制图。
2. **首轮即全量完备**：第 1 轮单条 `run-all` 即完成规划、渲染、伴随产物导出与压缩版 `/app/output/result.json` 落盘；第 3 轮仅在确需精修时写入 `<= 2,500 B` 的轻量补丁 `/app/work/agent_overlay.json`，绝不在单次响应中手写大段全量 JSON。
3. **语种守恒与词表零泄漏**：`en` 任务严禁因中文题面将图内任何标签译为中文；`zh`/`bilingual` 任务须逐字落实输入词表全部分区映射并完整保留 `keep_as_is` 缩写，严禁删改科学限定语或拆分小数（如 `p = 0.05`）。
4. **环境变量洁净性**：仅承认当前工具列表的图像编辑函数或经脱敏核验的真实生图变量；引擎自动屏蔽 `ANTIGRAVITY_*` 及 `*_DIR`/`*_PATH` 类非生图路径变量。

## 四拓扑输入自动发现与契约兼容

`figtype_cli.py run-all` 无需手动探路，自动兼容四类输入布局与多形态术语表/契约：

| 维度 | 自动兼容形态 | 确定性引擎处理行为 |
|---|---|---|
| 输入拓扑 | ① `/input/case.json` ② `/input/input.json` ③ `environment/cases/<CASE>/input.json` ④ 直通 `/input/original.png` + `/input/task.md`（及 `--case`/`--input`） | 依次自动探测并记录 `input_topology`，缺损时以退出码 `0` 降级 |
| 词表与语种 | 扁平/分组嵌套/列表 `terms.json`（含 `keep_as_is`）、多语种字段别名与题面否定子句剥离 | 零模式键泄漏全量解析；`en` 锁零汉字，`zh`/`bilingual` 完整映射 |
| 交付契约 | `path_object`（`{"type":"path","value":"..."}`）、`flat_descriptor` 与嵌套 `properties`/`fields`（含 `status.enum`） | 自动对齐顶层键与终态枚举（正常输出 `"success"` / `"answered"`） |

## 第 1 轮｜一键确定性规划、精排与全量交付（`run-all`）

```bash
python3 -B /skills/weekly-skill/scripts/figtype_cli.py run-all --case /input --work /app/work --out /app/output
```
（自动兼容 `/input/case.json`、`/input/input.json`、`environment/cases/*/input.json` 与直通 `/input/original.png` + `/input/task.md`。）

命令在单轮内独立完成全链路闭环并**立即落盘全部成品与 `/app/output/result.json`**：
- 自动解析 `task.md` 坐标框 `[x0, y0, x1, y1]`、`旧文本 -> 新文本` 修订项、待删冗余阈值、明确声明保留模块（如 `Validated Readout`、参考曲线区）与全量 `terms.json`/`keep_as_is` 词条；
- 位图案例执行去噪双线性 Coons 修补、WCAG `>= 4.5:1` 自动选色与 2 倍超采样 FreeType 基线排版；矢量 `.svg` 案例原地修订 `<text>`、嵌入斜体与字体链并自动运行 **二维 AABB 排斥求解** 保证零重叠零裁切；
- 同步生成并校验 300 DPI 纯白底 RGB `/app/output/figure.png`、实盘可编辑 `/app/output/figure.svg`、嵌入式 TrueType `/app/output/figure.pdf`（`fonttype=42`）、`/app/output/before_after.png`、含实测 WCAG 与局部保留框的 `/app/output/labels_check.json`、精确 SHA-256 溯源报告 `/app/output/changes.md`，以及压缩版 `/app/output/result.json`（硬上限 `<= 18,500 B`，`path_object` 契约 `< 7,400 B`）；
- 同时输出紧凑作业简报 `/app/work/brief.md`（`<= 4,500 B`）与完整脱敏蓝图 `/app/work/prompt_blueprint.md`。

## 第 2 轮｜通读轻量简报核对关键事实（`read_file`）

调用 `read_file` 阅读 `/app/work/brief.md`（`<= 4.5 KB`），快速核对首轮已执行的修改项、词表覆盖、保留标签局部框与 `native_image_signal`：
- 若首轮交付已完整准确落实 `task.md` 全部要求且环境无原生图像编辑工具，**无需重写任何大文件**，可直接进入第 4 轮复核（或直接收束交付）。

## 第 3 轮｜可选轻量精修（按需择一，严控体积）

### 路线 A｜挂载原生图像编辑工具的复杂位图（可选）
若当前工具清单或脱敏资源挂载了原生图像编辑模型且原图含复杂艺术纹理/未给坐标框，可基于 `/input/original.png` 对照 `/app/work/prompt_blueprint.md` 生成 `/app/work/raw_edit.png`，再执行规范化质检与可选对齐安全羽化锁：
```bash
python3 -B /skills/weekly-skill/scripts/figtype_cli.py polish --raw /app/work/raw_edit.png --out /app/output/figure.png
python3 -B /skills/weekly-skill/scripts/figtype_cli.py lock --candidate /app/output/figure.png --auto-diff --feather 3 --out /app/output/figure.png
```

### 路线 B｜微型增量补丁 `/app/work/agent_overlay.json`（可选，`<= 2,500 B`）
仅在需补充或修正个别坐标框、目标文本、增补保留标签局部框（`kept_items`）时，用 `write_file` 写出 1 份紧凑补丁文件 `/app/work/agent_overlay.json`（总字节严格 `<= 2,500 B`）：
```json
{
  "ops": [{"id": "L01", "action": "replace", "rect": [90, 190, 445, 255], "before": "MAPs", "text": "MMPs", "bg": "auto", "color": "auto"}],
  "kept_items": [{"id": "K01", "object": "保留缩写 CNN", "before": "CNN", "after": "CNN", "action": "kept", "bbox": [520, 180, 610, 224]}],
  "preserved_structure_note": "所有非目标曲线、插画、配色与箭头拓扑 100% 原样保留"
}
```
注：切勿用整画幅 `[0, 0, W, H]` 填报单个 `kept` 框；全局图形保真说明统一写入 `preserved_structure_note`。

## 第 4 轮｜非破坏终审同步与立即交卷（`finalize --autofix`）

```bash
python3 -B /skills/weekly-skill/scripts/figtype_cli.py finalize --case /input --work /app/work --out /app/output --autofix
```

终审器以非破坏方式执行：① 若存在合法 `/app/work/agent_overlay.json` 则按 `id` 增量融合并重渲染变更框；若补丁缺失、为空或因截断损坏，则完整保留第 1 轮全部成品与清单并返回退出码 `0`；② 重校验 300 DPI 纯白底 RGB、零重叠 `figure.svg`、零豆腐块字库、WCAG `>= 4.5:1` 与英文零汉字守卫；③ 重新同步 `figure.pdf`、`before_after.png`、`changes.md` 精确 SHA-256 及压缩版 `/app/output/result.json`。

确认终端返回 `"ok": true` 且 `"ready_to_finish": true` 后，**立即停止一切工具调用**，用简洁中文汇报完成情况。

## 质量检查矩阵与三态兜底

| 核查维度 | 合格标准 | 异常修复或三态降级 |
|---|---|---|
| 符号、小数与斜体 | `ΔG`, `°C`, `μm`, `cm⁻¹`, `α/β/γ`, `CO₂`, `R²` 准确；`p = 0.05` 绝不断裂；变量/物种名矢量斜体 | 写微型补丁或单框调用 `typeset --base /app/output/figure.png` |
| 语种与词表守恒 | `en` 任务在 JSON 与 OCR 中零汉字；`zh`/`bilingual` 完整覆盖全量词表并保留 `keep_as_is` | 检出漏译或串混汉字时修正后复跑 `finalize --autofix` |
| 版面层级与对比度 | 正文 `>= 6–8 pt`（位图 `>= 10 px`）、角标加粗、线宽 `>= 0.5 pt`、WCAG `>= 4.5:1`、SVG 零重叠 | 二维 AABB 排斥求解消除碰撞；深浅底自动锁高对比字色 |
| 缺损与三态容错 | 缺失/空 `{}`/损坏配置或缺少底图与标签源时绝不编造图稿 | `run-all` 或 `safe` 均以退出码 `0` 诚实落盘 `insufficient_input` |
