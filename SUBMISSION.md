# SUBMISSION — 学术插图文字修订与中英双语精排工作台（academic-figure-typesetter）

## 好任务

在论文投稿、专著编校与跨语种汇报定稿阶段，科研插图里的标签文字经常面临四类棘手且高发的质量问题：其一，生物医学机制图或器件架构图中个别专业缩略词拼写有误，修改时必须确保邻近器官插画、曲线与指示连线分毫不差；其二，热力学增量、希腊字母、波数、温度、微米单位、统计显著性及化学上下标混杂不规范（例如 `ΔG`, `°C`, `μm`, `cm⁻¹`, `α/β/γ`, `CO₂`, `FAPbI₃`, `p = 0.05`），直接重排极易产生缺字方框、基线漂移或把小数拆裂在两行之间；其三，顶部长标题单行挤压、深底色横幅白字易误取暗色，以及过期冗余阈值标注需要彻底无痕清除；其四，依据大规模分组术语对照表（同时含 `keep_as_is` 保留词）把整张英文流程图逐条转为规范简体中文或中英双语版本，同时在面对中文题面要求保持英文图稿时严防误翻。

- **适用对象与典型输入**：面向科研插图文字勘误与中英双语排版任务，同时兼容直通位图输入（`/input/original.png` + `/input/task.md`）与完整多文件/矢量输入（`case.json`、`.svg` 或内联标签表、`font_rules.json`、`terms.json`、`capability_scope.json`）。
- **期望交付物**：严格按 `output_contract`（支持路径对象、扁平描述与嵌套信封三种形态）输出 300 DPI 纯白底 RGB 成品图 `figure.png`、嵌入式 TrueType 字体 `figure.pdf`（`pdf.fonttype=42`）、矢量或契约要求的零重叠 `figure.svg`、并排对比图 `before_after.png`、符合结构规范且无矛盾保留框的 `labels_check.json`、含完整中英对照表与磁盘实测 SHA-256 的 `changes.md`，以及顶层前置 `compliance_checks` 且体积严控的 `result.json`。
- **明确不处理边界**：不自创未在词表确认的学科术语译法，不为了强塞排版空间而删减科学限定词或改动原图逻辑拓扑；在缺少原始图稿与任何标签源时如实降级输出 `insufficient_input`，绝不虚构图表内容。

## 好作品

整套工作台采用洁净室面向对象与数据类分层架构，全包由纯 UTF-8 文本源码、规则 JSON、专题手册与合成演示脚本构成（不含任何二进制图片、不含缓存字节码、全部可选三方库均包裹于 `try/except ImportError` 防护内）：

1. **高密度执行入口与配套资产（`SKILL.md`、`environment/resources.yaml`、`assets/`、`references/`、`examples/`）**：
   - `SKILL.md` 固化“全量接单与蓝图通读 → 原生图像编辑优先（路线 A）或离线基线/矢量精排（路线 B）→ 语义核对清单 → 非阻塞终审交卷”四阶段零空转流程，并给出字段别名表、内联 JSON 契约示例与质量检查矩阵；
   - `assets/label_audit_schema.json` 与 `assets/notation_typography_rules.json` 定义核对表结构与 Nature/Science 期刊字号、线宽、对比度及科学符号保护基线；三份 `references/*.md` 分别聚焦原生编辑与区域锁定、双语字体与二维排斥规范、契约映射与三态降级；`examples/perovskite_bilingual_demo/` 提供钙钛矿-硅叠层太阳能电池纯文本矢量样例与按需位图合成脚本。
