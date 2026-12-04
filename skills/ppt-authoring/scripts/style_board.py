#!/usr/bin/env python3
"""Generate a single-page multi-option visual moodboard (style-board.html + style-board.png).

Each direction renders with its OWN genuinely distinct spatial composition & visual grammar
(swiss-grid, cinema-hero, editorial-asymmetric, blueprint-frame, bento-modular) — NEVER
the same wireframe with swapped background colors.

Usage:
    python3 scripts/style_board.py --title "AI Agent 研发提效复盘" \
        --subtitle "2026 Q3 工程体系架构升级" \
        --points "交付周期缩短 42%|自动验收拦截率 96%|跨端产物一键导出" \
        --out style-board.html --png style-board.png
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import html as html_lib
import importlib.util
import json
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent


def _load(name: str):
    path = HERE / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"_sb_{name}", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


taste_deal = _load("taste_deal")
browser = _load("browser")


def _connect():
    for name in ("websockets.asyncio.client", "websockets"):
        try:
            return __import__(name, fromlist=["connect"]).connect
        except ImportError:
            continue
    raise RuntimeError("websockets is required to render style-board.png")


def _render_mini_slide(d: dict[str, Any], title: str, subtitle: str, points: list[str], kpi: tuple[str, str], idx: int) -> str:
    """Render a genuinely distinct mini-slide composition tailored to the direction's layout_grammar."""
    t = d["tokens"]
    lg = d["axes"]["layout_grammar"]
    pol = d["polarity"]
    et = html_lib.escape(title)
    es = html_lib.escape(subtitle)
    kv, kl = (html_lib.escape(part) for part in kpi)
    no_kpi = "" if kv else " hidden"
    pts = [html_lib.escape(p) for p in points[:3]]

    # 1. SWISS GRID — Zero rounded cards, bold hairline rules, oversized typographic numeral
    if lg == "swiss-grid":
        rows = "".join(
            f'<div class="sw-row" style="border-top:1px solid {t["--border"]};">'
            f'<span class="sw-num" style="color:{t["--accent"]};font-family:{t["--font-mono"]};">0{i}</span>'
            f'<span class="sw-txt" style="color:{t["--text"]};">{p}</span></div>'
            for i, p in enumerate(pts, 1)
        )
        return f"""
        <div class="mini-slide ms-swiss" style="background:{t['--bg']};color:{t['--text']};font-family:{t['--font-body']};">
          <div class="sw-bar" style="background:{t['--accent']};"></div>
          <div class="sw-head" style="border-bottom:1.5px solid {t['--text']};">
            <span style="font-family:{t['--font-mono']};letter-spacing:0.12em;">SWISS EDITION · 01</span>
          </div>
          <div class="sw-body">
            <div class="sw-left" style="border-right:1px solid {t['--border']};">
              <div class="sw-kpi" style="color:{t['--accent']};font-family:'DIN Condensed','Avenir Next Condensed',{t['--font-display']};"{no_kpi}>{kv}</div>
              <div class="sw-kl" style="color:{t['--text-muted']};"{no_kpi}>{kl}</div>
              <div class="sw-sub" style="color:{t['--text-muted']};border-top:1px solid {t['--border']};">{es}</div>
            </div>
            <div class="sw-right">
              <h2 class="sw-title" style="font-family:{t['--font-display']};font-weight:{t['--display-weight']};letter-spacing:{t['--display-tracking']};">{et}</h2>
              <div class="sw-list">{rows}</div>
            </div>
          </div>
        </div>"""

    # 2. CINEMA HERO — Dramatic dark/light spotlight stage, atmospheric geometry, zero boxes
    if lg == "cinema-hero":
        glow_bg = (
            f"radial-gradient(ellipse 68% 62% at 78% 36%, {t['--accent-soft']} 0%, transparent 66%), "
            f"radial-gradient(circle at 18% 85%, rgba(255,255,255,0.04) 0%, transparent 45%), {t['--bg']}"
            if pol == "dark"
            else f"radial-gradient(ellipse 65% 58% at 80% 34%, {t['--accent-soft']} 0%, transparent 65%), {t['--bg']}"
        )
        ring_stroke = t["--accent"]
        ring_soft = "rgba(255,255,255,0.10)" if pol == "dark" else "rgba(15,23,42,0.09)"
        metrics_strip = "".join(
            f'<div class="cin-m" style="border-left:1px solid {t["--border"]};"><span>0{i}</span><strong>{p}</strong></div>'
            for i, p in enumerate(pts[:2], 1)
        )
        return f"""
        <div class="mini-slide ms-cinema" style="background:{glow_bg};color:{t['--text']};font-family:{t['--font-body']};">
          <svg class="cin-art" viewBox="0 0 320 260" aria-hidden="true">
            <defs>
              <linearGradient id="cg{idx}" x1="0%" y1="0%" x2="100%" y2="100%">
                <stop offset="0%" stop-color="{ring_stroke}" stop-opacity="0.85"/>
                <stop offset="100%" stop-color="{ring_stroke}" stop-opacity="0.06"/>
              </linearGradient>
            </defs>
            <circle cx="215" cy="122" r="108" fill="none" stroke="{ring_soft}" stroke-width="1"/>
            <circle cx="215" cy="122" r="76" fill="none" stroke="url(#cg{idx})" stroke-width="2.2"/>
            <circle cx="215" cy="122" r="44" fill="{t['--accent-soft']}" stroke="{ring_stroke}" stroke-width="1.2"/>
            <path d="M 105 190 Q 178 135 288 62" fill="none" stroke="{ring_stroke}" stroke-width="2" stroke-linecap="round"/>
            <circle cx="288" cy="62" r="4.5" fill="{ring_stroke}"/>
          </svg>
          <div class="cin-top">
            <span class="cin-dot" style="background:{t['--accent']};"></span>
            <span style="color:{t['--text-muted']};letter-spacing:0.14em;font-size:9px;">KEYNOTE STAGE</span>
          </div>
          <div class="cin-center">
            <div class="cin-kpi" style="color:{t['--accent']};font-family:'DIN Condensed','Avenir Next',{t['--font-display']};"{no_kpi}>{kv} <small style="color:{t['--text-muted']};">{kl}</small></div>
            <h2 class="cin-title" style="font-family:{t['--font-display']};font-weight:800;letter-spacing:-0.03em;">{et}</h2>
            <p class="cin-sub" style="color:{t['--text-muted']};">{es}</p>
          </div>
          <div class="cin-foot" style="border-top:1px solid {t['--border']};">
            {metrics_strip}
          </div>
        </div>"""

    # 3. EDITORIAL ASYMMETRIC — Full-bleed contrasting side spine (34% ink/accent band + 66% editorial column)
    if lg == "editorial-asymmetric":
        spine_bg = t["--accent"] if pol == "light" else t["--surface-alt"]
        spine_fg = "#FAF8F4" if pol == "light" else t["--text"]
        spine_muted = "rgba(250,248,244,0.78)" if pol == "light" else t["--text-muted"]
        ed_items = "".join(
            f'<div class="ed-item"><span class="ed-dash" style="background:{t["--accent"]};"></span><span>{p}</span></div>'
            for p in pts
        )
        return f"""
        <div class="mini-slide ms-editorial" style="background:{t['--bg']};color:{t['--text']};font-family:{t['--font-body']};">
          <aside class="ed-spine" style="background:{spine_bg};color:{spine_fg};">
            <div class="ed-issue" style="color:{spine_muted};">FOLIO · 01</div>
            <div{no_kpi}>
              <div class="ed-kpi" style="font-family:'Didot','Bodoni 72','Songti SC',serif;">{kv}</div>
              <div class="ed-kl" style="color:{spine_muted};">{kl}</div>
            </div>
            <svg viewBox="0 0 120 34" class="ed-wave" aria-hidden="true">
              <path d="M 0 28 C 28 28, 36 8, 62 14 C 86 20, 96 4, 120 6" fill="none" stroke="{spine_fg}" stroke-opacity="0.7" stroke-width="1.8"/>
            </svg>
          </aside>
          <section class="ed-main">
            <div class="ed-rule" style="border-top:2px solid {t['--text']};border-bottom:0.75px solid {t['--text']};"></div>
            <h2 class="ed-title" style="font-family:'Songti SC','Noto Serif SC',Georgia,serif;">{et}</h2>
            <p class="ed-sub" style="color:{t['--text-muted']};">{es}</p>
            <div class="ed-points" style="border-top:1px solid {t['--border']};">{ed_items}</div>
          </section>
        </div>"""

    # 4. BLUEPRINT FRAME — Technical engineering grid, schematic, hairline spec ledger
    if lg == "blueprint-frame":
        dot = "rgba(255,255,255,0.11)" if pol == "dark" else "rgba(15,23,42,0.11)"
        spec_rows = "".join(
            f'<div class="bp-spec" style="border-bottom:1px dashed {t["--border"]};">'
            f'<span style="color:{t["--accent"]};font-family:{t["--font-mono"]};">S0{i}</span><span>{p}</span></div>'
            for i, p in enumerate(pts, 1)
        )
        return f"""
        <div class="mini-slide ms-blueprint" style="background-color:{t['--bg']};background-image:radial-gradient({dot} 1px, transparent 1px);background-size:16px 16px;color:{t['--text']};font-family:{t['--font-body']};">
          <div class="bp-frame" style="border:1.25px solid {t['--border']};">
            <div class="bp-top" style="border-bottom:1px solid {t['--border']};">
              <span style="color:{t['--accent']};font-family:{t['--font-mono']};">SPEC // 16:9</span>
              <span style="color:{t['--text-muted']};font-family:{t['--font-mono']};">REV 3.0</span>
            </div>
            <div class="bp-grid">
              <div class="bp-left">
                <h2 class="bp-title" style="font-family:{t['--font-display']};">{et}</h2>
                <p class="bp-sub" style="color:{t['--text-muted']};">{es}</p>
                <div class="bp-specs">{spec_rows}</div>
              </div>
              <div class="bp-chart-box" style="border-left:1px solid {t['--border']};">
                <div class="bp-kpi" style="color:{t['--accent']};font-family:'DIN Condensed',{t['--font-mono']};"{no_kpi}>{kv}</div>
                <div class="bp-kl" style="color:{t['--text-muted']};"{no_kpi}>{kl}</div>
                <svg viewBox="0 0 180 88" class="bp-svg" aria-hidden="true">
                  <defs>
                    <linearGradient id="bg{idx}" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stop-color="{t['--accent']}" stop-opacity="0.32"/>
                      <stop offset="100%" stop-color="{t['--accent']}" stop-opacity="0.02"/>
                    </linearGradient>
                  </defs>
                  <path d="M 50 44 H 72 M 108 44 H 130" fill="none" stroke="{t['--accent']}" stroke-width="2"/>
                  <rect x="14" y="26" width="36" height="36" fill="url(#bg{idx})" stroke="{t['--accent']}"/>
                  <rect x="72" y="26" width="36" height="36" fill="url(#bg{idx})" stroke="{t['--accent']}"/>
                  <rect x="130" y="26" width="36" height="36" fill="url(#bg{idx})" stroke="{t['--accent']}"/>
                </svg>
              </div>
            </div>
          </div>
        </div>"""

    # 4b. ENTERPRISE MASTER — Luminous official corporate cover + dual logo lockup + wave horizon
    if lg == "enterprise-master":
        return f"""
        <div class="mini-slide ms-ent" style="background:linear-gradient(125deg, #C7E6FF 0%, #EEF5FF 42%, #F4F1FF 72%, #D4CBFF 100%);color:#182238;font-family:{t['--font-body']};">
          <svg class="ent-wave" viewBox="0 0 480 270" preserveAspectRatio="none" aria-hidden="true">
            <circle cx="240" cy="145" r="128" fill="none" stroke="rgba(255,255,255,0.55)" stroke-width="1"/>
            <circle cx="240" cy="145" r="88" fill="none" stroke="rgba(255,255,255,0.65)" stroke-width="1"/>
            <path d="M 0 212 Q 95 164 195 204 T 395 196 T 480 184 L 480 270 L 0 270 Z" fill="rgba(59, 116, 255, 0.16)"/>
            <path d="M 0 228 Q 140 190 270 222 T 480 214 L 480 270 L 0 270 Z" fill="rgba(255, 255, 255, 0.72)"/>
          </svg>
          <div class="ent-top">
            <span class="ent-logo-pill" style="color:{t['--accent']};">◆ BRAND LOGO &nbsp;|&nbsp; PRODUCT</span>
            <span style="font-size:9px;color:#59657D;">ENTERPRISE VI</span>
          </div>
          <div class="ent-mid">
            <h2 class="ent-title" style="color:{t['--accent']};font-family:{t['--font-display']};">{et}</h2>
            <p class="ent-sub">{es}</p>
          </div>
          <div class="ent-bottom">
            <span style="font-size:9px;color:#59657D;">品牌母版示意</span>
            <span class="ent-ai" style="color:{t['--accent']};">AI</span>
          </div>
        </div>"""

    # 5. BENTO MODULAR — Asymmetric hero visual block + stacked high-contrast detail strip (no generic 3-equal cards!)
    inner_hi = "inset 0 1px 0 rgba(255,255,255,0.10)" if pol == "dark" else "0 1px 2px rgba(15,23,42,0.05)"
    notes = "".join(f'<div class="bn-p">· {p}</div>' for p in pts[:2])
    return f"""
    <div class="mini-slide ms-bento" style="background:{t['--bg']};color:{t['--text']};font-family:{t['--font-body']};">
      <div class="bn-hero" style="background:{t['--surface']};border:1px solid {t['--border']};box-shadow:{inner_hi};">
        <div class="bn-accent-dot" style="background:{t['--accent']};"></div>
        <h2 class="bn-title" style="font-family:{t['--font-display']};font-weight:700;">{et}</h2>
        <p class="bn-sub" style="color:{t['--text-muted']};">{es}</p>
      </div>
      <div class="bn-side">
        <div class="bn-kpi-tile" style="background:{t['--accent']};color:{t['--bg']};"{no_kpi}>
          <div class="bn-kv" style="font-family:'DIN Condensed','Avenir Next',sans-serif;">{kv}</div>
          <div class="bn-kl">{kl}</div>
        </div>
        <div class="bn-note-tile" style="background:{t['--surface-alt']};border:1px solid {t['--border']};">
          {notes}
        </div>
      </div>
    </div>"""


