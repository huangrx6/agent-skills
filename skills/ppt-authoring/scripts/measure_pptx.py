#!/usr/bin/env python3
"""Section 10.1 Quantitative Measurement Layer for .pptx quality assurance.

Reads a generated .pptx with python-pptx and checks every slide for 7 defect classes:
  1. out-of-bounds   : Shape extends outside slide or closer than 0.5 in to edges
                       (full-bleed backgrounds exempt; footer zone allows >= 0.35 in bottom).
  2. overlap         : Two non-background shapes intersect (card container enclosing its own
                       child text/icon shapes is exempt).
  3. tight-spacing   : Adjacent sibling content blocks have gap < 0.3 in.
  4. alignment       : Cards on the same row have mismatched top y or height (> 0.05 in),
                       or cards in the same column have mismatched left x (> 0.05 in).
  5. font-size       : Body < 14pt, caption/footer < 10pt, main title < 36pt.
  6. text-overflow   : Estimated wrapped height using PIL metric-compatible fonts exceeds
                       textbox inner height.
  7. image-distortion: Rendered aspect ratio deviates > 2% from original image aspect ratio.

Exit code: 0 if error count == 0, else 1.

Usage:
    python3 scripts/measure_pptx.py deck.pptx [--json qa/measure.json]
"""
from __future__ import annotations

import argparse
from io import BytesIO
import json
import math
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, ImageFont
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

EMU_PER_INCH = 914400.0
PT_PER_INCH = 72.0

EDGE_MARGIN_IN = 0.5
FOOTER_Y_MIN_IN = 6.65
FOOTER_BOTTOM_MIN_IN = 0.35
MIN_SIBLING_GAP_IN = 0.3
ALIGN_TOL_IN = 0.05
OVERLAP_TOL_IN = 0.02
CONTAIN_TOL_IN = 0.08
IMG_RATIO_TOL = 0.02

MIN_BODY_PT = 14.0
MIN_CAPTION_PT = 10.0
MIN_TITLE_PT = 36.0


@dataclass
class Box:
    idx: int
    name: str
    shape_type: Any
    x: float
    y: float
    w: float
    h: float
    has_text: bool
    text: str
    is_full_bleed: bool
    is_container: bool
    is_footer: bool
    is_title: bool
    is_decorative: bool
    raw_shape: Any

    @property
    def x2(self) -> float:
        return self.x + self.w

    @property
    def y2(self) -> float:
        return self.y + self.h


# ── Font resolution for PIL text-overflow estimation ──────────────────────────

_FONT_CACHE: dict[tuple[str, int], ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}
_FC_MATCH_CACHE: dict[str, str | None] = {}

METRIC_EQUIVALENTS: dict[str, list[str]] = {
    "arial": ["Liberation Sans", "Arial", "Helvetica"],
    "calibri": ["Carlito", "Calibri", "Liberation Sans", "Helvetica"],
    "cambria": ["Caladea", "Cambria", "Liberation Serif", "Times New Roman"],
    "times new roman": ["Liberation Serif", "Times New Roman", "Times"],
    "courier new": ["Liberation Mono", "Courier New", "Courier"],
    "microsoft yahei": ["Microsoft YaHei", "PingFang SC", "Hiragino Sans GB", "Noto Sans CJK SC", "WenQuanYi Micro Hei", "Heiti SC"],
    "微软雅黑": ["Microsoft YaHei", "PingFang SC", "Hiragino Sans GB", "Noto Sans CJK SC", "Heiti SC"],
    "simhei": ["Heiti SC", "PingFang SC", "Noto Sans CJK SC", "WenQuanYi Zen Hei"],
    "黑体": ["Heiti SC", "PingFang SC", "Noto Sans CJK SC"],
    "simsun": ["Songti SC", "Noto Serif CJK SC", "STSong"],
    "宋体": ["Songti SC", "Noto Serif CJK SC", "STSong"],
}

FALLBACK_FONT_PATHS = [
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/arial.ttf",
]


