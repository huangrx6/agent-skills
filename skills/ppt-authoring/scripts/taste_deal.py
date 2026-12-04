#!/usr/bin/env python3
"""5-axis orthogonal style grammar dealer + OKLCH/HSL brand-color derivation.

Composes visual directions from 5 orthogonal axes (surface × chroma × typography
× layout_grammar × motif), seeded by 24 curated cross-domain seeds, with:
  - Topic-aware ranking + orthogonal diversity (picks distinct surfaces/layouts)
  - 0ms anti-repetition via `.ppt-history.json`
  - Contrast-safe `--brand "#HEX"` override (adjusts lightness for WCAG AA >= 4.5:1)
  - Free 5-axis custom mixing via `--axes surface=...,chroma=...,...`

Examples:
    python3 scripts/taste_deal.py --topic "AI Agent 架构演进" --pick 3
    python3 scripts/taste_deal.py --seed swiss-boardroom --brand "#0052D9"
    python3 scripts/taste_deal.py --axes surface=obsidian-stage,chroma=amber-brass,typography=tech-precision,layout_grammar=bento-modular,motif=corner-brackets
"""
from __future__ import annotations

import argparse
import colorsys
import json
import math
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
LIBRARY = HERE.parent / "assets" / "taste-library"
AXES_PATH = LIBRARY / "axes.json"
SEEDS_PATH = LIBRARY / "seeds.json"

HEX_RE = re.compile(r"^#?([0-9a-fA-F]{6}|[0-9a-fA-F]{3})$")


def load_library() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    axes = json.loads(AXES_PATH.read_text(encoding="utf-8"))["axes"]
    seeds = json.loads(SEEDS_PATH.read_text(encoding="utf-8"))["seeds"]
    return axes, seeds


def hex_to_rgb(value: str) -> tuple[int, int, int]:
    m = HEX_RE.match(value.strip())
    if not m:
        raise ValueError(f"Invalid hex color: {value!r}")
    raw = m.group(1)
    if len(raw) == 3:
        raw = "".join(ch * 2 for ch in raw)
    return int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16)


def rgb_to_hex(r: int, g: int, b: int) -> str:
    return f"#{max(0, min(255, r)):02X}{max(0, min(255, g)):02X}{max(0, min(255, b)):02X}"


def relative_luminance(rgb: tuple[int, int, int]) -> float:
    def ch(c: int) -> float:
        s = c / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4
    r, g, b = rgb
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def contrast_ratio(c1: str, c2: str) -> float:
    l1 = relative_luminance(hex_to_rgb(c1))
    l2 = relative_luminance(hex_to_rgb(c2))
    hi, lo = (l1, l2) if l1 >= l2 else (l2, l1)
    return round((hi + 0.05) / (lo + 0.05), 2)


def _hsl_to_hex(h: float, l: float, s: float) -> str:
    r, g, b = colorsys.hls_to_rgb(h % 1.0, max(0.0, min(1.0, l)), max(0.0, min(1.0, s)))
    return rgb_to_hex(round(r * 255), round(g * 255), round(b * 255))


def derive_brand_accent(brand_hex: str, bg_hex: str, polarity: str, min_contrast: float = 4.5) -> dict[str, Any]:
    """Adjust brand color lightness while keeping hue/character so contrast on bg >= min_contrast."""
    r, g, b = hex_to_rgb(brand_hex)
    h, l, s = colorsys.rgb_to_hls(r / 255.0, g / 255.0, b / 255.0)
    candidate = rgb_to_hex(r, g, b)
    ratio = contrast_ratio(candidate, bg_hex)
    step = -0.03 if polarity == "light" else 0.03
    cur_l = l
    attempts = 0
    while ratio < min_contrast and attempts < 28:
        cur_l = max(0.12, min(0.88, cur_l + step))
        candidate = _hsl_to_hex(h, cur_l, min(0.92, max(0.25, s)))
        ratio = contrast_ratio(candidate, bg_hex)
        attempts += 1
    # Soft tint for subtle pill/card highlights
    soft_alpha = 0.12 if polarity == "light" else 0.20
    cr, cg, cb = hex_to_rgb(candidate)
    # Harmonized secondary shifted +28 deg
    sec_l = 0.36 if polarity == "light" else 0.66
    secondary = _hsl_to_hex(h + 28.0 / 360.0, sec_l, max(0.28, s * 0.72))
    return {
        "accent": candidate,
        "accentRaw": rgb_to_hex(r, g, b),
        "accentSoft": f"rgba({cr}, {cg}, {cb}, {soft_alpha:.2f})",
        "secondary": secondary,
        "contrastOnBg": ratio,
    }


