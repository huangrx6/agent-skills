#!/usr/bin/env python3
"""Track 1 HTML + CSS @page -> WeasyPrint PDF renderer.

Features:
  - Renders HTML, Markdown, multi-file Markdown folder, or `content.json` IR using any
    of the 6 Paged Media templates (one-pager, long-doc, report, resume, letter, changelog).
  - Supports open theme customization (--brand "#HEX", --extra-css).
  - Preserves outlines/bookmarks/links while writing PDF metadata via pypdf's
    `clone_document_from_reader()`.
  - Strict physical verification (non-zero pages, readable xref) before atomic `os.replace()`.
  - Built-in `--batch-data records.csv|json` (Mail Merge) and `--diff old.md new.md`
    (version Diff highlight PDF).

Usage:
    python3 scripts/render_weasy.py input.html -o out.pdf
    python3 scripts/render_weasy.py content.json --template one-pager -o brief.pdf
    python3 scripts/render_weasy.py ./chapters/ --template long-doc -o handbook.pdf
    python3 scripts/render_weasy.py --diff v1.md v2.md -o diff.pdf
"""
from __future__ import annotations

import argparse
import csv
import difflib
import html as html_lib
import importlib.util
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
TEMPLATES_DIR = HERE.parent / "assets" / "templates"
VALID_TEMPLATES = ("one-pager", "long-doc", "report", "resume", "letter", "changelog")


def _load(name: str):
    path = HERE / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"_pdfw_{name}", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


input_ir = _load("input_ir")
font_compat = _load("font_compat")


def _md_to_html(md_text: str) -> str:
    try:
        import markdown
        exts = ["tables", "fenced_code", "toc", "sane_lists"]
        try:
            import pygments  # noqa: F401
            exts.append("codehilite")
        except ImportError:
            pass
        return markdown.markdown(md_text, extensions=exts)
    except ImportError:
        # Minimal fallback Markdown converter when `markdown` package isn't installed
        blocks = []
        for para in re.split(r"\n\s*\n", md_text.strip()):
            line = para.strip()
            if not line:
                continue
            if line.startswith("### "):
                blocks.append(f"<h3>{html_lib.escape(line[4:])}</h3>")
            elif line.startswith("## "):
                blocks.append(f"<h2>{html_lib.escape(line[3:])}</h2>")
            elif line.startswith("# "):
                blocks.append(f"<h1>{html_lib.escape(line[2:])}</h1>")
            elif line.startswith("- "):
                items = "".join(f"<li>{html_lib.escape(x[2:].strip())}</li>" for x in line.splitlines() if x.startswith("- "))
                blocks.append(f"<ul>{items}</ul>")
            else:
                blocks.append(f"<p>{html_lib.escape(line)}</p>")
        return "\n".join(blocks)


def _brand_css(brand: str | None) -> str:
    if not brand:
        return ""
    cleaned = brand.strip()
    if not cleaned.startswith("#"):
        cleaned = "#" + cleaned
    return f":root {{ --pdf-accent: {cleaned}; }}"


def _render_kpis(kpis: list[dict[str, Any]]) -> str:
    if not kpis:
        return ""
    cards = []
    for item in kpis:
        val = html_lib.escape(str(item.get("value", "")))
        label = html_lib.escape(str(item.get("label", "")))
        cards.append(f'<div class="kpi-card"><div class="kpi-val">{val}</div><div class="kpi-label">{label}</div></div>')
    return '<section class="kpi-grid">' + "".join(cards) + "</section>"


def build_html_from_template(
    template: str,
    *,
    title: str,
    subtitle: str = "",
    kicker: str = "",
    meta: str = "",
    body_html: str = "",
    kpi_html: str = "",
    toc_html: str = "",
    extra_css: str = "",
) -> str:
    if template not in VALID_TEMPLATES:
        raise ValueError(f"Unknown template {template!r}; choices: {', '.join(VALID_TEMPLATES)}")
    base_css = (TEMPLATES_DIR / "base-paged.css").read_text(encoding="utf-8")
    tpl = (TEMPLATES_DIR / f"{template}.html").read_text(encoding="utf-8")
    replacements = {
        "{{BASE_CSS}}": base_css,
        "{{EXTRA_CSS}}": extra_css,
        "{{TITLE}}": html_lib.escape(title),
        "{{SUBTITLE}}": html_lib.escape(subtitle),
        "{{KICKER}}": html_lib.escape(kicker),
        "{{META}}": html_lib.escape(meta),
        "{{KPI_HTML}}": kpi_html,
        "{{TOC_HTML}}": toc_html,
        "{{BODY_HTML}}": body_html,
    }
    for key, val in replacements.items():
        tpl = tpl.replace(key, val)
    return tpl


