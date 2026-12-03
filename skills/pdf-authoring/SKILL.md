---
name: pdf-authoring
license: MIT
description: >-
  专业文档排版与 PDF 工程全链路专家：支持四条确定性轨道——HTML/CSS Paged Media（WeasyPrint
  出版级报告、一页简报、长白皮书、简历、正式信函、多文件 Markdown 拼装与 Mail Merge 批量套打）、
  Typst 快速排版、Headless Chrome CDP 连续无分页长滚动 PDF 与网页保真转换，以及现有 PDF
  的文本表格提取、保目录合并拆页旋转水印加密和交互/非交互双路径填表。
  内置 CID-CFF 字体防空白转换、可见性覆盖校验与六重交付质检闸门。
  触发：做 PDF 报告/一页简报/简历/白皮书、Markdown 目录编印 PDF、网页转连续滚动 PDF、
  合并拆分提取或填写现有 PDF 表单。
  Do NOT use for: 16:9 演示文稿、幻灯片、发布会/路演 PPT 或可编辑 .pptx（→ ppt-authoring），
  或单张架构图/流程图绘制（→ diagram-authoring）。
compatibility: Requires Python 3.10+; Track 3 CDP needs Chrome + websockets; Tracks 1 & 4 need WeasyPrint/pypdf/pdfplumber/pymupdf (or uv run --with ...).
---

# 文档排版与 PDF 制作（pdf-authoring v2）

面向文档阅读、归档、打印与数据处理的专业 PDF 工程管线。开始前先运行 `python3 scripts/deliver.py --doctor` 确认本地可用轨道与依赖。

## 1. 四轨确定性路由（按交付目标选轨道）

| 轨道 | 适用场景 | 核心引擎与脚本 |
| --- | --- | --- |
| **Track 1 · 出版级分页排版** | A4/Letter 报告、一页简报（`one-pager`）、长白皮书/手册（`long-doc`）、简历（`resume`）、正式信函（`letter`）、版本变更（`changelog`）、多文件 Markdown 目录编印、CSV/JSON Mail Merge 批量套打、版本 Diff 高亮 PDF | `render_weasy.py` + `input_ir.py` + `font_compat.py` |
| **Track 2 · Typst 高速排版** | 学术论文、强数学公式/交叉引用、百页级工程规范书且环境已装 `typst` CLI | `deliver.py --track typst` + [Typst 速查](references/typst-quickref.md) |
| **Track 3 · Chrome CDP 网页与长滚动 PDF** | **无分页连续滚动单页 PDF**（`onepage` 手机/长文阅读）、复杂 CSS Grid/SVG 网页高保真转 PDF（`screen-vector` / `print-vector`），仅需 Chrome + `websockets` 零额外 Python 依赖 | `render_cdp_pdf.py` |
| **Track 4 · 现有 PDF 处理与填表** | 提取文本与复杂表格、保书签合并/拆分/旋转/加水印/加密、交互式 AcroForm 与静态非交互 PDF 表单填写 | `pdf_ops.py` + `pdf_forms.py` |

## 2. 输入规范与防幻觉防线（Track 1）

- **结构化 IR JSON + 可见性覆盖校验**：对重要报告或严格一页简报，先整理结构化内容 JSON（含 `title`, `kpis`, `sections`, `facts`），缺数据时显式标 `[DATA NEEDED: 说明]` 绝不编造；渲染后通过 `input_ir.py --check-coverage` 剥离注释/隐藏元素，逐条验证原子事实在可见 HTML 中 100% 落地。
- **多文件 Markdown 目录编印**：直接把章节目录传给 `render_weasy.py ./chapters/ --template long-doc`，自动按 **UTF-8 字节序** 排序、继承首篇 YAML Front-matter、将跨文件相对链接（`./02-arch.md#sec`）重写为内部 PDF 锚点，并在缺失图片或断链时 **Fail-Fast** 立即中断。
- **中文字体防空白（`font_compat.py`）**：WeasyPrint/Cairo 对部分 CID-keyed CFF（`.otf`）中文字体子集化时在 macOS 预览/MuPDF 中可能出现空白字形；`render_weasy.py` 自动识别本地 `.otf` 并通过 `font_compat.py` 转为 TrueType（`.ttf`）按 SHA256 缓存。
- **元数据保书签写入与原子落盘**：通过 `pypdf` 的 `clone_document_from_reader()` 写入 PDF 元数据（绝不破坏书签大纲与内部链接），校验页数与 xref 完整后以 `os.replace()` 原子覆盖目标文件。

