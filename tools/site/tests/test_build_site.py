"""站点生成器：数据导出、链接改写与数据驱动静态站点构建。

这些测试守的是「Markdown 单源能否稳定生成 2 个 HTML 壳 + data/site-data.json」；
视觉呈现仍需浏览器实测验收。
"""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
SCRIPT = REPO / "tools" / "build_site.py"

spec = importlib.util.spec_from_file_location("_test_build_site", SCRIPT)
if spec is None or spec.loader is None:
    raise RuntimeError(f"加载不了 {SCRIPT}")
site = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = site
spec.loader.exec_module(site)


class TestContentParsing(unittest.TestCase):
    def test_root_readme_yields_all_categories_and_skills(self):
        _, categories = site.load_skills()
        self.assertEqual(
            ["内容与表达", "知识与工作", "开发与学习", "产品、设计与研发"],
            [category["name"] for category in categories],
        )
        names = [item["name"] for category in categories for item in category["skills"]]
        self.assertEqual(17, len(names))
        self.assertEqual(len(names), len(set(names)))
        self.assertIn("git-workflow", names)
        self.assertIn("email-composer", names)
        self.assertIn("product-spec", names)
        self.assertIn("ui-qa-acceptance", names)
        deck = next(
            item
            for category in categories
            for item in category["skills"]
            if item["name"] == "deck-authoring"
        )
        self.assertEqual("演示文稿制作", deck["subtitle"])
        self.assertTrue(deck["lead"])
        self.assertTrue(deck["body"])
        self.assertTrue(deck["installCli"].endswith("--skill deck-authoring"))

    def test_markdown_alerts_are_localized(self):
        text = "> [!NOTE]\n> 安装不等于依赖。\n"
        converted = site.preprocess_alerts(text)
        self.assertIn("> **注意**", converted)
        self.assertNotIn("[!NOTE]", converted)


class TestMarkdownRendering(unittest.TestCase):
    def test_headings_tables_and_toc(self):
        html, toc = site.render_markdown(
            "## 安装\n\n内容\n\n### 子节\n\n| a | b |\n| --- | --- |\n| 1 | 2 |\n",
            "",
            "tool",
        )
        self.assertIn('<h2 id="安装">安装</h2>', html)
        self.assertIn('<h3 id="子节">子节</h3>', html)
        self.assertIn('<div class="table-wrap"><table>', html)
        self.assertEqual([(2, "安装", "安装"), (3, "子节", "子节")], toc)

    def test_skill_links_point_to_github(self):
        html, _ = site.render_markdown(
            "[SKILL.md](SKILL.md) ![图](assets/a.png) [锚点](#x) [网页](https://example.com)\n",
            "skills/deck-authoring",
            "skill",
        )
        self.assertIn(
            'href="https://github.com/huangrx6/agent-skills/blob/main/skills/deck-authoring/SKILL.md"',
            html,
        )
        self.assertIn(
            'src="https://raw.githubusercontent.com/huangrx6/agent-skills/main/skills/deck-authoring/assets/a.png"',
            html,
        )
        self.assertIn('href="#x"', html)
        self.assertIn('href="https://example.com"', html)

    def test_root_links_map_to_spa_hash_routes(self):
        html, _ = site.render_markdown(
            "[deck](skills/deck-authoring/README.md) [roadmap](ROADMAP.md) "
            "[readme](README.md) [tool](tools/install_skills.py)\n",
            "",
            "root",
        )
        self.assertIn('href="#/skill/deck-authoring"', html)
        self.assertIn('href="#/docs/roadmap"', html)
        self.assertIn('href="#/"', html)
        self.assertIn(
            'href="https://github.com/huangrx6/agent-skills/blob/main/tools/install_skills.py"',
            html,
        )


class TestBuild(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.tmp.name) / "site"
        cls.pages = site.build(cls.out)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_builds_minimal_shells_and_single_data_file(self):
        self.assertEqual(2, self.pages)
        self.assertEqual(2, len(list(self.out.rglob("*.html"))))
        for relative in (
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
        ):
            self.assertTrue((self.out / relative).is_file(), relative)

    def test_site_data_contains_all_skills_and_docs(self):
        payload = json.loads((self.out / "data/site-data.json").read_text(encoding="utf-8"))
        self.assertEqual(17, payload["meta"]["skillCount"])
        self.assertEqual(4, payload["meta"]["categoryCount"])
        self.assertEqual(17, len(payload["skills"]))
        self.assertEqual(
            ["getting-started", "guide", "maintenance", "roadmap"],
            [d["slug"] for d in payload["docs"]],
        )
        deck = next(s for s in payload["skills"] if s["name"] == "deck-authoring")
        self.assertNotIn("<summary><strong>目录</strong></summary>", deck["html"])
        git_wf = next(s for s in payload["skills"] if s["name"] == "git-workflow")
        self.assertGreaterEqual(git_wf["scriptCount"], 7)
        self.assertGreaterEqual(git_wf["refCount"], 6)

    def test_no_template_tokens_and_no_broken_links(self):
        self.assertEqual([], site.check_output(self.out, site.load_skills()[1]))
        for path in self.out.rglob("*.html"):
            self.assertNotIn("@@", path.read_text(encoding="utf-8"))

    def test_404_supports_legacy_html_redirect(self):
        page = (self.out / "404.html").read_text(encoding="utf-8")
        self.assertIn("ERROR_404.EXE", page)
        self.assertIn("#/skill/", page)
        self.assertIn("#/docs/", page)

    def test_link_checker_reports_missing_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / "index.html").write_text(
                '<html><head><title>x</title></head><body><a href="missing.html">x</a></body></html>',
                encoding="utf-8",
            )
            problems = site.check_output(out, [])
            self.assertTrue(any("链接目标不存在" in item for item in problems))


if __name__ == "__main__":
    unittest.main()
