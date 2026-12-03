#!/usr/bin/env python3
"""Enterprise Brand Kit, Live Website/PPTX VI Extractor, and 5-Archetype Corporate Master Engine.

Supports the full enterprise brand discovery & reuse workflow:
  1. Local private brand registry (`~/.agent-skills/data/ppt-authoring/brands/<slug>/`)
     so corporate logos never pollute public Git repositories.
  2. Live website VI & Logo extraction (`--from-url https://www.example.com --save <slug>`):
     fetches homepage HTML, linked CSS, SVG/PNG logos (including white/reversed variants),
     extracts dominant official brand colors (filtering neutral noise), and recommends one
     of 5 genuinely distinct Enterprise Master Archetypes.
  3. Existing `.pptx` template reverse-extraction (`--from-pptx template.pptx --save <slug>`):
     parses `ppt/theme/theme1.xml` (colors + fonts) and extracts slideMaster/slideLayout
     logo images for offline/intranet companies without public websites.
  4. 5 distinct Enterprise Master Archetypes (not 1 recycled template!):
     - `telecom-architect`: Telecom/Cloud/Tech (top tricolor hairline accent, structured modular grid, Mobius/network motif)
     - `light-tech-wave`: AI/SaaS Light-Tech (luminous ice-blue/lavender wave cover, soft-glass elevation)
     - `consulting-executive`: Finance/Consulting/Boardroom (minimalist serif+sans top-rule master, Booktabs tables, executive thesis bar)
     - `industrial-precision`: Hardware/Auto/Energy/Semiconductor (dark/steel technical frame, corner brackets, crisp spec ledger)
     - `gov-dignified`: Government/SOE/Annual Summit (balanced dignified header band, crimson/blue + gold hairline, formal agenda)

Usage:
    python3 scripts/brand_kit.py --list-brands
    python3 scripts/brand_kit.py --from-url https://www.example.com --save acme
    python3 scripts/brand_kit.py --from-pptx company-template.pptx --save mycorp
    python3 scripts/brand_kit.py --init brand-kit.json --archetype consulting-executive --company "Acme" --brand "#0F3D6E"
    python3 scripts/brand_kit.py --emit-css ~/.agent-skills/data/ppt-authoring/brands/acme/brand-kit.json -o assets/brand.css
"""
from __future__ import annotations

import argparse
from collections import Counter
import colorsys
import html as html_lib
import json
import os
import re
import sys
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

HEX6_RE = re.compile(r"#([0-9a-fA-F]{6})\b")
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"

ENTERPRISE_ARCHETYPES: dict[str, dict[str, Any]] = {
    "telecom-architect": {
        "name": "运营商 / 云计算工程架构母版",
        "industries": ["telecom", "cloud", "network", "data", "platform", "通信", "运营商", "云计算", "数智", "电信", "网络", "软件"],
        "coverStyle": "clean-diagonal-split",
        "headerStyle": "top-tricolor-hairline",
        "cardRadius": "6px",
        "fontDisplay": '"Hiragino Sans GB", "PingFang SC", "Noto Sans SC", sans-serif',
        "fontBody": '"PingFang SC", "Hiragino Sans GB", "Noto Sans SC", sans-serif',
        "desc": "浅冰白底 + 顶部双/三色极细品牌线 + 几何斜切工程封面 + 紧致直角分层架构，专业克制",
    },
    "light-tech-wave": {
        "name": "AI 平台清透光感母版",
        "industries": ["ai", "voice", "llm", "saas", "app", "模型", "语音", "大模型", "智能", "互联网", "开放平台"],
        "coverStyle": "luminous-wave-center",
        "headerStyle": "diagonal-ribbon-tab",
        "cardRadius": "14px",
        "fontDisplay": '"PingFang SC", "Hiragino Sans GB", "Noto Sans SC", sans-serif',
        "fontBody": '"PingFang SC", "Hiragino Sans GB", "Noto Sans SC", sans-serif',
        "desc": "冰蓝到淡紫轻盈光感波浪居中封面 + 左上双 Logo 锁位 + 柔和浅蓝圆角能力模块与底栏结论",
    },
    "consulting-executive": {
        "name": "金融 / 咨询权威董事会母版",
        "industries": ["finance", "bank", "vc", "consulting", "strategy", "audit", "金融", "银行", "证券", "咨询", "投研", "董事会", "战略"],
        "coverStyle": "dark-navy-monolith",
        "headerStyle": "classic-double-rule",
        "cardRadius": "2px",
        "fontDisplay": '"Songti SC", "Noto Serif SC", Georgia, serif',
        "fontBody": '"Hiragino Sans GB", "PingFang SC", sans-serif',
        "desc": "深邃权威封面 + 纯白极简双线页眉（无花哨色块）+ 衬线行动标题 + Booktabs 表格与核心结论框",
    },
    "industrial-precision": {
        "name": "硬核工业 / 芯片制造母版",
        "industries": ["hardware", "chip", "semiconductor", "auto", "energy", "manufacturing", "芯片", "汽车", "制造", "能源", "工业", "机器人"],
        "coverStyle": "dark-blueprint-grid",
        "headerStyle": "technical-bracket-bar",
        "cardRadius": "0px",
        "fontDisplay": '"Avenir Next", "Hiragino Sans GB", "PingFang SC", sans-serif',
        "fontBody": '"Hiragino Sans GB", "PingFang SC", sans-serif',
        "desc": "精密点阵工程底 + 直角取景器角标 + 高对比数据参数栏，硬核工业规格书气质",
    },
    "gov-dignified": {
        "name": "政企 / 国企典雅峰会母版",
        "industries": ["gov", "government", "state", "public", "summit", "annual", "政务", "政企", "国企", "央企", "峰会", "年度", "党建"],
        "coverStyle": "dignified-band-center",
        "headerStyle": "formal-top-band",
        "cardRadius": "4px",
        "fontDisplay": '"Songti SC", "Noto Serif SC", serif',
        "fontBody": '"Hiragino Sans GB", "PingFang SC", sans-serif',
        "desc": "端庄对称色带与细金线饰条 + 清晰页眉条与规范章节页，庄重大气不轻浮",
    },
}


