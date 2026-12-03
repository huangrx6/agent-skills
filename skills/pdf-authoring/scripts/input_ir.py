#!/usr/bin/env python3
"""Input IR validator, fail-closed HTML visibility coverage checker, and multi-file Markdown assembler.

Capabilities:
  1. Validate `content.json` IR and extract `[DATA NEEDED]` gap reports.
  2. Fail-closed visibility coverage check: strips comments, <script>, <style>, and
     hidden/display:none/aria-hidden elements before verifying every atomic fact appears
     visibly in the rendered HTML.
  3. Multi-file Markdown folder assembly: strict UTF-8 byte-order sort, YAML front-matter
     inheritance across files, cross-file relative `.md` link rewriting to internal PDF
     anchors, and Fail-Fast on broken links or missing local images.

Usage:
    python3 scripts/input_ir.py --check-coverage content.json rendered.html
    python3 scripts/input_ir.py --assemble-dir ./chapters/ --out assembled.json
"""
from __future__ import annotations

import argparse
import html as html_lib
import json
import re
import sys
from pathlib import Path
from typing import Any

DATA_NEEDED_RE = re.compile(r"\[DATA NEEDED(?::\s*([^\]]+))?\]", re.I)
FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.S)
MD_LINK_RE = re.compile(r"(!?)\[([^\]]*)\]\(([^)]+)\)")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$", re.M)
HIDDEN_TAG_RE = re.compile(
    r"<(script|style|noscript|template)\b[^>]*>.*?</\1>",
    re.I | re.S,
)
HIDDEN_ATTR_RE = re.compile(
    r"<([a-z0-9]+)\b[^>]*(?:hidden\b|aria-hidden\s*=\s*[\"']true[\"']|display\s*:\s*none|visibility\s*:\s*hidden)[^>]*>.*?</\1>",
    re.I | re.S,
)


def extract_gaps(text: str) -> list[dict[str, str]]:
    gaps = []
    for m in DATA_NEEDED_RE.finditer(text):
        gaps.append({"marker": m.group(0), "detail": (m.group(1) or "unspecified").strip()})
    return gaps


def validate_content_ir(data: dict[str, Any]) -> dict[str, Any]:
    errors: list[str] = []
    if not isinstance(data, dict):
        return {"status": "fail", "errors": ["IR root must be a JSON object"], "gaps": []}
    for req in ("title", "sections"):
        if req not in data or not data[req]:
            errors.append(f"Missing required field: {req}")
    if "sections" in data and not isinstance(data["sections"], list):
        errors.append("'sections' must be a list")
    elif isinstance(data.get("sections"), list):
        for idx, sec in enumerate(data["sections"], 1):
            if not isinstance(sec, dict) or not (sec.get("heading") or sec.get("body") or sec.get("items")):
                errors.append(f"Section {idx} must be an object with heading/body/items")
    gaps = extract_gaps(json.dumps(data, ensure_ascii=False))
    return {"status": "fail" if errors else "pass", "errors": errors, "gaps": gaps}


