# ppt-authoring · 演示文稿制作

面向 PowerPoint（`.pptx`）演示文稿的规范化 Agent Skill：通过 **前置多模态核验 → 需求澄清 → 素材与大纲 → 风格确定与 HTML 样例 → `style.json` 规格锁定 → 12 列网格与 12 套版式原型试做 → `pptxgenjs` 全量构建 → 测量/视觉/结构三层质检** 产出稳定、可控、零坐标硬编码的专业演示文稿。

> 需要 A4/Letter 文档报告、白皮书、简历或 PDF 表单？请使用 [`pdf-authoring`](../pdf-authoring/README.md)；需要单张架构图或流程图？请使用 [`diagram-authoring`](../diagram-authoring/README.md)。

## 目录结构

```text
skills/ppt-authoring/
├── LICENSE                       # MIT
├── SKILL.md                      # 完整 8 阶段 + 快路径 + 三层质检执行入口
├── package.json                  # Node 依赖：pptxgenjs、react-icons、sharp
├── requirements.txt              # Python 依赖：python-pptx、Pillow、lxml
├── evals/
│   ├── triggers.json             # 触发评测正反例
│   └── evals.json                # 行为评测场景
├── references/
│   ├── styles-and-fonts.md       # 附录 A 风格目录 / 附录 B 模板站 / 附录 C 安全字体
│   ├── layout-and-build.md       # style.json、12 列网格、12 原型槽位与 pptxgenjs 避坑
│   └── qa-protocol.md            # 测量层 / 视觉层（4 象限放大）/ 最终校验协议
└── scripts/
    ├── check_env.py              # 前置多模态检查图（VISION-OK-7319）+ 中文字体/环境诊断
    ├── build.js                  # 读取 style.json + content.json 的 12 原型 pptxgenjs 引擎
    ├── render_icon.mjs           # react-icons SVG → ≥256px PNG 转换器（sharp）
    ├── measure_pptx.py           # 10.1 测量层（越界/重叠/间距/对齐/字号/PIL 溢出/图片变形）
    ├── slide_text.py             # 10.5 全文抽取与占位词扫描
    ├── pptx_patch.py             # 存量 .pptx 精准局部修改工具
    └── office/
        ├── soffice.py            # 安全无头 LibreOffice 转 PDF/200 DPI PNG + 4 象限切图
        └── validate.py           # OOXML 结构、6 位色值与关系完整性校验
```

## 环境安装

```bash
# Node.js 18+（构建引擎与图标渲染）
cd skills/ppt-authoring && npm install

# Python 3.10+（测量层、结构校验、存量补丁与视觉转图）
python3 -m pip install -r skills/ppt-authoring/requirements.txt

# 前置自检（生成 VISION-OK-7319 图并检查 fc-list :lang=zh / soffice / pdftoppm）
python3 skills/ppt-authoring/scripts/check_env.py --vision-out /tmp/vision-check.png
```

用户一次给齐用途、受众、素材和风格时可走快路径：跳过追问与 HTML 样例，锁定 `style.json` 后直接试做。不支持网页幻灯片、录屏视频或 PPT 动画。

## 快速命令参考

```bash
# 1. 按锁定规格与大纲槽位生成 .pptx
node skills/ppt-authoring/scripts/build.js \
  --style style.json --content content.json --out deck.pptx

# 2. 10.1 测量层检查（必须 0 错误才进入视觉层）
python3 skills/ppt-authoring/scripts/measure_pptx.py deck.pptx --json qa/measure.json

# 3. 10.2 视觉层渲染（200 DPI 整页 + 4 象限 2× 放大图）
python3 skills/ppt-authoring/scripts/office/soffice.py deck.pptx \
  --out-pdf qa/deck.pdf --png-dir qa/pages --dpi 200 --quadrants

# 4. 10.5 最终校验
python3 skills/ppt-authoring/scripts/slide_text.py deck.pptx
python3 skills/ppt-authoring/scripts/office/validate.py deck.pptx
```

## 存量编辑

```bash
python3 skills/ppt-authoring/scripts/pptx_patch.py --dump existing.pptx --json
python3 skills/ppt-authoring/scripts/pptx_patch.py --patch edits.json existing.pptx -o updated.pptx
```

## 验证

```bash
python3 -m unittest discover -s tests/ppt-authoring -v
python3 tools/skill-builder/scripts/validate_skill.py skills/ppt-authoring
```
