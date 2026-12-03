#!/usr/bin/env python3
"""Track 4 Existing PDF Operations (extract, merge, split, rotate, watermark, encrypt).

Uses `pypdf` (preserving catalog/bookmarks where applicable via clone_document_from_reader)
and `pdfplumber` for accurate text & table extraction.

Usage:
    python3 scripts/pdf_ops.py extract input.pdf --tables --json out.json
    python3 scripts/pdf_ops.py merge a.pdf b.pdf -o combined.pdf
    python3 scripts/pdf_ops.py split input.pdf --pages 1-3 -o part.pdf
    python3 scripts/pdf_ops.py rotate input.pdf --angle 90 --pages 1 -o rotated.pdf
    python3 scripts/pdf_ops.py encrypt input.pdf --password secret -o locked.pdf
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any


def parse_page_ranges(spec: str | None, total_pages: int) -> list[int]:
    """Parse 1-based page ranges like '1-3,5,7-8' into 0-based page indices."""
    if not spec or spec.strip().lower() == "all":
        return list(range(total_pages))
    indices: list[int] = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a_str, b_str = part.split("-", 1)
            a = max(1, int(a_str.strip()))
            b = min(total_pages, int(b_str.strip()))
            indices.extend(range(a - 1, b))
        else:
            p = int(part)
            if 1 <= p <= total_pages:
                indices.append(p - 1)
    return indices


def _atomic_write_pdf(writer, out_path: Path) -> int:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix="pdfops-", suffix=".pdf", dir=str(out_path.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        with open(tmp_path, "wb") as fh:
            writer.write(fh)
        os.replace(tmp_path, out_path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink()
    return len(writer.pages)


def op_extract(pdf_path: Path, *, tables: bool = False) -> dict[str, Any]:
    try:
        import pdfplumber
        pages_out = []
        with pdfplumber.open(str(pdf_path)) as pdf:
            for idx, page in enumerate(pdf.pages, 1):
                item: dict[str, Any] = {
                    "page": idx,
                    "width": round(float(page.width), 2),
                    "height": round(float(page.height), 2),
                    "text": page.extract_text() or "",
                }
                if tables:
                    item["tables"] = page.extract_tables() or []
                pages_out.append(item)
        return {"engine": "pdfplumber", "pdf": str(pdf_path), "pageCount": len(pages_out), "pages": pages_out}
    except ImportError:
        from pypdf import PdfReader
        reader = PdfReader(str(pdf_path))
        pages_out = [
            {"page": i, "text": p.extract_text() or "", "tables": []}
            for i, p in enumerate(reader.pages, 1)
        ]
        return {"engine": "pypdf", "pdf": str(pdf_path), "pageCount": len(pages_out), "pages": pages_out}


def op_merge(inputs: list[Path], out_path: Path) -> int:
    from pypdf import PdfWriter
    writer = PdfWriter()
    for p in inputs:
        writer.append(str(p))
    return _atomic_write_pdf(writer, out_path)


def op_split(pdf_path: Path, out_path: Path, pages_spec: str) -> int:
    from pypdf import PdfReader, PdfWriter
    reader = PdfReader(str(pdf_path))
    indices = parse_page_ranges(pages_spec, len(reader.pages))
    if not indices:
        raise ValueError(f"No valid pages matched {pages_spec!r} (total={len(reader.pages)})")
    writer = PdfWriter()
    for idx in indices:
        writer.add_page(reader.pages[idx])
    return _atomic_write_pdf(writer, out_path)


def op_rotate(pdf_path: Path, out_path: Path, angle: int, pages_spec: str | None) -> int:
    from pypdf import PdfReader, PdfWriter
    reader = PdfReader(str(pdf_path))
    writer = PdfWriter()
    writer.clone_document_from_reader(reader)
    targets = set(parse_page_ranges(pages_spec, len(writer.pages)))
    for idx in targets:
        writer.pages[idx].rotate(angle)
    return _atomic_write_pdf(writer, out_path)


def op_encrypt(pdf_path: Path, out_path: Path, password: str) -> int:
    from pypdf import PdfReader, PdfWriter
    reader = PdfReader(str(pdf_path))
    writer = PdfWriter()
    writer.clone_document_from_reader(reader)
    writer.encrypt(password)
    return _atomic_write_pdf(writer, out_path)


def op_watermark(pdf_path: Path, watermark_pdf: Path, out_path: Path) -> int:
    from pypdf import PdfReader, PdfWriter
    reader = PdfReader(str(pdf_path))
    wm = PdfReader(str(watermark_pdf)).pages[0]
    writer = PdfWriter()
    writer.clone_document_from_reader(reader)
    for page in writer.pages:
        page.merge_page(wm)
    return _atomic_write_pdf(writer, out_path)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Existing PDF operations (extract, merge, split, rotate, watermark, encrypt)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_ext = sub.add_parser("extract", help="Extract text and optional tables")
    p_ext.add_argument("pdf", type=Path)
    p_ext.add_argument("--tables", action="store_true")
    p_ext.add_argument("--json", type=Path, default=None)

    p_mrg = sub.add_parser("merge", help="Merge multiple PDFs")
    p_mrg.add_argument("pdfs", nargs="+", type=Path)
    p_mrg.add_argument("-o", "--output", type=Path, required=True)

    p_spl = sub.add_parser("split", help="Extract selected pages")
    p_spl.add_argument("pdf", type=Path)
    p_spl.add_argument("--pages", required=True, help="e.g. 1-3,5")
    p_spl.add_argument("-o", "--output", type=Path, required=True)

    p_rot = sub.add_parser("rotate", help="Rotate pages preserving bookmarks")
    p_rot.add_argument("pdf", type=Path)
    p_rot.add_argument("--angle", type=int, required=True, choices=(90, 180, 270, -90))
    p_rot.add_argument("--pages", default="all")
    p_rot.add_argument("-o", "--output", type=Path, required=True)

    p_enc = sub.add_parser("encrypt", help="Password-protect PDF")
    p_enc.add_argument("pdf", type=Path)
    p_enc.add_argument("--password", required=True)
    p_enc.add_argument("-o", "--output", type=Path, required=True)

    p_wm = sub.add_parser("watermark", help="Overlay single-page watermark PDF")
    p_wm.add_argument("pdf", type=Path)
    p_wm.add_argument("--watermark", type=Path, required=True)
    p_wm.add_argument("-o", "--output", type=Path, required=True)

    args = ap.parse_args(argv)
    try:
        if args.cmd == "extract":
            res = op_extract(args.pdf, tables=args.tables)
            out = json.dumps(res, ensure_ascii=False, indent=2)
            if args.json:
                args.json.parent.mkdir(parents=True, exist_ok=True)
                args.json.write_text(out + "\n", encoding="utf-8")
            else:
                print(out)
        elif args.cmd == "merge":
            n = op_merge(args.pdfs, args.output)
            print(f"✓ merged {len(args.pdfs)} PDFs -> {args.output} ({n} pages)")
        elif args.cmd == "split":
            n = op_split(args.pdf, args.output, args.pages)
            print(f"✓ split -> {args.output} ({n} pages)")
        elif args.cmd == "rotate":
            n = op_rotate(args.pdf, args.output, args.angle, args.pages)
            print(f"✓ rotated -> {args.output} ({n} pages)")
        elif args.cmd == "encrypt":
            n = op_encrypt(args.pdf, args.output, args.password)
            print(f"✓ encrypted -> {args.output} ({n} pages)")
        elif args.cmd == "watermark":
            n = op_watermark(args.pdf, args.watermark, args.output)
            print(f"✓ watermarked -> {args.output} ({n} pages)")
        return 0
    except Exception as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