def _fc_match_font(family: str) -> str | None:
    key = family.lower().strip()
    if key in _FC_MATCH_CACHE:
        return _FC_MATCH_CACHE[key]
    fc_match = shutil.which("fc-match")
    if fc_match:
        try:
            res = subprocess.run([fc_match, "-f", "%{file}\n", family], capture_output=True, text=True, timeout=5)
            candidate = res.stdout.strip().splitlines()[0].strip() if res.stdout.strip() else ""
            if candidate and Path(candidate).is_file():
                _FC_MATCH_CACHE[key] = candidate
                return candidate
        except Exception:
            pass
    _FC_MATCH_CACHE[key] = None
    return None


def _resolve_pil_font(family: str | None, pt_size: float, has_cjk: bool) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    px = max(8, int(round(pt_size * 96.0 / 72.0)))
    norm = (family or ("微软雅黑" if has_cjk else "Arial")).strip().lower()
    cache_key = (f"{norm}|cjk={has_cjk}", px)
    if cache_key in _FONT_CACHE:
        return _FONT_CACHE[cache_key]

    candidates = list(METRIC_EQUIVALENTS.get(norm, []))
    if family:
        candidates.insert(0, family)
    if has_cjk:
        candidates.extend(["PingFang SC", "Heiti SC", "Noto Sans CJK SC", "Microsoft YaHei"])
    else:
        candidates.extend(["Liberation Sans", "Carlito", "Arial", "Helvetica"])

    for cand in candidates:
        fp = _fc_match_font(cand)
        if fp:
            try:
                loaded = ImageFont.truetype(fp, px)
                _FONT_CACHE[cache_key] = loaded
                return loaded
            except Exception:
                continue

    for fp in FALLBACK_FONT_PATHS:
        if Path(fp).is_file():
            try:
                loaded = ImageFont.truetype(fp, px)
                _FONT_CACHE[cache_key] = loaded
                return loaded
            except Exception:
                continue

    fallback = ImageFont.load_default()
    _FONT_CACHE[cache_key] = fallback
    return fallback


def _contains_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" or "\u3000" <= ch <= "\u303f" for ch in text)


def _wrap_line_count(text: str, font: Any, max_width_px: float) -> int:
    if not text:
        return 1
    if max_width_px <= 4:
        return max(1, len(text))

    lines = 0
    for hard_line in text.split("\n"):
        if not hard_line:
            lines += 1
            continue
        cur = ""
        # Tokenize CJK char-by-char and Latin word-by-word for realistic wrapping
        tokens: list[str] = []
        buf = ""
        for ch in hard_line:
            if "\u4e00" <= ch <= "\u9fff" or "\u3000" <= ch <= "\u303f" or "\uff00" <= ch <= "\uffef":
                if buf:
                    tokens.append(buf)
                    buf = ""
                tokens.append(ch)
            elif ch == " ":
                buf += ch
                tokens.append(buf)
                buf = ""
            else:
                buf += ch
        if buf:
            tokens.append(buf)

        cur_lines = 1
        for tok in tokens:
            test = cur + tok
            try:
                w = font.getlength(test)
            except Exception:
                w = len(test) * 10
            if w <= max_width_px or not cur:
                cur = test
            else:
                cur_lines += 1
                cur = tok.lstrip(" ")
        lines += cur_lines
    return max(1, lines)


def _shape_font_sizes(shape: Any) -> list[tuple[str, float, str | None]]:
    """Return list of (paragraph_text, effective_pt, font_name) for non-empty paragraphs."""
    out: list[tuple[str, float, str | None]] = []
    if not shape.has_text_frame:
        return out
    tf = shape.text_frame
    for p in tf.paragraphs:
        txt = p.text.strip()
        if not txt:
            continue
        run_sizes = [r.font.size.pt for r in p.runs if r.text.strip() and r.font.size is not None]
        run_names = [r.font.name for r in p.runs if r.text.strip() and r.font.name]
        if run_sizes:
            pt = min(run_sizes)
        elif p.font.size is not None:
            pt = p.font.size.pt
        else:
            pt = 14.0
        fname = run_names[0] if run_names else p.font.name
        out.append((p.text, float(pt), fname))
    return out


