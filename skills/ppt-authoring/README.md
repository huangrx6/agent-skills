# ppt-authoring · 演示文稿制作

面向 16:9 演示文稿的 Agent Skill（v3）：将材料高效转化为设计感强、动效连贯的 HTML 演示文稿，并高保真导出原生可编辑 `.pptx`（含 PowerPoint Morph 映射与 OOXML 验真）、16:9 演示 `.pdf`、逐页 PNG 或录屏视频。

> 需要 A4/Letter 报告、白皮书、简历、连续滚动长图 PDF 或处理/填写现有 PDF？请使用兄弟技能 [`pdf-authoring`](../pdf-authoring/README.md)。

## 核心能力（v3 升级）

1. **先确认主题与配色，再做样页对照**：用真实内容制作同一视觉方向下的多个 HTML 版本。以构图、图文关系、排印或动效的差异供用户选择，确认版本后制作整套。
2. **排版与回读**：用 `slot_budget.py` 估算容量，在 HTML 实测轻度溢出。Auto-Fit 写回后用 `web_delivery.py review` 收集截图、布局检查和设计信号。正式交付前用 `release` 核对复核证据和本地资源是否仍对应当前稿件。
3. **四层连贯动效引擎（`web-runtime.js`）**：跨页 FLIP Magic Move（`data-morph`）、页内渐进讲解/聚光灯/镜头推近（`data-step` / `data-focus-group` / `data-camera`）、语义数据动效（`data-draw` / `data-grow` / `data-count-to`）与统一 Keynote `expo-out` 曲线，全部由纯函数 `seek(t)` 驱动。
4. **混合高保真可编辑 PPTX + OOXML 守卫**：`pptx_hybrid.py` 提取 DOM 精准文本框并抓取 2× 无字纯净底图，叠加原生可编辑文本框与 PowerPoint Morph（`!!actor-*` + `<p159:morph>`），再经 `pptx_validate.py`（ZIP 目录清理 + `theme1.xml` 回写 + OOXML 结构验真）与 `soffice_safe.py` 安全视觉验收。

## 环境与依赖

- Python 3.10+、本地 Chrome / Chromium（通过 CDP 驱动，无需 Playwright）
- 可编辑 PPTX 与验真：`python-pptx`、`lxml`、`Pillow`、`websockets`（详见 `requirements.txt`）；PPTX 视觉转图需 LibreOffice (`soffice`) + Poppler (`pdftoppm`, `pdfinfo`, `pdffonts`)。

```bash
python3 skills/ppt-authoring/scripts/browser.py --doctor
```

## 快速上手

新稿按 [确认与选样](references/style-evidence.md) 先确认视觉主题和配色，再做多个同风格的 [HTML 放映样页](SKILL.md#先做好-html-放映版)，选定后扩展并交付。已有 spec、存量 PPTX 和官方 PPTX 模板按 [制作入口](SKILL.md#按现有输入选路线) 处理。

```bash
# 1. 用户确认主题和配色后，对每个同风格候选运行
python3 skills/ppt-authoring/scripts/web_deck.py preview/A/source.html -o preview/A/deck.html
python3 skills/ppt-authoring/scripts/web_delivery.py review preview/A/deck.html --pilot --out-dir preview/A/checks

# 2. 用户选定具体样页后扩到全稿
python3 skills/ppt-authoring/scripts/web_deck.py source.html -o deck.html --theme-json direction.json
python3 skills/ppt-authoring/scripts/autofit_check.py deck.html --autofit --write
python3 skills/ppt-authoring/scripts/web_delivery.py review deck.html --out-dir checks --theme-json direction.json

# 3. 查看实际放映和复核截图，使用工具输出的报告路径和 ID
python3 skills/ppt-authoring/scripts/web_delivery.py release deck.html \
  --report checks/review-REVIEW_ID/review.json --reviewed REVIEW_ID \
  --review-note "关键页在目标尺寸下已复看，表格和标签可读" --pptx deck.pptx
python3 skills/ppt-authoring/scripts/soffice_safe.py deck.pptx --out-pdf qa.pdf --png-dir qa-pages
```

样页、试导、素材回填和其他格式见 [交付格式与验收](references/delivery-formats.md)。

## 维护与借鉴

本技能的自由 HTML 路线、五维风格系统、混合保真 PPTX 与四层动效架构融合了开源社区多项优秀实践（包括 `anthropics/skills`、`iOfficeAI/OfficeCLI`、`chuspeeism/dashi-ppt-skill`、`zarazhangrui/frontend-slides`、`hugohe3/ppt-master`、`Leonxlnx/taste-skill` 等）；布局计算取舍另见 [references/layout-technology.md](references/layout-technology.md)。
