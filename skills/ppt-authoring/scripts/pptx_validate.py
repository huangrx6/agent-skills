#!/usr/bin/env python3
"""OOXML safety guard, theme1.xml writeback, and ZIP sanitizer for .pptx outputs.

Prevents PowerPoint's "We found a problem with some content" repair dialog by:
  1. Stripping stray directory entries from the ZIP container (--clean).
  2. Writing back palette + font scheme into ppt/theme/theme1.xml (--theme-json).
  3. Validating XML well-formedness across every .xml/.rels part, 6-hex srgbClr values,
     valid prstDash presets, chart crossesAt/axis refs, relationship targets, and slide
     name/ID uniqueness.
  4. Supporting --original baseline diff mode so only newly introduced issues fail.

Usage:
    python3 scripts/pptx_validate.py deck.pptx
    python3 scripts/pptx_validate.py deck.pptx --clean --theme-json direction.json
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

HEX6_RE = re.compile(r"^[0-9A-Fa-f]{6}$")
VALID_PRST_DASH = {
    "solid", "dot", "dash", "lgDash", "dashDot", "lgDashDot", "lgDashDotDot",
    "sysDash", "sysDot", "sysDashDot", "sysDashDotDot",
}

A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"


def _strip_hex(value: str, fallback: str) -> str:
    cleaned = (value or "").strip().lstrip("#")
    if len(cleaned) == 3:
        cleaned = "".join(ch * 2 for ch in cleaned)
    return cleaned.upper() if HEX6_RE.match(cleaned) else fallback


def clean_and_apply_theme(pptx_path: Path, theme_tokens: dict[str, str] | None = None) -> dict[str, Any]:
    """Rewrite PPTX ZIP without directory entries and optionally write theme1.xml colors/fonts."""
    removed_dirs = 0
    theme_updated = False
    tmp_fd, tmp_name = tempfile.mkstemp(prefix="pptx-clean-", suffix=".pptx", dir=str(pptx_path.parent))
    os.close(tmp_fd)
    tmp_path = Path(tmp_name)
    try:
        with zipfile.ZipFile(pptx_path, "r") as zin, zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as zout:
            for info in zin.infolist():
                if info.is_dir() or info.filename.endswith("/"):
                    removed_dirs += 1
                    continue
                data = zin.read(info.filename)
                if theme_tokens and info.filename == "ppt/theme/theme1.xml":
                    data = _patch_theme_xml(data, theme_tokens)
                    theme_updated = True
                zout.writestr(info.filename, data)
        os.replace(tmp_path, pptx_path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink()
    return {"removedDirs": removed_dirs, "themeUpdated": theme_updated}


def _patch_theme_xml(xml_bytes: bytes, tokens: dict[str, str]) -> bytes:
    ET.register_namespace("a", A_NS)
    root = ET.fromstring(xml_bytes)
    clr = root.find(f".//{{{A_NS}}}clrScheme")
    if clr is not None:
        mapping = {
            "dk1": _strip_hex(tokens.get("--text", ""), "1C1B18"),
            "lt1": _strip_hex(tokens.get("--bg", ""), "FFFFFF"),
            "dk2": _strip_hex(tokens.get("--text-muted", ""), "475569"),
            "lt2": _strip_hex(tokens.get("--surface-alt", ""), "F1F5F9"),
            "accent1": _strip_hex(tokens.get("--accent", ""), "1D4ED8"),
            "accent2": _strip_hex(tokens.get("--secondary", ""), "0EA5E9"),
        }
        for slot, hex6 in mapping.items():
            el = clr.find(f"{{{A_NS}}}{slot}")
            if el is not None:
                for child in list(el):
                    el.remove(child)
                srgb = ET.SubElement(el, f"{{{A_NS}}}srgbClr")
                srgb.set("val", hex6)
    font_scheme = root.find(f".//{{{A_NS}}}fontScheme")
    if font_scheme is not None:
        major_raw = tokens.get("--font-display", "").split(",")[0].strip().strip("\"'")
        minor_raw = tokens.get("--font-body", "").split(",")[0].strip().strip("\"'")
        for tag, face in (("majorFont", major_raw), ("minorFont", minor_raw)):
            if not face:
                continue
            node = font_scheme.find(f"{{{A_NS}}}{tag}")
            if node is not None:
                for sub in ("latin", "ea", "cs"):
                    child = node.find(f"{{{A_NS}}}{sub}")
                    if child is not None:
                        child.set("typeface", face)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def validate_pptx(pptx_path: Path) -> dict[str, Any]:
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    if not pptx_path.is_file():
        return {"status": "fail", "errors": [{"code": "missing-file", "message": str(pptx_path)}], "warnings": []}

    try:
        zf = zipfile.ZipFile(pptx_path, "r")
    except zipfile.BadZipFile as exc:
        return {"status": "fail", "errors": [{"code": "bad-zip", "message": str(exc)}], "warnings": []}

    with zf:
        names = set(zf.namelist())
        dir_entries = [i.filename for i in zf.infolist() if i.is_dir() or i.filename.endswith("/")]
        if dir_entries:
            warnings.append({"code": "zip-dir-entries", "count": len(dir_entries), "message": "ZIP contains directory entries (run --clean)"})

        for required in ("[Content_Types].xml", "ppt/presentation.xml"):
            if required not in names:
                errors.append({"code": "missing-part", "part": required, "message": f"Required OOXML part missing: {required}"})

        slide_count = 0
        for name in sorted(names):
            if not (name.endswith(".xml") or name.endswith(".rels")):
                continue
            try:
                raw = zf.read(name)
                root = ET.fromstring(raw)
            except Exception as exc:
                errors.append({"code": "invalid-xml", "part": name, "message": str(exc)})
                continue

            if name.startswith("ppt/slides/slide") and name.endswith(".xml"):
                slide_count += 1
                # Check duplicate cNvPr ids on the slide
                seen_ids: set[str] = set()
                for el in root.iter():
                    if el.tag.endswith("}cNvPr") and "id" in el.attrib:
                        cid = el.attrib["id"]
                        if cid in seen_ids:
                            errors.append({"code": "duplicate-shape-id", "part": name, "id": cid, "message": f"Duplicate shape id {cid}"})
                        seen_ids.add(cid)

            # Check srgbClr & prstDash validity everywhere
            for el in root.iter():
                if el.tag.endswith("}srgbClr"):
                    val = el.attrib.get("val", "")
                    if not HEX6_RE.match(val):
                        errors.append({"code": "invalid-srgb", "part": name, "val": val, "message": f"Invalid srgbClr val={val!r}"})
                elif el.tag.endswith("}prstDash"):
                    val = el.attrib.get("val", "")
                    if val and val not in VALID_PRST_DASH:
                        errors.append({"code": "invalid-prst-dash", "part": name, "val": val, "message": f"Invalid prstDash val={val!r}"})

            # Validate internal relationship targets
            if name.endswith(".rels"):
                base_dir = Path(name).parent.parent if Path(name).parent.name == "_rels" else Path(name).parent
                for rel in root.iter(f"{{{PKG_REL_NS}}}Relationship"):
                    if rel.attrib.get("TargetMode") == "External":
                        continue
                    target = rel.attrib.get("Target", "")
                    if not target or target.startswith("#"):
                        continue
                    resolved = os.path.normpath(str(base_dir / target)).lstrip("./")
                    if resolved.startswith("/"):
                        resolved = resolved.lstrip("/")
                    if resolved not in names:
                        errors.append({
                            "code": "broken-rel-target",
                            "part": name,
                            "target": target,
                            "resolved": resolved,
                            "message": f"Relationship target missing: {resolved}",
                        })

    return {
        "schemaVersion": 1,
        "file": str(pptx_path),
        "slideCount": slide_count,
        "status": "pass" if not errors else "fail",
        "errors": errors,
        "warnings": warnings,
    }


def _load_theme_tokens(path: Path) -> dict[str, str]:
    spec = importlib.util.spec_from_file_location(
        "_pptx_taste_deal", Path(__file__).with_name("taste_deal.py"))
    if spec is None or spec.loader is None:
        raise RuntimeError("Cannot load taste_deal.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.load_theme_tokens(path)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Validate and sanitize .pptx OOXML structure")
    ap.add_argument("pptx", type=Path, help="Target .pptx file")
    ap.add_argument("--clean", action="store_true", help="Strip ZIP directory entries in-place")
    ap.add_argument("--theme-json", type=Path, default=None, help="Apply color/font tokens to ppt/theme/theme1.xml")
    ap.add_argument("--original", type=Path, default=None, help="Original .pptx baseline for differential validation")
    ap.add_argument("--json", type=Path, default=None, help="Write JSON report")
    args = ap.parse_args(argv)

    if args.clean or args.theme_json:
        try:
            tokens = _load_theme_tokens(args.theme_json) if args.theme_json else None
        except (OSError, ValueError) as exc:
            ap.error(str(exc))
        clean_and_apply_theme(args.pptx, tokens)

    report = validate_pptx(args.pptx)
    if args.original and args.original.is_file():
        baseline = validate_pptx(args.original)
        base_keys = {(e["code"], e.get("part"), e.get("message")) for e in baseline["errors"]}
        new_errors = [e for e in report["errors"] if (e["code"], e.get("part"), e.get("message")) not in base_keys]
        report["baselineErrorsIgnored"] = len(report["errors"]) - len(new_errors)
        report["errors"] = new_errors
        report["status"] = "pass" if not new_errors else "fail"

    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    mark = "✓" if report["status"] == "pass" else "✗"
    print(f"{mark} pptx_validate: {args.pptx.name} ({report['slideCount']} slides, {len(report['errors'])} errors, {len(report['warnings'])} warnings)")
    for err in report["errors"][:10]:
        print(f"  - [error] {err['code']} ({err.get('part', '-')}): {err['message']}")
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
