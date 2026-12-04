---
name: ppt-authoring
license: MIT
description: >-
  制作与修改 PowerPoint（.pptx）演示文稿的完整规范流程（pptx-studio）：前置环境检查、需求澄清、素材梳理、风格确定与 HTML 样例、规格锁定（style.json）、原型网格试做确认、pptxgenjs 全量制作与三层质检。
  触发：做 PPT、幻灯片、演示稿、路演稿、汇报稿、生成或修改 .pptx 文件。
  不适用于 A4/Letter 文档报告、简历与 PDF 表单（用 pdf-authoring），或单张架构图/流程图（用 diagram-authoring）。
compatibility: Requires Node.js 18+ (pptxgenjs, react-icons, sharp), Python 3.10+ (python-pptx, Pillow, lxml), LibreOffice (soffice) and Poppler (pdftoppm) for visual QA.
---

# PPT 制作流程（pptx-studio）

## 0. 路由与范围

- **默认路径（新稿 / 未指定格式）**：全程使用 `pptxgenjs`（`style.json` + `content.json` + `scripts/build.js`）生成 `.pptx`。
- **可选 Slides Artifact 分支**：若当前宿主提供 Slides 类 artifact 且用户未明确要求 `.pptx`，阶段一至五照常，阶段六至七由该 artifact 承担；视觉层质检（第 10.2 节）仍然要做。
- **编辑已有 `.pptx`**：只改现有文件时跳过风格阶段，用 `scripts/pptx_patch.py` 局部修改，改完必须跑第 10 节质检：

  ```bash
  python3 scripts/pptx_patch.py --dump existing.pptx --json
  python3 scripts/pptx_patch.py --patch edits.json existing.pptx -o updated.pptx
  ```

  操作类型见 [版式系统与构建规范](references/layout-and-build.md) 第 7 节。
- **硬禁用**：不使用母版、主题、版式（layout）与 section；公共 pptx skill 的 Structured decks、`applyTheme`、`defineSlideMaster` 一律不用。

## 1. 前置检查

```bash
python3 scripts/check_env.py --vision-out vision-check.png --json
```

- 用读图能力查看 `vision-check.png`。能准确读出 `VISION-OK-7319`：告知用户「模型支持图像查看，开始制作」。
- **读不出、无图或 LibreOffice 缺失：不要停工。** 明确告知视觉层将降级，交付时不得宣称视觉通过。请用户稍后导出 PNG 补做，或接受「测量层 + 结构校验」。Python 依赖缺失才停止并给出 `pip install -r requirements.txt`；新稿还缺 Node 时给出 `npm install`。
- 中文字体按 `check_env.py` 的 `recommended_font` 写入 `style.json`（macOS 优先 `PingFang SC`，不要默认写环境里没有的 `Microsoft YaHei`）。

## 2. 阶段一：需求澄清（可快进）

**快路径**：用户一次给齐必须项（含可用素材或完整大纲），并已指定风格或明确「你定」→ 不再追问、跳过 HTML 样例，用附录 A 默认方向锁定 `style.json`，直接试做。

**快路径判定**只看这四项：用途、受众、素材（本地文件或完整大纲）、风格（已指定或明确「你定」）。场合、页数/时长、核心信息可从材料推断，写入确认清单即可，不要为此再追问一轮。

否则每轮最多 5 个问题，最多两轮。快路径四项缺失不得进入素材大纲；可默认项缺失则采用默认值并列入确认清单。

- **必须项**：用途、受众与熟悉度、场合（现场少字 / 阅读版）、页数或时长（现场约 1.5–2 分钟/页）、一句话核心信息、素材（本地文件直接读，网址先抓取再读）。
- **可默认项**：简体中文；标题加粗；16:9 `LAYOUT_WIDE`（13.33 × 7.5 英寸）；页数按时长估算。
- **可选项**：必须沿用的色值或字体名（不收母版/模板文件）；风格参考（网址或截图）。

## 3. 阶段二：素材梳理与内容大纲

1. 读完全部素材。
2. 输出逐页大纲：每页一个核心信息、唯一版式原型（第 6 节）、所需图表或图片。
3. 数据页必须标来源；缺数据就向用户要，**严禁编造数字**。
4. 大纲经用户确认后进入风格阶段；快路径下把大纲与试做一并交给用户看。