2. **强类型模型与安全脱敏层（`scripts/figtype_studio/schema_models.py`）**：基于枚举（`LanguageMode`、`WorkflowChannel`、`EditVerb`、`ContractShape`）和几何值对象（`RectBox`、`RgbColor`）封装全流程数据结构；内置严格环境变量过滤器，明确屏蔽 `ANTIGRAVITY_*` 与 `*_DIR`/`*_PATH` 类目录变量，仅识别真实生图接口配置，并在落盘文本中自动脱敏凭证样式与宿主机绝对路径。
3. **双通道接单与蓝图编译层（`scripts/figtype_studio/intake_scanner.py`）**：`GlossaryCompiler` 通过生成器递归解析扁平、分组嵌套及列表多别名 `terms.json` 与 `keep_as_is` 保留词；`LanguageResolver` 先剔除中英文否定子句再做语种判定，防止“无需额外生成双语版本”类语句误判；`ContractInterpreter` 统一解析路径对象、扁平与嵌套信封契约；`CaseIntakeEngine` 即使在缺少 `case.json` 时亦可直接接管 `/input/original.png` + `/input/task.md`，并把无截断词表与脱敏运行资源写入 `/app/work/prompt_blueprint.md`。
4. **无缺字字库、期刊层级与二维 AABB 排斥求解器（`scripts/figtype_studio/typeface_metrics.py`）**：`FontRegistry` 融合系统字体、Matplotlib 内置字库与 `fc-list`，基于 FreeType 字符映射表校验中文、拉丁与数学符号覆盖（对外仅报告字体文件名）；`ScientificLineBreaker` 锁定小数与单位原子（`p = 0.05`、`85 °C`、`1640 cm⁻¹` 绝不拆行）并支持生物物种名与统计变量的斜体标记；`AabbRepulsionSolver` 迭代推离矢量图内因双语扩容而碰撞的文本框，保障零重叠、零越界。
5. **双路线渲染、视觉质检与伴随导出层（`scripts/figtype_studio/figure_pipeline.py`）**：`NativeImageInspector` 实现白底 RGB 压平、300 DPI 嵌入、仅裁异常黑边而不误伤原图正常白边、全分辨率先差分后扩张的微小改动簇定位、边缘裁切告警及可选 OCR 复核；`RegionCompositeLocker` 在纵横比与全局位移均稳定时用内收羽化遮罩锁死非目标区零改动；`RasterTypesetEngine` 以 2 倍超采样共享基线排版、离群描边剔除渐变修补与 WCAG `>= 4.5:1` 自动选色；`VectorSvgTypesetter` 原地微创编辑 `<text>` 并按 `cairosvg → fitz → rsvg-convert → Pillow 矢量渲染器` 链路出图；`CompanionArtifactBuilder` 同步产出 `figure.pdf`（`pdf.fonttype=42`）与 `before_after.png`。
6. **非阻塞终审器与统一命令行（`scripts/figtype_studio/audit_deliverables.py`、`scripts/figtype_cli.py`）**：自动修正非 RGB/低 DPI 图稿、将覆盖整画幅的矛盾 `kept` 框归一为 `bbox: null` 配 `scope: "non_target_canvas"`、生成带精确 SHA-256 校验表的 `changes.md`、将 `result.json` 顶层前置 `compliance_checks` 并经结构化压缩控在预算内，同时提供退出码恒为 `0` 的 `safe` 三态入口与 16 项内置自测。

## 好效果

所有结论均源于本地实机运行的脚本验证与静态合规审计，未编造任何线上评测分值或未完成的检测：

- **内置 19 项自检套件（`figtype_cli.py --selftest`）全部通过（19/19）**：覆盖零豆腐块符号（`ΔG`, `°C`, `μm`, `cm⁻¹`, `α/β/γ`, `CO₂`, `R²`）、小数单位防拆（`p = 0.05`）、无 `case.json` 直通位图通道、多框位图 300 DPI 零漂移修订、FreeType 基线上下标质心分离、深蓝栏自动纯白字 WCAG 高对比、原生输出白边保真与黑边裁除、对齐安全区域锁与纵横比跳过、矢量 SVG 斜体与二维 AABB 排斥、多分区嵌套词表无模式键泄漏（`entries` 含 `action="keep"` + 同级 `title_terms`/`modules`）、严格屏蔽 `ANTIGRAVITY_*`/`*_DIR`/`*_PATH` 并脱敏动态口令、实盘 `figure.svg` + `figure.pdf` + `before_after.png` + 实测 WCAG 指标回填 + 语种准确标题与连续章节号 + 零 `null` 交付键、英文防汉字门禁、嵌套信封 `status="answered"` 对齐、无 Pillow 纯标准库降级、四类三态压力测试（退出码 `0` 且零宿主路径泄露），以及多行中英双语矢量卡片像素级零重叠实测。
- **新造演示样例实机端到端验证**：对 `examples/perovskite_bilingual_demo/` 矢量样例及按需生成的叠层位图样例分别运行 `analyze → typeset → finalize --autofix`，均以退出码 `0` 完成全部成品与审计表交付，标准输出保持在 2 KB 以内。
- **静态质量与仓库校验**：`pyflakes` 检查全包全部 Python 源码 0 警告 0 错误；单包严格规范校验 0 错误 0 警告，无二进制 NUL 字节、无字节码缓存、无未受保护可选导入、无敏感字面量。
- **已知适用限制**：在完全无容器原生图像编辑工具且无本地 OCR 引擎的纯离线沙箱中，若待修改位图背景具有复杂艺术纹理且题面未提供局部坐标框，仍需结合原生图像编辑模型或补充目标框坐标方可实现无缝视觉融合。
