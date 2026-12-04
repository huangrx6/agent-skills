"""Documentation & skill contract tests for refactored ppt-authoring (pptx-studio).

Runs in CI (`gate.yml` doc-tests job) without requiring Chrome or LibreOffice.
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SKILL_DIR = REPO_ROOT / "skills" / "ppt-authoring"
SKILL_MD = SKILL_DIR / "SKILL.md"


class TestPptAuthoringDocContract(unittest.TestCase):
    def test_skill_md_exists_and_within_budget(self) -> None:
        self.assertTrue(SKILL_MD.is_file(), "SKILL.md must exist")
        text = SKILL_MD.read_text(encoding="utf-8")
        m = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.DOTALL)
        self.assertIsNotNone(m, "SKILL.md must have valid YAML frontmatter")
        fm, body = m.group(1), m.group(2)
        self.assertIn("name: ppt-authoring", fm)
        self.assertIn("触发", fm)
        self.assertIn("不适用于", fm)
        body_lines = body.strip().splitlines()
        self.assertLessEqual(len(body_lines), 230, f"SKILL.md body too long: {len(body_lines)} lines")

    def test_all_referenced_docs_and_scripts_exist(self) -> None:
        expected_files = [
            "README.md",
            "package.json",
            "requirements.txt",
            "references/styles-and-fonts.md",
            "references/layout-and-build.md",
            "references/qa-protocol.md",
            "scripts/check_env.py",
            "scripts/build.js",
            "scripts/render_icon.mjs",
            "scripts/measure_pptx.py",
            "scripts/slide_text.py",
            "scripts/pptx_patch.py",
            "scripts/office/soffice.py",
            "scripts/office/validate.py",
        ]
        for rel in expected_files:
            self.assertTrue((SKILL_DIR / rel).is_file(), f"Missing expected file: {rel}")

    def test_markdown_links_resolve(self) -> None:
        link_re = re.compile(r"\[[^\]]+\]\(([^)#]+)(?:#[^)]*)?\)")
        for md_file in [SKILL_MD, SKILL_DIR / "README.md", *(SKILL_DIR / "references").glob("*.md")]:
            text = md_file.read_text(encoding="utf-8")
            for target in link_re.findall(text):
                if target.startswith(("http://", "https://", "mailto:")):
                    continue
                resolved = (md_file.parent / target).resolve()
                self.assertTrue(resolved.exists(), f"Broken link in {md_file.name}: {target}")

    def test_all_twelve_prototypes_documented_and_implemented(self) -> None:
        prototypes = [
            "cover", "section", "statement", "points", "split", "stats",
            "chart", "compare", "process", "table", "quote", "closing",
        ]
        skill_text = SKILL_MD.read_text(encoding="utf-8")
        layout_doc = (SKILL_DIR / "references" / "layout-and-build.md").read_text(encoding="utf-8")
        build_js = (SKILL_DIR / "scripts" / "build.js").read_text(encoding="utf-8")
        for proto in prototypes:
            self.assertIn(proto, skill_text, f"Prototype {proto} missing from SKILL.md")
            self.assertIn(f"`{proto}`", layout_doc, f"Prototype {proto} missing from layout-and-build.md")
            self.assertRegex(build_js, rf"\b{proto}\s*\(", f"Prototype {proto} missing from build.js")


if __name__ == "__main__":
    unittest.main()