def compose_direction(
    axes_db: dict[str, Any],
    axis_picks: dict[str, str],
    *,
    direction_id: str,
    name: str,
    pitch: str = "",
    brand: str | None = None,
) -> dict[str, Any]:
    resolved: dict[str, dict[str, Any]] = {}
    for axis_name in ("surface", "chroma", "typography", "layout_grammar", "motif"):
        key = axis_picks.get(axis_name)
        table = axes_db[axis_name]["values"]
        if key not in table:
            raise ValueError(f"Unknown {axis_name}={key!r}; choices: {', '.join(table)}")
        resolved[axis_name] = {"key": key, **table[key]}

    surf = resolved["surface"]
    chroma = resolved["chroma"]
    typo = resolved["typography"]
    layout = resolved["layout_grammar"]
    motif = resolved["motif"]
    polarity = surf["polarity"]

    if brand:
        brand_info = derive_brand_accent(brand, surf["bg"], polarity)
        accent = brand_info["accent"]
        accent_soft = brand_info["accentSoft"]
        secondary = brand_info["secondary"]
        accent_contrast = brand_info["contrastOnBg"]
    else:
        accent = chroma["accent"] if polarity == "light" else chroma["accentDark"]
        ar, ag, ab = hex_to_rgb(accent)
        accent_soft = f"rgba({ar}, {ag}, {ab}, {0.12 if polarity == 'light' else 0.20:.2f})"
        secondary = chroma["secondary"]
        accent_contrast = contrast_ratio(accent, surf["bg"])

    tokens = {
        "--bg": surf["bg"],
        "--surface": surf["surface"],
        "--surface-alt": surf["surfaceAlt"],
        "--text": surf["text"],
        "--text-muted": surf["textMuted"],
        "--border": surf["border"],
        "--accent": accent,
        "--accent-soft": accent_soft,
        "--secondary": secondary,
        "--font-display": typo["display"],
        "--font-body": typo["body"],
        "--font-mono": typo["mono"],
        "--display-weight": str(typo["displayWeight"]),
        "--display-tracking": typo["letterSpacing"],
        "--radius": layout["radius"],
        "--rule-weight": layout["ruleWeight"],
    }

    return {
        "id": direction_id,
        "name": name,
        "polarity": polarity,
        "pitch": pitch or f"{surf['name']} × {chroma['name']} × {layout['name']}",
        "axes": {k: v["key"] for k, v in resolved.items()},
        "axisLabels": {k: v["name"] for k, v in resolved.items()},
        "motifCue": motif["cue"],
        "brandApplied": brand,
        "contrast": {
            "textOnBg": contrast_ratio(surf["text"], surf["bg"]),
            "accentOnBg": accent_contrast,
        },
        "tokens": tokens,
    }


def _read_history(path: Path | None) -> list[str]:
    if not path or not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return list(data.get("recentSeeds", []))
    except Exception:
        return []


def _write_history(path: Path, used_ids: list[str]) -> None:
    existing = _read_history(path)
    merged = [sid for sid in existing if sid not in used_ids] + list(used_ids)
    payload = {"schemaVersion": 1, "updatedAt": int(time.time()), "recentSeeds": merged[-12:]}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _score_seed(seed: dict[str, Any], topic: str, recent: list[str], surface_filter: str) -> float:
    score = 0.0
    lowered = topic.lower()
    if lowered:
        for kw in seed.get("domains", []):
            if kw.lower() in lowered:
                score += 5.0
        if seed["name"].lower() in lowered or seed["id"].lower() in lowered:
            score += 6.0
    if recent and seed["id"] in recent:
        # Penalize most recently used seeds more strongly
        recency = len(recent) - recent.index(seed["id"])
        score -= 4.0 + (3.0 / max(1, recency))
    return score


