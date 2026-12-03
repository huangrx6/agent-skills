# 企业级品牌采集与 5 大差异化母版原型（Enterprise Brand Kit）

做企业级 / 政企 / 客户方案 / 内部正式汇报 PPT 时，绝不能把不同企业都塞进同一个通用蓝底圆角模板，也不应靠猜测编造企业配色或假 Logo。

## 一、企业 VI 发现与采集决策链（5 步闭环）

1. **未指明企业先轻问 1 轮**：
   如果用户要“企业级 / 客户方案 / 正式汇报”却没说明是哪家公司，先问一句：
   > “这份 PPT 需要贴合哪家企业/品牌的风格？可直接给公司名、官网地址，或直接发一份现有 `.pptx` 模板 / 母版截图；如果不绑定特定公司，也可以用通用企业母版。”
2. **先查本机私有品牌库（0ms 复用，零公开仓库泄露风险）**：
   ```bash
   python3 scripts/brand_kit.py --list-brands
   ```
   企业真实 Logo 与 VI 始终保存在本机私有目录 `~/.agent-skills/data/ppt-authoring/brands/<slug>/`，**绝不提交进公开技能仓库**。
3. **已知企业名或官网 → 自动采集真实 Logo 与官方色板**：
   - 若用户只给了公司名，先确认官方主站 URL；若查不到或为内网/区域机构，主动请用户补充官网地址或现有模板/Logo。
   - 拿到官网 URL 后运行：
     ```bash
     python3 scripts/brand_kit.py --from-url https://www.example.com --save <slug>
     ```
     自动拉取官方彩色/反白 SVG/PNG Logo、提取 SVG 与 CSS 主辅色、识别 Slogan 并匹配最契合的行业母版原型。
4. **无官网 / 内网项目兜底 → 直接从现有 `.pptx` 模板或截图逆向提取，或原位注入官方母版**：
   - 有 `.pptx` 模板且希望用 HTML 自由排版复刻风格：
     ```bash
     python3 scripts/brand_kit.py --from-pptx company-template.pptx --save <slug>
     ```
     自动解包 `theme1.xml` 官方色板与中英文字体，并从 `slideMasters` / `slideLayouts` 抽取企业 Logo。
   - 有官方 `.pptx` 模板且要求 **100% 严守公司合规母版/页眉页脚**：
     ```bash
     python3 scripts/pptx_inject.py --inspect company-template.pptx
     python3 scripts/pptx_inject.py --template company-template.pptx --spec slides.json -o deck.pptx
     ```
     直接在原母版上克隆 `SlideLayout` 并填充原生占位符、原生表格、原生 Excel 图表与备注，零破坏原母版。
   - 同事发来已有 `.pptx` 成品需要局部修改数据/文案/配色：
     ```bash
     python3 scripts/pptx_patch.py --dump existing.pptx --json
     python3 scripts/pptx_patch.py --patch edits.json existing.pptx -o updated.pptx
     ```
   - 仅有母版截图（PNG/JPG）：直接读取截图提取主辅色、页眉页脚位置、Logo 锁位与装饰母题，生成 `brand-kit.json` 复刻。
5. **首次建档先出 1 张预览确认 → 确认后持久化复用**：
   首次为某企业建档时，先出封面 + 内页预览给用户确认“像不像这家公司”，确认后再铺全套，并保留在本机私有品牌库供后续 0 秒调用。

## 二、5 大差异化企业母版原型（拒绝千企一面）

`brand_kit.py` 按企业所在行业与品牌气质匹配 5 套**页眉、封面、网格与视觉母题完全独立**的企业母版原型：

| 原型 (`--archetype`) | 适用企业与行业 | 标志性视觉骨架（差异化所在） |
| --- | --- | --- |
| `telecom-architect` | 运营商、云计算、数智平台（如通信软件/云厂商） | 顶部主色细线 + 双色竖条页眉、斜切几何工程封面、莫比乌斯/网络拓扑弧线、紧致直角多层架构 |
| `light-tech-wave` | AI 大模型、开放平台、现代 SaaS | 浅冰蓝/淡紫光感波浪居中封面 + 左上斜角页眉色块 + 双 Logo 锁位 + 柔和浅 tint 模块与底栏结论 |
| `consulting-executive` | 金融、银行、投研、战略咨询、董事会 | 权威深色封面 + 纯白极简顶部双线页眉（**无花哨色块**）+ 衬线行动标题 + Booktabs 三线表 |
| `industrial-precision` | 芯片、汽车、新能源、高端制造、硬件 | 深色顶栏 + 精密点阵底纹 + 直角取景器角标 + 高对比技术规格参数表 |
| `gov-dignified` | 政务、国企、央企、年度峰会 | 端庄全宽品牌色顶栏 + 细金线饰条 + 对称标题带与规范章节页 |
