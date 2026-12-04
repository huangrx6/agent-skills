#!/usr/bin/env node
/**
 * pptx-studio Prototype + 12-Column Grid Builder (pptxgenjs)
 *
 * Reads locked `style.json` and slide definitions `content.json`, and builds a
 * `.pptx` presentation strictly via the 12 layout prototypes—no hardcoded per-slide
 * coordinates, no SlideMasters, no themes, no sections, no gradients, no title
 * underlines or decorative color bars.
 *
 * Usage:
 *   node scripts/build.js --style style.json --content content.json --out deck.pptx [--icon-cache .icon-cache]
 */
"use strict";

const fs = require("node:fs");
const path = require("node:path");
const { execFileSync } = require("node:child_process");
const PptxGenJS = require("pptxgenjs");

const HERE = __dirname;
const RENDER_ICON_MJS = path.join(HERE, "render_icon.mjs");

// ── CLI Parsing & Color Safety ────────────────────────────────────────────────

function parseArgs(argv) {
  const out = {};
  for (let i = 2; i < argv.length; i++) {
    if (argv[i].startsWith("--")) {
      out[argv[i].slice(2)] = argv[++i];
    }
  }
  return out;
}

function hex6(raw, fallback = "1F2937") {
  const cleaned = String(raw || "").trim().replace(/^#/, "");
  if (!/^[0-9a-fA-F]{6}$/.test(cleaned)) {
    if (raw) {
      throw new Error(`Invalid 6-digit hex color '${raw}' in style.json (no '#', no 8-digit RGBA).`);
    }
    return fallback;
  }
  return cleaned.toUpperCase();
}

// ── 12-Column Grid Helper ─────────────────────────────────────────────────────

function luminance(hex) {
  const n = parseInt(hex, 16);
  const r = (n >> 16) & 255;
  const g = (n >> 8) & 255;
  const b = n & 255;
  return 0.299 * r + 0.587 * g + 0.114 * b;
}

function onColor(bgHex, light = "FFFFFF", dark = "1F2937") {
  return luminance(bgHex) < 150 ? light : dark;
}

function resolveAsset(spec, baseDir) {
  if (!spec) return null;
  if (fs.existsSync(spec)) return path.resolve(spec);
  if (baseDir) {
    const rel = path.resolve(baseDir, spec);
    if (fs.existsSync(rel)) return rel;
  }
  return null;
}

function capped(arr, max, label, pageNum) {
  const list = Array.isArray(arr) ? arr : [];
  if (list.length > max) {
    throw new Error(`Slide ${pageNum} (${label}): ${list.length} items exceed max ${max}. Split into multiple slides.`);
  }
  return list;
}

class Grid {
  constructor(style) {
    const g = style.grid || {};
    this.width = (style.size && style.size.width) || 13.333;
    this.height = (style.size && style.size.height) || 7.5;
    this.cols = g.columns || 12;
    this.marginX = g.marginX ?? 0.6;
    this.marginTop = g.marginTop ?? 0.5;
    this.gutter = g.gutter ?? 0.3;
    this.contentW = this.width - this.marginX * 2;
    this.colW = (this.contentW - this.gutter * (this.cols - 1)) / this.cols;

    this.header = g.header || { y: 0.5, h: 1.0 };
    this.body = g.body || { y: 1.8, h: 4.8 };
    this.footer = g.footer || { y: 6.8, h: 0.3 };
  }

  /** Return { x, w } for 1-based startCol spanning spanCols columns. */
  span(startCol, spanCols) {
    const x = this.marginX + (startCol - 1) * (this.colW + this.gutter);
    const w = spanCols * this.colW + (spanCols - 1) * this.gutter;
    return { x: Number(x.toFixed(4)), w: Number(w.toFixed(4)) };
  }

  /** Split full content width into N equal columns separated by gutter. */
  equalColumns(n, gap = this.gutter) {
    const w = (this.contentW - gap * (n - 1)) / n;
    return Array.from({ length: n }, (_, i) => ({
      x: Number((this.marginX + i * (w + gap)).toFixed(4)),
      w: Number(w.toFixed(4)),
    }));
  }
}

// ── Icon & Image Helpers ──────────────────────────────────────────────────────

function ensureIconPng(iconSpec, colorHex, cacheDir) {
  if (!iconSpec) return null;
  // Direct image file path support
  if (fs.existsSync(iconSpec)) return path.resolve(iconSpec);
  const safeName = `${iconSpec.replace(/[^a-zA-Z0-9_-]/g, "_")}_${colorHex}.png`;
  const outPath = path.join(cacheDir, safeName);
  if (!fs.existsSync(outPath)) {
    fs.mkdirSync(cacheDir, { recursive: true });
    execFileSync(process.execPath, [
      RENDER_ICON_MJS,
      "--icon", iconSpec,
      "--color", colorHex,
      "--size", "256",
      "--out", outPath,
    ], { stdio: "pipe" });
  }
  return outPath;
}

function getImageDimensions(imgPath) {
  const buf = fs.readFileSync(imgPath);
  // PNG header: bytes 16..23
  if (buf.length >= 24 && buf[0] === 0x89 && buf[1] === 0x50 && buf[2] === 0x4E && buf[3] === 0x47) {
    return { width: buf.readUInt32BE(16), height: buf.readUInt32BE(20) };
  }
  // JPEG SOF0/SOF2 marker scan
  if (buf.length >= 4 && buf[0] === 0xFF && buf[1] === 0xD8) {
    let i = 2;
    while (i + 9 < buf.length) {
      if (buf[i] !== 0xFF) break;
      const marker = buf[i + 1];
      const len = buf.readUInt16BE(i + 2);
      if (marker === 0xC0 || marker === 0xC2) {
        return { height: buf.readUInt16BE(i + 5), width: buf.readUInt16BE(i + 7) };
      }
      i += 2 + len;
    }
  }
  return null;
}

function fitRectPreserveRatio(box, imgPath) {
  const dims = getImageDimensions(imgPath);
  if (!dims || !dims.width || !dims.height) return box;
  const origRatio = dims.width / dims.height;
  const boxRatio = box.w / box.h;
  let w = box.w;
  let h = box.h;
  if (origRatio > boxRatio) {
    h = w / origRatio;
  } else {
    w = h * origRatio;
  }
  return {
    x: Number((box.x + (box.w - w) / 2).toFixed(4)),
    y: Number((box.y + (box.h - h) / 2).toFixed(4)),
    w: Number(w.toFixed(4)),
    h: Number(h.toFixed(4)),
  };
}

// ── Shared Primitives (Strict Rules: isTextBox, margin:0, no gradients/bars) ──

function createHelpers(pptx, style, grid, iconCache) {
  const C = {
    bg: hex6(style.colors.bg, "FFFFFF"),
    surface: hex6(style.colors.surface, "F4F6F9"),
    border: hex6(style.colors.border, "DCE3EC"),
    text: hex6(style.colors.text, "1F2937"),
    muted: hex6(style.colors.muted, "64748B"),
    primary: hex6(style.colors.primary, "1B365D"),
    secondary: hex6(style.colors.secondary, "3B6EA5"),
    accent: hex6(style.colors.accent, "D97706"),
  };
  C.onPrimary = onColor(C.primary);
  C.onPrimaryMuted = onColor(C.primary, "DCE3EC", C.muted);
  const F = {
    title: (style.fonts && (style.fonts.title || style.fonts.zh)) || "Microsoft YaHei",
    body: (style.fonts && (style.fonts.body || style.fonts.zh)) || "Microsoft YaHei",
  };
  const R = {
    titleAlign: (style.rules && style.rules.titleAlign) || "left",
    titleSize: Math.max(36, (style.rules && style.rules.titleSize) || 36),
    coverTitleSize: Math.max(44, (style.rules && style.rules.coverTitleSize) || 44),
    bodySize: Math.max(14, (style.rules && style.rules.bodySize) || 15),
    captionSize: Math.max(10, (style.rules && style.rules.captionSize) || 11),
    cardRadius: (style.rules && style.rules.cardRadius) ?? 0.12,
  };

  function newSlide(bgHex = C.bg) {
    const slide = pptx.addSlide();
    slide.background = { color: bgHex };
    return slide;
  }

  function addHeader(slide, titleText) {
    const full = grid.span(1, grid.cols);
    slide.addText(titleText || "", {
      objectName: "slide-title",
      isTextBox: true,
      x: full.x,
      y: grid.header.y,
      w: full.w,
      h: grid.header.h,
      fontFace: F.title,
      fontSize: R.titleSize,
      bold: true,
      color: C.primary,
      align: R.titleAlign,
      valign: "middle",
      margin: 0,
    });
  }

  function addFooter(slide, source, pageNum, totalPages, opts = {}) {
    const ink = opts.color || C.muted;
    const left = grid.span(1, 9);
    const right = grid.span(10, 3);
    if (source) {
      slide.addText(`来源：${source}`, {
        objectName: "footer-source",
        isTextBox: true,
        x: left.x,
        y: grid.footer.y,
        w: left.w,
        h: grid.footer.h,
        fontFace: F.body,
        fontSize: R.captionSize,
        color: ink,
        align: "left",
        valign: "middle",
        margin: 0,
      });
    }
    slide.addText(`${pageNum} / ${totalPages}`, {
      objectName: "footer-page",
      isTextBox: true,
      x: right.x,
      y: grid.footer.y,
      w: right.w,
      h: grid.footer.h,
      fontFace: F.body,
      fontSize: R.captionSize,
      color: ink,
      align: "right",
      valign: "middle",
      margin: 0,
    });
  }

  function addCard(slide, box, { fill = C.surface, lineColor = C.border, name = "card" } = {}) {
    slide.addShape(pptx.ShapeType.roundRect, {
      objectName: name,
      x: box.x,
      y: box.y,
      w: box.w,
      h: box.h,
      rectRadius: R.cardRadius,
      fill: { color: fill },
      line: { color: lineColor, width: 1 },
    });
  }

  /** Render subtle style motif badge (circle icon holder or numbered dot). */
  function addIconBadge(slide, x, y, size, iconSpec, badgeFill = C.primary, iconColor = "FFFFFF", labelText = "") {
    slide.addShape(pptx.ShapeType.ellipse, {
      objectName: "motif-badge",
      x,
      y,
      w: size,
      h: size,
      fill: { color: badgeFill },
      line: { color: badgeFill, width: 0 },
    });
    if (iconSpec) {
      const pngPath = ensureIconPng(iconSpec, iconColor, iconCache);
      if (pngPath) {
        const pad = size * 0.22;
        slide.addImage({
          path: pngPath,
          objectName: "motif-icon",
          x: x + pad,
          y: y + pad,
          w: size - pad * 2,
          h: size - pad * 2,
        });
        return;
      }
    }
    if (labelText) {
      slide.addText(String(labelText), {
        objectName: "badge-label",
        isTextBox: true,
        x,
        y,
        w: size,
        h: size,
        fontFace: F.title,
        fontSize: Math.max(12, Math.round(size * 26)),
        bold: true,
        color: iconColor,
        align: "center",
        valign: "middle",
        margin: 0,
      });
    }
  }

  function addBullets(slide, items, box, { fontSize = R.bodySize, color = C.text, name = "bullets" } = {}) {
    const limited = capped(items || [], 6, name, "?");
    const runs = limited.map((line) => ({
      text: String(line),
      options: {
        bullet: true,
        fontFace: F.body,
        fontSize,
        color,
        paraSpaceAfter: 10,
        breakLine: true,
      },
    }));
    slide.addText(runs, {
      objectName: name,
      isTextBox: true,
      x: box.x,
      y: box.y,
      w: box.w,
      h: box.h,
      align: "left",
      valign: "top",
      margin: 0,
    });
  }

  return { C, F, R, newSlide, addHeader, addFooter, addCard, addIconBadge, addBullets };
}

// ── 12 Layout Prototypes ──────────────────────────────────────────────────────

const PROTOTYPES = {
  cover(h, grid, slots, meta) {
    const slide = h.newSlide(h.C.bg);
    const hasImg = slots.image && fs.existsSync(slots.image);
    const textCol = hasImg ? grid.span(1, 7) : grid.span(1, 9);

    if (slots.eyebrow) {
      slide.addText(slots.eyebrow, {
        objectName: "cover-eyebrow",
        isTextBox: true,
        x: textCol.x,
        y: 1.5,
        w: textCol.w,
        h: 0.45,
        fontFace: h.F.body,
        fontSize: Math.max(14, h.R.bodySize),
        bold: true,
        color: h.C.accent,
        charSpacing: 1.5,
        align: "left",
        valign: "middle",
        margin: 0,
      });
    }

    slide.addText(slots.title || "演示文稿标题", {
      objectName: "cover-title",
      isTextBox: true,
      x: textCol.x,
      y: 2.1,
      w: textCol.w,
      h: 2.1,
      fontFace: h.F.title,
      fontSize: h.R.coverTitleSize,
      bold: true,
      color: h.C.primary,
      align: "left",
      valign: "middle",
      margin: 0,
    });

    if (slots.subtitle) {
      slide.addText(slots.subtitle, {
        objectName: "cover-subtitle",
        isTextBox: true,
        x: textCol.x,
        y: 4.45,
        w: textCol.w,
        h: 0.9,
        fontFace: h.F.body,
        fontSize: 20,
        color: h.C.muted,
        align: "left",
        valign: "top",
        margin: 0,
      });
    }

    if (slots.meta) {
      slide.addText(slots.meta, {
        objectName: "cover-meta",
        isTextBox: true,
        x: textCol.x,
        y: 5.85,
        w: textCol.w,
        h: 0.5,
        fontFace: h.F.body,
        fontSize: 14,
        color: h.C.muted,
        align: "left",
        valign: "middle",
        margin: 0,
      });
    }

    if (hasImg) {
      const imgCol = grid.span(8, 5);
      const fit = fitRectPreserveRatio({ x: imgCol.x, y: 1.2, w: imgCol.w, h: 5.1 }, slots.image);
      slide.addImage({ path: path.resolve(slots.image), ...fit });
    } else {
      // Visual motif on right side: geometric layered circles (no gradients, solid fills)
      const motifCol = grid.span(10, 3);
      slide.addShape(meta.pptx.ShapeType.ellipse, {
        objectName: "cover-motif-outer",
        x: motifCol.x + 0.1,
        y: 2.0,
        w: 2.8,
        h: 2.8,
        fill: { color: h.C.surface },
        line: { color: h.C.border, width: 1.5 },
      });
      slide.addShape(meta.pptx.ShapeType.ellipse, {
        objectName: "cover-motif-inner",
        x: motifCol.x + 0.75,
        y: 2.65,
        w: 1.5,
        h: 1.5,
        fill: { color: h.C.primary },
        line: { color: h.C.primary, width: 0 },
      });
      slide.addShape(meta.pptx.ShapeType.ellipse, {
        objectName: "cover-motif-dot",
        x: motifCol.x + 2.2,
        y: 1.1,
        w: 0.55,
        h: 0.55,
        fill: { color: h.C.accent },
        line: { color: h.C.accent, width: 0 },
      });
    }
    return slide;
  },

  section(h, grid, slots, meta) {
    const slide = h.newSlide(h.C.primary);
    const numCol = grid.span(1, 3);
    const txtCol = grid.span(4, 9);

    slide.addText(String(slots.number || "01"), {
      objectName: "section-number",
      isTextBox: true,
      x: numCol.x,
      y: 2.3,
      w: numCol.w,
      h: 1.6,
      fontFace: h.F.title,
      fontSize: 72,
      bold: true,
      color: h.C.accent,
      align: "left",
      valign: "middle",
      margin: 0,
    });

    slide.addText(slots.title || "章节标题", {
      objectName: "section-title",
      isTextBox: true,
      x: txtCol.x,
      y: 2.3,
      w: txtCol.w,
      h: 1.5,
      fontFace: h.F.title,
      fontSize: 42,
      bold: true,
      color: h.C.onPrimary,
      align: "left",
      valign: "middle",
      margin: 0,
    });

    if (slots.subtitle) {
      slide.addText(slots.subtitle, {
        objectName: "section-subtitle",
        isTextBox: true,
        x: txtCol.x,
        y: 4.1,
        w: txtCol.w,
        h: 1.0,
        fontFace: h.F.body,
        fontSize: 18,
        color: h.C.onPrimaryMuted,
        align: "left",
        valign: "top",
        margin: 0,
      });
    }
    h.addFooter(slide, "", meta.pageNum, meta.totalPages, { color: h.C.onPrimaryMuted });
    return slide;
  },

  statement(h, grid, slots, meta) {
    const slide = h.newSlide(h.C.bg);
    if (slots.title) h.addHeader(slide, slots.title);
    const box = grid.span(1, 12);
    const card = { x: box.x, y: grid.body.y + 0.2, w: box.w, h: grid.body.h - 0.5 };
    h.addCard(slide, card, { fill: h.C.surface, lineColor: h.C.border, name: "statement-card" });

    slide.addText(slots.statement || "", {
      objectName: slots.title ? "statement-main" : "statement-title",
      isTextBox: true,
      x: card.x + 0.6,
      y: card.y + 0.6,
      w: card.w - 1.2,
      h: 2.2,
      fontFace: h.F.title,
      fontSize: 36,
      bold: true,
      color: h.C.primary,
      align: "center",
      valign: "middle",
      margin: 0,
    });

    if (slots.supporting) {
      slide.addText(slots.supporting, {
        objectName: "statement-supporting",
        isTextBox: true,
        x: card.x + 0.8,
        y: card.y + 3.0,
        w: card.w - 1.6,
        h: 1.0,
        fontFace: h.F.body,
        fontSize: 17,
        color: h.C.muted,
        align: "center",
        valign: "top",
        margin: 0,
      });
    }
    h.addFooter(slide, slots.source, meta.pageNum, meta.totalPages);
    return slide;
  },

  points(h, grid, slots, meta) {
    const slide = h.newSlide(h.C.bg);
    h.addHeader(slide, slots.title);
    const items = capped(slots.items, 4, "points", meta.pageNum);
    const n = Math.max(1, items.length);
    const cols = grid.equalColumns(n, 0.35);

    cols.forEach((col, idx) => {
      const it = items[idx];
      const card = { x: col.x, y: grid.body.y, w: col.w, h: grid.body.h };
      h.addCard(slide, card, { name: `point-card-${idx + 1}` });

      const badgeColor = idx === 0 ? h.C.primary : (idx === n - 1 ? h.C.accent : h.C.secondary);
      h.addIconBadge(slide, card.x + 0.3, card.y + 0.32, 0.56, it.icon, badgeColor, "FFFFFF", `0${idx + 1}`);

      slide.addText(it.heading || "", {
        objectName: `point-head-${idx + 1}`,
        isTextBox: true,
        x: card.x + 0.3,
        y: card.y + 1.12,
        w: card.w - 0.6,
        h: 0.72,
        fontFace: h.F.title,
        fontSize: 20,
        bold: true,
        color: h.C.primary,
        align: "left",
        valign: "top",
        margin: 0,
      });

      slide.addText(it.body || "", {
        objectName: `point-body-${idx + 1}`,
        isTextBox: true,
        x: card.x + 0.3,
        y: card.y + 1.98,
        w: card.w - 0.6,
        h: card.h - 2.28,
        fontFace: h.F.body,
        fontSize: h.R.bodySize,
        color: h.C.text,
        align: "left",
        valign: "top",
        margin: 0,
      });
    });

    h.addFooter(slide, slots.source, meta.pageNum, meta.totalPages);
    return slide;
  },

  split(h, grid, slots, meta) {
    const slide = h.newSlide(h.C.bg);
    h.addHeader(slide, slots.title);
    const imgRight = (slots.imageSide || "right") !== "left";
    const textCol = imgRight ? grid.span(1, 6) : grid.span(7, 6);
    const visCol = imgRight ? grid.span(7, 6) : grid.span(1, 6);

    const textCard = { x: textCol.x, y: grid.body.y, w: textCol.w, h: grid.body.h };
    h.addCard(slide, textCard, { name: "split-text-card" });

    let cursorY = textCard.y + 0.35;
    if (slots.heading) {
      slide.addText(slots.heading, {
        objectName: "split-heading",
        isTextBox: true,
        x: textCard.x + 0.35,
        y: cursorY,
        w: textCard.w - 0.7,
        h: 0.6,
        fontFace: h.F.title,
        fontSize: 22,
        bold: true,
        color: h.C.primary,
        align: "left",
        valign: "top",
        margin: 0,
      });
      cursorY += 0.75;
    }

    const contentBox = {
      x: textCard.x + 0.35,
      y: cursorY,
      w: textCard.w - 0.7,
      h: textCard.y + textCard.h - cursorY - 0.3,
    };
    if (Array.isArray(slots.bullets) && slots.bullets.length) {
      h.addBullets(slide, slots.bullets, contentBox, { name: "split-bullets" });
    } else {
      slide.addText(slots.body || "", {
        objectName: "split-body",
        isTextBox: true,
        ...contentBox,
        fontFace: h.F.body,
        fontSize: h.R.bodySize,
        color: h.C.text,
        align: "left",
        valign: "top",
        margin: 0,
      });
    }

    const visBox = { x: visCol.x, y: grid.body.y, w: visCol.w, h: grid.body.h };
    if (slots.image && fs.existsSync(slots.image)) {
      const fit = fitRectPreserveRatio(visBox, slots.image);
      slide.addImage({ path: path.resolve(slots.image), ...fit });
    } else {
      h.addCard(slide, visBox, { fill: h.C.surface, lineColor: h.C.secondary, name: "split-visual-card" });
      if (slots.icon) {
        h.addIconBadge(slide, visBox.x + (visBox.w - 0.9) / 2, visBox.y + 1.1, 0.9, slots.icon, h.C.primary, "FFFFFF");
      }
      slide.addText(slots.visualNote || "图示区域", {
        objectName: "split-visual-note",
        isTextBox: true,
        x: visBox.x + 0.4,
        y: visBox.y + 2.3,
        w: visBox.w - 0.8,
        h: 1.6,
        fontFace: h.F.body,
        fontSize: 16,
        color: h.C.muted,
        align: "center",
        valign: "top",
        margin: 0,
      });
    }

    h.addFooter(slide, slots.source, meta.pageNum, meta.totalPages);
    return slide;
  },

  stats(h, grid, slots, meta) {
    const slide = h.newSlide(h.C.bg);
    h.addHeader(slide, slots.title);
    const metrics = capped(slots.metrics, 4, "stats", meta.pageNum);
    const n = Math.max(1, metrics.length);
    const cols = grid.equalColumns(n, 0.35);

    cols.forEach((col, idx) => {
      const m = metrics[idx];
      const card = { x: col.x, y: grid.body.y + 0.15, w: col.w, h: grid.body.h - 0.3 };
      h.addCard(slide, card, { name: `stat-card-${idx + 1}` });

      if (m.icon) {
        h.addIconBadge(slide, card.x + 0.3, card.y + 0.3, 0.5, m.icon, h.C.secondary, "FFFFFF");
      }

      slide.addText(String(m.value ?? ""), {
        objectName: `stat-value-${idx + 1}`,
        isTextBox: true,
        x: card.x + 0.3,
        y: card.y + 1.05,
        w: card.w - 0.6,
        h: 1.1,
        fontFace: h.F.title,
        fontSize: n >= 4 ? 38 : 46,
        bold: true,
        color: idx === 0 ? h.C.accent : h.C.primary,
        align: "left",
        valign: "middle",
        margin: 0,
      });

      slide.addText(m.label || "", {
        objectName: `stat-label-${idx + 1}`,
        isTextBox: true,
        x: card.x + 0.3,
        y: card.y + 2.3,
        w: card.w - 0.6,
        h: 0.65,
        fontFace: h.F.title,
        fontSize: 18,
        bold: true,
        color: h.C.text,
        align: "left",
        valign: "top",
        margin: 0,
      });

      if (m.detail) {
        slide.addText(m.detail, {
          objectName: `stat-detail-${idx + 1}`,
          isTextBox: true,
          x: card.x + 0.3,
          y: card.y + 3.05,
          w: card.w - 0.6,
          h: card.h - 3.3,
          fontFace: h.F.body,
          fontSize: 14,
          color: h.C.muted,
          align: "left",
          valign: "top",
          margin: 0,
        });
      }
    });

    h.addFooter(slide, slots.source, meta.pageNum, meta.totalPages);
    return slide;
  },

  chart(h, grid, slots, meta) {
    const slide = h.newSlide(h.C.bg);
    h.addHeader(slide, slots.title);
    const hasNotes = Array.isArray(slots.takeaways) && slots.takeaways.length > 0;
    const chartCol = hasNotes ? grid.span(1, 8) : grid.span(1, 12);

    const typeMap = {
      bar: meta.pptx.ChartType.bar,
      col: meta.pptx.ChartType.bar,
      line: meta.pptx.ChartType.line,
      pie: meta.pptx.ChartType.pie,
      doughnut: meta.pptx.ChartType.doughnut,
    };
    const chartType = typeMap[slots.chartType || "col"] || meta.pptx.ChartType.bar;
    const chartData = (slots.series || []).map((s) => ({
      name: s.name || "Series",
      labels: slots.categories || [],
      values: s.values || [],
    }));

    const isStacked = Boolean(slots.stacked);
    const opts = {
      x: chartCol.x,
      y: grid.body.y,
      w: chartCol.w,
      h: grid.body.h,
      chartColors: [h.C.primary, h.C.secondary, h.C.accent, h.C.muted],
      showLegend: chartData.length > 1 || slots.chartType === "pie" || slots.chartType === "doughnut",
      legendPos: "b",
      showValue: true,
      // Section 12 rule: stacked bar NEVER uses outEnd
      dataLabelPosition: isStacked ? "ctr" : (chartType === meta.pptx.ChartType.bar ? "outEnd" : "t"),
      dataLabelFontFace: h.F.body,
      dataLabelFontSize: 11,
      catAxisLabelFontFace: h.F.body,
      catAxisLabelFontSize: 12,
      valAxisLabelFontFace: h.F.body,
      valAxisLabelFontSize: 12,
    };
    if (chartType === meta.pptx.ChartType.bar) {
      opts.barDir = slots.chartType === "bar" ? "bar" : "col";
      if (isStacked) opts.barGrouping = "stacked";
    }

    slide.addChart(chartType, chartData, opts);

    if (hasNotes) {
      const noteCol = grid.span(9, 4);
      const card = { x: noteCol.x, y: grid.body.y, w: noteCol.w, h: grid.body.h };
      h.addCard(slide, card, { name: "chart-notes-card" });
      slide.addText(slots.takeawayTitle || "关键洞察", {
        objectName: "chart-notes-head",
        isTextBox: true,
        x: card.x + 0.3,
        y: card.y + 0.3,
        w: card.w - 0.6,
        h: 0.55,
        fontFace: h.F.title,
        fontSize: 19,
        bold: true,
        color: h.C.primary,
        align: "left",
        valign: "top",
        margin: 0,
      });
      h.addBullets(slide, slots.takeaways, {
        x: card.x + 0.3,
        y: card.y + 1.0,
        w: card.w - 0.6,
        h: card.h - 1.3,
      }, { name: "chart-notes-bullets" });
    }

    h.addFooter(slide, slots.source, meta.pageNum, meta.totalPages);
    return slide;
  },

  compare(h, grid, slots, meta) {
    const slide = h.newSlide(h.C.bg);
    h.addHeader(slide, slots.title);
    const colsData = capped(slots.columns, 3, "compare", meta.pageNum);
    if (colsData.length < 2) {
      throw new Error(`Slide ${meta.pageNum} (compare): need 2–3 columns.`);
    }
    const n = colsData.length;
    const cols = grid.equalColumns(n, 0.35);

    cols.forEach((col, idx) => {
      const c = colsData[idx] || {};
      const card = { x: col.x, y: grid.body.y, w: col.w, h: grid.body.h };
      const isHi = Boolean(c.highlight);
      h.addCard(slide, card, {
        fill: h.C.surface,
        lineColor: isHi ? h.C.accent : h.C.border,
        name: `compare-card-${idx + 1}`,
      });

      if (c.tag) {
        slide.addText(c.tag, {
          objectName: `compare-tag-${idx + 1}`,
          isTextBox: true,
          x: card.x + 0.32,
          y: card.y + 0.28,
          w: card.w - 0.64,
          h: 0.36,
          fontFace: h.F.body,
          fontSize: 12,
          bold: true,
          color: isHi ? h.C.accent : h.C.secondary,
          align: "left",
          valign: "middle",
          margin: 0,
        });
      }

      slide.addText(c.heading || "", {
        objectName: `compare-head-${idx + 1}`,
        isTextBox: true,
        x: card.x + 0.32,
        y: card.y + (c.tag ? 0.7 : 0.32),
        w: card.w - 0.64,
        h: 0.65,
        fontFace: h.F.title,
        fontSize: 22,
        bold: true,
        color: h.C.primary,
        align: "left",
        valign: "top",
        margin: 0,
      });

      const bodyY = card.y + (c.tag ? 1.5 : 1.15);
      h.addBullets(slide, c.points || [], {
        x: card.x + 0.32,
        y: bodyY,
        w: card.w - 0.64,
        h: card.y + card.h - bodyY - 0.3,
      }, { name: `compare-bullets-${idx + 1}` });
    });

    h.addFooter(slide, slots.source, meta.pageNum, meta.totalPages);
    return slide;
  },

  process(h, grid, slots, meta) {
    const slide = h.newSlide(h.C.bg);
    h.addHeader(slide, slots.title);
    const steps = capped(slots.steps, 6, "process", meta.pageNum);
    const n = Math.max(1, steps.length);
    const cols = grid.equalColumns(n, 0.32);

    cols.forEach((col, idx) => {
      const st = steps[idx];
      const card = { x: col.x, y: grid.body.y + 0.15, w: col.w, h: grid.body.h - 0.3 };
      h.addCard(slide, card, { name: `process-card-${idx + 1}` });

      const badgeColor = idx === n - 1 ? h.C.accent : (idx === 0 ? h.C.primary : h.C.secondary);
      h.addIconBadge(slide, card.x + 0.24, card.y + 0.28, 0.52, st.icon, badgeColor, "FFFFFF", st.step || `0${idx + 1}`);

      slide.addText(st.heading || "", {
        objectName: `process-head-${idx + 1}`,
        isTextBox: true,
        x: card.x + 0.24,
        y: card.y + 1.0,
        w: card.w - 0.48,
        h: 0.8,
        fontFace: h.F.title,
        fontSize: n >= 5 ? 16 : 19,
        bold: true,
        color: h.C.primary,
        align: "left",
        valign: "top",
        margin: 0,
      });

      slide.addText(st.detail || "", {
        objectName: `process-detail-${idx + 1}`,
        isTextBox: true,
        x: card.x + 0.24,
        y: card.y + 1.9,
        w: card.w - 0.48,
        h: card.h - 2.15,
        fontFace: h.F.body,
        fontSize: 14,
        color: h.C.text,
        align: "left",
        valign: "top",
        margin: 0,
      });
    });

    h.addFooter(slide, slots.source, meta.pageNum, meta.totalPages);
    return slide;
  },

  table(h, grid, slots, meta) {
    const slide = h.newSlide(h.C.bg);
    h.addHeader(slide, slots.title);
    const headers = slots.headers || [];
    const rows = slots.rows || [];
    if (rows.length > 8) {
      throw new Error(`Slide ${meta.pageNum} (table): ${rows.length} rows exceeds the 8-row limit. Split into multiple slides per Section 7.`);
    }

    const full = grid.span(1, grid.cols);
    const tableRows = [];
    if (headers.length) {
      tableRows.push(
        headers.map((text) => ({
          text: String(text),
          options: {
            bold: true,
            fontFace: h.F.title,
            fontSize: 14,
            color: h.C.onPrimary,
            fill: { color: h.C.primary },
            align: "left",
            valign: "middle",
          },
        }))
      );
    }
    rows.forEach((row, rIdx) => {
      const fillHex = rIdx % 2 === 1 ? h.C.surface : h.C.bg;
      tableRows.push(
        row.map((cell) => ({
          text: String(cell),
          options: {
            fontFace: h.F.body,
            fontSize: 14,
            color: h.C.text,
            fill: { color: fillHex },
            align: "left",
            valign: "middle",
          },
        }))
      );
    });

    const tableH = slots.note ? grid.body.h - 0.8 : grid.body.h;
    slide.addTable(tableRows, {
      x: full.x,
      y: grid.body.y,
      w: full.w,
      h: Math.min(tableH, (tableRows.length) * 0.55),
      border: { type: "solid", color: h.C.border, pt: 1 },
      margin: [0.06, 0.1, 0.06, 0.1],
    });

    if (slots.note) {
      slide.addText(slots.note, {
        objectName: "table-note",
        isTextBox: true,
        x: full.x,
        y: grid.body.y + tableH + 0.3,
        w: full.w,
        h: 0.45,
        fontFace: h.F.body,
        fontSize: 14,
        color: h.C.muted,
        align: "left",
        valign: "middle",
        margin: 0,
      });
    }

    h.addFooter(slide, slots.source, meta.pageNum, meta.totalPages);
    return slide;
  },

  quote(h, grid, slots, meta) {
    const slide = h.newSlide(h.C.bg);
    const col = grid.span(2, 10);

    slide.addText(`“${slots.quote || ""}”`, {
      objectName: "quote-title",
      isTextBox: true,
      x: col.x,
      y: 1.6,
      w: col.w,
      h: 3.1,
      fontFace: h.F.title,
      fontSize: 36,
      bold: true,
      color: h.C.primary,
      align: "center",
      valign: "middle",
      margin: 0,
    });

    const byline = [slots.author, slots.role].filter(Boolean).join(" · ");
    if (byline) {
      slide.addText(`— ${byline}`, {
        objectName: "quote-author",
        isTextBox: true,
        x: col.x,
        y: 5.05,
        w: col.w,
        h: 0.6,
        fontFace: h.F.body,
        fontSize: 18,
        color: h.C.muted,
        align: "center",
        valign: "top",
        margin: 0,
      });
    }

    h.addFooter(slide, slots.source, meta.pageNum, meta.totalPages);
    return slide;
  },

  closing(h, grid, slots, meta) {
    const slide = h.newSlide(h.C.primary);
    const left = grid.span(1, 7);
    const right = grid.span(8, 5);

    slide.addText(slots.title || "谢谢聆听", {
      objectName: "closing-title",
      isTextBox: true,
      x: left.x,
      y: 1.6,
      w: left.w,
      h: 1.4,
      fontFace: h.F.title,
      fontSize: 44,
      bold: true,
      color: h.C.onPrimary,
      align: "left",
      valign: "middle",
      margin: 0,
    });

    if (slots.subtitle) {
      slide.addText(slots.subtitle, {
        objectName: "closing-subtitle",
        isTextBox: true,
        x: left.x,
        y: 3.25,
        w: left.w,
        h: 1.0,
        fontFace: h.F.body,
        fontSize: 18,
        color: h.C.onPrimaryMuted,
        align: "left",
        valign: "top",
        margin: 0,
      });
    }

    if (slots.contact) {
      slide.addText(slots.contact, {
        objectName: "closing-contact",
        isTextBox: true,
        x: left.x,
        y: 5.4,
        w: left.w,
        h: 0.7,
        fontFace: h.F.body,
        fontSize: 15,
        color: h.C.onPrimaryMuted,
        align: "left",
        valign: "middle",
        margin: 0,
      });
    }

    if (Array.isArray(slots.nextSteps) && slots.nextSteps.length) {
      const card = { x: right.x, y: 1.6, w: right.w, h: 4.5 };
      h.addCard(slide, card, { fill: h.C.bg, lineColor: h.C.border, name: "closing-next-card" });
      slide.addText("下一步行动", {
        objectName: "closing-next-head",
        isTextBox: true,
        x: card.x + 0.35,
        y: card.y + 0.35,
        w: card.w - 0.7,
        h: 0.55,
        fontFace: h.F.title,
        fontSize: 20,
        bold: true,
        color: h.C.primary,
        align: "left",
        valign: "top",
        margin: 0,
      });
      h.addBullets(slide, slots.nextSteps, {
        x: card.x + 0.35,
        y: card.y + 1.1,
        w: card.w - 0.7,
        h: card.h - 1.4,
      }, { name: "closing-next-bullets" });
    }

    h.addFooter(slide, "", meta.pageNum, meta.totalPages, { color: h.C.onPrimaryMuted });
    return slide;
  },
};

// ── Main Build Pipeline ───────────────────────────────────────────────────────

async function buildDeck(stylePath, contentPath, outPath, iconCacheDir) {
  const style = JSON.parse(fs.readFileSync(stylePath, "utf8"));
  const content = JSON.parse(fs.readFileSync(contentPath, "utf8"));
  const slidesSpec = Array.isArray(content) ? content : content.slides;
  if (!Array.isArray(slidesSpec) || slidesSpec.length === 0) {
    throw new Error("content.json must contain a non-empty 'slides' array.");
  }

  // Single PptxGenJS instance per output file; no SlideMaster/theme/section
  const pptx = new PptxGenJS();
  pptx.layout = (style.size && style.size.layout) || "LAYOUT_WIDE";
  if (content.title) pptx.title = content.title;
  if (content.author) pptx.author = content.author;

  const grid = new Grid(style);
  const helpers = createHelpers(pptx, style, grid, iconCacheDir);

  slidesSpec.forEach((entry, idx) => {
    const protoName = entry.prototype;
    const renderer = PROTOTYPES[protoName];
    if (!renderer) {
      throw new Error(
        `Slide ${idx + 1}: unknown prototype '${protoName}'. Available: ${Object.keys(PROTOTYPES).join(", ")}. Extend scripts/build.js first.`
      );
    }
    const slots = { ...(entry.slots || {}) };
    if (slots.image) {
      const resolved = resolveAsset(slots.image, path.dirname(path.resolve(contentPath)));
      if (!resolved) {
        throw new Error(`Slide ${idx + 1}: image not found: ${slots.image}`);
      }
      slots.image = resolved;
    }
    const slide = renderer(helpers, grid, slots, {
      pptx,
      pageNum: idx + 1,
      totalPages: slidesSpec.length,
    });
    if (entry.notes) {
      slide.addNotes(String(entry.notes));
    }
  });

  fs.mkdirSync(path.dirname(path.resolve(outPath)), { recursive: true });
  await pptx.writeFile({ fileName: outPath });
  console.log(`✓ build.js: ${outPath} (${slidesSpec.length} slides, style="${style.name || "custom"}")`);
}

if (require.main === module) {
  const args = parseArgs(process.argv);
  if (!args.style || !args.content || !args.out) {
    console.error("Usage: node scripts/build.js --style style.json --content content.json --out deck.pptx [--icon-cache .icon-cache]");
    process.exit(2);
  }
  const cacheDir = args["icon-cache"] || path.join(path.dirname(path.resolve(args.out)), ".icon-cache");
  buildDeck(args.style, args.content, args.out, cacheDir).catch((err) => {
    console.error(`✗ build.js failed: ${err.message}`);
    process.exit(1);
  });
}

module.exports = { buildDeck, PROTOTYPES, Grid };
