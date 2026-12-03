#!/usr/bin/env python3
"""Track 4 Dual-Path PDF Form Workflow (AcroForm + Non-Fillable Visual BBox Validation).

Implements both form filling paths safely:
  1. Path A (Fillable AcroForm): `inspect` detects interactive fields (`get_fields()`),
     `fill-acroform` fills them while preserving document catalog.
  2. Path B (Non-Fillable / Static PDF):
     - `check-bboxes`: Validates `fields.json` bounding boxes (AABB intersection check
       between label_bbox and entry_bbox + entry height >= font_size check).
     - `validate-image`: Draws RED (entry_bbox) and BLUE (label_bbox) rectangles onto a
       rendered page PNG for immediate visual verification before writing annotations.
     - `fill-annotations`: Places positioned FreeText annotations onto a static PDF.

Usage:
    python3 scripts/pdf_forms.py inspect form.pdf --json fields.json
    python3 scripts/pdf_forms.py check-bboxes fields.json
    python3 scripts/pdf_forms.py validate-image page-1.png fields.json --page 1 -o validation-1.png
    python3 scripts/pdf_forms.py fill-acroform form.pdf values.json -o filled.pdf
    python3 scripts/pdf_forms.py fill-annotations form.pdf fields.json -o filled.pdf
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any


def inspect_form(pdf_path: Path) -> dict[str, Any]:
    from pypdf import PdfReader
    reader = PdfReader(str(pdf_path))
    raw_fields = reader.get_fields() or {}
    fields = []
    for name, info in raw_fields.items():
        fields.append({
            "name": name,
            "type": str(info.get("/FT", "")),
            "value": str(info.get("/V", "")) if info.get("/V") is not None else "",
            "states": [str(s) for s in info.get("/_States_", [])] if info.get("/_States_") else [],
        })
    pages = [{"page": i, "width": float(p.mediabox.width), "height": float(p.mediabox.height)} for i, p in enumerate(reader.pages, 1)]
    return {
        "pdf": str(pdf_path),
        "isFillable": len(fields) > 0,
        "recommendedPath": "acroform" if fields else "non-fillable-annotations",
        "fieldCount": len(fields),
        "fields": fields,
        "pages": pages,
    }


def _boxes_intersect(a: list[float], b: list[float], pad: float = 0.0) -> bool:
    return not (a[2] <= b[0] + pad or b[2] <= a[0] + pad or a[3] <= b[1] + pad or b[3] <= a[1] + pad)


def check_bounding_boxes(fields_payload: dict[str, Any]) -> dict[str, Any]:
    """Validate non-fillable form bounding boxes (AABB collisions & font height fit)."""
    errors: list[dict[str, Any]] = []
    fields = fields_payload.get("form_fields", fields_payload.get("fields", []))
    by_page: dict[int, list[dict[str, Any]]] = {}

    for idx, f in enumerate(fields):
        page = int(f.get("page_number", f.get("page", 1)))
        by_page.setdefault(page, []).append(f)
        eb = f.get("entry_bounding_box") or f.get("entry_bbox")
        lb = f.get("label_bounding_box") or f.get("label_bbox")
        if not eb or len(eb) != 4:
            errors.append({"code": "invalid-entry-bbox", "field": f.get("description", idx), "message": "Missing 4-number entry_bounding_box"})
            continue
        if eb[2] <= eb[0] or eb[3] <= eb[1]:
            errors.append({"code": "inverted-bbox", "field": f.get("description", idx), "bbox": eb, "message": "x2<=x1 or y2<=y1"})
        entry_text = f.get("entry_text") or {}
        font_size = float(entry_text.get("font_size", f.get("font_size", 11)))
        box_h = eb[3] - eb[1]
        if box_h < font_size * 0.95:
            errors.append({
                "code": "entry-height-too-small",
                "field": f.get("description", idx),
                "height": round(box_h, 2),
                "fontSize": font_size,
                "message": f"entry_bounding_box height ({box_h:.1f}) < font_size ({font_size})",
            })
        if lb and len(lb) == 4 and _boxes_intersect(eb, lb, pad=1.0):
            errors.append({
                "code": "label-entry-overlap",
                "field": f.get("description", idx),
                "message": "entry_bounding_box intersects its own label_bounding_box",
            })

    # Pairwise entry-entry collision check per page
    for page, pfields in by_page.items():
        for i in range(len(pfields)):
            eb1 = pfields[i].get("entry_bounding_box") or pfields[i].get("entry_bbox")
            if not eb1 or len(eb1) != 4:
                continue
            for j in range(i + 1, len(pfields)):
                eb2 = pfields[j].get("entry_bounding_box") or pfields[j].get("entry_bbox")
                if not eb2 or len(eb2) != 4:
                    continue
                if _boxes_intersect(eb1, eb2, pad=1.0):
                    errors.append({
                        "code": "entry-entry-overlap",
                        "page": page,
                        "a": pfields[i].get("description", i),
                        "b": pfields[j].get("description", j),
                        "message": f"Page {page}: overlapping entry boxes",
                    })

    return {"status": "pass" if not errors else "fail", "fieldCount": len(fields), "errors": errors}


def create_validation_image(page_png: Path, fields_payload: dict[str, Any], page_num: int, out_png: Path) -> Path:
    """Draw RED entry_bounding_box and BLUE label_bounding_box overlays onto a page PNG."""
    from PIL import Image, ImageDraw

    pages_meta = {int(p["page_number"]): p for p in fields_payload.get("pages", []) if "page_number" in p}
    pmeta = pages_meta.get(page_num)
    with Image.open(page_png).convert("RGB") as img:
        draw = ImageDraw.Draw(img)
        w, h = img.size
        src_w = float(pmeta["image_width"]) if pmeta and "image_width" in pmeta else float(w)
        src_h = float(pmeta["image_height"]) if pmeta and "image_height" in pmeta else float(h)
        sx, sy = w / max(1.0, src_w), h / max(1.0, src_h)

        fields = fields_payload.get("form_fields", fields_payload.get("fields", []))
        for f in fields:
            if int(f.get("page_number", f.get("page", 1))) != page_num:
                continue
            lb = f.get("label_bounding_box") or f.get("label_bbox")
            eb = f.get("entry_bounding_box") or f.get("entry_bbox")
            if lb and len(lb) == 4:
                draw.rectangle([lb[0] * sx, lb[1] * sy, lb[2] * sx, lb[3] * sy], outline=(25, 95, 225), width=3)
            if eb and len(eb) == 4:
                draw.rectangle([eb[0] * sx, eb[1] * sy, eb[2] * sx, eb[3] * sy], outline=(220, 38, 38), width=3)

        out_png.parent.mkdir(parents=True, exist_ok=True)
        img.save(out_png)
    return out_png


def fill_acroform(pdf_path: Path, values: dict[str, Any], out_pdf: Path) -> int:
    from pypdf import PdfReader, PdfWriter
    reader = PdfReader(str(pdf_path))
    writer = PdfWriter()
    writer.clone_document_from_reader(reader)
    for page in writer.pages:
        writer.update_page_form_field_values(page, values)
    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix="acro-", suffix=".pdf", dir=str(out_pdf.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        with open(tmp_path, "wb") as fh:
            writer.write(fh)
        os.replace(tmp_path, out_pdf)
    finally:
        if tmp_path.exists():
            tmp_path.unlink()
    return len(values)


def fill_annotations(pdf_path: Path, fields_payload: dict[str, Any], out_pdf: Path) -> int:
    from pypdf import PdfReader, PdfWriter
    from pypdf.annotations import FreeText

    reader = PdfReader(str(pdf_path))
    writer = PdfWriter()
    writer.clone_document_from_reader(reader)
    pages_meta = {int(p["page_number"]): p for p in fields_payload.get("pages", []) if "page_number" in p}
    count = 0

    for f in fields_payload.get("form_fields", fields_payload.get("fields", [])):
        entry = f.get("entry_text") or {}
        text = str(entry.get("text", f.get("value", ""))).strip()
        if not text:
            continue
        pnum = int(f.get("page_number", f.get("page", 1)))
        if not (1 <= pnum <= len(writer.pages)):
            continue
        page = writer.pages[pnum - 1]
        pw, ph = float(page.mediabox.width), float(page.mediabox.height)
        eb = f.get("entry_bounding_box") or f.get("entry_bbox")
        if not eb or len(eb) != 4:
            continue
        pmeta = pages_meta.get(pnum)
        img_w = float(pmeta["image_width"]) if pmeta and "image_width" in pmeta else pw
        img_h = float(pmeta["image_height"]) if pmeta and "image_height" in pmeta else ph
        # Transform top-left image coords -> bottom-left PDF user-space coords
        x1 = eb[0] * (pw / img_w)
        x2 = eb[2] * (pw / img_w)
        y2 = ph - eb[1] * (ph / img_h)
        y1 = ph - eb[3] * (ph / img_h)
        font_sz = int(entry.get("font_size", f.get("font_size", 11)))
        annot = FreeText(
            text=text,
            rect=(x1, y1, x2, y2),
            font="Helvetica",
            font_size=f"{font_sz}pt",
            font_color=str(entry.get("font_color", "000000")).lstrip("#"),
            border_color=None,
            background_color=None,
        )
        writer.add_annotation(page_number=pnum - 1, annotation=annot)
        count += 1

    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix="annot-", suffix=".pdf", dir=str(out_pdf.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        with open(tmp_path, "wb") as fh:
            writer.write(fh)
        os.replace(tmp_path, out_pdf)
    finally:
        if tmp_path.exists():
            tmp_path.unlink()
    return count


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Dual-path PDF form inspection, bbox validation & filling")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_ins = sub.add_parser("inspect", help="Inspect whether PDF has fillable AcroForm fields")
    p_ins.add_argument("pdf", type=Path)
    p_ins.add_argument("--json", type=Path, default=None)

    p_chk = sub.add_parser("check-bboxes", help="Check fields.json bounding boxes for overlaps/sizing")
    p_chk.add_argument("fields_json", type=Path)

    p_val = sub.add_parser("validate-image", help="Draw red/blue bbox overlay on page PNG")
    p_val.add_argument("page_png", type=Path)
    p_val.add_argument("fields_json", type=Path)
    p_val.add_argument("--page", type=int, default=1)
    p_val.add_argument("-o", "--output", type=Path, required=True)

    p_ac = sub.add_parser("fill-acroform", help="Fill AcroForm fields from values.json")
    p_ac.add_argument("pdf", type=Path)
    p_ac.add_argument("values_json", type=Path)
    p_ac.add_argument("-o", "--output", type=Path, required=True)

    p_an = sub.add_parser("fill-annotations", help="Fill non-fillable PDF via validated FreeText annotations")
    p_an.add_argument("pdf", type=Path)
    p_an.add_argument("fields_json", type=Path)
    p_an.add_argument("-o", "--output", type=Path, required=True)

    args = ap.parse_args(argv)
    try:
        if args.cmd == "inspect":
            res = inspect_form(args.pdf)
            out = json.dumps(res, ensure_ascii=False, indent=2)
            if args.json:
                args.json.parent.mkdir(parents=True, exist_ok=True)
                args.json.write_text(out + "\n", encoding="utf-8")
            else:
                print(out)
        elif args.cmd == "check-bboxes":
            payload = json.loads(args.fields_json.read_text(encoding="utf-8"))
            res = check_bounding_boxes(payload)
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0 if res["status"] == "pass" else 1
        elif args.cmd == "validate-image":
            payload = json.loads(args.fields_json.read_text(encoding="utf-8"))
            out = create_validation_image(args.page_png, payload, args.page, args.output)
            print(f"✓ validation overlay written: {out}")
        elif args.cmd == "fill-acroform":
            vals = json.loads(args.values_json.read_text(encoding="utf-8"))
            n = fill_acroform(args.pdf, vals, args.output)
            print(f"✓ filled {n} AcroForm fields -> {args.output}")
        elif args.cmd == "fill-annotations":
            payload = json.loads(args.fields_json.read_text(encoding="utf-8"))
            chk = check_bounding_boxes(payload)
            if chk["status"] != "pass":
                print(f"✗ check-bboxes failed ({len(chk['errors'])} errors); fix before filling", file=sys.stderr)
                return 1
            n = fill_annotations(args.pdf, payload, args.output)
            print(f"✓ wrote {n} FreeText annotations -> {args.output}")
        return 0
    except Exception as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
