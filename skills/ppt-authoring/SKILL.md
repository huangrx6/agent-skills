---
name: ppt-authoring
license: MIT
description: >-
  16:9 演示文稿全链路制作专家：将材料转化为设计感强、动效连贯的 HTML 演示文稿，并高保真导出
  原生可编辑 PPTX（含 PowerPoint Morph 平滑映射与 OOXML 验真）、16:9 演示 PDF、PNG 或逐页录屏视频。
  内置五维风格正交语法、单页多方案视觉选样板、写前槽位容量预算、Chrome 单会话 Auto-Fit 与四层连贯动效引擎。
  触发：做 PPT、做演示文稿、把材料做成幻灯片、路演/汇报/发布会 Deck、定演示视觉风格。
  Do NOT use for: A4/Letter 排版报告/简历/长文档 PDF 或现有 PDF 表单/合并拆页（→ pdf-authoring）、
  单张架构图/流程图（→ diagram-authoring）、视频剪辑或 LaTeX Beamer 源码交付。
compatibility: Requires Python 3.10+ and Chrome/Chromium; editable PPTX needs python-pptx/lxml/websockets and LibreOffice for QA.
---

# 演示文稿制作（ppt-authoring v3）

面向 16:9 演示场景的单一真源制作管线：**五维风格定调 → 写前槽位预算 → CSS Grid 自由排版与四层连贯动效 → Chrome 单会话 Auto-Fit → 多端高保真交付（HTML 播放器 / 可编辑 PPTX / 演示 PDF / 视频）**。

## 1. 自适应启动节奏（告别僵化打卡）

不强制跑 7 关流程，也不默认上网爬取 9 个模板站；根据用户已提供的信息量选择最短确定路径：

| 当前场景 | 启动动作 |
| --- | --- |
| **空白方向（无品牌色、无参考图、未委托自主定调）** | 用 `style_board.py` 在 ~15 秒内生成 **1 张单页多方案视觉选样板**（`style-board.html` + `style-board.png`，含用户真实标题 + 1 块核心指标/论点，并排展示 2–3 套五维风格），让用户**看图一键选定 A/B/C 或混搭**，确认后直接一次生成整套文稿。 |
| **已有品牌色 / 参考截图 / 明确委托“你定直接做”** | **0 次预停顿**：直接用 `taste_deal.py --brand "#HEX"` 或按参考图抽取五维 Token，一次完成整套文稿与视觉验收。 |
| **局部改稿 / 增删页 / 调版式** | **默认原地增量修改**，只更新受影响页面与产物，绝不重选风格或重写整套；若用户给的是**已有 `.pptx` 成品**，直接用 `pptx_patch.py`（`--dump` → `--patch`）手术刀式局部修改，零破坏其余页面与母版；仅当用户明确要求“换一套完全不同的风格重做”时，才新开 `vN-YYYY-MM-DD-<风格>/` 目录并启用 `version_guard.py`。 |
| **长汇报（≥ 8 页）逻辑先审** | 先用 ~10 行 **Ghost Deck（纯故事线骨架：页号 + 麦肯锡式行动标题 + 核心证据/图型）** 与用户快速对齐叙事顺序，再一次性渲染整套页面，避免大篇幅逻辑返工。 |

## 2. 三大场景调性路由与企业级 Brand Kit（求稳与惊艳各司其职）

制作前先判定演示所处的**场景调性（Register）**，切忌拿先锋撞色去投政企标书，也切忌拿沉闷汇报母版去开发布会：

| 调性 (`--register`) | 适用场景 | 视觉与母版策略 |
| --- | --- | --- |
| **`enterprise`（企业级稳重方案）** | 客户方案、B2B 招投标、政企汇报、大厂官方产品介绍 | **完整企业母版 + Brand Kit（`brand_kit.py`）**：清新浅蓝紫/深空蓝大气光感封面 + 左上双 Logo 锁位（`主 Logo \| 子产品 Logo`）+ 规范目录页（`01–04`）+ 内页固定顶部蓝带页眉与右上小 Logo + 结构化三栏/2×3 能力矩阵/多层架构图 + 底部结论条 + 可选淡水印。稳重、体面、高信息密度。 |
| **`editorial`（出版级刊物 / 复盘）** | 战略复盘、经营分析、投研路演、研究白皮书 | 瑞士无框网格、暖纸与深墨高对比、Booktabs 数据图表、超大窄体数字 + 极细 1px 结构线。 |
| **`showcase`（先锋创意 / 发布会）** | 新品发布、技术大会、作品集、高冲击力演说 | 释放 HTML/CSS/SVG/3D 原生能力：真 CSS 3D 等轴叠层（`data-explode`）、液态棱镜光场、SVG 胶片噪点、竖排中文刊头、克莱因蓝撞色与电影转场。 |

