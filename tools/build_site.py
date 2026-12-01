#!/usr/bin/env python3
"""生成 Agent Skills 数据驱动静态站点：精简 HTML 壳 + 单源 site-data.json。

站点输出是一个自包含的静态目录，部署在 https://huangrx6.github.io/agent-skills/。
所有 skill 元数据、详情正文与文档页面统一由 Markdown 源文件编译为单份 `data/site-data.json`，
无论未来扩展到多少个 skill，输出目录永远只保留 2 个 HTML 壳（index.html + 404.html）。

用法：
    python3 tools/build_site.py --out <目录>
    python3 tools/build_site.py --out /tmp/site --check

依赖 markdown-it-py（见 tools/site/requirements.txt）。没有它时明确报错，不生成半个站点。
"""

from __future__ import annotations

import argparse
import html
import json
import posixpath
import re
import shutil
import sys
from pathlib import Path
from urllib.parse import quote

try:
    from markdown_it import MarkdownIt
except ImportError:  # pragma: no cover - 环境缺依赖时给出可执行的提示
    print(
        "错误：需要 markdown-it-py。\n"
        "  python3 -m pip install -r tools/site/requirements.txt",
        file=sys.stderr,
    )
    raise SystemExit(2)

ROOT = Path(__file__).resolve().parents[1]
SITE_DIR = ROOT / "tools" / "site"
TEMPLATES = SITE_DIR / "templates"
ASSETS = SITE_DIR / "assets"

REPO = "https://github.com/huangrx6/agent-skills"
RAW = "https://raw.githubusercontent.com/huangrx6/agent-skills/main"
BLOB = f"{REPO}/blob/main"
SITE_URL = "https://huangrx6.github.io/agent-skills/"
SITE_NAME = "Agent Skills"
SITE_DESC = (
    "把重复的工作方法，写成 Agent 能执行、也能验证的 skill。"
    "覆盖内容表达、知识工作、开发流程与产品研发全链路，独立安装、即插即用。"
)

CATEGORY_ACCENTS = ("orange", "mint", "yellow", "blue")
CATEGORY_CODES = ("CONTENT", "KNOWLEDGE", "DEV & OPS", "PRODUCT & ENG")

SKILL_ROW_RE = re.compile(
    r"^\|\s*\[\*\*(?P<name>[^*]+)\*\*\]"
    r"\(skills/(?P<slug>[^/]+)/README\.md\)\s*\|\s*(?P<what>.+?)\s*\|\s*(?P<output>.+?)\s*\|\s*$"
)
HEADING_RE = re.compile(r"<h([1-6])>(.*?)</h\1>", re.S)
ATTR_RE = re.compile(r'(?P<attr>href|src)=(?P<q>["\'])(?P<url>.*?)(?P=q)', re.S)
LEFTOVER_TOKEN_RE = re.compile(r"@@[A-Z_]+@@")
FM_RE = re.compile(r"^---\n(.*?)\n---\n", re.S)


class SiteError(ValueError):
    """内容或模板不满足生成条件。"""


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def join_cjk(text: str) -> str:
    text = re.sub(r"\s*\n\s*", " ", text)
    text = re.sub(r"(?<=[\u4e00-\u9fff。；，、！？：])\s+(?=[\u4e00-\u9fff])", "", text)
    text = re.sub(r"\s+([，。；：！？、])", r"\1", text)
    return text.strip()


def strip_inline_md(text: str) -> str:
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    return text


def slugify(text: str) -> str:
    slug = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", text.strip().lower())
    slug = re.sub(r"-{2,}", "-", slug).strip("-")
    return slug or "section"


def fill(template: str, tokens: dict) -> str:
    for key, value in tokens.items():
        template = template.replace(f"@@{key}@@", str(value))
    return template


def build_markdown() -> MarkdownIt:
    md = MarkdownIt("commonmark", {"html": True, "linkify": False, "typographer": False})
    md.enable("table")
    md.enable("strikethrough")
    md.renderer.rules["table_open"] = lambda *args: '<div class="table-wrap"><table>'
    md.renderer.rules["table_close"] = lambda *args: "</table></div>"
    return md


