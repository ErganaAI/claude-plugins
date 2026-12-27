// The stylesheet block of the pattern engine (DR-0466.D1, engine 6): what a rule of language "css" may say about a
// stylesheet. pattern-engine.mjs runs such a rule with run(); the parsers are postcss's, postcss-scss's and
// postcss-less's, bundled in vendor/stylesheet-parsers.cjs (vendor/README.md), which never read another file.
//
//   rule  {engine: 6, language: "css", files: {extensions: [".css"|".scss"|".less"|".vue"], name?: S},
//          where?: [P], report: {node: Q, once?: bool}}
//   P     {name: S} | {segment: S} | {lang: [name]} | {has: Q} | {lacks: Q} | {not: P} | {all: [P]} | {any: [P]}
//   Q     {at: {name: [name], enclosing?: {name: [name], present?: bool}, facts?: F}} | {any: [Q]}
//   F     {has_comma?: bool, names?: {some?: [name], none?: [name]}, modules?: {some?: [name], none?: [name]},
//          animated?: bool, repeats_sibling?: bool}
//
// A stylesheet is a .css, .scss or .less file, or one <style> block of a .vue file; `where`, `has`, `lacks` and
// `once` hold per stylesheet. Its lang is the file's extension or the block's lang attribute (css when none); a block
// whose lang is not css, postcss, pcss, scss or less is not read. `at` matches an at-rule whose name is one of the
// list (a Less variable or mixin call is not an at-rule); `enclosing` holds when some at-rule around it (any number
// of levels up) is named one of its list, or, present false, none is. The facts, each a yes or a no:
//   has_comma        its prelude holds a comma outside quotes, parentheses and brackets (`@variant hover, focus`);
//   names            the prelude's plain identifiers outside quotes, parentheses and brackets (`@import "x" reference`:
//                    reference); `some` holds when one of the list is there, `none` when none is;
//   modules          what @import, @use and @reference load: the prelude's first quoted string or url() (`tailwindcss`),
//                    `some` / `none` as names; any other at-rule loads none;
//   animated         a @keyframes whose name the value of an --animate-* variable of a @theme block of the same
//                    stylesheet starts with, when that @theme block holds no @keyframes of that name;
//   repeats_sibling  its block holds only declarations, at least one, the same (property and value, white space made
//                    one, in any order) as an earlier sibling at-rule of the same name holding only declarations.
// Every comparison with the rule is exact equality with its closed lists: no regular expression, prefix or substring.
// A finding is the check's id, the file and the at-rule's line, never a word of the stylesheet; a parser's error, which
// quotes the stylesheet, is caught where the parser is called and counts as an unparsed file, its message dropped.
// Every scan of the stylesheet's text is linear; every node visited, every ancestor and every sibling compared costs
// one step of the node budget (env.tick), and the tree is walked without recursion.
import { createRequire } from "node:module";
import path from "node:path";

const require = createRequire(import.meta.url);
let parsers = null;
const PARSER = { css: "css", postcss: "css", pcss: "css", scss: "scss", less: "less" };
export const READ = /\.(css|scss|less|vue)$/i;
const MODULE_RULES = new Set(["import", "use", "reference"]);
// postcss-scss 4.0.9 is quadratic on unclosed parentheses (128 KB of them parse in about 2 s, 5 MB in half an hour):
// a larger scss stylesheet counts as unparsed. css and less parse in linear time up to the 5 MB file limit.
// ponytail: a size cap, not a fix of the parser; lift it if a linear scss parser replaces postcss-scss.
export const MAX_SCSS = 128 * 1024;

// ASCII upper case only, so every index of the result is the same index of the text (toLowerCase() changes the length
// of some letters).
const ascii = (text) => text.replace(/[A-Z]+/g, (m) => m.toLowerCase());
const blank = (c) => c === " " || c === "\t" || c === "\n" || c === "\r" || c === "\f";

