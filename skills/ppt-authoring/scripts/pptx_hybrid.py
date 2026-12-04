#!/usr/bin/env python3
"""Hybrid-fidelity editable .pptx exporter for free-composition HTML decks.

Converts any 1600x900 HTML deck into an editable 16:9 PowerPoint (.pptx):
  1. Opens the HTML deck once in headless Chrome CDP (via websockets + browser.py).
  2. Freezes animations / settles final frame and extracts every visible text block,
     computed font/size/weight/color/alignment, and [data-morph] actor via pptx_dom_extract.js.
  3. Temporarily hides extracted text to capture a 2x crisp clean backdrop PNG per slide
     (preserving CSS gradients, soft shadows, SVG diagrams, charts, and rounded cards
     without double-rendered text!).
  4. Overlays 100% native editable PowerPoint text boxes at exact 16:9 EMU coordinates.
  5. Maps consecutive-slide [data-morph="<id>"] actors to PowerPoint native Morph
     naming (`!!actor-<id>`) + slide Morph transition XML (`<p159:morph>`), with off-stage
     ghost exit shapes at x=36cm so exiting elements glide out smoothly in PowerPoint.
  6. Runs `pptx_validate.py` (`--clean` + optional `theme1.xml` writeback + OOXML guard).

Usage:
    python3 scripts/pptx_hybrid.py deck.html -o deck.pptx
    python3 scripts/pptx_hybrid.py deck.html -o deck.pptx --theme-json direction.json --morph
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import importlib.util
import io
import json
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from functools import cache
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
EXTRACT_JS_PATH = HERE / "pptx_dom_extract.js"

# 1600x900 px mapped onto PowerPoint widescreen 13.333333 in x 7.5 in
SLIDE_W_IN = 13.3333333333
SLIDE_H_IN = 7.5
PX_TO_IN = SLIDE_W_IN / 1600.0
PX_TO_PT = PX_TO_IN * 72.0  # 0.6 pt per 1600x900 CSS px
CJK_TEXT = re.compile(r"[\u3000-\u30ff\u3400-\u9fff\uac00-\ud7a3\U00020000-\U000323af]")


@cache
def _load(name: str):
    path = HERE / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"_ph_{name}", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


browser = _load("browser")
pptx_validate = _load("pptx_validate")


@cache
def _east_asian_family(font_stack: str):
    return _load("pptx_native").east_asian_family(font_stack)


def _set_run_font_family(run, data):
    family = data.get("fontFamily") or "PingFang SC"
    run.font.name = family
    if CJK_TEXT.search(run.text):
        face = _east_asian_family(data.get("fontStack") or family)
        if face:
            _load("pptx_native").set_east_asian_font(run, face)


def _connect():
    for name in ("websockets.asyncio.client", "websockets"):
        try:
            return __import__(name, fromlist=["connect"]).connect
        except ImportError:
            continue
    raise RuntimeError("websockets is required for pptx_hybrid.py")


async def _extract_with_backdrops(html_path: Path, chrome: str, *, scale: int = 2, capture_backdrops: bool = True) -> list[dict[str, Any]]:
    connect = _connect()
    extract_js = EXTRACT_JS_PATH.read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory(prefix="ppt-hx-") as profile:
        proc = subprocess.Popen(
            [
                chrome,
                "--headless=new",
                "--disable-gpu",
                "--hide-scrollbars",
                "--remote-debugging-port=0",
                f"--user-data-dir={profile}",
                "about:blank",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        ws_url = None
        deadline = time.monotonic() + 15.0
        try:
            port_file = Path(profile) / "DevToolsActivePort"
            while time.monotonic() < deadline:
                if port_file.is_file():
                    lines = port_file.read_text(encoding="utf-8").splitlines()
                    if lines:
                        port = int(lines[0].strip())
                        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=2) as resp:
                            targets = json.loads(resp.read().decode("utf-8"))
                        page = next((t for t in targets if t.get("type") == "page"), None)
                        if page and page.get("webSocketDebuggerUrl"):
                            ws_url = page["webSocketDebuggerUrl"]
                            break
                time.sleep(0.1)
            if not ws_url:
                raise RuntimeError("Failed to connect to headless Chrome CDP for pptx_hybrid")

            async with connect(ws_url, max_size=64 * 1024 * 1024) as ws:
                seq = 0

                async def call(method: str, params: dict | None = None) -> dict:
                    nonlocal seq
                    seq += 1
                    cid = seq
                    await ws.send(json.dumps({"id": cid, "method": method, "params": params or {}}))
                    while True:
                        msg = json.loads(await ws.recv())
                        if msg.get("id") == cid:
                            if "error" in msg:
                                raise RuntimeError(f"CDP {method} failed: {msg['error']}")
                            return msg.get("result", {})

                async def eval_js(expr: str, await_promise: bool = False) -> Any:
                    res = await call("Runtime.evaluate", {
                        "expression": expr,
                        "returnByValue": True,
                        "awaitPromise": await_promise,
                    })
                    if "exceptionDetails" in res:
                        raise RuntimeError(f"JS error: {res['exceptionDetails']}")
                    return res.get("result", {}).get("value")

                await call("Page.enable")
                await call("Emulation.setDeviceMetricsOverride", {
                    "width": 1600, "height": 900, "deviceScaleFactor": scale, "mobile": False,
                })
                await call("Page.navigate", {"url": html_path.resolve().as_uri()})
                for _ in range(60):
                    if await eval_js("document.readyState === 'complete'"):
                        break
                    await asyncio.sleep(0.08)
                await eval_js("""
                  (async () => {
                    if (window.__deck_charts_ready) { try { await window.__deck_charts_ready; } catch(e) {} }
                    if (document.fonts) await document.fonts.ready;
                    if (window.__deck_ui && window.__deck_ui.setMode) window.__deck_ui.setMode('scroll');
                    document.documentElement.style.setProperty('--deck-web-scale', '1');
                    document.querySelectorAll('.deck-web-frame').forEach(f => { f.style.display = 'block'; });
                    return true;
                  })()
                """, await_promise=True)

                await eval_js(extract_js)
                slides_data = await eval_js("window.__pptExtractSlides()")

                if capture_backdrops and slides_data:
                    await eval_js("window.__pptToggleTextForBackdrop(true)")
                    # Switch to present/record single-slide view for crisp 1600x900 viewport capture
                    await eval_js("""
                      (() => {
                        document.documentElement.dataset.deckMode = 'record';
                        document.documentElement.style.setProperty('--deck-web-scale', '1');
                      })()
                    """)
                    for idx, sdata in enumerate(slides_data):
                        if not sdata.get("hasComplexBackdrop"):
                            sdata["backdropPng"] = None
                            continue
                        await eval_js(f"""
                          (() => {{
                            const frames = document.querySelectorAll('.deck-web-frame');
                            if (frames.length) {{
                              frames.forEach((f, i) => {{
                                f.style.display = i === {idx} ? 'block' : 'none';
                                f.toggleAttribute('data-active', i === {idx});
                              }});
                            }} else {{
                              document.querySelectorAll('section.slide').forEach((s, i) => {{
                                s.style.display = i === {idx} ? 'block' : 'none';
                              }});
                            }}
                            window.scrollTo(0, 0);
                          }})()
                        """)
                        await asyncio.sleep(0.04)
                        shot = await call("Page.captureScreenshot", {"format": "png"})
                        sdata["backdropPng"] = base64.b64decode(shot["data"])
                    await eval_js("window.__pptToggleTextForBackdrop(false)")

                return slides_data
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()


def _attach_morph_transition(slide) -> None:
    """Attach PowerPoint native Morph transition (<p159:morph>) to slide XML."""
    from lxml import etree

    P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
    MC_NS = "http://schemas.openxmlformats.org/markup-compatibility/2006"
    P14_NS = "http://schemas.microsoft.com/office/powerpoint/2010/main"
    P159_NS = "http://schemas.microsoft.com/office/powerpoint/2015/09/main"

    sld = slide._element
    alt = etree.Element(f"{{{MC_NS}}}AlternateContent", nsmap={"mc": MC_NS})
    choice = etree.SubElement(alt, f"{{{MC_NS}}}Choice", Requires="p159", nsmap={"p159": P159_NS})
    trans = etree.SubElement(choice, f"{{{P_NS}}}transition", spd="med", nsmap={"p14": P14_NS})
    trans.set(f"{{{P14_NS}}}dur", "700")
    etree.SubElement(trans, f"{{{P159_NS}}}morph", option="byObject")

    fallback = etree.SubElement(alt, f"{{{MC_NS}}}Fallback")
    fb_trans = etree.SubElement(fallback, f"{{{P_NS}}}transition", spd="med")
    etree.SubElement(fb_trans, f"{{{P_NS}}}fade")
    sld.append(alt)


def _parse_hex_rgb(val: Any):
    from pptx.dml.color import RGBColor

    if isinstance(val, (list, tuple)) and len(val) >= 3:
        return RGBColor(int(val[0]), int(val[1]), int(val[2]))
    if isinstance(val, str):
        s = val.strip().lstrip("#")
        if len(s) == 6:
            return RGBColor(int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
    return None


def _set_cell_bottom_border(cell, rgb_hex: str, width_emu: int = 9525) -> None:
    """Apply crisp bottom hairline border to an OOXML table cell (<a:tcPr>/<a:lnB>)."""
    from lxml import etree

    A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
    tcPr = cell._tc.get_or_add_tcPr()
    for tag in ("lnL", "lnR", "lnT", "lnB"):
        old = tcPr.find(f"{{{A_NS}}}{tag}")
        if old is not None:
            tcPr.remove(old)
    for tag in ("lnL", "lnR", "lnT"):
        ln = etree.SubElement(tcPr, f"{{{A_NS}}}{tag}", w="0")
        etree.SubElement(ln, f"{{{A_NS}}}noFill")
    lnB = etree.SubElement(tcPr, f"{{{A_NS}}}lnB", w=str(width_emu))
    solid = etree.SubElement(lnB, f"{{{A_NS}}}solidFill")
    etree.SubElement(solid, f"{{{A_NS}}}srgbClr", val=rgb_hex.lstrip("#").upper())


def _add_native_table(slide, tdata: dict[str, Any], slide_idx: int, align_map: dict[str, Any]) -> None:
    from pptx.dml.color import RGBColor
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
    from pptx.util import Inches, Pt

    num_rows = int(tdata.get("numRows", 0))
    num_cols = int(tdata.get("numCols", 0))
    if num_rows <= 0 or num_cols <= 0:
        return

    x_in = max(0.0, tdata["x"] * PX_TO_IN)
    y_in = max(0.0, tdata["y"] * PX_TO_IN)
    w_in = max(0.8, min(SLIDE_W_IN - x_in, tdata["w"] * PX_TO_IN))
    h_in = max(0.4, min(SLIDE_H_IN - y_in, tdata["h"] * PX_TO_IN))

    shape = slide.shapes.add_table(num_rows, num_cols, Inches(x_in), Inches(y_in), Inches(w_in), Inches(h_in))
    shape.name = f"Table_{slide_idx + 1}_{tdata.get('id', 1)}"
    tbl = shape.table
    tbl.first_row = True
    tbl.horz_banding = False

    col_widths = tdata.get("colWidthsPx") or []
    if len(col_widths) == num_cols and sum(col_widths) > 0:
        scale = w_in / (sum(col_widths) * PX_TO_IN)
        for ci, cw in enumerate(col_widths):
            tbl.columns[ci].width = Inches(max(0.35, cw * PX_TO_IN * scale))
    else:
        for ci in range(num_cols):
            tbl.columns[ci].width = Inches(w_in / num_cols)

    occupied: set[tuple[int, int]] = set()
    rows = tdata.get("rows") or []
    for ri, row in enumerate(rows[:num_rows]):
        rh = row.get("heightPx")
        if rh and rh > 8:
            tbl.rows[ri].height = Inches(max(0.24, rh * PX_TO_IN))
        ci = 0
        for cdata in row.get("cells") or []:
            while (ri, ci) in occupied and ci < num_cols:
                ci += 1
            if ci >= num_cols:
                break
            cspan = max(1, min(num_cols - ci, int(cdata.get("colSpan", 1))))
            rspan = max(1, min(num_rows - ri, int(cdata.get("rowSpan", 1))))
            for dr in range(rspan):
                for dc in range(cspan):
                    occupied.add((ri + dr, ci + dc))
            cell = tbl.cell(ri, ci)
            if cspan > 1 or rspan > 1:
                try:
                    cell.merge(tbl.cell(ri + rspan - 1, ci + cspan - 1))
                except Exception:
                    pass

            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.margin_left = Inches(0.08)
            cell.margin_right = Inches(0.08)
            cell.margin_top = Inches(0.04)
            cell.margin_bottom = Inches(0.04)

            bg_rgb = _parse_hex_rgb(cdata.get("bg"))
            if bg_rgb is not None:
                cell.fill.solid()
                cell.fill.fore_color.rgb = bg_rgb
            else:
                cell.fill.background()

            bcol = cdata.get("borderColor")
            if isinstance(bcol, (list, tuple)) and len(bcol) >= 3:
                bhex = f"{int(bcol[0]):02X}{int(bcol[1]):02X}{int(bcol[2]):02X}"
            else:
                bhex = "CBD5E1" if not cdata.get("isHeader") else "334155"
            _set_cell_bottom_border(cell, bhex, width_emu=19050 if cdata.get("isHeader") else 9525)

            tf = cell.text_frame
            tf.word_wrap = True
            lines = str(cdata.get("text", "")).split("\n")
            fg_rgb = _parse_hex_rgb(cdata.get("color")) or RGBColor(24, 24, 27)
            for li, line in enumerate(lines):
                p = tf.paragraphs[0] if li == 0 else tf.add_paragraph()
                p.alignment = align_map.get(str(cdata.get("align", "left")).lower(), PP_ALIGN.LEFT)
                run = p.add_run()
                run.text = line
                _set_run_font_family(run, cdata)
                fpx = float(cdata.get("fontSizePx") or 16)
                run.font.size = Pt(max(8.0, round(fpx * PX_TO_PT, 1)))
                run.font.bold = bool(cdata.get("isHeader")) or int(cdata.get("fontWeight", 400)) >= 600
                run.font.color.rgb = fg_rgb
            ci += cspan


def _add_native_chart(slide, cdata: dict[str, Any], slide_idx: int) -> None:
    from pptx.chart.data import CategoryChartData
    from pptx.dml.color import RGBColor
    from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION
    from pptx.util import Inches, Pt

    spec = cdata.get("spec") or {}
    categories = [str(c) for c in (spec.get("categories") or [])]
    series_list = spec.get("series") or []
    if not categories or not series_list:
        return

    ctype_map = {
        "col": XL_CHART_TYPE.COLUMN_CLUSTERED,
        "column": XL_CHART_TYPE.COLUMN_CLUSTERED,
        "stacked_col": XL_CHART_TYPE.COLUMN_STACKED,
        "bar": XL_CHART_TYPE.BAR_CLUSTERED,
        "stacked_bar": XL_CHART_TYPE.BAR_STACKED,
        "line": XL_CHART_TYPE.LINE_MARKERS,
        "area": XL_CHART_TYPE.AREA,
        "pie": XL_CHART_TYPE.PIE,
        "doughnut": XL_CHART_TYPE.DOUGHNUT,
    }
    raw_type = str(spec.get("type", "col")).lower().strip()
    chart_type = ctype_map.get(raw_type, XL_CHART_TYPE.COLUMN_CLUSTERED)

    chart_data = CategoryChartData()
    chart_data.categories = categories
    for s in series_list:
        name = str(s.get("name", "Series"))
        vals = [float(v) for v in (s.get("values") or [])]
        chart_data.add_series(name, vals)

    x_in = max(0.0, cdata["x"] * PX_TO_IN)
    y_in = max(0.0, cdata["y"] * PX_TO_IN)
    w_in = max(1.2, min(SLIDE_W_IN - x_in, cdata["w"] * PX_TO_IN))
    h_in = max(1.0, min(SLIDE_H_IN - y_in, cdata["h"] * PX_TO_IN))

    graphic_frame = slide.shapes.add_chart(
        chart_type, Inches(x_in), Inches(y_in), Inches(w_in), Inches(h_in), chart_data
    )
    graphic_frame.name = f"Chart_{slide_idx + 1}_{cdata.get('id', 1)}"
    chart = graphic_frame.chart
    chart.font.name = str(spec.get("fontFamily") or "PingFang SC")
    chart.font.size = Pt(10)

    title_text = spec.get("title")
    if title_text:
        chart.has_title = True
        chart.chart_title.text_frame.text = str(title_text)
        for p in chart.chart_title.text_frame.paragraphs:
            p.font.size = Pt(12)
            p.font.bold = True
    else:
        chart.has_title = False

    show_legend = spec.get("showLegend", len(series_list) > 1 or raw_type in ("pie", "doughnut"))
    chart.has_legend = bool(show_legend)
    if chart.has_legend:
        chart.legend.position = XL_LEGEND_POSITION.BOTTOM
        chart.legend.include_in_layout = False
        chart.legend.font.size = Pt(9.5)

    default_palette = [
        RGBColor(0, 133, 204),
        RGBColor(141, 198, 65),
        RGBColor(242, 147, 68),
        RGBColor(15, 39, 68),
        RGBColor(99, 102, 241),
    ]
    is_pie = raw_type in ("pie", "doughnut")
    plot = chart.plots[0]
    plot.has_data_labels = bool(spec.get("showValues", True))
    if plot.has_data_labels:
        dl = plot.data_labels
        dl.font.size = Pt(9)
        dl.font.bold = True
        if spec.get("numberFormat"):
            dl.number_format = str(spec["numberFormat"])

    for si, ser in enumerate(plot.series):
        s_spec = series_list[si] if si < len(series_list) else {}
        if is_pie:
            pt_colors = s_spec.get("colors") or spec.get("colors") or []
            for pi, pt in enumerate(ser.points):
                rgb = _parse_hex_rgb(pt_colors[pi]) if pi < len(pt_colors) else default_palette[pi % len(default_palette)]
                pt.format.fill.solid()
                pt.format.fill.fore_color.rgb = rgb
        else:
            rgb = _parse_hex_rgb(s_spec.get("color")) or default_palette[si % len(default_palette)]
            if raw_type == "line":
                ser.format.line.color.rgb = rgb
                ser.format.line.width = Pt(2.25)
                ser.smooth = bool(spec.get("smooth", False))
            else:
                ser.format.fill.solid()
                ser.format.fill.fore_color.rgb = rgb

    if not is_pie:
        try:
            chart.value_axis.has_major_gridlines = True
            chart.value_axis.major_gridlines.format.line.color.rgb = RGBColor(226, 232, 240)
            chart.value_axis.tick_labels.font.size = Pt(9)
            chart.category_axis.tick_labels.font.size = Pt(9.5)
        except Exception:
            pass


def build_pptx(slides_data: list[dict[str, Any]], out_path: Path, *, enable_morph: bool = True) -> dict[str, Any]:
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
    from pptx.util import Cm, Inches, Pt

    prs = Presentation()
    prs.slide_width = Inches(SLIDE_W_IN)
    prs.slide_height = Inches(SLIDE_H_IN)
    blank_layout = prs.slide_layouts[6]

    align_map = {
        "center": PP_ALIGN.CENTER,
        "right": PP_ALIGN.RIGHT,
        "end": PP_ALIGN.RIGHT,
        "justify": PP_ALIGN.JUSTIFY,
    }

    morph_slides = 0
    total_textboxes = 0
    total_tables = 0
    total_charts = 0
    total_notes = 0
    prev_morph_ids: set[str] = set()

    for idx, sdata in enumerate(slides_data):
        slide = prs.slides.add_slide(blank_layout)
        bg_rgb = sdata.get("bgColor") or [255, 255, 255]
        fill = slide.background.fill
        fill.solid()
        fill.fore_color.rgb = RGBColor(int(bg_rgb[0]), int(bg_rgb[1]), int(bg_rgb[2]))

        backdrop_png = sdata.get("backdropPng")
        if backdrop_png:
            pic = slide.shapes.add_picture(
                io.BytesIO(backdrop_png),
                Inches(0),
                Inches(0),
                width=Inches(SLIDE_W_IN),
                height=Inches(SLIDE_H_IN),
            )
            pic.name = f"Backdrop_{idx + 1}"

        for tdata in sdata.get("nativeTables", []):
            _add_native_table(slide, tdata, idx, align_map)
            total_tables += 1

        for cdata in sdata.get("nativeCharts", []):
            _add_native_chart(slide, cdata, idx)
            total_charts += 1

        cur_morph_ids: set[str] = set()
        used_morph_names: dict[str, int] = {}

        for tb in sdata.get("textBoxes", []):
            x_in = max(0.0, tb["x"] * PX_TO_IN)
            y_in = max(0.0, tb["y"] * PX_TO_IN)
            # Add tiny horizontal buffer (+4%) so PowerPoint font metrics never prematurely wrap single-line headings
            w_in = max(0.25, min(SLIDE_W_IN - x_in, (tb["w"] * 1.05 + 8) * PX_TO_IN))
            h_in = max(0.18, min(SLIDE_H_IN - y_in, (tb["h"] + 6) * PX_TO_IN))

            box = slide.shapes.add_textbox(Inches(x_in), Inches(y_in), Inches(w_in), Inches(h_in))
            morph_id = tb.get("morphId")
            if enable_morph and morph_id:
                count = used_morph_names.get(morph_id, 0) + 1
                used_morph_names[morph_id] = count
                suffix = "" if count == 1 else f"-{count}"
                box.name = f"!!actor-{morph_id}{suffix}"
                cur_morph_ids.add(box.name)
            else:
                box.name = f"Text_{idx + 1}_{tb['id']}"

            tf = box.text_frame
            tf.word_wrap = True
            tf.margin_left = 0
            tf.margin_right = 0
            tf.margin_top = 0
            tf.margin_bottom = 0
            tf.vertical_anchor = MSO_ANCHOR.TOP

            lines = tb["text"].split("\n")
            for li, line in enumerate(lines):
                p = tf.paragraphs[0] if li == 0 else tf.add_paragraph()
                p.alignment = align_map.get(str(tb.get("align", "left")).lower(), PP_ALIGN.LEFT)
                if tb.get("lineHeightPx") and tb.get("fontSizePx"):
                    ratio = tb["lineHeightPx"] / max(1.0, tb["fontSizePx"])
                    if 0.9 <= ratio <= 2.4:
                        p.line_spacing = round(ratio, 2)
                run = p.add_run()
                run.text = line
                _set_run_font_family(run, tb)
                run.font.size = Pt(max(8.0, round(tb["fontSizePx"] * PX_TO_PT, 1)))
                run.font.bold = int(tb.get("fontWeight", 400)) >= 600
                run.font.italic = bool(tb.get("italic", False))
                c = tb.get("color") or [24, 24, 27]
                run.font.color.rgb = RGBColor(int(c[0]), int(c[1]), int(c[2]))
            total_textboxes += 1

        notes_txt = str(sdata.get("notes") or "").strip()
        if notes_txt:
            notes_slide = slide.notes_slide
            notes_slide.notes_text_frame.text = notes_txt
            total_notes += 1

        # If consecutive slides share morph actors, enable native PowerPoint Morph transition
        # and place tiny off-stage ghost exit shapes (x=36cm) for outgoing actors
        if enable_morph and idx > 0 and (prev_morph_ids & cur_morph_ids):
            _attach_morph_transition(slide)
            morph_slides += 1
            for exiting in sorted(prev_morph_ids - cur_morph_ids):
                ghost = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Cm(36), Cm(2), Cm(1), Cm(1))
                ghost.name = exiting
                ghost.fill.background()
                ghost.line.fill.background()

        prev_morph_ids = cur_morph_ids

    out_path.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(out_path))
    return {
        "slides": len(slides_data),
        "textBoxes": total_textboxes,
        "tables": total_tables,
        "charts": total_charts,
        "notes": total_notes,
        "morphSlides": morph_slides,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Hybrid-fidelity editable .pptx exporter for HTML decks")
    ap.add_argument("html", type=Path, help="Input HTML deck")
    ap.add_argument("-o", "--output", type=Path, required=True, help="Output .pptx path")
    ap.add_argument("--mode", choices=("hybrid", "native-clean"), default="hybrid",
                    help="hybrid captures 2x text-free backdrops + editable text; native-clean skips backdrop PNGs")
    ap.add_argument("--scale", type=int, default=2, help="Backdrop DPR scale (default 2)")
    ap.add_argument("--theme-json", type=Path, default=None, help="Optional taste_deal JSON to write theme1.xml")
    ap.add_argument("--no-morph", action="store_true", help="Disable PowerPoint native Morph mapping")
    ap.add_argument("--chrome", default=None, help="Explicit Chrome executable")
    args = ap.parse_args(argv)

    if not args.html.is_file():
        print(f"✗ HTML not found: {args.html}", file=sys.stderr)
        return 2
    for source in (args.html, args.theme_json):
        if source is not None and (source.resolve() == args.output.resolve()
                                   or (source.exists() and args.output.exists() and source.samefile(args.output))):
            ap.error("Output PPTX would overwrite the HTML or theme JSON")
    try:
        tokens = pptx_validate._load_theme_tokens(args.theme_json) if args.theme_json else None
    except (OSError, ValueError) as exc:
        ap.error(str(exc))

    chrome = browser.find_chrome(args.chrome)
    slides_data = asyncio.run(
        _extract_with_backdrops(args.html, chrome, scale=args.scale, capture_backdrops=(args.mode == "hybrid"))
    )
    if not slides_data:
        print("✗ No <section class='slide'> elements found in HTML", file=sys.stderr)
        return 1

    stats = build_pptx(slides_data, args.output, enable_morph=not args.no_morph)
    pptx_validate.clean_and_apply_theme(args.output, tokens)
    val = pptx_validate.validate_pptx(args.output)
    if val["status"] != "pass":
        print(f"✗ OOXML validation failed for {args.output}: {val['errors'][:3]}", file=sys.stderr)
        return 1

    print(
        f"✓ pptx_hybrid ({args.mode}): {args.output} "
        f"[{stats['slides']} slides, {stats['textBoxes']} textboxes, "
        f"{stats['tables']} native tables, {stats['charts']} native charts, "
        f"{stats['notes']} notes, {stats['morphSlides']} morph]"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
