#!/usr/bin/env python3
"""One-Shot PDF Delivery Gate + Environment Doctor for pdf-authoring v2.

Runs in a single global deadline:
  1. Render PDF via selected track (`weasy`, `cdp-onepage`, `cdp-print`, `typst`).
  2. Export visual QA PNGs via `pdftoppm`.
  3. Run the full 6-check gate (`pdf_checks.py`) + optional `content.json` visibility coverage.
  4. Print exact pass/fail summary and paths to PNGs for visual inspection.

Usage:
    python3 scripts/deliver.py --doctor
    python3 scripts/deliver.py input.json --track weasy --template one-pager --contract exact:1 -o out.pdf --png-dir qa/
    python3 scripts/deliver.py page.html --track cdp-onepage -o scroll.pdf --png-dir qa/
"""
from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent


def _load(name: str):
    path = HERE / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"_pdfd_{name}", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


input_ir = _load("input_ir")
render_weasy = _load("render_weasy")
render_cdp_pdf = _load("render_cdp_pdf")
pdf_checks = _load("pdf_checks")


def doctor() -> dict[str, Any]:
    mods = {}
    for m in ("pypdf", "pdfplumber", "fitz", "markdown", "pygments", "fontTools", "PIL", "websockets"):
        mods[m] = importlib.util.find_spec(m) is not None
    weasy_ok = False
    weasy_err = None
    if importlib.util.find_spec("weasyprint") is not None:
        try:
            import weasyprint  # noqa: F401
            weasy_ok = True
        except Exception as exc:
            weasy_err = str(exc)
    mods["weasyprint"] = weasy_ok
    bins = {b: shutil.which(b) for b in ("pdftoppm", "pdfinfo", "pdffonts", "typst", "typstyle", "qpdf", "tesseract", "uv")}
    try:
        chrome = render_cdp_pdf.find_chrome()
    except RuntimeError:
        chrome = None
    cdp_ok = bool(chrome and mods["websockets"])
    return {
        "python": sys.version.split()[0],
        "chrome": chrome,
        "modules": mods,
        "weasyprintNativeError": weasy_err,
        "binaries": bins,
        "tracksReady": {
            "track1_weasy_native": weasy_ok,
            "track1_paged_ready": bool(weasy_ok or cdp_ok),
            "track2_typst": bool(bins["typst"]),
            "track3_cdp": cdp_ok,
            "track4_ops": bool(mods["pypdf"] or mods["pdfplumber"]),
        },
        "uvHint": "uv run --with pypdf --with pdfplumber --with pymupdf --with markdown --with pygments --with fonttools --with pillow --with websockets",
    }


