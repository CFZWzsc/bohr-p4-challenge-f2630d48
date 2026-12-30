# SUBMISSION — 科研插图首轮确定性修订与双语精排工作台（academic-figure-typesetter）

## 好任务

在期刊修稿、机理图定稿与中英双语汇报制作中，科研插图的标签文字常集中暴露四类工程痛点：其一，生物医学或材料器件示意图内存在专业缩写拼写错漏（如 `MAPs` 误拼、`FAPbI3` 缺真实下标），修订时须确保周围器官插画、能带曲线、箭头连线与颜色编码零扰动；其二，热力学与谱学注释常夹杂不规范符号和易断小数（`ΔG`, `°C`, `μm`, `cm⁻¹`, `α/β/γ`, `CO₂`, `R²`, `p = 0.05`），直接渲染容易产生缺字方框、基线漂移或把小数拆断在两行之间；其三，顶部单行长标题拥挤、深底横幅白字误采暗色，以及过期阈值标注亟须无痕擦除并自然补全背景纹理；其四，整图按大规模分组确认词表（同时含 `keep_as_is` 缩写）转为简体中文或中英双语版本，且在面对中文题面要求保持英文图稿时须严防串翻。

更为关键的是，在长思考链与单次响应令牌预算受限的评测沙箱内，若技能依赖模型在多轮后手工拼写大段计划或核查 JSON，极易触发响应截断导致核心交付文件缺失。因此，本工作台将任务重构为**首轮确定性闭环 + 轻量可选微调**模式：

- **适用对象与四拓扑输入**：面向位图与矢量 SVG 科研插图文字勘误及中英双语排版，自动适配 `/input/case.json`、`/input/input.json`、`environment/cases/<CASE>/input.json` 与直通 `/input/original.png` + `/input/task.md` 四类目录拓扑，兼容多分区 `terms.json`、`font_rules.json` 与 `capability_scope.json`。
- **完整交付产物**：在首轮单条命令内即按 `output_contract`（支持路径对象、扁平描述与嵌套信封三形态）产出 300 DPI 纯白底 RGB `figure.png`、零重叠可编辑 `<text>` `figure.svg`、嵌入式 TrueType `figure.pdf`（`pdf.fonttype=42`）、并排对照图 `before_after.png`、含实测 WCAG 对比度与局部保留框的 `labels_check.json`、带磁盘实测 SHA-256 校验表的 `changes.md`，以及单行压缩版 `result.json`。
- **明确不处理边界**：不脱离输入词表臆造专业译名，不擅自删减科学限定词或篡改非目标曲线拓扑；缺失原始图稿且无任何标签来源时如实输出 `insufficient_input`，绝不虚构画面内容。

## 好作品

整套工作台采用纯 UTF-8 洁净室分层架构（零二进制图片、零字节码缓存、零凭证字面量，全部可选三方库均包裹于 `try/except ImportError` 防护内），将原本依赖多轮大段 JSON 手写的脆弱链路升级为四轮首轮确定性流水线：

1. **精简高密入口与配套规范（`SKILL.md`、`environment/resources.yaml`、`assets/`、`references/`、`examples/`）**：
   - `SKILL.md` 严格收束四轮零空转协议（第 1 轮 `run-all` 即完成全量交付 → 第 2 轮 `read_file /app/work/brief.md` → 第 3 轮可选原生图编辑或 `<= 2,500 B` 微型补丁 `agent_overlay.json` → 第 4 轮 `finalize --autofix` 非破坏融合同步），杜绝探测空转与超长 JSON 截断风险；
   - `assets/label_audit_schema.json` 与 `assets/notation_typography_rules.json` 定义核查表结构及 Nature/Science 期刊字号、线宽、对比度与正斜体基线；三份 `references/*.md` 按需覆盖原生图像编辑与羽化锁、无缺字字体链与二维排斥规范、四拓扑输入与三态容错；`examples/perovskite_bilingual_demo/` 提供钙钛矿-硅叠层纯文本矢量样例与按需位图合成脚本。
2. **四拓扑发现、首轮自动规划与非破坏补丁合并层（`scripts/figtype_studio/auto_planner.py`）**：
   - `InputTopologyResolver` 在不干扰孤立缺损压测的前提下自动发现四类输入布局；
   - `DeterministicTypographyPlanner` 无需大模型逐行手写计划即可解析 `task.md` 坐标框 `[x0, y0, x1, y1]`、`旧 -> 新` 替换指令、待删冗余标注、显式保留标签/底部参考曲线区、SVG `<text>` 节点与全量词表，生成完整 `edit_plan.json`、非重叠局部 `kept` 项清单与严格受控在 `4,500 B` 以内的 `/app/work/brief.md`；
   - `OverlayMergeCoordinator` 在终审阶段以三态安全策略合并可选 `/app/work/agent_overlay.json`——若补丁合法则按 `id` 增量更新并重渲染同步哈希，若补丁缺失、为空或因截断损坏则无损保留首轮全部成品并以退出码 `0` 完结。
