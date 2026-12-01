# 站点生成器

`tools/build_site.py` 从仓库里的 Markdown 生成数据驱动的静态项目子站：

- `index.html`：新粗野主义复古 OS 风格主应用（首页工作台展示、`SKILLS.EXE` 交互卡带库、Skill 档案详情页与 `DOCS.EXE` 文档阅读器）
- `404.html`：`ERROR_404.EXE` 页面，并自动将旧版 `/docs/skills/<name>.html` 与 `/docs/<doc>.html` 书签平滑重定向到新的 `#/skill/<name>` / `#/docs/<doc>` 路由
- `data/site-data.json`：统一从根 `README.md`、各 skill 的 `README.md` / `SKILL.md`、`GUIDE.md` 与 `ROADMAP.md` 编译出的单源数据文件

无论未来扩展到多少个 skill，输出目录永远只保留 **2 个 HTML 壳 + 1 份 JSON 数据**，避免为每个 skill 重复维护大量静态 HTML。内容只维护 Markdown 源文件，不要手改 `docs/` 下的生成产物。

## 依赖

```sh
python3 -m pip install -r tools/site/requirements.txt
```

## 构建与检查

```sh
# 输出到临时目录并检查数据完整性、内部链接、必备文件、模板残留
python3 tools/build_site.py --out /tmp/agent-skills-site --check

# 生成器回归
python3 -m unittest discover -s tools/site/tests -v
```

`--check` 会检查：

- 全部必需壳文件、`data/site-data.json`、样式、脚本、图片素材与 `.nojekyll` 是否齐全；
- `data/site-data.json` 中的 skill 列表是否与根 README 完全一致，且每个 skill 均含正文 HTML、4 篇核心文档齐全；
- HTML 内链目标是否存在（跳过外链与站点根目录之外的链接）；
- 是否有 `@@TOKEN@@` 残留与缺少 `<title>`。

它不检查视觉呈现；发布前用浏览器看关键页面。

## 输出结构

```text
<out>/
├── index.html                  # 主应用壳（首页 + SKILLS.EXE + 详情档案 + 文档阅读器）
├── 404.html                    # error_404.exe + 旧路径自动重定向
├── .nojekyll
├── data/
│   └── site-data.json          # 单源数据（所有 skill 元数据、渲染正文、TOC 与文档）
└── assets/
    ├── site.css
    ├── site.js
    ├── favicon.svg
    └── img/
```

页面使用相对路径与 Hash 路由（`#/`、`#/skills`、`#/skill/<name>`、`#/docs/<slug>`），可从任意目录前缀提供服务；本地预览：

```sh
python3 -m http.server 8000 --directory <out>
```

## 部署

项目子站由本仓库的 `docs/` 发布到 GitHub Pages：
https://huangrx6.github.io/agent-skills/

生成到仓库并检查：

```sh
python3 tools/build_site.py --out docs --check
```

提交 `docs/` 后，`.github/workflows/pages.yml` 用 GitHub Actions 发布。
`gate.yml` 的站点 job 会重新生成到临时目录并与 `docs/` 做 `diff -ru` 对比，确保产物与 Markdown 源一致。
