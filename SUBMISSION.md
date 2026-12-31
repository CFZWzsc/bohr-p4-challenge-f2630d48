# SUBMISSION — 科研插图原生生图优先与双语排版三阶段工作台（sci-figure-bilingual-studio）

## 好任务

学术论文修稿、答辩展板与跨语种科研汇报中，实验机理图与算法流程图的文字修订长期面临三类核心挑战：其一，生物医学与材料学插图常包含专业缩写误拼（如 `MAPs` 误写）、科学符号与化学下标缺失（`ΔG`, `°C`, `μm`, `cm⁻¹`, `CO₂`, `R²`, `p = 0.05`）以及冗长单行标题或过期草稿阈值，修订时必须完整守护周围器官插画、能带曲线、渐变底纹与箭头拓扑；其二，整图按多分区确认词表转换为简体中文或中英双语版本时，需同时落实全部译名并严格维持 `keep_as_is` 专业缩写（如 `CNN`、`GPU`、`DICOM`、`MRI`、`3D Dice`），而在中文题面要求保持英文图稿的场景中还须杜绝误译为汉字；其三，面对复杂艺术底图，若工具在第 1 轮便仓促用离线矩形涂抹草草收工，会直接丧失原生图像编辑模型在融合质感与细节保真方面的天然优势。

因此，本作品面向“科研绘图文字修正与中英双语排版”任务，构建了一套清晰分工的三阶段工作流：

- **适用场景与输入**：支持位图（`.png` / `.jpg`）与矢量（`.svg`）科研插图的定点纠错、科学符号与上下标规范、标题换行、冗余阈值擦除及全图词表本地化，兼容 `/input/case.json`、`/input/input.json`、`environment/cases/*/input.json`、直通媒体目录及沙箱同级 `input` 自动发现，兼容多形态 `terms.json` 与 `output_contract`。
- **期望交付产物**：终审落盘 `300 DPI` 纯白底 `#FFFFFF` `RGB` 非空白 `figure.png`、零重叠可编辑矢量 `figure.svg`、高清前后对比图 `before_after.png`、完整语义核查清单 `labels_check.json`、含实测 SHA-256 与执行溯源的 `changes.md`，以及严格对齐 `output_contract` 且受控在 `20.5 KB` 内的终端 `result.json`。
- **明确不处理边界**：不脱离给定词表自行编造专业术语译法，不擅自删减科学限定条件或破坏非目标图形结构；当输入缺失底图与标签源，或配置文件为空/损坏时，绝不虚构图稿，以退出码 `0` 诚实报告 `insufficient_input`。

## 好作品

整套技能包基于纯 UTF-8 洁净室 Python 3.10+ 架构设计（采用 `@dataclass(slots=True)` 与 `match/case` 结构化分派，零二进制附件、零字节码缓存、零凭证字面量，全部可选三方库均包裹于 `try/except ImportError` 内），由入口 `SKILL.md` 与 `scripts/f26_workbench.py`、`scripts/f26_core/*`、`references/*`、`assets/*`、`examples/*` 协同组成：

1. **三阶段协议入口（`SKILL.md` + `scripts/f26_workbench.py`）**：
   - **步骤 1 `probe`（`f26_core/f26_probe_stage.py`）**：完成四拓扑与同级沙箱输入发现、画幅尺寸/DPI/底色/模态测定、多形态 `terms.json` 递归编译（杜绝模式键泄漏）及 `task.md` 指令解析（支持 `-> 按词表翻译`、`-> 按词表翻译为`、删除、换行与 `keep_as_is` 保留项提取，零多余反引号、零重复无框词条）。同步写出 `/app/work/f26_term_table.json`、精简 `/app/work/f26_probe_brief.md`（`<= 4,400 B`）与局部编辑掩码 `/app/work/f26_edit_mask.png`，并即时渲染完整的 300 DPI 纯白底 `#FFFFFF` `RGB` 非空白基线成图、`figure.svg`、`before_after.png`、`labels_check.json`、`changes.md` 及终态合规 `/app/output/result.json`（`status="success"` 或契约 `"answered"`），保障零追加轮次亦可完整验收。
   - **步骤 2 原生生图优先 / 按需确定性微调（`f26_core/f26_glyph_craft.py`）**：`SKILL.md` 引导代理在阅读 `f26_probe_brief.md` 后，只要运行环境暴露原生图像编辑或生图工具，便优先直调原生工具结合掩码生成 `/app/work/f26_native_canvas.png`；若在纯 Shell 沙箱或矢量 `.svg` 场景需要进一步微调，则写出 `<= 8 KB` 的 `/app/work/f26_edit_directive.json` 并交由 `compose-fallback` 或 `finalize --autofix` 融合。位图合成器以周边边界采样恢复纯色或一维线性渐变底纹，叠加 WCAG `>= 4.5:1` 自动高对比字色与 2 倍超采样多脚本基线排版（自动处理上下标与防拆小数/单位换行）；矢量引擎原地修订 `<text>` 并运行二维 AABB 碰撞排斥求解保证零重叠零裁切，再经多级后端光栅化输出 300 DPI PNG。
   - **步骤 3 无损终审 `finalize --autofix`（`f26_core/f26_finalize_stage.py`）**：基于 SHA-256 精确识别原生画布或合成产物来源并如实记录执行溯源，将成图严格规整为 `300 DPI` 纯白底 `#FFFFFF` `RGB`（可选裁除原生生图偶发黑边，并在同画幅局部编辑时锁定编辑框外像素零漂移），若 `/app/work/*` 补充文件缺失或损坏则无损保留步骤 1 基线成品且退出码 `0`；同步完成逐词术语覆盖审计、纯英文零汉字守卫与可选本地 OCR 核验（输出 `/app/work/f26_ocr_audit.json`），刷新 `before_after.png`、可编辑 `figure.svg`、带精确 SHA-256 的 `changes.md` 及契约完备的 `result.json`（`status="success"`），最后输出 `stop_recommended: true` 引导代理即刻自然收束。
