#!/usr/bin/env python3
"""Pre-flight environment & multimodal vision check for ppt-authoring (pptx-studio).

1. Generates an 800x300 white PNG containing large text 'VISION-OK-7319' so the
   calling agent can verify multimodal image reading before starting.
2. Checks CJK font availability via `fc-list :lang=zh`.
3. Checks Node.js, pptxgenjs, LibreOffice (soffice), pdftoppm, and Python deps.

Usage:
    python3 scripts/check_env.py --vision-out vision-check.png
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

VISION_TOKEN = "VISION-OK-7319"


def _find_sans_font() -> str | None:
    candidates = [
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/msyhbd.ttc",
    ]
    for path in candidates:
        if Path(path).is_file():
            return path
    return None


def generate_vision_image(out_path: Path, token: str = VISION_TOKEN) -> Path:
    from PIL import Image, ImageDraw, ImageFont

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (800, 300), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)

    font_path = _find_sans_font()
    if font_path:
        font = ImageFont.truetype(font_path, 72)
    else:
        font = ImageFont.load_default(size=64) if hasattr(ImageFont, "load_default") else ImageFont.load_default()

    bbox = draw.textbbox((0, 0), token, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    x = (800 - tw) / 2 - bbox[0]
    y = (300 - th) / 2 - bbox[1]
    draw.text((x, y), token, fill=(20, 20, 20), font=font)
    img.save(out_path, format="PNG")
    return out_path


def check_cjk_fonts() -> dict[str, Any]:
    fc_list = shutil.which("fc-list")
    if not fc_list:
        return {
            "available": False,
            "count": 0,
            "samples": [],
            "note": "fc-list not found; CJK text overflow & LibreOffice QA metrics are approximate.",
        }
    try:
        res = subprocess.run([fc_list, ":lang=zh", "family"], capture_output=True, text=True, timeout=15)
        families = sorted({line.strip().split(",")[0] for line in res.stdout.splitlines() if line.strip()})
        families = [f for f in families if f and not f.startswith(".")]
        return {
            "available": len(families) > 0,
            "count": len(families),
            "samples": families[:10],
            "recommended_font": recommend_font({"samples": families}),
            "note": "OK" if families else "No CJK fonts reported by fc-list :lang=zh; QA results for Chinese are approximate.",
        }
    except Exception as exc:
        return {"available": False, "count": 0, "samples": [], "note": str(exc)}


def check_toolchain(skill_dir: Path) -> dict[str, Any]:
    py_deps = {
        pkg: importlib.util.find_spec(mod) is not None
        for pkg, mod in (("python-pptx", "pptx"), ("Pillow", "PIL"), ("lxml", "lxml"))
    }
    node = shutil.which("node")
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    pdftoppm = shutil.which("pdftoppm")

    node_pkgs: dict[str, bool] = {}
    for pkg in ("pptxgenjs", "react-icons", "sharp"):
        local_dir = skill_dir / "node_modules" / pkg
        node_pkgs[pkg] = local_dir.exists()

    return {
        "python": sys.version.split()[0],
        "python_deps": py_deps,
        "node": node,
        "node_packages_local": node_pkgs,
        "soffice": soffice,
        "pdftoppm": pdftoppm,
        "cjk_fonts": check_cjk_fonts(),
    }


def recommend_font(cjk: dict[str, Any]) -> str:
    samples = [str(s) for s in cjk.get("samples") or [] if str(s) and not str(s).startswith(".")]
    lowered = [s.lower() for s in samples]
    for preferred in (
        "PingFang SC",
        "Hiragino Sans GB",
        "Microsoft YaHei",
        "Noto Sans CJK SC",
        "Heiti SC",
        "Source Han Sans SC",
        "WenQuanYi Micro Hei",
    ):
        if any(preferred.lower() in s for s in lowered):
            return preferred
    return samples[0] if samples else "Arial"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Pre-flight vision & environment check for pptx-studio")
    ap.add_argument("--vision-out", type=Path, default=None, help="Output path for 800x300 VISION-OK-7319 PNG")
    ap.add_argument("--json", action="store_true", help="Print JSON diagnostics")
    args = ap.parse_args(argv)

    skill_dir = Path(__file__).resolve().parent.parent
    report: dict[str, Any] = check_toolchain(skill_dir)
    report["recommended_font"] = report["cjk_fonts"].get("recommended_font") or recommend_font(report["cjk_fonts"])

    if args.vision_out:
        try:
            saved = generate_vision_image(args.vision_out)
            report["vision_image"] = str(saved.resolve())
        except Exception as exc:
            report["vision_error"] = str(exc)
            print(f"✗ Failed to generate vision check image: {exc}", file=sys.stderr)
            return 1

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        missing_py = [name for name, ok in report["python_deps"].items() if not ok]
        return 1 if missing_py else 0

    if args.vision_out:
        print(f"✓ Vision check image generated: {report['vision_image']}")
        print("  → Open this image and verify the exact text before starting Phase 1.")
    cjk = report["cjk_fonts"]
    cjk_mark = "✓" if cjk["available"] else "!"
    print(f"{cjk_mark} CJK fonts: {cjk['count']} families ({', '.join(cjk['samples'][:5]) or 'none'})")
    print(f"• Recommended CJK font: {report['recommended_font']}")
    print(f"• Node: {report['node'] or 'missing'} | local deps: {report['node_packages_local']}")
    print(f"• QA render: soffice={bool(report['soffice'])}, pdftoppm={bool(report['pdftoppm'])}")
    print(f"• Python deps: {report['python_deps']}")
    missing_py = [name for name, ok in report["python_deps"].items() if not ok]
    if missing_py:
        print(f"✗ Missing Python packages: {', '.join(missing_py)}", file=sys.stderr)
        print("  pip install -r requirements.txt", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