def ir_to_html(ir: dict[str, Any], *, template: str | None = None, brand: str | None = None, extra_css: str = "") -> str:
    tpl = template or ir.get("template") or "report"
    def _render_section(sec: dict[str, Any]) -> str:
        anchor = sec.get("id") or ""
        id_attr = f' id="{html_lib.escape(anchor)}"' if anchor else ""
        parts = []
        if sec.get("heading"):
            parts.append(f"<h2{id_attr}>{html_lib.escape(str(sec['heading']))}</h2>")
        if sec.get("callout"):
            parts.append(f'<div class="callout">{html_lib.escape(str(sec["callout"]))}</div>')
        if sec.get("body"):
            parts.append(_md_to_html(str(sec["body"])))
        if sec.get("svg"):
            parts.append(f'<div class="editorial-fig">{sec["svg"]}</div>')
        if sec.get("items"):
            lis = "".join(f"<li>{html_lib.escape(str(it))}</li>" for it in sec["items"])
            parts.append(f"<ul>{lis}</ul>")
        if sec.get("table"):
            tbl = sec["table"]
            headers = tbl.get("headers", [])
            rows = tbl.get("rows", [])
            th = "".join(f"<th>{html_lib.escape(str(h))}</th>" for h in headers)
            trs = "".join(
                "<tr>" + "".join(f"<td>{html_lib.escape(str(c))}</td>" for c in row) + "</tr>"
                for row in rows
            )
            parts.append(f"<table><thead><tr>{th}</tr></thead><tbody>{trs}</tbody></table>")
        return "\n".join(parts)

    sections = ir.get("sections", [])
    sidebar_sections = [s for s in sections if s.get("placement") == "sidebar"]
    main_sections = [s for s in sections if s.get("placement") != "sidebar"]

    # For one-pager, automatically compose an asymmetric 2-column editorial grid when sidebar
    # is declared or >=3 sections exist (placing action/summary section in the right column).
    if tpl == "one-pager" and (sidebar_sections or len(main_sections) >= 3):
        if not sidebar_sections:
            sidebar_sections = [main_sections[-1]]
            main_sections = main_sections[:-1]
        main_html = "\n".join(_render_section(s) for s in main_sections)
        side_html = "\n".join(_render_section(s) for s in sidebar_sections)
        body_html = (
            '<div class="editorial-grid">'
            f'<div class="col-main">{main_html}</div>'
            f'<aside class="col-side">{side_html}</aside>'
            '</div>'
        )
    else:
        body_html = "\n".join(_render_section(s) for s in sections)

    combined_css = "\n".join(x for x in (_brand_css(brand), extra_css) if x)
    return build_html_from_template(
        tpl,
        title=str(ir.get("title", "Document")),
        subtitle=str(ir.get("subtitle", "")),
        kicker=str(ir.get("kicker", "")),
        meta=str(ir.get("meta", "")),
        kpi_html=_render_kpis(ir.get("kpis", [])),
        body_html=body_html,
        extra_css=combined_css,
    )


