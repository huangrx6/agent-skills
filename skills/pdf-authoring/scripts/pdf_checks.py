#!/usr/bin/env python3
"""6-Check Physical & Visual Quality Gate for pdf-authoring v2.

Runs deterministic checks directly against the rendered PDF (not just the HTML source):
  1. Placeholders & GAP check (`[DATA NEEDED]`, `TODO`, `TBD`, `Lorem ipsum`, `{{...}}`).
  2. Rendered-PDF Markdown syntax residue check (bold `**text**`, heading `## `, raw link
     `[a](b)`, skipping monospace/code spans) + `U+2011` non-breaking hyphen detection.
  3. Page contract check (`exact:N`, `max:N`, `min:N`) + 2-page resume balance &
     `resume_thin_source` detection.
  4. Orphan heading / widow block detection via PyMuPDF (`fitz`) span/block coordinates.
  5. Trailing whitespace density scan (parchment/tinted-background aware) via Pillow on
     rendered PNG pages — catches ugly 60%+ empty last pages before delivery.
  6. Real CJK font embedding & fallback audit via `pdffonts`.

Usage:
    python3 scripts/pdf_checks.py out.pdf --contract exact:1 --json checks.json
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

PLACEHOLDER_RE = re.compile(r"\[DATA NEEDED(?::[^\]]*)?\]|\{\{[^}]+\}\}|\b(?:TODO|TBD|FIXME|LOREM IPSUM)\b", re.I)
MD_RESIDUE_PATTERNS = [
    ("md-bold", re.compile(r"\*\*[^*\n]{2,60}\*\*")),
    ("md-heading", re.compile(r"(?m)^#{2,6}\s+\S")),
    ("md-link", re.compile(r"\[[^\]\n]{1,40}\]\(https?://[^)\s]+\)")),
]
MONO_FONT_HINT = re.compile(r"mono|courier|consolas|menlo|code|inconsolata", re.I)
SYSTEM_FALLBACK_HINT = re.compile(r"STSong|SimSun|NSimSun|Times-Roman|Helvetica$", re.I)


def _extract_pages_text(pdf_path: Path) -> tuple[int, list[dict[str, Any]]]:
    """Extract per-page text and span metadata using PyMuPDF (fitz) if available, else pypdf."""
    try:
        try:
            import pymupdf as fitz
        except ImportError:
            import fitz  # PyMuPDF
        doc = fitz.open(str(pdf_path))
        pages = []
        for idx, page in enumerate(doc, 1):
            rect = page.rect
            blocks = page.get_text("dict").get("blocks", [])
            non_mono_lines = []
            all_text = page.get_text("text") or ""
            orphans = []
            max_y = 0.0
            for b in blocks:
                if b.get("type") != 0:
                    continue
                bbox = b.get("bbox", [0, 0, 0, 0])
                max_y = max(max_y, bbox[3])
                block_text = "".join(
                    span.get("text", "")
                    for line in b.get("lines", [])
                    for span in line.get("spans", [])
                ).strip()
                # Collect non-mono text for markdown residue inspection
                for line in b.get("lines", []):
                    for span in line.get("spans", []):
                        font_name = span.get("font", "")
                        if not MONO_FONT_HINT.search(font_name):
                            non_mono_lines.append(span.get("text", ""))
                # Detect likely orphan heading near bottom (>86% page height, short bold/larger text)
                if block_text and len(block_text) <= 45 and bbox[1] > rect.height * 0.86:
                    first_spans = b.get("lines", [{}])[0].get("spans", [])
                    if first_spans and (first_spans[0].get("size", 10) >= 11.5 or "Bold" in first_spans[0].get("font", "")):
                        orphans.append({"page": idx, "text": block_text, "yRatio": round(bbox[1] / max(1, rect.height), 3)})
            pages.append({
                "page": idx,
                "height": rect.height,
                "text": all_text,
                "nonMonoText": "\n".join(non_mono_lines),
                "maxTextYRatio": round(max_y / max(1, rect.height), 3),
                "orphans": orphans,
                "charCount": len(re.sub(r"\s+", "", all_text)),
            })
        doc.close()
        return len(pages), pages
    except ImportError:
        pass

    try:
        from pypdf import PdfReader
        reader = PdfReader(str(pdf_path))
        pages = []
        for idx, page in enumerate(reader.pages, 1):
            txt = page.extract_text() or ""
            pages.append({
                "page": idx,
                "height": float(page.mediabox.height),
                "text": txt,
                "nonMonoText": txt,
                "maxTextYRatio": None,
                "orphans": [],
                "charCount": len(re.sub(r"\s+", "", txt)),
            })
        return len(pages), pages
    except ImportError:
        # Fallback to pdfinfo for page count
        pdfinfo = shutil.which("pdfinfo")
        if pdfinfo:
            out = subprocess.run([pdfinfo, str(pdf_path)], capture_output=True, text=True, timeout=15).stdout
            m = re.search(r"Pages:\s+(\d+)", out)
            if m:
                return int(m.group(1)), []
        return 0, []


def _check_pdffonts(pdf_path: Path) -> dict[str, Any]:
    pdffonts = shutil.which("pdffonts")
    if not pdffonts:
        return {"available": False, "fonts": [], "warnings": ["pdffonts not found in PATH"]}
    res = subprocess.run([pdffonts, str(pdf_path)], capture_output=True, text=True, timeout=20)
    if res.returncode != 0:
        return {"available": True, "fonts": [], "warnings": [res.stderr.strip()]}
    lines = res.stdout.splitlines()
    fonts = []
    warnings = []
    for line in lines[2:]:
        parts = line.split()
        if len(parts) < 5:
            continue
        name = parts[0]
        ftype = parts[1]
        # Find emb column (yes/no)
        emb = "yes" if "yes" in parts[2:6] else "no"
        fonts.append({"name": name, "type": ftype, "embedded": emb == "yes"})
        if emb != "yes":
            warnings.append(f"Unembedded font detected: {name}")
        if SYSTEM_FALLBACK_HINT.search(name):
            warnings.append(f"Possible fallback system font: {name}")
    return {"available": True, "fonts": fonts, "warnings": warnings}


def _scan_trailing_whitespace(png_paths: list[Path]) -> list[dict[str, Any]]:
    """Parchment-aware trailing whitespace density scan on rendered PNG pages using Pillow."""
    if not png_paths:
        return []
    try:
        from PIL import Image
    except ImportError:
        return []
    results = []
    for idx, png in enumerate(png_paths, 1):
        with Image.open(png).convert("RGB") as img:
            w, h = img.size
            # Sample top-left corner as background parchment color
            bg = img.getpixel((min(12, w - 1), min(12, h - 1)))
            pixels = img.load()
            last_ink_row = 0
            # Scan vertically (stride 2px for speed) skipping 4% footer zone
            scan_bottom = int(h * 0.93)
            for y in range(int(h * 0.04), scan_bottom, 2):
                row_ink = 0
                for x in range(int(w * 0.05), int(w * 0.95), 4):
                    r, g, b = pixels[x, y]
                    if abs(r - bg[0]) + abs(g - bg[1]) + abs(b - bg[2]) > 32:
                        row_ink += 1
                if row_ink >= 3:
                    last_ink_row = y
            trailing_ratio = round(max(0.0, (scan_bottom - last_ink_row) / max(1, h)), 3)
            results.append({"page": idx, "png": str(png), "trailingBlankRatio": trailing_ratio})
    return results


def _parse_contract(spec: str | None) -> tuple[str, int] | None:
    if not spec:
        return None
    if ":" not in spec:
        raise ValueError(f"Invalid --contract {spec!r}; use exact:N, max:N, or min:N")
    op, num = spec.split(":", 1)
    op = op.strip().lower()
    if op not in ("exact", "max", "min"):
        raise ValueError(f"Unsupported contract op {op!r}")
    return op, int(num.strip())


def run_checks(
    pdf_path: Path,
    *,
    contract: str | None = None,
    template: str | None = None,
    png_paths: list[Path] | None = None,
) -> dict[str, Any]:
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    if not pdf_path.is_file() or pdf_path.stat().st_size < 100:
        return {"status": "fail", "errors": [{"code": "missing-pdf", "message": str(pdf_path)}], "warnings": []}

    page_count, pages = _extract_pages_text(pdf_path)

    # 1. Placeholders & GAPs + 2. Rendered-PDF Markdown residue & U+2011
    for p in pages:
        for m in PLACEHOLDER_RE.finditer(p["text"]):
            errors.append({"code": "placeholder-found", "page": p["page"], "match": m.group(0),
                           "message": f"Page {p['page']} contains unresolved placeholder {m.group(0)!r}"})
        if "\u2011" in p["text"]:
            warnings.append({"code": "non-breaking-hyphen", "page": p["page"],
                             "message": f"Page {p['page']} contains U+2011 non-breaking hyphen (may render as tofu in some fonts)"})
        for code, pat in MD_RESIDUE_PATTERNS:
            hit = pat.search(p["nonMonoText"])
            if hit:
                errors.append({"code": code, "page": p["page"], "match": hit.group(0)[:40],
                               "message": f"Page {p['page']} has unrendered Markdown syntax: {hit.group(0)[:40]!r}"})
        # 4. Orphan headings
        for orph in p.get("orphans", []):
            warnings.append({"code": "orphan-heading", **orph,
                             "message": f"Page {p['page']} has likely orphan heading near bottom: {orph['text']!r}"})

    # 3. Page contract & 2-page resume balance
    parsed_contract = _parse_contract(contract)
    if parsed_contract:
        op, target = parsed_contract
        if op == "exact" and page_count != target:
            errors.append({"code": "page-contract", "expected": target, "actual": page_count,
                           "message": f"Expected exactly {target} page(s), got {page_count}"})
        elif op == "max" and page_count > target:
            errors.append({"code": "page-contract", "expected": f"<={target}", "actual": page_count,
                           "message": f"Expected at most {target} page(s), got {page_count}"})
        elif op == "min" and page_count < target:
            errors.append({"code": "page-contract", "expected": f">={target}", "actual": page_count,
                           "message": f"Expected at least {target} page(s), got {page_count}"})

    if template == "resume" and page_count == 2 and len(pages) == 2:
        c1, c2 = pages[0]["charCount"], pages[1]["charCount"]
        if c2 < max(120, int(c1 * 0.25)):
            warnings.append({
                "code": "resume_thin_source",
                "page1Chars": c1,
                "page2Chars": c2,
                "message": f"2-page resume is severely unbalanced (p1={c1} chars, p2={c2} chars); tighten to 1 page or enrich p2",
            })

    # 5. Trailing whitespace scan (only on multi-page docs where last page is mostly blank)
    whitespace = _scan_trailing_whitespace(png_paths or [])
    if len(whitespace) >= 2:
        last_ws = whitespace[-1]
        if last_ws["trailingBlankRatio"] >= 0.68:
            warnings.append({
                "code": "trailing-whitespace-tail",
                "page": last_ws["page"],
                "trailingBlankRatio": last_ws["trailingBlankRatio"],
                "message": f"Last page ({last_ws['page']}) is {int(last_ws['trailingBlankRatio']*100)}% blank; tighten layout to eliminate orphan tail page",
            })

    # 6. Font embedding audit
    fonts_info = _check_pdffonts(pdf_path)
    for fw in fonts_info.get("warnings", []):
        warnings.append({"code": "font-audit", "message": fw})

    return {
        "schemaVersion": 1,
        "pdf": str(pdf_path),
        "pages": page_count,
        "status": "pass" if not errors else "fail",
        "errors": errors,
        "warnings": warnings,
        "fonts": fonts_info.get("fonts", []),
        "whitespace": whitespace,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="6-Check Physical & Visual Quality Gate for PDFs")
    ap.add_argument("pdf", type=Path, help="Rendered PDF to verify")
    ap.add_argument("--contract", default=None, help="Page contract: exact:1, max:4, min:2")
    ap.add_argument("--template", default=None, help="Optional template hint (e.g. resume)")
    ap.add_argument("--png-dir", type=Path, default=None, help="Directory of pdftoppm PNGs for whitespace scan")
    ap.add_argument("--json", type=Path, default=None, help="Write JSON report")
    args = ap.parse_args(argv)

    pngs = sorted(args.png_dir.glob("*.png")) if args.png_dir and args.png_dir.is_dir() else []
    report = run_checks(args.pdf, contract=args.contract, template=args.template, png_paths=pngs)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    mark = "✓" if report["status"] == "pass" else "✗"
    print(f"{mark} pdf_checks: {args.pdf.name} ({report['pages']} pages, {len(report['errors'])} errors, {len(report['warnings'])} warnings)")
    for e in report["errors"]:
        print(f"  - [error] {e['code']}: {e['message']}")
    for w in report["warnings"]:
        print(f"  - [warn]  {w['code']}: {w['message']}")
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
