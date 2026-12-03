# Typst 0.15+ 离线速查（Track 2）

当环境已安装 `typst` CLI 且文档属于强公式学术论文、技术规范或百页长书时，优先选用 Track 2。

## 1. 页面与中文字体基线

```typst
#set page(paper: "a4", margin: (x: 18mm, y: 20mm), numbering: "1 / 1")
#set text(font: ("Noto Sans CJK SC", "PingFang SC", "Songti SC"), size: 10pt, lang: "zh")
#set par(leading: 0.72em, justify: true)
#show heading: set block(sticky: true) // 防孤立标题
```

## 2. 常用构造

- **表格**：`#table(columns: (1fr, 2fr, auto), inset: 6pt, stroke: 0.5pt + luma(210), table.header[*指标*][*说明*][*结果*], ...)`
- **数学公式**：行内 `$E = m c^2$`，块级 `$ sum_(i=1)^n x_i / n $`
- **交叉引用**：标题后加 `<sec-arch>`，正文用 `@sec-arch` 自动生成编号引用。
- **动态探针（避免猜 API）**：不确定函数签名时先跑 `typst eval 'repr(table)'`，格式化代码用 `typstyle --diff doc.typ`。

## 3. 编译与六重质检接入

```bash
python3 scripts/deliver.py report.typ --track typst -o report.pdf --png-dir qa/
```
