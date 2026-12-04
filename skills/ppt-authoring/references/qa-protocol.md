# 三层质检协议（第 10 节）

视觉模型只抓明显问题，细节必须靠定量测量与放大象限复核。三层质检缺一不可，**测量层错误为 0 才能进入视觉层**。

## 10.1 测量层（python-pptx + PIL 定量检查）

```bash
python3 scripts/measure_pptx.py deck.pptx --json qa/measure.json
```

逐页检查以下 7 类硬错误，每条输出页码、形状名、坐标（英寸）与问题类型：

1. **越界（`out-of-bounds`）**：任意形状超出画布，或距页面四边不足 `0.5"`（整页纯色背景形状除外）。
2. **重叠（`overlap`）**：两个内容文本框或图形相交（卡片背景矩形与其内部文字/图标的包含关系除外）。
3. **间距不足（`tight-spacing`）**：同层相邻内容块之间的水平或垂直净距小于 `0.3"`。
4. **对齐偏差（`alignment`）**：同一行卡片的顶部 `y` 或高度 `h` 不一致（误差 > `0.05"`），或同一列卡片的左边缘 `x` 不一致。
5. **字号过小（`font-size`）**：正文 < `14pt`、标注/页脚 < `10pt`、内容页/封面主标题 < `36pt`。
6. **文字溢出（`text-overflow`）**：用 PIL 加载与度量兼容的字体（`Arial`→Liberation Sans/Helvetica、`Calibri`→Carlito、`Cambria`→Caladea、中文→系统中文字体）估算实际换行总高度，超过文本框高度即报错。
7. **图片变形（`image-distortion`）**：嵌入图片的实际渲染宽高比与原始像素宽高比偏差超过 `2%` 即报错。

## 10.2 视觉层（整页 + 四象限 2× 放大复查）

```bash
python3 scripts/office/soffice.py deck.pptx --out-pdf qa/deck.pdf --png-dir qa/pages --dpi 200 --quadrants
```

- 除 `qa/pages/slide-01.png` 等整页图外，`--quadrants` 会在 `qa/pages/quadrants/` 下将每页切分为左上/右上/左下/右下 4 个象限并放大 2×。
- **不得只看整页缩略图**，必须用读图能力逐块查看每个象限，并对每页逐项作答（写明「通过」或「不通过」+ 图片中的具体位置依据，严禁只写「整体不错」）：
  1. 文字是否被裁切或超出文本框？
  2. 文字是否贴近框的边缘（距边不足 0.1 英寸）？
  3. 卡片内部元素是否左对齐、顶部对齐？
  4. 标题位置是否与同类页一致？
  5. 图表的标签、字号、颜色是否与其他图表一致？
  6. 是否有单个词或数字被拆行（如 `26` 与 `M` 分两行）？
  7. 留白是否均匀，是否有大片空白与局部拥挤并存？
  8. 文字与背景、图标与背景的对比度是否足够？
  9. 是否出现装饰色条、标题下划线、渐变或默认模板残留？
  10. 页面是否符合已锁定的 `style.json` 风格，视觉母题是否出现？

## 10.3 截图降级规则

- 本机具备 `soffice` 与 `pdftoppm`：按 10.2 自动渲染并切图。
- 无法本地渲染：明确告知用户，请其在 PowerPoint 中逐页导出 PNG 并上传。
- **硬规则**：没有实际看到图像，不得报告任何版式或视觉结论。

## 10.4 修复与复检

- 所有修复都在 `content.json`、`style.json` 或 `scripts/build.js` 中完成，禁止手改 `.pptx` 内部 XML。
- 每次修改后，只重渲染改动页进行视觉复查，但 **10.1 测量层必须全量重跑**。

## 10.5 最终校验

```bash
# 全文内容、顺序、错别字与占位词（xxx / lorem / TODO / TBD）扫描
python3 scripts/slide_text.py deck.pptx

# OOXML 结构、ZIP 目录、6 位 srgbClr 与关系目标完整性校验
python3 scripts/office/validate.py deck.pptx
```

## 退出条件

同时满足以下四项方可交付：
- [ ] 测量层错误数 = 0
- [ ] 视觉层 10 项检查在全部页面逐项通过
- [ ] `slide_text.py` 与 `office/validate.py` 全部通过
- [ ] 用户明确确认全量结果
