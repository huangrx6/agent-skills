"""Unit and integration tests for ppt-authoring v3 capabilities."""
from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "skills/ppt-authoring/scripts"


def _load(name: str):
    path = SCRIPTS / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"_ppt_v3_{name}", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


taste_deal = _load("taste_deal")
style_board = _load("style_board")
slot_budget = _load("slot_budget")
autofit_check = _load("autofit_check")
pptx_hybrid = _load("pptx_hybrid")
pptx_inject = _load("pptx_inject")
pptx_patch = _load("pptx_patch")
pptx_validate = _load("pptx_validate")
soffice_safe = _load("soffice_safe")
brand_kit = _load("brand_kit")
icons_mod = _load("icons")
rhythm_check = _load("rhythm_check")
web_deck = _load("web_deck")


SAMPLE_V3_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>PPT v3 Smoke Deck</title>
<style>
  :root {
    --bg: #F7F4EE;
    --surface: #FFFFFF;
    --text: #1C1B18;
    --muted: #5D584F;
    --accent: #C83E2B;
  }
  section.slide {
    background: var(--bg);
    color: var(--text);
    font-family: "PingFang SC", "Noto Sans SC", sans-serif;
    padding: 64px 72px;
    display: grid;
    grid-template-rows: auto 1fr auto;
    gap: 28px;
  }
  h1 { font-size: 56px; margin: 0; line-height: 1.15; }
  h2 { font-size: 38px; margin: 0; line-height: 1.2; }
  p { font-size: 22px; line-height: 1.5; margin: 0; color: var(--muted); }
  .card {
    background: var(--surface);
    border: 1px solid rgba(28, 27, 24, 0.14);
    border-radius: 12px;
    padding: 28px;
  }
  .cols { display: grid; grid-template-columns: 1fr 1fr; gap: 28px; align-items: stretch; }
  .kpi { font-size: 68px; font-weight: 800; color: var(--accent); font-variant-numeric: tabular-nums; }
</style>
</head>
<body>
  <section class="slide" data-slide="1" data-title="封面" data-enter="1.2" data-hold="2">
    <div style="font-size:16px;color:var(--accent);font-weight:700;">01 / ARCHITECTURE</div>
    <div style="display:flex;flex-direction:column;justify-content:center;gap:20px;">
      <h1 data-morph="hero-title" data-reveal="rise" data-at="0.05" data-duration="0.6">AI Agent 工程架构升级</h1>
      <p data-reveal="fade" data-at="0.2" data-duration="0.5">从脆弱手工调参走向确定性闭环交付</p>
    </div>
    <div style="font-size:16px;color:var(--muted);">2026 Q3 · 工程效能组</div>
  </section>
  <section class="slide" data-slide="2" data-title="核心收益" data-enter="1.2" data-hold="2">
    <h2 data-morph="hero-title">关键效能指标全面跃升</h2>
    <div class="cols">
      <div class="card" data-step="1" data-focus-group="metrics">
        <div class="kpi" data-count-to="42" data-prefix="+" data-suffix="%">+42%</div>
        <p style="margin-top:12px;">端到端交付速度提升，大幅减少布局返工</p>
      </div>
      <div class="card" data-step="2" data-focus-group="metrics">
        <svg viewBox="0 0 240 120" width="240" height="120" aria-hidden="true">
          <rect x="20" y="60" width="40" height="50" fill="#C83E2B" data-grow="y" data-at="0.1" data-duration="0.6" />
          <rect x="90" y="30" width="40" height="80" fill="#264653" data-grow="y" data-at="0.2" data-duration="0.6" />
          <path d="M 20 80 L 110 40 L 210 18" fill="none" stroke="#C83E2B" stroke-width="4" data-draw="1" data-at="0.2" data-duration="0.7" />
        </svg>
        <p style="margin-top:12px;">可编辑 PPTX 与演示 PDF 一次通过视觉验收</p>
      </div>
    </div>
    <div style="font-size:15px;color:var(--muted);">Source: Q3 Engineering Telemetry</div>
  </section>