MD = build_markdown()


def split_h1(text: str) -> tuple[str, str]:
    match = re.search(r"^#\s+(.+)$", text, re.M)
    if not match:
        raise SiteError("Markdown 缺少一级标题")
    title = match.group(1).strip()
    body = text[: match.start()] + text[match.end() :]
    return title, body


def take_blockquote(body: str) -> tuple[str, str]:
    lines = body.lstrip("\n").split("\n")
    if not lines or not lines[0].startswith(">"):
        return "", body
    quote: list[str] = []
    index = 0
    while index < len(lines) and lines[index].startswith(">"):
        quote.append(lines[index].lstrip(">").strip())
        index += 1
    while index < len(lines) and not lines[index].strip():
        index += 1
    return join_cjk(strip_inline_md("\n".join(quote))), "\n".join(lines[index:])


def take_first_paragraph(body: str) -> tuple[str, str]:
    lines = body.lstrip("\n").split("\n")
    if not lines or not lines[0].strip():
        return "", body
    first = lines[0].lstrip()
    if first.startswith(("#", "-", "*", "|", "<", ">", "`")) or re.match(r"^\d+\.\s", first):
        return "", body
    paragraph: list[str] = []
    index = 0
    while index < len(lines) and lines[index].strip() and not lines[index].startswith(("#", "```")):
        paragraph.append(lines[index].strip())
        index += 1
    while index < len(lines) and not lines[index].strip():
        index += 1
    return join_cjk(strip_inline_md("\n".join(paragraph))), "\n".join(lines[index:])


def strip_toc_details(body: str) -> str:
    return re.sub(
        r"<details>\s*<summary><strong>目录</strong></summary>.*?</details>\s*",
        "",
        body,
        flags=re.S,
    )


def read_skill_compatibility(skill_dir: Path) -> str:
    skill_md = skill_dir / "SKILL.md"
    if not skill_md.is_file():
        return ""
    match = FM_RE.match(read(skill_md))
    if not match:
        return ""
    fm = match.group(1)
    comp = re.search(r"^compatibility\s*:\s*(.+)$", fm, re.M)
    if not comp:
        return ""
    val = comp.group(1).strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
        return val[1:-1]
    return val


def count_skill_assets(skill_dir: Path) -> tuple[int, int]:
    scripts_dir = skill_dir / "scripts"
    refs_dir = skill_dir / "references"
    scripts = (
        len([p for p in scripts_dir.iterdir() if p.is_file() and not p.name.startswith(".") and p.suffix == ".py"])
        if scripts_dir.is_dir()
        else 0
    )
    refs = (
        len([p for p in refs_dir.iterdir() if p.is_file() and not p.name.startswith(".") and p.suffix == ".md"])
        if refs_dir.is_dir()
        else 0
    )
    return scripts, refs


def parse_skills(root_readme: str) -> list[dict]:
    categories: list[dict] = []
    current: dict | None = None
    in_skills = False
    for line in root_readme.split("\n"):
        if line.startswith("## "):
            in_skills = line.strip() == "## Skills"
            continue
        if not in_skills:
            continue
        if line.startswith("### "):
            idx = len(categories)
            name = line[4:].strip()
            current = {
                "id": slugify(name),
                "name": name,
                "code": CATEGORY_CODES[idx % len(CATEGORY_CODES)],
                "accent": CATEGORY_ACCENTS[idx % len(CATEGORY_ACCENTS)],
                "skills": [],
            }
            categories.append(current)
            continue
        match = SKILL_ROW_RE.match(line.strip())
        if match and current is not None:
            current["skills"].append(
                {
                    "name": match.group("slug").strip(),
                    "what": match.group("what").strip(),
                    "output": match.group("output").strip(),
                }
            )
    if not categories:
        raise SiteError("根 README 里没有找到 Skill 分类表")
    return categories