def deal_directions(
    *,
    topic: str = "",
    pick: int = 3,
    brand: str | None = None,
    surface: str = "any",
    register: str = "any",
    seed_id: str | None = None,
    custom_axes: dict[str, str] | None = None,
    history_path: Path | None = None,
    record_history: bool = False,
) -> list[dict[str, Any]]:
    axes_db, seeds = load_library()

    if custom_axes:
        defaults = {
            "surface": "crisp-studio",
            "chroma": "cobalt-signal",
            "typography": "swiss-grotesk",
            "layout_grammar": "bento-modular",
            "motif": "hairline-index",
        }
        defaults.update(custom_axes)
        return [compose_direction(axes_db, defaults, direction_id="custom-5axis", name="自定义五维方案", brand=brand)]

    if seed_id:
        match = next((s for s in seeds if s["id"] == seed_id), None)
        if not match:
            raise ValueError(f"Unknown seed {seed_id!r}; available: {', '.join(s['id'] for s in seeds)}")
        direction = compose_direction(axes_db, match["axes"], direction_id=match["id"], name=match["name"], pitch=match["pitch"], brand=brand)
        if record_history and history_path:
            _write_history(history_path, [match["id"]])
        return [direction]

    recent = _read_history(history_path)
    candidates = []
    for seed in seeds:
        pol = axes_db["surface"]["values"][seed["axes"]["surface"]]["polarity"]
        if surface in ("light", "dark") and pol != surface:
            continue
        seed_reg = seed.get("register") or ("showcase" if pol == "dark" else "editorial")
        if register != "any" and seed_reg != register:
            continue
        candidates.append((_score_seed(seed, topic, recent, surface), seed))

    candidates.sort(key=lambda item: (-item[0], item[1]["id"]))

    chosen: list[dict[str, Any]] = []
    used_surfaces: set[str] = set()
    used_layouts: set[str] = set()
    used_chromas: set[str] = set()
    used_polarities: set[str] = set()

    # Pass 1: maximize visual contrast across options (distinct surface, chroma, layout, and mix light/dark when surface=='any')
    for _, seed in candidates:
        if len(chosen) >= pick:
            break
        s_key = seed["axes"]["surface"]
        l_key = seed["axes"]["layout_grammar"]
        c_key = seed["axes"]["chroma"]
        pol = axes_db["surface"]["values"][s_key]["polarity"]
        if s_key in used_surfaces or l_key in used_layouts or c_key in used_chromas:
            continue
        if surface == "any" and pick >= 2 and len(chosen) == 1 and pol in used_polarities:
            # Prefer showing at least one light and one dark when user hasn't fixed polarity
            continue
        chosen.append(seed)
        used_surfaces.add(s_key)
        used_layouts.add(l_key)
        used_chromas.add(c_key)
        used_polarities.add(pol)

    # Pass 2: fill remaining slots with next highest scored distinct seeds
    chosen_ids = {s["id"] for s in chosen}
    for _, seed in candidates:
        if len(chosen) >= pick:
            break
        if seed["id"] not in chosen_ids:
            chosen.append(seed)
            chosen_ids.add(seed["id"])

    directions = [
        compose_direction(axes_db, s["axes"], direction_id=s["id"], name=s["name"], pitch=s["pitch"], brand=brand)
        for s in chosen
    ]
    if record_history and history_path and chosen:
        _write_history(history_path, [s["id"] for s in chosen])
    return directions


def load_theme_tokens(path: Path) -> dict[str, str]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Theme JSON must be an object")
    if "directions" in data and "tokens" not in data:
        directions = data["directions"]
        if not isinstance(directions, list) or len(directions) != 1:
            raise ValueError("Theme JSON needs one selected direction. Use style_board.py --select with the options JSON.")
        data = directions[0]
        if not isinstance(data, dict):
            raise ValueError("Selected direction must be an object")
    tokens = data.get("tokens", data)
    if not isinstance(tokens, dict) or not tokens or not all(
        re.fullmatch(r"--[a-zA-Z0-9_-]+", key) and isinstance(value, str)
        and not re.search(r"[<>{};\r\n]|/\*|\*/", value)
        for key, value in tokens.items()
    ):
        raise ValueError("Theme JSON needs a nonempty dictionary of CSS custom properties and simple string values")
    return tokens


def _parse_axes(raw: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for pair in raw.split(","):
        pair = pair.strip()
        if not pair:
            continue
        if "=" not in pair:
            raise ValueError(f"Expected key=value in --axes, got {pair!r}")
        k, v = pair.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="5-axis orthogonal style dealer for ppt-authoring v3")
    ap.add_argument("--topic", default="", help="Topic or audience keywords for domain-aware seed ranking")
    ap.add_argument("--pick", type=int, default=3, help="Number of distinct directions to deal (default 3)")
    ap.add_argument("--brand", default=None, help="Brand hex color (e.g. #0052D9) for contrast-safe accent derivation")
    ap.add_argument("--surface", choices=("any", "light", "dark"), default="any", help="Filter surface polarity")
    ap.add_argument("--register", choices=("any", "enterprise", "editorial", "showcase"), default="any",
                    help="Filter tone register: enterprise (corporate VI/logo master), editorial, showcase")
    ap.add_argument("--seed", default=None, help="Select a specific curated seed by id")
    ap.add_argument("--axes", default=None, help="Free 5-axis mix: surface=...,chroma=...,typography=...,layout_grammar=...,motif=...")
    ap.add_argument("--history", type=Path, default=None, help="Optional .ppt-history.json path for 0ms anti-repetition")
    ap.add_argument("--record", action="store_true", help="Record dealt seed ids to --history")
    ap.add_argument("--list", action="store_true", help="List all 24 curated seeds and 5 axes")
    ap.add_argument("--json", type=Path, default=None, help="Write JSON output to path")
    args = ap.parse_args(argv)

    if args.list:
        axes_db, seeds = load_library()
        print("5-Axis Grammar:")
        for k, v in axes_db.items():
            print(f"  - {k} ({v['label']}): {', '.join(v['values'].keys())}")
        print(f"\nCurated Seeds ({len(seeds)}):")
        for s in seeds:
            print(f"  - {s['id']:22s} | {s['name']:10s} | {s['pitch']}")
        return 0

    try:
        custom = _parse_axes(args.axes) if args.axes else None
        directions = deal_directions(
            topic=args.topic,
            pick=max(1, min(6, args.pick)),
            brand=args.brand,
            surface=args.surface,
            register=args.register,
            seed_id=args.seed,
            custom_axes=custom,
            history_path=args.history,
            record_history=args.record,
        )
    except ValueError as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 2

    payload = {"schemaVersion": 1, "topic": args.topic, "directions": directions}
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