def dir_to_html(folder: Path, *, template: str = "long-doc", brand: str | None = None, extra_css: str = "") -> str:
    assembled = input_ir.assemble_markdown_dir(folder, fail_fast=True)
    meta = assembled["meta"]
    toc_items = "".join(
        f'<li><a href="#{html_lib.escape(item["anchor"])}">{idx}. {html_lib.escape(item["title"])}</a></li>'
        for idx, item in enumerate(assembled["toc"], 1)
    )
    toc_html = f'<nav class="toc-box"><h2>目录</h2><ul class="toc-list">{toc_items}</ul></nav>'
    body_parts = []
    for idx, ch in enumerate(assembled["chapters"]):
        cls = "chapter chapter-break" if idx > 0 else "chapter"
        body_parts.append(
            f'<section class="{cls}" id="{html_lib.escape(ch["anchor"])}">'
            f'{_md_to_html(ch["markdown"])}</section>'
        )
    combined_css = "\n".join(x for x in (_brand_css(brand), extra_css) if x)
    return build_html_from_template(
        template,
        title=meta.get("title") or folder.name,
        subtitle=meta.get("subtitle", ""),
        kicker=meta.get("kicker", "DOCUMENTATION"),
        meta=meta.get("meta") or meta.get("author", ""),
        toc_html=toc_html,
        body_html="\n".join(body_parts),
        extra_css=combined_css,
    )


def diff_to_html(old_path: Path, new_path: Path, *, brand: str | None = None) -> str:
    old_lines = old_path.read_text(encoding="utf-8").splitlines()
    new_lines = new_path.read_text(encoding="utf-8").splitlines()
    rows = []
    for line in difflib.unified_diff(old_lines, new_lines, fromfile=old_path.name, tofile=new_path.name, lineterm=""):
        esc = html_lib.escape(line)
        if line.startswith("+") and not line.startswith("+++"):
            rows.append(f'<div class="diff-add">{esc}</div>')
        elif line.startswith("-") and not line.startswith("---"):
            rows.append(f'<div class="diff-del">{esc}</div>')
        elif line.startswith("@@"):
            rows.append(f'<div class="diff-hunk">{esc}</div>')
        else:
            rows.append(f'<div class="diff-ctx">{esc}</div>')
    diff_css = """
    .diff-box { font-family: var(--pdf-font-mono); font-size: 8.5pt; line-height: 1.45; border: 1px solid var(--pdf-border); border-radius: 4pt; overflow: hidden; }
    .diff-box div { padding: 1.5pt 8pt; white-space: pre-wrap; word-break: break-word; }
    .diff-add { background: #E6F7ED; color: #0B5E2E; }
    .diff-del { background: #FDECEB; color: #9E1C1C; text-decoration: line-through; }
    .diff-hunk { background: #EEF4FF; color: #1D4ED8; font-weight: 600; }
    .diff-ctx { color: #334155; }
    """
    body = '<div class="diff-box">' + "\n".join(rows or ['<div class="diff-ctx">(无差异)</div>']) + "</div>"
    return build_html_from_template(
        "changelog",
        title=f"版本差异对比：{old_path.name} → {new_path.name}",
        subtitle="自动高亮新增（绿）与删除（红）内容",
        kicker="VERSION DIFF",
        meta=f"{old_path.name} vs {new_path.name}",
        body_html=body,
        extra_css="\n".join(x for x in (_brand_css(brand), diff_css) if x),
    )


def _rewrite_cid_otf_urls(html_text: str, base_dir: Path) -> str:
    """Detect local .otf @font-face references and run them through font_compat."""
    def _sub(match: re.Match[str]) -> str:
        raw_url = match.group(2).strip()
        if not raw_url.lower().endswith(".otf") or re.match(r"^(?:https?:|data:)", raw_url, re.I):
            return match.group(0)
        p = Path(raw_url.replace("file://", "")) if raw_url.startswith("file://") else (base_dir / raw_url).resolve()
        if p.is_file():
            res = font_compat.ensure_compatible_font(p)
            resolved = Path(res["resolvedPath"]).resolve().as_uri()
            return f"url('{resolved}')"
        return match.group(0)

    return re.sub(r"url\(\s*(['\"]?)([^)'\"]+)\1\s*\)", _sub, html_text, flags=re.I)


