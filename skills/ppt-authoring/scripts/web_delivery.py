#!/usr/bin/env python3
"""Collect review evidence and release the same checked revision of a free HTML deck."""
from __future__ import annotations

import argparse
import hashlib
import html
import json
from pathlib import Path
import subprocess
import sys
import tempfile

import design_signals
import image_handoff
import web_check


SKILL = Path(__file__).resolve().parents[1]


def skill_digest(root: Path) -> str:
    files = [root / "SKILL.md"]
    for folder in ("scripts", "assets", "references"):
        files.extend(path for path in (root / folder).rglob("*") if path.is_file()
                     and not any(part.startswith(".") or part == "__pycache__"
                                 for part in path.relative_to(root).parts))
    entries = [(str(path.relative_to(root)), web_check.resource_digest(path)) for path in sorted(files)]
    if any(digest is None for _, digest in entries):
        raise ValueError(f"Skill missing or unreadable: {root}")
    return hashlib.sha256(json.dumps(entries).encode()).hexdigest()


def changed(inputs: dict[str, str]) -> list[str]:
    return [path for path, digest in inputs.items()
            if not digest or web_check.resource_digest(Path(path)) != digest]


def review_index(path: Path, report: dict) -> None:
    esc = html.escape
    cards = []
    for index, page in enumerate(report["layout"]["pages"]):
        title = esc(page.get("title", ""))
        filename = f"page-{index + 1:02d}.png"
        geometry = [f"{issue['code']} · {issue['message']}" for issue in page["issues"]
                    if issue["severity"] == "error" or issue.get("requiresReview")]
        design_pages = report["design"]["pages"]
        signals = design_pages[index]["signals"] if index < len(design_pages) else []
        design = [f"{issue['message']} {issue.get('lever', '')}" for issue in signals
                  if issue["severity"] == "review"]
        items = "".join(f"<li>{esc(item)}</li>" for item in geometry + design[:3])
        cards.append(f'<article><h2>{index + 1:02d} {title}</h2><a href="{filename}">'
                     f'<img src="{filename}" alt="{title}"></a><ul>{items}</ul></article>')
    status = esc(report["status"])
    blockers = "".join(f"<li>{esc(problem)}</li>" for problem in report["blockers"])
    path.write_text(
        '<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" '
        'content="width=device-width,initial-scale=1"><title>放映复核</title><style>'
        'body{font:16px system-ui;margin:2rem;background:#f4f4f1;color:#181818}'
        'main{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,30rem),1fr));gap:1.5rem}'
        'article{background:white;padding:1rem}img{display:block;width:100%;height:auto}h2{font-size:1rem}'
        'li{margin:.5rem 0}</style>'
        f'<h1>放映复核 · {status}</h1><ul>{blockers}</ul><p><a href="review.json">完整检查报告</a></p>'
        f'<main>{"".join(cards)}</main></html>', encoding="utf-8")


def review(args: argparse.Namespace) -> int:
    deck = args.deck.resolve()
    skill = skill_digest(SKILL)
    inputs = {}
    blockers = []
    theme = args.theme_json.absolute() if args.theme_json else None
    if theme:
        inputs[str(theme)] = web_check.resource_digest(theme)
    plan_path = args.image_plan or deck.with_name("image-plan.json")
    if args.image_plan or plan_path.exists():
        plan = image_handoff.load_plan(plan_path)
        brief = image_handoff.safe_path(plan["root"], args.image_brief)
        for file in (plan_path.absolute(), brief):
            inputs[str(file)] = web_check.resource_digest(file)
        handoff = image_handoff.check_handoff(plan, deck, args.image_brief)
        if not handoff["ready"] or not handoff["files_ready"]:
            blockers += handoff["errors"]
        if not handoff["files_ready"]:
            blockers.append("Required images still need review: " + ", ".join(handoff["pending_images"]))
    args.out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.out_dir, prefix=".review-") as folder:
        staging = Path(folder) / "evidence"
        staging.mkdir()
        layout = web_check.inspect(deck, chrome=args.chrome, screenshot_dir=staging)
        inputs.update(layout.get("localResources", {}))
        inputs[str(deck)] = layout["htmlSha256"]
        status = layout["summary"]
        if status["errors"] or status["review"]:
            blockers.append(f"Geometry: {status['errors']} errors, {status['review']} unresolved findings")
        if args.expect_pages is not None and args.expect_pages != status["pages"]:
            blockers.append(f"Expected {args.expect_pages} pages; inspected {status['pages']}")
        design = {"pages": [], "summary": {"review": 0}}
        if status["pages"]:
            design = design_signals.inspect(deck, chrome=args.chrome)
            if design["summary"]["errors"] or len(design["pages"]) != status["pages"]:
                blockers.append("Design inspection did not finish for the checked pages")
        for file in changed(inputs):
            blockers.append(f"Input unavailable or changed during review: {file}")
        if skill_digest(SKILL) != skill:
            blockers.append("Skill files changed during review")
        evidence = {file.name: web_check.resource_digest(file) for file in sorted(staging.glob("page-*.png"))}
        if not evidence or len(evidence) != status["pages"]:
            blockers.append("Missing completed-frame screenshots")
        report = {
            "schema": 1, "deck": str(deck), "skill": {"root": str(SKILL), "sha256": skill},
            "status": "needs_fixes" if blockers else "ready_for_visual_review", "pilot": args.pilot,
            "blockers": blockers, "theme": str(theme) if theme else None,
            "inputs": inputs, "screenshots": evidence, "layout": layout, "design": design,
        }
        review_index(staging / "index.html", report)
        data = json.dumps(report, ensure_ascii=False, indent=2).encode()
        (staging / "review.json").write_bytes(data)
        stamp = hashlib.sha256(data).hexdigest()
        destination = args.out_dir / ("review-" + stamp[:16])
        staging.rename(destination)
    print(f"{report['status']} · {status['pages']} pages · {design['summary']['review']} design signals")
    print(f"Open {destination / 'index.html'}")
    for problem in blockers:
        print(f"  {problem}")
    print(f"Review ID: {stamp[:16]}")
    return web_check.exit_code(layout) or (2 if blockers else 0)


