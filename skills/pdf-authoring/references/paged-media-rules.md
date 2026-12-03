# Paged Media CSS 排版规范（Track 1 & Track 3）

## 1. `@page` 与页眉页脚

- 明确纸张与页边距：`@page { size: A4 portrait; margin: 18mm 18mm 20mm 18mm; }`。
- 封面/首页去掉顶部重复跑眉：`@page :first { @top-left { content: none; } }`。
- 使用 `string-set` 驱动活页眉，使用 `counter(page) " / " counter(pages)` 输出等宽页码。

## 2. 防断页与防孤寡行

- 所有标题（`h1–h4`）必须声明 `break-after: avoid; page-break-after: avoid;`，杜绝标题落单在页底。
- 正文段落声明 `orphans: 3; widows: 3;`。
- 表格长跨页时加 `thead { display: table-header-group; }` 与 `tr { break-inside: avoid; }`，确保每页自动重复表头。
- 关键卡片、Callout、KPI 条、代码块声明 `break-inside: avoid;`；但**不要**把超长容器整体设 `break-inside: avoid`，否则会逼出大块空白页。

## 3. 中英混排与数字

- 中文正文推荐 `9.5pt–10.5pt`，行高 `1.55–1.68`；表格与数字列一律使用 `font-variant-numeric: tabular-nums;`。
- 禁止在正文里使用 `U+2011`（不换行连字符）——部分中文字体缺该字形会变成豆腐块。
- WeasyPrint 下如引入本地 `.otf` CID-CFF 中文字体，`render_weasy.py` 会自动经 `font_compat.py` 转为 `.ttf` 缓存，避免 macOS 预览空白字形。

## 4. WeasyPrint vs Chrome CDP 取舍

- 需要精准运行页眉页脚（`@top-left` / `@bottom-right`）、目录页码、`@page :first`、轻量确定性分页 → **Track 1 (WeasyPrint)**。
- 需要连续无分页单页滚动 PDF（`onepage`）、复杂 CSS Grid/Flex 现代网页屏显还原、或当前环境无 WeasyPrint → **Track 3 (Chrome CDP)**。