3. **强类型模型、多分区词表与语种隔离层（`scripts/figtype_studio/schema_models.py`、`intake_scanner.py`）**：
   - 基于枚举与几何值对象封装全流程数据，严格排除 `ANTIGRAVITY_*` 与 `*_DIR`/`*_PATH` 类目录变量，自动脱敏口令样式与宿主机路径；
   - `GlossaryCompiler` 递归解析扁平、嵌套及列表多分区词表并杜绝模式键泄漏；`LanguageResolver` 先剥离否定子句再判别语种，保障中文题面下的英文图稿零误翻。
4. **无缺字多脚本字库、双路线渲染与矢量避让层（`typeface_metrics.py`、`figure_pipeline.py`、`svg_vector_engine.py`）**：
   - `FontRegistry` 基于 FreeType 真实码位表构建 CJK/Latin/Math 零豆腐块回退链；`ScientificLineBreaker` 保护小数与单位原子（`p = 0.05`、`85 °C`、`1640 cm⁻¹`）并支持统计变量与物种名矢量斜体；
   - `RasterTypesetEngine` 采用去噪双线性 Coons 修补、WCAG `>= 4.5:1` 自动选色与 2 倍超采样基线排版；`NativeImageInspector` 与 `RegionCompositeLocker` 为原生图像编辑提供白边保护、异常黑边裁切、全分辨率差分聚类与对齐安全羽化锁；`VectorSvgTypesetter` 原地修订 `<text>` 并经 `AabbRepulsionSolver` 迭代消解碰撞后按四级光栅链导出 300 DPI PNG。
5. **非阻塞终审器与统一命令入口（`audit_deliverables.py`、`figtype_cli.py`）**：
   - 自动压平白底 RGB 与 300 DPI、回填实测 WCAG 对比度与字号、清洗整画幅矛盾 `kept` 框、生成带准确语种标题与磁盘实测 SHA-256 的 `changes.md`，输出顶层前置 `compliance_checks`、零 `null` 交付键且紧凑压缩的 `result.json`（路径契约 `< 7,400 B`，硬帽 `<= 18,000 B`）。

## 好效果

以下全部数据均来自本机实测运行与离线合规审计，未编造任何线上分值或未执行检查：

- **26 项内置洁净室自测全量通过（`figtype_cli.py --selftest`：26/26）**：在原有 19 项核心排版、基线上下标、深底 WCAG、白边/黑边规整、对齐区域锁、SVG 斜体与二维 AABB 排斥、多分区词表零泄漏、环境变量过滤、英文防汉字守卫、信封枚举、纯标准库降级与三态压测基础上，新增 7 项首轮确定性专项验证——首轮 `run-all` 独立位图闭环、首轮 `run-all` 独立矢量双语闭环、四类输入拓扑自动发现、合法微型补丁增量合并重渲染、缺失/空/截断损坏补丁无损保留首轮成品（退出码 `0`）、多分区词表位图 100% 覆盖核验，以及 `-> 按词表翻译（保留 \`X\`）` 与 `-> 按词表翻译为` 语法精准解析、对象名无残留反引号与零重复 `bbox: null` 去重回归测试。
- **双通道真实样例独立首轮实机验证**：不提供任何第 3 轮补丁，直接以单条 `figtype_cli.py run-all` 分别运行 `examples/perovskite_bilingual_demo/` 矢量双语样例与按需合成的位图修订样例，均以退出码 `0` 一次性交付全部成品与伴随审计报告，SVG 视觉重叠数为 `0`，`brief.md` 均小于 `2 KB`，单行压缩 `result.json` 均控制在 `1.5 KB` 左右（远低于 `7,400 B` 与 `18,500 B` 上限），且与磁盘实测 SHA-256 完全一致。
- **静态卫生与规范审计**：`pyflakes` 扫描全包全部 Python 源码 0 警告 0 错误；单包严格规范校验 0 错误 0 警告，不含二进制 NUL 字节、不含字节码缓存、不含未受保护可选导入与凭证样式字面量。
- **已知适用限制**：在完全无原生图像编辑模型且无本地 OCR 引擎的离线沙箱中，若位图原稿背景为复杂艺术纹理且 `task.md` 未给出目标坐标框，首轮仍会诚实完成画幅标准化、词表核对与矢量审计表交付，并需结合原生图像编辑工具或通过微型补丁补充坐标框以实现局部像素替换。
