/* Authored HTML player (v3.5 HTML-Native Kinetic & 3D Motion Engine).
 * seek(t) is the single pure-function state transition for 60fps playback,
 * deterministic MP4 recording, and zero-residue static PDF/PPTX exports.
 *
 * Motion primitives:
 *   - Cross-slide Magic Move FLIP: [data-morph="<id>"]
 *   - Cross-slide Cinematic Transition: <section data-transition="curtain|iris|zoom">
 *   - 3D Isometric Z-Axis Layer Explode: [data-explode="<targetZpx>"] (e.g. "0", "90", "180")
 *   - Click-step beats, spotlight & camera: [data-step="1..N"], [data-focus-group], [data-camera="x y scale"]
 *   - Semantic motion: [data-draw], [data-grow="y|x"], [data-count-to="num"]
 *   - Reveals: [data-reveal="fade|rise|wipe|curtain|scale-blur"] with unified Keynote expo-out curve
 */
(function () {
  'use strict';
  var root = document.documentElement;
  var slides = Array.from(document.querySelectorAll('section.slide'));
  var timeline = window.__deck_timeline;
  var recording = window.__recording === true;
  var mode = recording ? 'record' : (new URLSearchParams(location.search).has('scroll') ? 'scroll' : 'present');
  var reduced = window.matchMedia('(prefers-reduced-motion: reduce)');
  var frames = [], canvases = [], plans = [], morphMaps = [], stepMeta = [], current = 0, currentStep = 0;
  var raf = 0, generation = 0, ready = false;
  var status;
  root.classList.add('deck-web');
  root.dataset.deckMode = mode;

  function expoOut(p) {
    if (p <= 0) return 0;
    if (p >= 1) return 1;
    return (1 - Math.pow(2, -10 * p)) / (1 - Math.pow(2, -10));
  }

  function parseCamera(raw) {
    if (!raw) return null;
    var parts = raw.trim().split(/[\s,]+/).map(Number);
    if (parts.length < 3 || parts.some(function (n) { return !Number.isFinite(n); })) return null;
    return {x: parts[0], y: parts[1], scale: parts[2]};
  }

  function formatCount(val, item) {
    var fixed = item.decimals > 0 ? val.toFixed(item.decimals) : String(Math.round(val));
    if (item.commas) {
      var segs = fixed.split('.');
      segs[0] = segs[0].replace(/\B(?=(\d{3})+(?!\d))/g, ',');
      fixed = segs.join('.');
    }
    return item.prefix + fixed + item.suffix;
  }

  slides.forEach(function (slide) {
    var frame = document.createElement('div');
    frame.className = 'deck-web-frame';
    var canvas = document.createElement('div');
    canvas.className = 'deck-web-canvas';
    slide.parentNode.insertBefore(frame, slide);
    frame.appendChild(canvas);
    canvas.appendChild(slide);
    frames.push(frame);
    canvases.push(canvas);

    var revealNodes = Array.from(slide.querySelectorAll('[data-reveal]'));
    if (slide.hasAttribute('data-reveal')) revealNodes.unshift(slide);
    var reveals = revealNodes.map(function (node) {
      var baseline = getComputedStyle(node);
      var kind = node.dataset.reveal;
      if ((kind === 'rise' && baseline.translate !== 'none') ||
          (kind === 'wipe' && baseline.clipPath !== 'none')) kind = 'fade';
      return {
        node: node, kind: kind, at: Number(node.dataset.at || 0),
        duration: Number(node.dataset.duration || .6), opacity: node.style.opacity,
        translate: node.style.translate, clip: node.style.clipPath,
        filter: node.style.filter, scale: node.style.scale,
        baseOpacity: Number(baseline.opacity)
      };
    });

    var draws = Array.from(slide.querySelectorAll('[data-draw]')).map(function (node) {
      var len = 0;
      try { if (typeof node.getTotalLength === 'function') len = node.getTotalLength(); } catch (_) {}
      return {
        node: node, len: len || 300,
        at: Number(node.dataset.at || 0.1),
        duration: Number(node.dataset.duration || 0.75),
        dashArray: node.style.strokeDasharray,
        dashOffset: node.style.strokeDashoffset
      };
    });

    var grows = Array.from(slide.querySelectorAll('[data-grow]')).map(function (node) {
      var axis = (node.dataset.grow || 'y').toLowerCase() === 'x' ? 'x' : 'y';
      return {
        node: node, axis: axis,
        at: Number(node.dataset.at || 0.12),
        duration: Number(node.dataset.duration || 0.65),
        transform: node.style.transform,
        origin: node.style.transformOrigin
      };
    });

    var explodes = Array.from(slide.querySelectorAll('[data-explode]')).map(function (node) {
      var targetZ = Number(node.dataset.explode);
      return {
        node: node,
        targetZ: Number.isFinite(targetZ) ? targetZ : 80,
        at: Number(node.dataset.at || 0.08),
        duration: Number(node.dataset.duration || 0.85),
        transform: node.style.transform,
        opacity: node.style.opacity
      };
    });

    var counters = Array.from(slide.querySelectorAll('[data-count-to]')).map(function (node) {
      var target = Number(node.dataset.countTo);
      var orig = node.textContent;
      var decMatch = String(node.dataset.countTo || '').split('.')[1];
      return {
        node: node,
        target: Number.isFinite(target) ? target : 0,
        orig: orig,
        prefix: node.dataset.prefix || '',
        suffix: node.dataset.suffix || '',
        decimals: node.dataset.decimals !== undefined ? Number(node.dataset.decimals) : (decMatch ? decMatch.length : 0),
        commas: orig.indexOf(',') !== -1,
        at: Number(node.dataset.at || 0.08),
        duration: Number(node.dataset.duration || 0.75)
      };
    });

    var stepNodes = Array.from(slide.querySelectorAll('[data-step]')).map(function (node) {
      var baseline = getComputedStyle(node);
      return {
        node: node,
        step: Math.max(1, parseInt(node.dataset.step, 10) || 1),
        focusGroup: node.dataset.focusGroup || '',
        camera: parseCamera(node.dataset.camera),
        opacity: node.style.opacity,
        translate: node.style.translate,
        baseOpacity: Number(baseline.opacity)
      };
    });
    var maxStep = stepNodes.reduce(function (m, item) { return Math.max(m, item.step); }, 0);
    stepMeta.push({
      nodes: stepNodes,
      maxStep: maxStep,
      slideCamera: parseCamera(slide.dataset.camera),
      baseTransform: slide.style.transform,
      baseOrigin: slide.style.transformOrigin,
      baseClip: slide.style.clipPath,
      transition: (slide.dataset.transition || '').toLowerCase()
    });

    plans.push({reveals: reveals, draws: draws, grows: grows, explodes: explodes, counters: counters});
    morphMaps.push({});
  });

  function measureMorphBoxes() {
    var prevScale = root.style.getPropertyValue('--deck-web-scale');
    var prevMode = root.dataset.deckMode;
    root.style.setProperty('--deck-web-scale', '1');
    frames.forEach(function (frame, idx) {
      var nodes = Array.from(slides[idx].querySelectorAll('[data-morph]'));
      if (!nodes.length) return;
      var prevDisplay = frame.style.display;
      var prevVis = frame.style.visibility;
      frame.style.display = 'block';
      frame.style.visibility = 'hidden';
      var sr = slides[idx].getBoundingClientRect();
      var map = {};
      nodes.forEach(function (el) {
        var id = el.getAttribute('data-morph');
        if (!id) return;
        var r = el.getBoundingClientRect();
        map[id] = {
          node: el,
          x: r.left - sr.left,
          y: r.top - sr.top,
          w: Math.max(1, r.width),
          h: Math.max(1, r.height),
          transform: el.style.transform,
          origin: el.style.transformOrigin
        };
      });
      morphMaps[idx] = map;
      frame.style.display = prevDisplay;
      frame.style.visibility = prevVis;
    });
    if (prevScale) root.style.setProperty('--deck-web-scale', prevScale);
    else root.style.removeProperty('--deck-web-scale');
    root.dataset.deckMode = prevMode;
  }

  function cancel() { generation++; cancelAnimationFrame(raf); raf = 0; }

  function paintTransition(index, seconds, settled) {
    var meta = stepMeta[index];
    var slide = slides[index];
    if (!meta || !meta.transition) return;
    var dur = 0.58;
    if (settled || seconds >= dur) {
      slide.style.clipPath = meta.baseClip;
      return;
    }
    var e = expoOut(Math.max(0, Math.min(1, seconds / dur)));
    if (meta.transition === 'curtain') {
      slide.style.clipPath = 'inset(0 ' + ((1 - e) * 100).toFixed(2) + '% 0 0)';
    } else if (meta.transition === 'iris') {
      slide.style.clipPath = 'circle(' + (e * 125).toFixed(2) + '% at 50% 50%)';
    } else if (meta.transition === 'zoom') {
      slide.style.clipPath = meta.baseClip;
      slide.style.transformOrigin = '50% 50%';
      slide.style.transform = 'scale(' + (1.08 - 0.08 * e).toFixed(4) + ')';
    }
  }

  function paintMorph(index, seconds, settled) {
    var curMap = morphMaps[index] || {};
    var prevMap = index > 0 ? (morphMaps[index - 1] || {}) : {};
    var morphDur = Number(slides[index].dataset.morphDuration || 0.68);
    Object.keys(curMap).forEach(function (id) {
      var dst = curMap[id];
      var src = prevMap[id];
      if (settled || !src || seconds >= morphDur) {
        dst.node.style.transform = dst.transform;
        dst.node.style.transformOrigin = dst.origin;
        return;
      }
      var e = expoOut(Math.max(0, Math.min(1, seconds / morphDur)));
      var dx = (src.x - dst.x) * (1 - e);
      var dy = (src.y - dst.y) * (1 - e);
      var sx = (src.w / dst.w) + (1 - (src.w / dst.w)) * e;
      var sy = (src.h / dst.h) + (1 - (src.h / dst.h)) * e;
      dst.node.style.transformOrigin = 'top left';
      dst.node.style.transform = 'translate(' + dx.toFixed(2) + 'px,' + dy.toFixed(2) + 'px) scale(' + sx.toFixed(4) + ',' + sy.toFixed(4) + ')';
    });
  }

  function paintSteps(index, step, settled) {
    var meta = stepMeta[index];
    var slide = slides[index];
    if (!meta) return;
    if (settled || meta.maxStep === 0) {
      meta.nodes.forEach(function (item) {
        item.node.style.opacity = item.opacity;
        item.node.style.translate = item.translate;
        item.node.removeAttribute('data-focused');
        item.node.removeAttribute('data-dimmed');
      });
      slide.style.transform = meta.baseTransform;
      slide.style.transformOrigin = meta.baseOrigin;
      return;
    }

    var activeGroups = {};
    var activeCamera = null;
    meta.nodes.forEach(function (item) {
      if (item.step === step) {
        if (item.focusGroup) activeGroups[item.focusGroup] = true;
        if (item.camera) activeCamera = item.camera;
      }
    });

    meta.nodes.forEach(function (item) {
      if (step >= item.step) {
        var inFocusedGroup = item.focusGroup && activeGroups[item.focusGroup];
        if (inFocusedGroup && item.step !== step) {
          item.node.style.opacity = '0.28';
          item.node.setAttribute('data-dimmed', 'true');
          item.node.removeAttribute('data-focused');
        } else {
          item.node.style.opacity = item.opacity;
          item.node.removeAttribute('data-dimmed');
          if (inFocusedGroup) item.node.setAttribute('data-focused', 'true');
          else item.node.removeAttribute('data-focused');
        }
        item.node.style.translate = item.translate;
      } else {
        item.node.style.opacity = '0';
        item.node.style.translate = '0 22px';
        item.node.removeAttribute('data-focused');
        item.node.removeAttribute('data-dimmed');
      }
    });

    if (activeCamera) {
      var tx = 800 - activeCamera.x * activeCamera.scale;
      var ty = 450 - activeCamera.y * activeCamera.scale;
      slide.style.transformOrigin = 'top left';
      slide.style.transform = 'translate(' + tx.toFixed(1) + 'px,' + ty.toFixed(1) + 'px) scale(' + activeCamera.scale + ')';
    } else {
      slide.style.transform = meta.baseTransform;
      slide.style.transformOrigin = meta.baseOrigin;
    }
  }

  function paint(index, seconds, settled) {
    var plan = plans[index];
    paintTransition(index, seconds, settled);

    plan.reveals.forEach(function (item) {
      var progress = settled ? 1 : Math.max(0, Math.min(1, (seconds - item.at) / item.duration));
      var ease = expoOut(progress);
      if (progress === 1) {
        item.node.style.opacity = item.opacity;
        item.node.style.translate = item.translate;
        item.node.style.clipPath = item.clip;
        item.node.style.filter = item.filter;
        item.node.style.scale = item.scale;
      } else if (item.kind === 'curtain') {
        item.node.style.opacity = String(item.baseOpacity);
        item.node.style.translate = '0 ' + ((1 - ease) * 56).toFixed(2) + 'px';
        item.node.style.clipPath = 'inset(0 0 ' + ((1 - ease) * 100).toFixed(2) + '% 0)';
      } else if (item.kind === 'scale-blur') {
        item.node.style.opacity = String(item.baseOpacity * ease);
        item.node.style.scale = (1.10 - 0.10 * ease).toFixed(4);
        item.node.style.filter = 'blur(' + ((1 - ease) * 12).toFixed(2) + 'px)';
      } else {
        item.node.style.opacity = String(item.baseOpacity * ease);
        item.node.style.translate = item.kind === 'rise' ? '0 ' + ((1 - ease) * 28) + 'px' : item.translate;
        item.node.style.clipPath = item.kind === 'wipe' ? 'inset(0 ' + ((1 - ease) * 100) + '% 0 0)' : item.clip;
      }
    });

    plan.draws.forEach(function (item) {
      var progress = settled ? 1 : Math.max(0, Math.min(1, (seconds - item.at) / item.duration));
      var ease = expoOut(progress);
      if (progress === 1) {
        item.node.style.strokeDasharray = item.dashArray;
        item.node.style.strokeDashoffset = item.dashOffset;
      } else {
        item.node.style.strokeDasharray = String(item.len);
        item.node.style.strokeDashoffset = String(item.len * (1 - ease));
      }
    });

    plan.grows.forEach(function (item) {
      var progress = settled ? 1 : Math.max(0, Math.min(1, (seconds - item.at) / item.duration));
      var ease = expoOut(progress);
      if (progress === 1) {
        item.node.style.transform = item.transform;
        item.node.style.transformOrigin = item.origin;
      } else {
        item.node.style.transformOrigin = item.axis === 'x' ? 'left center' : 'center bottom';
        item.node.style.transform = (item.axis === 'x' ? 'scaleX(' : 'scaleY(') + ease.toFixed(4) + ')';
      }
    });

    plan.explodes.forEach(function (item) {
      var progress = settled ? 1 : Math.max(0, Math.min(1, (seconds - item.at) / item.duration));
      var ease = expoOut(progress);
      if (progress === 1) {
        item.node.style.transform = item.transform || ('translateZ(' + item.targetZ + 'px)');
        item.node.style.opacity = item.opacity;
      } else {
        item.node.style.transform = 'translateZ(' + (item.targetZ * ease).toFixed(1) + 'px)';
        item.node.style.opacity = String(0.15 + 0.85 * ease);
      }
    });

    plan.counters.forEach(function (item) {
      var progress = settled ? 1 : Math.max(0, Math.min(1, (seconds - item.at) / item.duration));
      var ease = expoOut(progress);
      item.node.textContent = progress === 1 ? item.orig : formatCount(item.target * ease, item);
    });

    paintMorph(index, seconds, settled);
  }

  function fit() {
    var scale = mode === 'record' ? 1 : Math.min(innerWidth / 1600,
      mode === 'scroll' ? Infinity : innerHeight / 900);
    root.style.setProperty('--deck-web-scale', String(scale));
  }

  function activate(index) {
    current = Math.max(0, Math.min(slides.length - 1, index));
    frames.forEach(function (frame, i) {
      frame.toggleAttribute('data-active', i === current);
      frame.inert = mode !== 'scroll' && i !== current;
    });
    if (status) status.textContent = (current + 1) + ' / ' + slides.length + ' · ' + slides[current].dataset.title;
    if (typeof broadcastState === 'function') broadcastState();
  }

  function settleAll() {
    plans.forEach(function (_, index) {
      paint(index, 0, true);
      paintSteps(index, stepMeta[index].maxStep, true);
    });
  }

  function seek(time) {
    if (!Number.isFinite(time)) throw new TypeError('seek(t) requires finite seconds');
    cancel();
    root.dataset.deckMode = 'record';
    mode = 'record';
    fit();
    var index = 0;
    for (var i = 1; i < timeline.length; i++) if (time >= timeline[i].start) index = i;
    activate(index);
    var localT = Math.max(0, time - timeline[index].start);
    paint(index, localT, false);
    var meta = stepMeta[index];
    if (meta && meta.maxStep > 0) {
      var stepRatio = Math.min(1, localT / Math.max(0.01, timeline[index].enter));
      var s = Math.min(meta.maxStep, Math.ceil(stepRatio * meta.maxStep));
      paintSteps(index, s, stepRatio >= 1);
    }
    return index;
  }

  function play(index) {
    cancel();
    activate(index);
    currentStep = 0;
    if (mode !== 'present' || reduced.matches || !ready) {
      paint(current, 0, true);
      paintSteps(current, stepMeta[current].maxStep, true);
      return;
    }
    var slideIndex = current, token = generation, started = performance.now();
    paint(slideIndex, 0, false);
    paintSteps(slideIndex, 0, false);
    function tick(now) {
      if (generation !== token) return;
      var elapsed = (now - started) / 1000;
      paint(slideIndex, elapsed, false);
      if (elapsed < timeline[slideIndex].enter) raf = requestAnimationFrame(tick);
      else { paint(slideIndex, 0, true); raf = 0; }
    }
    raf = requestAnimationFrame(tick);
  }

  function go(index) { if (mode === 'present') play(index); }

  function stepNext() {
    if (mode !== 'present') return;
    var meta = stepMeta[current];
    if (meta && currentStep < meta.maxStep) {
      currentStep++;
      paintSteps(current, currentStep, false);
      broadcastState();
    } else if (current + 1 < slides.length) {
      go(current + 1);
    }
  }

  function stepPrev() {
    if (mode !== 'present') return;
    if (currentStep > 0) {
      currentStep--;
      paintSteps(current, currentStep, false);
      broadcastState();
    } else if (current > 0) {
      go(current - 1);
    }
  }

  function setMode(value) {
    if (recording || !['present', 'scroll'].includes(value)) return;
    cancel(); mode = value; root.dataset.deckMode = mode; fit(); activate(current);
    settleAll();
  }

  function fullScreen() {
    var action = document.fullscreenElement ? document.exitFullscreen() : root.requestFullscreen();
    if (action && action.catch) action.catch(function () {});
  }

  function extractNotes(index) {
    var slide = slides[index];
    if (!slide) return '';
    var parts = [];
    if (slide.dataset.notes && slide.dataset.notes.trim()) parts.push(slide.dataset.notes.trim());
    slide.querySelectorAll('aside.notes').forEach(function (n) {
      var t = (n.textContent || '').trim();
      if (t) parts.push(t);
    });
    return parts.join('\n\n');
  }

  // Interactive [data-tabs] widgets (clickable live; cleanly settled in print/export)
  document.querySelectorAll('[data-tabs]').forEach(function (group) {
    var triggers = Array.from(group.querySelectorAll('[data-tab]'));
    var panels = Array.from(group.querySelectorAll('[data-tab-panel]'));
    if (!triggers.length || !panels.length) return;
    function selectTab(id) {
      triggers.forEach(function (t) {
        var on = t.dataset.tab === id;
        t.toggleAttribute('data-tab-active', on);
        t.setAttribute('aria-selected', on ? 'true' : 'false');
      });
      panels.forEach(function (p) {
        p.toggleAttribute('data-tab-active', p.dataset.tabPanel === id);
      });
    }
    var initial = triggers.find(function (t) { return t.hasAttribute('data-tab-active'); }) || triggers[0];
    selectTab(initial.dataset.tab);
    triggers.forEach(function (t) {
      t.addEventListener('click', function () { selectTab(t.dataset.tab); });
    });
  });

  // Overview grid (press O), Laser pointer (press L), and Dual-Screen Presenter Console (press P)
  var overviewEl = null, overviewOpen = false, laserEl = null, laserOn = false, presenterWin = null;
  var syncChannel = (!recording && typeof BroadcastChannel !== 'undefined')
    ? (function () { try { return new BroadcastChannel('__deck_presenter_sync'); } catch (_) { return null; } }())
    : null;

  function buildPresenterPayload() {
    var nextSlide = slides[current + 1];
    return {
      type: 'deck-state',
      current: current,
      total: slides.length,
      step: currentStep,
      maxStep: stepMeta[current] ? stepMeta[current].maxStep : 0,
      title: slides[current] ? (slides[current].dataset.title || ('Slide ' + (current + 1))) : '',
      notes: extractNotes(current) || '（本页暂无演讲者备注，可在 <aside class="notes"> 中编写提词要点）',
      nextTitle: nextSlide ? (nextSlide.dataset.title || ('Slide ' + (current + 2))) : '已到最后一页',
      nextNotes: nextSlide ? (extractNotes(current + 1) || '').slice(0, 200) : ''
    };
  }

  function broadcastState() {
    if (recording) return;
    var payload = buildPresenterPayload();
    if (syncChannel) { try { syncChannel.postMessage(payload); } catch (_) {} }
    if (presenterWin && !presenterWin.closed) {
      try { presenterWin.postMessage(payload, '*'); } catch (_) {}
    }
  }

  function handleSyncCommand(msg) {
    if (!msg || typeof msg !== 'object') return;
    if (msg.type === 'deck-cmd') {
      if (msg.cmd === 'next') stepNext();
      else if (msg.cmd === 'prev') stepPrev();
      else if (msg.cmd === 'go' && Number.isInteger(msg.index)) go(msg.index);
      else if (msg.cmd === 'sync') broadcastState();
    }
  }
  if (syncChannel) syncChannel.onmessage = function (ev) { handleSyncCommand(ev.data); };
  addEventListener('message', function (ev) { handleSyncCommand(ev.data); });

  function toggleOverview(force) {
    if (recording || mode !== 'present') return;
    overviewOpen = typeof force === 'boolean' ? force : !overviewOpen;
    if (!overviewEl) {
      overviewEl = document.createElement('div');
      overviewEl.className = '__deck_overview';
      overviewEl.innerHTML =
        '<div class="__deck_overview_bar"><strong>幻灯片总览（共 ' + slides.length + ' 页）</strong>' +
        '<span style="opacity:.7;font-size:12px">点击跳转 · 按 O 或 Esc 关闭</span></div>' +
        '<div class="__deck_overview_grid"></div>';
      document.body.appendChild(overviewEl);
    }
    overviewEl.setAttribute('data-open', overviewOpen ? 'true' : 'false');
    if (overviewOpen) {
      var grid = overviewEl.querySelector('.__deck_overview_grid');
      grid.innerHTML = '';
      slides.forEach(function (slide, idx) {
        var card = document.createElement('div');
        card.className = '__deck_overview_card';
        card.setAttribute('data-current', idx === current ? 'true' : 'false');
        var thumb = document.createElement('div');
        thumb.className = '__deck_overview_thumb';
        var clone = slide.cloneNode(true);
        clone.querySelectorAll('[data-reveal],[data-step]').forEach(function (el) {
          el.style.opacity = '1';
          el.style.translate = '0 0';
          el.style.clipPath = 'none';
          el.style.filter = 'none';
        });
        thumb.appendChild(clone);
        var meta = document.createElement('div');
        meta.className = '__deck_overview_meta';
        meta.innerHTML = '<span>' + String(idx + 1).padStart(2, '0') + ' · ' +
          (slide.dataset.title || ('Slide ' + (idx + 1))).replace(/</g, '&lt;') + '</span>' +
          (extractNotes(idx) ? '<span style="opacity:.65">含备注</span>' : '');
        card.appendChild(thumb);
        card.appendChild(meta);
        card.addEventListener('click', function () { toggleOverview(false); go(idx); });
        grid.appendChild(card);
        requestAnimationFrame(function () {
          var scale = thumb.clientWidth ? (thumb.clientWidth / 1600) : 0.18;
          clone.style.transform = 'scale(' + scale + ')';
        });
      });
    }
  }

  function toggleLaser(force) {
    if (recording || mode !== 'present') return;
    laserOn = typeof force === 'boolean' ? force : !laserOn;
    if (!laserEl) {
      laserEl = document.createElement('div');
      laserEl.className = '__deck_laser';
      document.body.appendChild(laserEl);
      document.addEventListener('mousemove', function (e) {
        if (!laserOn || !laserEl) return;
        laserEl.style.left = e.clientX + 'px';
        laserEl.style.top = e.clientY + 'px';
      });
    }
    laserEl.style.display = laserOn ? 'block' : 'none';
    document.body.style.cursor = laserOn ? 'none' : '';
  }

  function openPresenter() {
    if (recording) return;
    presenterWin = window.open('', '__deck_presenter', 'width=1020,height=680');
    if (!presenterWin) return;
    var pHtml = [
      '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>演讲者提词台</title><style>',
      'body{margin:0;background:#0B101B;color:#E2E8F0;font:15px/1.6 system-ui,-apple-system,sans-serif;display:grid;grid-template-rows:auto 1fr auto;height:100vh;box-sizing:border-box;padding:20px 26px;gap:16px}',
      '.top{display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid rgba(255,255,255,.12);padding-bottom:12px}',
      '.timer{font:700 28px/1 ui-monospace,monospace;color:#38BDF8;font-variant-numeric:tabular-nums}',
      '.main{display:grid;grid-template-columns:1.6fr 1fr;gap:20px;min-height:0}',
      '.panel{background:rgba(255,255,255,.04);border:1px solid rgba(255,255,255,.1);border-radius:12px;padding:18px 20px;overflow-y:auto}',
      '.notes{font-size:20px;line-height:1.75;white-space:pre-wrap;color:#F8FAFC}',
      '.label{font-size:12px;letter-spacing:.1em;text-transform:uppercase;color:#94A3B8;margin-bottom:8px}',
      '.bar{display:flex;justify-content:space-between;align-items:center;gap:10px}',
      'button{background:#1E293B;color:#F8FAFC;border:1px solid rgba(255,255,255,.18);border-radius:8px;padding:8px 16px;font-size:14px;cursor:pointer}',
      'button:hover{background:#334155}',
      '</style></head><body>',
      '<div class="top"><div><div class="label" id="prog">1 / 1</div><strong id="title" style="font-size:20px"></strong></div>',
      '<div style="display:flex;align-items:center;gap:12px"><span class="timer" id="timer">00:00</span>',
      '<button id="btnPause">暂停</button><button id="btnReset">归零</button></div></div>',
      '<div class="main"><div class="panel"><div class="label">演讲者提词备注（Speaker Notes）</div><div class="notes" id="notes"></div></div>',
      '<div class="panel"><div class="label">下一页预告（Up Next）</div><div id="nextTitle" style="font-size:18px;font-weight:700;margin-bottom:10px"></div>',
      '<div id="nextNotes" style="color:#94A3B8;font-size:14px;white-space:pre-wrap"></div></div></div>',
      '<div class="bar"><div style="opacity:.65;font-size:13px">快捷键：空格/→ 下一拍 · ← 上一拍</div>',
      '<div style="display:flex;gap:10px"><button id="btnPrev">← 上一拍</button><button id="btnNext">下一拍 →</button></div></div>',
      '<script>',
      'var sec=0,run=true,ch=typeof BroadcastChannel!=="undefined"?new BroadcastChannel("__deck_presenter_sync"):null;',
      'function send(c){var m={type:"deck-cmd",cmd:c};if(ch)try{ch.postMessage(m)}catch(_){}if(window.opener)try{window.opener.postMessage(m,"*")}catch(_){}}',
      'function render(d){if(!d||d.type!=="deck-state")return;document.getElementById("prog").textContent=(d.current+1)+" / "+d.total+(d.maxStep?("  ·  步进 "+d.step+"/"+d.maxStep):"");',
      'document.getElementById("title").textContent=d.title||"";document.getElementById("notes").textContent=d.notes||"";',
      'document.getElementById("nextTitle").textContent=d.nextTitle||"";document.getElementById("nextNotes").textContent=d.nextNotes||"";}',
      'if(ch)ch.onmessage=function(e){render(e.data)};window.addEventListener("message",function(e){render(e.data)});',
      'setInterval(function(){if(!run)return;sec++;var m=String(Math.floor(sec/60)).padStart(2,"0"),s=String(sec%60).padStart(2,"0");document.getElementById("timer").textContent=m+":"+s;},1000);',
      'document.getElementById("btnPause").onclick=function(){run=!run;this.textContent=run?"暂停":"继续"};',
      'document.getElementById("btnReset").onclick=function(){sec=0;document.getElementById("timer").textContent="00:00"};',
      'document.getElementById("btnPrev").onclick=function(){send("prev")};document.getElementById("btnNext").onclick=function(){send("next")};',
      'document.addEventListener("keydown",function(e){if(e.key==="ArrowRight"||e.key===" "){e.preventDefault();send("next")}else if(e.key==="ArrowLeft"){e.preventDefault();send("prev")}});',
      'send("sync");',
      '<\/script></body></html>'
    ].join('');
    presenterWin.document.open();
    presenterWin.document.write(pHtml);
    presenterWin.document.close();
    setTimeout(broadcastState, 120);
  }

  if (!recording) {
    status = document.createElement('div');
    status.className = '__deck_web_status';
    status.setAttribute('role', 'status');
    status.setAttribute('aria-live', 'polite');
    document.body.appendChild(status);
  }

  document.addEventListener('keydown', function (event) {
    if (mode !== 'present' || event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey) return;
    if (event.target.closest('input,textarea,select,button,a,[contenteditable]:not([contenteditable="false"]),[role="textbox"]')) return;
    var k = event.key.toLowerCase();
    if (event.key === 'Escape' && overviewOpen) toggleOverview(false);
    else if (k === 'o') toggleOverview();
    else if (k === 'p') openPresenter();
    else if (k === 'l') toggleLaser();
    else if (event.key === 'ArrowRight' || event.key === 'PageDown' || event.key === ' ') stepNext();
    else if (event.key === 'ArrowLeft' || event.key === 'PageUp') stepPrev();
    else if (k === 'r') go(current);
    else if (k === 'f') fullScreen();
    else return;
    event.preventDefault();
  });

  addEventListener('resize', fit);
  reduced.addEventListener('change', function () { if (reduced.matches) { cancel(); settleAll(); } });
  addEventListener('beforeprint', function () { cancel(); settleAll(); frames.forEach(function (frame) { frame.inert = false; }); });
  addEventListener('afterprint', function () { activate(current); settleAll(); });

  window.__deck = {seek: seek};
  window.__deck_ui = {
    cur: function () { return current; },
    total: slides.length,
    go: go,
    replay: function () { go(current); },
    setMode: setMode,
    isPlaying: function () { return raf !== 0; },
    stepNext: stepNext,
    stepPrev: stepPrev,
    curStep: function () { return currentStep; },
    totalSteps: function () { return stepMeta[current] ? stepMeta[current].maxStep : 0; },
    getNotes: extractNotes,
    toggleOverview: toggleOverview,
    openPresenter: openPresenter,
    toggleLaser: toggleLaser
  };

  fit(); activate(0); settleAll();

  var authorReady = window.__deck_charts_ready;
  window.__deck_charts_ready = Promise.all([
    authorReady || Promise.resolve(),
    document.fonts ? document.fonts.ready : Promise.resolve(),
    Promise.all(Array.from(document.images).map(async function (image) {
      image.loading = 'eager';
      try { if (image.decode) await image.decode(); } catch (error) { /* checked below */ }
      if (!image.complete || !image.naturalWidth) {
        if (image.hasAttribute('data-placeholder')) return;
        throw new Error('image-not-ready: ' + image.src);
      }
    }))
  ]).then(function () {
    measureMorphBoxes();
    ready = true;
    if (recording) seek(0);
    else if (mode === 'present') play(current);
    else settleAll();
    return true;
  });

  window.__deck_charts_ready.catch(function (error) {
    if (status) {
      status.className = '__deck_web_error';
      status.setAttribute('role', 'alert');
      status.textContent = '资源加载失败'; status.title = String(error);
    }
    console.error('Deck resources failed', error);
  });
}());