def load_skills() -> tuple[str, list[dict]]:
    root_readme = read(ROOT / "README.md")
    categories = parse_skills(root_readme)
    for category in categories:
        for item in category["skills"]:
            skill_dir = ROOT / "skills" / item["name"]
            readme_path = skill_dir / "README.md"
            if not readme_path.is_file():
                raise SiteError(f"skill 缺少 README：{readme_path}")
            title, body = split_h1(read(readme_path))
            lead, body = take_blockquote(body)
            body = strip_toc_details(body)
            subtitle = title.split("·", 1)[1].strip() if "·" in title else ""
            scripts_count, refs_count = count_skill_assets(skill_dir)
            output_clean = strip_inline_md(item["output"])
            outputs = [part.strip() for part in output_clean.split("·") if part.strip()]
            item.update(
                {
                    "title": title,
                    "subtitle": subtitle,
                    "lead": lead or strip_inline_md(item["what"]),
                    "whatPlain": strip_inline_md(item["what"]),
                    "outputPlain": output_clean,
                    "outputs": outputs,
                    "body": body,
                    "category": category["name"],
                    "categoryId": category["id"],
                    "categoryCode": category["code"],
                    "accent": category["accent"],
                    "compatibility": read_skill_compatibility(skill_dir),
                    "scriptCount": scripts_count,
                    "refCount": refs_count,
                    "installCli": (
                        f"npx skills add {REPO} -a claude-code -g --skill {item['name']}"
                    ),
                }
            )
    return root_readme, categories


def github_blob(path: str) -> str:
    return f"{BLOB}/{quote(path, safe='/')}"


def rewrite_links(html_text: str, base_path: str, link_mode: str) -> str:
    def replace(match: re.Match) -> str:
        attr = match.group("attr")
        quote_char = match.group("q")
        url = html.unescape(match.group("url")).strip()
        if not url or url.startswith(
            ("#", "/", "http://", "https://", "mailto:", "tel:", "data:", "//")
        ):
            return match.group(0)
        raw_path, sep, fragment = url.partition("#")
        if not raw_path:
            return match.group(0)
        resolved = posixpath.normpath(
            posixpath.join(base_path, raw_path) if base_path else raw_path
        )
        if resolved.startswith(".."):
            new = REPO
        elif attr == "src":
            new = f"{RAW}/{quote(resolved, safe='/')}"
        elif link_mode == "root":
            skill_match = re.fullmatch(r"skills/([^/]+)/README\.md", resolved)
            if skill_match:
                new = f"#/skill/{skill_match.group(1)}"
                sep = ""
            elif resolved == "ROADMAP.md":
                new = "#/docs/roadmap"
                sep = ""
            elif resolved == "README.md":
                new = "#/"
                sep = ""
            else:
                new = github_blob(resolved)
        else:
            new = github_blob(resolved)
        if sep and attr == "href":
            new = f"{new}#{fragment}"
        return f"{attr}={quote_char}{html.escape(new, quote=True)}{quote_char}"

    return ATTR_RE.sub(replace, html_text)


def add_heading_ids(html_text: str) -> tuple[str, list[tuple[int, str, str]]]:
    used: dict[str, int] = {}
    toc: list[tuple[int, str, str]] = []

    def replace(match: re.Match) -> str:
        level = int(match.group(1))
        inner = match.group(2)
        text = html.unescape(re.sub(r"<[^>]+>", "", inner)).strip()
        base = slugify(text)
        count = used.get(base, 0) + 1
        used[base] = count
        heading_id = base if count == 1 else f"{base}-{count}"
        if level in (2, 3):
            toc.append((level, heading_id, text))
        return f'<h{level} id="{heading_id}">{inner}</h{level}>'

    return HEADING_RE.sub(replace, html_text), toc


def preprocess_alerts(text: str) -> str:
    """把 GitHub 的 > [!NOTE] 转成带中文标签的引用块。"""
    labels = {
        "NOTE": "注意",
        "TIP": "提示",
        "WARNING": "注意",
        "CAUTION": "谨慎",
        "IMPORTANT": "重要",
    }
    pattern = re.compile(r"^>\s*\[!(NOTE|TIP|WARNING|CAUTION|IMPORTANT)\]\s*$", re.I)
    lines = text.split("\n")
    out: list[str] = []
    index = 0
    while index < len(lines):
        match = pattern.match(lines[index])
        if not match:
            out.append(lines[index])
            index += 1
            continue
        out.append(f"> **{labels[match.group(1).upper()]}**")
        out.append(">")
        index += 1
        while index < len(lines) and lines[index].startswith(">"):
            out.append(lines[index])
            index += 1
    return "\n".join(out)