- **企业级品牌采集与 5 大差异化母版（严禁千企一面）**：做 `enterprise` 演示时走 5 步采集链（详见 [references/enterprise-brands.md](references/enterprise-brands.md)）：
  1. 未指明公司时先轻问 1 轮（公司名 / 官网地址 / 现有 `.pptx` 模板或母版截图 / 通用母版）；
  2. 先查本机私有品牌库 `brand_kit.py --list-brands`（企业真实 Logo 存 `~/.agent-skills/data/ppt-authoring/brands/`，绝不提交进公开仓库）；
  3. 已知官网或查到官网 → 跑 `brand_kit.py --from-url <官网> --save <slug>`（内置旧版 TLS 容错 + Chrome CDP 渲染兜底，兼容国内老站与 SPA）自动抓取官标 SVG/PNG、主辅品牌色并匹配行业母版；若用户已有官方 `.pptx` 模板，既可用 `--from-pptx` 抽取品牌资产，也可直接走 `pptx_inject.py` **原位克隆企业母版 SlideMaster 填充内容**；
  4. 按企业行业匹配 **5 套独立母版原型**（`telecom-architect` 运营商/云工程、`light-tech-wave` AI 浅蓝光感、`consulting-executive` 金融咨询双线、`industrial-precision` 硬核工业、`gov-dignified` 政企红金），绝不套用单一通用壳子；
  5. 首次为新企业建档先出 1 张母版预览确认，确认后持久化至本机私有库供后续 0 秒复用。

## 3. 五维正交风格语法与中英分治排版

风格不是死板的固定模板表，而是 **5 个正交轴**自由组合，由 `assets/taste-library/`（24 套跨行业种子 + `.ppt-history.json` 0ms 防撞脸 + `--brand` WCAG AA 自动对比度护栏）驱动：

1. **基底材质 (Surface)**：暖纸、纯白棚、冷灰工程、浅雾自然 / 黑曜舞台、深海蓝、炭墨暗室、墨林深境
2. **色彩策略 (Chroma)**：单点强对比、品牌主色自动推导（保证正文字色对比度 ≥ 4.5:1）
3. **字阶声音 (Typography)**：遵循**中英分治原则**——中文演示默认 **1 个多字重中文字族**承担全部中文标题与正文（靠字号 2.5×+ 与字重 300/500/800 拉开层级），搭配可选的**拉丁/等宽展示数字体**（强制 `font-variant-numeric: tabular-nums`）用于大 KPI 与代码；仅刊物/人文主题可选配第 2 个中文展示衬线。硬禁 ≥ 3 个文本字族与静默系统字体回退（用 `type_audit.py` + `pdffonts` 守门）。
4. **版式语法 (Layout Grammar)**：瑞士网格、刊物不对称双栏、Bento 看板、巨幕焦点、工程蓝图框线
5. **视觉母题 (Visual Motif)**：极细刻度索引、左侧色脊、极克制径向光晕、点阵网格、取景器角标、刊物双线眉脚

## 4. 视觉品味与 HTML 原生想象力（`showcase` / `editorial` 适用，反平庸与卡片病）

PPT 本质是运行在浏览器里的 **HTML/CSS/SVG/3D 画布**，绝不能用 PowerPoint 的二维平庸思维来写：