def render_html_to_pdf(
    html_text: str,
    out_pdf: Path,
    *,
    base_url: str | None = None,
    metadata: dict[str, str] | None = None,
    engine: str = "auto",
) -> dict[str, Any]:
    base_dir = Path(base_url).resolve() if base_url else Path.cwd()
    safe_html = _rewrite_cid_otf_urls(html_text, base_dir)
    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix="weasy-", suffix=".pdf", dir=str(out_pdf.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)

    used_engine = "weasyprint"
    try:
        if engine == "cdp":
            _render_via_cdp_fallback(safe_html, tmp_path, base_dir)
            used_engine = "cdp-print-fallback"
        else:
            try:
                from weasyprint import HTML
                HTML(string=safe_html, base_url=str(base_dir)).write_pdf(str(tmp_path))
            except (ImportError, OSError) as exc:
                if engine == "weasy":
                    raise RuntimeError(
                        f"WeasyPrint unavailable ({exc}). Install native Pango (e.g. `brew install pango`) "
                        "or pass `--engine auto` / `--engine cdp` to use Chrome CDP print-vector."
                    ) from exc
                _render_via_cdp_fallback(safe_html, tmp_path, base_dir)
                used_engine = "cdp-print-fallback"

        page_count = _verify_and_stamp_metadata(tmp_path, metadata)
        os.replace(tmp_path, out_pdf)
    finally:
        if tmp_path.exists():
            tmp_path.unlink()

    return {"pdf": str(out_pdf), "pages": page_count, "bytes": out_pdf.stat().st_size, "engine": used_engine}


def _render_via_cdp_fallback(html_text: str, out_pdf: Path, base_dir: Path) -> None:
    import asyncio
    cdp = _load("render_cdp_pdf")
    tmp_html = base_dir / f".__pdf_render_{os.getpid()}.html"
    try:
        tmp_html.write_text(html_text, encoding="utf-8")
        asyncio.run(cdp.render_cdp_pdf(tmp_html, out_pdf, mode="print-vector", apply_fixers=True))
    finally:
        if tmp_html.exists():
            tmp_html.unlink()


def _verify_and_stamp_metadata(pdf_path: Path, metadata: dict[str, str] | None) -> int:
    """Strictly inspect xref/page tree and write metadata preserving bookmarks via clone_document_from_reader."""
    if not pdf_path.is_file() or pdf_path.stat().st_size < 100:
        raise RuntimeError(f"Generated PDF is empty or missing: {pdf_path}")
    try:
        from pypdf import PdfReader, PdfWriter
    except ImportError:
        # Basic header check if pypdf isn't installed
        header = pdf_path.read_bytes()[:8]
        if not header.startswith(b"%PDF-"):
            raise RuntimeError("Invalid PDF header")
        return 0

    reader = PdfReader(str(pdf_path))
    pages = len(reader.pages)
    if pages < 1:
        raise RuntimeError("Generated PDF has 0 pages")
    if metadata:
        writer = PdfWriter()
        writer.clone_document_from_reader(reader)
        clean_meta = {f"/{k.lstrip('/')}": str(v) for k, v in metadata.items() if v}
        if clean_meta:
            writer.add_metadata(clean_meta)
        meta_tmp = pdf_path.with_suffix(".meta.pdf")
        with open(meta_tmp, "wb") as fh:
            writer.write(fh)
        os.replace(meta_tmp, pdf_path)
    return pages