def render_markdown(
    text: str, base_path: str, link_mode: str
) -> tuple[str, list[tuple[int, str, str]]]:
    rendered = MD.render(preprocess_alerts(text))
    rendered = rewrite_links(rendered, base_path, link_mode)
    return add_heading_ids(rendered)


def extract_section(markdown: str, name: str) -> str:
    match = re.search(rf"^##\s+{re.escape(name)}\s*$", markdown, re.M)
    if not match:
        raise SiteError(f"根 README 缺少章节：## {name}")
    rest = markdown[match.end() :]
    next_match = re.search(r"^##\s+", rest, re.M)
    end = match.end() + next_match.start() if next_match else len(markdown)
    return markdown[match.start() : end].strip() + "\n"


def format_toc(toc: list[tuple[int, str, str]]) -> list[dict]:
    return [{"level": level, "id": heading_id, "text": text} for level, heading_id, text in toc]


def build_docs_data(root_readme: str) -> list[dict]:
    custom_invoke = """## 第一次调用

在 agent 里直接描述任务，或显式点名 skill：

> 使用 `$deck-authoring` 把这份材料做成演示文稿。
>
> 使用 `$diagram-authoring` 画出带无框图标和圆角连线的网络拓扑图。
>
> 使用 `$git-workflow` 为本次发版撰写 release notes 并检查 tag 触发流程。
>
> 使用 `$product-spec` 把这条需求整理成可验收规格书。

是否自动发现、如何显式调用，取决于使用的 Agent。
"""
    gs_md = (
        extract_section(root_readme, "安装")
        + "\n"
        + extract_section(root_readme, "配置")
        + "\n"
        + custom_invoke
    )
    gs_html, gs_toc = render_markdown(gs_md, "", "root")

    _, guide_body = split_h1(read(ROOT / "tools" / "skill-builder" / "GUIDE.md"))
    guide_lead, guide_body = take_first_paragraph(guide_body)
    guide_html, guide_toc = render_markdown(guide_body, "tools/skill-builder", "tool")

    maint_md = (
        extract_section(root_readme, "开源借鉴与整合说明")
        + "\n"
        + extract_section(root_readme, "维护工具")
        + "\n"
        + extract_section(root_readme, "开发与验证")
        + "\n"
        + extract_section(root_readme, "仓库结构")
    )
    maint_html, maint_toc = render_markdown(maint_md, "", "root")
    maint_callout = (
        '<div class="nb-callout"><strong>// QUALITY BOUNDARY</strong>'
        "<p>结构检查、回归测试与产物质量是三件事。检查通过只说明对应范围，"
        "不代表视觉、导出或外部服务已经验收；整合自开源社区的 skill 亦在本页说明引用来源与改造边界。</p></div>"
    )

    _, roadmap_body = split_h1(read(ROOT / "ROADMAP.md"))
    roadmap_lead, roadmap_body = take_first_paragraph(roadmap_body)
    roadmap_html, roadmap_toc = render_markdown(roadmap_body, "", "tool")

    return [
        {
            "slug": "getting-started",
            "num": "01",
            "title": "开始使用",
            "eyebrow": "GETTING STARTED",
            "accent": "yellow",
            "lead": "安装到 agent 的发现目录，确认配置，然后从一条真实需求开始。",
            "sourceLabel": "README.md",
            "sourceUrl": github_blob("README.md"),
            "toc": format_toc(gs_toc),
            "html": gs_html,
        },
        {
            "slug": "guide",
            "num": "02",
            "title": "编写 Skill",
            "eyebrow": "SKILL AUTHORING GUIDE",
            "accent": "orange",
            "lead": guide_lead or "把可复用的工作方法写成容易触发、能执行、能核验的 skill。",
            "sourceLabel": "GUIDE.md",
            "sourceUrl": github_blob("tools/skill-builder/GUIDE.md"),
            "toc": format_toc(guide_toc),
            "html": guide_html,
        },
        {
            "slug": "maintenance",
            "num": "03",
            "title": "维护与验证",
            "eyebrow": "MAINTENANCE & GATE",
            "accent": "mint",
            "lead": "结构检查、回归测试、锁文件、站点构建与开源借鉴说明。",
            "sourceLabel": "README.md",
            "sourceUrl": github_blob("README.md"),
            "toc": format_toc(maint_toc),
            "html": maint_callout + maint_html,
        },
        {
            "slug": "roadmap",
            "num": "04",
            "title": "路线图",
            "eyebrow": "ROADMAP",
            "accent": "blue",
            "lead": roadmap_lead or "当前优先解决的问题与后续扩展方向。",
            "sourceLabel": "ROADMAP.md",
            "sourceUrl": github_blob("ROADMAP.md"),
            "toc": format_toc(roadmap_toc),
            "html": roadmap_html,
        },
    ]