// The <style> blocks of a .vue file, {text, line, lang}, by indexOf: one pass however many tags the file holds, and no
// block at all from a tag that has no end or no closing tag after it.
function styleBlocks(text, tick) {
  const out = [];
  const lower = ascii(text);
  let from = 0;
  let line = 1;
  let counted = 0;
  for (;;) {
    tick();
    const open = lower.indexOf("<style", from);
    if (open === -1) break;
    const after = lower.charAt(open + 6);
    if (after !== ">" && after !== "/" && !blank(after)) {
      from = open + 6;
      continue;
    }
    const end = lower.indexOf(">", open);
    if (end === -1) {
      out.partial = true;
      break;
    }
    let close = lower.indexOf("</style", end);
    while (close !== -1 && lower.charAt(close + 7) !== ">" && !blank(lower.charAt(close + 7))) close = lower.indexOf("</style", close + 7);
    if (close === -1) {
      out.partial = true;
      break;
    }
    out.partial ||= /\ssrc\s*=/.test(lower.slice(open + 6, end));
    for (let i = counted; i < end; i++) if (text.charCodeAt(i) === 10) line += 1;
    counted = end;
    out.push({ text: text.slice(end + 1, close), line, lang: langOf(lower.slice(open + 6, end)) });
    from = close + 7;
  }
  return out;
}

// The lang attribute of a <style> tag's attributes (already lower case), or "css": one pass over the attributes.
function langOf(attrs) {
  let lang = "css";
  let i = 0;
  while (i < attrs.length) {
    while (i < attrs.length && (blank(attrs.charAt(i)) || attrs.charAt(i) === "/")) i += 1;
    const from = i;
    while (i < attrs.length && !blank(attrs.charAt(i)) && attrs.charAt(i) !== "=" && attrs.charAt(i) !== "/") i += 1;
    const name = attrs.slice(from, i);
    while (blank(attrs.charAt(i))) i += 1;
    if (attrs.charAt(i) !== "=") continue;
    i += 1;
    while (blank(attrs.charAt(i))) i += 1;
    const quote = attrs.charAt(i) === '"' || attrs.charAt(i) === "'" ? attrs.charAt(i) : "";
    const start = quote ? i + 1 : i;
    i = start;
    while (i < attrs.length && (quote ? attrs.charAt(i) !== quote : !blank(attrs.charAt(i)))) i += 1;
    if (name === "lang" && (!quote || i < attrs.length)) lang = attrs.slice(start, i).trim() || "css";
    if (quote) i += 1;
  }
  return lang;
}

// The stylesheets of a file: [{root, lang, offset}] (offset: the lines before its first; `partial` on the list when a
// style block was not read: another language, a src, no closing tag), or null when one the
// engine reads cannot be parsed (the parser's error, which quotes the stylesheet, is dropped here).
export function sheets(file, text, tick) {
  const ext = path.extname(file).slice(1).toLowerCase();
  const blocks = ext === "vue" ? styleBlocks(text, tick) : [{ text, line: 1, lang: ext }];
  const out = [];
  out.partial = Boolean(blocks.partial);
  for (const b of blocks) {
    const parser = Object.hasOwn(PARSER, b.lang) ? PARSER[b.lang] : null;
    if (!parser) {
      out.partial = true;
      continue;
    }
    if (parser === "scss" && b.text.length > MAX_SCSS) return null;
    tick();
    try {
      parsers ||= require("./vendor/stylesheet-parsers.cjs");
      out.push({ root: parsers[parser](b.text, {}), lang: b.lang, offset: b.line - 1 });
    } catch {
      return null;
    }
  }
  return out;
}

// The nodes under `root` in document order, without recursion (a deeply nested stylesheet never overflows the stack),
// each one step of the node budget; `visit` returning true ends the walk.
function walk(root, tick, visit) {
  const stack = [[root, 0]];
  while (stack.length) {
    const top = stack[stack.length - 1];
    const kids = top[0].nodes;
    if (!kids || top[1] >= kids.length) {
      stack.pop();
      continue;
    }
    const n = kids[top[1]];
    top[1] += 1;
    tick();
    if (visit(n)) return;
    stack.push([n, 0]);
  }
}

const isAt = (n) => n.type === "atrule" && !n.variable && !n.mixin;