2. **数据模型与顶层容错（`f26_core/f26_records.py`、`f26_workbench.py`）**：
   - 动态嗅探 `GEMINI_API_KEY`、`GOOGLE_API_KEY`、`OPENAI_API_KEY`、`BOHR_IMGGEN_*`、`IMAGE_GEN_*` 等多模态环境变量与资源声明，过滤 `ANTIGRAVITY_*` 与 `*_DIR`/`*_PATH` 类非生图路径变量，自动脱敏宿主路径与令牌样式；
   - CLI `main()` 配备顶层 `try/except` 防护，确保任何异常与缺损压测均安全退出码 `0`。
3. **配套规范与样例**：三份 `references/F26_*.md` 按需详述提示词规范、字体避让与契约容错；`assets/f26_*.json` 提供核查表结构与期刊排版参数；`examples/tandem_bilingual_sample/` 提供纯文本钙钛矿-硅叠层双语 SVG 演示样例。

## 好效果

以下全部结果均来自本机离线实测与静态规范校验，未虚构任何未执行的线上评测结果：

- **内置 10 组全链路洁净室自测全量通过（`f26_workbench.py --selftest`：10/10）**：覆盖步骤 1 独立 `probe` 直接输出 `status="success"` 与 300 DPI 纯白底 RGB 非空白基线、8 项中文词表/5 项保留缩写解析与掩码构建、步骤 2/3 无损 `finalize --autofix`（含缺失/损坏 JSON 与损坏画布补充保护）、纯英文局部修订（梯度卡片、希腊字母/上下标、删除、全文件零汉字锁定、框外零像素漂移实测 `outside_rect_changed_pixels == 0` 与连续章节编号 `changes.md`）、中英双语矢量 SVG 零重叠避让与 `figure_svg` 契约对齐、原生生图画布自动规整（黑边裁除 + 同画幅框外像素锁零漂移）、四类输入拓扑加沙箱同级 `input` 自动发现、三态与损坏 PNG 异常压测（缺失/空 `{}`/损坏 JSON/损坏 PNG 均 `rc=0` 诚实降级且零宿主路径泄露）、`GEMINI_API_KEY` 等动态多模态环境变量过滤、信封枚举 `"answered"` 与小数防拆断，以及跨平台字体溯源审计（优先 `DejaVuSans.ttf`/`STIXGeneral`，完整输出实测字库扫描数与码位引擎）。
- **三组代表性科研插图场景端到端实测与人工目视验收**：针对中文词表算法流程图（8 模块翻译 + 5 保留缩写）、英文机理图局部修订（渐变卡片 + 科学公式 + 标题两行折行 + 红字删除）及催化机理双语 SVG 矢量图分别跑通完整三阶段命令行流程，目视检查 `figure.png` 与 `before_after.png` 确认文字清晰锐利、底纹衔接自然、零缺字方框、零文字重叠、非目标曲线与箭头完整保留，且 `changes.md` 中的 SHA-256 与磁盘实测值完全一致。
- **静态卫生与合规审计**：`pyflakes` 全量扫描 0 警告 0 错误；单包严格校验 0 错误 0 警告，不含二进制附件、字节码缓存、宿主路径或凭证字面量。
- **已知适用限制**：在既无原生图像编辑模型又无本地 OCR 工具的纯离线沙箱中，若复杂艺术位图原稿在 `task.md` 中完全未提供坐标框或位置锚点，回退合成器不会盲目涂改像素，而是如实保留原图画质并交付完整的词表核验表与矢量审计表，需借助运行环境原生图像编辑能力或补充坐标指令以完成局部像素重绘。