</body>
</html>
"""


class TestTasteDeal(unittest.TestCase):
    def test_24_seeds_and_5_axes_loaded(self) -> None:
        axes, seeds = taste_deal.load_library()
        self.assertEqual(set(axes.keys()), {"surface", "chroma", "typography", "layout_grammar", "motif"})
        self.assertGreaterEqual(len(seeds), 24)

    def test_brand_derivation_enforces_wcag_contrast(self) -> None:
        # Very light yellow on light background must darken to stay WCAG AA readable
        dirs = taste_deal.deal_directions(seed_id="swiss-boardroom", brand="#F5E663")
        self.assertEqual(len(dirs), 1)
        self.assertGreaterEqual(dirs[0]["contrast"]["accentOnBg"], 4.5)
        self.assertGreaterEqual(dirs[0]["contrast"]["textOnBg"], 4.5)

    def test_history_avoids_immediate_repetition(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            hist = Path(tmp) / ".ppt-history.json"
            first = taste_deal.deal_directions(topic="AI 架构", pick=3, history_path=hist, record_history=True)
            second = taste_deal.deal_directions(topic="AI 架构", pick=3, history_path=hist, record_history=True)
            first_ids = {d["id"] for d in first}
            second_ids = {d["id"] for d in second}
            self.assertNotEqual(first_ids, second_ids)

    def test_custom_5axis_mix(self) -> None:
        dirs = taste_deal.deal_directions(
            custom_axes={"surface": "obsidian-stage", "chroma": "amber-brass", "motif": "corner-brackets"}
        )
        self.assertEqual(dirs[0]["axes"]["surface"], "obsidian-stage")
        self.assertEqual(dirs[0]["polarity"], "dark")

    def test_enterprise_register_and_brand_kit(self) -> None:
        dirs = taste_deal.deal_directions(register="enterprise", pick=3)
        self.assertEqual(len(dirs), 3)
        self.assertTrue(all(d["axes"]["layout_grammar"] == "enterprise-master" for d in dirs))
        with tempfile.TemporaryDirectory() as tmp:
            # Verify all 5 enterprise archetypes emit distinct master header CSS
            headers = set()
            for arch in brand_kit.ENTERPRISE_ARCHETYPES:
                kit_path = Path(tmp) / f"{arch}.json"
                css_path = Path(tmp) / f"{arch}.css"
                self.assertEqual(brand_kit.main(["--init", str(kit_path), "--archetype", arch, "--company", "Acme"]), 0)
                self.assertEqual(brand_kit.main(["--emit-css", str(kit_path), "-o", str(css_path)]), 0)
                css_txt = css_path.read_text(encoding="utf-8")
                self.assertIn("--brand-primary", css_txt)
                headers.add(css_txt)
            self.assertEqual(len(headers), 5)

            # Verify --from-pptx reverse extraction from a real generated .pptx
            from pptx import Presentation
            tpl_pptx = Path(tmp) / "corp-template.pptx"
            prs = Presentation()
            prs.slides.add_slide(prs.slide_layouts[6])
            prs.save(str(tpl_pptx))
            pptx_validate.clean_and_apply_theme(tpl_pptx, {"--accent": "#0058A7", "--secondary": "#EB6100"})
            kit = brand_kit.extract_from_pptx(tpl_pptx, Path(tmp) / "extracted", company_override="TestCorp")
            self.assertEqual(kit["company"], "TestCorp")
            self.assertEqual(kit["colors"]["primary"], "#0058A7")


class TestSlotBudget(unittest.TestCase):
    def test_cjk_latin_weighting_and_verdicts(self) -> None:
        ok = slot_budget.evaluate_text("简短有力的核心结论", 680, 460, 22)
        self.assertEqual(ok["verdict"], "ok")
        over = slot_budget.evaluate_text("这是一段非常长的中文说明文字" * 40, 310, 120, 22)
        self.assertEqual(over["verdict"], "split")
        self.assertGreater(over["utilization"], 1.15)

    def test_outline_audit_flags_overloaded_slide(self) -> None:
        report = slot_budget.check_outline({
            "slides": [
                {"title": "精炼标题", "slots": [{"slot": "three_col_card", "text": "要点内容适中"}]},
                {"title": "超载页", "slots": [{"slot": "kpi_label", "text": "超长说明" * 30}]},
            ]
        })
        self.assertEqual(report["status"], "split")


class TestStyleBoardAndPipeline(unittest.TestCase):
    def test_style_board_generates_html_and_png(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_html = Path(tmp) / "style-board.html"
            out_png = Path(tmp) / "style-board.png"
            out_json = Path(tmp) / "direction.json"
            rc = style_board.main([
                "--title", "测试视觉选样板",
                "--subtitle", "快速定调验证",
                "--out", str(out_html),
                "--png", str(out_png),
                "--json", str(out_json),
            ])
            self.assertEqual(rc, 0)
            self.assertTrue(out_html.is_file())
            self.assertTrue(out_png.is_file() and out_png.stat().st_size > 10_000)
            data = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(len(data["directions"]), 3)
            self.assertNotIn("+42%", out_html.read_text(encoding="utf-8"))
            self.assertNotIn("关键论据与结构化洞察", out_html.read_text(encoding="utf-8"))

    def test_written_autofit_survives_fresh_browser_on_multiple_slides(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            deck = Path(tmp) / "deck.html"
            report_path = Path(tmp) / "autofit.json"
            slides = "".join(
                f'<section class="slide" data-slide="{page}" data-title="第 {page} 页">'
                f'<div class="probe-card" style="top:{top}px"><div>布局验证</div></div></section>'
                for page, top in enumerate((790, 790, 700), start=1)
            )
            source = f"""<!doctype html><html lang="zh"><head><meta charset="utf-8"><title>Auto-Fit</title>