- **打破千篇一律的“左字右图 + 卡片病”**：带边框卡片页不超过整套 20%；禁用白底圆角框 + 胶囊小标签 + 程序员三方框 SVG。
- **把字体做成空间雕塑**：大胆使用 **≥ 6× 极端字号张力**（`220–340px` 出血轮廓雕塑字 `-webkit-text-stroke`、竖排中文刊头 `writing-mode: vertical-rl`、真实展示字 `@font-face` 如得意黑/霞鹜文楷/Didot/DIN Condensed 与 `12–14px` 四角展签坐标形成强烈反差）。
- **释放 HTML 材质与三维能力**：善用 SVG 胶片噪点（`feTurbulence`）、多层体积折射光场、斜切蒙版（`clip-path: polygon(...)`）、`mix-blend-mode` 撞色交叠，以及**真 CSS 3D 等轴悬浮叠层**（`perspective` + `rotateX/rotateZ` + `data-explode` Z 轴立体展开）来表达系统分层与核心机制。
- **大胆的策展级配色**：摆脱沉闷灰蓝/安全米白，按题材启用高识别度撞色（如画廊克莱因蓝 `#0038FF` × 酸性绿 `#D2FF00`、京都漆黑 × 翡翠光效 × 朱砂印、液态极光暗场、包豪斯信号橙 `#FF4517` × 群青）。
- **电影级连贯动效**：优先使用 `data-reveal="curtain"`（基线裁切升起）、`"scale-blur"`（光学合焦）、`data-explode`（3D 叠层悬浮展开）、`data-transition="curtain|iris|zoom"`（电影跨页转场）与 `data-morph` 共享元素变形，演说态可叠加克制的 `.deck-float`/`.deck-spin-slow` 活态光场。

## 5. 防返工位置计算体系（3 层闭环）

解决自由排版“写完才发现溢出、反复手调坐标”的痛点：

1. **写前槽位预算（`slot_budget.py`）**：写 HTML 前按中英加权字宽（CJK=1.0, Latin=0.56）核对各槽位上限；**超载 > 15% 必须先拆页或削减文案，禁止硬塞**。
2. **12×8 语义 CSS Grid（告别手算 `top/left` 像素）**：页内结构用命名 Grid 区域与 flex 弹性流式排版，元素随内容自适应对齐；同一页面正文不少于 18px，内容带占有效高度 60–80%，连续内容页避免同构（用 `rhythm_check.py` 查节奏）。
3. **Chrome 单会话检测 + 确定性 Auto-Fit（`autofit_check.py`）**：在真实 `1600×900` Chrome 视口一次扫描溢出、截断、文字重叠、SVG 缺 `viewBox`、低于 18px 字号；对 **≤ 15% 轻度溢出**自动执行三阶无损收敛（微调间距 → 微调卡片内边距 → 正文微降 1–2px 且锁定 ≥ 18px 底线）并写回 CSS；**> 15% 溢出拒绝微缩，直接报精确像素/字数超载诊断**。

## 6. 四层连贯动效引擎（`web-runtime.js`）

所有动效均由纯函数 `window.__deck.seek(t)` 与统一 Apple Keynote `expo-out` 曲线驱动，天然兼容 **60fps 浏览器演说 + 确定性 MP4 录屏 + 静态 PDF/PPTX 无残留落定态**：

- **Layer 1 跨页共享元素平滑过渡（Magic Move）**：相邻两页给同一视觉角色标注相同 `data-morph="<id>"`，播放时自动执行 FLIP 位移/缩放平滑变形；导出 PPTX 时自动映射为 PowerPoint 原生 Morph（`!!actor-<id>` + `<p159:morph>` + 舞台外 `x=36cm` 幽灵退场）。
- **Layer 2 页内渐进讲解与镜头焦点**：`data-step="1..N"` 逐拍按空格/方向键揭示，`data-focus-group="<g>"` 自动聚光当前焦点并柔和压暗同组其余元素，`data-camera="cx cy scale"` 实现局部平滑推近与复原。
- **Layer 3 语义数据动效**：SVG 路径自绘 `data-draw="1"`、柱/条增长 `data-grow="y|x"`、核心 KPI 数字跳动 `data-count-to="42.5" data-prefix="+" data-suffix="%"`。
- **Layer 4 基础入场与现场演说控制台**：兼容 `data-reveal="fade|rise|wipe|curtain|scale-blur"`（`data-at`、`data-duration`）与 `data-tabs` 现场交互切换；支持 `<aside class="notes">` 演讲者提词备注，演说态按 **`P` 键打开双屏同步提词台**、**`O` 键全局缩略图总览跳页**、**`L` 键红点激光笔**；静态打印与 `?scroll` 模式自动落定至最终清晰态，绝不遗留半透明或位移遮挡。

## 7. 视觉素材与配图边界