def _render_card(index: int, direction: dict[str, Any], title: str, subtitle: str, points: list[str], kpi: tuple[str, str]) -> str:
    label = chr(ord("A") + index)
    t = direction["tokens"]
    labels = direction["axisLabels"]
    slide_html = _render_mini_slide(direction, title, subtitle, points, kpi, index)

    return f"""
    <article class="option-col">
      <header class="option-head">
        <div class="option-badge"><span class="opt-letter">{label}</span> {html_lib.escape(direction['name'])}</div>
        <div class="option-id">{html_lib.escape(labels['layout_grammar'])} · {'深色' if direction['polarity']=='dark' else '浅色'}</div>
      </header>
      {slide_html}
      <footer class="option-meta">
        <p class="option-pitch">{html_lib.escape(direction['pitch'])}</p>
        <div class="swatches">
          <span class="swatch" style="background:{t['--bg']};"></span>
          <span class="swatch" style="background:{t['--surface-alt']};"></span>
          <span class="swatch" style="background:{t['--accent']};"></span>
          <span class="swatch" style="background:{t['--text']};"></span>
          <span class="swatch-code">{t['--accent']} · AA {direction['contrast']['textOnBg']}:1</span>
        </div>
      </footer>
    </article>"""


def build_board_html(
    directions: list[dict[str, Any]],
    *,
    title: str,
    subtitle: str,
    points: list[str],
    kpi: tuple[str, str],
) -> str:
    cols = len(directions)
    cards = "\n".join(_render_card(i, d, title, subtitle, points, kpi) for i, d in enumerate(directions))
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>视觉方向选样板 — {html_lib.escape(title)}</title>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    width: 1720px;
    background: #E8E6E1;
    color: #161616;
    font-family: "Hiragino Sans GB", "PingFang SC", "Noto Sans SC", sans-serif;
    padding: 34px 40px 40px;
  }}
  .board-head {{
    display: flex; justify-content: space-between; align-items: flex-end;
    margin-bottom: 24px; padding-bottom: 14px; border-bottom: 1.5px solid #161616;
  }}
  .board-head h1 {{ font-size: 24px; font-weight: 800; letter-spacing: -0.025em; }}
  .board-head p {{ font-size: 13.5px; color: #525252; }}
  .board-grid {{
    display: grid; grid-template-columns: repeat({cols}, minmax(0, 1fr));
    gap: 24px; align-items: start;
  }}
  .option-col {{
    background: #FAF9F6; border: 1px solid rgba(22,22,22,0.12);
    border-radius: 6px; padding: 16px;
    box-shadow: 0 10px 28px rgba(0,0,0,0.06);
  }}
  .option-head {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; }}
  .option-badge {{ font-size: 15.5px; font-weight: 700; display: flex; align-items: center; gap: 8px; }}
  .opt-letter {{
    display: inline-flex; align-items: center; justify-content: center;
    width: 24px; height: 24px; background: #161616; color: #FAF9F6;
    font-family: "Avenir Next", sans-serif; font-weight: 800; font-size: 13px; border-radius: 3px;
  }}
  .option-id {{ font-size: 11.5px; color: #666; }}

  /* Shared 16:9 mini-slide frame */
  .mini-slide {{
    position: relative; aspect-ratio: 16 / 9; width: 100%; overflow: hidden;
    border: 1px solid rgba(0,0,0,0.10);
  }}

  /* 1. Swiss Grid */
  .ms-swiss {{ padding: 16px 18px; display: flex; flex-direction: column; }}
  .sw-bar {{ position: absolute; left: 0; top: 0; bottom: 0; width: 6px; }}
  .sw-head {{ display: flex; justify-content: space-between; font-size: 9px; padding-bottom: 6px; margin-bottom: 10px; }}
  .sw-body {{ display: grid; grid-template-columns: 0.88fr 1.32fr; flex: 1; gap: 14px; min-height: 0; }}
  .sw-left {{ padding-right: 12px; display: flex; flex-direction: column; justify-content: space-between; }}
  .sw-kpi {{ font-size: 56px; font-weight: 800; line-height: 0.92; letter-spacing: -0.02em; }}
  .sw-kl {{ font-size: 10px; margin-top: 4px; font-weight: 600; }}
  .sw-sub {{ font-size: 9.5px; line-height: 1.4; padding-top: 8px; }}
  .sw-right {{ display: flex; flex-direction: column; justify-content: space-between; min-width: 0; }}
  .sw-title {{ font-size: 18px; line-height: 1.24; }}
  .sw-list {{ display: flex; flex-direction: column; }}
  .sw-row {{ display: flex; gap: 8px; align-items: baseline; padding: 5.5px 0; font-size: 10.5px; }}
  .sw-num {{ font-size: 10px; font-weight: 700; flex: none; }}
  .sw-txt {{ overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}

  /* 2. Cinema Hero */
  .ms-cinema {{ padding: 18px 22px; display: flex; flex-direction: column; justify-content: space-between; }}
  .cin-art {{ position: absolute; right: 0; top: 0; width: 64%; height: 100%; pointer-events: none; }}
  .cin-top {{ display: flex; align-items: center; gap: 6px; position: relative; z-index: 2; }}
  .cin-dot {{ width: 6px; height: 6px; border-radius: 50%; }}
  .cin-center {{ position: relative; z-index: 2; max-width: 72%; }}
  .cin-kpi {{ font-size: 28px; font-weight: 800; line-height: 1; margin-bottom: 6px; }}
  .cin-kpi small {{ font-size: 10px; font-weight: 400; margin-left: 4px; font-family: inherit; }}
  .cin-title {{ font-size: 22px; line-height: 1.18; margin-bottom: 6px; }}
  .cin-sub {{ font-size: 10.5px; line-height: 1.45; }}
  .cin-foot {{ display: grid; grid-template-columns: 1fr 1fr; padding-top: 8px; position: relative; z-index: 2; }}
  .cin-m {{ padding-left: 10px; display: flex; flex-direction: column; gap: 2px; }}
  .cin-m span {{ font-size: 9px; opacity: 0.55; font-family: ui-monospace, monospace; }}
  .cin-m strong {{ font-size: 10px; font-weight: 500; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}

  /* 3. Editorial Asymmetric */
  .ms-editorial {{ display: grid; grid-template-columns: 0.72fr 1.28fr; }}
  .ed-spine {{ padding: 16px; display: flex; flex-direction: column; justify-content: space-between; }}
  .ed-issue {{ font-size: 9px; letter-spacing: 0.14em; font-weight: 600; }}
  .ed-kpi {{ font-size: 40px; font-weight: 700; line-height: 1.02; }}
  .ed-kl {{ font-size: 10px; margin-top: 4px; line-height: 1.35; }}
  .ed-wave {{ width: 100%; height: 30px; }}
  .ed-main {{ padding: 16px 18px; display: flex; flex-direction: column; justify-content: space-between; min-width: 0; }}
  .ed-rule {{ height: 5px; margin-bottom: 6px; }}
  .ed-title {{ font-size: 19px; font-weight: 700; line-height: 1.26; }}
  .ed-sub {{ font-size: 10px; line-height: 1.45; }}
  .ed-points {{ padding-top: 8px; display: flex; flex-direction: column; gap: 5px; }}
  .ed-item {{ display: flex; align-items: center; gap: 7px; font-size: 10px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
  .ed-dash {{ width: 10px; height: 2px; flex: none; }}

  /* 4. Blueprint Frame */
  .ms-blueprint {{ padding: 12px; display: flex; }}
  .bp-frame {{ flex: 1; display: flex; flex-direction: column; background: rgba(255,255,255,0.02); }}
  .bp-top {{ display: flex; justify-content: space-between; padding: 5px 10px; font-size: 9px; letter-spacing: 0.08em; }}
  .bp-grid {{ flex: 1; display: grid; grid-template-columns: 1.25fr 0.95fr; min-height: 0; }}
  .bp-left {{ padding: 12px; display: flex; flex-direction: column; justify-content: space-between; min-width: 0; }}
  .bp-title {{ font-size: 17px; font-weight: 700; line-height: 1.25; }}
  .bp-sub {{ font-size: 10px; line-height: 1.4; }}
  .bp-specs {{ display: flex; flex-direction: column; gap: 4px; }}
  .bp-spec {{ display: flex; gap: 7px; padding-bottom: 4px; font-size: 9.8px; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }}
  .bp-chart-box {{ padding: 10px 12px; display: flex; flex-direction: column; justify-content: space-between; }}
  .bp-kpi {{ font-size: 38px; font-weight: 800; line-height: 0.95; }}
  .bp-kl {{ font-size: 9.5px; margin-top: 2px; }}
  .bp-svg {{ width: 100%; height: 84px; display: block; }}

  /* 4b. Enterprise Master */
  .ms-ent {{ padding: 14px 18px; display: flex; flex-direction: column; justify-content: space-between; }}
  .ent-wave {{ position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; }}
  .ent-top {{ position: relative; z-index: 2; display: flex; justify-content: space-between; align-items: center; }}
  .ent-logo-pill {{ font-size: 9.5px; font-weight: 800; letter-spacing: 0.08em; }}
  .ent-mid {{ position: relative; z-index: 2; text-align: center; padding: 0 12px; }}
  .ent-title {{ font-size: 21px; font-weight: 800; letter-spacing: 0.02em; margin-bottom: 6px; }}
  .ent-sub {{ font-size: 10.5px; color: #475569; }}
  .ent-bottom {{ position: relative; z-index: 2; display: flex; justify-content: space-between; align-items: flex-end; }}
  .ent-ai {{ font-family: "Avenir Next", sans-serif; font-size: 18px; font-weight: 800; opacity: 0.8; }}

  /* 5. Bento Modular (asymmetric) */
  .ms-bento {{ padding: 14px; display: grid; grid-template-columns: 1.38fr 0.82fr; gap: 10px; }}
  .bn-hero {{ border-radius: 10px; padding: 16px; display: flex; flex-direction: column; justify-content: space-between; }}
  .bn-accent-dot {{ width: 22px; height: 4px; border-radius: 2px; }}
  .bn-title {{ font-size: 18px; line-height: 1.24; }}
  .bn-sub {{ font-size: 10px; line-height: 1.4; }}
  .bn-side {{ display: grid; grid-template-rows: 1.05fr 0.95fr; gap: 10px; }}
  .bn-side:has(.bn-kpi-tile[hidden]) {{ grid-template-rows: 1fr; }}
  .bn-kpi-tile {{ border-radius: 10px; padding: 14px; display: flex; flex-direction: column; justify-content: space-between; }}
  [hidden] {{ display: none !important; }}
  .bn-kv {{ font-size: 40px; font-weight: 800; line-height: 0.95; }}
  .bn-kl {{ font-size: 10px; opacity: 0.9; }}
  .bn-note-tile {{ border-radius: 10px; padding: 10px 12px; display: flex; flex-direction: column; justify-content: center; gap: 6px; }}
  .bn-p {{ font-size: 9.8px; line-height: 1.35; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}

  .option-meta {{ margin-top: 12px; display: flex; flex-direction: column; gap: 8px; }}
  .option-pitch {{ font-size: 12.5px; color: #3A3A3A; line-height: 1.45; min-height: 36px; }}
  .swatches {{ display: flex; align-items: center; gap: 6px; }}
  .swatch {{ width: 15px; height: 15px; border-radius: 3px; border: 1px solid rgba(0,0,0,0.18); }}
  .swatch-code {{ font-size: 11px; color: #666; font-family: ui-monospace, monospace; margin-left: 4px; }}
</style>
</head>
<body>
  <header class="board-head">
    <h1>视觉方向选样板 · 异构版式与色彩对比</h1>
    <p>每套方案对应独立版式语法与字阶结构，选定 A / B / C 或自由混搭后一次生成整套文稿</p>
  </header>
  <main class="board-grid">
    {cards}
  </main>
</body>
</html>
"""


async def _capture_png(html_path: Path, png_path: Path, chrome: str) -> None:
    connect = _connect()
    with tempfile.TemporaryDirectory(prefix="ppt-sb-") as profile:
        proc = subprocess.Popen(
            [
                chrome,
                "--headless=new",
                "--disable-gpu",
                "--hide-scrollbars",
                "--remote-debugging-port=0",
                f"--user-data-dir={profile}",
                "about:blank",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        ws_url = None
        deadline = time.monotonic() + 15.0
        try:
            port_file = Path(profile) / "DevToolsActivePort"
            while time.monotonic() < deadline:
                if port_file.is_file():
                    lines = port_file.read_text(encoding="utf-8").splitlines()
                    if lines:
                        port = int(lines[0].strip())
                        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=2) as resp:
                            targets = json.loads(resp.read().decode("utf-8"))
                        page = next((t for t in targets if t.get("type") == "page"), None)
                        if page and page.get("webSocketDebuggerUrl"):
                            ws_url = page["webSocketDebuggerUrl"]
                            break
                time.sleep(0.1)
            if not ws_url:
                raise RuntimeError("Failed to connect to headless Chrome CDP for style-board")

            async with connect(ws_url, max_size=32 * 1024 * 1024) as ws:
                seq = 0

                async def call(method: str, params: dict | None = None) -> dict:
                    nonlocal seq
                    seq += 1
                    cid = seq
                    await ws.send(json.dumps({"id": cid, "method": method, "params": params or {}}))
                    while True:
                        msg = json.loads(await ws.recv())
                        if msg.get("id") == cid:
                            if "error" in msg:
                                raise RuntimeError(f"CDP {method} failed: {msg['error']}")
                            return msg.get("result", {})

                await call("Page.enable")
                await call("Emulation.setDeviceMetricsOverride", {
                    "width": 1720, "height": 760, "deviceScaleFactor": 2, "mobile": False,
                })
                await call("Page.navigate", {"url": html_path.resolve().as_uri()})
                for _ in range(50):
                    res = await call("Runtime.evaluate", {
                        "expression": "document.readyState === 'complete'", "returnByValue": True
                    })
                    if res.get("result", {}).get("value") is True:
                        break
                    await asyncio.sleep(0.08)
                await call("Runtime.evaluate", {
                    "expression": "document.fonts ? document.fonts.ready.then(() => true) : true",
                    "awaitPromise": True,
                })
                height_res = await call("Runtime.evaluate", {
                    "expression": "Math.ceil(document.body.getBoundingClientRect().height)",
                    "returnByValue": True,
                })
                height = max(520, int(height_res.get("result", {}).get("value") or 640))
                await call("Emulation.setDeviceMetricsOverride", {
                    "width": 1720, "height": height, "deviceScaleFactor": 2, "mobile": False,
                })
                shot = await call("Page.captureScreenshot", {"format": "png"})
                png_path.parent.mkdir(parents=True, exist_ok=True)
                png_path.write_bytes(base64.b64decode(shot["data"]))
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Generate a 1-page multi-option visual moodboard (HTML + PNG)")
    ap.add_argument("--title", help="Deck working title")
    ap.add_argument("--subtitle", default="", help="Deck subtitle")
    ap.add_argument("--points", default="", help="Pipe-separated points from the source (up to 3)")
    ap.add_argument("--kpi", default="", help="Optional KPI from the source as 'value|label'")
    ap.add_argument("--topic", default="", help="Topic keywords for taste_deal")
    ap.add_argument("--pick", type=int, default=3, help="Number of options (2 or 3)")
    ap.add_argument("--brand", default=None, help="Brand hex color override")
    ap.add_argument("--surface", choices=("any", "light", "dark"), default="any")
    ap.add_argument("--register", choices=("any", "enterprise", "editorial", "showcase"), default="any")
    ap.add_argument("--history", type=Path, default=None, help="Optional .ppt-history.json")
    ap.add_argument("--out", type=Path, help="Output style-board.html path")
    ap.add_argument("--png", type=Path, default=None, help="Output style-board.png path (captures via Chrome CDP)")
    ap.add_argument("--json", type=Path, help="Options JSON when generating a board, selected theme JSON with --select")
    ap.add_argument("--select", help="Select the option letter shown on the board")
    ap.add_argument("--from-json", type=Path, help="Options JSON generated with the board")
    ap.add_argument("--chrome", default=None, help="Explicit Chrome executable")
    args = ap.parse_args(argv)

    if args.select is not None:
        if not args.from_json or not args.json:
            ap.error("--select requires --from-json and --json")
        try:
            options = json.loads(args.from_json.read_text(encoding="utf-8"))["directions"]
            if not isinstance(options, list) or not all(
                isinstance(option, dict) and isinstance(option.get("tokens"), dict) for option in options
            ):
                raise ValueError("Expected a list of directions with theme tokens")
            letters = {chr(65 + i): option for i, option in enumerate(options)}
            selected = letters[args.select.strip().upper()]
            payload = json.dumps(selected, ensure_ascii=False, indent=2) + "\n"
            args.json.parent.mkdir(parents=True, exist_ok=True)
            args.json.write_text(payload, encoding="utf-8")
        except (OSError, ValueError, TypeError, KeyError) as exc:
            ap.error(f"Cannot select {args.select!r} from {args.from_json}: {exc}")
        print(f"✓ selected {args.select.upper()}: {args.json}")
        return 0
    if args.from_json or not args.title or not args.out:
        ap.error("Generating a board requires --title and --out. Use --from-json with --select.")

    points = [p.strip() for p in args.points.split("|") if p.strip()]
    value, _, label = args.kpi.partition("|")
    kpi = (value.strip(), label.strip())

    directions = taste_deal.deal_directions(
        topic=args.topic or f"{args.title} {args.subtitle}",
        pick=max(2, min(3, args.pick)),
        brand=args.brand,
        surface=args.surface,
        register=args.register,
        history_path=args.history,
    )

    html = build_board_html(directions, title=args.title, subtitle=args.subtitle, points=points, kpi=kpi)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(html, encoding="utf-8")

    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps({"directions": directions}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if args.png:
        chrome = browser.find_chrome(args.chrome)
        asyncio.run(_capture_png(args.out, args.png, chrome))

    summary = ", ".join(f"{chr(65 + i)}={d['id']}({d['name']})" for i, d in enumerate(directions))
    print(f"✓ style-board ready: {args.out}" + (f" + {args.png}" if args.png else "") + f" [{summary}]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