## 4. 阶段三–四：风格与样例

- **已有明确风格/参考**：复述并确认；模板网址或截图只提取版式语法、字体、配色与母题，**绝不复制其中图片、字体文件或模板元素**。
- **无明确风格**：从 [风格目录与模板参考](references/styles-and-fonts.md) 推荐 3 个风格；可附 1–2 个当场复验可访问的模板站（附录 B）。请用户选 1 个。
- **HTML 样例（仅配色未定时做）**：
  - 已选风格、未定配色：1 个风格 × 3 套配色，同一 HTML，4 张代表页（封面、要点、数据、对比/引言），用真实主题，禁用 lorem。
  - 风格也未选：最多 3 个风格，每个 1 套默认配色（不要 3×3）。
  - PPT 可复现：只用安全字体；禁用渐变、模糊阴影、毛玻璃、网络字体。
- 风格与配色都已定：跳过 HTML，直接写 `style.json`。

## 5. 阶段五：锁定规格（style.json）

写入项目目录 `style.json`（唯一风格真源）。此后颜色与字体只从该文件读。锁定后改风格必须说明影响并经用户确认。

- 字段 Schema 见 [版式系统与构建规范](references/layout-and-build.md)。

## 6. 阶段六：原型 + 网格

基于 12 列网格与 12 个原型（`cover` / `section` / `statement` / `points` / `split` / `stats` / `chart` / `compare` / `process` / `table` / `quote` / `closing`）。`content.json` 每页只选一个原型并填槽位：

```bash
node scripts/build.js --style style.json --content content.json --out deck.pptx
```

改版式时换原型或改槽位，不手改坐标；原型不够先扩 `scripts/build.js`。超限条目不要截断，应拆页（脚本会报错）。槽位表与硬规则见 [版式系统与构建规范](references/layout-and-build.md)。

## 7. 阶段七：试做与确认

1. 试做 4–6 页（稿件更短则全做），覆盖封面、要点、数据、最难页、结尾。
2. 跑第 10 节质检。有渲染图则发给用户；无图则发测量层报告并标明视觉待补，不得假装已看过版式。
3. 反馈分层：美感 → `style.json`；某类版式 → 对应原型；单页内容 → `content.json`。

## 8. 阶段八：全量制作

补全 `content.json` 批量构建，跑通第 10 节，交付 `.pptx`（按需附 PDF）、`style.json` 与 `content.json`。

## 10. 三层质检（缺一不可；无图不得下视觉结论）

清单与报告格式见 [三层质检协议](references/qa-protocol.md)。

```bash
python3 scripts/measure_pptx.py deck.pptx --json qa/measure.json
python3 scripts/office/soffice.py deck.pptx --out-pdf qa/deck.pdf --png-dir qa/pages --dpi 200 --quadrants
python3 scripts/slide_text.py deck.pptx
python3 scripts/office/validate.py deck.pptx
```

- 测量层错误必须为 0 才能进入视觉层。
- 无法本地渲染时请用户导出 PNG；**没看到图就不报告视觉结论**，可先交付测量层 + 结构校验并标明视觉待补。
- 新稿修复只改 `content.json` / `style.json` / `build.js`，不手改 `.pptx` XML。存量编辑走 `pptx_patch.py`。

## 11. 退出与禁止事项

四项同时满足才算完成：测量层 0 错误；视觉层 10 项全页通过（或已书面降级并经用户接受）；最终校验通过；用户确认全量结果。

- **严禁**：母版/主题/layout/section；推荐未验证模板网址；复制模板素材；风格未定时做正式页（快路径除外）；试做确认前做全量页；静默改已锁风格；未看图下视觉结论；编造数据；超限条目静默截断。
- **pptxgenjs 易错点**（完整列表见构建规范）：颜色 6 位 hex 不带 `#`；阴影 `offset >= 0`；列表用 `bullet: true`；堆叠柱图 `dataLabelPosition` 不用 `outEnd`；字距用 `charSpacing`；每个非占位 `addText` 设 `isTextBox: true`；每文件只 `new PptxGenJS()` 一次。
