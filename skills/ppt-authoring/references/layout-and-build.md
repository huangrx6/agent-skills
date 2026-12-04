# 版式系统、规格锁定与构建规范

## 1. style.json 唯一风格规格

阶段五锁定后写入 `style.json`，此后全稿所有颜色与字体必须从该文件读取，禁止在页面代码中硬编码色值。

```json
{
  "name": "商务稳重 · 方案 A",
  "size": { "layout": "LAYOUT_WIDE", "width": 13.333, "height": 7.5 },
  "grid": {
    "columns": 12,
    "marginX": 0.6,
    "marginTop": 0.5,
    "gutter": 0.3,
    "header": { "y": 0.5, "h": 1.0 },
    "body": { "y": 1.8, "h": 4.8 },
    "footer": { "y": 6.8, "h": 0.3 }
  },
  "fonts": {
    "title": "Microsoft YaHei",
    "body": "Microsoft YaHei",
    "zh": "Microsoft YaHei",
    "latin": "Calibri"
  },
  "colors": {
    "bg": "FFFFFF",
    "surface": "F4F6F9",
    "border": "DCE3EC",
    "text": "1F2937",
    "muted": "64748B",
    "primary": "1B365D",
    "secondary": "3B6EA5",
    "accent": "D97706",
    "weights": { "primary": "65%", "secondary": "25%", "accent": "10%" }
  },
  "motif": "圆形图标底：每个要点与指标模块左上配纯色圆形图标底托",
  "rules": {
    "titleAlign": "left",
    "titleSize": 36,
    "coverTitleSize": 44,
    "bodySize": 15,
    "captionSize": 11,
    "cardRadius": 0.12
  }
}
```

> 所有颜色必须为 **6 位 hex 且不带 `#`**（如 `1B365D`），`build.js` 也会自动剥离意外传入的 `#` 并拒绝非 6 位色值。

> `fonts.title` / `fonts.body` 必须是 `check_env.py` 报告的 `recommended_font`（或同家族）。下面 JSON 里的 `Microsoft YaHei` 只是 Windows 示例；macOS 应写成 `PingFang SC`，Linux 写成 `Noto Sans CJK SC`。不要照抄环境里没有的字体名。

## 2. 12 列网格与 12 个版式原型

网格总宽 `13.333"`，左右边距各 `0.6"`，可用宽 `12.133"`，12 列、列间距 `0.3"`。`content.json` 每页选且只选一个原型并填写槽位：

| 原型 (`prototype`) | 适用场景 | 核心槽位 (`slots`) |
| --- | --- | --- |
| `cover` | 封面 | `title`, `subtitle`, `meta`, `eyebrow`（可选）, `image`（可选） |
| `section` | 章节过渡页 | `number`, `title`, `subtitle` |
| `statement` | 一句大字结论 | `title`（或章节眉）, `statement`, `supporting`, `source` |
| `points` | 3–4 张要点卡片 | `title`, `items[]`（每项含 `icon`、`heading`、`body`）, `source` |
| `split` | 左文右图 / 左图右文 | `title`, `imageSide`（`left`/`right`）, `bullets[]` 或 `body`, `image`（路径）或 `visualNote`, `source` |
| `stats` | 2–4 个大数字指标 | `title`, `metrics[]`（每项含 `value`、`label`、`detail`、`icon`）, `source` |
| `chart` | 原生图表 + 旁注 | `title`, `chartType`（`bar`/`col`/`line`/`pie`/`doughnut`）, `categories[]`, `series[]`, `stacked`, `takeaways[]`, `source` |
| `compare` | 2–3 列对比 | `title`, `columns[]`（每项含 `heading`、`tag`、`points[]`、`highlight`）, `source` |
| `process` | 3–6 步流程/时间线 | `title`, `steps[]`（每项含 `step`、`heading`、`detail`）, `source` |
| `table` | 数据表格（>8 行拆页） | `title`, `headers[]`, `rows[][]`, `note`, `source` |
| `quote` | 引言 | `quote`, `author`, `role` |
| `closing` | 结尾与下一步 | `title`, `subtitle`, `nextSteps[]`, `contact` |

## 3. 设计硬规则