def default_brands_dir() -> Path:
    home = Path(os.environ.get("AGENT_SKILLS_HOME", "~/.agent-skills")).expanduser()
    data = Path(os.environ.get("AGENT_SKILLS_DATA_DIR", home / "data")).expanduser()
    return data / "ppt-authoring" / "brands"


def _hex_saturation_lightness(hex6: str) -> tuple[float, float, float]:
    h_str = hex6.lstrip("#")
    r, g, b = int(h_str[0:2], 16) / 255.0, int(h_str[2:4], 16) / 255.0, int(h_str[4:6], 16) / 255.0
    h, l, s = colorsys.rgb_to_hls(r, g, b)
    return h, l, s


def _is_chromatic_brand_color(hex6: str) -> bool:
    _, l, s = _hex_saturation_lightness(hex6)
    return s >= 0.28 and 0.14 <= l <= 0.72


def _hue_distance(hex_a: str, hex_b: str) -> float:
    ha, _, _ = _hex_saturation_lightness(hex_a)
    hb, _, _ = _hex_saturation_lightness(hex_b)
    d = abs(ha - hb)
    return min(d, 1.0 - d)


def recommend_archetype(text: str) -> str:
    lowered = text.lower()
    best_key = "telecom-architect"
    best_score = 0
    for key, meta in ENTERPRISE_ARCHETYPES.items():
        score = sum(1 for kw in meta["industries"] if kw.lower() in lowered)
        if score > best_score:
            best_score = score
            best_key = key
    return best_key


def make_default_kit(
    *,
    company: str = "Enterprise Brand",
    product: str = "",
    archetype: str = "telecom-architect",
    primary: str = "#0058A7",
    secondary: str = "#147BD1",
    accent: str = "#EB6100",
    eco: str = "#22AC38",
    logo_light: str = "",
    logo_dark: str = "",
    sub_logo: str = "",
    badge_text: str = "",
    footer_text: str = "",
    watermark: str = "",
    website: str = "",
    slogan: str = "",
) -> dict[str, Any]:
    if archetype not in ENTERPRISE_ARCHETYPES:
        raise ValueError(f"Unknown archetype {archetype!r}; choices: {', '.join(ENTERPRISE_ARCHETYPES)}")
    meta = ENTERPRISE_ARCHETYPES[archetype]
    return {
        "schemaVersion": 2,
        "register": "enterprise",
        "archetype": archetype,
        "archetypeName": meta["name"],
        "company": company,
        "product": product or company,
        "slogan": slogan,
        "website": website,
        "colors": {
            "primary": primary,
            "secondary": secondary,
            "accent": accent,
            "eco": eco,
            "contentBg": "#FFFFFF",
            "surfaceSoft": "#F6F9FC",
            "surfaceTint": "#EDF4FC",
            "text": "#1C2434",
            "textMuted": "#5A657A",
            "border": "#D9E4F2",
        },
        "typography": {
            "display": meta["fontDisplay"],
            "body": meta["fontBody"],
        },
        "logos": {
            "primaryLight": logo_light,
            "primaryDark": logo_dark,
            "subProduct": sub_logo,
            "cornerBadge": badge_text,
        },
        "master": {
            "headerStyle": meta["headerStyle"],
            "coverStyle": meta["coverStyle"],
            "cardRadius": meta["cardRadius"],
            "runningTitle": f"{company} · {product}" if product and product != company else company,
            "footerLeft": footer_text or company,
            "showPageNumber": True,
            "watermark": watermark,
        },
    }