def release(args: argparse.Namespace) -> int:
    raw = args.report.read_bytes()
    stamp = hashlib.sha256(raw).hexdigest()[:16]
    report = json.loads(raw)
    if report["schema"] != 1 or report["deck"] != str(args.deck.resolve()):
        raise ValueError("Review report belongs to another deck or schema")
    if report["pilot"] or report["status"] != "ready_for_visual_review":
        raise ValueError("Release requires a full-deck review without unresolved blockers")
    if args.reviewed != stamp or not args.review_note.strip():
        raise ValueError("Open the current review index, then provide its ID and a note about the inspected pages")
    if skill_digest(SKILL) != report["skill"]["sha256"]:
        raise ValueError("Skill files differ from the review; rerun review with the loaded skill")
    inputs = report["inputs"] | {
        str(args.report.parent.absolute() / name): digest for name, digest in report["screenshots"].items()
    } | {str(args.report.absolute()): hashlib.sha256(raw).hexdigest()}
    stale = changed(inputs)
    if stale:
        raise ValueError("Reviewed files changed; rerun review: " + ", ".join(stale))
    if args.pptx:
        output = args.pptx
        if output.is_symlink() or output.suffix.lower() != ".pptx" or any(
            output.resolve() == Path(path).resolve() or
            (output.exists() and output.samefile(path)) for path in inputs
        ):
            raise ValueError("PPTX output must be a separate .pptx file")
        from pptx import Presentation

        with tempfile.TemporaryDirectory(dir=output.parent, prefix=".export-") as folder:
            staged = Path(folder) / output.name
            command = [sys.executable, str(SKILL / "scripts/pptx_hybrid.py"),
                       report["deck"], "-o", str(staged)]
            if report["theme"]:
                command.extend(["--theme-json", report["theme"]])
            if args.chrome:
                command.extend(["--chrome", args.chrome])
            subprocess.run(command, check=True)
            slides = Presentation(str(staged)).slides
            if len(slides) != report["layout"]["summary"]["pages"]:
                raise ValueError("Exported slide count differs from the reviewed deck")
            for attr, minimum in (("has_table", args.min_tables), ("has_chart", args.min_charts)):
                actual = sum(bool(getattr(shape, attr)) for slide in slides for shape in slide.shapes)
                if actual < minimum:
                    raise ValueError(f"Editable {attr[4:]} objects: expected at least {minimum}, found {actual}")
            if changed(inputs) or skill_digest(SKILL) != report["skill"]["sha256"]:
                raise ValueError("Reviewed inputs changed during export; the output was not replaced")
            staged.replace(output)
        print(f"PPTX: {output} · OOXML and slide count checked; open in the target presentation app")
    remote = report["layout"].get("remoteHosts", [])
    if remote:
        print("Network dependencies observed (bytes not pinned): " + ", ".join(remote))
    print(f"Review {stamp} · {args.review_note.strip()}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    version = commands.add_parser("version", help="Print or compare the loaded skill fingerprint")
    version.add_argument("--against", type=Path)
    evidence = commands.add_parser("review", help="Render screenshots and collect geometry and design findings")
    evidence.add_argument("deck", type=Path)
    evidence.add_argument("--out-dir", type=Path, required=True)
    evidence.add_argument("--expect-pages", type=int)
    evidence.add_argument("--pilot", action="store_true", help="Evidence for sample pages, never for full release")
    evidence.add_argument("--theme-json", type=Path)
    evidence.add_argument("--image-plan", type=Path)
    evidence.add_argument("--image-brief", default="image-brief.md")
    evidence.add_argument("--chrome")
    final = commands.add_parser("release", help="Verify reviewed inputs and optionally export editable PPTX")
    final.add_argument("deck", type=Path)
    final.add_argument("--report", type=Path, required=True)
    final.add_argument("--reviewed", required=True, help="ID printed by the review command")
    final.add_argument("--review-note", required=True)
    final.add_argument("--pptx", type=Path)
    final.add_argument("--min-tables", type=int, default=0)
    final.add_argument("--min-charts", type=int, default=0)
    final.add_argument("--chrome")
    args = parser.parse_args()
    try:
        if args.command == "version":
            digest = skill_digest(SKILL)
            print(f"{digest}  {SKILL}")
            if args.against:
                other = skill_digest(args.against)
                print(f"{other}  {args.against}")
                return 0 if digest == other else 2
            return 0
        if args.command == "review":
            return review(args)
        if min(args.min_tables, args.min_charts) < 0 or ((args.min_tables or args.min_charts) and not args.pptx):
            parser.error("Editable object minimums require --pptx and must be non-negative")
        return release(args)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, ImportError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