def _estimate_text_height_in(shape: Any, box_w_in: float) -> float:
    tf = shape.text_frame
    ml = (tf.margin_left / EMU_PER_INCH) if tf.margin_left is not None else 0.1
    mr = (tf.margin_right / EMU_PER_INCH) if tf.margin_right is not None else 0.1
    mt = (tf.margin_top / EMU_PER_INCH) if tf.margin_top is not None else 0.05
    mb = (tf.margin_bottom / EMU_PER_INCH) if tf.margin_bottom is not None else 0.05

    usable_w_in = max(0.1, box_w_in - ml - mr)
    usable_w_px = usable_w_in * 96.0

    total_pt = 0.0
    for p in tf.paragraphs:
        raw_txt = p.text
        if not raw_txt.strip():
            # Empty spacer line
            pt = p.font.size.pt if p.font.size else 12.0
            total_pt += pt * 0.8
            continue
        run_sizes = [r.font.size.pt for r in p.runs if r.text.strip() and r.font.size is not None]
        run_names = [r.font.name for r in p.runs if r.text.strip() and r.font.name]
        pt = max(run_sizes) if run_sizes else (p.font.size.pt if p.font.size else 14.0)
        fname = run_names[0] if run_names else p.font.name
        pil_font = _resolve_pil_font(fname, pt, _contains_cjk(raw_txt))

        # Account for bullet indent when pPr has buChar/buAutoNum
        indent_px = 18.0 if "<a:buChar" in p._p.xml or "<a:buAutoNum" in p._p.xml else 0.0
        lines = _wrap_line_count(raw_txt, pil_font, max(12.0, usable_w_px - indent_px))

        # Line spacing
        ls = p.line_spacing
        if isinstance(ls, float) and ls > 0:
            line_h_pt = pt * ls
        elif hasattr(ls, "pt"):
            line_h_pt = ls.pt
        else:
            line_h_pt = pt * 1.18

        sb = p.space_before.pt if p.space_before is not None else 0.0
        sa = p.space_after.pt if p.space_after is not None else 0.0
        total_pt += lines * line_h_pt + sb + sa

    return mt + mb + (total_pt / PT_PER_INCH)


def _encloses(outer: Box, inner: Box) -> bool:
    return (
        outer.x - CONTAIN_TOL_IN <= inner.x
        and outer.y - CONTAIN_TOL_IN <= inner.y
        and outer.x2 + CONTAIN_TOL_IN >= inner.x2
        and outer.y2 + CONTAIN_TOL_IN >= inner.y2
    )


def _intersects(a: Box, b: Box) -> bool:
    ix = min(a.x2, b.x2) - max(a.x, b.x)
    iy = min(a.y2, b.y2) - max(a.y, b.y)
    return ix > OVERLAP_TOL_IN and iy > OVERLAP_TOL_IN


def _issue(slide_num: int, shape_name: str, bbox: tuple[float, float, float, float], kind: str, detail: str) -> dict[str, Any]:
    return {
        "slide": slide_num,
        "shape": shape_name,
        "coords_in": [round(v, 3) for v in bbox],
        "type": kind,
        "detail": detail,
    }