// The prelude's words outside quotes, parentheses and brackets, its first quoted string or url() argument, and
// whether a comma sits at its top level: one pass, no backtracking.
function prelude(text) {
  const names = [];
  let comma = false;
  let module = null;
  let depth = 0;
  let word = "";
  const flush = () => {
    if (word && /^-?[A-Za-z_][\w-]*$/.test(word)) names.push(word);
    word = "";
  };
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (c === '"' || c === "'") {
      flush();
      let j = i + 1;
      let s = "";
      while (j < text.length && text[j] !== c) {
        if (text[j] === "\\") j += 1;
        s += text.charAt(j);
        j += 1;
      }
      if (module === null && depth === 0) module = s;
      i = j;
      word = "\0";
      continue;
    }
    if (c === "(" || c === "[") {
      if (depth === 0 && module === null && word.toLowerCase() === "url" && c === "(") {
        let j = i + 1;
        while (blank(text[j])) j += 1;
        if (text[j] === '"' || text[j] === "'") {
          let k = j + 1;
          let s = "";
          while (k < text.length && text[k] !== text[j]) {
            if (text[k] === "\\") k += 1;
            s += text.charAt(k);
            k += 1;
          }
          module = s;
        } else {
          const close = text.indexOf(")", j);
          module = (close === -1 ? text.slice(j) : text.slice(j, close)).trim();
        }
      }
      word = "";
      depth += 1;
      continue;
    }
    if (c === ")" || c === "]") {
      if (depth > 0) depth -= 1;
      word = "\0";
      continue;
    }
    if (depth > 0) continue;
    if (c === ",") {
      comma = true;
      flush();
    } else if (c === " " || c === "\t" || c === "\n" || c === "\r" || c === "\f") {
      flush();
    } else {
      word += c;
    }
  }
  flush();
  return { names, comma, module };
}

const preludes = new WeakMap();
function preludeOf(n) {
  if (!preludes.has(n)) preludes.set(n, prelude(n.params || ""));
  return preludes.get(n);
}

// A block's declarations as one key (property, value with white space made one and importance, sorted), or null when it holds anything
// else or nothing.
function declarations(n, tick) {
  if (!n.nodes || !n.nodes.length) return null;
  const parts = [];
  for (const c of n.nodes) {
    tick();
    if (c.type === "comment") continue;
    if (c.type !== "decl") return null;
    parts.push(JSON.stringify([c.prop, String(c.value).split(/\s+/).filter(Boolean).join(" "), Boolean(c.important)]));
  }
  return parts.length ? JSON.stringify(parts.sort()) : null;
}

// Whether each at-rule repeats an earlier sibling's declarations: one pass over the parent's children, keyed.
const repeats = new WeakMap();
function repeated(n, tick) {
  if (!repeats.has(n)) {
    const seen = new Set();
    const parent = n.parent;
    for (const c of parent && parent.nodes ? parent.nodes : [n]) {
      tick();
      if (!isAt(c) || c.name !== n.name) continue;
      const key = declarations(c, tick);
      repeats.set(c, key !== null && seen.has(key));
      if (key !== null) seen.add(key);
    }
  }
  return repeats.get(n) === true;
}

// The names of the @keyframes an --animate-* variable of a @theme block uses and that block does not hold.
function animations(sheet, tick) {
  if (sheet.animations) return sheet.animations;
  const out = new Set();
  walk(sheet.root, tick, (n) => {
    if (!isAt(n) || n.name !== "theme" || !n.nodes) return false;
    const inside = new Set();
    for (const c of n.nodes) {
      tick();
      if (isAt(c) && c.name === "keyframes") inside.add(c.params.trim());
    }
    for (const d of n.nodes) {
      tick();
      if (d.type !== "decl" || !d.prop.startsWith("--animate-")) continue;
      const name = String(d.value).trim().split(/[\s,]/)[0];
      if (name && !inside.has(name)) out.add(name);
    }
    return false;
  });
  sheet.animations = out;
  return out;
}

