# ppt-authoring · 演示文稿制作

面向 16:9 演示文稿的 Agent Skill（v3）：将材料高效转化为设计感强、动效连贯的 HTML 演示文稿，并高保真导出原生可编辑 `.pptx`（含 PowerPoint Morph 映射与 OOXML 验真）、16:9 演示 `.pdf`、逐页 PNG 或录屏视频。

> 需要 A4/Letter 报告、白皮书、简历、连续滚动长图 PDF 或处理/填写现有 PDF？请使用兄弟技能 [`pdf-authoring`](../pdf-authoring/README.md)。

## 核心能力（v3 升级）

1. **单页多方案视觉选样板（`style_board.py`）+ 五维正交风格库（`taste_deal.py`）**：空白方向用用户真实标题 + 1 块内容一次生成 2–3 套风格并排 PNG 看图定调；支持 5 维自由组合、24 套跨行业种子、`.ppt-history.json` 防撞脸与 `--brand "#HEX"` 自动对比度推导。
2. **防返工排版闭环**：写前 `slot_budget.py` 中英加权槽位预算 → 12×8 CSS Grid 语义排版 → `autofit_check.py` Chrome 单会话检测与 ≤15% 无损 Auto-Fit 收敛阶梯。
3. **四层连贯动效引擎（`web-runtime.js`）**：跨页 FLIP Magic Move（`data-morph`）、页内渐进讲解/聚光灯/镜头推近（`data-step` / `data-focus-group` / `data-camera`）、语义数据动效（`data-draw` / `data-grow` / `data-count-to`）与统一 Keynote `expo-out` 曲线，全部由纯函数 `seek(t)` 驱动。
4. **混合高保真可编辑 PPTX + OOXML 守卫**：`pptx_hybrid.py` 提取 DOM 精准文本框并抓取 2× 无字纯净底图，叠加原生可编辑文本框与 PowerPoint Morph（`!!actor-*` + `<p159:morph>`），再经 `pptx_validate.py`（ZIP 目录清理 + `theme1.xml` 回写 + OOXML 结构验真）与 `soffice_safe.py` 安全视觉验收。

## 环境与依赖

- Python 3.10+、本地 Chrome / Chromium（通过 CDP 驱动，无需 Playwright）
- 可编辑 PPTX 与验真：`python-pptx`、`lxml`、`Pillow`、`websockets`（详见 `requirements.txt`）；PPTX 视觉转图需 LibreOffice (`soffice`) + Poppler (`pdftoppm`, `pdfinfo`, `pdffonts`)。

```bash
python3 skills/ppt-authoring/scripts/browser.py --doctor
```

## 快速上手

```bash
# 1. 生成单页三方案视觉选样板
python3 skills/ppt-authoring/scripts/style_board.py \
  --title "AI Agent 工程架构演进" --subtitle "2026 Q3 复盘" \
  --out style-board.html --png style-board.png --json direction.json

# 2. 编译 HTML 并执行单会话 Auto-Fit 检查
python3 skills/ppt-authoring/scripts/web_deck.py source.html -o deck.html
python3 skills/ppt-authoring/scripts/autofit_check.py deck.html --autofit --write

# 3. 导出原生可编辑 PPTX 并转图验真
python3 skills/ppt-authoring/scripts/pptx_hybrid.py deck.html -o deck.pptx --theme-json direction.json
python3 skills/ppt-authoring/scripts/soffice_safe.py deck.pptx --out-pdf qa.pdf --png-dir qa-pages
```

## 维护与借鉴

本技能的自由 HTML 路线、五维风格系统、混合保真 PPTX 与四层动效架构融合了开源社区多项优秀实践（包括 `anthropics/skills`、`iOfficeAI/OfficeCLI`、`chuspeeism/dashi-ppt-skill`、`zarazhangrui/frontend-slides`、`hugohe3/ppt-master`、`Leonxlnx/taste-skill` 等）；布局计算取舍另见 [references/layout-technology.md](references/layout-technology.md)。