def build_site_data(root_readme: str, categories: list[dict]) -> dict:
    cat_summaries: list[dict] = []
    skills_list: list[dict] = []
    order = 0
    for category in categories:
        cat_summaries.append(
            {
                "id": category["id"],
                "name": category["name"],
                "code": category["code"],
                "accent": category["accent"],
                "count": len(category["skills"]),
            }
        )
        for item in category["skills"]:
            order += 1
            rendered_html, toc = render_markdown(
                item["body"], f"skills/{item['name']}", "skill"
            )
            skills_list.append(
                {
                    "index": order,
                    "name": item["name"],
                    "title": item["title"],
                    "subtitle": item["subtitle"],
                    "category": item["category"],
                    "categoryId": item["categoryId"],
                    "categoryCode": item["categoryCode"],
                    "accent": item["accent"],
                    "what": item["whatPlain"],
                    "output": item["outputPlain"],
                    "outputs": item["outputs"],
                    "lead": item["lead"],
                    "compatibility": item["compatibility"],
                    "scriptCount": item["scriptCount"],
                    "refCount": item["refCount"],
                    "installCli": item["installCli"],
                    "githubSkill": github_blob(f"skills/{item['name']}/SKILL.md"),
                    "githubReadme": github_blob(f"skills/{item['name']}/README.md"),
                    "toc": format_toc(toc),
                    "html": rendered_html,
                }
            )
    docs_list = build_docs_data(root_readme)
    return {
        "meta": {
            "siteName": SITE_NAME,
            "siteDesc": SITE_DESC,
            "siteUrl": SITE_URL,
            "repoUrl": REPO,
            "homeUrl": "../",
            "skillCount": len(skills_list),
            "categoryCount": len(cat_summaries),
            "docCount": len(docs_list),
            "pythonReq": "Python 3.10+",
            "license": "MIT",
        },
        "categories": cat_summaries,
        "skills": skills_list,
        "docs": docs_list,
    }


def render_shell(template_name: str, tokens: dict) -> str:
    return fill(read(TEMPLATES / template_name), tokens)


def clean_output(out: Path) -> None:
    for name in ("assets", "data", "docs"):
        shutil.rmtree(out / name, ignore_errors=True)
    for name in ("index.html", "404.html", ".nojekyll"):
        (out / name).unlink(missing_ok=True)


def copy_assets(out: Path) -> None:
    target = out / "assets"
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(ASSETS, target)


