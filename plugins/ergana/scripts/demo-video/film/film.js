/* The film: a page drawn from `window.FILM`, any frame in any order and twice the same. Nothing here reads a clock and
   nothing animates by itself: `seek(ms)` computes every style from the time alone. Every text is set with textContent.

   window.FILM = {
     lang: "en" | "fr",
     title: text,                 // the first frame, fully drawn (required)
     subtitle: text,              // optional
     picture: "data:image/...",   // the feature's picture, 640 by 360, its right half drawn; optional here
     look: {name: colour},        // optional: the tokens of film.css named in LOOK
     font: base64,                // optional: the title's typeface
     logo: "data:image/...",      // optional: comes up last, on the deep ground
     total: frames,               // 30 a second: the end of the last scene, and the ending's 108 (OUTRO), 162 with a logo
     scenes: [ {
       kind: "screen" | "before-after" | "steps" | "flow" | "window" | "chat" | "terminal" | "numbers" | "closing",
       start: frame,              // absolute; the first scene starts at 36 (the title is frames 0 to 35, 27 to 35
                                  // cross-fading), each next one at start + len of the one before
       len: frames,
       phrases: [ {from: frame, to: frame, text: text} ],   // absolute, in order: the subtitles
       ...the kind's own fields
     } ]
   }

   The kinds' fields (a list longer than its limit is a problem; "?" is optional):
     before-after: before, after, beforeLabel, afterLabel
     steps:        steps: [{title, note?}]                       at most 5
     flow:         boxes: [{title, note?}]                       2 to 5
     window:       title, side: [text] (at most 5), heading?, rows: [{text, tag?}] (at most 4), button,
                   change: {row: index from 0, text?, tag?}      what the pressed button changes
     chat:         title?, messages: [{from, text, me?: true}]   at most 4
     terminal:     title?, commands: [{command, output?: [text]}]   at most 11 lines in all
     numbers:      figures: [{value: number, label, prefix?, suffix?}]   at most 3
     closing:      title, link?
     screen:       title?,                                       // the window bar's text
                   size?: {w, h},                                // the units of every box; the first picture's
                                                                 // natural size when absent
                   pictures: [{src: "data:image/...", at: frames from the scene's start, cut?: true}],
                             // in order of `at`, the first at 0. A picture cross-fades in over 8 frames; with `cut`
                             // it replaces the one before at once (a run taken in motion, at its real pace)
                   moves: [ {do: "zoom", at, box, scale?},       // camera to the box; scale: stage px per unit
                            {do: "wide", at},                    // camera back to the whole picture
                            {do: "highlight", at, box, until?},  // a ring, until `until`, the next ring or picture
                            {do: "cursor", at, box} ]            // travels for 16 frames, presses at at + 16 with a
                                                                 // ripple: the next picture's `at` is at + 20 or so
                             // `at` and `until` in frames from the scene's start, in order; box: {x, y, w, h}

   Timing inside a drawn piece: its parts arrive at its phrases' `from` when there are at least as many phrases as
   parts, else evenly over the first two thirds of the scene; `before-after`'s "after" and `window`'s press happen at
   the second phrase (else half way).

   window.film = {ready, total, problems: [text], warnings: [text], seek(ms) -> Promise}
   A problem (a text that overflows, a field that cannot be drawn) names its scene, from 1, and fails the making. A
   warning names a character the shipped typefaces lack. */