<style>.probe-card {{position:absolute; left:100px; padding:30px;}}
.probe-card > div {{height:60px; font-size:24px; line-height:30px;}}</style></head>
<body>{slides}</body></html>"""
            deck.write_text(web_deck.compile_html(source), encoding="utf-8")
            self.assertEqual(autofit_check.main([str(deck)]), 1)
            args = [str(deck), "--autofit", "--write", "--json", str(report_path)]
            self.assertEqual(autofit_check.main(args), 0)
            report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual([item["autofitApplied"] for item in report["slides"]],
                             ["tighten-pad", "tighten-pad", None])
            written = deck.read_bytes()
            self.assertEqual(autofit_check.main([str(deck)]), 0)
            self.assertEqual(autofit_check.main(args), 0)
            self.assertEqual(deck.read_bytes(), written)

    def test_compile_autofit_and_hybrid_pptx_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "source.html"
            deck = Path(tmp) / "deck.html"
            pptx_out = Path(tmp) / "deck.pptx"
            theme_json = Path(tmp) / "direction.json"
            options = Path(tmp) / "style-options.json"
            dirs = [taste_deal.deal_directions(seed_id=seed)[0]
                    for seed in ("swiss-boardroom", "editorial-paper")]
            self.assertNotEqual(dirs[0]["tokens"]["--accent"], dirs[1]["tokens"]["--accent"])
            options.write_text(json.dumps({"directions": dirs}, ensure_ascii=False), encoding="utf-8")
            self.assertEqual(style_board.main([
                "--select", "B", "--from-json", str(options), "--json", str(theme_json),
            ]), 0)
            self.assertEqual(json.loads(theme_json.read_text(encoding="utf-8"))["id"], dirs[1]["id"])

            src.write_text(SAMPLE_V3_HTML, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "needs one selected direction"):
                web_deck.compile_html(SAMPLE_V3_HTML, theme_json=options)
            with self.assertRaises(SystemExit):
                pptx_hybrid.main([str(src), "-o", str(pptx_out), "--theme-json", str(options)])
            self.assertFalse(pptx_out.exists())
            compiled = web_deck.compile_html(SAMPLE_V3_HTML, theme_json=theme_json)
            self.assertIn(f"--accent: {dirs[1]['tokens']['--accent']};", compiled)
            self.assertIn("expoOut", compiled)
            self.assertIn("paintMorph", compiled)
            self.assertIn("paintSteps", compiled)
            deck.write_text(compiled, encoding="utf-8")

            # 1. Autofit check
            rc_af = autofit_check.main([str(deck), "--autofit", "--json", str(Path(tmp) / "af.json")])
            self.assertEqual(rc_af, 0)

            # 2. Hybrid editable PPTX with theme1.xml writeback + Morph XML
            rc_hx = pptx_hybrid.main([str(deck), "-o", str(pptx_out), "--theme-json", str(theme_json)])
            self.assertEqual(rc_hx, 0)
            self.assertTrue(pptx_out.is_file())

            # Verify OOXML integrity, Morph transition XML, and clean ZIP (0 directory entries)
            val = pptx_validate.validate_pptx(pptx_out)
            self.assertEqual(val["status"], "pass", val)
            self.assertEqual(val["slideCount"], 2)
            with zipfile.ZipFile(pptx_out, "r") as zf:
                self.assertEqual([i.filename for i in zf.infolist() if i.is_dir()], [])
                accent = ElementTree.fromstring(zf.read("ppt/theme/theme1.xml")).find(
                    ".//a:accent1/a:srgbClr", {"a": pptx_validate.A_NS})
                self.assertEqual(accent.attrib["val"], dirs[1]["tokens"]["--accent"].lstrip("#").upper())
                s2_xml = zf.read("ppt/slides/slide2.xml").decode("utf-8")
                self.assertIn("morph", s2_xml)
                self.assertIn("!!actor-hero-title", s2_xml)


SAMPLE_RICH_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>Native Elements Deck</title>
<style>
  body { margin: 0; font-family: Arial, "PingFang SC", sans-serif; }
  section.slide { width: 1600px; height: 900px; padding: 64px; box-sizing: border-box; background: #FFFFFF; color: #141923; display: flex; flex-direction: column; gap: 24px; }
  h1 { margin: 0; font-size: 38px; }
  .grid { display: grid; grid-template-columns: 1fr 1fr; gap: 36px; flex: 1; }
  table { width: 100%; border-collapse: collapse; font-size: 18px; }
  th { background: #EBF5FB; color: #0F2744; padding: 12px; text-align: left; border-bottom: 2px solid #0085CC; }
  tbody th { background: transparent; }
  td { padding: 12px; border-bottom: 1px solid #D9E4F0; }
  .chart-box { width: 100%; height: 420px; background: #F8FAFC; }
</style>
</head>
<body>
<section class="slide" data-slide="1" data-title="原生图表与表格交付验证">
  <h1>原生图表与表格导出后可直接在 PowerPoint 中编辑数据</h1>
  <div class="grid">
    <table>
      <thead><tr><th>区域</th><th>算力规模</th><th>达成率</th></tr></thead>
      <tbody>
        <tr><th scope="row">华东节点</th><td>12.4 EFLOPS</td><td><span>104%</span><span style="margin-left:7px">99%</span></td></tr>
        <tr><td>华南节点</td><td>9.8 EFLOPS</td><td>101%</td></tr>
      </tbody>
    </table>
    <div class="chart-box" data-pptx-chart='{"type":"col","title":"季度营收增长（亿元）","categories":["Q1","Q2","Q3","Q4"],"series":[{"name":"智算收入","values":[18.2,24.5,31.0,39.4],"color":"#0085CC"},{"name":"AI 服务","values":[9.1,13.6,18.9,25.2],"color":"#8DC641"}]}'></div>
  </div>
  <aside class="notes">第一页讲稿备注：强调 PowerPoint 双击图表即可编辑 Excel 数据表。</aside>
</section>
</body>
</html>
"""