def measure_pptx(pptx_path: Path) -> dict[str, Any]:
    prs = Presentation(str(pptx_path))
    slide_w = prs.slide_width / EMU_PER_INCH
    slide_h = prs.slide_height / EMU_PER_INCH

    issues: list[dict[str, Any]] = []

    for s_idx, slide in enumerate(prs.slides, 1):
        boxes: list[Box] = []
        # First pass: build Box objects
        for sh_idx, sh in enumerate(slide.shapes):
            x = sh.left / EMU_PER_INCH
            y = sh.top / EMU_PER_INCH
            w = sh.width / EMU_PER_INCH
            h = sh.height / EMU_PER_INCH
            has_text = bool(sh.has_text_frame and sh.text_frame.text.strip())
            txt = sh.text_frame.text.strip() if has_text else ""
            is_full_bleed = w >= slide_w - 0.15 and h >= slide_h - 0.15
            is_footer = (y >= FOOTER_Y_MIN_IN and h <= 0.65) or ("footer" in sh.name.lower())
            name_l = (sh.name or "").lower()
            is_decorative = (
                "motif-badge" in name_l
                or name_l.endswith("-badge")
                or "motif-icon" in name_l
                or (
                    (not has_text)
                    and (not sh.has_table)
                    and (not sh.has_chart)
                    and (sh.shape_type != MSO_SHAPE_TYPE.PICTURE)
                    and (w <= 0.65 and h <= 0.65)
                )
            )
            is_container = (
                sh.shape_type == MSO_SHAPE_TYPE.AUTO_SHAPE
                and (not has_text)
                and (not is_full_bleed)
                and (w >= 1.2 and h >= 0.8)
            )
            boxes.append(
                Box(
                    idx=sh_idx,
                    name=sh.name or f"shape-{sh_idx}",
                    shape_type=sh.shape_type,
                    x=x,
                    y=y,
                    w=w,
                    h=h,
                    has_text=has_text,
                    text=txt,
                    is_full_bleed=is_full_bleed,
                    is_container=is_container,
                    is_footer=is_footer,
                    is_title=False,
                    is_decorative=is_decorative,
                    raw_shape=sh,
                )
            )

        # Identify main title shape on this slide (explicit name or largest text in top zone y <= 1.5)
        title_candidates = [
            b for b in boxes
            if b.has_text and not b.is_footer and (
                "title" in b.name.lower() and "sub" not in b.name.lower()
                or (b.y <= 1.55 and b.w >= 4.0)
            )
        ]
        if title_candidates:
            # Pick the one with largest font size (or topmost)
            def _title_rank(b: Box) -> tuple[float, float]:
                sizes = [pt for _, pt, _ in _shape_font_sizes(b.raw_shape)]
                return (max(sizes) if sizes else 0.0, -b.y)
            primary_title = max(title_candidates, key=_title_rank)
            primary_title.is_title = True

        # Map each shape to its enclosing card container (if any)
        parent_map: dict[int, int] = {}
        containers = [b for b in boxes if b.is_container]
        for b in boxes:
            if b.is_full_bleed or b.is_container:
                continue
            enclosing = [c for c in containers if _encloses(c, b)]
            if enclosing:
                # Smallest enclosing container
                smallest = min(enclosing, key=lambda c: c.w * c.h)
                parent_map[b.idx] = smallest.idx

        active_boxes = [b for b in boxes if not b.is_full_bleed]

        # ── Check 1: Out of bounds & margin >= 0.5 in ─────────────────────────
        for b in active_boxes:
            if b.x < -0.01 or b.y < -0.01 or b.x2 > slide_w + 0.01 or b.y2 > slide_h + 0.01:
                issues.append(_issue(s_idx, b.name, (b.x, b.y, b.w, b.h), "out-of-bounds",
                                     f"Shape extends outside slide canvas ({slide_w:.2f}x{slide_h:.2f} in)"))
                continue
            min_bottom = FOOTER_BOTTOM_MIN_IN if b.is_footer else EDGE_MARGIN_IN
            if b.x < EDGE_MARGIN_IN - 0.02:
                issues.append(_issue(s_idx, b.name, (b.x, b.y, b.w, b.h), "out-of-bounds",
                                     f"Left margin {b.x:.2f} in < {EDGE_MARGIN_IN} in"))
            if b.y < EDGE_MARGIN_IN - 0.02:
                issues.append(_issue(s_idx, b.name, (b.x, b.y, b.w, b.h), "out-of-bounds",
                                     f"Top margin {b.y:.2f} in < {EDGE_MARGIN_IN} in"))
            if (slide_w - b.x2) < EDGE_MARGIN_IN - 0.02:
                issues.append(_issue(s_idx, b.name, (b.x, b.y, b.w, b.h), "out-of-bounds",
                                     f"Right margin {slide_w - b.x2:.2f} in < {EDGE_MARGIN_IN} in"))
            if (slide_h - b.y2) < min_bottom - 0.02:
                issues.append(_issue(s_idx, b.name, (b.x, b.y, b.w, b.h), "out-of-bounds",
                                     f"Bottom margin {slide_h - b.y2:.2f} in < {min_bottom} in"))

        # ── Check 2: Overlap (exempt container-encloses-child) ────────────────
        for i in range(len(active_boxes)):
            a = active_boxes[i]
            for j in range(i + 1, len(active_boxes)):
                b = active_boxes[j]
                if not _intersects(a, b):
                    continue
                if (a.is_container and _encloses(a, b)) or (b.is_container and _encloses(b, a)):
                    continue
                # Also allow an icon badge circle containing an icon picture inside it
                if (a.is_decorative and _encloses(a, b)) or (b.is_decorative and _encloses(b, a)):
                    continue
                issues.append(_issue(
                    s_idx, f"{a.name} <-> {b.name}", (a.x, a.y, a.w, a.h), "overlap",
                    f"Shapes overlap: {a.name} ({a.x:.2f},{a.y:.2f},{a.w:.2f},{a.h:.2f}) and {b.name} ({b.x:.2f},{b.y:.2f},{b.w:.2f},{b.h:.2f})",
                ))

        # ── Check 3: Sibling content-block spacing >= 0.3 in ──────────────────
        # Check top-level content blocks in body area (excluding children inside cards & decorative dots)
        top_blocks = [
            b for b in active_boxes
            if b.idx not in parent_map and not b.is_footer and not b.is_title and not b.is_decorative
            and b.y >= 1.55
        ]
        for i in range(len(top_blocks)):
            a = top_blocks[i]
            for j in range(i + 1, len(top_blocks)):
                b = top_blocks[j]
                if _intersects(a, b):
                    continue  # Already reported as overlap
                y_overlap = min(a.y2, b.y2) - max(a.y, b.y)
                x_overlap = min(a.x2, b.x2) - max(a.x, b.x)
                if y_overlap > 0.15:
                    h_gap = max(b.x - a.x2, a.x - b.x2)
                    if 0 <= h_gap < MIN_SIBLING_GAP_IN - 0.02:
                        issues.append(_issue(
                            s_idx, f"{a.name} <-> {b.name}", (a.x, a.y, a.w, a.h), "tight-spacing",
                            f"Horizontal gap {h_gap:.2f} in < {MIN_SIBLING_GAP_IN} in between sibling blocks",
                        ))
                if x_overlap > 0.15:
                    v_gap = max(b.y - a.y2, a.y - b.y2)
                    if 0 <= v_gap < MIN_SIBLING_GAP_IN - 0.02:
                        issues.append(_issue(
                            s_idx, f"{a.name} <-> {b.name}", (a.x, a.y, a.w, a.h), "tight-spacing",
                            f"Vertical gap {v_gap:.2f} in < {MIN_SIBLING_GAP_IN} in between sibling blocks",
                        ))

        # ── Check 4: Card row/column alignment ────────────────────────────────
        cards = [b for b in containers if b.y >= 1.5 and "motif" not in b.name.lower()]
        for i in range(len(cards)):
            a = cards[i]
            for j in range(i + 1, len(cards)):
                b = cards[j]
                if _encloses(a, b) or _encloses(b, a):
                    continue
                # Same row if vertical overlap > 50% of min height
                y_ov = min(a.y2, b.y2) - max(a.y, b.y)
                if y_ov > 0.5 * min(a.h, b.h):
                    if abs(a.y - b.y) > ALIGN_TOL_IN:
                        issues.append(_issue(
                            s_idx, f"{a.name} vs {b.name}", (a.x, a.y, a.w, a.h), "alignment",
                            f"Same-row cards misaligned top y: {a.y:.2f} vs {b.y:.2f} in",
                        ))
                    if abs(a.h - b.h) > ALIGN_TOL_IN:
                        issues.append(_issue(
                            s_idx, f"{a.name} vs {b.name}", (a.x, a.y, a.w, a.h), "alignment",
                            f"Same-row cards mismatched height: {a.h:.2f} vs {b.h:.2f} in",
                        ))
                # Same column if horizontal overlap > 50% of min width
                x_ov = min(a.x2, b.x2) - max(a.x, b.x)
                if x_ov > 0.5 * min(a.w, b.w):
                    if abs(a.x - b.x) > ALIGN_TOL_IN:
                        issues.append(_issue(
                            s_idx, f"{a.name} vs {b.name}", (a.x, a.y, a.w, a.h), "alignment",
                            f"Same-column cards misaligned left x: {a.x:.2f} vs {b.x:.2f} in",
                        ))

        # ── Check 5 & 6: Font size floor & PIL text overflow ──────────────────
        for b in active_boxes:
            if not b.has_text:
                continue
            para_info = _shape_font_sizes(b.raw_shape)
            if not para_info:
                continue
            min_pt = min(pt for _, pt, _ in para_info)
            max_pt = max(pt for _, pt, _ in para_info)
            is_caption_role = (
                b.is_footer
                or "caption" in b.name.lower()
                or "badge" in b.name.lower()
                or "tag" in b.name.lower()
                or "eyebrow" in b.name.lower()
                or "label" in b.name.lower()
                or "source" in b.name.lower()
                or "step-num" in b.name.lower()
            )
            if b.is_title:
                if max_pt < MIN_TITLE_PT - 0.1:
                    issues.append(_issue(
                        s_idx, b.name, (b.x, b.y, b.w, b.h), "font-size",
                        f"Main title font size {max_pt:.1f}pt < {MIN_TITLE_PT:.0f}pt",
                    ))
            elif is_caption_role:
                if min_pt < MIN_CAPTION_PT - 0.1:
                    issues.append(_issue(
                        s_idx, b.name, (b.x, b.y, b.w, b.h), "font-size",
                        f"Caption/footer font size {min_pt:.1f}pt < {MIN_CAPTION_PT:.0f}pt",
                    ))
            else:
                if min_pt < MIN_BODY_PT - 0.1:
                    issues.append(_issue(
                        s_idx, b.name, (b.x, b.y, b.w, b.h), "font-size",
                        f"Body font size {min_pt:.1f}pt < {MIN_BODY_PT:.0f}pt",
                    ))

            # Text overflow via PIL metrics
            est_h = _estimate_text_height_in(b.raw_shape, b.w)
            if est_h > b.h * 1.06 + 0.04:
                issues.append(_issue(
                    s_idx, b.name, (b.x, b.y, b.w, b.h), "text-overflow",
                    f"Estimated wrapped text height {est_h:.2f} in exceeds box height {b.h:.2f} in (text={b.text[:36]!r})",
                ))

        # ── Check 7: Image aspect ratio distortion > 2% ───────────────────────
        for b in active_boxes:
            if b.shape_type != MSO_SHAPE_TYPE.PICTURE:
                continue
            try:
                blob = b.raw_shape.image.blob
                with Image.open(BytesIO(blob)) as im:
                    ow, oh = im.size
                if ow <= 0 or oh <= 0 or b.h <= 0:
                    continue
                crop_l = getattr(b.raw_shape, "crop_left", 0.0) or 0.0
                crop_r = getattr(b.raw_shape, "crop_right", 0.0) or 0.0
                crop_t = getattr(b.raw_shape, "crop_top", 0.0) or 0.0
                crop_b = getattr(b.raw_shape, "crop_bottom", 0.0) or 0.0
                eff_w = ow * max(0.01, 1.0 - crop_l - crop_r)
                eff_h = oh * max(0.01, 1.0 - crop_t - crop_b)
                orig_ratio = eff_w / eff_h
                actual_ratio = b.w / b.h
                dev = abs(actual_ratio - orig_ratio) / orig_ratio
                if dev > IMG_RATIO_TOL:
                    issues.append(_issue(
                        s_idx, b.name, (b.x, b.y, b.w, b.h), "image-distortion",
                        f"Aspect ratio mismatch {dev*100:.1f}% > 2% (orig={orig_ratio:.3f}, actual={actual_ratio:.3f})",
                    ))
            except Exception as exc:
                issues.append(_issue(s_idx, b.name, (b.x, b.y, b.w, b.h), "image-read-error", str(exc)))

    return {
        "file": str(pptx_path),
        "slides": len(prs.slides),
        "canvas_in": [round(slide_w, 3), round(slide_h, 3)],
        "error_count": len(issues),
        "status": "pass" if not issues else "fail",
        "issues": issues,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Section 10.1 PPTX quantitative measurement checker")
    ap.add_argument("pptx", type=Path, help="Input .pptx file")
    ap.add_argument("--json", type=Path, default=None, help="Optional JSON report path")
    args = ap.parse_args(argv)

    if not args.pptx.is_file():
        print(f"✗ File not found: {args.pptx}", file=sys.stderr)
        return 2

    report = measure_pptx(args.pptx)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    mark = "✓" if report["status"] == "pass" else "✗"
    print(f"{mark} measure_pptx: {args.pptx.name} ({report['slides']} slides, {report['error_count']} errors)")
    for item in report["issues"]:
        print(
            f"  - Slide {item['slide']} [{item['type']}] {item['shape']} "
            f"@ {item['coords_in']}: {item['detail']}"
        )
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