"use strict";
(() => {
  const FPS = 30, TITLE = 36, TITLE_FADE = 9, OUTRO = 108, LOGO = 54, FADE = 6, GLIDE = 16, ZOOM = 18, SWAP = 8;
  const CAPTION_CHARS = 42, CAPTION_LINES = 2;
  const LOOK = ["--deep-a", "--deep-b", "--on-deep-soft", "--accent", "--accent-soft", "--accent-text", "--accent-glow", "--blob-a", "--highlight"];
  /* The code points of the shipped subsets (fontTools' cmap of each). */
  const COVERAGE = {
    sans: "20-7e,a0-ac,ae-148,14a-17f,2c6,2da,2dc,2009,2010-2015,2018-201e,2020-2022,2026,202f-2030,2032-2033,2039-203a,2044,20a0-20af,20b1-20b5,20b8-20ba,20bc-20c0,2122,2190-2199,21a9-21aa,21b0-21b1,21b3-21b5,21ba-21bb,21d0,21d2,21d4,21de-21df,21e4-21e5,21e7,21ea,2212,2713,2717",
    mono: "20-7e,a0-131,134-17f,2c6,2da,2dc,2010,2013-2014,2018-201e,2020-2022,2026,2030,2032-2033,2039-203a,2044,20ab-20ac,20ae,20b4,20bd,20bf,2122,2190-2199,219d-219e,21a0,21a2-21a3,21a5-21a7,21a9-21aa,21ad,21be,21c9,21d0-21d4,21db,21de-21df,21e5,21e7-21e8,21ea,2212,2713,2715,2717",
  };

  const problems = [], warnings = [];
  const drawers = [];          // (t) => promise or nothing
  let texts = [];              // [element, where, field] to measure once the page is built
  const lacking = new Set();
  const film = window.film = { ready: false, total: 0, problems, warnings, seek };

  /* ---- time ---- */
  const clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x));
  const span = (t, from, frames) => clamp((t - from) / frames);
  const out = (p) => 1 - Math.pow(1 - p, 4);
  const inOut = (p) => (p < 0.5 ? 8 * p ** 4 : 1 - Math.pow(-2 * p + 2, 4) / 2);
  const soft = (p) => 1 - Math.pow(1 - p, 3);
  const back = (p) => 1 + 2.4 * Math.pow(p - 1, 3) + 1.4 * Math.pow(p - 1, 2);
  const mix = (a, b, p) => a + (b - a) * p;
  const n3 = (x) => Math.round(x * 1000) / 1000;
  /* Only for what shows that something is going on (the dot of a flow, someone typing): what has arrived holds still. */
  const wave = (t, period, phase = 0) => Math.sin((t / period + phase) * Math.PI * 2);

  /* ---- drawing ---- */
  const move = (el, x, y, scale = 1, extra = "") => { el.style.transform = `translate(${n3(x)}px, ${n3(y)}px) scale(${n3(scale)})${extra}`; };
  const fade = (el, p) => { el.style.opacity = String(n3(clamp(p))); el.style.visibility = p <= 0 ? "hidden" : "visible"; };
  /* Only for elements inside a layer that is itself shown or hidden: "inherit" keeps a hidden scene hidden. */
  const appear = (el, p) => { el.style.opacity = String(n3(clamp(p))); el.style.visibility = p <= 0 ? "hidden" : "inherit"; };
  /* Arrives from below with a little overshoot, then holds still. */
  const rise = (el, t, at, i = 0, extra = "") => {
    const p = span(t, at, 16);
    appear(el, span(t, at, 8));
    move(el, 0, 22 * (1 - back(p)), 0.94 + 0.06 * back(p), extra);
  };

  function el(parent, cls, tag = "div") {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    parent.appendChild(node);
    return node;
  }

  function svg(parent, w, h, cls, paths) {
    const make = (name, attrs) => {
      const node = document.createElementNS("http://www.w3.org/2000/svg", name);
      for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
      return node;
    };
    const root = make("svg", { width: w, height: h, viewBox: `0 0 ${w} ${h}`, "aria-hidden": "true" });
    if (cls) root.setAttribute("class", cls);
    for (const [d, c] of paths) root.appendChild(make("path", c ? { d, class: c } : { d }));
    parent.appendChild(root);
    return root;
  }

  /* A size of film.css's token block, in stage px. */
  const token = (name) => parseFloat(getComputedStyle(document.documentElement).getPropertyValue(name));

  /* ---- the board's words ---- */
  const covered = {};
  for (const [name, ranges] of Object.entries(COVERAGE)) {
    covered[name] = ranges.split(",").map((r) => r.split("-").map((h) => parseInt(h, 16)));
  }

  function typefaces(value, where, face) {
    for (const ch of value) {
      const code = ch.codePointAt(0);
      if (code === 10 || code === 9 || covered[face].some(([a, b = a]) => code >= a && code <= b)) continue;
      const key = face + code;
      if (lacking.has(key)) continue;
      lacking.add(key);
      warnings.push(`${where}: the character "${ch}" (U+${code.toString(16).toUpperCase().padStart(4, "0")}) is not in the film's typeface`);
    }
  }

  /* What the board gives, or "" and a problem when it is not text. */
  function str(value, where, field, needed = false) {
    if (typeof value === "string" && value.trim() !== "") return value;
    if (typeof value === "number") return String(value);
    if (value !== undefined && value !== null && value !== "") problems.push(`${where}: "${field}" is not a text`);
    else if (needed) problems.push(`${where}: "${field}" is missing`);
    return "";
  }

  function list(value, where, field, least, most) {
    if (value === undefined && least === 0) return [];
    if (!Array.isArray(value) || value.length < least) {
      problems.push(`${where}: "${field}" needs a list of at least ${least}`);
      return Array.isArray(value) ? value : [];
    }
    if (value.length > most) problems.push(`${where}: "${field}" holds ${value.length} items, at most ${most}`);
    return value.slice(0, most);
  }

  const object = (value) => (value !== null && typeof value === "object" ? value : {});

  /* An element holding a text of the board: set as text, measured, checked against the typeface. */
  function words(parent, cls, value, where, field, face = "sans") {
    const node = el(parent, "fit " + cls);
    node.textContent = value;
    typefaces(value, where, face);
    texts.push([node, where, field]);
    return node;
  }

  /* The place of a part to come, so that the frame is never half empty. */
  function ghost(parent, style) {
    const node = el(parent, "ghost");
    Object.assign(node.style, style);
    return node;
  }
  const hold = (node, t, scene, at) => appear(node, span(t, scene.start, 10) - span(t, at, 8));

  /* ---- shared timing ---- */
  function beats(scene, n) {
    const said = scene.phrases.length >= n && n > 0;
    return Array.from({ length: n }, (_, i) =>
      i === 0 ? scene.start + 2 : said ? Math.max(scene.start + 2, scene.phrases[i].from - 3) : scene.start + 2 + Math.round((i * scene.len * 0.62) / n));
  }
  const second = (scene) => (scene.phrases[1] ? scene.phrases[1].from : scene.start + Math.round(scene.len * 0.45));

  /* ---- the pieces: each builds its elements and returns draw(t) ---- */
  const PIECES = {};

  PIECES["before-after"] = (scene, root, where) => {
    const side = (cls, label, text, field) => {
      const card = el(root, "card side " + cls);
      const tag = el(card, "pill" + (field === "after" ? " pill-accent" : ""));
      if (label) words(tag, "", str(label, where, field + "Label"), where, field + "Label").style.whiteSpace = "nowrap";
      else tag.style.visibility = "hidden";
      words(card, "side-text", str(text, where, field, true), where, field);
      return { card, art: el(card, "side-art") };
    };
    const place = ghost(root, { left: "348px", top: "26px", width: "268px", height: "258px" });
    const before = side("side-before", scene.beforeLabel, scene.before, "before");
    const after = side("side-after", scene.afterLabel, scene.after, "after");
    const mess = [[0, 4, 96], [112, 12, 70], [30, 36, 150], [190, 40, 36], [6, 68, 60], [86, 62, 118]].map(([x, y, w]) => {
      const bar = el(before.art, "mess");
      Object.assign(bar.style, { left: x + "px", top: y + "px", width: w + "px" });
      return bar;
    });
    const ticks = [150, 118, 170].map((w) => {
      const row = el(after.art, "tick-row");
      const tick = svg(row, 22, 22, "tick", [["M6.5 11.5l3 3 6-6.5"]]);
      const line = el(row, "tick-line");
      line.style.width = w + "px";
      return { row, tick, line };
    });
    const disc = el(root, "arrow-disc");
    svg(disc, 24, 24, "stroke", [["M4 12h15M13 6l6 6-6 6"]]);
    const at = second(scene);
    return (t) => {
      rise(before.card, t, scene.start + 2, 0);
      hold(place, t, scene, at + 3);
      /* The past: only its drawn shapes grow quiet, its words stay readable. */
      before.art.style.opacity = String(n3(1 - 0.45 * span(t, at, 14)));
      /* Out of line, and still. */
      mess.forEach((bar, i) => move(bar, wave(0, 1, i * 0.31) * 6, wave(0, 1, i * 0.57) * 3, 1, ` rotate(${n3(wave(0, 1, i * 0.4) * 4)}deg)`));
      const d = span(t, at - 4, 14);
      appear(disc, span(t, at - 4, 5));
      move(disc, 0, 0, back(d));
      rise(after.card, t, at + 3, 1);
      ticks.forEach(({ tick, line }, i) => {
        const from = at + 16 + i * 9;
        tick.style.transform = `scale(${n3(back(span(t, from, 12)))})`;
        line.style.transformOrigin = "left";
        line.style.transform = `scaleX(${n3(out(span(t, from + 3, 16)))})`;
      });
    };
  };

  PIECES.steps = (scene, root, where) => {
    const items = list(scene.steps, where, "steps", 1, 5);
    const box = el(root, "steps");
    const cards = items.map((item, i) => {
      const { title, note } = object(item);
      const slot = el(box, "step-slot");
      const place = el(slot, "ghost step-ghost");
      const card = el(slot, "card step");
      el(card, "num").textContent = String(i + 1);
      const body = el(card, "step-words");
      words(body, "step-title", str(title, where, `steps ${i + 1} title`, true), where, `step ${i + 1} title`);
      const text = str(note, where, `steps ${i + 1} note`);
      if (text) words(body, "step-note", text, where, `step ${i + 1} note`);
      const done = el(card, "step-done");
      svg(done, 22, 22, "tick", [["M6.5 11.5l3 3 6-6.5"]]);
      return { card, place, done, num: card.firstChild };
    });
    const at = beats(scene, cards.length);
    return (t) => cards.forEach(({ card, place, done, num }, i) => {
      rise(card, t, at[i], i);
      hold(place, t, scene, at[i]);
      /* The last tick has no next step to follow: it is drawn, and seen, before the scene leaves. */
      const next = i + 1 < at.length ? at[i + 1] : scene.start + scene.len - 30;
      move(done, 0, 0, back(span(t, Math.max(at[i] + 16, next), 14)));
      move(num, 0, 0, t >= at[i] ? back(span(t, at[i] + 4, 14)) : 0);
    });
  };

  const GLYPHS = [
    "M4 5h16v14H4zM4 10h16",
    "M12 3l8 4.5v9L12 21l-8-4.5v-9zM4 7.5l8 4.5 8-4.5M12 12v9",
    "M5 12l5 5L19 7",
    "M12 4a8 8 0 1 0 0 16 8 8 0 0 0 0-16zM12 8v4l3 2",
    "M6 21V4h12l-3 4.5 3 4.5H6",
  ];

  PIECES.flow = (scene, root, where) => {
    const items = list(scene.boxes, where, "boxes", 2, 5);
    const n = Math.max(1, items.length), gap = n > 4 ? 24 : n > 3 ? 30 : 42;
    const width = Math.min(186, (600 - (n - 1) * gap) / n);
    const left = (640 - n * width - (n - 1) * gap) / 2;
    const links = svg(root, 640, 360, "links", []);
    const arrows = [];
    const boxes = items.map((item, i) => {
      const { title, note } = object(item);
      const x = left + i * (width + gap);
      if (i) {
        const link = svg(links, 640, 360, "stroke", [[`M${x - gap + 5} 152H${x - 6}M${x - 12} 146l6 6-6 6`]]);
        arrows.push(link);
      }
      const place = ghost(root, { left: x + "px", top: "52px", width: width + "px", height: "200px" });
      const card = el(root, "card box");
      Object.assign(card.style, { left: x + "px", width: width + "px" });
      const glyph = el(card, "glyph");
      svg(glyph, 24, 24, "stroke", [[GLYPHS[i % GLYPHS.length]]]);
      words(card, "box-title", str(title, where, `boxes ${i + 1} title`, true), where, `box ${i + 1} title`);
      const text = str(note, where, `boxes ${i + 1} note`);
      if (text) words(card, "box-note", text, where, `box ${i + 1} note`);
      return { card, glyph, place, lit: el(card, "box-lit"), centre: x + width / 2 };
    });
    const dot = el(root, "dot");
    const track = el(root, "track");
    Object.assign(track.style, { left: left + "px", width: 640 - 2 * left + "px" });
    const fill = el(track, "", "i");
    const at = beats(scene, boxes.length);
    return (t) => {
      boxes.forEach((b, i) => { rise(b.card, t, at[i], i); hold(b.place, t, scene, at[i]); });
      arrows.forEach((a, i) => appear(a, span(t, at[i + 1] - 2, 8)));
      /* The dot follows the boxes as they arrive, then stays on the last one, where the words end. */
      let x = boxes.length ? boxes[0].centre : 320;
      for (let i = 1; i < boxes.length; i++) x = mix(x, boxes[i].centre, inOut(span(t, at[i] - 6, 18)));
      dot.style.transform = `translate(${n3(x)}px, 52px) scale(${n3(1 + 0.12 * wave(t, 24))})`;
      appear(dot, span(t, at[0] + 8, 8));
      boxes.forEach((b) => {
        const near = clamp(1 - Math.abs(x - b.centre) / (width * 0.65)) * span(t, at[0] + 8, 8);
        appear(b.lit, near);
        b.glyph.style.transform = `translateY(${n3(-4 * near)}px) scale(${n3(1 + 0.08 * near)})`;
      });
      appear(track, span(t, at[0], 10));
      fill.style.transform = `scaleX(${n3(span(t, scene.start, scene.len))})`;
    };
  };

  function windowFrame(root, cls, title, where) {
    const win = el(root, "card win " + cls);
    const bar = el(win, "winbar");
    const lights = el(bar, "lights");
    for (let i = 0; i < 3; i++) el(lights, "", "i");
    if (title) words(bar, "win-title", title, where, "title");
    return win;
  }

  function pointer(parent) {
    return svg(parent, 22, 26, "pointer", [["M3 2v19l5.2-4.6 3.3 7.4 3.6-1.6-3.2-7.1h6.9z"]]);
  }

  /* A cursor that travels from one point to another, presses, and its ripple. */
  function press(cursor, ripple, t, at, from, to) {
    const p = inOut(span(t, at, GLIDE));
    const down = span(t, at + GLIDE - 2, 3) - span(t, at + GLIDE + 2, 5);
    const x = mix(from.x, to.x, p), y = mix(from.y, to.y, p) - Math.sin(p * Math.PI) * 12;
    move(cursor, x - 3, y - 2, 1 - 0.18 * down);
    const r = span(t, at + GLIDE, 15);
    ripple.style.transform = `translate(${n3(to.x)}px, ${n3(to.y)}px) scale(${n3(0.25 + 1.3 * out(r))})`;
    appear(ripple, t < at + GLIDE ? 0 : 1 - r);
  }

  PIECES.window = (scene, root, where) => {
    const win = windowFrame(root, "app", str(scene.title, where, "title", true), where);
    const side = el(win, "app-side");
    const items = list(scene.side, where, "side", 1, 5).map((name, i) => {
      const item = el(side, "app-item" + (i === 0 ? " on" : ""));
      el(item, "", "i");
      words(item, "", str(name, where, `side ${i + 1}`, true), where, `side item ${i + 1}`);
      return item;
    });
    const head = el(win, "app-head");
    const heading = str(scene.heading, where, "heading");
    if (heading) words(head, "app-heading", heading, where, "heading");
    else el(head, "app-heading");
    const button = el(head, "button");
    words(button, "", str(scene.button, where, "button", true), where, "button");
    const rows = el(win, "app-rows");
    const change = object(scene.change);
    const data = list(scene.rows, where, "rows", 1, 4);
    if (!Number.isInteger(change.row) || change.row < 0 || change.row >= data.length) {
      problems.push(`${where}: "change.row" is not one of the rows`);
    }
    let fresh = null, stale = null, changed = null;
    const made = data.map((item, i) => {
      const { text, tag } = object(item);
      const row = el(rows, "row");
      const face = (cls, label, pill, field, pillCls) => {
        const node = el(row, "row-face" + cls);
        el(node, "check");
        words(node, "row-text", label, where, field);
        if (pill) words(el(node, "pill " + pillCls), "", pill, where, field + " tag").style.whiteSpace = "nowrap";
        return node;
      };
      const label = str(text, where, `rows ${i + 1} text`, true), pill = str(tag, where, `rows ${i + 1} tag`);
      const first = face("", label, pill, `row ${i + 1}`, "pill-soft");
      if (i === change.row) {
        changed = row;
        stale = first;
        fresh = face(" changed", str(change.text, where, "change.text") || label, str(change.tag, where, "change.tag") || pill, "change", "pill-good");
      }
      return row;
    });
    const ripple = el(win, "ripple");
    const cursor = pointer(win);
    let target = { x: 480, y: 52 };
    const at = Math.max(scene.start + 24, second(scene) - GLIDE - 4);
    const draw = (t) => {
      const p = span(t, scene.start, 16);
      move(win, 0, 14 * (1 - back(p)), 0.96 + 0.04 * back(p));
      items.forEach((item, i) => { appear(item, span(t, scene.start + 4 + i * 3, 8)); move(item, -10 * (1 - out(span(t, scene.start + 4 + i * 3, 12))), 0); });
      made.forEach((row, i) => { appear(row, span(t, scene.start + 8 + i * 5, 8)); move(row, 0, 14 * (1 - back(span(t, scene.start + 8 + i * 5, 14)))); });
      press(cursor, ripple, t, at, { x: 300, y: 225 }, target);
      appear(cursor, span(t, at - 10, 8));
      move(button, 0, 0, 1 - 0.07 * (span(t, at + GLIDE - 2, 3) - span(t, at + GLIDE + 2, 6)));
      if (changed) {
        const q = out(span(t, at + GLIDE + 8, 14)), gone = span(t, at + GLIDE + 4, 5);
        appear(fresh, q);
        fresh.style.transform = `translateY(${n3(20 * (1 - q))}px)`;
        appear(stale, 1 - gone);
        stale.style.transform = `translateY(${n3(-14 * gone)}px)`;
        const bump = span(t, at + GLIDE + 5, 8) - span(t, at + GLIDE + 14, 12);
        changed.style.transform += ` scale(${n3(1 + 0.035 * bump)})`;
      }
    };
    draw.measure = () => {
      const b = button.getBoundingClientRect(), w = win.getBoundingClientRect();
      target = { x: b.left - w.left + b.width / 2, y: b.top - w.top + b.height / 2 + 3 };
    };
    return draw;
  };

  /* The faces of made-up people, never initials: drawings on a 64 by 64 square, no photo of anyone. */
  const disc = (x, y, r) => `M${x - r} ${y}a${r} ${r} 0 1 0 ${2 * r} 0a${r} ${r} 0 1 0 ${-2 * r} 0z`;
  const HAIR = [
    "M17 28a15 15 0 0 1 30 0c-6-6-24-6-30 0z",
    disc(32, 9, 6) + "M17 28a15 15 0 0 1 30 0c-8-5-22-5-30 0z",
    "M15 44V28a17 17 0 0 1 34 0v16h-6V28c-8 0-14-3-16-7-1 4-4 7-6 7v16z",
    "M17 28l2-12 6 6 3-10 5 8 5-8 3 10 6-6 2 12c-8-5-24-5-32 0z",
    [[19, 20], [26, 15], [34, 14], [41, 17], [46, 24], [17, 28], [47, 29]].map(([x, y]) => disc(x, y, 6)).join(""),
  ];
  const ASSISTANT = /^(claude|ergana|agent|assistant|ai|bot|ia)\b/i;

  function face(parent, name, i) {
    const eyes = disc(26, 29, 2) + disc(38, 29, 2);
    svg(parent, 64, 64, "", ASSISTANT.test(name.trim())
      ? [["M30 10h4v8h-4z" + disc(32, 9, 4) + "M22 16h20a8 8 0 0 1 8 8v14a8 8 0 0 1-8 8h-20a8 8 0 0 1-8-8v-14a8 8 0 0 1 8-8z", "face-ink"],
         [disc(25, 29, 3.5) + disc(39, 29, 3.5), "face-skin"], ["M26 38h12", "face-smile light"],
         ["M12 64c0-8 8-13 20-13s20 5 20 13z", "face-ink"]]
      : [["M8 64c0-13 10-18 24-18s24 5 24 18z", "face-ink"], ["M28 38h8v10h-8z" + disc(32, 28, 14), "face-skin"],
         [HAIR[i % HAIR.length], "face-ink"], [eyes, "face-line"], ["M27 35q5 4 10 0", "face-smile"]]);
  }

  PIECES.chat = (scene, root, where) => {
    const win = windowFrame(root, "chat", str(scene.title, where, "title"), where);
    const box = el(win, "chat-list");
    const names = [];
    const items = list(scene.messages, where, "messages", 1, 4).map((item, i) => {
      const { from, text, me } = object(item);
      const name = str(from, where, `messages ${i + 1} from`, true);
      if (!me && !names.includes(name)) names.push(name);
      const msg = el(box, "msg" + (me ? " me" : ""));
      face(el(msg, "avatar tone-" + (Math.max(0, names.indexOf(name)) % 3)), name, me ? 0 : 1 + names.indexOf(name));
      const column = el(msg, "bubble-col");
      words(column, "from", name, where, `message ${i + 1} from`);
      const bubble = el(column, "bubble");
      words(bubble, "", str(text, where, `messages ${i + 1} text`, true), where, `message ${i + 1}`);
      const typing = el(msg, "typing");
      const dots = [0, 1, 2].map(() => el(typing, "", "i"));
      return { msg, column, bubble, typing, dots, avatar: msg.firstChild };
    });
    const at = beats(scene, items.length);
    if (at.length) at[0] = scene.start + 6;
    for (let i = 1; i < at.length; i++) at[i] = Math.max(at[i], at[i - 1] + 16);
    return (t) => {
      const p = span(t, scene.start, 16);
      move(win, 0, 14 * (1 - back(p)), 0.96 + 0.04 * back(p));
      items.forEach((m, i) => {
        const shown = span(t, at[i], 6), q = span(t, at[i], 14);
        appear(m.avatar, span(t, at[i] - (i ? 12 : 4), 6));
        appear(m.column, shown);
        move(m.bubble, 0, 0, 0.75 + 0.25 * back(q));
        move(m.column, 0, 12 * (1 - out(q)));
        appear(m.typing, i ? span(t, at[i] - 12, 4) - span(t, at[i] - 2, 2) : 0);
        m.dots.forEach((dot, d) => move(dot, 0, -3 * Math.max(0, wave(t, 14, -d * 0.18))));
      });
    };
  };

  PIECES.terminal = (scene, root, where) => {
    const win = windowFrame(root, "term", str(scene.title, where, "title"), where);
    const body = el(win, "term-body");
    let lines = 0;
    const blocks = list(scene.commands, where, "commands", 1, 11).map((item, i) => {
      const { command, output } = object(item);
      const row = el(body, "tline cmd");
      el(row, "prompt", "span").textContent = "$";
      const text = str(command, where, `commands ${i + 1} command`, true);
      const typed = words(row, "", text, where, `command ${i + 1}`, "mono");
      const caret = el(row, "caret");
      const outputs = list(output, where, `commands ${i + 1} output`, 0, 11).map((line, j) => {
        const out_ = el(body, "tline out");
        words(out_, "", str(line, where, `commands ${i + 1} output ${j + 1}`), where, `output of command ${i + 1}`, "mono");
        return out_;
      });
      lines += 1 + outputs.length;
      return { row, typed, caret, outputs, text: Array.from(text) };
    });
    const longest = Math.max(20, ...Array.from(body.querySelectorAll(".fit"), (node) => Array.from(node.textContent).length + 3));
    const height = Math.max(token("--term-line-min"), Math.min(token("--term-line-max"), Math.floor(226 / Math.max(1, lines))));
    body.style.fontSize = n3(Math.max(token("--text-code-min"), Math.min(token("--text-code-max"), height * 0.62, 505 / (longest * 0.6)))) + "px";
    body.style.setProperty("--tline", height + "px");
    if (lines > 11) problems.push(`${where}: the terminal holds ${lines} lines, at most 11`);
    const at = beats(scene, blocks.length);
    if (at.length) at[0] = scene.start + 8;
    const typing = blocks.map((b) => Math.min(30, Math.max(8, Math.round(b.text.length * 0.9))));
    for (let i = 1; i < at.length; i++) at[i] = Math.max(at[i], at[i - 1] + typing[i - 1] + 4 + 3 * blocks[i - 1].outputs.length);
    return (t) => {
      const p = span(t, scene.start, 16);
      move(win, 0, 14 * (1 - back(p)), 0.96 + 0.04 * back(p));
      blocks.forEach((b, i) => {
        appear(b.row, i === 0 ? span(t, scene.start, 6) : span(t, at[i], 3));
        b.typed.textContent = b.text.slice(0, Math.floor(span(t, at[i], typing[i]) * b.text.length)).join("");
        const current = i === blocks.length - 1 || t < at[i + 1];
        const busy = t >= at[i] && t < at[i] + typing[i];
        appear(b.caret, current && (busy || Math.floor(t / 14) % 2 === 0) ? 1 : 0);
        b.outputs.forEach((line, j) => {
          const q = span(t, at[i] + typing[i] + 4 + j * 3, 8);
          appear(line, q);
          move(line, -8 * (1 - out(q)), 0);
        });
      });
    };
  };

  PIECES.numbers = (scene, root, where) => {
    const items = list(scene.figures, where, "figures", 1, 3);
    const n = Math.max(1, items.length), gap = 16;
    const width = n === 1 ? 340 : n === 2 ? 270 : 189;
    const left = (640 - n * width - (n - 1) * gap) / 2;
    const format = (value, decimals) => new Intl.NumberFormat(window.FILM.lang, { minimumFractionDigits: decimals, maximumFractionDigits: decimals }).format(value);
    const figures = items.map((item, i) => {
      const { value, label, prefix, suffix } = object(item);
      const x = left + i * (width + gap) + "px";
      const place = ghost(root, { left: x, top: "34px", width: width + "px", height: "244px" });
      const card = el(root, "card figure");
      Object.assign(card.style, { left: x, width: width + "px" });
      const number = typeof value === "number" && Number.isFinite(value) ? value : 0;
      if (number !== value) problems.push(`${where}: "figures ${i + 1} value" is not a number`);
      const decimals = Math.min(2, (String(number).split(".")[1] || "").length);
      const before = str(prefix, where, "prefix"), after = str(suffix, where, "suffix");
      const show = (v) => before + format(v, decimals) + after;
      const big = words(card, "value", show(number), where, `figure ${i + 1} value`);
      words(card, "value-label", str(label, where, `figures ${i + 1} label`, true), where, `figure ${i + 1} label`);
      /* Ornament only, round in every card: nothing that could be read as a measure. */
      const orbs = [el(card, "orb orb-a"), el(card, "orb orb-b")];
      const accent = el(card, "accent", "div");
      card.insertBefore(accent, card.querySelector(".value-label"));
      return { card, place, big, show, number, orbs, accent };
    });
    /* One size for all the figures: the largest at which the longest still fits its card. */
    const longest = Math.max(2, ...figures.map((f) => Array.from(f.show(f.number)).length));
    const type = Math.max(token("--text-figure-min"), Math.min(token(["--text-figure-max-1", "--text-figure-max-2", "--text-figure-max-3"][n - 1]), Math.floor((width - 22) / (longest * 0.58))));
    figures.forEach((f) => { f.big.style.fontSize = type + "px"; });
    const at = beats(scene, figures.length);
    return (t) => figures.forEach((f, i) => {
      rise(f.card, t, at[i], i);
      hold(f.place, t, scene, at[i]);
      const p = out(span(t, at[i] + 4, 34));
      f.big.textContent = f.show(p >= 1 ? f.number : Math.round(f.number * p * 100) / 100 === f.number ? f.number : Math.trunc(f.number * p));
      f.accent.style.transform = `scaleX(${n3(back(span(t, at[i] + 14, 22)))})`;
      move(f.big, 0, 0, 1 + 0.06 * (span(t, at[i] + 32, 8) - span(t, at[i] + 40, 14)));
      f.orbs.forEach((orb, j) => move(orb, wave(0, 1, i * 0.3 + j * 0.5) * 12, wave(0, 1, i * 0.2) * 10));
    });
  };

  PIECES.screen = (scene, root, where, sizes) => {
    const shots = list(scene.pictures, where, "pictures", 1, 2000)
      .map(object).filter((p) => sizes.has(p.src)).map((p) => ({ src: p.src, at: scene.start + (Number(p.at) || 0), cut: p.cut === true }));
    if (shots.some((s, i) => i && s.at < shots[i - 1].at)) problems.push(`${where}: the pictures are not in the order of their times`);
    if (!shots.length) return () => {};
    const given = object(scene.size);
    const size = given.w > 0 && given.h > 0 ? { w: given.w, h: given.h } : sizes.get(shots[0].src);
    const title = str(scene.title, where, "title");
    const BAR = 23, MAX = { w: 604, h: 262 };
    const fit = Math.min(MAX.w / size.w, MAX.h / size.h);
    const win = windowFrame(root, "screen", title, where);
    win.classList.remove("card", "win");
    win.style.width = Math.max(240, fit * size.w) + "px";
    const view = el(win, "view");
    const under = el(view, "", "img"), over = el(view, "", "img");
    for (const img of [under, over]) { img.alt = ""; img.style.width = size.w + "px"; img.style.height = size.h + "px"; }
    const ring = el(view, "ring"), ripple = el(view, "ripple"), cursor = pointer(view);

    const boxOf = (b, i) => {
      const box = object(b);
      if ([box.x, box.y, box.w, box.h].every(Number.isFinite) && box.w > 0 && box.h > 0) return box;
      problems.push(`${where}: move ${i + 1} has no box {x, y, w, h}`);
      return null;
    };
    const wide = { s: fit, x: size.w / 2, y: size.h / 2 };
    const zooms = [], rings = [], clicks = [];
    let camera = wide, last = -1, from = null;
    list(scene.moves, where, "moves", 0, 200).map(object).forEach((m, i) => {
      const at = scene.start + (Number(m.at) || 0);
      if (at < last) problems.push(`${where}: move ${i + 1} comes before the move before it`);
      last = at;
      if (m.do === "wide") { zooms.push({ at, from: camera, to: wide }); camera = wide; return; }
      if (!["zoom", "highlight", "cursor"].includes(m.do)) { problems.push(`${where}: move ${i + 1} does nothing known`); return; }
      const box = boxOf(m.box, i);
      if (!box) return;
      const centre = { x: box.x + box.w / 2, y: box.y + box.h / 2 };
      if (m.do === "zoom") {
        const auto = Math.min(fit * 2.6, (0.75 * MAX.w) / box.w, (0.75 * MAX.h) / box.h);
        const to = { s: Math.max(fit, m.scale > 0 ? m.scale : auto), ...centre };
        zooms.push({ at, from: camera, to });
        camera = to;
      } else if (m.do === "highlight") {
        const next = shots.find((s) => s.at > at && !s.cut);
        const until = Number.isFinite(m.until) ? scene.start + m.until : next ? next.at : Infinity;
        if (rings.length) rings[rings.length - 1].until = Math.min(rings[rings.length - 1].until, at);
        rings.push({ at, until, box });
      } else {
        clicks.push({ at, from: from || { x: Math.min(size.w * 0.94, centre.x + size.w * 0.22), y: Math.min(size.h * 0.92, centre.y + size.h * 0.3) }, to: centre });
        from = centre;
      }
    });

    let loaded = ["", ""];
    const set = async (img, index, src) => {
      if (loaded[index] !== src) {
        loaded[index] = src;
        img.src = src;
      }
      await img.decode();
    };

    return (t) => {
      /* The camera: a scale (stage px per unit) and the point of the picture it centres. */
      let s = fit, cx = size.w / 2, cy = size.h / 2;
      for (const z of zooms) {
        if (t < z.at) break;
        const p = inOut(span(t, z.at, ZOOM));
        s = mix(z.from.s, z.to.s, p); cx = mix(z.from.x, z.to.x, p); cy = mix(z.from.y, z.to.y, p);
      }
      const W = Math.min(MAX.w, s * size.w), H = Math.min(MAX.h, s * size.h);
      const x = clamp(W / 2 - s * cx, W - s * size.w, 0), y = clamp(H / 2 - s * cy, H - s * size.h, 0);
      const enter = span(t, scene.start, 18);
      Object.assign(win.style, { left: n3((640 - W - 2) / 2) + "px", top: n3(152 - (H + BAR + 2) / 2) + "px", width: n3(W + 2) + "px", height: n3(H + BAR + 2) + "px" });
      move(win, 0, 16 * (1 - back(enter)), 0.95 + 0.05 * back(enter));
      Object.assign(view.style, { width: n3(W) + "px", height: n3(H) + "px" });
      const on = (point) => ({ x: x + s * point.x, y: y + s * point.y });

      let now = 0;
      while (now + 1 < shots.length && shots[now + 1].at <= t) now++;
      const q = now && !shots[now].cut ? span(t, shots[now].at, SWAP) : 1;
      for (const img of [under, over]) move(img, x, y, s);
      appear(under, q < 1 ? 1 : 0);
      over.style.opacity = String(n3(q));

      const r = [...rings].reverse().find((ring) => ring.at <= t && t < ring.until + 6);
      if (r) {
        /* It closes on its target once, gently, then holds; placed by a transform, it follows the camera between pixels. */
        const at = on(r.box), pad = 4 + 6 * (1 - soft(span(t, r.at, 14)));
        Object.assign(ring.style, { width: n3(s * r.box.w + 2 * pad) + "px", height: n3(s * r.box.h + 2 * pad) + "px" });
        move(ring, at.x - pad, at.y - pad);
      }
      appear(ring, r ? soft(span(t, r.at, 10)) - span(t, r.until, 6) : 0);

      let c = null;
      for (const click of clicks) if (click.at - 8 <= t) c = click;
      if (c) {
        const from_ = on(c.from);
        press(cursor, ripple, t, c.at, { x: clamp(from_.x, 8, W - 24), y: clamp(from_.y, 8, H - 30) }, on(c.to));
        appear(cursor, c === clicks[0] ? span(t, c.at - 8, 8) : 1);
      } else {
        appear(cursor, 0);
        appear(ripple, 0);
      }
      return Promise.all([set(over, 1, shots[now].src), q < 1 ? set(under, 0, shots[now - 1].src) : null]);
    };
  };

  /* ---- the closing, the title ---- */
  /* The company's colours, for the whole film, and its typeface, for the title. */
  async function dress(data) {
    const look = object(data.look);
    for (const name of LOOK) if (typeof look[name] === "string") document.documentElement.style.setProperty(name, look[name]);
    if (!data.font) return;
    try {
      const face = new FontFace("FilmTitle", Uint8Array.from(atob(data.font), (c) => c.charCodeAt(0)), { weight: "100 900" });
      document.fonts.add(await face.load());
    } catch {
      problems.push("title: the font cannot be read");
    }
  }

  async function image(parent, cls, src, field) {
    if (!src) return null;
    if (typeof src !== "string" || !src.startsWith("data:image/")) {
      problems.push(`title: the ${field} is not a data:image address`);
      return null;
    }
    const img = el(parent, cls, "img");
    img.src = src;
    try {
      await img.decode();
    } catch {
      problems.push(`title: the ${field} cannot be read`);
    }
    return img;
  }

  async function buildTitle(layer, data) {
    const hero = el(layer, "hero");
    const glow = el(hero, "glow");
    const picture = await image(hero, "hero-picture", data.picture, "picture");
    const box = el(hero, "hero-text");
    el(box, "rule");
    words(box, "hero-title", str(data.title, "title", "title", true), "title", "title");
    const sub = str(data.subtitle, "title", "subtitle");
    if (sub) words(box, "hero-sub", sub, "title", "subtitle");
    return { glow, shown: [picture, box].filter(Boolean), logo: await image(hero, "hero-logo", data.logo, "logo") };
  }

  PIECES.closing = (scene, root, where) => {
    const halos = [0, 1, 2].map(() => el(root, "halo"));
    const shapes = [["closing-art-1", [46, 96, 70]], ["closing-art-2", [34, 90, 108]]].map(([cls, widths]) => {
      const card = el(root, "card mini " + cls);
      widths.forEach((w, i) => { el(card, i ? "skeleton" : "skeleton skeleton-accent").style.width = w + "px"; });
      return card;
    });
    const panel = el(root, "card closing-panel");
    const box = el(panel, "closing-box");
    const title = words(box, "closing-title", str(scene.title, where, "title", true), where, "title");
    const link = str(scene.link, where, "link");
    let pill = null;
    if (link) {
      pill = el(box, "closing-link");
      words(pill, "", link, where, "link");
    }
    const [from, then] = [scene.start, Math.max(scene.start + 14, second(scene) - 6)];
    return (t) => {
      const q = span(t, scene.start, 18);
      move(panel, 0, 16 * (1 - back(q)), 0.94 + 0.06 * back(q));
      halos.forEach((halo, i) => {
        const u = ((t - from) / 75 + i / 3) % 1, p = u < 0 ? u + 1 : u;
        halo.style.transform = `scale(${n3(0.55 + 1.5 * p)})`;
        halo.style.opacity = String(n3(Math.sin(p * Math.PI)));
      });
      shapes.forEach((card, i) => {
        const p = out(span(t, from, 24));
        card.style.transform = `translate(${n3((i ? 1 : -1) * 60 * (1 - p))}px, 0px) rotate(${i ? 7 : -8}deg)`;
      });
      rise(title, t, from + 2, 0);
      if (pill) rise(pill, t, then, 2);
    };
  };

  /* ---- subtitles ---- */
  function chunks(text) {
    const lines = [];
    let line = [], width = 0;
    /* French spaces that must not break (before : ; ! ?) keep their words together. */
    const spaced = [];
    for (const word of text.split(/[ \t\n]+/).filter(Boolean)) {
      /* A French mark stays with the word it belongs to. */
      if (spaced.length && (/^[:;!?\u00bb]+[.,]?$/.test(word) || spaced[spaced.length - 1] === "\u00ab")) spaced[spaced.length - 1] += "\u00a0" + word;
      else spaced.push(word);
    }
    for (const word of spaced) {
      if (line.length && width + 1 + word.length > CAPTION_CHARS) { lines.push(line); line = []; width = 0; }
      width += (line.length ? 1 : 0) + word.length;
      line.push(word);
    }
    if (line.length) lines.push(line);
    const out_ = [];
    for (let i = 0; i < lines.length; i += CAPTION_LINES) out_.push(balanced(lines.slice(i, i + CAPTION_LINES)));
    return out_;
  }

  /* The same words cut where the longer of the two lines is the shortest, never one word left alone below. */
  function balanced(part) {
    if (part.length < 2) return part;
    const all = part.flat();
    let best = part, width = Infinity;
    for (let i = 1; i < all.length; i++) {
      const cut = [all.slice(0, i), all.slice(i)], wide = Math.max(...cut.map((line) => line.join(" ").length));
      if (wide < width) { best = cut; width = wide; }
    }
    return best;
  }

  function buildCaptions(parent, phrases, over) {
    const weight = (word) => word.length + 1;
    const made = [];
    phrases.forEach(({ from, to, text, where }, i) => {
      const parts = chunks(text);
      const sum = (part) => part.flat().reduce((a, w) => a + weight(w), 0);
      const total = parts.reduce((a, part) => a + sum(part), 0);
      const hold = Math.min(to + 12, i + 1 < phrases.length ? phrases[i + 1].from : to + 12);
      let done = 0;
      parts.forEach((part, c) => {
        const box = el(parent, "caption");
        const start = from + ((to - from) * done) / total;
        let acc = done;
        const spans = [];
        for (const line of part) {
          const row = el(box, "caption-line", "span");
          line.forEach((word, w) => {
            if (w) row.appendChild(document.createTextNode(" "));
            const node = el(row, "word", "span");
            node.textContent = word;
            spans.push({ node, at: from + ((to - from) * acc) / total });
            acc += weight(word);
          });
          typefaces(line.join(" "), where, "sans");
          texts.push([row, where, "subtitle"]);
        }
        done += sum(part);
        const end = c === parts.length - 1 ? Math.min(over, Math.max(to, hold)) : from + ((to - from) * done) / total;
        made.push({ box, spans, start: c ? start : from, end });
      });
    });
    return (t) => {
      let shown = null;
      for (const m of made) if (m.start <= t && t < m.end) shown = m;
      for (const m of made) {
        m.box.style.visibility = m === shown ? "visible" : "hidden";
        for (const s of m.spans) s.node.classList.toggle("said", t >= s.at);
        if (m === shown) m.box.style.transform = `translateY(${n3(5 * (1 - out(span(t, m.start, 6))))}px)`;
      }
    };
  }

  /* ---- the film ---- */
  function measure() {
    const seen = new Set();
    for (const [node, where, field] of texts) {
      const r = node.getBoundingClientRect();
      const caption = node.classList.contains("caption-line");
      const over = node.scrollWidth > node.clientWidth + 1 || node.scrollHeight > node.clientHeight + 2;
      const outside = r.width > 0 && (r.left < (caption ? 8 : 0) || r.right > (caption ? 632 : 640) || r.top < 0 || r.bottom > (caption ? 360 : 300));
      const line = `${where}: the ${field} does not fit its box`;
      if ((over || outside) && !seen.has(line)) { seen.add(line); problems.push(line); }
    }
    texts = [];
  }

  async function pictures(scenes) {
    const sizes = new Map();
    for (const [i, scene] of scenes.entries()) {
      if (scene.kind !== "screen" || !Array.isArray(scene.pictures)) continue;
      for (const [j, picture] of scene.pictures.entries()) {
        const src = object(picture).src;
        if (sizes.has(src)) continue;
        const where = `scene ${i + 1} (screen)`;
        if (typeof src !== "string" || !src.startsWith("data:image/")) { problems.push(`${where}: picture ${j + 1} is not a data:image address`); continue; }
        const img = new Image();
        img.src = src;
        try {
          await img.decode();
          sizes.set(src, { w: img.naturalWidth || 1, h: img.naturalHeight || 1 });
        } catch {
          problems.push(`${where}: picture ${j + 1} cannot be read`);
        }
      }
    }
    return sizes;
  }

  async function build() {
    const data = object(window.FILM);
    const scenes = list(data.scenes, "film", "scenes", 1, 60).map(object);
    const total = Number.isInteger(data.total) && data.total > 0 ? data.total : 0;
    if (!total) problems.push("film: \"total\" is not a number of frames");
    film.total = total;
    document.documentElement.lang = data.lang === "fr" ? "fr" : "en";
    await dress(data);
    await Promise.all(["400 14px FilmSans", "700 14px FilmSans", "400 14px FilmMono"].map((f) => document.fonts.load(f)));
    const sizes = await pictures(scenes);

    const ground = document.getElementById("ground");
    el(ground, "grid");
    const blobs = ["a", "b", "c"].map((x) => el(ground, "blob blob-" + x));
    /* The ground never moves: only what a scene shows does. */
    blobs.forEach((blob, i) => move(blob, wave(0, 1, i * 0.31) * 50, wave(0, 1, i * 0.17) * 34));

    const parent = document.getElementById("scenes");
    const phrases = [];
    const ending = OUTRO + (data.logo ? LOGO : 0), over = total - ending;
    const layers = scenes.map((scene, i) => {
      const where = `scene ${i + 1} (${typeof scene.kind === "string" ? scene.kind : "?"})`;
      const layer = el(parent, "scene"), content = el(layer, "content");
      const prior = i ? scenes[i - 1] : null;
      const start = Number(scene.start), len = Number(scene.len);
      if (!Number.isInteger(start) || !Number.isInteger(len) || len < 1 || start !== (prior ? prior.start + prior.len : TITLE)) {
        problems.push(`${where}: its "start" and "len" do not follow the ${prior ? "scene" : "title"} before it`);
      }
      const said = (Array.isArray(scene.phrases) ? scene.phrases : []).map(object)
        .filter((p) => Number.isFinite(p.from) && Number.isFinite(p.to) && p.to > p.from);
      if (said.length !== (Array.isArray(scene.phrases) ? scene.phrases.length : 0)) problems.push(`${where}: a phrase has no "from" and "to" frames`);
      for (const p of said) phrases.push({ from: p.from, to: p.to, text: str(p.text, where, "phrase", true), where });
      const timed = { ...scene, start, len, phrases: said };
      const piece = Object.prototype.hasOwnProperty.call(PIECES, scene.kind) ? PIECES[scene.kind] : null;
      let draw = null;
      try {
        if (piece) draw = piece(timed, content, where, sizes);
        else problems.push(`${where}: unknown kind of scene`);
      } catch (error) {
        problems.push(`${where}: cannot be drawn: ${error.message}`);
      }
      return { layer, content, start, len, draw };
    });
    if (layers.length) {
      const end = layers[layers.length - 1];
      if (total && total !== end.start + end.len + ending) problems.push("film: \"total\" is not the end of the last scene and the closing");
    }

    const front = el(parent, "scene"), inner = el(front, "content");
    const hero = await buildTitle(inner, data);
    front.style.visibility = "visible";

    const captions = buildCaptions(document.getElementById("captions"), phrases, over);

    /* Everything is measured in its final state, before the first frame moves anything. */
    for (const l of layers) l.layer.style.visibility = "visible";
    for (const box of document.querySelectorAll(".caption")) box.style.visibility = "visible";
    measure();
    for (const l of layers) if (l.draw && l.draw.measure) l.draw.measure();

    drawers.push((t) => {
      /* The title: still, then fading over the first scene. At the end the last scene darkens slowly into the deep
         ground, the picture and the words come up out of it, and stay, or give way to the logo. */
      const gone = span(t, TITLE - TITLE_FADE - 1, TITLE_FADE + 1), closing = t >= over;
      const seen = closing ? inOut(span(t, over + 32, 30)) * (hero.logo ? 1 - inOut(span(t, over + OUTRO, 18)) : 1) : 1;
      fade(front, closing ? inOut(span(t, over, 42)) : 1 - inOut(gone));
      inner.style.transform = !closing && gone > 0 ? `scale(${n3(1 + 0.06 * inOut(gone))})` : "none";
      for (const node of [...hero.shown, hero.glow]) node.style.opacity = String(n3(seen));
      if (hero.logo) appear(hero.logo, span(t, over + OUTRO + 14, 14));
    });

    drawers.push((t) => Promise.all(layers.map((l, i) => {
      const fadeIn = i ? FADE : TITLE_FADE;
      const last = i === layers.length - 1;
      const from = l.start - fadeIn, to = l.start + l.len;
      if (t < from || (!last && t >= to)) {
        l.layer.style.visibility = "hidden";
        return null;
      }
      const p = out(span(t, from, fadeIn));
      const q = last ? 0 : span(t, to - FADE, FADE);
      l.layer.style.visibility = "visible";
      /* The outgoing scene stays whole under the incoming one's first half, then leaves: no grey dip between them. */
      l.layer.style.opacity = String(n3(p * (1 - inOut(q))));
      /* A scene comes in, then holds still: the camera moves only to go to its content. */
      l.content.style.transform = `translateY(${n3(14 * (1 - p) - 10 * q)}px) scale(${n3(0.97 + 0.03 * p)})`;
      return l.draw ? l.draw(t) : null;
    })));
    drawers.push(captions);
  }

  async function seek(ms) {
    const t = Math.round(ms * FPS) / 1000;
    await Promise.all(drawers.map((draw) => draw(t)));
  }

  build()
    .then(() => seek(0))
    .catch((error) => { problems.push(`film: cannot be drawn: ${error.message}`); })
    .then(() => { film.ready = true; });
})();