def _http_get(url: str, timeout: float = 12.0) -> bytes:
    import ssl

    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/svg+xml,*/*;q=0.8",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except Exception:
        # Retry with OpenSSL 3 legacy server renegotiation enabled (common on older enterprise/.cn sites)
        ctx = ssl.create_default_context()
        if hasattr(ssl, "OP_LEGACY_SERVER_CONNECT"):
            ctx.options |= ssl.OP_LEGACY_SERVER_CONNECT
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            return resp.read()


def _extract_via_chrome_cdp(url: str, timeout_s: float = 18.0) -> dict[str, Any] | None:
    """Headless Chrome CDP fallback for SPA / TLS-strict / anti-bot corporate homepages."""
    import asyncio
    import importlib.util
    import subprocess
    import tempfile
    import time

    try:
        here = Path(__file__).resolve().parent
        bspec = importlib.util.spec_from_file_location("_bk_browser", here / "browser.py")
        if bspec is None or bspec.loader is None:
            return None
        bmod = importlib.util.module_from_spec(bspec)
        bspec.loader.exec_module(bmod)
        chrome = bmod.find_chrome()
    except Exception:
        return None

    connect = None
    for name in ("websockets.asyncio.client", "websockets"):
        try:
            connect = __import__(name, fromlist=["connect"]).connect
            break
        except ImportError:
            continue
    if connect is None:
        return None

    async def _run() -> dict[str, Any] | None:
        with tempfile.TemporaryDirectory(prefix="ppt-bk-") as profile:
            proc = subprocess.Popen(
                [
                    chrome,
                    "--headless=new",
                    "--disable-gpu",
                    "--hide-scrollbars",
                    "--ignore-certificate-errors",
                    "--remote-debugging-port=0",
                    f"--user-data-dir={profile}",
                    "about:blank",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            try:
                ws_url = None
                deadline = time.monotonic() + 10.0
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
                    return None

                async with connect(ws_url, max_size=32 * 1024 * 1024) as ws:
                    seq = 0

                    async def call(method: str, params: dict | None = None) -> dict:
                        nonlocal seq
                        seq += 1
                        cid = seq
                        await ws.send(json.dumps({"id": cid, "method": method, "params": params or {}}))
                        end = time.monotonic() + timeout_s
                        while time.monotonic() < end:
                            raw = await asyncio.wait_for(ws.recv(), timeout=max(1.0, end - time.monotonic()))
                            msg = json.loads(raw)
                            if msg.get("id") == cid:
                                return msg.get("result", {})
                        return {}

                    await call("Page.enable")
                    await call("Emulation.setDeviceMetricsOverride", {
                        "width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False,
                    })
                    await call("Page.navigate", {"url": url})
                    await asyncio.sleep(3.2)

                    js = r"""(() => {
                      const toHex = rgb => {
                        const m = (rgb || '').match(/rgba?\(\s*(\d+),\s*(\d+),\s*(\d+)/);
                        if (!m) return null;
                        return '#' + [1,2,3].map(i => Number(m[i]).toString(16).padStart(2,'0')).join('').toUpperCase();
                      };
                      const desc = document.querySelector('meta[name="description"]')?.content || '';
                      const logoUrls = [];
                      const inlineSvgs = [];
                      document.querySelectorAll('img').forEach(img => {
                        const r = img.getBoundingClientRect();
                        const src = img.currentSrc || img.src || '';
                        const hint = (src + ' ' + (img.alt || '') + ' ' + (img.className || '') + ' ' + (img.id || '')).toLowerCase();
                        if (src && (hint.includes('logo') || (r.top >= 0 && r.top < 160 && r.width >= 40 && r.width <= 380 && r.height >= 16 && r.height <= 120))) {
                          if (!logoUrls.includes(src)) logoUrls.push(src);
                        }
                      });
                      document.querySelectorAll('header svg, nav svg, [class*="logo"] svg, [id*="logo"] svg').forEach(svg => {
                        const r = svg.getBoundingClientRect();
                        if (r.width >= 36 && r.height >= 14 && r.width <= 420 && inlineSvgs.length < 2) {
                          inlineSvgs.push(svg.outerHTML);
                        }
                      });
                      const hexes = [];
                      const els = Array.from(document.querySelectorAll('header, nav, a, button, h1, h2, [class*="btn"], [class*="primary"], [class*="brand"]')).slice(0, 140);
                      for (const el of els) {
                        const cs = getComputedStyle(el);
                        for (const prop of [cs.backgroundColor, cs.color, cs.borderTopColor]) {
                          const h = toHex(prop);
                          if (h) hexes.push(h);
                        }
                      }
                      return {title: document.title || '', description: desc, logoUrls: logoUrls.slice(0, 8), inlineSvgs, hexes};
                    })()"""
                    res = await call("Runtime.evaluate", {"expression": js, "returnByValue": True})
                    return res.get("result", {}).get("value")
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()

    try:
        return asyncio.run(_run())
    except Exception:
        return None


def extract_from_url(url: str, dest_dir: Path, *, company_override: str = "", archetype_override: str = "") -> dict[str, Any]:
    """Fetch a company's public website to extract official SVG/PNG logos, brand hexes, and archetype."""
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    dest_dir.mkdir(parents=True, exist_ok=True)
    html_text = ""
    cdp_data: dict[str, Any] | None = None
    try:
        html_bytes = _http_get(url)
        html_text = html_bytes.decode("utf-8", errors="ignore")
    except Exception:
        cdp_data = _extract_via_chrome_cdp(url)
        if not cdp_data:
            raise

    title_m = re.search(r"<title[^>]*>(.*?)</title>", html_text, re.S | re.I)
    raw_title = (
        re.sub(r"\s+", " ", html_lib.unescape(title_m.group(1))).strip()
        if title_m
        else (cdp_data.get("title", "").strip() if cdp_data else urllib.parse.urlparse(url).netloc)
    )
    desc_m = re.search(r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']+)["\']', html_text, re.I)
    slogan = (
        html_lib.unescape(desc_m.group(1)).strip()[:120]
        if desc_m
        else (str(cdp_data.get("description", ""))[:120] if cdp_data else "")
    )
    company = company_override or re.split(r"[-–—|_·]", raw_title)[0].strip() or raw_title

    # Discover stylesheets & logo candidates from HTML and CSS
    css_urls = [urllib.parse.urljoin(url, href) for href in re.findall(r'<link[^>]+href=["\']([^"\']+\.css[^"\']*)["\']', html_text, re.I)]
    logo_candidates: list[str] = []
    for m in re.findall(r'["\']([^"\']*logo[^"\']*\.(?:svg|png|webp))["\']', html_text, re.I):
        logo_candidates.append(urllib.parse.urljoin(url, m))

    color_counts: Counter[str] = Counter()
    for c in HEX6_RE.findall(html_text):
        color_counts["#" + c.upper()] += 1

    for css_url in css_urls[:5]:
        try:
            css_txt = _http_get(css_url, timeout=8.0).decode("utf-8", errors="ignore")
            for c in HEX6_RE.findall(css_txt):
                color_counts["#" + c.upper()] += 2
            for m in re.findall(r'url\(["\']?([^"\')]*logo[^"\')]*\.(?:svg|png|webp))["\']?\)', css_txt, re.I):
                logo_candidates.append(urllib.parse.urljoin(css_url, m))
        except Exception:
            continue

    # If static HTML returned a SPA shell or zero logo URLs, transparently fall back to headless Chrome CDP
    if not logo_candidates and cdp_data is None:
        cdp_data = _extract_via_chrome_cdp(url)

    if cdp_data:
        if not raw_title and cdp_data.get("title"):
            raw_title = str(cdp_data["title"]).strip()
            if not company_override:
                company = re.split(r"[-–—|_·]", raw_title)[0].strip() or raw_title
        if not slogan and cdp_data.get("description"):
            slogan = str(cdp_data["description"]).strip()[:120]
        for lu in cdp_data.get("logoUrls") or []:
            if lu not in logo_candidates:
                logo_candidates.append(lu)
        for h in cdp_data.get("hexes") or []:
            color_counts[str(h).upper()] += 3
        for idx_svg, raw_svg in enumerate(cdp_data.get("inlineSvgs") or []):
            out_svg = dest_dir / (f"logo-inline-{idx_svg + 1}.svg" if idx_svg else "logo-inline.svg")
            out_svg.write_text(raw_svg, encoding="utf-8")
            for c in HEX6_RE.findall(raw_svg):
                color_counts["#" + c.upper()] += 10

    # Deduplicate & probe sibling color/white SVG logos when one is found
    seen_urls: list[str] = []
    for lu in logo_candidates:
        if lu not in seen_urls:
            seen_urls.append(lu)
            if "logo-white.svg" in lu.lower():
                sib = re.sub(r"logo-white\.svg", "logo.svg", lu, flags=re.I)
                if sib not in seen_urls:
                    seen_urls.append(sib)
            elif lu.lower().endswith("/logo.svg"):
                sib = lu[:-8] + "logo-white.svg"
                if sib not in seen_urls:
                    seen_urls.append(sib)

    logo_dark_path = ""
    logo_light_path = ""
    svg_colors: Counter[str] = Counter()

    for lu in seen_urls[:8]:
        try:
            data = _http_get(lu, timeout=8.0)
            if len(data) < 80:
                continue
            fname = Path(urllib.parse.urlparse(lu).path).name or "logo.svg"
            ext = Path(fname).suffix.lower()
            is_white = "white" in fname.lower() or "light" in fname.lower() or "inverse" in fname.lower()
            if ext == ".svg":
                svg_txt = data.decode("utf-8", errors="ignore")
                if "<svg" not in svg_txt.lower():
                    continue
                found_hexes = ["#" + c.upper() for c in HEX6_RE.findall(svg_txt)]
                chromatic = [c for c in found_hexes if _is_chromatic_brand_color(c)]
                if not chromatic and ("#FFFFFF" in found_hexes or "white" in svg_txt.lower()):
                    is_white = True
                for c in chromatic:
                    svg_colors[c] += 6  # Logo SVG colors carry highest authority!
            target = dest_dir / ("logo-white" + ext if is_white else "logo" + ext)
            target.write_bytes(data)
            if is_white and not logo_light_path:
                logo_light_path = str(target.resolve())
            elif not is_white and not logo_dark_path:
                logo_dark_path = str(target.resolve())
        except Exception:
            continue

    if not logo_dark_path and (dest_dir / "logo-inline.svg").is_file():
        logo_dark_path = str((dest_dir / "logo-inline.svg").resolve())

    # Merge logo SVG colors (priority) + CSS colors to pick primary, secondary, and contrasting accent
    combined = Counter(color_counts)
    combined.update(svg_colors)
    chromatic_ranked = [c for c, _ in combined.most_common() if _is_chromatic_brand_color(c)]

    primary = chromatic_ranked[0] if chromatic_ranked else "#0058A7"
    secondary = primary
    accent = "#EB6100"
    eco = "#22AC38"
    for c in chromatic_ranked[1:]:
        dist = _hue_distance(primary, c)
        if dist < 0.14 and secondary == primary:
            secondary = c
        elif dist >= 0.18 and accent == "#EB6100":
            accent = c
        elif dist >= 0.18 and _hue_distance(accent, c) >= 0.15 and eco == "#22AC38":
            eco = c

    archetype = archetype_override or recommend_archetype(f"{company} {raw_title} {slogan}")
    kit = make_default_kit(
        company=company,
        product="",
        archetype=archetype,
        primary=primary,
        secondary=secondary,
        accent=accent,
        eco=eco,
        logo_light=logo_light_path,
        logo_dark=logo_dark_path,
        website=url,
        slogan=slogan,
    )
    kit["extractedColors"] = chromatic_ranked[:8]
    return kit


def extract_from_pptx(pptx_path: Path, dest_dir: Path, *, company_override: str = "", archetype_override: str = "") -> dict[str, Any]:
    """Reverse-extract brand colors, fonts, and slideMaster/slideLayout logos from an existing .pptx template."""
    if not pptx_path.is_file():
        raise FileNotFoundError(f"Template PPTX not found: {pptx_path}")
    dest_dir.mkdir(parents=True, exist_ok=True)
    colors: dict[str, str] = {}
    major_font = ""
    minor_font = ""
    logo_path = ""

    with zipfile.ZipFile(pptx_path, "r") as zf:
        names = set(zf.namelist())
        if "ppt/theme/theme1.xml" in names:
            root = ET.fromstring(zf.read("ppt/theme/theme1.xml"))
            clr = root.find(f".//{{{A_NS}}}clrScheme")
            if clr is not None:
                for slot in ("dk1", "lt1", "dk2", "lt2", "accent1", "accent2", "accent3", "accent4"):
                    node = clr.find(f"{{{A_NS}}}{slot}")
                    if node is not None:
                        srgb = node.find(f"{{{A_NS}}}srgbClr")
                        sysclr = node.find(f"{{{A_NS}}}sysClr")
                        val = srgb.attrib.get("val") if srgb is not None else (sysclr.attrib.get("lastClr") if sysclr is not None else None)
                        if val and len(val) == 6:
                            colors[slot] = "#" + val.upper()
            fscheme = root.find(f".//{{{A_NS}}}fontScheme")
            if fscheme is not None:
                maj = fscheme.find(f"{{{A_NS}}}majorFont/{{{A_NS}}}ea")
                if maj is None or not maj.attrib.get("typeface"):
                    maj = fscheme.find(f"{{{A_NS}}}majorFont/{{{A_NS}}}latin")
                minf = fscheme.find(f"{{{A_NS}}}minorFont/{{{A_NS}}}ea")
                if minf is None or not minf.attrib.get("typeface"):
                    minf = fscheme.find(f"{{{A_NS}}}minorFont/{{{A_NS}}}latin")
                major_font = maj.attrib.get("typeface", "") if maj is not None else ""
                minor_font = minf.attrib.get("typeface", "") if minf is not None else ""

        # Look for images linked from slideMasters or slideLayouts (most likely corporate Logo!)
        master_media: list[str] = []
        for rel_name in sorted(n for n in names if (n.startswith("ppt/slideMasters/_rels/") or n.startswith("ppt/slideLayouts/_rels/")) and n.endswith(".rels")):
            rroot = ET.fromstring(zf.read(rel_name))
            for rel in rroot.iter(f"{{{PKG_REL_NS}}}Relationship"):
                tgt = rel.attrib.get("Target", "")
                if "/media/" in tgt or tgt.startswith("../media/"):
                    norm = os.path.normpath(str(Path(rel_name).parent.parent / tgt))
                    if norm in names and Path(norm).suffix.lower() in {".png", ".svg", ".jpg", ".jpeg", ".webp"}:
                        if norm not in master_media:
                            master_media.append(norm)
        if not master_media:
            master_media = sorted(n for n in names if n.startswith("ppt/media/") and Path(n).suffix.lower() in {".png", ".svg", ".webp"})

        # Pick smallest reasonable non-tiny image (logos are usually compact PNG/SVG, not 2MB photo backdrops)
        scored_media = []
        for m in master_media:
            sz = zf.getinfo(m).file_size
            if 200 <= sz <= 500_000:
                scored_media.append((sz, m))
        scored_media.sort()
        if scored_media:
            best_m = scored_media[0][1]
            out_logo = dest_dir / ("logo" + Path(best_m).suffix.lower())
            out_logo.write_bytes(zf.read(best_m))
            logo_path = str(out_logo.resolve())

    company = company_override or pptx_path.stem
    primary = colors.get("accent1", "#0058A7")
    secondary = colors.get("accent2", primary)
    accent = colors.get("accent3", "#EB6100")
    eco = colors.get("accent4", "#22AC38")
    archetype = archetype_override or recommend_archetype(company)

    kit = make_default_kit(
        company=company,
        archetype=archetype,
        primary=primary,
        secondary=secondary,
        accent=accent,
        eco=eco,
        logo_dark=logo_path,
    )
    if major_font:
        kit["typography"]["display"] = f'"{major_font}", {kit["typography"]["display"]}'
    if minor_font:
        kit["typography"]["body"] = f'"{minor_font}", {kit["typography"]["body"]}'
    kit["sourceTemplate"] = str(pptx_path)
    return kit


def load_kit(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"Brand kit not found: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or "colors" not in data:
        raise ValueError(f"Invalid brand-kit JSON: {path}")
    return data


def render_brand_css(kit: dict[str, Any]) -> str:
    """Emit archetype-specific Enterprise Slide Master CSS (5 distinct interior grammars!)."""
    c = kit["colors"]
    arch = kit.get("archetype", "telecom-architect")
    meta = ENTERPRISE_ARCHETYPES.get(arch, ENTERPRISE_ARCHETYPES["telecom-architect"])
    primary = c.get("primary", "#0058A7")
    secondary = c.get("secondary", "#147BD1")
    accent = c.get("accent", "#EB6100")
    eco = c.get("eco", "#22AC38")
    radius = kit.get("master", {}).get("cardRadius", meta["cardRadius"])
    f_disp = kit.get("typography", {}).get("display", meta["fontDisplay"])
    f_body = kit.get("typography", {}).get("body", meta["fontBody"])

    # Archetype-specific header styling so each enterprise industry looks genuinely distinct
    if arch == "consulting-executive":
        header_css = """
.ent-master-header {
  height: 58px; display: flex; align-items: center; justify-content: space-between;
  padding: 0 64px; border-top: 4px solid var(--brand-primary);
  border-bottom: 1.5px solid var(--brand-text); background: #FFFFFF;
}
.ent-header-tab { display: none; }
.ent-running-title { font-family: var(--brand-font-display); font-size: 15px; font-weight: 700; letter-spacing: 0.06em; color: var(--brand-primary); }"""
    elif arch == "industrial-precision":
        header_css = """
.ent-master-header {
  height: 58px; display: flex; align-items: center; justify-content: space-between;
  padding: 0 56px; background: #141923; color: #F1F5F9;
  border-bottom: 2px solid var(--brand-accent);
}
.ent-header-tab { width: 10px; height: 22px; background: var(--brand-accent); }
.ent-running-title { font-size: 14px; font-weight: 700; letter-spacing: 0.14em; color: #CBD5E1; text-transform: uppercase; }"""
    elif arch == "gov-dignified":
        header_css = """
.ent-master-header {
  height: 66px; display: flex; align-items: center; justify-content: space-between;
  padding: 0 60px; background: linear-gradient(90deg, var(--brand-primary) 0%, var(--brand-secondary) 100%);
  color: #FFFFFF; border-bottom: 3px solid #D4A359;
}
.ent-header-tab { display: none; }
.ent-running-title { font-family: var(--brand-font-display); font-size: 18px; font-weight: 700; letter-spacing: 0.08em; color: #FFFFFF; }"""
    elif arch == "light-tech-wave":
        header_css = """
.ent-master-header {
  height: 62px; display: flex; align-items: center; justify-content: space-between;
  padding: 0 56px 0 0; border-bottom: 1px solid var(--brand-border);
  background: linear-gradient(90deg, rgba(47,107,255,0.06) 0%, rgba(255,255,255,0) 45%);
}
.ent-header-tab { width: 34px; height: 100%; background: linear-gradient(135deg, var(--brand-primary), var(--brand-secondary)); clip-path: polygon(0 0, 100% 0, 62% 100%, 0 100%); }
.ent-running-title { font-size: 16px; font-weight: 600; color: var(--brand-muted); }"""
    else:  # telecom-architect
        header_css = """
.ent-master-header {
  height: 60px; display: flex; align-items: center; justify-content: space-between;
  padding: 0 56px; background: #FFFFFF;
  border-top: 4px solid var(--brand-primary);
  border-bottom: 1px solid var(--brand-border);
  box-shadow: inset 0 3px 0 0 rgba(255,255,255,0), 0 1px 0 0 rgba(0,88,167,0.06);
}
.ent-header-tab { width: 6px; height: 22px; background: linear-gradient(180deg, var(--brand-primary) 0%, var(--brand-accent) 100%); border-radius: 1px; }
.ent-running-title { font-size: 15.5px; font-weight: 700; color: var(--brand-text); letter-spacing: 0.03em; }"""

    return f"""/* Generated by brand_kit.py — Archetype: {arch} ({meta['name']}) */
