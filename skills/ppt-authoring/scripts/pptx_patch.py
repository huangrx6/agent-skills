#!/usr/bin/env python3
"""Surgical in-place patcher for existing .pptx decks (Edit-Existing-PPTX).

Inspired by structured slide-editing agents (Talk-to-Your-Slides): exports an
existing `.pptx` to a lightweight JSON scene graph and applies atomic patches
(text updates preserving run styling, table cell edits, native chart data
updates, speaker notes, color swaps, bbox adjustments, slide removal) while
leaving untouched slides, SlideMasters, animations, and media 100% intact.

Usage:
    # 1. Dump lightweight scene graph of an existing .pptx
    python3 scripts/pptx_patch.py --dump existing.pptx --json

    # 2. Apply surgical patch JSON without breaking untouched slides
    python3 scripts/pptx_patch.py --patch edits.json existing.pptx -o updated.pptx
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent


def _load(rel_path: str):
    path = HERE / rel_path
    spec = importlib.util.spec_from_file_location("_pp_validate", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


pptx_validate = _load("office/validate.py")


def dump_deck(pptx_path: Path) -> dict[str, Any]:
    from pptx import Presentation

    prs = Presentation(str(pptx_path))
    slides_out = []
    for idx, slide in enumerate(prs.slides, 1):
        shapes_out = []
        for sh in slide.shapes:
            entry: dict[str, Any] = {
                "shape_id": sh.shape_id,
                "name": sh.name,
                "type": str(sh.shape_type),
                "bbox_in": [
                    round(sh.left / 914400.0, 2),
                    round(sh.top / 914400.0, 2),
                    round(sh.width / 914400.0, 2),
                    round(sh.height / 914400.0, 2),
                ],
            }
            if sh.has_text_frame:
                entry["text"] = sh.text_frame.text
            if sh.has_table:
                tbl = sh.table
                entry["table"] = {
                    "rows": len(tbl.rows),
                    "cols": len(tbl.columns),
                    "cells": [[c.text for c in r.cells] for r in tbl.rows],
                }
            if sh.has_chart:
                ch = sh.chart
                ser_info = []
                for s in ch.series:
                    ser_info.append({"name": s.name, "values": list(s.values)})
                cats = []
                try:
                    cats = [str(c) for c in ch.plots[0].categories]
                except Exception:
                    pass
                entry["chart"] = {
                    "type": str(ch.chart_type),
                    "categories": cats,
                    "series": ser_info,
                }
            shapes_out.append(entry)

        notes = ""
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
            notes = slide.notes_slide.notes_text_frame.text.strip()

        slides_out.append({
            "slide": idx,
            "layout": slide.slide_layout.name,
            "notes": notes,
            "shapes": shapes_out,
        })

    return {
        "file": str(pptx_path),
        "slideCount": len(slides_out),
        "slides": slides_out,
    }


def _find_shape(slide, op: dict[str, Any]):
    sid = op.get("shape_id")
    sname = op.get("shape_name")
    contains = op.get("contains")
    for sh in slide.shapes:
        if sid is not None and sh.shape_id == int(sid):
            return sh
        if sname is not None and sh.name == str(sname):
            return sh
    if contains is not None:
        needle = str(contains)
        for sh in slide.shapes:
            if sh.has_text_frame and needle in sh.text_frame.text:
                return sh
    return None


def _set_text_preserve_format(tf, new_text: str) -> None:
    lines = str(new_text).split("\n")
    existing_paras = list(tf.paragraphs)
    for li, line in enumerate(lines):
        if li < len(existing_paras):
            p = existing_paras[li]
            if p.runs:
                p.runs[0].text = line
                for extra in p.runs[1:]:
                    extra.text = ""
            else:
                p.text = line
        else:
            p = tf.add_paragraph()
            p.text = line
    # Clear leftover paragraphs if new text has fewer lines
    for extra_p in existing_paras[len(lines):]:
        for r in extra_p.runs:
            r.text = ""


def _replace_in_text_frame(tf, old: str, new: str) -> int:
    hits = 0
    for p in tf.paragraphs:
        if old in p.text:
            replaced_in_run = False
            for r in p.runs:
                if old in r.text:
                    r.text = r.text.replace(old, new)
                    replaced_in_run = True
                    hits += 1
            if not replaced_in_run and p.runs:
                merged = p.text.replace(old, new)
                p.runs[0].text = merged
                for extra in p.runs[1:]:
                    extra.text = ""
                hits += 1
    return hits


def _recolor_slides(prs, old_hex: str, new_hex: str, slide_nums: list[int] | None) -> int:
    from pptx.dml.color import RGBColor

    old_clean = old_hex.strip().lstrip("#").upper()
    new_clean = new_hex.strip().lstrip("#").upper()
    new_rgb = RGBColor(int(new_clean[0:2], 16), int(new_clean[2:4], 16), int(new_clean[4:6], 16))
    changed = 0

    for idx, slide in enumerate(prs.slides, 1):
        if slide_nums and idx not in slide_nums:
            continue
        for sh in slide.shapes:
            try:
                if sh.fill.type is not None and sh.fill.fore_color.rgb is not None:
                    if str(sh.fill.fore_color.rgb).upper() == old_clean:
                        sh.fill.fore_color.rgb = new_rgb
                        changed += 1
            except Exception:
                pass
            if sh.has_text_frame:
                for p in sh.text_frame.paragraphs:
                    for r in p.runs:
                        try:
                            if r.font.color and r.font.color.rgb and str(r.font.color.rgb).upper() == old_clean:
                                r.font.color.rgb = new_rgb
                                changed += 1
                        except Exception:
                            pass
            if sh.has_table:
                for row in sh.table.rows:
                    for cell in row.cells:
                        try:
                            if cell.fill.type is not None and cell.fill.fore_color.rgb is not None:
                                if str(cell.fill.fore_color.rgb).upper() == old_clean:
                                    cell.fill.fore_color.rgb = new_rgb
                                    changed += 1
                        except Exception:
                            pass
    return changed


def apply_patch(pptx_path: Path, patch_spec: dict[str, Any] | list[dict[str, Any]], out_path: Path) -> dict[str, Any]:
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.util import Inches

    ops = patch_spec.get("ops", []) if isinstance(patch_spec, dict) else list(patch_spec)
    prs = Presentation(str(pptx_path))
    applied = 0
    warnings: list[str] = []
    slides_to_delete: set[int] = set()

    for op_idx, op in enumerate(ops):
        kind = str(op.get("op") or "").strip().lower()
        if kind == "delete_slides":
            for s in op.get("slides", []):
                slides_to_delete.add(int(s))
            applied += 1
            continue

        if kind == "recolor":
            cnt = _recolor_slides(prs, str(op["from"]), str(op["to"]), op.get("slides"))
            applied += 1 if cnt >= 0 else 0
            continue

        if kind == "replace_text":
            old_s = str(op["old"])
            new_s = str(op["new"])
            target_slides = op.get("slides") or ([int(op["slide"])] if "slide" in op else None)
            hits = 0
            for idx, slide in enumerate(prs.slides, 1):
                if target_slides and idx not in target_slides:
                    continue
                for sh in slide.shapes:
                    if sh.has_text_frame:
                        hits += _replace_in_text_frame(sh.text_frame, old_s, new_s)
                    if sh.has_table:
                        for row in sh.table.rows:
                            for cell in row.cells:
                                hits += _replace_in_text_frame(cell.text_frame, old_s, new_s)
            if hits == 0:
                warnings.append(f"op[{op_idx}] replace_text found 0 occurrences of {old_s!r}")
            else:
                applied += 1
            continue

        snum = int(op.get("slide", 0))
        if snum < 1 or snum > len(prs.slides):
            warnings.append(f"op[{op_idx}] invalid slide {snum}")
            continue
        slide = prs.slides[snum - 1]

        if kind == "set_notes":
            slide.notes_slide.notes_text_frame.text = str(op.get("text", ""))
            applied += 1
            continue

        sh = _find_shape(slide, op)
        if sh is None:
            warnings.append(f"op[{op_idx}] shape not found on slide {snum}")
            continue

        if kind == "set_text":
            if not sh.has_text_frame:
                warnings.append(f"op[{op_idx}] shape {sh.name} has no text frame")
                continue
            _set_text_preserve_format(sh.text_frame, str(op.get("text", "")))
            applied += 1
        elif kind == "set_table_cell":
            if not sh.has_table:
                warnings.append(f"op[{op_idx}] shape {sh.name} has no table")
                continue
            r_i, c_i = int(op["row"]), int(op["col"])
            cell = sh.table.cell(r_i, c_i)
            _set_text_preserve_format(cell.text_frame, str(op.get("text", "")))
            applied += 1
        elif kind == "update_chart":
            if not sh.has_chart:
                warnings.append(f"op[{op_idx}] shape {sh.name} has no chart")
                continue
            cd = CategoryChartData()
            cd.categories = [str(c) for c in op["categories"]]
            for ser in op["series"]:
                cd.add_series(str(ser["name"]), [float(v) for v in ser["values"]])
            sh.chart.replace_data(cd)
            applied += 1
        elif kind == "move_resize":
            if "left_in" in op:
                sh.left = Inches(float(op["left_in"]))
            if "top_in" in op:
                sh.top = Inches(float(op["top_in"]))
            if "width_in" in op:
                sh.width = Inches(float(op["width_in"]))
            if "height_in" in op:
                sh.height = Inches(float(op["height_in"]))
            applied += 1
        else:
            warnings.append(f"op[{op_idx}] unknown op {kind!r}")

    if slides_to_delete:
        sld_id_lst = prs.slides._sldIdLst
        for snum in sorted(slides_to_delete, reverse=True):
            if 1 <= snum <= len(sld_id_lst):
                sld_id = sld_id_lst[snum - 1]
                prs.part.drop_rel(sld_id.rId)
                sld_id_lst.remove(sld_id)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(out_path))
    baseline = pptx_validate.validate_pptx(pptx_path)
    pptx_validate.clean_zip(out_path)
    val = pptx_validate.validate_pptx(out_path)
    base_keys = {(e["code"], e.get("part"), e.get("message")) for e in baseline.get("errors", [])}
    new_errors = [e for e in val["errors"] if (e["code"], e.get("part"), e.get("message")) not in base_keys]
    if new_errors:
        raise RuntimeError(f"OOXML validation introduced errors after patch: {new_errors[:3]}")

    return {
        "output": str(out_path),
        "slidesRemaining": len(prs.slides),
        "opsApplied": applied,
        "warnings": warnings,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Dump or surgically patch an existing .pptx deck")
    ap.add_argument("pptx", type=Path, nargs="?", help="Input .pptx file")
    ap.add_argument("--dump", type=Path, default=None, help="Dump structured scene graph of a .pptx")
    ap.add_argument("--patch", type=Path, default=None, help="Patch JSON file to apply")
    ap.add_argument("-o", "--output", type=Path, default=None, help="Output patched .pptx path")
    ap.add_argument("--json", action="store_true", help="Emit JSON output")
    args = ap.parse_args(argv)

    if args.dump:
        data = dump_deck(args.dump)
        if args.json:
            print(json.dumps(data, ensure_ascii=False, indent=2))
        else:
            print(f"Deck: {data['file']} ({data['slideCount']} slides)")
            for s in data["slides"]:
                print(f"  Slide {s['slide']:02d} [{s['layout']}] ({len(s['shapes'])} shapes)")
                for sh in s["shapes"]:
                    preview = ""
                    if "text" in sh and sh["text"]:
                        preview = sh["text"].replace("\n", " ")[:48]
                    elif "table" in sh:
                        preview = f"<Table {sh['table']['rows']}x{sh['table']['cols']}>"
                    elif "chart" in sh:
                        preview = f"<Chart {sh['chart']['type']}>"
                    print(f"    - id={sh['shape_id']} name={sh['name']!r}: {preview}")
        return 0

    target = args.pptx
    if not target or not args.patch or not args.output:
        ap.error("Provide --dump <deck.pptx> OR (--patch <ops.json> <deck.pptx> -o <out.pptx>)")

    patch_spec = json.loads(args.patch.read_text(encoding="utf-8"))
    res = apply_patch(target, patch_spec, args.output)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(f"✓ pptx_patch: {res['output']} [ops={res['opsApplied']}, slides={res['slidesRemaining']}]")
        for w in res["warnings"]:
            print(f"  ⚠ {w}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
