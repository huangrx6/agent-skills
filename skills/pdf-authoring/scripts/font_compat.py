#!/usr/bin/env python3
"""CID-keyed CFF (.otf) -> TrueType (.ttf) compatibility converter with SHA256 caching.

Why this exists:
  When WeasyPrint/Cairo subsets CID-keyed OpenType CFF CJK fonts (such as Source Han
  Sans/Serif .otf), macOS Preview and MuPDF can occasionally render blank CJK glyphs.
  Converting CID-CFF outlines to quadratic TrueType (.ttf) outlines and caching the result
  by SHA256 eliminates blank-glyph corruption cleanly.

Usage:
    python3 scripts/font_compat.py --inspect /path/to/font.otf
    python3 scripts/font_compat.py --ensure /path/to/font.otf --cache-dir ~/.agent-skills/data/pdf-authoring/font-cache
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any


def default_cache_dir() -> Path:
    home = Path(os.environ.get("AGENT_SKILLS_HOME", "~/.agent-skills")).expanduser()
    data = Path(os.environ.get("AGENT_SKILLS_DATA_DIR", home / "data")).expanduser()
    return data / "pdf-authoring" / "font-cache"


def inspect_font(font_path: Path) -> dict[str, Any]:
    if not font_path.is_file():
        raise FileNotFoundError(f"Font not found: {font_path}")
    try:
        from fontTools.ttLib import TTFont
    except ImportError:
        return {
            "path": str(font_path),
            "sfntVersion": None,
            "isCff": font_path.suffix.lower() == ".otf",
            "isCidCff": False,
            "needsConversion": False,
            "note": "fontTools not installed; skipped binary inspection",
        }

    with TTFont(str(font_path), lazy=True) as font:
        is_cff = "CFF " in font or "CFF2" in font
        is_cid = False
        if "CFF " in font:
            try:
                cff_table = font["CFF "].cff
                top = cff_table.topDictIndex[0]
                is_cid = hasattr(top, "ROS") and top.ROS is not None
            except Exception:
                is_cid = False
        return {
            "path": str(font_path),
            "sfntVersion": repr(font.sfntVersion),
            "isCff": is_cff,
            "isCidCff": is_cid,
            "needsConversion": bool(is_cff and is_cid),
        }


def ensure_compatible_font(font_path: Path, cache_dir: Path | None = None) -> dict[str, Any]:
    """Return original path if already TrueType/compatible, or cached converted .ttf path."""
    info = inspect_font(font_path)
    if not info["needsConversion"]:
        return {**info, "resolvedPath": str(font_path), "converted": False, "cached": False}

    cdir = cache_dir or default_cache_dir()
    cdir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(font_path.read_bytes()).hexdigest()[:16]
    out_ttf = cdir / f"{font_path.stem}-{digest}.ttf"
    if out_ttf.is_file() and out_ttf.stat().st_size > 0:
        return {**info, "resolvedPath": str(out_ttf), "converted": True, "cached": True}

    # Try converting CFF -> TrueType quadratic curves via fontTools.cu2qu
    try:
        from fontTools.ttLib import TTFont, newTable
        from fontTools.pens.cu2quPen import Cu2QuPen
        from fontTools.pens.ttGlyphPen import TTGlyphPen

        with TTFont(str(font_path)) as font:
            glyph_order = font.getGlyphOrder()
            glyph_set = font.getGlyphSet()
            glyf = newTable("glyf")
            glyf.glyphs = {}
            for name in glyph_order:
                tt_pen = TTGlyphPen(glyph_set)
                cu2qu_pen = Cu2QuPen(tt_pen, max_err=1.0, reverse_direction=True)
                glyph_set[name].draw(cu2qu_pen)
                glyf.glyphs[name] = tt_pen.glyph()
            font["glyf"] = glyf
            font["loca"] = newTable("loca")
            font["maxp"].tableVersion = 0x00010000
            if "CFF " in font:
                del font["CFF "]
            font.sfntVersion = "\x00\x01\x00\x00"
            font.save(str(out_ttf))
        return {**info, "resolvedPath": str(out_ttf), "converted": True, "cached": False}
    except Exception as exc:
        # Fail-safe: return original font with clear warning rather than crashing build
        return {
            **info,
            "resolvedPath": str(font_path),
            "converted": False,
            "cached": False,
            "warning": f"CFF->TTF conversion skipped ({exc}); prefer native .ttf CJK font",
        }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Inspect or convert CID-CFF .otf fonts for PDF compatibility")
    ap.add_argument("--inspect", type=Path, default=None, help="Inspect font tables")
    ap.add_argument("--ensure", type=Path, default=None, help="Ensure PDF-compatible font (converts CID-CFF to cached .ttf)")
    ap.add_argument("--cache-dir", type=Path, default=None, help="Override font cache directory")
    args = ap.parse_args(argv)

    try:
        if args.inspect:
            res = inspect_font(args.inspect)
        elif args.ensure:
            res = ensure_compatible_font(args.ensure, args.cache_dir)
        else:
            ap.print_help()
            return 2
    except Exception as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 1

    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
