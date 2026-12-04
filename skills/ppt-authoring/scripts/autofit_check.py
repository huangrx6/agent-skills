#!/usr/bin/env python3
"""Single-session Chrome Auto-Fit & Layout/Quality Check for ppt-authoring v3.

Measures every <section class="slide"> on a 1600x900 canvas in Chrome. Checks
overflow, clipping, placeholder labels, and common text/SVG layout issues.
For overflow up to 15%, --autofit tries smaller gaps, then card padding, then
1–2px smaller body text with an 18px floor. --write tests the same CSS from
disk in a fresh browser before replacing the HTML file.

Usage:
    python3 scripts/autofit_check.py deck.html --json checks/autofit.json
    python3 scripts/autofit_check.py deck.html --autofit --write --json checks/autofit.json
"""
from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import os
import re
import stat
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
    spec = importlib.util.spec_from_file_location(f"_af_{name}", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


browser = _load("browser")


def _connect():
    for name in ("websockets.asyncio.client", "websockets"):
        try:
            return __import__(name, fromlist=["connect"]).connect
        except ImportError:
            continue
    raise RuntimeError("websockets is required for autofit_check.py")


MEASURE_JS = r"""
window.__pptAutofitInspect = function(slide) {
  const round = n => Math.round(n * 100) / 100;
  const sr = slide.getBoundingClientRect();
  const issues = [];
  let maxOverflowRatio = 0;
  let maxOverflowPx = 0;

  const visible = el => {
    for (let cur = el; cur; cur = cur.parentElement) {
      const cs = getComputedStyle(cur);
      if (cs.display === 'none' || cs.visibility === 'hidden' || Number(cs.opacity) === 0) return false;
      if (cur === slide) break;
    }
    return true;
  };

  // 1. Check slide scroll overflow & container clipping
  const slideOverY = Math.max(0, slide.scrollHeight - slide.clientHeight - 2);
  const slideOverX = Math.max(0, slide.scrollWidth - slide.clientWidth - 2);
  if (slideOverY > 0 || slideOverX > 0) {
    const ratio = Math.max(slideOverY / Math.max(1, slide.clientHeight), slideOverX / Math.max(1, slide.clientWidth));
    maxOverflowRatio = Math.max(maxOverflowRatio, ratio);
    maxOverflowPx = Math.max(maxOverflowPx, slideOverY, slideOverX);
    issues.push({
      code: 'slide-overflow',
      severity: 'error',
      overX: round(slideOverX),
      overY: round(slideOverY),
      ratio: round(ratio),
      message: `Slide overflows 1600x900 canvas by ${round(slideOverX)}x${round(slideOverY)}px`
    });
  }

  // 2. Check clipped overflow containers
  const containers = Array.from(slide.querySelectorAll('*'));
  for (const el of containers) {
    if (!visible(el) || el instanceof SVGElement) continue;
    const cs = getComputedStyle(el);
    if (/^(hidden|clip|auto|scroll)$/.test(cs.overflowY) && el.clientHeight > 20) {
      const oy = el.scrollHeight - el.clientHeight - 3;
      if (oy > 2) {
        const r = oy / Math.max(1, el.clientHeight);
        maxOverflowRatio = Math.max(maxOverflowRatio, r);
        maxOverflowPx = Math.max(maxOverflowPx, oy);
        issues.push({
          code: 'container-clipped',
          severity: 'error',
          tag: el.tagName.toLowerCase(),
          cls: String(el.className || '').slice(0, 60),
          overY: round(oy),
          ratio: round(r),
          message: `Container <${el.tagName.toLowerCase()}> clipped vertically by ${round(oy)}px`
        });
      }
    }
  }

  // 3. Check text nodes for outside-slide, placeholder copy, min font floor, and collisions
  const walker = document.createTreeWalker(slide, NodeFilter.SHOW_TEXT);
  let node;
  const textBoxes = [];
  const textFamilies = new Set();
  const minFonts = [];
  while ((node = walker.nextNode())) {
    const el = node.parentElement;
    const raw = (node.nodeValue || '').trim();
    if (!raw || !el || el.closest('script,style,defs,title,desc,aside.notes') || !visible(el)) continue;
    const range = document.createRange();
    range.selectNodeContents(node);
    const rects = Array.from(range.getClientRects()).filter(r => r.width > 1 && r.height > 1);
    if (!rects.length) continue;
    const cs = getComputedStyle(el);
    const fontPx = parseFloat(cs.fontSize) || 16;
    const isAux = Boolean(el.closest('footer, .foot, .deck-footer, .top-bar, .badge, .pill, .caption, figcaption, .kicker, .meta, code, pre, svg'));
    if (!isAux) minFonts.push(fontPx);
    const primaryFam = (cs.fontFamily || '').split(',')[0].trim().replace(/^["']|["']$/g, '');
    if (primaryFam && !el.closest('code, pre, .mono, svg')) textFamilies.add(primaryFam);

    if (/待配图|待回填|待生成图|占位图|TODO|LOREM IPSUM/i.test(raw)) {
      issues.push({code: 'placeholder-copy', severity: 'error', text: raw.slice(0, 60), message: 'Visible placeholder copy found'});
    }

    for (const r of rects) {
      const overRight = r.right - sr.right;
      const overBottom = r.bottom - sr.bottom;
      const overLeft = sr.left - r.left;
      const overTop = sr.top - r.top;
      const maxE = Math.max(overRight, overBottom, overLeft, overTop);
      if (maxE > 2) {
        maxOverflowPx = Math.max(maxOverflowPx, maxE);
        maxOverflowRatio = Math.max(maxOverflowRatio, maxE / 900);
        issues.push({
          code: 'text-outside-slide',
          severity: 'error',
          text: raw.slice(0, 50),
          excessPx: round(maxE),
          message: `Text extends outside slide by ${round(maxE)}px`
        });
        break;
      }
    }
    const union = rects.reduce((acc, r) => ({
      left: Math.min(acc.left, r.left), top: Math.min(acc.top, r.top),
      right: Math.max(acc.right, r.right), bottom: Math.max(acc.bottom, r.bottom)
    }), {left: Infinity, top: Infinity, right: -Infinity, bottom: -Infinity});
    textBoxes.push({el, text: raw.slice(0, 32), box: union});
  }

  // Pairwise overlap check across non-ancestor elements
  for (let i = 0; i < textBoxes.length; i++) {
    for (let j = i + 1; j < textBoxes.length; j++) {
      const a = textBoxes[i], b = textBoxes[j];
      if (a.el === b.el || a.el.contains(b.el) || b.el.contains(a.el)) continue;
      if (a.el.parentElement === b.el.parentElement && getComputedStyle(a.el).display === 'inline') continue;
      const ox = Math.min(a.box.right, b.box.right) - Math.max(a.box.left, b.box.left);
      const oy = Math.min(a.box.bottom, b.box.bottom) - Math.max(a.box.top, b.box.top);
      if (ox > 4 && oy > 4) {
        issues.push({
          code: 'text-overlap',
          severity: 'warning',
          a: a.text,
          b: b.text,
          overlapPx: [round(ox), round(oy)],
          message: `Text overlap (${round(ox)}x${round(oy)}px) between "${a.text}" and "${b.text}"`
        });
      }
    }
  }

  // 4. SVG viewBox hygiene
  for (const svg of Array.from(slide.querySelectorAll('svg'))) {
    if (!visible(svg)) continue;
    const r = svg.getBoundingClientRect();
    if (r.width > 24 && r.height > 24 && !svg.getAttribute('viewBox')) {
      issues.push({code: 'svg-missing-viewbox', severity: 'warning', message: 'Large SVG missing explicit viewBox attribute'});
    }
  }

  const minBodyFont = minFonts.length ? Math.min(...minFonts) : null;
  if (minBodyFont !== null && minBodyFont < 18) {
    issues.push({code: 'body-font-below-floor', severity: 'warning', minBodyFont: round(minBodyFont), message: `Body font ${round(minBodyFont)}px is below 18px floor`});
  }
  if (textFamilies.size >= 3) {
    issues.push({code: 'too-many-font-families', severity: 'warning', families: Array.from(textFamilies), message: `Uses ${textFamilies.size} text font families (max 2)`});
  }

  // 5. Aesthetic spatial balance & anti-card-itis metrics (non-blocking signals)
  const midX = sr.left + sr.width / 2;
  const midY = sr.top + sr.height / 2;
  let leftArea = 0, rightArea = 0, topArea = 0, bottomArea = 0, contentArea = 0;
  for (const tb of textBoxes) {
    const bw = Math.max(0, tb.box.right - tb.box.left);
    const bh = Math.max(0, tb.box.bottom - tb.box.top);
    const a = bw * bh;
    contentArea += a;
    const cx = (tb.box.left + tb.box.right) / 2;
    const cy = (tb.box.top + tb.box.bottom) / 2;
    if (cx < midX) leftArea += a; else rightArea += a;
    if (cy < midY) topArea += a; else bottomArea += a;
  }
  for (const vis of Array.from(slide.querySelectorAll('svg, img, table, [data-pptx-chart]'))) {
    if (!visible(vis) || vis.closest('aside.notes')) continue;
    const r = vis.getBoundingClientRect();
    if (r.width < 24 || r.height < 24 || (r.width > sr.width * 0.92 && r.height > sr.height * 0.92)) continue;
    const a = r.width * r.height * 0.65;
    contentArea += a;
    const cx = (r.left + r.right) / 2;
    const cy = (r.top + r.bottom) / 2;
    if (cx < midX) leftArea += a; else rightArea += a;
    if (cy < midY) topArea += a; else bottomArea += a;
  }
  let borderedCardCount = 0;
  for (const el of containers) {
    if (!visible(el) || el instanceof SVGElement || el === slide) continue;
    const cs = getComputedStyle(el);
    const bw = parseFloat(cs.borderTopWidth) || 0;
    const br = parseFloat(cs.borderTopLeftRadius) || 0;
    const r = el.getBoundingClientRect();
    if (bw >= 0.8 && br >= 6 && r.width >= 140 && r.height >= 80 && r.width < sr.width * 0.85) {
      borderedCardCount += 1;
    }
  }
  const slideArea = Math.max(1, sr.width * sr.height);
  const coveragePct = Math.min(100, (contentArea / slideArea) * 100);
  const whitespacePct = round(Math.max(0, 100 - coveragePct));
  const lrSum = leftArea + rightArea;
  const tbSum = topArea + bottomArea;
  const leftRightBalance = lrSum > 0 ? round(1 - Math.abs(leftArea - rightArea) / lrSum) : 1;
  const topBottomBalance = tbSum > 0 ? round(1 - Math.abs(topArea - bottomArea) / tbSum) : 1;

  return {
    issues,
    errorCount: issues.filter(i => i.severity === 'error').length,
    warningCount: issues.filter(i => i.severity === 'warning').length,
    maxOverflowRatio,
    maxOverflowPx: round(maxOverflowPx),
    minBodyFont: minBodyFont !== null ? round(minBodyFont) : null,
    textFamilies: Array.from(textFamilies),
    aesthetics: {
      whitespacePct,
      leftRightBalance,
      topBottomBalance,
      borderedCardCount
    }
  };
};

window.__pptAutofitRules = function(slide, gapScale, padScale, fontDelta) {
  const page = slide.dataset.slide;
  const numbered = /^\d+$/.test(page || '') ? `section.slide[data-slide="${page}"]` : null;
  const slideSelector = numbered && document.querySelectorAll(numbered).length === 1 ? numbered : null;
  const selector = el => {
    const parts = [];
    for (let node = el; node !== document.body; node = node.parentElement) {
      if (node === slide && slideSelector) return [slideSelector, ...parts].join(' > ');
      const index = Array.prototype.indexOf.call(node.parentElement.children, node);
      parts.unshift(`:nth-child(${index + 1})`);
    }
    return ['body', ...parts].join(' > ');
  };
  const rules = [];
  const add = (el, properties, adjust) => {
    const computed = getComputedStyle(el);
    const declarations = properties.flatMap(property => {
      const value = computed.getPropertyValue(property);
      if (!/^\d+(?:\.\d+)?px$/.test(value)) return [];
      const base = parseFloat(value);
      const next = Math.round(adjust(base) * 100) / 100;
      return next < base ? [`${property}: ${next}px !important;`] : [];
    });
    if (declarations.length) rules.push(`${selector(el)} { ${declarations.join(' ')} }`);
  };
  const layoutGroups = slide.querySelectorAll('[class*="grid"], [class*="row"], [class*="cols"]');
  for (const el of [slide, ...layoutGroups]) {
    add(el, ['row-gap', 'column-gap'], base => base * gapScale);
  }
  if (padScale < 1) {
    for (const el of slide.querySelectorAll('[class*="card"]')) {
      add(el, ['padding-top', 'padding-right', 'padding-bottom', 'padding-left'], base => base * padScale);
    }
  }
  if (fontDelta) {
    for (const el of slide.querySelectorAll('p, li')) {
      if (!el.closest('aside.notes, footer, figcaption, svg, pre')) {
        add(el, ['font-size'], base => Math.max(18, base + fontDelta));
      }
    }
  }
  return rules.join('\n');
};
"""

AUTOFIT_LADDER = [
    ("tighten-gap", 0.82, 1.0, 0),
    ("tighten-pad", 0.82, 0.82, 0),
    ("nudge-font-1px", 0.82, 0.82, -1),
    ("nudge-font-2px", 0.80, 0.80, -2),
]


async def inspect_deck(html_path: Path, *, autofit: bool = False, chrome: str) -> dict[str, Any]:
    connect = _connect()
    with tempfile.TemporaryDirectory(prefix="ppt-af-") as profile:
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
                raise RuntimeError("Failed to connect to headless Chrome CDP")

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

                async def eval_js(expr: str, await_promise: bool = False) -> Any:
                    res = await call("Runtime.evaluate", {
                        "expression": expr,
                        "returnByValue": True,
                        "awaitPromise": await_promise,
                    })
                    if "exceptionDetails" in res:
                        raise RuntimeError(f"JS error: {res['exceptionDetails']}")
                    return res.get("result", {}).get("value")

                await call("Page.enable")
                await call("Emulation.setDeviceMetricsOverride", {
                    "width": 1600, "height": 900, "deviceScaleFactor": 1, "mobile": False,
                })
                await call("Page.navigate", {"url": html_path.resolve().as_uri()})
                for _ in range(60):
                    if await eval_js("document.readyState === 'complete'"):
                        break
                    await asyncio.sleep(0.08)
                await eval_js("""
                  (async () => {
                    if (window.__deck_charts_ready) { try { await window.__deck_charts_ready; } catch(e) {} }
                    if (document.fonts) await document.fonts.ready;
                    return true;
                  })()
                """, await_promise=True)

                # Switch to scroll/all-visible mode for inspection so every slide has layout geometry
                await eval_js("""
                  (() => {
                    if (window.__deck_ui && window.__deck_ui.setMode) window.__deck_ui.setMode('scroll');
                    document.querySelectorAll('.deck-web-frame').forEach(f => { f.style.display = 'block'; });
                    document.documentElement.style.setProperty('--deck-web-scale', '1');
                  })()
                """)
                await eval_js(MEASURE_JS)

                slide_count = int(await eval_js("document.querySelectorAll('section.slide').length"))
                slide_reports = []
                applied_css_rules = []

                for idx in range(slide_count):
                    rep = await eval_js(f"window.__pptAutofitInspect(document.querySelectorAll('section.slide')[{idx}])")
                    rep["slide"] = idx + 1
                    rep["autofitApplied"] = None

                    if autofit and rep["errorCount"] > 0 and 0 < rep["maxOverflowRatio"] <= 0.15:
                        for name, gap, pad, delta in AUTOFIT_LADDER:
                            probe = await eval_js(f"""
                              (() => {{
                                const s = document.querySelectorAll('section.slide')[{idx}];
                                const css = window.__pptAutofitRules(s, {gap}, {pad}, {delta});
                                if (!css) return null;
                                const style = document.createElement('style');
                                style.textContent = css;
                                document.head.appendChild(style);
                                try {{
                                  return {{css, report: window.__pptAutofitInspect(s)}};
                                }} finally {{
                                  style.remove();
                                }}
                              }})()
                            """)
                            if probe and probe["report"]["errorCount"] == 0:
                                rep = probe["report"]
                                rep["slide"] = idx + 1
                                rep["autofitApplied"] = name
                                applied_css_rules.append(probe["css"])
                                break
                    elif rep["maxOverflowRatio"] > 0.15:
                        rep["diagnostic"] = (
                            f"Overflow {int(rep['maxOverflowRatio'] * 100)}% ({rep['maxOverflowPx']}px) exceeds 15% Auto-Fit ceiling; "
                            "split this slide or trim copy rather than shrinking text."
                        )

                    slide_reports.append(rep)

                total_errors = sum(r["errorCount"] for r in slide_reports)
                total_warnings = sum(r["warningCount"] for r in slide_reports)
                return {
                    "schemaVersion": 1,
                    "html": str(html_path),
                    "slideCount": slide_count,
                    "status": "pass" if total_errors == 0 else "fail",
                    "errorCount": total_errors,
                    "warningCount": total_warnings,
                    "autofitCss": "\n".join(applied_css_rules),
                    "slides": slide_reports,
                }
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            if proc.stderr is not None:
                proc.stderr.close()


def with_autofit_css(text: str, css: str) -> str:
    pattern = re.compile(r'<style\s+data-ppt-autofit="1">(.*?)</style>', re.S)
    if match := pattern.search(text):
        css = f"{match[1].strip()}\n{css}"
        text = text[:match.start()] + text[match.end():]
    block = f'<style data-ppt-autofit="1">\n{css}\n</style>'
    if end := re.search(r"</head\s*>", text, re.I):
        return text[:end.start()] + block + "\n" + text[end.start():]
    return block + "\n" + text


async def write_verified_autofit(target: Path, original: bytes, report: dict[str, Any], chrome: str) -> dict[str, Any]:
    modified = with_autofit_css(original.decode("utf-8"), report["autofitCss"])
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".autofit-", suffix=".html", delete=False) as tmp:
        candidate = Path(tmp.name)
    try:
        candidate.write_text(modified, encoding="utf-8")
        checked = await inspect_deck(candidate, chrome=chrome)
        pairs = list(zip(checked["slides"], report["slides"]))
        if checked["slideCount"] != report["slideCount"] or any(
            actual["errorCount"] > planned["errorCount"] for actual, planned in pairs
        ):
            baseline = await inspect_deck(target, chrome=chrome)
            baseline.update(status="fail", writeError="Auto-Fit failed the fresh-browser check; HTML was kept as-is.")
            return baseline
        if target.read_bytes() != original:
            raise RuntimeError("HTML changed while Auto-Fit was verifying it. Retry against the latest file.")
        candidate.chmod(stat.S_IMODE(target.stat().st_mode))
        os.replace(candidate, target)
        checked.update(html=str(target), autofitCss=report["autofitCss"])
        for actual, planned in pairs:
            actual["autofitApplied"] = planned["autofitApplied"]
        return checked
    finally:
        candidate.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Single-session Chrome Auto-Fit & Layout Check")
    ap.add_argument("html", type=Path, help="Compiled or source HTML deck")
    ap.add_argument("--autofit", action="store_true", help="Run <=15%% Auto-Fit repair ladder in-browser")
    ap.add_argument("--write", action="store_true", help="Persist converged Auto-Fit CSS back into the HTML file")
    ap.add_argument("--json", type=Path, default=None, help="Write JSON report")
    ap.add_argument("--chrome", default=None, help="Explicit Chrome executable")
    args = ap.parse_args(argv)

    if not args.html.is_file():
        print(f"✗ File not found: {args.html}", file=sys.stderr)
        return 2
    target = args.html.resolve()
    if args.json and (args.json.resolve() == target or (args.json.exists() and args.json.samefile(target))):
        ap.error("--json would overwrite the HTML file")

    chrome = browser.find_chrome(args.chrome)
    original = target.read_bytes() if args.autofit and args.write else None
    report = asyncio.run(inspect_deck(target, autofit=args.autofit, chrome=chrome))
    if original is not None and report["autofitCss"]:
        try:
            report = asyncio.run(write_verified_autofit(target, original, report, chrome))
        except (OSError, RuntimeError) as exc:
            ap.error(str(exc))

    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(
        f"{'✓' if report['status'] == 'pass' else '✗'} autofit_check: {report['slideCount']} slides, "
        f"{report['errorCount']} errors, {report['warningCount']} warnings"
    )
    if report.get("writeError"):
        print(f"  {report['writeError']}")
    for s in report["slides"]:
        if s["issues"] or s["autofitApplied"]:
            tag = f" [autofit:{s['autofitApplied']}]" if s["autofitApplied"] else ""
            print(f"  Slide {s['slide']}{tag}: {s['errorCount']} err / {s['warningCount']} warn")
            for iss in s["issues"][:5]:
                print(f"    - [{iss['severity']}] {iss['code']}: {iss['message']}")
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