def _load_batch_records(path: Path) -> list[dict[str, Any]]:
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else data.get("records", [])
    with open(path, encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def render_batch(template_html_path: Path, records_path: Path, out_dir: Path, *, filename_field: str = "id") -> list[dict[str, Any]]:
    tpl = template_html_path.read_text(encoding="utf-8")
    records = _load_batch_records(records_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    outputs = []
    for idx, rec in enumerate(records, 1):
        rendered = tpl
        for k, v in rec.items():
            rendered = rendered.replace("{{" + str(k) + "}}", html_lib.escape(str(v)))
        slug = re.sub(r"[^\w-]+", "_", str(rec.get(filename_field) or f"item_{idx}")).strip("_") or f"item_{idx}"
        out_pdf = out_dir / f"{slug}.pdf"
        info = render_html_to_pdf(rendered, out_pdf, base_url=str(template_html_path.parent))
        outputs.append(info)
    return outputs


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Track 1 HTML/MD/IR -> WeasyPrint PDF renderer")
    ap.add_argument("source", nargs="?", type=Path, default=None, help="Input .html, .md, .json IR, or Markdown directory")
    ap.add_argument("-o", "--output", type=Path, default=None, help="Output .pdf path (or directory for --batch-data)")
    ap.add_argument("--template", choices=VALID_TEMPLATES, default="report", help="Paged Media template")
    ap.add_argument("--engine", choices=("auto", "weasy", "cdp"), default="auto",
                    help="Rendering engine: auto (WeasyPrint -> Chrome CDP fallback), weasy, or cdp")
    ap.add_argument("--brand", default=None, help="Override --pdf-accent hex color")
    ap.add_argument("--extra-css", type=Path, default=None, help="Optional extra CSS file")
    ap.add_argument("--save-html", type=Path, default=None, help="Also save intermediate rendered HTML")
    ap.add_argument("--title", default=None, help="PDF metadata / document title")
    ap.add_argument("--author", default=None, help="PDF metadata author")
    ap.add_argument("--batch-data", type=Path, default=None, help="CSV/JSON records for Mail Merge batch rendering")
    ap.add_argument("--diff", nargs=2, metavar=("OLD", "NEW"), type=Path, default=None, help="Render version diff highlight PDF")
    args = ap.parse_args(argv)

    extra_css = args.extra_css.read_text(encoding="utf-8") if args.extra_css and args.extra_css.is_file() else ""

    try:
        if args.diff:
            out_pdf = args.output or Path("diff.pdf")
            html_text = diff_to_html(args.diff[0], args.diff[1], brand=args.brand)
            if args.save_html:
                args.save_html.parent.mkdir(parents=True, exist_ok=True)
                args.save_html.write_text(html_text, encoding="utf-8")
            res = render_html_to_pdf(html_text, out_pdf, metadata={"Title": f"Diff {args.diff[0].name} -> {args.diff[1].name}"}, engine=args.engine)
            print(f"✓ render_weasy diff ({res['engine']}): {res['pdf']} ({res['pages']} pages, {res['bytes']} bytes)")
            return 0

        if not args.source or not args.source.exists():
            print("✗ Missing valid source input", file=sys.stderr)
            return 2

        if args.batch_data:
            out_dir = args.output or Path("batch-pdfs")
            results = render_batch(args.source, args.batch_data, out_dir)
            print(f"✓ render_weasy batch: {len(results)} PDFs written to {out_dir}")
            return 0

        out_pdf = args.output or args.source.with_suffix(".pdf")
        base_url = str(args.source if args.source.is_dir() else args.source.parent)

        if args.source.is_dir():
            html_text = dir_to_html(args.source, template=args.template, brand=args.brand, extra_css=extra_css)
            doc_title = args.title or args.source.name
        elif args.source.suffix.lower() == ".json":
            ir = json.loads(args.source.read_text(encoding="utf-8"))
            val = input_ir.validate_content_ir(ir)
            if val["status"] != "pass":
                raise ValueError("Invalid content.json IR: " + "; ".join(val["errors"]))
            html_text = ir_to_html(ir, template=args.template, brand=args.brand, extra_css=extra_css)
            doc_title = args.title or ir.get("title", "Document")
        elif args.source.suffix.lower() == ".md":
            raw = args.source.read_text(encoding="utf-8")
            fm, body = input_ir._parse_frontmatter(raw)
            doc_title = args.title or fm.get("title") or args.source.stem
            html_text = build_html_from_template(
                args.template,
                title=doc_title,
                subtitle=fm.get("subtitle", ""),
                kicker=fm.get("kicker", ""),
                meta=fm.get("meta") or fm.get("author", ""),
                body_html=_md_to_html(body),
                extra_css="\n".join(x for x in (_brand_css(args.brand), extra_css) if x),
            )
        else:
            html_text = args.source.read_text(encoding="utf-8")
            doc_title = args.title or args.source.stem

        if args.save_html:
            args.save_html.parent.mkdir(parents=True, exist_ok=True)
            args.save_html.write_text(html_text, encoding="utf-8")

        meta = {"Title": doc_title, "Creator": "pdf-authoring (WeasyPrint)"}
        if args.author:
            meta["Author"] = args.author
        res = render_html_to_pdf(html_text, out_pdf, base_url=base_url, metadata=meta, engine=args.engine)
        print(f"✓ render_weasy ({res['engine']}): {res['pdf']} ({res['pages']} pages, {res['bytes']} bytes)")
        return 0
    except Exception as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
