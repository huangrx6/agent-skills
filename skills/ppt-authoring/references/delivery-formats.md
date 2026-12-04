# 交付格式与验收

按 [制作入口](../SKILL.md) 决定交付。普通「做 PPT」默认交可编辑 PPTX，明确指定格式时直接交付。HTML、PDF、PNG 和视频使用实际检查过的 HTML 导出。

| 格式 | v3 路线 | 边界 |
| --- | --- | --- |
| 可编辑 PPTX | 自由 HTML 用 `web_delivery.py release --pptx` 调用混合导出 | 文本框、原生表格、支持的 `data-pptx-chart` 图表及备注可编辑。复杂 CSS、SVG 和图像保存在底图中。 |
| 原母版 PPTX | 现有成品用 `pptx_patch.py`，官方模板用 `pptx_inject.py` | 编辑与填充能力取决于模板布局、占位符及原文件结构。 |
| 浏览器 HTML | `web_deck.py` | 浏览器体验、讲稿和制作源。外链素材仍有独立依赖。 |
| PDF | `pdf.py` | 16:9 静态页，文字通常保留为字体或矢量，照片、Canvas 和部分 CSS 效果为位图。 |
| PNG / 贴图 PPTX | `shots.py` 取帧后按需 `pptx_native.py --png-dir` | 贴图版每页一张，适用于明确优先保真且不需要内容编辑的交付。 |
| MP4 / GIF | `animate.py` | 逐页自动播放。互动只捕获预设时间线，不附配音。 |

## 交付前的资源条件

打开当前 HTML 放映，检查视觉主线、构图、色彩与已编排的动效。确认必要的素材、图表和字体已加载，核对目标格式要用的静态完成态。用 [配图流程](images.md) 接入用户提供的必要位图，回填后重新生成；用户需要先看缺图版本时标记为草稿并列明缺失资源。放映与静态画面验过后按指定格式导出。

HTML 默认打开就是演示，`?scroll` 可查看静态完成态。自由 HTML 的 `P` 打开独立讲者窗口，`O` 打开缩略图总览，`F` 进入全屏。讲稿写在页内 `<aside class="notes">`。浏览器可能限制弹窗；导出时核对静态页。需要便携 HTML 时检查全部 CSS、图片、字体及脚本的相对路径，换目录、断网回读一次。`fonts.py --embed` 只处理字体。

## 自由 HTML 导出

新稿按 [确认与选样](style-evidence.md) 先确认主题和配色，再以同一主题和色板编译多个代表页候选，用 `review --pilot` 查看完成态。选定样页版本后扩到全稿。机制图和数据阅读可参考 [录音流转](../assets/examples/voice-flow.html) 与 [展馆试点](../assets/examples/museum-results.html) 的源文件。复制到项目中编译后查看，用自己的事实、构图、色彩和素材。样例分别演示用同一条录音串起处理阶段，以及先突出一个指标，再给出可追溯表格。

完整稿以下命令从 skill 目录运行，替换项目路径和实际复核记录。已有图片计划时工具默认检查 HTML 同目录的 `image-plan.json`，自定义位置用 `--image-plan` 和 `--image-brief`。必要素材未到就按草稿提供。

```bash
python3 scripts/web_delivery.py review deck.html --out-dir checks --theme-json direction.json
# 查看命令输出的 index.html 与逐页截图，并实际放映。使用同一次 review 输出的报告和 ID。
python3 scripts/web_delivery.py release deck.html --report checks/review-REVIEW_ID/review.json \
  --reviewed REVIEW_ID --review-note "封面与录音链路已在目标尺寸复看，表格放映字形与间距清楚" \
  --pptx deck.pptx
python3 scripts/soffice_safe.py deck.pptx --out-pdf checks/pptx-qa.pdf --png-dir checks/pptx-pages
```

`review` 把几何检查、设计信号和完成态截图放进同一证据目录。处理几何硬错误与待复核项。有意裁切或交叠且确认可读时，按 `web_check` 的局部例外写明理由。设计信号用来定位问题，以截图与实际放映判断，作者在 `--review-note` 记录看过什么。报告中的 `ready_for_visual_review` 表示可以开始目检。

`release` 核对本次报告和截图、skill 文件、浏览器在完成态实际请求的本地素材，以及指定的主题 JSON 和配图计划。文件变化后重跑复核。远程服务的响应内容、系统字体和仅交互后加载的资源要在目标环境另验。`--theme-json` 使用编译时同一份方向文件，未选样可省略。早期试导用 `pptx_hybrid.py`，原生表格或图表有数量要求时，正式导出加 `--min-tables` 或 `--min-charts`。最终仍按实际对象与内容回读。

只交 HTML、PDF、PNG 或视频时，`release` 省略 `--pptx`，然后按请求运行对应命令。以下 `N` 为实际页数。

```bash
python3 scripts/pdf.py deck.html -o deck.pdf
python3 scripts/shots.py deck.html --out-dir pages --count N
python3 scripts/pptx_native.py --png-dir pages -o raster.pptx
python3 scripts/animate.py deck.html -o deck.mp4
```

底图内容按图像编辑。浏览器、LibreOffice 与 PowerPoint 的字形、换行和位置可能不同。混合导出会为文字框和表格里的中文从 CSS 字体栈选取已知的东亚字族。目标电脑仍需安装所用字体，PPTX 记录字体名称。Morph 在支持的 PowerPoint 中验证播放，OOXML 验证能确认转场结构。

## 已有结构化 spec 的导出

已有 `deck.spec.json` 或 `resolved.deck.json` 沿用 [结构化兼容管线](pipeline.md)：

```bash
python3 scripts/check.py deck.spec.json deck.html --resolved resolved.deck.json
python3 scripts/pptx_native.py --resolved resolved.deck.json -o editable.pptx
# 或读结构化 render.py 生成、含 manifest 的 HTML
python3 scripts/pptx_native.py deck.html -o editable.pptx
```

改过 spec、样式或字体后重生成 resolved。该导出器对 `combo`、复杂 CSS 效果与 SVG 的支持有限。先验证本稿需要编辑的对象。结构化播放器默认纵向堆叠，`P` 切换演示态，`S` 打开同窗口讲稿面板。

## 回读最终文件

1. 确认页数、页面尺寸和完整资源。PDF 脚本使用 Poppler `pdfinfo` 核对 1200×675 pt，可用 `DECK_PDFINFO` 指定路径。
2. 看全套缩略图和关键页实际尺寸，核对换行、字形、图表数据、裁切和备注。视频抽查起始、入场完成和结束。
3. 使用 PowerPoint 或可用的 LibreOffice 打开 PPTX。只完成 OOXML 回读时，注明实际验证范围。导出和机器检查均由 [视觉审稿](visual-quality.md) 补足。