def export_pngs(pdf_path: Path, png_dir: Path, *, dpi: int = 150, timeout: float = 45.0) -> list[Path]:
    pdftoppm = shutil.which("pdftoppm")
    if not pdftoppm:
        return []
    png_dir.mkdir(parents=True, exist_ok=True)
    for old in png_dir.glob("page-*.png"):
        old.unlink()
    res = subprocess.run(
        [pdftoppm, "-png", "-r", str(dpi), str(pdf_path), str(png_dir / "page")],
        capture_output=True,
        text=True,
        timeout=max(5, int(timeout)),
    )
    if res.returncode != 0:
        raise RuntimeError(f"pdftoppm failed: {res.stderr.strip()}")
    return sorted(png_dir.glob("page-*.png"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="One-Shot PDF Delivery Gate + Doctor")
    ap.add_argument("source", nargs="?", type=Path, default=None, help="Input .html/.md/.json/.typ or MD dir")
    ap.add_argument("-o", "--output", type=Path, default=None, help="Output PDF path")
    ap.add_argument("--track", choices=("weasy", "cdp-onepage", "cdp-screen", "cdp-print", "typst"), default="weasy")
    ap.add_argument("--template", choices=render_weasy.VALID_TEMPLATES, default="report")
    ap.add_argument("--brand", default=None)
    ap.add_argument("--contract", default=None, help="Page contract: exact:1, max:4, min:2")
    ap.add_argument("--png-dir", type=Path, default=None, help="Directory to export QA PNGs")
    ap.add_argument("--dpi", type=int, default=150)
    ap.add_argument("--deadline", type=float, default=120.0, help="Global deadline in seconds")
    ap.add_argument("--json", type=Path, default=None, help="Write full delivery report JSON")
    ap.add_argument("--doctor", action="store_true", help="Inspect available tracks and dependencies")
    args = ap.parse_args(argv)

    if args.doctor:
        print(json.dumps(doctor(), ensure_ascii=False, indent=2))
        return 0

    if not args.source or not args.source.exists():
        print("✗ Valid source path is required", file=sys.stderr)
        return 2

    started = time.monotonic()
    out_pdf = args.output or (args.source.with_suffix(".pdf") if args.source.is_file() else args.source / f"{args.source.name}.pdf")
    coverage_report = None

    try:
        if args.track == "weasy":
            html_out = out_pdf.with_suffix(".rendered.html")
            argv_weasy = [str(args.source), "-o", str(out_pdf), "--template", args.template, "--save-html", str(html_out)]
            if args.brand:
                argv_weasy += ["--brand", args.brand]
            rc = render_weasy.main(argv_weasy)
            if rc != 0:
                return rc
            if args.source.is_file() and args.source.suffix.lower() == ".json":
                ir_data = json.loads(args.source.read_text(encoding="utf-8"))
                coverage_report = input_ir.check_visibility_coverage(ir_data, html_out.read_text(encoding="utf-8"))
        elif args.track.startswith("cdp-"):
            mode_map = {"cdp-onepage": "onepage", "cdp-screen": "screen-vector", "cdp-print": "print-vector"}
            asyncio.run(render_cdp_pdf.render_cdp_pdf(args.source, out_pdf, mode=mode_map[args.track]))
        elif args.track == "typst":
            typst = shutil.which("typst")
            if not typst:
                raise RuntimeError("typst CLI not found in PATH")
            res = subprocess.run([typst, "compile", str(args.source), str(out_pdf)], capture_output=True, text=True, timeout=60)
            if res.returncode != 0:
                raise RuntimeError(f"typst compile failed: {res.stderr.strip()}")

        remaining = max(5.0, args.deadline - (time.monotonic() - started))
        pngs = export_pngs(out_pdf, args.png_dir, dpi=args.dpi, timeout=remaining) if args.png_dir else []

        qa = pdf_checks.run_checks(out_pdf, contract=args.contract, template=args.template, png_paths=pngs)
        if coverage_report and coverage_report["status"] != "pass":
            qa["errors"].append({
                "code": "visibility-coverage",
                "missingFacts": coverage_report["missingFacts"],
                "message": f"Missing {len(coverage_report['missingFacts'])} atomic facts in visible HTML",
            })
            qa["status"] = "fail"

        qa["elapsedSec"] = round(time.monotonic() - started, 2)
        qa["track"] = args.track
        qa["pngs"] = [str(p) for p in pngs]
        if coverage_report:
            qa["coverage"] = coverage_report

        if args.json:
            args.json.parent.mkdir(parents=True, exist_ok=True)
            args.json.write_text(json.dumps(qa, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        mark = "✓" if qa["status"] == "pass" else "✗"
        print(
            f"{mark} deliver ({args.track}): {out_pdf} "
            f"[{qa['pages']} pages, {len(qa['errors'])} errors, {len(qa['warnings'])} warnings, {qa['elapsedSec']}s]"
        )
        if pngs:
            print(f"  Visual QA PNGs ({len(pngs)}): {', '.join(p.name for p in pngs)}")
        for e in qa["errors"]:
            print(f"  - [error] {e['code']}: {e['message']}")
        for w in qa["warnings"]:
            print(f"  - [warn]  {w['code']}: {w['message']}")
        return 0 if qa["status"] == "pass" else 1
    except Exception as exc:
        print(f"✗ deliver failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
