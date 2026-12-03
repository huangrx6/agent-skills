#!/usr/bin/env python3
"""Safe headless LibreOffice converter for .pptx -> .pdf -> .png visual QA.

Avoids two common LibreOffice failure modes:
  1. Hanging on unreachable external URLs in slide .rels files (strips TargetMode="External"
     relationships on a temporary copy before conversion).
  2. Profile lock contention when running concurrently (uses an isolated temp UserInstallation).

Usage:
    python3 scripts/soffice_safe.py deck.pptx --out-pdf deck-pptx.pdf --png-dir shots/
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"


def strip_external_rels(src_pptx: Path, dst_pptx: Path) -> int:
    """Copy PPTX while removing TargetMode='External' relationships to avoid network stalls."""
    stripped = 0
    ET.register_namespace("", PKG_REL_NS)
    with zipfile.ZipFile(src_pptx, "r") as zin, zipfile.ZipFile(dst_pptx, "w", zipfile.ZIP_DEFLATED) as zout:
        for info in zin.infolist():
            if info.is_dir() or info.filename.endswith("/"):
                continue
            data = zin.read(info.filename)
            if info.filename.endswith(".rels"):
                try:
                    root = ET.fromstring(data)
                    removed = False
                    for rel in list(root):
                        if rel.attrib.get("TargetMode") == "External":
                            root.remove(rel)
                            stripped += 1
                            removed = True
                    if removed:
                        data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
                except ET.ParseError:
                    pass
            zout.writestr(info.filename, data)
    return stripped


def convert_pptx_to_pdf(pptx_path: Path, out_pdf: Path, *, timeout: int = 90) -> Path:
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        raise RuntimeError("LibreOffice (soffice) not found in PATH")
    with tempfile.TemporaryDirectory(prefix="soffice-safe-") as tmp:
        tmp_dir = Path(tmp)
        safe_pptx = tmp_dir / pptx_path.name
        strip_external_rels(pptx_path, safe_pptx)
        profile_dir = tmp_dir / "lo-profile"
        out_dir = tmp_dir / "out"
        out_dir.mkdir()
        cmd = [
            soffice,
            "--headless",
            "--norestore",
            "--nolockcheck",
            f"-env:UserInstallation={profile_dir.resolve().as_uri()}",
            "--convert-to",
            "pdf",
            "--outdir",
            str(out_dir),
            str(safe_pptx),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        produced = out_dir / (safe_pptx.stem + ".pdf")
        if res.returncode != 0 or not produced.is_file():
            raise RuntimeError(f"soffice conversion failed (code={res.returncode}): {res.stderr.strip() or res.stdout.strip()}")
        out_pdf.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(produced, out_pdf)
    return out_pdf


def pdf_to_pngs(pdf_path: Path, png_dir: Path, *, dpi: int = 150) -> list[Path]:
    pdftoppm = shutil.which("pdftoppm")
    if not pdftoppm:
        raise RuntimeError("pdftoppm not found in PATH")
    png_dir.mkdir(parents=True, exist_ok=True)
    prefix = png_dir / "slide"
    res = subprocess.run(
        [pdftoppm, "-png", "-r", str(dpi), str(pdf_path), str(prefix)],
        capture_output=True,
        text=True,
        timeout=90,
    )
    if res.returncode != 0:
        raise RuntimeError(f"pdftoppm failed: {res.stderr.strip()}")
    return sorted(png_dir.glob("slide-*.png"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Safe headless LibreOffice PPTX->PDF->PNG converter")
    ap.add_argument("pptx", type=Path, help="Input .pptx file")
    ap.add_argument("--out-pdf", type=Path, default=None, help="Output PDF path")
    ap.add_argument("--png-dir", type=Path, default=None, help="Optional directory for PNG page renders")
    ap.add_argument("--dpi", type=int, default=150, help="PNG DPI (default 150)")
    args = ap.parse_args(argv)

    if not args.pptx.is_file():
        print(f"✗ File not found: {args.pptx}", file=sys.stderr)
        return 2

    out_pdf = args.out_pdf or args.pptx.with_suffix(".qa.pdf")
    try:
        convert_pptx_to_pdf(args.pptx, out_pdf)
        pngs = pdf_to_pngs(out_pdf, args.png_dir, dpi=args.dpi) if args.png_dir else []
    except Exception as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 1

    print(f"✓ soffice_safe: {out_pdf}" + (f" + {len(pngs)} PNGs in {args.png_dir}" if args.png_dir else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
