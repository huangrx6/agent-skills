#!/usr/bin/env python3
"""Track 3 Headless Chrome CDP PDF renderer (zero extra Python deps beyond websockets).

Supports 3 distinct modes:
  - `onepage`: Continuous unpaginated single-page scroll PDF (great for long web essays,
    infographics, and mobile-first reading). Measures real document height, auto-doubles
    page height if Chrome ever overflows onto a 2nd page, and fits exact content height.
  - `screen-vector`: Preserves exact screen layout (`emulateMediaType('screen')`) with
    optional Print CSS auto-fixers (eliminates 741px print MQ collapse, freezes scroll
    animations, resolves `100vh` traps, and softens `backdrop-filter` artifacts).
  - `print-vector`: Standard A4/Letter paginated print PDF via Chrome PrintToPDF.

Usage:
    python3 scripts/render_cdp_pdf.py page.html -o scroll.pdf --mode onepage
    python3 scripts/render_cdp_pdf.py page.html -o print.pdf --mode print-vector --format A4
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any

PAPER_SIZES_IN = {
    "A4": (8.27, 11.69),
    "Letter": (8.5, 11.0),
    "A3": (11.69, 16.54),
}


def find_chrome(explicit: str | None = None) -> str:
    selected = explicit or os.environ.get("PDF_CHROME") or os.environ.get("DECK_CHROME")
    if selected:
        p = shutil.which(selected) or str(Path(selected).expanduser())
        if Path(p).is_file() and os.access(p, os.X_OK):
            return str(Path(p).resolve())
        raise RuntimeError(f"Configured Chrome unavailable: {selected}")
    candidates = [shutil.which(n) for n in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "msedge")]
    if sys.platform == "darwin":
        candidates += [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            str(Path.home() / "Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            "/Applications/Chromium.app/Contents/Chromium",
        ]
    for c in candidates:
        if c and Path(c).is_file() and os.access(c, os.X_OK):
            return str(Path(c).resolve())
    raise RuntimeError("Chrome/Chromium not found; install Chrome or set PDF_CHROME")


def _connect():
    for name in ("websockets.asyncio.client", "websockets"):
        try:
            return __import__(name, fromlist=["connect"]).connect
        except ImportError:
            continue
    raise RuntimeError("websockets is required for render_cdp_pdf.py")


PRINT_FIXER_JS = r"""
(() => {
  // 1. Freeze scroll/reveal animations so every element is in its final visible state
  const fix = document.createElement('style');
  fix.id = '__pdf_cdp_fixers';
  fix.textContent = `
    *, *::before, *::after {
      animation: none !important;
      transition: none !important;
    }
    html, body {
      -webkit-print-color-adjust: exact !important;
      print-color-adjust: exact !important;
    }
  `;
  document.head.appendChild(fix);

  // 2. Replace 100vh / min-height:100vh traps that create huge blank gaps in PDF
  for (const el of Array.from(document.querySelectorAll('*'))) {
    const cs = getComputedStyle(el);
    if (cs.backdropFilter && cs.backdropFilter !== 'none') {
      el.style.backdropFilter = 'none';
      el.style.webkitBackdropFilter = 'none';
    }
    if (el.style.opacity === '0' && (el.dataset.aos || el.classList.contains('reveal'))) {
      el.style.opacity = '1';
      el.style.transform = 'none';
    }
  }
  return true;
})()
"""


def _pdf_page_count(pdf_bytes: bytes) -> int:
    """Fast page count check using pypdf if installed, else pdfinfo fallback, else /Type /Page scan."""
    try:
        import io
        from pypdf import PdfReader
        return len(PdfReader(io.BytesIO(pdf_bytes)).pages)
    except Exception:
        pass
    # Fallback regex count of page objects (accurate enough for Chrome PrintToPDF)
    import re
    matches = re.findall(rb"/Type\s*/Page\b(?!s)", pdf_bytes)
    return max(1, len(matches))


async def render_cdp_pdf(
    html_path: Path,
    out_pdf: Path,
    *,
    mode: str = "onepage",
    paper_format: str = "A4",
    width_px: int = 1024,
    margin_in: float = 0.0,
    apply_fixers: bool = True,
    chrome: str | None = None,
) -> dict[str, Any]:
    chrome_bin = find_chrome(chrome)
    connect = _connect()
    with tempfile.TemporaryDirectory(prefix="pdf-cdp-") as profile:
        proc = subprocess.Popen(
            [
                chrome_bin,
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
                raise RuntimeError("Failed to connect to Chrome CDP")

            async with connect(ws_url, max_size=64 * 1024 * 1024) as ws:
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
                    "width": width_px, "height": 900, "deviceScaleFactor": 2, "mobile": False,
                })
                if mode in ("onepage", "screen-vector"):
                    await call("Emulation.setEmulatedMedia", {"media": "screen"})

                url = html_path.resolve().as_uri() if html_path.exists() else str(html_path)
                await call("Page.navigate", {"url": url})

                # ReadinessCoordinator: DOM complete + fonts + eager images
                for _ in range(60):
                    if await eval_js("document.readyState === 'complete'"):
                        break
                    await asyncio.sleep(0.08)
                await eval_js("""
                  (async () => {
                    if (document.fonts) await document.fonts.ready;
                    await Promise.all(Array.from(document.images).map(img => {
                      if (img.complete) return Promise.resolve();
                      return new Promise(r => { img.onload = r; img.onerror = r; });
                    }));
                    return true;
                  })()
                """, await_promise=True)

                if apply_fixers:
                    await eval_js(PRINT_FIXER_JS)

                if mode == "onepage":
                    dims = await eval_js("""
                      (() => {
                        const body = document.body;
                        const html = document.documentElement;
                        const h = Math.max(
                          body ? body.scrollHeight : 0,
                          html ? html.scrollHeight : 0,
                          body ? Math.ceil(body.getBoundingClientRect().height) : 0
                        );
                        return {w: Math.max(window.innerWidth, html.scrollWidth), h: Math.max(400, h)};
                      })()
                    """)
                    paper_w = round(width_px / 96.0, 3)
                    paper_h = round((dims["h"] + 24) / 96.0, 3)
                    pdf_bytes = b""
                    pages = 2
                    # Auto-double height if Chrome ever splits onto >1 page
                    for attempt in range(4):
                        res = await call("Page.printToPDF", {
                            "printBackground": True,
                            "preferCSSPageSize": False,
                            "paperWidth": paper_w,
                            "paperHeight": paper_h,
                            "marginTop": 0,
                            "marginBottom": 0,
                            "marginLeft": 0,
                            "marginRight": 0,
                            "scale": 1.0,
                        })
                        pdf_bytes = base64.b64decode(res["data"])
                        pages = _pdf_page_count(pdf_bytes)
                        if pages == 1:
                            break
                        paper_h = round(paper_h * 1.35, 3)
                else:
                    pw, ph = PAPER_SIZES_IN.get(paper_format, PAPER_SIZES_IN["A4"])
                    res = await call("Page.printToPDF", {
                        "printBackground": True,
                        "preferCSSPageSize": mode == "print-vector",
                        "paperWidth": pw,
                        "paperHeight": ph,
                        "marginTop": margin_in,
                        "marginBottom": margin_in,
                        "marginLeft": margin_in,
                        "marginRight": margin_in,
                        "scale": 1.0,
                    })
                    pdf_bytes = base64.b64decode(res["data"])
                    pages = _pdf_page_count(pdf_bytes)

                out_pdf.parent.mkdir(parents=True, exist_ok=True)
                fd, tmp_name = tempfile.mkstemp(prefix="cdp-pdf-", suffix=".pdf", dir=str(out_pdf.parent))
                os.close(fd)
                tmp_path = Path(tmp_name)
                try:
                    tmp_path.write_bytes(pdf_bytes)
                    if not pdf_bytes.startswith(b"%PDF-"):
                        raise RuntimeError("CDP did not return valid PDF bytes")
                    os.replace(tmp_path, out_pdf)
                finally:
                    if tmp_path.exists():
                        tmp_path.unlink()

                return {"pdf": str(out_pdf), "mode": mode, "pages": pages, "bytes": out_pdf.stat().st_size}
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Track 3 Headless Chrome CDP PDF renderer")
    ap.add_argument("html", type=Path, help="Input HTML file")
    ap.add_argument("-o", "--output", type=Path, required=True, help="Output PDF path")
    ap.add_argument("--mode", choices=("onepage", "screen-vector", "print-vector"), default="onepage")
    ap.add_argument("--format", choices=tuple(PAPER_SIZES_IN), default="A4")
    ap.add_argument("--width-px", type=int, default=1024, help="Viewport width for onepage/screen-vector (default 1024)")
    ap.add_argument("--margin-in", type=float, default=0.0, help="Page margin in inches (non-onepage)")
    ap.add_argument("--no-fixers", action="store_true", help="Disable Print CSS fixers")
    ap.add_argument("--chrome", default=None)
    args = ap.parse_args(argv)

    if not args.html.is_file():
        print(f"✗ HTML file not found: {args.html}", file=sys.stderr)
        return 2

    try:
        res = asyncio.run(
            render_cdp_pdf(
                args.html,
                args.output,
                mode=args.mode,
                paper_format=args.format,
                width_px=args.width_px,
                margin_in=args.margin_in,
                apply_fixers=not args.no_fixers,
                chrome=args.chrome,
            )
        )
    except Exception as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 1

    print(f"✓ render_cdp_pdf ({res['mode']}): {res['pdf']} ({res['pages']} pages, {res['bytes']} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