## 3. Track 3（Chrome CDP）与 Track 4（现有 PDF & 表单）要点

- **连续无分页滚动 PDF**：`render_cdp_pdf.py page.html -o scroll.pdf --mode onepage` 自动量取真实文档高度、注入 Print CSS 修复器（冻结滚动隐藏动画、中和 `backdrop-filter` 与 `100vh` 空白陷阱），若意外溢到第 2 页则自动增高收敛至严格 1 页。
- **双路径填表（强制先检验后落笔）**：
  1. 先运行 `pdf_forms.py inspect form.pdf` 判断是否含交互式 AcroForm 字段；
  2. **可填 AcroForm**：用 `pdf_forms.py fill-acroform form.pdf values.json -o filled.pdf`；
  3. **静态非交互表单**：编写字段坐标 JSON 后**必须先过** `pdf_forms.py check-bboxes`（AABB 防重叠 + 盒高 ≥ 字号）并用 `pdf_forms.py validate-image` 生成红/蓝边界校验图目检通过，再调用 `pdf_forms.py fill-annotations`。详见 [表单工作流](references/pdf-forms-workflow.md)。

## 4. 六重交付质检闸门（`deliver.py` / `pdf_checks.py`）

每次文档 PDF 交付前，运行 `deliver.py` 在单次全局截止时间内完成**渲染 + `pdftoppm` 转图 + 六重实测体检**：

1. **占位符与缺口拦截**：阻断残留 `[DATA NEEDED]`、`TODO`、`TBD`、`{{...}}`、`Lorem ipsum`；
2. **渲染后 PDF Markdown 语法残留 + `U+2011` 检查**：跳过等宽代码字体后扫描未渲染的 `**粗体**`、`## 标题`、`[text](url)` 与不换行连字符；
3. **页数契约与简历双页平衡**：校验 `--contract exact:N|max:N|min:N`；2 页简历第二页过稀时触发 `resume_thin_source` 预警；
4. **孤立标题检测**：通过 PyMuPDF (`fitz`) 扫描页底 >86% 高度的孤立小标题；
5. **末页尾白密度扫描**：基于渲染 PNG（自动采样纸面底色，兼容暖纸/深色背景）识别末页空白 ≥68% 的尾巴页；
6. **字体嵌入审计（`pdffonts`）+ 真图目检**：核查全部字体已子集嵌入且无意外系统字体回退，并用读图工具查看导出 PNG。**自动修版上限 2 轮**——若 2 轮后仍不收敛，停止盲调并输出 3 种排版取舍方案供用户拍板（见 [视觉审稿规范](references/visual-review.md)）。

## 5. 常用命令

```bash
# 环境体检
python3 scripts/deliver.py --doctor

# Track 1：一页简报 / 多文件长文档（若全局未装依赖可用 uv run --with ...）
python3 scripts/deliver.py brief.json --track weasy --template one-pager --contract exact:1 -o brief.pdf --png-dir qa/
python3 scripts/deliver.py ./chapters/ --track weasy --template long-doc --brand "#1D4ED8" -o handbook.pdf --png-dir qa/
python3 scripts/render_weasy.py --diff v1.md v2.md -o diff.pdf
python3 scripts/render_weasy.py invoice-tpl.html --batch-data customers.csv -o batch-pdfs/

# Track 3：Chrome CDP 无分页连续滚动 PDF（零额外依赖）
python3 scripts/deliver.py article.html --track cdp-onepage -o article-scroll.pdf --png-dir qa-scroll/

# Track 4：提取、合并与表单校验
python3 scripts/pdf_ops.py extract report.pdf --tables --json extracted.json
python3 scripts/pdf_ops.py merge a.pdf b.pdf -o combined.pdf
python3 scripts/pdf_forms.py inspect form.pdf
python3 scripts/pdf_forms.py check-bboxes fields.json
```

## 进阶参考

- Paged Media CSS 规范：[references/paged-media-rules.md](references/paged-media-rules.md)
- Typst 0.15+ 离线速查：[references/typst-quickref.md](references/typst-quickref.md)
- 双路径 PDF 表单工作流：[references/pdf-forms-workflow.md](references/pdf-forms-workflow.md)
- 六重质检与 2 轮收敛升级规则：[references/visual-review.md](references/visual-review.md)