- **优先内生图形与统一矢量图标**：数据图表优先使用内联 SVG 或带 `data-pptx-chart` 的原生数据图表；高频企业/技术/数据小图标直接用 `icons.py --get <name>`（52 枚离线 24×24 统一线宽矢量图标，零外部依赖、告别简笔画）；架构/拓扑使用 crisp 内联 SVG（必填 `viewBox`）或项目真实截图。
- **不代用户生图（硬约束）**、**配图只交接、不代生**：项目脚本绝不内置生图 API 或私自调用外部生图服务；需要照片级或定制插画位图时，按实际量取的图位写 `image-plan.json`，运行 `image_handoff.py --brief` 生成 `image-brief.md` 交由用户生成回填，或按非照片排印版式直接优雅交付（图位占位不写“待配图”等可见文字）。

## 8. 核心命令与多端交付

```bash
# 1) 空白方向：3 秒生成五维视觉选样板（单页多方案 PNG，看图定调）
python3 scripts/style_board.py --title "主题标题" --subtitle "副标题" \
  --points "论点一|论点二|论点三" --kpi "+42%|核心收益" \
  --out style-board.html --png style-board.png --json direction.json

# 2) 写前槽位预算 & 离线统一线宽矢量图标
python3 scripts/slot_budget.py --slot two_col_body --text "待排文案..."
python3 scripts/icons.py --get shield-check --size 24 --color "#0085CC"

# 3) 编译 HTML 播放器 + 单会话 Auto-Fit（含空间留白平衡指标）+ 字体/节奏/行动标题检查
python3 scripts/web_deck.py source.html -o deck.html
python3 scripts/autofit_check.py deck.html --autofit --write --json checks/autofit.json
python3 scripts/type_audit.py source.html --json checks/type-audit.json
python3 scripts/rhythm_check.py source.html --story-audit

# 4) 导出多端产物（分层原生可编辑 PPTX / 企业母版原位注入 / 存量 PPTX 局部改稿 / PDF / 截图）
python3 scripts/pptx_hybrid.py deck.html -o deck.pptx --theme-json direction.json
python3 scripts/pptx_inject.py --inspect company-template.pptx
python3 scripts/pptx_patch.py --dump existing.pptx --json
python3 scripts/soffice_safe.py deck.pptx --out-pdf checks/pptx-qa.pdf --png-dir checks/pptx-pages
python3 scripts/pdf.py deck.html -o deck.pdf
python3 scripts/shots.py deck.html --out-dir checks/html-pages --count N
```

- **分层高保真可编辑 PPTX 路线**：`pptx_hybrid.py` 在 Chrome CDP 中冻结动效，自动提取**原生可编辑文本框**、**原生 `<a:tbl>` 表格**、**原生 Excel 联动 `<c:chart>` 图表（`data-pptx-chart`）**、**原生演讲者备注（`<aside class="notes">`）**与 Morph 标记；隐藏原生对象后抓取 2× 纯净底图（零重影、保住复杂光场/SVG），再叠加全部原生 PowerPoint 对象并通过 `pptx_validate.py`（清理 ZIP 目录项 + 回写 `theme1.xml` + OOXML 结构验真）。
- **企业原版母版与存量改稿路线**：需要严格遵守公司官方 `.pptx` 模板时用 `pptx_inject.py` 直接在原母版上克隆填充；需要修改同事发来的旧 `.pptx` 时用 `pptx_patch.py`（`--dump` / `--patch`）保留格式修改文字、表格、图表数据、配色与备注，零破坏其余页面。
- **交付前真实目检**：导出 PPTX 后通过 `soffice_safe.py` 转 PNG，导出 HTML/PDF 后通过 `shots.py` / `pdftoppm` 真实查看关键页截图与 `pdffonts` 字体嵌入，确认零溢出、零重叠、零文字截断与零系统字体意外回退后再交付。

## 进阶参考

- 自由 HTML 与播放器契约：[references/web-composition.md](references/web-composition.md)
- 排印、色彩与字体接入：[references/typography-and-space.md](references/typography-and-space.md)、[references/color.md](references/color.md)、[references/fonts.md](references/fonts.md)
- 动效编排与录屏：[references/animation.md](references/animation.md)
- 配图交接规范：[references/images.md](references/images.md)
- 交付格式与结构化 spec 兼容管线：[references/delivery-formats.md](references/delivery-formats.md)、[references/pipeline.md](references/pipeline.md)
