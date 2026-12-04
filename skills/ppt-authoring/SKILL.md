---
name: ppt-authoring
license: MIT
description: >-
  把材料做成 16:9 演示文稿，支持视觉选样、HTML、可编辑 PPTX、演示 PDF、PNG 和录屏。
  触发：做 PPT、做路演或汇报 Deck、改现有幻灯片。
  不适用于 A4/Letter 报告、简历、PDF 表单和拆并页（用 pdf-authoring），或单张架构图及流程图（用 diagram-authoring）。
compatibility: Requires Python 3.10+ and Chrome/Chromium; editable PPTX needs python-pptx/lxml/websockets and LibreOffice for QA.
---

# 演示文稿制作（ppt-authoring v3）

新稿默认从真实材料做 HTML 放映版。先把视觉主线、构图和动效（如适用）做进浏览器，再按用途交付。普通「做 PPT」交可编辑 PPTX，明确指定 HTML、PDF 或多种格式时按指定交付。

## 按现有输入选路线

| 输入 | 制作与验收 |
| --- | --- |
| 新稿、已有自由 HTML | 用 `web_deck.py` 编译并播放，核对视觉、几何与资源。以查验后的 HTML 导出可编辑 PPTX，`pptx_hybrid.py` 保留文本框、支持的表格与图表、演讲者备注，复杂背景和图形作为底图。 |
| 已有 `deck.spec.json`、`resolved` 或明确要求结构化 spec | 沿用 [结构化兼容管线](references/pipeline.md) 和 [样式与规格契约](references/style-architecture.md)，用 `pptx_native.py` 读取结构化 HTML 或 resolved。 |
| 用户给出现有 PPTX，只改其中的内容 | 用 `pptx_patch.py --dump` 定位，`--patch` 生成修订稿。按同样的页数、母版和修改范围验收。 |
| 提供官方 PPTX 模板且要求保留原母版 | 先 `pptx_inject.py --inspect` 查看可用布局与占位符，再在副本里填充。HTML 路线需要复用品牌元素时，可用 `brand_kit.py --from-pptx` 提取。 |

导出格式、可编辑边界和回读命令见 [交付格式与验收](references/delivery-formats.md)。

## 开始制作前先判断是否需要交互

- **先用文字确认视觉主题和配色。** 新稿或整套换风格时，根据材料提出具体方向，写清主视觉、明暗、底色和强调色。可附已有参考。只问本次还未定的部分，等用户明确确认后再生成项目样页、配图或风格板。等待期间可梳理事实和页序。
- **方向确认后，再做同风格的多个版本。** 默认做 2–3 套可比的 HTML 样页，使用同一主题、色板和真实内容，比较构图、图文关系、排印层级或动效节奏。以同一开场或难页对照，等用户选定具体版本再铺全稿。用户明确指定样页数量或比较维度时，按其要求。见 [确认与选样](references/style-evidence.md)。
- **沿用当前项目已明确的决定。** 用户已选好的主题、配色和样页直接沿用。已指定官方母版并要求沿用时，依据其视觉规范。仅给公司名、Logo 或参考素材时，仍需确认尚未指定的部分。明确委托自主定调或指定直接交付时可自行试排、选择和复核。局部改稿按现有风格继续。
- 从观众要做的决定倒推页序，保留结论、事实和来源。所有候选使用可核实内容。见 [材料与页序](references/planning.md)、[设计记录](references/refined-workflow.md)。
- 按 [视觉设计](references/visual-language.md) 和 [排印](references/typography-and-space.md) 判断场景。项目有既定品牌或母版时沿用相应资产，见 [企业品牌](references/enterprise-brands.md)。
- 图表和图解使用真实数据或经核实的关系。新增位图由用户生成或提供，作者按 [配图交接](references/images.md) 量实际图位并交 brief，同时继续可独立完成的制作。已有素材和原生图形按用途选择。必要素材暂缺的页面作为待回填稿。

## 先做好 HTML 放映版

1. **用真实内容找视觉主线。** 先定观众要记住什么，再试排开场、最难讲的一页和跨页接续。各页按内容选择主体、尺度和阅读顺序。共同的排印、颜色角色或图像处理能把全套连起来，具体构图随页面任务变化。
2. **一起审配图和配色。** 用真实图位看主体、构图、光线或材质、裁切和文字落点。解释图按实际关系选媒介，主视觉可由摄影、插画、排印或空间场景承担。先处理大面积底色与图像的关系，再定强调色，在密集表格或图表页复核。见 [配图验收](references/images.md#先审图再审图文关系) 与 [配色](references/color.md)。
3. **按表达需要选动效和工具。** 用运动讲清过程、空间或阅读顺序，保留足够的落定阅读时间。CSS/SVG 适合简单效果，GSAP 适合编排时间轴，Three.js 适合真正需要空间组织的页面。视觉母题、工具和动效力度按当前题材决定。见 [播放与动效](references/animation.md)。
4. **先实际播放，再导出编辑稿。** 确认方向后用 `web_delivery.py review --pilot` 复核候选，局部原稿修订按改动范围复核。完整稿用同一工具收集逐页截图和问题，修掉必处理项，检查播放中间态、落定、重播和减弱动画，再用 `release` 核对当前版本并按用途交付。可编辑对象有硬要求时先试导难页。回读实际目标应用，记录验证范围。参见 [交付流程与构图样例](references/delivery-formats.md)。

## 新稿常用命令

命令在 skill 目录运行。项目源 HTML 和编译产物放在同一个目录，保留相对素材路径。

```bash
# 主题、配色经确认后，对每个同风格候选重复运行
python3 scripts/web_deck.py preview/A/source.html -o preview/A/deck.html
python3 scripts/web_delivery.py review preview/A/deck.html --pilot --out-dir preview/A/checks

# 选定样页版本后制作整套，沿用已确认的样式与色板
python3 scripts/web_deck.py source.html -o deck.html --theme-json direction.json
python3 scripts/autofit_check.py deck.html --autofit --write --json checks/autofit.json
python3 scripts/web_delivery.py review deck.html --out-dir checks --theme-json direction.json
# 打开生成的 index.html 与放映版，修复后重跑 review；使用最新报告路径、ID 和实际复核记录执行 release
```

- 候选与全稿共用确认后的主题 CSS 或同一份 `direction.json`，使用 CSS 时省略 `--theme-json`。企业母版注入与存量 PPTX 改稿走各自工具。宿主安装副本存疑时，用 `web_delivery.py version --against <该宿主实际加载的技能目录>` 比对整套资源。
- 用 [HTML 源文件契约](references/web-composition.md) 定义页码、观看模式和动效。要检查长文案容量，可用 `slot_budget.py` 估算。在源文件解决重度溢出，Auto-Fit 只修轻度溢出，写回对象是本次编译产物，源文件改动后重新编译、复测。
- 最终查看关键页大图与全套缩略图，检查页序、文字、图表、图片和字体。PPTX 用目标 PowerPoint 或可用的 LibreOffice 转图回读，并说明实际验证范围。需要视频、PDF 或截图时按 [交付参考](references/delivery-formats.md) 选择命令。
- 默认改相关页面及产物。明确要求全新重做时再按 [版本隔离](references/version-reset.md) 建新版本。正式分阶段评审按 [阶段检查表](references/stage-gates.md) 记录。