:root {{
  --brand-primary: {primary};
  --brand-secondary: {secondary};
  --brand-accent: {accent};
  --brand-eco: {eco};
  --brand-bg: {c.get("contentBg", "#FFFFFF")};
  --brand-surface: {c.get("surfaceSoft", "#F6F9FC")};
  --brand-tint: {c.get("surfaceTint", "#EDF4FC")};
  --brand-text: {c.get("text", "#1C2434")};
  --brand-muted: {c.get("textMuted", "#5A657A")};
  --brand-border: {c.get("border", "#D9E4F2")};
  --brand-radius: {radius};
  --brand-font-display: {f_disp};
  --brand-font-body: {f_body};
}}
{header_css}
.ent-header-left {{ display: flex; align-items: center; gap: 14px; height: 100%; }}
.ent-logo-lockup {{ display: inline-flex; align-items: center; gap: 12px; font-weight: 700; }}
.ent-logo-sep {{ width: 1px; height: 18px; background: currentColor; opacity: 0.35; }}
.ent-master-footer {{
  height: 44px; padding: 0 56px; display: flex; align-items: center; justify-content: space-between;
  font-size: 13px; color: var(--brand-muted); border-top: 1px solid var(--brand-border);
}}
"""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Enterprise Brand Kit, Live Website/PPTX VI Extractor & 5-Archetype Master Engine")
    ap.add_argument("--list-archetypes", action="store_true", help="List the 5 distinct Enterprise Master Archetypes")
    ap.add_argument("--list-brands", action="store_true", help="List locally saved private Brand Kits")
    ap.add_argument("--from-url", default=None, help="Extract official logos & brand colors from a company website URL")
    ap.add_argument("--from-pptx", type=Path, default=None, help="Reverse-extract colors, fonts & master logo from a .pptx template")
    ap.add_argument("--save", default=None, metavar="SLUG", help="Save extracted/created brand kit into private local registry (~/.agent-skills/data/ppt-authoring/brands/<slug>)")
    ap.add_argument("--init", type=Path, default=None, help="Create a starter brand-kit.json at explicit path")
    ap.add_argument("--archetype", choices=tuple(ENTERPRISE_ARCHETYPES), default="", help="Override enterprise master archetype")
    ap.add_argument("--company", default="", help="Company / brand name")
    ap.add_argument("--product", default="", help="Optional sub-brand / product line")
    ap.add_argument("--brand", default="#0058A7", help="Primary brand hex color (for --init)")
    ap.add_argument("--secondary", default="#147BD1", help="Secondary brand hex color (for --init)")
    ap.add_argument("--accent", default="#EB6100", help="Accent highlight hex color (for --init)")
    ap.add_argument("--logo-light", default="", help="Logo path/URI for dark/gradient cover")
    ap.add_argument("--logo-dark", default="", help="Logo path/URI for light interior slides")
    ap.add_argument("--watermark", default="", help="Optional subtle watermark text")
    ap.add_argument("--emit-css", type=Path, default=None, help="Read brand-kit.json and emit archetype master CSS")
    ap.add_argument("--inspect", type=Path, default=None, help="Inspect a brand-kit.json")
    ap.add_argument("-o", "--output", type=Path, default=None, help="Output file for --emit-css")
    args = ap.parse_args(argv)

    try:
        if args.list_archetypes:
            for k, v in ENTERPRISE_ARCHETYPES.items():
                print(f"  - {k:22s} | {v['name']:18s} | {v['desc']}")
            return 0

        if args.list_brands:
            bdir = default_brands_dir()
            if not bdir.is_dir():
                print("(no local brand kits saved yet)")
                return 0
            kits = sorted(bdir.glob("*/brand-kit.json"))
            for kp in kits:
                d = load_kit(kp)
                print(f"  - {kp.parent.name:18s} | {d.get('company',''):14s} | {d.get('archetype',''):20s} | primary={d['colors'].get('primary')}")
            if not kits:
                print("(no local brand kits saved yet)")
            return 0

        if args.from_url:
            slug = re.sub(r"[^a-z0-9_-]+", "-", (args.save or urllib.parse.urlparse(args.from_url if "://" in args.from_url else "https://" + args.from_url).netloc).lower()).strip("-") or "brand"
            dest = (default_brands_dir() / slug) if args.save else Path.cwd() / f".brand-{slug}"
            kit = extract_from_url(args.from_url, dest, company_override=args.company, archetype_override=args.archetype)
            kit_path = dest / "brand-kit.json"
            kit_path.write_text(json.dumps(kit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(f"✓ extracted from website -> {kit_path}")
            print(f"  company={kit['company']} | archetype={kit['archetype']} | primary={kit['colors']['primary']} | accent={kit['colors']['accent']}")
            print(f"  logos: dark={kit['logos']['primaryDark'] or '(none)'} | light={kit['logos']['primaryLight'] or '(none)'}")
            return 0

        if args.from_pptx:
            slug = re.sub(r"[^a-z0-9_-]+", "-", (args.save or args.from_pptx.stem).lower()).strip("-") or "brand"
            dest = (default_brands_dir() / slug) if args.save else args.from_pptx.parent / f".brand-{slug}"
            kit = extract_from_pptx(args.from_pptx, dest, company_override=args.company, archetype_override=args.archetype)
            kit_path = dest / "brand-kit.json"
            kit_path.write_text(json.dumps(kit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(f"✓ extracted from PPTX template -> {kit_path}")
            print(f"  company={kit['company']} | archetype={kit['archetype']} | primary={kit['colors']['primary']} | logo={kit['logos']['primaryDark'] or '(none)'}")
            return 0

        if args.init:
            arch = args.archetype or recommend_archetype(f"{args.company} {args.product}")
            kit = make_default_kit(
                company=args.company or "Enterprise Brand",
                product=args.product,
                archetype=arch,
                primary=args.brand,
                secondary=args.secondary,
                accent=args.accent,
                logo_light=args.logo_light,
                logo_dark=args.logo_dark,
                watermark=args.watermark,
            )
            args.init.parent.mkdir(parents=True, exist_ok=True)
            args.init.write_text(json.dumps(kit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(f"✓ brand-kit created ({arch}): {args.init}")
            return 0

        if args.emit_css:
            kit = load_kit(args.emit_css)
            css = render_brand_css(kit)
            if args.output:
                args.output.parent.mkdir(parents=True, exist_ok=True)
                args.output.write_text(css, encoding="utf-8")
                print(f"✓ enterprise master CSS written ({kit.get('archetype','default')}): {args.output}")
            else:
                print(css)
            return 0

        if args.inspect:
            print(json.dumps(load_kit(args.inspect), ensure_ascii=False, indent=2))
            return 0

        ap.print_help()
        return 2
    except Exception as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
