/* Browser-side DOM extractor for hybrid-fidelity editable PPTX export (v3.6).
 * Extracts:
 *   1. Native editable text boxes (exact 1600x900 inner content coordinates)
 *   2. Native editable tables (<table:not([data-pptx-raster])>)
 *   3. Native Excel-backed charts ([data-pptx-chart])
 *   4. Speaker notes (<aside class="notes"> / [data-notes])
 *   5. Morph actors ([data-morph])
 * And toggles visibility of extracted text + native elements so Chrome CDP captures
 * a 2x crisp clean backdrop PNG with zero double-rendered text, tables, or charts.
 */
(function () {
  'use strict';

  function parseRgb(str) {
    if (!str || str === 'transparent') return null;
    const m = str.match(/rgba?\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)(?:\s*,\s*([\d.]+))?\s*\)/);
    if (!m) return null;
    const a = m[4] === undefined ? 1 : parseFloat(m[4]);
    if (a < 0.02) return null;
    return [Math.round(parseFloat(m[1])), Math.round(parseFloat(m[2])), Math.round(parseFloat(m[3])), a];
  }

  function cleanFontFamily(raw) {
    if (!raw) return 'PingFang SC';
    const first = raw.split(',')[0].trim().replace(/^["']|["']$/g, '');
    return first || 'PingFang SC';
  }

  function isVisible(el, slide) {
    for (let cur = el; cur; cur = cur.parentElement) {
      const cs = getComputedStyle(cur);
      if (cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity) < 0.02) return false;
      if (cur === slide) break;
    }
    return true;
  }

  function nativeCellText(cell, slide) {
    const text = (cell.innerText || cell.textContent || '').replace(/\r/g, '').trim();
    if (!cell.children.length) return text;
    // innerText retains HTML whitespace but omits a CSS gap between adjacent
    // inline values. Preserve visible separation in the native cell text.
    const walker = document.createTreeWalker(cell, NodeFilter.SHOW_TEXT);
    const separators = [];
    let node, cursor = 0, previous = null;
    while ((node = walker.nextNode())) {
      const token = node.nodeValue.trim().replace(/\s+/g, ' ');
      if (!token || !isVisible(node.parentElement, slide)) continue;
      const start = text.indexOf(token, cursor);
      if (start < 0) return text;
      const range = document.createRange();
      range.selectNodeContents(node);
      const rects = Array.from(range.getClientRects()).filter(rect => rect.width > 0 && rect.height > 0);
      const first = rects[0];
      if (previous && first && start === cursor &&
          first.left - previous.right >= 3 &&
          Math.min(first.bottom, previous.bottom) - Math.max(first.top, previous.top) >= Math.min(first.height, previous.height) / 2) {
        separators.push(start);
      }
      previous = rects.at(-1);
      cursor = start + token.length;
    }
    let result = text;
    for (const index of separators.reverse()) result = result.slice(0, index) + ' ' + result.slice(index);
    return result;
  }

  window.__pptExtractSlides = function () {
    const slides = Array.from(document.querySelectorAll('section.slide'));
    return slides.map((slide, slideIdx) => {
      const sr = slide.getBoundingClientRect();
      const sx = sr.width > 0 ? 1600 / sr.width : 1;
      const sy = sr.height > 0 ? 900 / sr.height : 1;
      const slideCs = getComputedStyle(slide);

      // Clean any previous markers
      slide.querySelectorAll('[data-ppt-native-el],[data-ppt-extracted-text]').forEach(el => {
        el.removeAttribute('data-ppt-native-el');
        el.removeAttribute('data-ppt-extracted-text');
      });

      // 1. Extract speaker notes (<aside class="notes"> or data-notes attribute)
      const noteChunks = [];
      const slideNotesAttr = slide.getAttribute('data-notes');
      if (slideNotesAttr && slideNotesAttr.trim()) noteChunks.push(slideNotesAttr.trim());
      slide.querySelectorAll('aside.notes').forEach(aside => {
        const txt = (aside.textContent || '').replace(/\r/g, '').trim();
        if (txt) noteChunks.push(txt);
      });
      const notes = noteChunks.join('\n\n');

      // 2. Extract native charts ([data-pptx-chart])
      const nativeCharts = [];
      let chartId = 0;
      slide.querySelectorAll('[data-pptx-chart]').forEach(el => {
        if (!isVisible(el, slide)) return;
        const r = el.getBoundingClientRect();
        if (r.width < 20 || r.height < 20) return;
        let rawSpec = el.getAttribute('data-pptx-chart') || '';
        if (!rawSpec.trim() || rawSpec.trim() === 'true' || rawSpec.trim() === '1') {
          const scriptEl = el.querySelector('script[type="application/json"]');
          if (scriptEl) rawSpec = scriptEl.textContent || '';
        }
        let spec = null;
        try {
          spec = JSON.parse(rawSpec);
        } catch (_) {
          spec = null;
        }
        if (!spec || !Array.isArray(spec.categories) || !Array.isArray(spec.series) || !spec.series.length) return;
        chartId += 1;
        el.setAttribute('data-ppt-native-el', 'chart-' + chartId);
        nativeCharts.push({
          id: chartId,
          x: Math.round((r.left - sr.left) * sx * 100) / 100,
          y: Math.round((r.top - sr.top) * sy * 100) / 100,
          w: Math.round(r.width * sx * 100) / 100,
          h: Math.round(r.height * sy * 100) / 100,
          spec: spec
        });
      });

      // 3. Extract native tables (<table:not([data-pptx-raster])>)
      const nativeTables = [];
      let tableId = 0;
      slide.querySelectorAll('table:not([data-pptx-raster])').forEach(tbl => {
        if (tbl.closest('[data-ppt-native-el]')) return;
        if (!isVisible(tbl, slide)) return;
        const tr = tbl.getBoundingClientRect();
        if (tr.width < 20 || tr.height < 16) return;
        const rowEls = Array.from(tbl.querySelectorAll('tr'));
        if (!rowEls.length) return;
        const rows = [];
        let maxCols = 0;
        const colWidths = [];
        for (let ri = 0; ri < rowEls.length; ri++) {
          const rowEl = rowEls[ri];
          const rr = rowEl.getBoundingClientRect();
          const cellEls = Array.from(rowEl.children).filter(c => c.tagName === 'TH' || c.tagName === 'TD');
          if (!cellEls.length) continue;
          const cells = [];
          let colCount = 0;
          for (let ci = 0; ci < cellEls.length; ci++) {
            const cell = cellEls[ci];
            const cr = cell.getBoundingClientRect();
            const cs = getComputedStyle(cell);
            const rowCs = getComputedStyle(rowEl);
            const bg = parseRgb(cs.backgroundColor) || parseRgb(rowCs.backgroundColor);
            const fg = parseRgb(cs.color) || [24, 24, 27, 1];
            const borderB = parseRgb(cs.borderBottomColor);
            const colSpan = Math.max(1, parseInt(cell.getAttribute('colspan') || '1', 10) || 1);
            const rowSpan = Math.max(1, parseInt(cell.getAttribute('rowspan') || '1', 10) || 1);
            if (ri === 0 && colSpan === 1) {
              colWidths.push(Math.round(cr.width * sx * 100) / 100);
            }
            colCount += colSpan;
            cells.push({
              text: nativeCellText(cell, slide),
              isHeader: cell.tagName === 'TH' || Boolean(cell.closest('thead')),
              colSpan: colSpan,
              rowSpan: rowSpan,
              bg: bg ? bg.slice(0, 3) : null,
              color: fg.slice(0, 3),
              borderColor: borderB ? borderB.slice(0, 3) : null,
              fontFamily: cleanFontFamily(cs.fontFamily),
              fontStack: cs.fontFamily,
              fontSizePx: Math.round(parseFloat(cs.fontSize) * sy * 100) / 100,
              fontWeight: parseInt(cs.fontWeight, 10) || (cs.fontWeight === 'bold' ? 700 : 400),
              align: cs.textAlign || 'left'
            });
          }
          maxCols = Math.max(maxCols, colCount);
          rows.push({
            heightPx: Math.round(rr.height * sy * 100) / 100,
            cells: cells
          });
        }
        if (!rows.length || maxCols === 0) return;
        tableId += 1;
        tbl.setAttribute('data-ppt-native-el', 'table-' + tableId);
        nativeTables.push({
          id: tableId,
          x: Math.round((tr.left - sr.left) * sx * 100) / 100,
          y: Math.round((tr.top - sr.top) * sy * 100) / 100,
          w: Math.round(tr.width * sx * 100) / 100,
          h: Math.round(tr.height * sy * 100) / 100,
          numRows: rows.length,
          numCols: maxCols,
          colWidthsPx: colWidths.length === maxCols ? colWidths : [],
          rows: rows
        });
      });

      // 4. Extract leaf text boxes (skipping notes, SVG, and already-extracted native charts/tables)
      const blockCandidates = new Set();
      const walker = document.createTreeWalker(slide, NodeFilter.SHOW_TEXT);
      let node;
      while ((node = walker.nextNode())) {
        const val = (node.nodeValue || '').replace(/\s+/g, ' ').trim();
        if (!val) continue;
        const parent = node.parentElement;
        if (!parent || parent.closest('script,style,defs,title,desc,svg,aside.notes,[data-ppt-native-el]')) continue;
        if (!isVisible(parent, slide)) continue;
        let host = parent;
        while (
          host.parentElement &&
          host.parentElement !== slide &&
          /^(inline|contents)$/.test(getComputedStyle(host).display)
        ) {
          host = host.parentElement;
        }
        if (host.closest('[data-ppt-native-el],aside.notes')) continue;
        blockCandidates.add(host);
      }

      const leafBlocks = Array.from(blockCandidates).filter(el => {
        for (const other of blockCandidates) {
          if (other !== el && el.contains(other)) return false;
        }
        return true;
      });

      const textBoxes = [];
      let textId = 0;
      for (const el of leafBlocks) {
        const text = (el.innerText || el.textContent || '').replace(/\r/g, '').trim();
        if (!text) continue;
        const r = el.getBoundingClientRect();
        if (r.width < 2 || r.height < 2) continue;
        const cs = getComputedStyle(el);
        const padL = (parseFloat(cs.paddingLeft) || 0) + (parseFloat(cs.borderLeftWidth) || 0);
        const padT = (parseFloat(cs.paddingTop) || 0) + (parseFloat(cs.borderTopWidth) || 0);
        const padR = (parseFloat(cs.paddingRight) || 0) + (parseFloat(cs.borderRightWidth) || 0);
        const padB = (parseFloat(cs.paddingBottom) || 0) + (parseFloat(cs.borderBottomWidth) || 0);
        let boxLeft = r.left + padL;
        let boxTop = r.top + padT;
        let boxW = Math.max(4, r.width - padL - padR);
        let boxH = Math.max(4, r.height - padT - padB);
        // When a text block also holds inline <svg>/<img> icons, tighten bbox to actual text Range so text never overlaps icons
        if (el.querySelector('svg, img')) {
          const tw = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
          let tn;
          let minL = Infinity, minT = Infinity, maxR = -Infinity, maxB = -Infinity;
          while ((tn = tw.nextNode())) {
            if (!(tn.nodeValue || '').trim()) continue;
            if (tn.parentElement && tn.parentElement.closest('svg')) continue;
            const rg = document.createRange();
            rg.selectNodeContents(tn);
            for (const rr of Array.from(rg.getClientRects())) {
              if (rr.width > 0.5 && rr.height > 0.5) {
                minL = Math.min(minL, rr.left);
                minT = Math.min(minT, rr.top);
                maxR = Math.max(maxR, rr.right);
                maxB = Math.max(maxB, rr.bottom);
              }
            }
          }
          if (Number.isFinite(minL) && maxR > minL) {
            boxLeft = minL;
            boxTop = minT;
            boxW = Math.max(4, maxR - minL);
            boxH = Math.max(4, maxB - minT);
          }
        }
        const rgb = parseRgb(cs.color) || [24, 24, 27, 1];
        const morphEl = el.closest('[data-morph]');
        const morphId = morphEl ? morphEl.getAttribute('data-morph') : null;
        textId += 1;
        el.setAttribute('data-ppt-extracted-text', String(textId));
        textBoxes.push({
          id: textId,
          text: text,
          x: Math.round((boxLeft - sr.left) * sx * 100) / 100,
          y: Math.round((boxTop - sr.top) * sy * 100) / 100,
          w: Math.round(boxW * sx * 100) / 100,
          h: Math.round(boxH * sy * 100) / 100,
          fontFamily: cleanFontFamily(cs.fontFamily),
          fontStack: cs.fontFamily,
          fontSizePx: Math.round(parseFloat(cs.fontSize) * sy * 100) / 100,
          fontWeight: parseInt(cs.fontWeight, 10) || (cs.fontWeight === 'bold' ? 700 : 400),
          italic: cs.fontStyle === 'italic' || cs.fontStyle === 'oblique',
          color: rgb.slice(0, 3),
          alpha: rgb[3],
          align: cs.textAlign || 'left',
          lineHeightPx: parseFloat(cs.lineHeight) ? Math.round(parseFloat(cs.lineHeight) * sy * 100) / 100 : null,
          morphId: morphId
        });
      }

      // 5. Collect morph actors
      const morphActors = Array.from(slide.querySelectorAll('[data-morph]')).map(el => {
        const r = el.getBoundingClientRect();
        const cs = getComputedStyle(el);
        return {
          morphId: el.getAttribute('data-morph'),
          tag: el.tagName.toLowerCase(),
          x: Math.round((r.left - sr.left) * sx * 100) / 100,
          y: Math.round((r.top - sr.top) * sy * 100) / 100,
          w: Math.round(r.width * sx * 100) / 100,
          h: Math.round(r.height * sy * 100) / 100,
          bg: parseRgb(cs.backgroundColor),
          borderColor: parseRgb(cs.borderColor),
          borderWidthPx: parseFloat(cs.borderWidth) || 0,
          radiusPx: parseFloat(cs.borderRadius) || 0
        };
      });

      const hasSvgOrMedia = Boolean(slide.querySelector('svg, canvas, img, video'));
      const bgRgb = parseRgb(slideCs.backgroundColor) || [255, 255, 255, 1];
      const hasBgImage = slideCs.backgroundImage && slideCs.backgroundImage !== 'none';

      return {
        index: slideIdx,
        title: slide.getAttribute('data-title') || `Slide ${slideIdx + 1}`,
        bgColor: bgRgb.slice(0, 3),
        notes: notes,
        hasComplexBackdrop: Boolean(hasSvgOrMedia || hasBgImage || slide.querySelectorAll('div,article,aside,header,footer').length > 0),
        textBoxes: textBoxes,
        nativeTables: nativeTables,
        nativeCharts: nativeCharts,
        morphActors: morphActors
      };
    });
  };

  window.__pptToggleTextForBackdrop = function (hide) {
    let style = document.getElementById('__ppt_hide_text_style');
    if (hide) {
      if (!style) {
        style = document.createElement('style');
        style.id = '__ppt_hide_text_style';
        style.textContent = `
          [data-ppt-extracted-text], [data-ppt-extracted-text] * {
            color: transparent !important;
            -webkit-text-fill-color: transparent !important;
            text-shadow: none !important;
          }
          [data-ppt-native-el] {
            visibility: hidden !important;
            opacity: 0 !important;
          }
          aside.notes {
            display: none !important;
          }
        `;
        document.head.appendChild(style);
      }
    } else if (style) {
      style.remove();
    }
    return true;
  };
}());
