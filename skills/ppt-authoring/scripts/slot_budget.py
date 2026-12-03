#!/usr/bin/env python3
"""Pre-write slot capacity budget calculator for 16:9 (1600x900) slides.

Computes CJK/Latin weighted character capacity (`maxChars`, `maxLines`) for standard
12x8 grid regions or arbitrary pixel slots BEFORE writing HTML, eliminating trial-and-error
layout rework. Over-budget (>115%) slots explicitly recommend splitting or trimming copy.

Usage:
    python3 scripts/slot_budget.py --list
    python3 scripts/slot_budget.py --slot two_col_body --text "你的中文和English混合文案..."
    python3 scripts/slot_budget.py --width-px 680 --height-px 360 --font-px 22 --text "..."
    python3 scripts/slot_budget.py --check-json outline.json
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

# Standard 1600x900 slide slots (after 64px outer padding, 1472x772 inner grid)
PRESET_SLOTS: dict[str, dict[str, Any]] = {
    "cover_title": {"width_px": 1120, "height_px": 180, "font_px": 64, "line_height": 1.15, "desc": "封面主标题"},
    "cover_subtitle": {"width_px": 960, "height_px": 96, "font_px": 26, "line_height": 1.45, "desc": "封面副标题"},
    "slide_title": {"width_px": 1320, "height_px": 72, "font_px": 40, "line_height": 1.2, "desc": "内页行动型标题（≤2行）"},
    "two_col_body": {"width_px": 680, "height_px": 460, "font_px": 22, "line_height": 1.5, "desc": "双栏主文案区"},
    "three_col_card": {"width_px": 430, "height_px": 360, "font_px": 20, "line_height": 1.48, "desc": "三栏卡片正文"},
    "four_col_card": {"width_px": 310, "height_px": 320, "font_px": 19, "line_height": 1.45, "desc": "四栏卡片正文"},
    "kpi_label": {"width_px": 300, "height_px": 72, "font_px": 18, "line_height": 1.4, "desc": "KPI 指标说明"},
    "quote_block": {"width_px": 1080, "height_px": 220, "font_px": 34, "line_height": 1.38, "desc": "大字引言页"},
    "sidebar_note": {"width_px": 380, "height_px": 460, "font_px": 20, "line_height": 1.5, "desc": "侧栏要点"},
    "caption": {"width_px": 680, "height_px": 48, "font_px": 16, "line_height": 1.4, "desc": "图注与出处"},
    "table_cell": {"width_px": 260, "height_px": 64, "font_px": 18, "line_height": 1.35, "desc": "表格单元格"},
}

SAFE_UTILIZATION = 0.88  # Leave 12% breathing room for line breaks and punctuation


def weighted_units(text: str) -> float:
    """Measure visual width in CJK em units (CJK=1.0, ASCII/Latin/digit=0.55)."""
    total = 0.0
    for ch in text:
        if ch in "\r\n":
            continue
        code = ord(ch)
        if (
            0x4E00 <= code <= 0x9FFF
            or 0x3400 <= code <= 0x4DBF
            or 0x3000 <= code <= 0x303F
            or 0xFF00 <= code <= 0xFFEF
            or 0xAC00 <= code <= 0xD7AF
        ):
            total += 1.0
        elif ch == " ":
            total += 0.32
        else:
            total += 0.56
    return round(total, 2)


def slot_capacity(width_px: float, height_px: float, font_px: float, line_height: float = 1.48) -> dict[str, Any]:
    if width_px <= 0 or height_px <= 0 or font_px <= 0 or line_height <= 0:
        raise ValueError("Slot dimensions and font metrics must be positive")
    chars_per_line = max(1, int(math.floor((width_px * SAFE_UTILIZATION) / font_px)))
    max_lines = max(1, int(math.floor(height_px / (font_px * line_height))))
    max_cjk_units = chars_per_line * max_lines
    return {
        "widthPx": width_px,
        "heightPx": height_px,
        "fontPx": font_px,
        "lineHeight": line_height,
        "charsPerLine": chars_per_line,
        "maxLines": max_lines,
        "maxCjkUnits": max_cjk_units,
        "maxLatinChars": int(round(max_cjk_units / 0.56)),
    }


def evaluate_text(text: str, width_px: float, height_px: float, font_px: float, line_height: float = 1.48) -> dict[str, Any]:
    cap = slot_capacity(width_px, height_px, font_px, line_height)
    # Paragraph breaks force new lines; sum estimated lines across paragraphs
    paragraphs = [line.strip() for line in text.splitlines() if line.strip()] or [""]
    est_lines = 0
    total_units = 0.0
    for para in paragraphs:
        u = weighted_units(para)
        total_units += u
        est_lines += max(1, int(math.ceil(u / cap["charsPerLine"]))) if u > 0 else 0

    line_ratio = est_lines / cap["maxLines"]
    unit_ratio = total_units / max(1, cap["maxCjkUnits"])
    ratio = round(max(line_ratio, unit_ratio), 3)

    if ratio <= 1.0:
        verdict = "ok"
        action = "容量充足，可直接落版"
    elif ratio <= 1.15:
        verdict = "autofit"
        over_units = max(1, int(math.ceil(total_units - cap["maxCjkUnits"])))
        action = f"轻度超载（{int(ratio * 100)}%），可由 Auto-Fit 微调或精简约 {over_units} 个中文字"
    else:
        verdict = "split"
        over_units = max(1, int(math.ceil(total_units - cap["maxCjkUnits"])))
        action = f"严重超载（{int(ratio * 100)}%），超出约 {over_units} 个中文字 / {est_lines - cap['maxLines']} 行 —— 请先拆页或削减要点，不要硬塞"

    return {
        "verdict": verdict,
        "utilization": ratio,
        "estimatedLines": est_lines,
        "weightedUnits": round(total_units, 1),
        "capacity": cap,
        "action": action,
    }


def check_outline(payload: dict[str, Any]) -> dict[str, Any]:
    """Audit an outline JSON: {slides: [{title, slots: [{slot, text, width_px?, height_px?, font_px?}]}]}."""
    results = []
    worst = "ok"
    rank = {"ok": 0, "autofit": 1, "split": 2}
    for idx, slide in enumerate(payload.get("slides", []), 1):
        slide_findings = []
        if "title" in slide and isinstance(slide["title"], str):
            p = PRESET_SLOTS["slide_title"]
            ev = evaluate_text(slide["title"], p["width_px"], p["height_px"], p["font_px"], p["line_height"])
            ev["slot"] = "slide_title"
            slide_findings.append(ev)
            if rank[ev["verdict"]] > rank[worst]:
                worst = ev["verdict"]
        for item in slide.get("slots", []):
            slot_name = item.get("slot", "two_col_body")
            preset = PRESET_SLOTS.get(slot_name, PRESET_SLOTS["two_col_body"])
            w = float(item.get("width_px", preset["width_px"]))
            h = float(item.get("height_px", preset["height_px"]))
            f = float(item.get("font_px", preset["font_px"]))
            lh = float(item.get("line_height", preset["line_height"]))
            ev = evaluate_text(str(item.get("text", "")), w, h, f, lh)
            ev["slot"] = slot_name
            slide_findings.append(ev)
            if rank[ev["verdict"]] > rank[worst]:
                worst = ev["verdict"]
        results.append({"slide": idx, "title": slide.get("title", f"Slide {idx}"), "checks": slide_findings})
    return {"schemaVersion": 1, "status": worst, "slides": results}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Pre-write 16:9 slot capacity budget calculator")
    ap.add_argument("--list", action="store_true", help="Print preset 16:9 slot budgets")
    ap.add_argument("--slot", choices=sorted(PRESET_SLOTS), default=None, help="Preset slot name")
    ap.add_argument("--width-px", type=float, default=None)
    ap.add_argument("--height-px", type=float, default=None)
    ap.add_argument("--font-px", type=float, default=None)
    ap.add_argument("--line-height", type=float, default=None)
    ap.add_argument("--text", default=None, help="Copy to evaluate against the slot")
    ap.add_argument("--check-json", type=Path, default=None, help="Evaluate an outline JSON file")
    ap.add_argument("--json", type=Path, default=None, help="Write JSON output to file")
    args = ap.parse_args(argv)

    if args.list:
        print(f"{'Slot':16s} {'Box(px)':12s} {'Font':6s} {'Lines':6s} {'MaxCJK':7s} {'Desc'}")
        for name, cfg in PRESET_SLOTS.items():
            cap = slot_capacity(cfg["width_px"], cfg["height_px"], cfg["font_px"], cfg["line_height"])
            box = f"{cfg['width_px']}x{cfg['height_px']}"
            print(f"{name:16s} {box:12s} {cfg['font_px']:>4d}px {cap['maxLines']:>5d} {cap['maxCjkUnits']:>6d}  {cfg['desc']}")
        return 0

    if args.check_json:
        payload = json.loads(args.check_json.read_text(encoding="utf-8"))
        report = check_outline(payload)
        out_str = json.dumps(report, ensure_ascii=False, indent=2)
        if args.json:
            args.json.parent.mkdir(parents=True, exist_ok=True)
            args.json.write_text(out_str + "\n", encoding="utf-8")
        else:
            print(out_str)
        return 1 if report["status"] == "split" else 0

    preset = PRESET_SLOTS.get(args.slot or "two_col_body")
    w = args.width_px or preset["width_px"]
    h = args.height_px or preset["height_px"]
    f = args.font_px or preset["font_px"]
    lh = args.line_height or preset["line_height"]

    result = evaluate_text(args.text, w, h, f, lh) if args.text is not None else {"capacity": slot_capacity(w, h, f, lh)}
    out_str = json.dumps(result, ensure_ascii=False, indent=2)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(out_str + "\n", encoding="utf-8")
    else:
        print(out_str)
    return 1 if result.get("verdict") == "split" else 0


if __name__ == "__main__":
    raise SystemExit(main())
