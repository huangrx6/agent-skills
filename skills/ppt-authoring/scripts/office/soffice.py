#!/usr/bin/env python3
"""Safe headless LibreOffice converter + 200 DPI PNG + 4-quadrant 2x visual QA slicer.

Supports both:
  1. Direct LibreOffice-compatible invocation:
       python3 scripts/office/soffice.py --headless --convert-to pdf deck.pptx [--outdir qa/]
  2. Full Section 10.2 visual QA pipeline:
       python3 scripts/office/soffice.py deck.pptx --out-pdf qa/deck.pdf --png-dir qa/pages --dpi 200 --quadrants

Avoids two common LibreOffice failure modes:
  - Hanging on unreachable external URLs in slide .rels files (strips TargetMode="External").
  - Profile lock contention when running concurrently (uses isolated temp UserInstallation).
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"


def strip_external_rels(src_pptx: Path, dst_pptx: Path) -> int:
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


def pdf_to_pngs(pdf_path: Path, png_dir: Path, *, dpi: int = 200) -> list[Path]:
    pdftoppm = shutil.which("pdftoppm")
    if not pdftoppm:
        raise RuntimeError("pdftoppm not found in PATH")
    png_dir.mkdir(parents=True, exist_ok=True)
    for old in png_dir.glob("slide-*.png"):
        old.unlink()
    prefix = png_dir / "slide"
    res = subprocess.run(
        [pdftoppm, "-png", "-r", str(dpi), str(pdf_path), str(prefix)],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if res.returncode != 0:
        raise RuntimeError(f"pdftoppm failed: {res.stderr.strip()}")
    return sorted(png_dir.glob("slide-*.png"))


def slice_quadrants(pngs: list[Path], out_dir: Path, *, scale: float = 2.0) -> list[Path]:
    """Slice each full-slide PNG into 4 quadrants (TL/TR/BL/BR) upscaled 2x for Section 10.2 review."""
    from PIL import Image

    out_dir.mkdir(parents=True, exist_ok=True)
    created: list[Path] = []
    # Small 4% overlap along center seams so elements crossing midpoint remain intact
    for png in pngs:
        with Image.open(png) as im:
            w, h = im.size
            mx, my = w // 2, h // 2
            pad_x, pad_y = int(w * 0.03), int(h * 0.03)
            quads = {
                "q1_tl": (0, 0, min(w, mx + pad_x), min(h, my + pad_y)),
                "q2_tr": (max(0, mx - pad_x), 0, w, min(h, my + pad_y)),
                "q3_bl": (0, max(0, my - pad_y), min(w, mx + pad_x), h),
                "q4_br": (max(0, mx - pad_x), max(0, my - pad_y), w, h),
            }
            for tag, box in quads.items():
                crop = im.crop(box)
                if scale != 1.0:
                    nw = int(round(crop.width * scale))
                    nh = int(round(crop.height * scale))
                    crop = crop.resize((nw, nh), Image.Resampling.LANCZOS)
                dest = out_dir / f"{png.stem}-{tag}.png"
                crop.save(dest, format="PNG")
                created.append(dest)
    return created


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Safe headless LibreOffice PPTX->PDF->PNG+Quadrants QA renderer")
    ap.add_argument("pptx", type=Path, help="Input .pptx file")
    ap.add_argument("--headless", action="store_true", help="Compatible with standard soffice CLI flag")
    ap.add_argument("--convert-to", default="pdf", help="Target format (pdf)")
    ap.add_argument("--outdir", type=Path, default=None, help="Output directory when using --convert-to pdf")
    ap.add_argument("--out-pdf", type=Path, default=None, help="Explicit output PDF path")
    ap.add_argument("--png-dir", type=Path, default=None, help="Directory for rendered PNG pages")
    ap.add_argument("--dpi", type=int, default=200, help="PNG render DPI (default 200 per Section 10.2)")
    ap.add_argument("--quadrants", action="store_true", help="Also generate 4 zoomed (2x) quadrant PNGs per slide")
    args = ap.parse_args(argv)

    if not args.pptx.is_file():
        print(f"✗ File not found: {args.pptx}", file=sys.stderr)
        return 2

    if args.out_pdf:
        out_pdf = args.out_pdf
    elif args.outdir:
        out_pdf = args.outdir / (args.pptx.stem + ".pdf")
    else:
        out_pdf = args.pptx.with_suffix(".pdf")

    try:
        convert_pptx_to_pdf(args.pptx, out_pdf)
        pngs = pdf_to_pngs(out_pdf, args.png_dir, dpi=args.dpi) if args.png_dir else []
        quads = slice_quadrants(pngs, args.png_dir / "quadrants") if (args.quadrants and args.png_dir and pngs) else []
    except Exception as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 1

    msg = f"✓ soffice: {out_pdf}"
    if pngs:
        msg += f" + {len(pngs)} PNGs ({args.dpi} DPI) in {args.png_dir}"
    if quads:
        msg += f" + {len(quads)} quadrant PNGs in {args.png_dir / 'quadrants'}"
    print(msg)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
