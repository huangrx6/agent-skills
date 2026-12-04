#!/usr/bin/env python3
"""Section 10.5 OOXML structural validator and ZIP sanitizer for .pptx outputs.

Validates:
  - ZIP container integrity & stray directory entries (--clean strips them)
  - Required OOXML parts ([Content_Types].xml, ppt/presentation.xml)
  - XML well-formedness across every .xml/.rels part
  - Duplicate cNvPr shape IDs within any slide
  - Valid 6-hex srgbClr values (no '#', no 8-hex RGBA)
  - Valid prstDash presets
  - Internal relationship target existence

Usage:
    python3 scripts/office/validate.py deck.pptx [--clean] [--json qa/validate.json]
"""
from __future__ import annotations

import argparse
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
PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"


def clean_zip(pptx_path: Path) -> int:
    """Rewrite PPTX ZIP without directory entries."""
    removed_dirs = 0
    tmp_fd, tmp_name = tempfile.mkstemp(prefix="pptx-clean-", suffix=".pptx", dir=str(pptx_path.parent))
    os.close(tmp_fd)
    tmp_path = Path(tmp_name)
    try:
        with zipfile.ZipFile(pptx_path, "r") as zin, zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as zout:
            for info in zin.infolist():
                if info.is_dir() or info.filename.endswith("/"):
                    removed_dirs += 1
                    continue
                zout.writestr(info.filename, zin.read(info.filename))
        os.replace(tmp_path, pptx_path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink()
    return removed_dirs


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
                seen_ids: set[str] = set()
                for el in root.iter():
                    if el.tag.endswith("}cNvPr") and "id" in el.attrib:
                        cid = el.attrib["id"]
                        if cid in seen_ids:
                            errors.append({"code": "duplicate-shape-id", "part": name, "id": cid, "message": f"Duplicate shape id {cid}"})
                        seen_ids.add(cid)

            for el in root.iter():
                if el.tag.endswith("}srgbClr"):
                    val = el.attrib.get("val", "")
                    if not HEX6_RE.match(val):
                        errors.append({"code": "invalid-srgb", "part": name, "val": val, "message": f"Invalid srgbClr val={val!r}"})
                elif el.tag.endswith("}prstDash"):
                    val = el.attrib.get("val", "")
                    if val and val not in VALID_PRST_DASH:
                        errors.append({"code": "invalid-prst-dash", "part": name, "val": val, "message": f"Invalid prstDash val={val!r}"})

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


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Validate and sanitize .pptx OOXML structure")
    ap.add_argument("pptx", type=Path, help="Target .pptx file")
    ap.add_argument("--clean", action="store_true", help="Strip ZIP directory entries in-place")
    ap.add_argument("--original", type=Path, default=None, help="Original .pptx baseline for differential validation")
    ap.add_argument("--json", type=Path, default=None, help="Write JSON report")
    args = ap.parse_args(argv)

    if args.clean:
        clean_zip(args.pptx)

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
    print(f"{mark} validate: {args.pptx.name} ({report['slideCount']} slides, {len(report['errors'])} errors, {len(report['warnings'])} warnings)")
    for err in report["errors"][:10]:
        print(f"  - [error] {err['code']} ({err.get('part', '-')}): {err['message']}")
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