class TestEnterpriseNativeAndTools(unittest.TestCase):
    def test_hybrid_native_table_chart_notes_and_aesthetics(self) -> None:
        from pptx import Presentation

        with tempfile.TemporaryDirectory() as tmp:
            deck = Path(tmp) / "rich-deck.html"
            pptx_out = Path(tmp) / "rich-deck.pptx"
            af_json = Path(tmp) / "af.json"

            compiled = web_deck.compile_html(SAMPLE_RICH_HTML)
            self.assertIn("toggleOverview", compiled)
            self.assertIn("openPresenter", compiled)
            self.assertIn("toggleLaser", compiled)
            deck.write_text(compiled, encoding="utf-8")

            rc_af = autofit_check.main([str(deck), "--json", str(af_json)])
            self.assertEqual(rc_af, 0)
            af = json.loads(af_json.read_text(encoding="utf-8"))
            self.assertIn("aesthetics", af["slides"][0])
            self.assertGreaterEqual(af["slides"][0]["aesthetics"]["whitespacePct"], 0)

            rc_hx = pptx_hybrid.main([str(deck), "-o", str(pptx_out)])
            self.assertEqual(rc_hx, 0)

            prs = Presentation(str(pptx_out))
            s1 = prs.slides[0]
            tables = [sh for sh in s1.shapes if sh.has_table]
            charts = [sh for sh in s1.shapes if sh.has_chart]
            self.assertEqual(len(tables), 1)
            self.assertEqual(tables[0].table.cell(1, 0).text, "华东节点")
            from pptx.enum.dml import MSO_FILL_TYPE
            self.assertEqual(tables[0].table.cell(1, 0).fill.type, MSO_FILL_TYPE.BACKGROUND)
            self.assertEqual(str(tables[0].table.cell(0, 0).fill.fore_color.rgb), "EBF5FB")
            self.assertEqual(tables[0].table.cell(1, 2).text, "104% 99%")
            self.assertEqual(len(charts), 1)
            self.assertEqual(len(charts[0].chart.series), 2)
            self.assertIn("Excel 数据表", s1.notes_slide.notes_text_frame.text)
            with zipfile.ZipFile(pptx_out, "r") as archive:
                ns = {"a": pptx_validate.A_NS}
                xml = ElementTree.fromstring(archive.read("ppt/slides/slide1.xml"))
                runs = {run.findtext("a:t", namespaces=ns): run for run in xml.findall(".//a:r", ns)}
                for content in ("华东节点", "原生图表与表格导出后可直接在 PowerPoint 中编辑数据"):
                    self.assertEqual(runs[content].find("a:rPr/a:latin", ns).get("typeface"), "Arial")
                    self.assertEqual(runs[content].find("a:rPr/a:ea", ns).get("typeface"), "PingFang SC")

    def test_pptx_inject_and_patch_roundtrip(self) -> None:
        from pptx import Presentation

        with tempfile.TemporaryDirectory() as tmp:
            tpl = Path(tmp) / "corp-template.pptx"
            injected = Path(tmp) / "injected.pptx"
            patched = Path(tmp) / "patched.pptx"

            # Build a realistic corporate template with a demo slide
            p0 = Presentation()
            s0 = p0.slides.add_slide(p0.slide_layouts[0])
            s0.shapes.title.text = "模板示例封面"
            p0.save(str(tpl))

            info = pptx_inject.inspect_template(tpl)
            self.assertGreaterEqual(info["layoutCount"], 2)

            spec = {
                "slides": [
                    {"role": "cover", "title": "2026 年度智算规划", "subtitle": "集团战略部", "notes": "开场白备注"},
                    {
                        "role": "content",
                        "title": "区域算力指标达成情况",
                        "table": {"headers": ["指标", "目标", "实际"], "rows": [["PUE", "1.25", "1.18"], ["利用率", "75%", "84%"]]},
                        "notes": "第二页数据口径备注",
                    },
                    {
                        "role": "blank",
                        "chart": {
                            "type": "col",
                            "title": "季度增长",
                            "categories": ["Q1", "Q2"],
                            "series": [{"name": "收入", "values": [10, 20], "color": "#0085CC"}],
                        },
                    },
                ]
            }
            res_inj = pptx_inject.inject_slides(tpl, spec, injected)
            self.assertEqual(res_inj["slides"], 3)
            self.assertEqual(res_inj["tables"], 1)
            self.assertEqual(res_inj["charts"], 1)

            # Dump & surgically patch existing PPTX
            dumped = pptx_patch.dump_deck(injected)
            self.assertEqual(dumped["slideCount"], 3)
            tbl_name = next(sh["name"] for sh in dumped["slides"][1]["shapes"] if "table" in sh)
            ch_name = next(sh["name"] for sh in dumped["slides"][2]["shapes"] if "chart" in sh)

            patch_ops = [
                {"op": "replace_text", "old": "2026 年度智算规划", "new": "2027 年度智算规划"},
                {"op": "set_table_cell", "slide": 2, "shape_name": tbl_name, "row": 1, "col": 2, "text": "1.15"},
                {
                    "op": "update_chart",
                    "slide": 3,
                    "shape_name": ch_name,
                    "categories": ["Q1", "Q2", "Q3"],
                    "series": [{"name": "收入", "values": [12, 24, 38]}],
                },
                {"op": "set_notes", "slide": 1, "text": "更新后的开场白"},
            ]
            res_patch = pptx_patch.apply_patch(injected, patch_ops, patched)
            self.assertEqual(res_patch["opsApplied"], 4)
            self.assertEqual(res_patch["warnings"], [])

            dumped2 = pptx_patch.dump_deck(patched)
            self.assertIn("2027 年度智算规划", dumped2["slides"][0]["shapes"][0]["text"])
            self.assertEqual(dumped2["slides"][0]["notes"], "更新后的开场白")
            t2 = next(sh["table"] for sh in dumped2["slides"][1]["shapes"] if "table" in sh)
            self.assertEqual(t2["cells"][1][2], "1.15")
            c2 = next(sh["chart"] for sh in dumped2["slides"][2]["shapes"] if "chart" in sh)
            self.assertEqual(c2["series"][0]["values"], [12.0, 24.0, 38.0])

    def test_icons_catalog_and_story_audit(self) -> None:
        self.assertGreaterEqual(len(icons_mod.ICONS), 50)
        svg = icons_mod.icon_svg("shield-check", size=28, color="#0085CC")
        self.assertIn('viewBox="0 0 24 24"', svg)
        self.assertIn('stroke="#0085CC"', svg)

        with tempfile.TemporaryDirectory() as tmp:
            h = Path(tmp) / "story.html"
            h.write_text(
                '<section class="slide" data-title="封面"><h1>封面</h1></section>'
                '<section class="slide" data-title="现状分析"><h2>现状分析</h2><table class="t"><tr><td>1</td></tr></table></section>'
                '<section class="slide" data-title="统一网关将交付周期压降 85%"><h2>统一网关将交付周期压降 85%</h2><div class="stat">85%</div></section>',
                encoding="utf-8",
            )
            rc = rhythm_check.main([str(h), "--story-audit"])
            self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
