#!/usr/bin/env node
/**
 * Render a react-icons icon to a crisp >= 256px transparent PNG via sharp.
 *
 * Usage:
 *   node scripts/render_icon.mjs --icon fa/FaRocket --color 1B365D --size 256 --out icon.png
 */
import fs from "node:fs";
import path from "node:path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import sharp from "sharp";

function parseArgs(argv) {
  const args = {};
  for (let i = 2; i < argv.length; i++) {
    const k = argv[i];
    if (k.startsWith("--")) {
      args[k.slice(2)] = argv[++i];
    }
  }
  return args;
}

function normalizeHex(raw, fallback = "1F2937") {
  const cleaned = String(raw || "").trim().replace(/^#/, "");
  if (/^[0-9a-fA-F]{6}$/.test(cleaned)) return cleaned.toUpperCase();
  return fallback;
}

export async function renderIconToPng(iconSpec, hexColor, outPath, size = 256) {
  const px = Math.max(256, Number(size) || 256);
  const color = `#${normalizeHex(hexColor)}`;
  const [pack, name] = String(iconSpec || "").split("/");
  if (!pack || !name) {
    throw new Error(`Invalid icon spec '${iconSpec}'. Expected '<pack>/<IconName>', e.g. 'fa/FaRocket' or 'md/MdCheckCircle'.`);
  }

  const mod = await import(`react-icons/${pack}`);
  const IconComp = mod[name];
  if (!IconComp) {
    throw new Error(`Icon '${name}' not found in 'react-icons/${pack}'.`);
  }

  const svg = renderToStaticMarkup(
    React.createElement(IconComp, {
      size: px,
      color,
      xmlns: "http://www.w3.org/2000/svg",
    })
  );

  const svgWithXmlns = svg.includes("xmlns=")
    ? svg
    : svg.replace("<svg", '<svg xmlns="http://www.w3.org/2000/svg"');

  fs.mkdirSync(path.dirname(path.resolve(outPath)), { recursive: true });
  await sharp(Buffer.from(svgWithXmlns))
    .resize(px, px, { fit: "contain", background: { r: 0, g: 0, b: 0, alpha: 0 } })
    .png()
    .toFile(outPath);

  return outPath;
}

// Direct CLI execution
if (import.meta.url === `file://${process.argv[1]}`) {
  const args = parseArgs(process.argv);
  if (!args.icon || !args.out) {
    console.error("Usage: node scripts/render_icon.mjs --icon fa/FaRocket --color 1B365D --size 256 --out icon.png");
    process.exit(2);
  }
  renderIconToPng(args.icon, args.color || "1F2937", args.out, args.size || 256)
    .then((p) => console.log(`✓ icon: ${p}`))
    .catch((err) => {
      console.error(`✗ render_icon failed: ${err.message}`);
      process.exit(1);
    });
}
