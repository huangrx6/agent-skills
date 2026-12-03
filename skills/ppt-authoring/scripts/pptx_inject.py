#!/usr/bin/env python3
"""In-place corporate .pptx SlideMaster injector (Template Preservation Mode).

Instead of redrawing a company's strict official template in HTML, this script
loads the real corporate `.pptx` file directly, preserves 100% of its native
SlideMasters, SlideLayouts, theme colors/fonts, compliance footers, and vector
graphics, and populates slides into the template's real placeholders (plus
optional native editable tables, Excel-backed charts, and speaker notes).

Usage:
    # 1. Inspect available layouts and placeholder indices in a corporate template
    python3 scripts/pptx_inject.py --inspect company-template.pptx --json

    # 2. Populate slides directly onto the corporate template
    python3 scripts/pptx_inject.py --template company-template.pptx --spec slides.json -o deck.pptx
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent


def _load(name: str):
    path = HERE / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"_pi_{name}", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


pptx_validate = _load("pptx_validate")
pptx_hybrid = _load("pptx_hybrid")


def inspect_template(template_path: Path) -> dict[str, Any]:
    from pptx import Presentation

    prs = Presentation(str(template_path))
    w_in = round(prs.slide_width / 914400.0, 3)
    h_in = round(prs.slide_height / 914400.0, 3)
    layouts = []
    for idx, layout in enumerate(prs.slide_layouts):
        phs = []
        for ph in layout.placeholders:
            phs.append({
                "idx": ph.placeholder_format.idx,
                "type": str(ph.placeholder_format.type),
                "name": ph.name,
                "left_in": round(ph.left / 914400.0, 2),
                "top_in": round(ph.top / 914400.0, 2),
                "width_in": round(ph.width / 914400.0, 2),
                "height_in": round(ph.height / 914400.0, 2),
            })
        layouts.append({
            "index": idx,
            "name": layout.name,
            "placeholders": phs,
        })
    return {
        "template": str(template_path),
        "slideWidthIn": w_in,
        "slideHeightIn": h_in,
        "existingSlides": len(prs.slides),
        "layoutCount": len(layouts),
        "layouts": layouts,
    }


def _clear_existing_slides(prs) -> None:
    """Safely remove sample slides from a template without breaking SlideMasters."""
    sld_id_lst = prs.slides._sldIdLst
    for sld_id in list(sld_id_lst):
        r_id = sld_id.rId
        prs.part.drop_rel(r_id)
        sld_id_lst.remove(sld_id)


def _pick_layout(prs, spec: dict[str, Any], slide_idx: int):
    layouts = prs.slide_layouts
    if "layoutIndex" in spec and spec["layoutIndex"] is not None:
        li = int(spec["layoutIndex"])
        if 0 <= li < len(layouts):
            return layouts[li]
    lname = str(spec.get("layoutName") or "").strip().lower()
    if lname:
        for lay in layouts:
            if lay.name.lower() == lname:
                return lay
        for lay in layouts:
            if lname in lay.name.lower():
                return lay
    role = str(spec.get("role") or ("cover" if slide_idx == 0 else "content")).lower()
    if role in ("cover", "title"):
        return layouts[0]
    if role == "blank":
        for lay in layouts:
            if "blank" in lay.name.lower() or "空白" in lay.name:
                return lay
        return layouts[-1]
    if role in ("section", "divider"):
        for lay in layouts:
            if any(k in lay.name.lower() for k in ("section", "header", "章节", "过渡")):
                return lay
    # Default content layout (usually index 1 if available)
    return layouts[1] if len(layouts) > 1 else layouts[0]


def _fill_text_frame(tf, content: Any, *, preserve_first_style: bool = True) -> None:
    if isinstance(content, list):
        lines = [str(item) for item in content]
    else:
        lines = str(content).split("\n")
    if not lines:
        return
    p0 = tf.paragraphs[0]
    base_font = None
    if preserve_first_style and p0.runs:
        r0 = p0.runs[0]
        base_font = (r0.font.name, r0.font.size, r0.font.bold, r0.font.italic)
    p0.text = lines[0]
    if base_font and p0.runs:
        r = p0.runs[0]
        if base_font[0]:
            r.font.name = base_font[0]
        if base_font[1]:
            r.font.size = base_font[1]
        if base_font[2] is not None:
            r.font.bold = base_font[2]
        if base_font[3] is not None:
            r.font.italic = base_font[3]
    for line in lines[1:]:
        p = tf.add_paragraph()
        p.text = line
        if base_font and p.runs:
            r = p.runs[0]
            if base_font[0]:
                r.font.name = base_font[0]
            if base_font[1]:
                r.font.size = base_font[1]


def inject_slides(
    template_path: Path,
    spec_data: dict[str, Any] | list[dict[str, Any]],
    out_path: Path,
    *,
    keep_existing: bool = False,
) -> dict[str, Any]:
    from pptx import Presentation
    from pptx.enum.text import PP_ALIGN

    slides_spec = spec_data.get("slides", []) if isinstance(spec_data, dict) else list(spec_data)
    prs = Presentation(str(template_path))
    if not keep_existing:
        _clear_existing_slides(prs)

    align_map = {
        "center": PP_ALIGN.CENTER,
        "right": PP_ALIGN.RIGHT,
        "end": PP_ALIGN.RIGHT,
        "justify": PP_ALIGN.JUSTIFY,
    }

    tables_added = 0
    charts_added = 0
    notes_added = 0

    for idx, item in enumerate(slides_spec):
        layout = _pick_layout(prs, item, idx)
        slide = prs.slides.add_slide(layout)

        # Map placeholders by idx
        ph_map = {ph.placeholder_format.idx: ph for ph in slide.placeholders}
        used_phs: set[int] = set()

        # 1. Explicit placeholder overrides
        for k, v in (item.get("placeholders") or {}).items():
            ph_idx = int(k)
            if ph_idx in ph_map and ph_map[ph_idx].has_text_frame:
                _fill_text_frame(ph_map[ph_idx].text_frame, v)
                used_phs.add(ph_idx)

        # 2. Title
        if item.get("title") is not None and slide.shapes.title is not None:
            t_idx = slide.shapes.title.placeholder_format.idx
            if t_idx not in used_phs:
                _fill_text_frame(slide.shapes.title.text_frame, item["title"])
                used_phs.add(t_idx)

        # 3. Subtitle or primary body/bullets into remaining text placeholders
        subtitle = item.get("subtitle")
        body = item.get("bullets") if item.get("bullets") is not None else item.get("body")
        remaining = [
            ph for ph_idx, ph in sorted(ph_map.items())
            if ph_idx not in used_phs and ph.has_text_frame
            and "FOOTER" not in str(ph.placeholder_format.type)
            and "SLIDE_NUMBER" not in str(ph.placeholder_format.type)
            and "DATE" not in str(ph.placeholder_format.type)
        ]

        if subtitle is not None and remaining:
            ph = remaining.pop(0)
            _fill_text_frame(ph.text_frame, subtitle)
            used_phs.add(ph.placeholder_format.idx)

        if body is not None and remaining:
            ph = remaining.pop(0)
            _fill_text_frame(ph.text_frame, body)
            used_phs.add(ph.placeholder_format.idx)

        # Optional second column body
        if item.get("bodyRight") is not None and remaining:
            ph = remaining.pop(0)
            _fill_text_frame(ph.text_frame, item["bodyRight"])
            used_phs.add(ph.placeholder_format.idx)

        # 4. Optional native table (coordinates in 1600x900 px space or defaults to main body area)
        if item.get("table"):
            t = item["table"]
            headers = t.get("headers") or []
            raw_rows = t.get("rows") or []
            rows_payload = []
            if headers:
                rows_payload.append({
                    "heightPx": 46,
                    "cells": [
                        {"text": str(h), "isHeader": True, "bg": [238, 244, 250], "color": [15, 23, 42], "fontSizePx": 16, "fontWeight": 700, "align": "left"}
                        for h in headers
                    ],
                })
            for r in raw_rows:
                rows_payload.append({
                    "heightPx": 42,
                    "cells": [
                        {"text": str(c), "isHeader": False, "color": [30, 41, 59], "fontSizePx": 15, "fontWeight": 400, "align": "left"}
                        for c in r
                    ],
                })
            num_cols = max((len(r["cells"]) for r in rows_payload), default=0)
            if rows_payload and num_cols > 0:
                bbox = t.get("bbox") or [100, 220, 1400, min(520, 52 * len(rows_payload))]
                pptx_hybrid._add_native_table(
                    slide,
                    {
                        "id": 1,
                        "x": bbox[0], "y": bbox[1], "w": bbox[2], "h": bbox[3],
                        "numRows": len(rows_payload), "numCols": num_cols,
                        "rows": rows_payload,
                    },
                    idx,
                    align_map,
                )
                tables_added += 1

        # 5. Optional native Excel-backed chart
        if item.get("chart"):
            ch = item["chart"]
            bbox = ch.get("bbox") or [100, 210, 1400, 540]
            pptx_hybrid._add_native_chart(
                slide,
                {"id": 1, "x": bbox[0], "y": bbox[1], "w": bbox[2], "h": bbox[3], "spec": ch},
                idx,
            )
            charts_added += 1

        # 6. Speaker notes
        notes_txt = str(item.get("notes") or "").strip()
        if notes_txt:
            slide.notes_slide.notes_text_frame.text = notes_txt
            notes_added += 1

    out_path.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(out_path))
    pptx_validate.clean_and_apply_theme(out_path, None)
    val = pptx_validate.validate_pptx(out_path)
    if val["status"] != "pass":
        raise RuntimeError(f"OOXML validation failed: {val['errors'][:3]}")

    return {
        "slides": len(slides_spec),
        "tables": tables_added,
        "charts": charts_added,
        "notes": notes_added,
        "output": str(out_path),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Inject slides directly into an existing corporate .pptx template")
    ap.add_argument("--inspect", type=Path, default=None, help="Inspect layouts and placeholders in a .pptx template")
    ap.add_argument("--template", type=Path, default=None, help="Source corporate .pptx template")
    ap.add_argument("--spec", type=Path, default=None, help="JSON spec with slides array")
    ap.add_argument("-o", "--output", type=Path, default=None, help="Output .pptx path")
    ap.add_argument("--keep-existing", action="store_true", help="Append after existing slides instead of clearing demo slides")
    ap.add_argument("--json", action="store_true", help="Emit JSON output")
    args = ap.parse_args(argv)

    if args.inspect:
        info = inspect_template(args.inspect)
        if args.json:
            print(json.dumps(info, ensure_ascii=False, indent=2))
        else:
            print(f"Template: {info['template']} ({info['slideWidthIn']}x{info['slideHeightIn']} in, {info['layoutCount']} layouts)")
            for lay in info["layouts"]:
                ph_desc = ", ".join(f"[{p['idx']}]{p['name']}" for p in lay["placeholders"]) or "(blank)"
                print(f"  [{lay['index']:02d}] {lay['name']}: {ph_desc}")
        return 0

    if not args.template or not args.spec or not args.output:
        ap.error("Provide --inspect <template.pptx> OR (--template <t.pptx> --spec <s.json> -o <out.pptx>)")

    spec_data = json.loads(args.spec.read_text(encoding="utf-8"))
    res = inject_slides(args.template, spec_data, args.output, keep_existing=args.keep_existing)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(
            f"✓ pptx_inject: {res['output']} "
            f"[{res['slides']} slides, {res['tables']} tables, {res['charts']} charts, {res['notes']} notes]"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