def write_file_text(out: Path, relative: str, content: str) -> None:
    path = out / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def check_output(out: Path, categories: list[dict]) -> list[str]:
    problems: list[str] = []
    expected = [
        "index.html",
        "404.html",
        "data/site-data.json",
        "assets/site.css",
        "assets/site.js",
        "assets/favicon.svg",
        "assets/img/hero-workbench.webp",
        "assets/img/badge-verified.webp",
        "assets/img/badge-modular.webp",
        "assets/img/badge-terminal.webp",
        ".nojekyll",
    ]
    for relative in expected:
        if not (out / relative).is_file():
            problems.append(f"缺少文件：{relative}")

    data_file = out / "data" / "site-data.json"
    if data_file.is_file():
        try:
            payload = json.loads(data_file.read_text(encoding="utf-8"))
        except ValueError as exc:
            problems.append(f"data/site-data.json 解析失败：{exc}")
        else:
            expected_skills = [
                item["name"] for cat in categories for item in cat["skills"]
            ]
            actual_skills = [item["name"] for item in payload.get("skills", [])]
            if actual_skills != expected_skills:
                problems.append(
                    f"site-data.json 中的 skills 与 README 不一致："
                    f"{len(actual_skills)} vs {len(expected_skills)}"
                )
            for item in payload.get("skills", []):
                if not item.get("html"):
                    problems.append(f"skill 缺少渲染正文：{item.get('name')}")
            doc_slugs = {doc["slug"] for doc in payload.get("docs", [])}
            for req_slug in ("getting-started", "guide", "maintenance", "roadmap"):
                if req_slug not in doc_slugs:
                    problems.append(f"site-data.json 缺少文档：{req_slug}")

    root = out.resolve()
    for path in out.rglob("*.html"):
        text = path.read_text(encoding="utf-8")
        leftover = LEFTOVER_TOKEN_RE.search(text)
        if leftover:
            problems.append(f"{path.relative_to(out)} 残留模板标记：{leftover.group(0)}")
        if "<title>" not in text:
            problems.append(f"{path.relative_to(out)} 缺少 <title>")
        for match in ATTR_RE.finditer(text):
            url = html.unescape(match.group("url")).strip()
            if not url or url.startswith(
                ("#", "/", "http://", "https://", "mailto:", "tel:", "data:", "//")
            ):
                continue
            raw_path = url.partition("#")[0]
            if not raw_path:
                continue
            target = (path.parent / raw_path).resolve()
            if target != root and root not in target.parents:
                continue
            if target.is_dir():
                target = target / "index.html"
            if not target.is_file():
                problems.append(f"{path.relative_to(out)} 链接目标不存在：{url}")
    return problems


def build(out: Path) -> int:
    root_readme, categories = load_skills()
    site_data = build_site_data(root_readme, categories)
    skill_count = site_data["meta"]["skillCount"]
    category_count = site_data["meta"]["categoryCount"]

    out.mkdir(parents=True, exist_ok=True)
    clean_output(out)

    tokens = {
        "SITE_NAME": esc(SITE_NAME),
        "SITE_DESC": esc(SITE_DESC),
        "SITE_URL": esc(SITE_URL),
        "REPO_URL": esc(REPO),
        "SKILL_COUNT": str(skill_count),
        "CATEGORY_COUNT": str(category_count),
    }
    write_file_text(out, "index.html", render_shell("index.html", tokens))
    write_file_text(out, "404.html", render_shell("404.html", tokens))
    write_file_text(
        out,
        "data/site-data.json",
        json.dumps(site_data, ensure_ascii=False, separators=(",", ":")),
    )
    copy_assets(out)
    (out / ".nojekyll").write_text("", encoding="utf-8")
    return 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="build_site.py",
        description="生成 Agent Skills 数据驱动项目子站（2 个 HTML 壳 + site-data.json）",
    )
    parser.add_argument("--out", default="_site", help="输出目录（默认 ./_site）")
    parser.add_argument(
        "--check", action="store_true", help="生成后检查数据完整性、内部链接与模板残留"
    )
    args = parser.parse_args(argv)

    out = Path(args.out).expanduser().resolve()
    try:
        pages = build(out)
        problems = check_output(out, load_skills()[1]) if args.check else []
    except SiteError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2

    print(f"已生成 {pages} 个 HTML 壳 + data/site-data.json：{out}")
    if problems:
        print(f"检查发现 {len(problems)} 个问题：", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1
    if args.check:
        print("数据、链接、必备文件与模板残留检查通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