def visible_text_from_html(html_text: str) -> str:
    """Extract only visibly rendered text (fail-closed: ignores comments, scripts, styles, hidden nodes)."""
    cleaned = re.sub(r"<!--.*?-->", " ", html_text, flags=re.S)
    cleaned = HIDDEN_TAG_RE.sub(" ", cleaned)
    # Iteratively strip simple hidden elements
    for _ in range(3):
        next_cleaned = HIDDEN_ATTR_RE.sub(" ", cleaned)
        if next_cleaned == cleaned:
            break
        cleaned = next_cleaned
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    cleaned = html_lib.unescape(cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def check_visibility_coverage(ir_data: dict[str, Any], html_text: str) -> dict[str, Any]:
    """Verify every atomic fact in IR['facts'] (and KPI values) appears in visible HTML text."""
    vis = visible_text_from_html(html_text)
    vis_norm = vis.lower()
    expected: list[str] = []
    for f in ir_data.get("facts", []):
        if isinstance(f, str) and f.strip():
            expected.append(f.strip())
    for kpi in ir_data.get("kpis", []):
        if isinstance(kpi, dict) and str(kpi.get("value", "")).strip():
            expected.append(str(kpi["value"]).strip())
    if ir_data.get("title"):
        expected.append(str(ir_data["title"]).strip())

    missing = [item for item in expected if item.lower() not in vis_norm]
    gaps = extract_gaps(vis)
    return {
        "schemaVersion": 1,
        "status": "pass" if not missing else "fail",
        "totalFacts": len(expected),
        "coveredFacts": len(expected) - len(missing),
        "missingFacts": missing,
        "visibleGaps": gaps,
    }


def _parse_frontmatter(raw: str) -> tuple[dict[str, str], str]:
    m = FRONTMATTER_RE.match(raw)
    if not m:
        return {}, raw
    meta: dict[str, str] = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            k = k.strip()
            v = v.strip().strip("\"'")
            if k:
                meta[k] = v
    return meta, raw[m.end():]


def _slugify(text: str) -> str:
    slug = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", text.strip().lower()).strip("-")
    return slug or "section"


def assemble_markdown_dir(folder: Path, *, fail_fast: bool = True) -> dict[str, Any]:
    """Assemble all .md files in a directory using UTF-8 byte order + front-matter inheritance."""
    if not folder.is_dir():
        raise FileNotFoundError(f"Markdown directory not found: {folder}")
    md_files = sorted(
        [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ".md"],
        key=lambda p: p.name.encode("utf-8"),
    )
    if not md_files:
        raise ValueError(f"No .md files found in {folder}")

    # Map filename -> chapter anchor id
    file_anchors = {p.name: f"doc-{_slugify(p.stem)}" for p in md_files}
    inherited_meta: dict[str, str] = {}
    chapters: list[dict[str, Any]] = []
    errors: list[str] = []
    toc: list[dict[str, str]] = []

    for idx, md_path in enumerate(md_files):
        raw = md_path.read_text(encoding="utf-8")
        fm, body = _parse_frontmatter(raw)
        if idx == 0:
            inherited_meta.update(fm)
        effective_meta = {**inherited_meta, **fm}
        anchor = file_anchors[md_path.name]

        # Rewrite cross-file relative links & verify local assets (Fail-Fast)
        def _rewrite(match: re.Match[str]) -> str:
            is_img, label, target = match.group(1), match.group(2), match.group(3).strip()
            if re.match(r"^(?:https?:|mailto:|data:|#)", target, re.I):
                return match.group(0)
            target_path_str, _, frag = target.partition("#")
            resolved = (md_path.parent / target_path_str).resolve()
            if is_img:
                if not resolved.is_file():
                    errors.append(f"{md_path.name}: missing local image {target!r}")
                return f"![{label}]({resolved.as_uri()})"
            if target_path_str.lower().endswith(".md"):
                target_name = Path(target_path_str).name
                if target_name in file_anchors:
                    dest_anchor = f"{file_anchors[target_name]}-{_slugify(frag)}" if frag else file_anchors[target_name]
                    return f"[{label}](#{dest_anchor})"
                errors.append(f"{md_path.name}: broken cross-file markdown link {target!r}")
            elif not resolved.exists():
                errors.append(f"{md_path.name}: broken relative link {target!r}")
            return match.group(0)

        rewritten = MD_LINK_RE.sub(_rewrite, body)

        # Collect first heading for TOC (prefer chapter heading over inherited book title)
        h_match = HEADING_RE.search(rewritten)
        chapter_title = fm.get("chapter_title") or (h_match.group(2).strip() if h_match else fm.get("title") or md_path.stem)
        toc.append({"anchor": anchor, "title": chapter_title, "file": md_path.name})
        chapters.append({
            "file": md_path.name,
            "anchor": anchor,
            "title": chapter_title,
            "meta": effective_meta,
            "markdown": rewritten,
        })

    if fail_fast and errors:
        raise ValueError("Fail-Fast assembly errors:\n  - " + "\n  - ".join(errors))

    return {
        "schemaVersion": 1,
        "sourceDir": str(folder),
        "meta": inherited_meta,
        "toc": toc,
        "chapters": chapters,
        "errors": errors,
        "gaps": extract_gaps("\n".join(c["markdown"] for c in chapters)),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="PDF input IR validator, coverage checker & MD directory assembler")
    ap.add_argument("--validate-ir", type=Path, default=None, help="Validate content.json IR")
    ap.add_argument("--check-coverage", nargs=2, metavar=("IR_JSON", "HTML"), default=None,
                    help="Check fail-closed visible HTML fact coverage against content.json")
    ap.add_argument("--assemble-dir", type=Path, default=None, help="Assemble multi-file Markdown directory")
    ap.add_argument("--out", type=Path, default=None, help="Write JSON output")
    args = ap.parse_args(argv)

    result: dict[str, Any]
    exit_code = 0
    try:
        if args.validate_ir:
            data = json.loads(args.validate_ir.read_text(encoding="utf-8"))
            result = validate_content_ir(data)
            exit_code = 0 if result["status"] == "pass" else 1
        elif args.check_coverage:
            ir = json.loads(Path(args.check_coverage[0]).read_text(encoding="utf-8"))
            html_text = Path(args.check_coverage[1]).read_text(encoding="utf-8")
            result = check_visibility_coverage(ir, html_text)
            exit_code = 0 if result["status"] == "pass" else 1
        elif args.assemble_dir:
            result = assemble_markdown_dir(args.assemble_dir, fail_fast=True)
            exit_code = 0
        else:
            ap.print_help()
            return 2
    except Exception as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 1

    out_str = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(out_str + "\n", encoding="utf-8")
    else:
        print(out_str)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
