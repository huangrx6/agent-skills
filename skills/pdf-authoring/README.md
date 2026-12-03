# pdf-authoring · 文档排版与 PDF 制作

面向专业文档排版、出版级分页报告、连续滚动长图 PDF 以及现有 PDF 处理与填表的 Agent Skill（v2）。

> 需要制作 16:9 演示文稿、动效幻灯片或可编辑 `.pptx`？请使用兄弟技能 [`ppt-authoring`](../ppt-authoring/README.md)。

## 四轨架构一览

1. **Track 1 · WeasyPrint 出版级 Paged Media (`render_weasy.py`)**：内置 6 套开放主题模板（`one-pager` / `long-doc` / `report` / `resume` / `letter` / `changelog`），支持结构化 IR JSON + 可见性原子事实覆盖率校验、多文件 Markdown 目录 UTF-8 拼装与内部锚点重写、CID-CFF 字体自动转 TrueType 缓存、CSV/JSON Mail Merge 批量套打与版本 Diff 高亮 PDF。
2. **Track 2 · Typst 高速排版**：适用于强公式/学术/百页规范书，配套离线速查与 `deliver.py --track typst`。
3. **Track 3 · Headless Chrome CDP (`render_cdp_pdf.py`)**：零额外 Python 依赖（仅需 Chrome + `websockets`），支持无分页连续滚动单页 PDF（`onepage`，含自动增高防拆页）、屏显矢量保真（`screen-vector`）与打印矢量（`print-vector`），内置 Print CSS 修复器。
4. **Track 4 · 现有 PDF 工程与表单 (`pdf_ops.py` / `pdf_forms.py`)**：`pdfplumber` 文本与表格提取、`pypdf` 保书签合并/拆页/旋转/水印/加密、AcroForm 与非交互表单双路径填写（强制 AABB 冲突校验 + 红蓝框视觉叠加图）。

## 六重交付质检闸门（`deliver.py` / `pdf_checks.py`）

单次命令自动完成渲染 → `pdftoppm` 转图 → 占位符拦截 → 渲染后 PDF Markdown 语法残留与 `U+2011` 检测 → 页数契约与 2 页简历平衡 → PyMuPDF 孤立标题检测 → 末页尾白密度扫描 → `pdffonts` 字体嵌入审计。

## 环境与安装

```bash
# 查看各轨道就绪状态
python3 skills/pdf-authoring/scripts/deliver.py --doctor

# 方式 A：使用 uv 零污染按需运行（推荐）
uv run --with weasyprint --with pypdf --with pdfplumber --with pymupdf --with markdown --with pygments --with fonttools \
  python3 skills/pdf-authoring/scripts/deliver.py --doctor

# 方式 B：安装到当前虚拟环境
pip install -r skills/pdf-authoring/requirements.txt
```

## 开源借鉴与致谢

本技能的工程架构融合了 `tw93/Kami`（严格交付检查、CID-CFF 字体兼容与结构化 IR 可见性校验）、`anthropics/skills`（PDF 处理与双路径红蓝框表单校验）、`CSlawyer1985/html-to-pdf-skill`（Chrome CDP `onepage` 连续滚动与 Print CSS 修复器）、`CourtBouillon/weasyprint-samples` 与 `apcamargo/typst-skills` 的优秀实践。