const listTest = (spec) => {
  if (!spec) return null;
  const some = spec.some ? new Set(spec.some) : null;
  const none = spec.none ? new Set(spec.none) : null;
  return (got) => (!some || got.some((x) => some.has(x))) && (!none || !got.some((x) => none.has(x)));
};

// A compiled at-rule matcher: (node, sheet) -> bool.
function query(q, tick) {
  const [op, arg] = Object.entries(q)[0];
  if (op === "any") {
    const parts = arg.map((x) => query(x, tick));
    return (n, s) => parts.some((p) => p(n, s));
  }
  if (op !== "at") throw new Error("unknown stylesheet matcher " + op);
  const names = new Set(arg.name);
  const around = arg.enclosing ? new Set(arg.enclosing.name) : null;
  const inside = !arg.enclosing || arg.enclosing.present !== false;
  const f = arg.facts || {};
  const words = listTest(f.names);
  const loads = listTest(f.modules);
  return (n, s) => {
    if (!isAt(n) || !names.has(n.name)) return false;
    if (around) {
      let hit = false;
      for (let p = n.parent; p && !hit; p = p.parent) {
        tick();
        hit = isAt(p) && around.has(p.name);
      }
      if (hit !== inside) return false;
    }
    if ("has_comma" in f && preludeOf(n).comma !== f.has_comma) return false;
    if (words && !words(preludeOf(n).names)) return false;
    if (loads) {
      const m = MODULE_RULES.has(n.name) ? preludeOf(n).module : null;
      if (!loads(m === null ? [] : [m])) return false;
    }
    if ("animated" in f && (n.name === "keyframes" && animations(s, tick).has(n.params.trim())) !== f.animated) return false;
    if ("repeats_sibling" in f && repeated(n, tick) !== f.repeats_sibling) return false;
    return true;
  };
}

// `env`: the engine's helpers {read(file, pattern) -> text|null, segments(file), str(S), tick()}.
function predicate(p, env) {
  const [op, arg] = Object.entries(p)[0];
  switch (op) {
    case "name": {
      const m = env.str(arg);
      return (file) => m(path.basename(file));
    }
    case "segment": {
      const m = env.str(arg);
      return (file) => env.segments(file).some(m);
    }
    case "lang": {
      const langs = new Set(arg);
      return (file, s) => langs.has(s.lang);
    }
    case "has":
    case "lacks": {
      const match = query(arg, env.tick);
      return (file, s) => {
        let found = false;
        walk(s.root, env.tick, (n) => {
          found = match(n, s);
          return found;
        });
        return found === (op === "has");
      };
    }
    case "not": {
      const inner = predicate(arg, env);
      return (file, s) => !inner(file, s);
    }
    case "all": {
      const parts = arg.map((x) => predicate(x, env));
      return (file, s) => parts.every((x) => x(file, s));
    }
    case "any": {
      const parts = arg.map((x) => predicate(x, env));
      return (file, s) => parts.some((x) => x(file, s));
    }
    default:
      throw new Error("unknown stylesheet predicate " + op);
  }
}

// The findings of a rule on the given files (real paths the engine already filtered): {results, unparsed}.
export function run(rule, files, env) {
  const where = (rule.where || []).map((p) => predicate(p, env));
  const match = query(rule.report.node, env.tick);
  const results = [];
  const judged = new Set();
  let unparsed = 0;
  for (const real of files) {
    const text = env.read(real, READ);
    const list = text === null ? null : sheets(real, text, env.tick);
    if (list === null) {
      unparsed += 1;
      continue;
    }
    if (!list.partial) judged.add(real);
    const lines = [];
    for (const s of list) {
      if (!where.every((p) => p(real, s))) continue;
      walk(s.root, env.tick, (n) => {
        if (!match(n, s)) return false;
        lines.push(s.offset + (n.source && n.source.start ? n.source.start.line : 1));
        return Boolean(rule.report.once);
      });
    }
    if (lines.length) results.push({ filePath: real, messages: lines.map((line) => ({ ruleId: null, severity: 2, line })) });
  }
  return { results, unparsed, judged };
}
