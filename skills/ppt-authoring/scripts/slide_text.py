#!/usr/bin/env python3
"""Section 10.5 Slide text extractor & placeholder/typo audit for .pptx files.

Dumps all text per slide (shapes, tables, speaker notes) in order and flags
residual placeholder strings (xxx, lorem, ipsum, TODO, TBD, 占位, 待补充).

Usage:
    python3 scripts/slide_text.py deck.pptx [--json qa/text.json]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

from pptx import Presentation

PLACEHOLDER_PATTERNS = [
    re.compile(r"\blorem\b", re.I),
    re.compile(r"\bipsum\b", re.I),
    re.compile(r"\bTODO\b"),
    re.compile(r"\bTBD\b"),
    re.compile(r"\bxxx+\b", re.I),
    re.compile(r"待补充|占位文字|占位符"),
]


def inspect_slide_text(pptx_path: Path) -> dict[str, Any]:
    prs = Presentation(str(pptx_path))
    slides_data: list[dict[str, Any]] = []
    placeholders: list[dict[str, Any]] = []

    for idx, slide in enumerate(prs.slides, 1):
        blocks: list[str] = []
        for sh in slide.shapes:
            if sh.has_text_frame:
                txt = sh.text_frame.text.strip()
                if txt:
                    blocks.append(txt)
            if sh.has_table:
                rows_txt = [" | ".join(c.text.strip() for c in row.cells) for row in sh.table.rows]
                blocks.append("\n".join(rows_txt))
        notes = ""
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
            notes = slide.notes_slide.notes_text_frame.text.strip()

        full_slide = "\n".join(blocks + ([f"[NOTES] {notes}"] if notes else []))
        for pat in PLACEHOLDER_PATTERNS:
            for m in pat.finditer(full_slide):
                placeholders.append({
                    "slide": idx,
                    "match": m.group(0),
                    "context": full_slide[max(0, m.start() - 20): m.end() + 20].replace("\n", " "),
                })

        slides_data.append({
            "slide": idx,
            "blocks": blocks,
            "notes": notes,
        })

    return {
        "file": str(pptx_path),
        "slides": len(slides_data),
        "placeholder_hits": placeholders,
        "status": "pass" if not placeholders else "fail",
        "content": slides_data,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Extract slide text & check residual placeholders")
    ap.add_argument("pptx", type=Path, help="Input .pptx file")
    ap.add_argument("--json", type=Path, default=None, help="Optional JSON output path")
    args = ap.parse_args(argv)

    if not args.pptx.is_file():
        print(f"✗ File not found: {args.pptx}", file=sys.stderr)
        return 2

    report = inspect_slide_text(args.pptx)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    for s in report["content"]:
        print(f"=== Slide {s['slide']} ===")
        for b in s["blocks"]:
            print("  " + b.replace("\n", "\n  "))
        if s["notes"]:
            print(f"  [Notes] {s['notes']}")

    print()
    if report["placeholder_hits"]:
        print(f"✗ slide_text: {len(report['placeholder_hits'])} placeholder hits found:")
        for h in report["placeholder_hits"]:
            print(f"  - Slide {h['slide']}: {h['match']!r} in {h['context']!r}")
        return 1

    print(f"✓ slide_text: {report['slides']} slides checked, 0 placeholder hits")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
