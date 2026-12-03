"""Unit and integration tests for pdf-authoring v2 across all 4 tracks."""
from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "skills/pdf-authoring/scripts"


def _load(name: str):
    path = SCRIPTS / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"_pdf_test_{name}", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


input_ir = _load("input_ir")
font_compat = _load("font_compat")
render_weasy = _load("render_weasy")
render_cdp_pdf = _load("render_cdp_pdf")
pdf_checks = _load("pdf_checks")
deliver = _load("deliver")
pdf_ops = _load("pdf_ops")
pdf_forms = _load("pdf_forms")


class TestInputIRAndAssembler(unittest.TestCase):
    def test_visibility_coverage_is_fail_closed(self) -> None:
        ir = {
            "title": "Q3 执行简报",
            "kpis": [{"value": "+42%", "label": "交付提速"}],
            "facts": ["核心指标达标", "隐藏事实不应算覆盖"],
            "sections": [{"heading": "摘要", "body": "核心指标达标"}],
        }
        # Put one fact inside an HTML comment and hidden div -> MUST fail coverage!
        html = """
        <html><body>
          <h1>Q3 执行简报</h1>
          <div>+42%</div>
          <p>核心指标达标</p>
          <!-- 隐藏事实不应算覆盖 -->
          <div style="display:none">隐藏事实不应算覆盖</div>
        </body></html>
        """
        cov = input_ir.check_visibility_coverage(ir, html)
        self.assertEqual(cov["status"], "fail")
        self.assertIn("隐藏事实不应算覆盖", cov["missingFacts"])

    def test_multi_file_markdown_utf8_order_inheritance_and_fail_fast(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "01-intro.md").write_text(
                "---\ntitle: 架构白皮书\nauthor: 工程组\n---\n# 绪论\n详见[第二章](./02-arch.md#core)。\n",
                encoding="utf-8",
            )
            (d / "02-arch.md").write_text(
                "# 系统架构\n这里是正文，含 [DATA NEEDED: Q4 预算]。\n",
                encoding="utf-8",
            )
            res = input_ir.assemble_markdown_dir(d, fail_fast=True)
            self.assertEqual([c["file"] for c in res["chapters"]], ["01-intro.md", "02-arch.md"])
            self.assertEqual([c["title"] for c in res["toc"]], ["绪论", "系统架构"])
            self.assertEqual(res["chapters"][1]["meta"]["author"], "工程组")
            self.assertIn("(#doc-02-arch-core)", res["chapters"][0]["markdown"])
            self.assertEqual(len(res["gaps"]), 1)

            # Broken link must fail fast
            (d / "02-arch.md").write_text("# Broken\n![missing](./nope.png)\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "missing local image"):
                input_ir.assemble_markdown_dir(d, fail_fast=True)


class TestTemplatesAndDiff(unittest.TestCase):
    def test_all_six_templates_render_html(self) -> None:
        for tpl in render_weasy.VALID_TEMPLATES:
            html = render_weasy.build_html_from_template(
                tpl, title="测试文档", subtitle="副标题", kicker="BRIEF", meta="2026-12", body_html="<p>正文</p>"
            )
            self.assertIn(f'data-template="{tpl}"', html)
            self.assertIn("测试文档", html)

    def test_diff_to_html_marks_additions_and_deletions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp) / "v1.md", Path(tmp) / "v2.md"
            a.write_text("line1\nold line\n", encoding="utf-8")
            b.write_text("line1\nnew line\n", encoding="utf-8")
            html = render_weasy.diff_to_html(a, b)
            self.assertIn("diff-add", html)
            self.assertIn("diff-del", html)


class TestTrack3CdpAndDoctor(unittest.TestCase):
    def test_doctor_reports_track_readiness(self) -> None:
        info = deliver.doctor()
        self.assertIn("tracksReady", info)
        self.assertTrue(info["tracksReady"]["track3_cdp"])

    def test_cdp_onepage_continuous_scroll_pdf(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            html_path = Path(tmp) / "long.html"
            pdf_path = Path(tmp) / "scroll.pdf"
            blocks = "".join(f"<section style='height:340px;border-bottom:1px solid #ccc;padding:24px;'><h2>Section {i}</h2><p>连续滚动测试段落 {i}</p></section>" for i in range(1, 7))
            html_path.write_text(
                f"<!doctype html><html><body style='margin:0;font-family:sans-serif;'>{blocks}</body></html>",
                encoding="utf-8",
            )
            rc = render_cdp_pdf.main([str(html_path), "-o", str(pdf_path), "--mode", "onepage"])
            self.assertEqual(rc, 0)
            self.assertTrue(pdf_path.is_file() and pdf_path.stat().st_size > 1000)
            self.assertEqual(render_cdp_pdf._pdf_page_count(pdf_path.read_bytes()), 1)


class TestTrack4FormsValidation(unittest.TestCase):
    def test_check_bboxes_catches_overlap_and_small_height(self) -> None:
        bad = {
            "form_fields": [
                {
                    "page_number": 1,
                    "description": "Name",
                    "label_bounding_box": [10, 10, 100, 30],
                    "entry_bounding_box": [90, 12, 200, 28],  # overlaps label!
                    "entry_text": {"text": "Alice", "font_size": 12},
                },
                {
                    "page_number": 1,
                    "description": "Tiny",
                    "entry_bounding_box": [10, 60, 120, 66],  # height 6 < font_size 12!
                    "entry_text": {"text": "X", "font_size": 12},
                },
            ]
        }
        res = pdf_forms.check_bounding_boxes(bad)
        self.assertEqual(res["status"], "fail")
        codes = {e["code"] for e in res["errors"]}
        self.assertIn("label-entry-overlap", codes)
        self.assertIn("entry-height-too-small", codes)

    def test_create_validation_image_draws_red_and_blue_overlays(self) -> None:
        from PIL import Image
        with tempfile.TemporaryDirectory() as tmp:
            src_png = Path(tmp) / "page-1.png"
            out_png = Path(tmp) / "val-1.png"
            Image.new("RGB", (400, 300), (255, 255, 255)).save(src_png)
            payload = {
                "pages": [{"page_number": 1, "image_width": 400, "image_height": 300}],
                "form_fields": [{
                    "page_number": 1,
                    "description": "Email",
                    "label_bounding_box": [20, 40, 100, 65],
                    "entry_bounding_box": [110, 40, 300, 65],
                    "entry_text": {"text": "a@b.com", "font_size": 12},
                }],
            }
            pdf_forms.create_validation_image(src_png, payload, 1, out_png)
            self.assertTrue(out_png.is_file())
            with Image.open(out_png) as img:
                # Blue border pixel on label box & red border pixel on entry box
                self.assertEqual(img.getpixel((20, 40)), (25, 95, 225))
                self.assertEqual(img.getpixel((110, 40)), (220, 38, 38))


if __name__ == "__main__":
    unittest.main()