1. **禁止手写坐标**：页面只写原型名与槽位内容；原型不足时先在 `scripts/build.js` 新增原型再调用。
2. **标题一致**：同类内容页的标题 `x/y`、字号（≥ 36pt）、对齐方式完全一致。
3. **正文左对齐**：仅封面/章节/引言/大字结论标题可居中，其余正文与卡片内容一律左对齐。
4. **视觉元素必选**：除 `quote` 与 `closing` 外，每页必须包含图、图表、图标、大数字或结构形状之一。
5. **信息密度**：每页只讲一个核心信息，要点不超过 6 条；表格超过 8 行必须拆页。
6. **禁止低质装饰**：不使用标题下划线、装饰色条、单边边框与渐变填充；不默认使用暖米色背景。
7. **图标管线**：使用 `scripts/render_icon.mjs` 将 `react-icons`（如 `fa/FaRocket`, `md/MdAnalytics`, `hi/HiCheckCircle`）渲染为 SVG 并经 `sharp` 转为 ≥ 256px PNG 再 `addImage`。

## 4. pptxgenjs 易错点防线

- 颜色只写 6 位 hex，不带 `#`，不用 8 位 RGBA。
- 阴影 `offset` 必须 `>= 0`（禁止负偏移），且本流程默认不使用模糊阴影。
- 列表用 `bullet: true`，禁止手写 `•` 字符。
- 堆叠柱图（`barGrouping: "stacked"`）的 `dataLabelPosition` 不使用 `outEnd`（改用 `ctr`）。
- 字距使用 `charSpacing`（`letterSpacing` 会被 pptxgenjs 静默忽略）。
- 禁止渐变填充。
- 每个不带 placeholder 的 `addText` 均设置 `isTextBox: true`。
- 需要与形状边缘对齐的文本框设置 `margin: 0`。
- 每个输出文件只创建一个 `new PptxGenJS()` 实例；禁止调用 `defineSlideMaster`、`applyTheme` 或 `addSection`。

## 5. 构建命令

```bash
# 单独渲染图标（可选，build.js 也会自动调用）
node skills/ppt-authoring/scripts/render_icon.mjs --icon fa/FaChartLine --color 1B365D --size 256 --out icons/chart.png

# 按 style.json + content.json 生成 .pptx
node skills/ppt-authoring/scripts/build.js \
  --style style.json \
  --content content.json \
  --out deck.pptx \
  --icon-cache .icon-cache
```

## 6. content.json 最小示例

```json
{
  "title": "季度业务回顾",
  "author": "示例团队",
  "slides": [
    {
      "prototype": "cover",
      "slots": {
        "eyebrow": "FY2026 Q4",
        "title": "把增长做成可讲的故事",
        "subtitle": "核心指标、卡点与下一季度动作",
        "meta": "内部评审 · 20 分钟"
      }
    },
    {
      "prototype": "points",
      "slots": {
        "title": "三件必须先讲清楚的事",
        "source": "经营分析会纪要",
        "items": [
          {"icon": "fa/FaChartLine", "heading": "增长仍在", "body": "收入同比 +18%，但新客贡献下降。"},
          {"icon": "fa/FaUsers", "heading": "结构在变", "body": "老客复购撑住了盘子，渠道效率走弱。"},
          {"icon": "fa/FaFlag", "heading": "下一季只攻一点", "body": "把预算集中到转化最高的两条路径。"}
        ]
      }
    }
  ]
}
```

每页只写 `prototype` + `slots`。图片路径相对 `content.json` 所在目录或使用绝对路径。超限条目（如 `points` > 4、`table` > 8 行）会直接报错，需拆页，禁止静默截断。

## 7. 存量 .pptx 补丁（`pptx_patch.py`）

只用于编辑已有文件。先 dump 再写 ops：

```json
{
  "ops": [
    {"op": "set_text", "slide": 1, "shape_name": "Title 1", "text": "新标题"},
    {"op": "replace_text", "old": "2025", "new": "2026"},
    {"op": "set_table_cell", "slide": 4, "shape_id": 8, "row": 1, "col": 2, "text": "18%"},
    {"op": "update_chart", "slide": 5, "shape_id": 12, "categories": ["Q1", "Q2"], "series": [{"name": "收入", "values": [12, 18]}]},
    {"op": "set_notes", "slide": 1, "text": "先讲结论，再翻数据页。"},
    {"op": "recolor", "from": "1B365D", "to": "0F766E"},
    {"op": "move_resize", "slide": 2, "shape_id": 4, "left_in": 0.6, "top_in": 1.8, "width_in": 5.8, "height_in": 4.5},
    {"op": "delete_slides", "slides": [9, 10]}
  ]
}
```

定位形状可用 `shape_id`、`shape_name` 或 `contains`（文本包含）。校验按相对原文件的新增错误失败，不因原文件既有 OOXML 问题整单拒绝。
