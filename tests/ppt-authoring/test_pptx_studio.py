"""Functional & QA layer unit tests for ppt-authoring (pptx-studio)."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE
from pptx.util import Inches, Pt

REPO_ROOT = Path(__file__).resolve().parents[2]
SKILL_DIR = REPO_ROOT / "skills" / "ppt-authoring"
SCRIPTS_DIR = SKILL_DIR / "scripts"


def _load_mod(rel: str, name: str):
    path = SCRIPTS_DIR / rel
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


check_env = _load_mod("check_env.py", "_test_check_env")
measure_pptx = _load_mod("measure_pptx.py", "_test_measure_pptx")
slide_text = _load_mod("slide_text.py", "_test_slide_text")
validate_mod = _load_mod("office/validate.py", "_test_office_validate")
pptx_patch = _load_mod("pptx_patch.py", "_test_pptx_patch")


def _new_wide_prs() -> Presentation:
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    return prs


class TestPptxStudioPythonQA(unittest.TestCase):
    def test_vision_check_image_generation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "vision.png"
            check_env.generate_vision_image(out)
            self.assertTrue(out.is_file())
            with Image.open(out) as im:
                self.assertEqual(im.size, (800, 300))

    def test_measure_clean_slide_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pptx_path = Path(tmp) / "clean.pptx"
            prs = _new_wide_prs()
            slide = prs.slides.add_slide(prs.slide_layouts[6])

            # Title (>= 36pt, margin >= 0.5")
            tb = slide.shapes.add_textbox(Inches(0.6), Inches(0.5), Inches(12.0), Inches(0.9))
            tb.name = "slide-title"
            p = tb.text_frame.paragraphs[0]
            p.text = "季度业务概览"
            p.font.size = Pt(36)

            # Two aligned cards with >= 0.35" gap and internal child textboxes
            for idx, x in enumerate((0.6, 6.8), 1):
                card = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(x), Inches(1.8), Inches(5.8), Inches(4.5))
                card.name = f"card-{idx}"
                t = slide.shapes.add_textbox(Inches(x + 0.3), Inches(2.1), Inches(5.2), Inches(1.2))
                t.name = f"card-text-{idx}"
                tp = t.text_frame.paragraphs[0]
                tp.text = "核心增长稳健，关键指标全面达标。"
                tp.font.size = Pt(16)

            prs.save(str(pptx_path))
            report = measure_pptx.measure_pptx(pptx_path)
            self.assertEqual(report["error_count"], 0, f"Unexpected errors: {report['issues']}")

    def test_measure_detects_all_seven_defect_types(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            # Create a 200x100 (2:1) test PNG
            img_path = tmp_dir / "sample.png"
            Image.new("RGB", (200, 100), (30, 80, 160)).save(img_path)

            pptx_path = tmp_dir / "defects.pptx"
            prs = _new_wide_prs()
            slide = prs.slides.add_slide(prs.slide_layouts[6])

            # 1) out-of-bounds + 5) font-size (title < 36pt)
            t = slide.shapes.add_textbox(Inches(0.1), Inches(0.2), Inches(6.0), Inches(0.8))
            t.name = "slide-title"
            p = t.text_frame.paragraphs[0]
            p.text = "Small Title"
            p.font.size = Pt(24)

            # 2) overlap + 6) text-overflow + 5) body font < 14pt
            a = slide.shapes.add_textbox(Inches(1.0), Inches(2.0), Inches(2.0), Inches(0.4))
            a.name = "box-a"
            pa = a.text_frame.paragraphs[0]
            pa.text = "这是一段非常非常长的文字，一定会在这块极小的文本框内发生严重的多行溢出错误。" * 3
            pa.font.size = Pt(11)

            b = slide.shapes.add_textbox(Inches(2.5), Inches(2.1), Inches(2.0), Inches(0.6))
            b.name = "box-b"
            pb = b.text_frame.paragraphs[0]
            pb.text = "Overlapping"
            pb.font.size = Pt(15)

            # 3) tight-spacing + 4) alignment (two cards with gap 0.1" and mismatched y/h)
            c1 = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(1.0), Inches(3.5), Inches(3.0), Inches(2.0))
            c1.name = "card-1"
            c2 = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(4.1), Inches(3.7), Inches(3.0), Inches(1.7))
            c2.name = "card-2"

            # 7) image-distortion (2:1 image stretched into 1:1 box -> 50% distortion)
            slide.shapes.add_picture(str(img_path), Inches(9.0), Inches(2.0), Inches(2.0), Inches(2.0))

            prs.save(str(pptx_path))
            report = measure_pptx.measure_pptx(pptx_path)
            found_types = {i["type"] for i in report["issues"]}
            expected = {
                "out-of-bounds",
                "overlap",
                "tight-spacing",
                "alignment",
                "font-size",
                "text-overflow",
                "image-distortion",
            }
            self.assertTrue(expected.issubset(found_types), f"Missing defect types: {expected - found_types}; got {found_types}")

    def test_slide_text_detects_placeholders(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pptx_path = Path(tmp) / "ph.pptx"
            prs = _new_wide_prs()
            slide = prs.slides.add_slide(prs.slide_layouts[6])
            tb = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(6), Inches(1))
            tb.text_frame.paragraphs[0].text = "TODO: 待补充真实数据 lorem ipsum"
            prs.save(str(pptx_path))

            report = slide_text.inspect_slide_text(pptx_path)
            self.assertEqual(report["status"], "fail")
            self.assertGreaterEqual(len(report["placeholder_hits"]), 3)

    def test_patch_set_text_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pptx_path = Path(tmp) / "src.pptx"
            out_path = Path(tmp) / "out.pptx"
            prs = _new_wide_prs()
            slide = prs.slides.add_slide(prs.slide_layouts[6])
            tb = slide.shapes.add_textbox(Inches(0.6), Inches(0.5), Inches(12.0), Inches(0.9))
            tb.name = "slide-title"
            tb.text_frame.paragraphs[0].text = "旧标题"
            prs.save(str(pptx_path))

            dumped = pptx_patch.dump_deck(pptx_path)
            self.assertEqual(dumped["slideCount"], 1)

            patch = {
                "ops": [
                    {"op": "set_text", "slide": 1, "shape_name": "slide-title", "text": "新标题"}
                ]
            }
            result = pptx_patch.apply_patch(pptx_path, patch, out_path)
            self.assertGreaterEqual(result["opsApplied"], 1)
            updated = Presentation(str(out_path))
            self.assertIn("新标题", updated.slides[0].shapes[0].text_frame.text)

    def test_build_rejects_too_many_points_when_node_available(self) -> None:
        if not (SKILL_DIR / "node_modules" / "pptxgenjs").exists():
            self.skipTest("node_modules/pptxgenjs not installed")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            style = {
                "name": "overflow",
                "size": {"layout": "LAYOUT_WIDE", "width": 13.333, "height": 7.5},
                "colors": {
                    "bg": "FFFFFF", "surface": "F4F6F9", "border": "DCE3EC",
                    "text": "1F2937", "muted": "64748B",
                    "primary": "1B365D", "secondary": "3B6EA5", "accent": "D97706",
                },
                "fonts": {"title": "Arial", "body": "Arial"},
            }
            content = {
                "slides": [{
                    "prototype": "points",
                    "slots": {
                        "title": "过多要点",
                        "items": [
                            {"heading": f"项{i}", "body": "内容"} for i in range(5)
                        ],
                    },
                }]
            }
            style_path = tmp_dir / "style.json"
            content_path = tmp_dir / "content.json"
            style_path.write_text(json.dumps(style), encoding="utf-8")
            content_path.write_text(json.dumps(content), encoding="utf-8")
            res = subprocess.run(
                ["node", str(SCRIPTS_DIR / "build.js"), "--style", str(style_path), "--content", str(content_path), "--out", str(tmp_dir / "deck.pptx")],
                capture_output=True, text=True, timeout=30,
            )
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("exceed max 4", res.stderr)

    def test_build_rejects_missing_image_when_node_available(self) -> None:
        if not (SKILL_DIR / "node_modules" / "pptxgenjs").exists():
            self.skipTest("node_modules/pptxgenjs not installed")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            style = {
                "name": "missing-image",
                "size": {"layout": "LAYOUT_WIDE", "width": 13.333, "height": 7.5},
                "colors": {
                    "bg": "FFFFFF", "surface": "F4F6F9", "border": "DCE3EC",
                    "text": "1F2937", "muted": "64748B",
                    "primary": "1B365D", "secondary": "3B6EA5", "accent": "D97706",
                },
                "fonts": {"title": "Arial", "body": "Arial"},
            }
            content = {
                "slides": [{
                    "prototype": "cover",
                    "slots": {
                        "title": "缺图应失败",
                        "image": "does-not-exist.png",
                    },
                }]
            }
            style_path = tmp_dir / "style.json"
            content_path = tmp_dir / "content.json"
            style_path.write_text(json.dumps(style), encoding="utf-8")
            content_path.write_text(json.dumps(content), encoding="utf-8")
            res = subprocess.run(
                ["node", str(SCRIPTS_DIR / "build.js"), "--style", str(style_path), "--content", str(content_path), "--out", str(tmp_dir / "deck.pptx")],
                capture_output=True, text=True, timeout=30,
            )
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("image not found", res.stderr)

    def test_end_to_end_build_and_qa_when_node_deps_installed(self) -> None:
        if not (SKILL_DIR / "node_modules" / "pptxgenjs").exists():
            self.skipTest("node_modules/pptxgenjs not installed")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            style = {
                "name": "商务稳重 · 自动化验收",
                "size": {"layout": "LAYOUT_WIDE", "width": 13.333, "height": 7.5},
                "grid": {
                    "columns": 12, "marginX": 0.6, "marginTop": 0.5, "gutter": 0.3,
                    "header": {"y": 0.5, "h": 1.0},
                    "body": {"y": 1.8, "h": 4.8},
                    "footer": {"y": 6.8, "h": 0.3},
                },
                "fonts": {"title": "Microsoft YaHei", "body": "Microsoft YaHei", "zh": "Microsoft YaHei"},
                "colors": {
                    "bg": "FFFFFF", "surface": "F4F6F9", "border": "DCE3EC",
                    "text": "1F2937", "muted": "64748B",
                    "primary": "1B365D", "secondary": "3B6EA5", "accent": "D97706",
                },
                "motif": "圆形图标底",
                "rules": {"titleAlign": "left", "titleSize": 36, "coverTitleSize": 44, "bodySize": 15, "captionSize": 11, "cardRadius": 0.12},
            }
            content = {
                "title": "端到端质检示例",
                "slides": [
                    {"prototype": "cover", "slots": {"eyebrow": "PPTX-STUDIO", "title": "规范化演示文稿引擎", "subtitle": "原型加网格 · 三层质检全自动通过", "meta": "2026-12-04"}},
                    {"prototype": "points", "slots": {
                        "title": "核心能力一览",
                        "source": "内部架构规范",
                        "items": [
                            {"icon": "fa/FaRocket", "heading": "规格锁定", "body": "全部颜色与字体从 style.json 读取，杜绝页面硬编码。"},
                            {"icon": "fa/FaLayerGroup", "heading": "原型网格", "body": "12 套标准原型自动落位，修改结构无需手调坐标。"},
                            {"icon": "fa/FaCheckCircle", "heading": "三层质检", "body": "定量测量、放大象限视觉核对与结构验真缺一不可。"},
                        ],
                    }},
                    {"prototype": "stats", "slots": {
                        "title": "关键效率与质量指标",
                        "source": "试运行统计（2026）",
                        "metrics": [
                            {"value": "12", "label": "标准版式原型", "detail": "覆盖封面、要点、数据、对比与表格"},
                            {"value": "7 项", "label": "定量测量指标", "detail": "越界、重叠、间距、对齐、字号、溢出与变形"},
                            {"value": "0 误报", "label": "OOXML 结构校验", "detail": "6 位色值与关系完整性自动把关"},
                        ],
                    }},
                    {"prototype": "chart", "slots": {
                        "title": "各阶段耗时对比",
                        "chartType": "col",
                        "stacked": True,
                        "categories": ["试做页", "全量页", "返工轮"],
                        "series": [
                            {"name": "排版", "values": [12, 18, 5]},
                            {"name": "质检", "values": [6, 9, 4]},
                        ],
                        "takeaways": ["原型化排版大幅压缩单页微调耗时。", "测量层前置拦截溢出与错位问题。"],
                        "source": "内部压测记录",
                    }},
                    {"prototype": "table", "slots": {
                        "title": "交付物与验收标准",
                        "headers": ["交付文件", "用途", "验收门禁"],
                        "rows": [
                            ["style.json", "锁定风格真源", "禁止页面硬编码色值"],
                            ["content.json", "结构化槽位内容", "无占位词与数据来源完整"],
                            ["deck.pptx", "最终可编辑文稿", "测量层 0 错误且结构通过"],
                        ],
                        "source": "pptx-studio 规范",
                    }},
                    {"prototype": "closing", "slots": {
                        "title": "感谢审阅",
                        "subtitle": "所有页面均通过测量层、视觉层与结构校验",
                        "nextSteps": ["确认最终交付版本", "按需同步导出 PDF 归档"],
                        "contact": "pptx-studio · 2026",
                    }},
                ],
            }
            style_path = tmp_dir / "style.json"
            content_path = tmp_dir / "content.json"
            out_pptx = tmp_dir / "deck.pptx"
            style_path.write_text(json.dumps(style, ensure_ascii=False), encoding="utf-8")
            content_path.write_text(json.dumps(content, ensure_ascii=False), encoding="utf-8")

            res = subprocess.run(
                ["node", str(SCRIPTS_DIR / "build.js"), "--style", str(style_path), "--content", str(content_path), "--out", str(out_pptx)],
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(res.returncode, 0, f"build.js failed: {res.stderr}\n{res.stdout}")

            m_rep = measure_pptx.measure_pptx(out_pptx)
            self.assertEqual(m_rep["error_count"], 0, f"Measure errors on built deck: {m_rep['issues']}")

            t_rep = slide_text.inspect_slide_text(out_pptx)
            self.assertEqual(t_rep["status"], "pass", f"Placeholder hits: {t_rep['placeholder_hits']}")

            v_rep = validate_mod.validate_pptx(out_pptx)
            self.assertEqual(v_rep["status"], "pass", f"OOXML validate errors: {v_rep['errors']}")


if __name__ == "__main__":
    unittest.main()
