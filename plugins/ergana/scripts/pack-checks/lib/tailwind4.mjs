// The coded checks of the Tailwind CSS v4 rule pack (DR-0399.D1, DR-0406.D1): each pack-checks/tailwind-<name>.mjs
// calls run("<name>") here.
//
//   node tailwind-<name>.mjs -- <file>...      run by pack-checks.py in the checked folder, files relative to it
//
// Each check reads only the files it is given, which must be inside the folder. Stylesheets (.css and the <style>
// blocks of .vue, .svelte and .astro files) are read by a small parser of their own. Markup is read from JSX with the
// folder's own `typescript` package (none is tool_missing, only when a .js/.jsx/.ts/.tsx file is given) and from the
// templates of .html, .vue, .svelte and .astro files by a tag scanner. Classes are those of class, className, :class
// and class:list attributes and of the strings given to cn, clsx, cx, classnames, twMerge, twJoin, cva and tv; a
// template literal's ${...} parts read as one placeholder word. Prints ESLint's JSON shape (ruleId the check's name).
// Exit 1 with a finding, 0 with none, 2 on its own error. It writes nothing.
import { createRequire } from "node:module";
import fs from "node:fs";
import path from "node:path";
import { splitToken } from "../class-tokens.mjs";
import { checkedLine } from "./files.mjs";

export { splitToken };

const fail = (line) => {
  process.stderr.write(line + "\n");
  process.exit(2);
};

// -- stylesheets ---------------------------------------------------------------------------------------------------

const STYLE_EXT = /\.(css|pcss|postcss)$/i;
const PRE_EXT = /\.(scss|sass|less|styl)$/i;
const SFC_EXT = /\.(vue|svelte|astro)$/i;
const JS_EXT = /\.(js|jsx|ts|tsx|mjs|cjs|mts|cts)$/i;

/** Comments to spaces, newlines kept, so offsets and lines stay. */
function stripCssComments(text) {
  return text.replace(/\/\*[\s\S]*?\*\//g, (c) => c.replace(/[^\n]/g, " "));
}

/** Each character of a comment (an unterminated one too), a string, an unquoted url(), a `//` comment of SCSS or
 * Less and an interpolation (`#{}`, `@{}`, `${}`, nested ones included) to a space, newlines kept, so lines stay; an
 * interpolation's first character to \u0001, which marks its rule. One scan from the left, as Sass reads: a `/*`
 * inside a `//` comment opens nothing, a `//` inside url() is no comment. */
const BLANK = (m) => m.replace(/[^\n]/g, " ");
const CSS_NOISE = /\/\*[\s\S]*?(?:\*\/|$)|\burl\(\s*[^\s()'"]*\s*\)|"(?:\\[\s\S]|[^"\\\n])*"?|'(?:\\[\s\S]|[^'\\\n])*'?/g;
const SCSS_NOISE = new RegExp(CSS_NOISE.source + "|\\/\\/[^\\n]*", "g");
function blankCss(text, lang) {
  const clean = text.replace(lang === "scss" || lang === "less" ? SCSS_NOISE : CSS_NOISE, BLANK).split("");
  for (let i = 0; i < clean.length - 1; i++) {
    if (!"#@$".includes(clean[i]) || clean[i + 1] !== "{") continue;
    clean[i] = "\u0001";
    let depth = 0;
    for (let j = i + 1; j < clean.length; j++) {
      const c = clean[j];
      if (c === "{") depth += 1;
      else if (c === "}") depth -= 1;
      if (c !== "\n") clean[j] = " ";
      if (depth === 0) {
        i = j;
        break;
      }
      if (j === clean.length - 1) i = j;
    }
  }
  return clean.join("");
}

/** A tree of {type: "root"|"at"|"rule"|"decl", name, params, selector, prop, value, line, children, parent}. Given a
 * `lang` (css, scss, less, postcss), the text is blanked first (blankCss): how the pattern engine's vue language reads
 * a style block, names only. */
export function parseCss(text, firstLine = 1, lang = null) {
  const src = lang ? blankCss(text, lang) : stripCssComments(text);
  const root = { type: "root", children: [], parent: null };
  let node = root;
  let buf = "";
  let bufLine = null;
  let line = firstLine;
  let paren = 0;
  const statement = () => {
    const s = buf.trim();
    if (s) {
      if (s.startsWith("@")) {
        const m = s.match(/^@([\w-]+)\s*([\s\S]*)$/);
        node.children.push({ type: "at", name: m ? m[1] : s.slice(1), params: m ? m[2].trim() : "", line: bufLine,
                             children: null, parent: node });
      } else {
        const colon = s.indexOf(":");
        if (colon > 0) {
          node.children.push({ type: "decl", prop: s.slice(0, colon).trim(), value: s.slice(colon + 1).trim(),
                               line: bufLine, parent: node });
        }
      }
    }
    buf = "";
    bufLine = null;
  };
  for (let i = 0; i < src.length; i++) {
    const c = src[i];
    if (c === "\n") line++;
    if (c === '"' || c === "'") {
      let j = i + 1;
      while (j < src.length && src[j] !== c) {
        if (src[j] === "\\") j++;
        else if (src[j] === "\n") line++;
        j++;
      }
      if (bufLine === null) bufLine = line;
      buf += src.slice(i, j + 1);
      i = j;
      continue;
    }
    if (c === "(") paren++;
    if (c === ")" && paren > 0) paren--;
    if (paren === 0 && c === "{") {
      const s = buf.trim();
      const child = s.startsWith("@")
        ? (() => {
            const m = s.match(/^@([\w-]+)\s*([\s\S]*)$/);
            return { type: "at", name: m ? m[1] : s.slice(1), params: m ? m[2].trim() : "" };
          })()
        : { type: "rule", selector: s };
      Object.assign(child, { line: bufLine ?? line, children: [], parent: node });
      node.children.push(child);
      node = child;
      buf = "";
      bufLine = null;
      continue;
    }
    if (paren === 0 && c === ";") {
      statement();
      continue;
    }
    if (paren === 0 && c === "}") {
      statement();
      if (node.parent) node = node.parent;
      continue;
    }
    if (bufLine === null && !/\s/.test(c)) bufLine = line;
    buf += c;
  }
  statement();
  return root;
}

export function walk(node, visit) {
  for (const child of node.children || []) {
    visit(child);
    walk(child, visit);
  }
}

const ancestors = (node) => {
  const out = [];
  for (let p = node.parent; p && p.type !== "root"; p = p.parent) out.push(p);
  return out;
};

/** The <style> blocks of a .vue, .svelte or .astro file: {text, line, lang, isolated}. */
function styleBlocks(text) {
  const out = [];
  const re = /<style\b([^>]*)>([\s\S]*?)<\/style\s*>/gi;
  let m;
  while ((m = re.exec(text))) {
    const start = m.index + m[0].indexOf(">") + 1;
    const lang = (m[1].match(/\blang\s*=\s*["']?([\w-]+)/i) || [])[1] || "css";
    out.push({ text: m[2], line: text.slice(0, start).split("\n").length, lang: lang.toLowerCase(), isolated: true });
  }
  return out;
}

/** The files not read whole (a syntax error, a block in another language or file), by real path: judged as far as they
 * read, never named as checked. */
const broken = new Set();

/** The stylesheets of a file: {root, text, line, lang, isolated, tailwind, prefix}. */
function sheetsOf(file, text) {
  let blocks = [];
  if (STYLE_EXT.test(file)) blocks = [{ text, line: 1, lang: "css", isolated: /\.module\.[a-z]+$/i.test(file) }];
  else if (PRE_EXT.test(file)) blocks = [{ text, line: 1, lang: file.split(".").pop().toLowerCase(), isolated: false }];
  else if (SFC_EXT.test(file)) {
    blocks = styleBlocks(text);
    if ((text.match(/<style\b/gi) || []).length > blocks.length || /<style\b[^>]*\ssrc\s*=/i.test(text)) broken.add(file);
  }
  // an indented syntax, which the reader finds no block in
  if (blocks.some((b) => /^(sass|styl|stylus)$/.test(b.lang))) broken.add(file);
  return blocks.map((b) => {
    const root = parseCss(b.text, b.line);
    let tailwind = false;
    let prefix = null;
    for (const n of root.children) {
      if (n.type === "at" && n.name === "import") {
        const m = n.params.match(/^(?:url\()?\s*["']tailwindcss(?:\/[^"']*)?["']\)?([\s\S]*)$/);
        if (m) {
          tailwind = true;
          const p = m[1].match(/\bprefix\(\s*([\w-]+)\s*\)/);
          if (p) prefix = p[1];
        }
      }
    }
    return { ...b, root, tailwind, prefix };
  });
}

// -- markup --------------------------------------------------------------------------------------------------------

const CLASS_FUNCTIONS = new Set(["cn", "clsx", "cx", "classnames", "classNames", "twMerge", "twJoin", "cva", "tv"]);
const VOID = new Set(["area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source",
  "track", "wbr"]);
const PLACEHOLDER = "x";

let ts = null;
function typescript() {
  if (ts) return ts;
  try {
    ts = createRequire(path.join(folder, "package.json"))("typescript");
  } catch {
    fail("tool_missing: typescript");
  }
  return ts;
}

/** Class strings of an expression: {text, line, escapes: whether JS reads backslash escapes in it}. */
function jsStrings(node, source, out) {
  const T = typescript();
  const at = (n) => source.getLineAndCharacterOfPosition(n.getStart(source)).line + 1;
  const visit = (n) => {
    if (T.isJsxElement(n) || T.isJsxSelfClosingElement(n) || T.isJsxFragment(n)) return;
    if (T.isStringLiteral(n)) {
      const jsxAttr = n.parent && T.isJsxAttribute(n.parent);
      out.push({ text: n.text, raw: n.getText(source).slice(1, -1), line: at(n), escapes: !jsxAttr });
      return;
    }
    if (T.isNoSubstitutionTemplateLiteral(n) || T.isTemplateExpression(n)) {
      const raw = n.parent && T.isTaggedTemplateExpression(n.parent) && n.parent.tag.getText(source) === "String.raw";
      const parts = T.isNoSubstitutionTemplateLiteral(n) ? [n] : [n.head, ...n.templateSpans.map((s) => s.literal)];
      const text = parts.map((p) => p.text).join(PLACEHOLDER);
      const rawText = parts.map((p) => p.rawText ?? p.text).join(PLACEHOLDER);
      out.push({ text: raw ? rawText : text, raw: rawText, line: at(n), escapes: !raw });
      if (T.isTemplateExpression(n)) for (const s of n.templateSpans) visit(s.expression);
      return;
    }
    T.forEachChild(n, visit);
  };
  visit(node);
}

function tokens(strings) {
  return strings.flatMap((s) => s.text.split(/\s+/).filter(Boolean));
}

/** Elements and class strings of a JS-family file, with the folder's typescript. */
function readJs(file, text) {
  const T = typescript();
  const kind = /\.(jsx|tsx)$/i.test(file) ? (/\.jsx$/i.test(file) ? T.ScriptKind.JSX : T.ScriptKind.TSX)
    : /\.(ts|mts|cts)$/i.test(file) ? T.ScriptKind.TS : T.ScriptKind.JSX;
  const source = T.createSourceFile(file, text, T.ScriptTarget.Latest, true, kind);
  if (source.parseDiagnostics?.length) broken.add(file); // TypeScript reads past a syntax error, and may lose elements
  const elements = [];
  const strings = [];
  const root = { children: [] };
  const visit = (n, parent, cond = false) => {
    if (T.isJsxElement(n) || T.isJsxSelfClosingElement(n)) {
      const opening = T.isJsxElement(n) ? n.openingElement : n;
      const attrs = new Map();
      const classStrings = [];
      for (const a of opening.attributes.properties) {
        if (!T.isJsxAttribute(a)) continue;
        const name = a.name.getText(source);
        const init = a.initializer;
        let value = true;
        if (init && T.isStringLiteral(init)) value = init.text;
        else if (init && T.isJsxExpression(init)) {
          const e = init.expression;
          value = e && e.kind === T.SyntaxKind.TrueKeyword ? true : e && e.kind === T.SyntaxKind.FalseKeyword ? false
            : { dynamic: true };
        }
        attrs.set(name, value);
        if ((name === "className" || name === "class") && init) jsStrings(init, source, classStrings);
      }
      const el = { tag: opening.tagName.getText(source), attrs, strings: classStrings, classes: tokens(classStrings),
                   line: source.getLineAndCharacterOfPosition(opening.getStart(source)).line + 1, parent, children: [],
                   conditional: cond };
      if (parent) parent.children.push(el);
      else root.children.push(el);
      elements.push(el);
      strings.push(...classStrings);
      if (T.isJsxElement(n)) for (const c of n.children) visit(c, el);
      for (const a of opening.attributes.properties) {
        if (T.isJsxAttribute(a) && a.initializer && T.isJsxExpression(a.initializer) && a.initializer.expression) {
          const name = a.name.getText(source);
          if (name !== "className" && name !== "class") visit(a.initializer.expression, null);
        }
      }
      return;
    }
    if (T.isCallExpression(n)) {
      const callee = n.expression.getText(source);
      if (CLASS_FUNCTIONS.has(callee)) for (const arg of n.arguments) jsStrings(arg, source, strings);
    }
    // an element under a ?: or a && is one alternative: not a sure sibling of the others
    const branch = T.isConditionalExpression(n) || (T.isBinaryExpression(n) &&
      [T.SyntaxKind.AmpersandAmpersandToken, T.SyntaxKind.BarBarToken, T.SyntaxKind.QuestionQuestionToken].includes(n.operatorToken.kind));
    T.forEachChild(n, (c) => visit(c, parent, cond || branch));
  };
  visit(source, null);
  return { elements, strings };
}

function lineAt(text, index) {
  let n = 1;
  for (let i = 0; i < index; i++) if (text.charCodeAt(i) === 10) n++;
  return n;
}

/** Elements and class strings of an .html, .vue, .svelte or .astro template, read by a tag scanner. */
function readTemplate(file, text) {
  if (/<template\b[^>]*\s(lang\s*=\s*["']?(?!html\b)|src\s*=)/i.test(text)) broken.add(file);
  let src = text.replace(/<(script|style)\b[\s\S]*?<\/\1\s*>/gi, (m) => m.replace(/[^\n]/g, " "));
  src = src.replace(/<!--[\s\S]*?-->/g, (m) => m.replace(/[^\n]/g, " "));
  if (/\.astro$/i.test(file)) src = src.replace(/^---[\s\S]*?\n---/, (m) => m.replace(/[^\n]/g, " "));
  const elements = [];
  const strings = [];
  const root = { tag: "#root", children: [] };
  const stack = [root];
  const re = /<(\/?)([A-Za-z][\w:.-]*)/g;
  let m;
  while ((m = re.exec(src))) {
    const tag = m[2];
    if (m[1]) {
      for (let k = stack.length - 1; k > 0; k--) {
        if (stack[k].tag.toLowerCase() === tag.toLowerCase()) {
          stack.length = k;
          break;
        }
      }
      continue;
    }
    // the attributes, up to the '>' outside quotes and braces
    let i = re.lastIndex;
    let depth = 0;
    let quote = null;
    for (; i < src.length; i++) {
      const c = src[i];
      if (quote) {
        if (c === quote) quote = null;
      } else if (c === '"' || c === "'" || (c === "`" && depth > 0)) quote = c;
      else if (c === "{") depth++;
      else if (c === "}") depth = Math.max(0, depth - 1);
      else if (c === ">" && depth === 0) break;
    }
    const body = src.slice(re.lastIndex, i);
    const selfClosing = /\/\s*$/.test(body) || VOID.has(tag.toLowerCase());
    const line = lineAt(src, m.index);
    const attrs = new Map();
    const classStrings = [];
    const attrRe = /([^\s=/>"']+)(?:\s*=\s*("([^"]*)"|'([^']*)'|\{((?:[^{}]|\{[^{}]*\})*)\}|[^\s>]+))?/g;
    let a;
    while ((a = attrRe.exec(body))) {
      const name = a[1];
      const quoted = a[3] ?? a[4];
      const dynamic = name.startsWith(":") || name.startsWith("v-bind:") || a[5] !== undefined;
      attrs.set(name.replace(/^(:|v-bind:)/, ""), a[2] === undefined ? true : dynamic ? { dynamic: true } : quoted ?? a[2]);
      const at = line + body.slice(0, a.index).split("\n").length - 1;
      if (/^(class|className)$/.test(name) && quoted !== undefined) classStrings.push({ text: quoted, raw: quoted, line: at,
                                                                                         escapes: false });
      else if (/^(:class|v-bind:class|class:list|class|className)$/.test(name)) {
        const expr = a[5] ?? quoted ?? "";
        const lit = /'((?:[^'\\]|\\.)*)'|"((?:[^"\\]|\\.)*)"|`((?:[^`\\]|\\.)*)`/g;
        let s;
        while ((s = lit.exec(expr))) {
          const t = (s[1] ?? s[2] ?? s[3]).replace(/\$\{[^}]*\}/g, PLACEHOLDER);
          classStrings.push({ text: t, raw: t, line: at, escapes: true });
        }
      }
    }
    const parent = stack[stack.length - 1];
    const el = { tag, attrs, strings: classStrings, classes: tokens(classStrings), line,
                 parent: parent === root ? null : parent, children: [] };
    parent.children.push(el);
    elements.push(el);
    strings.push(...classStrings);
    if (!selfClosing) stack.push(el);
    re.lastIndex = i;
  }
  return { elements, strings };
}

function markupOf(file, text) {
  if (JS_EXT.test(file)) return readJs(file, text);
  if (SFC_EXT.test(file) || /\.html?$/i.test(file)) return readTemplate(file, text);
  return { elements: [], strings: [] };
}

// -- class tokens --------------------------------------------------------------------------------------------------

const plain = (el) => el.classes.map(splitToken).filter((t) => t.variants.length === 0).map((t) => t.utility);

const COLOR_NAMES = "slate|gray|zinc|neutral|stone|taupe|mauve|mist|olive|red|orange|amber|yellow|lime|green|emerald|" +
  "teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose";
const COLOR_VALUE = new RegExp(`^(?:(?:${COLOR_NAMES})-\\d{2,3}|black|white|transparent|current|inherit|` +
  `\\[(?:#|rgb|hsl|oklch|oklab|lab|lch|color\\()[^\\]]*\\]|\\[color:[^\\]]*\\]|\\(color:[^)]*\\))(?:/[\\w.\\[\\]%-]+)?$`);
const DISPLAY = new Set(["block", "inline-block", "inline", "flex", "inline-flex", "grid", "inline-grid", "table",
  "inline-table", "table-row", "table-cell", "contents", "flow-root", "list-item"]);

function colorUtility(utility, root) {
  return utility.startsWith(root + "-") && COLOR_VALUE.test(utility.slice(root.length + 1));
}

/** What a utility sets, coarse: two utilities with one key override each other. */
export function utilityKey(utility) {
  const u = utility.replace(/^-/, "");
  if (DISPLAY.has(u) || u === "hidden") return "display";
  const color = u.match(/^(bg|text|border(?:-[xytrblse])?|ring|outline|decoration|fill|stroke|shadow|accent|caret|divide|placeholder|from|via|to)-(.+)$/);
  if (color && COLOR_VALUE.test(color[2])) return color[1] + ":color";
  if (/^text-(xs|sm|base|lg|\d*xl|\[[\d.]+(px|rem|em)\])$/.test(u)) return "text:size";
  if (/^text-(left|center|right|justify|start|end)$/.test(u)) return "text:align";
  if (/^font-(thin|extralight|light|normal|medium|semibold|bold|extrabold|black|\d+)$/.test(u)) return "font:weight";
  if (/^font-(sans|serif|mono)$/.test(u)) return "font:family";
  const sized = u.match(/^(p[xytrblse]?|m[xytrblse]?|w|h|size|min-w|max-w|min-h|max-h|gap(?:-[xy])?|opacity|z|leading|tracking|rounded(?:-[trblse]{1,2})?)-[^-]+$/);
  if (sized) return sized[1];
  if (/^rounded$/.test(u)) return "rounded";
  return null;
}

/** outline-<colour>, a theme token such as outline-ring/50 included: not a width, a style, an offset or none. */
const outlineColor = (u) => /^outline-/.test(u) &&
  !/^outline-(\d+|\[[\d.]+(px|rem|em)\]|\(length:[^)]*\)|none|hidden|solid|dashed|dotted|double|offset-.*)$/.test(u);

let globalOutline = null;
/** Whether a stylesheet of the folder gives every element an outline colour (shadcn's `* { @apply outline-ring/50 }`). */
function globalOutlineColor() {
  if (globalOutline !== null) return globalOutline;
  globalOutline = false;
  const skip = new Set(["node_modules", ".git", ".next", "dist", "out", "build", "coverage"]);
  const queue = [folder];
  let seen = 0;
  while (queue.length && seen < 5000 && !globalOutline) {
    const dir = queue.shift();
    let entries = [];
    try {
      entries = fs.readdirSync(dir, { withFileTypes: true });
    } catch {
      continue;
    }
    for (const e of entries) {
      seen++;
      if (e.isDirectory() && !skip.has(e.name)) queue.push(path.join(dir, e.name));
      else if (e.isFile() && /\.css$/i.test(e.name)) {
        const text = fs.readFileSync(path.join(dir, e.name), "utf8");
        if (/(^|[\s,}])\*\s*(,[^{]*)?\{[^}]*(@apply[^;}]*\boutline-(?!none|hidden|\d|offset)|outline-color\s*:)/m.test(text)) {
          globalOutline = true;
          break;
        }
      }
    }
  }
  return globalOutline;
}

// -- the checks ----------------------------------------------------------------------------------------------------

const isTheme = (n) => n.type === "at" && n.name === "theme";
const themeBlocks = (sheet) => {
  const out = [];
  walk(sheet.root, (n) => isTheme(n) && out.push(n));
  return out;
};
const declsOf = (n) => (n.children || []).filter((c) => c.type === "decl");
const hasRealDecl = (n) => declsOf(n).some((d) => !d.prop.startsWith("--"));
const PLAIN_VAR = /^var\(\s*--[\w-]+\s*(,[^()]*)?\)$/;
const THEME_DOT = /(?<![\w-])theme\(\s*["']?(?!--)[A-Za-z][\w-]*(?:\.|\[)/;

function sheetCheck(fn) {
  return (ctx) => ctx.sheets().flatMap((sheet) => fn(sheet, ctx));
}
function elementCheck(fn) {
  return (ctx) => ctx.markup().elements.flatMap((el) => fn(el, ctx));
}
function stringCheck(fn) {
  return (ctx) => {
    const strings = [...ctx.markup().strings];
    for (const sheet of ctx.sheets()) {
      walk(sheet.root, (n) => {
        if (n.type === "at" && n.name === "apply") strings.push({ text: n.params, raw: n.params, line: n.line, escapes: false });
      });
    }
    return strings.flatMap((s) => fn(s, ctx));
  };
}
const at = (line, message) => ({ line, message });

const CHECKS = {
  "tailwind-theme-top-level": sheetCheck((s) => (s.tailwind ? themeBlocks(s) : [])
    .filter((t) => ancestors(t).length > 0)
    .map((t) => at(t.line, "@theme nested inside another rule or at-rule: place it at the top level"))),

  "tailwind-keyframes-in-theme": sheetCheck((s) => {
    if (!s.tailwind) return [];
    const outside = new Map();
    walk(s.root, (n) => {
      if (n.type === "at" && n.name === "keyframes" && !ancestors(n).some(isTheme)) outside.set(n.params.trim(), n);
    });
    const out = [];
    for (const t of themeBlocks(s)) {
      const inside = new Set(t.children.filter((c) => c.type === "at" && c.name === "keyframes").map((c) => c.params.trim()));
      for (const d of declsOf(t)) {
        if (!d.prop.startsWith("--animate-")) continue;
        const name = d.value.split(/[\s,]+/)[0];
        if (!inside.has(name) && outside.has(name)) {
          out.push(at(d.line, `--animate token uses @keyframes ${name}, written outside its @theme block: move it inside`));
        }
      }
    }
    return out;
  }),

  "tailwind-keyframes-outside-theme": sheetCheck((s) => {
    if (!s.tailwind) return [];
    const out = [];
    const used = new Set(themeBlocks(s).flatMap(declsOf).filter((d) => d.prop.startsWith("--animate-")).flatMap((d) => d.value.split(/[\s,]+/)));
    for (const t of themeBlocks(s)) {
      for (const k of t.children) {
        if (k.type === "at" && k.name === "keyframes" && !used.has(k.params.trim())) {
          out.push(at(k.line, `@keyframes ${k.params.trim()} inside @theme with no --animate token using it: ` +
            "it never reaches the output; write it outside @theme"));
        }
      }
    }
    return out;
  }),

  "tailwind-theme-inline-references": sheetCheck((s) => (s.tailwind ? themeBlocks(s) : [])
    .filter((t) => !/\binline\b/.test(t.params))
    .flatMap((t) => declsOf(t).filter((d) => d.prop.startsWith("--") && !d.prop.startsWith("--color-") &&
      PLAIN_VAR.test(d.value)))
    .map((d) => at(d.line, `${d.prop} references another variable in a plain @theme: use @theme inline`))),

  "tailwind-color-inline-references": sheetCheck((s) => (s.tailwind ? themeBlocks(s) : [])
    .filter((t) => !/\binline\b/.test(t.params))
    .flatMap((t) => declsOf(t).filter((d) => d.prop.startsWith("--color-") && PLAIN_VAR.test(d.value)))
    .map((d) => at(d.line, `${d.prop} references another variable in a plain @theme: use @theme inline`))),

  "tailwind-breakpoint-units": sheetCheck((s) => {
    const decls = themeBlocks(s).flatMap(declsOf).filter((d) => d.prop.startsWith("--breakpoint-"));
    const reset = decls.some((d) => d.prop === "--breakpoint-*" && d.value === "initial");
    const units = decls.filter((d) => d.prop !== "--breakpoint-*")
      .map((d) => ({ d, unit: (d.value.match(/^-?[\d.]+([a-z%]+)$/i) || [])[1] }))
      .filter((u) => u.unit);
    if (!units.length) return [];
    const expected = reset ? units[0].unit.toLowerCase() : "rem";
    return units.filter((u) => u.unit.toLowerCase() !== expected)
      .map((u) => at(u.d.line, `${u.d.prop} in ${u.unit} while the other breakpoints are in ${expected}: use one unit`));
  }),

  "tailwind-element-styles-base-layer": sheetCheck((s) => (s.tailwind ? s.root.children : [])
    .filter((n) => n.type === "rule" && n.selector.split(",").every((p) => /^[a-z][a-z0-9]*(::?[a-z-]+)*$/.test(p.trim())) &&
      hasRealDecl(n))
    .map((n) => at(n.line, `default styles for ${n.selector.replace(/\s+/g, " ")} outside @layer base`))),

  "tailwind-dark-variant-directive": sheetCheck((s) => {
    if (!s.tailwind) return [];
    const out = [];
    const varsOnly = (sel) => sel.split(",").every((p) => /^(:root|html|:host)$/.test(p.trim()));
    walk(s.root, (n) => {
      if (n.type !== "rule" || !hasRealDecl(n)) return;
      const media = ancestors(n).find((a) => a.type === "at" && a.name === "media" &&
        /prefers-color-scheme\s*:\s*dark/.test(a.params));
      if (media && !varsOnly(n.selector)) {
        out.push(at(n.line, `${n.selector} styled for dark mode by hand under @media: use @variant dark inside the rule`));
      } else if (n.selector.split(",").some((p) => p.trim() !== ".dark" && /(^|[\s(>+~&])\.dark\b/.test(p.trim()))) {
        out.push(at(n.line, `${n.selector} styled for dark mode by hand with .dark: use @variant dark inside the rule`));
      }
    });
    return out;
  }),

  "tailwind-variant-stacking": sheetCheck((s) => {
    const out = [];
    walk(s.root, (n) => {
      if (n.type === "at" && n.name === "variant" && n.children && n.children.length === 1 &&
          n.children[0].type === "at" && n.children[0].name === "variant" && n.children[0].children) {
        out.push(at(n.line, `@variant ${n.params} holding only @variant ${n.children[0].params}: chain them in one ` +
          `@variant ${n.params}:${n.children[0].params}`));
      }
    });
    return out;
  }),

  "tailwind-variant-comma-list": sheetCheck((s) => {
    const out = [];
    const body = (n) => (n.children.every((c) => c.type === "decl")
      ? n.children.map((d) => d.prop + ":" + d.value.replace(/\s+/g, " ")).sort().join(";") : null);
    walk(s.root, (n) => {
      const seen = new Map();
      for (const c of n.children || []) {
        if (c.type !== "at" || c.name !== "variant" || !c.children || !c.children.length) continue;
        const key = body(c);
        if (key === null) continue;
        if (seen.has(key)) out.push(at(c.line, `@variant ${c.params} repeats the declarations of @variant ` +
          `${seen.get(key).params}: list the variants in one @variant, separated by commas`));
        else seen.set(key, c);
      }
    });
    return out;
  }),

  "tailwind-utility-nesting": sheetCheck((s) => {
    const out = [];
    const names = new Set();
    for (const n of s.root.children) {
      if (n.type !== "at" || n.name !== "utility") continue;
      if (/^[A-Za-z0-9_-]+(-\*)?$/.test(n.params)) names.add(n.params);
      else out.push(at(n.line, `@utility ${n.params}: a utility is one class name; write its other selectors as nested rules with &`));
    }
    for (const n of s.root.children) {
      if (n.type !== "rule") continue;
      const m = n.selector.match(/^\.([A-Za-z0-9_-]+)(?=[:\s>+~.[])/);
      if (m && names.has(m[1])) out.push(at(n.line, `${n.selector} styles the @utility ${m[1]} outside it: nest it with &`));
    }
    return out;
  }),

  "tailwind-theme-function-dot": sheetCheck((s) => {
    const out = [];
    walk(s.root, (n) => {
      if (n.type === "decl" && THEME_DOT.test(n.value)) {
        out.push(at(n.line, "theme() with dot notation is deprecated: read the theme variable with var()"));
      }
    });
    return out;
  }),

  "tailwind-theme-function-var": sheetCheck((s) => {
    const out = [];
    walk(s.root, (n) => {
      if (n.type === "decl" && [...n.value.matchAll(/(?<![\w.-])theme\(([^)]*)\)/g)].some((m) => !/\/|\sinline\b/.test(m[1]))) {
        out.push(at(n.line, "theme() where var() can be used: write var(--...) instead"));
      }
    });
    return out;
  }),

  "tailwind-theme-function-media": sheetCheck((s) => {
    const out = [];
    walk(s.root, (n) => {
      if (n.type === "at" && /^(media|container|custom-media)$/.test(n.name) && THEME_DOT.test(n.params)) {
        out.push(at(n.line, "theme() with v3 dot notation in an at-rule: name the variable, theme(--breakpoint-xl)"));
      }
    });
    return out;
  }),

  "tailwind-no-tailwind-directives": sheetCheck((s) => {
    const out = [];
    walk(s.root, (n) => {
      if (n.type === "at" && n.name === "tailwind" && (/^(base|components)\b/.test(n.params) ||
          (/^utilities\b/.test(n.params) && /@tailwind\s+(base|components)\b/.test(s.text)))) {
        out.push(at(n.line, `@tailwind ${n.params}: v4 loads Tailwind with @import "tailwindcss"`));
      }
    });
    return out;
  }),

  "tailwind-theme-vars-unprefixed": sheetCheck((s) => (s.prefix ? themeBlocks(s) : [])
    .flatMap(declsOf)
    .filter((d) => d.prop.startsWith(`--${s.prefix}-`))
    .map((d) => at(d.line, `${d.prop} carries the prefix ${s.prefix}: write theme variables plain, the prefix is added`))),

  "tailwind-isolated-styles-reference": sheetCheck((s) => {
    if (!s.isolated || !["css", "postcss", "pcss"].includes(s.lang)) return [];
    let reference = false;
    let first = null;
    walk(s.root, (n) => {
      if (n.type !== "at") return;
      if (n.name === "reference" || (n.name === "import" && /\breference\s*$/.test(n.params))) reference = true;
      if ((n.name === "apply" || n.name === "variant") && !first) first = n;
    });
    return first && !reference
      ? [at(first.line, `@${first.name} in an isolated stylesheet without @reference: reference the main stylesheet`)] : [];
  }),

  "tailwind-apply-needs-reference": sheetCheck((s) => {
    if (!s.isolated || !["css", "postcss", "pcss"].includes(s.lang)) return [];
    let reference = false;
    let first = null;
    walk(s.root, (n) => {
      if (n.type !== "at") return;
      if (n.name === "reference" || (n.name === "import" && /\breference\s*$/.test(n.params))) reference = true;
      if (n.name === "apply" && !first && n.params.split(/\s+/).some((t) => /[-:]/.test(t))) first = n;
    });
    return first && !reference
      ? [at(first.line, "@apply of theme values or variants in a CSS module or style block without @reference")] : [];
  }),

  "tailwind-no-preprocessor": (ctx) => {
    const blocks = PRE_EXT.test(ctx.file) ? [{ text: ctx.text, line: 1 }]
      : SFC_EXT.test(ctx.file) ? styleBlocks(ctx.text).filter((b) => /^(scss|sass|less|stylus|styl)$/.test(b.lang)) : [];
    const feature = /@(apply|tailwind|theme|variant|custom-variant|utility|reference)\b|(?<![\w.$-])theme\(\s*["']?(?:--|colors|spacing|screens|fontSize|borderRadius)|--value\(|@import\s+["']tailwindcss/;
    const out = [];
    for (const b of blocks) {
      const text = b.text.replace(/\/\*[\s\S]*?\*\//g, (c) => c.replace(/[^\n]/g, " ")).replace(/\/\/[^\n]*/g, "");
      const m = text.match(feature);
      if (m) out.push(at(b.line + text.slice(0, m.index).split("\n").length - 1,
        `Tailwind feature ${m[0]} in a ${b.lang || "preprocessor"} stylesheet: v4 is not meant for preprocessors`));
    }
    return out;
  },

  "tailwind-no-resolve-config": (ctx) => {
    if (!JS_EXT.test(ctx.file)) return [];
    const re = /(?:from\s*|require\(\s*|import\(\s*)["']tailwindcss\/resolveConfig(?:\.js)?["']|import\s*\{[^}]*\bresolveConfig\b[^}]*\}\s*from\s*["']tailwindcss["']/g;
    const out = [];
    let m;
    while ((m = re.exec(ctx.text))) out.push(at(lineAt(ctx.text, m.index), "resolveConfig is removed in v4: use the theme's CSS variables"));
    return out;
  },

  "tailwind-arbitrary-value-spaces": stringCheck((s) => s.text.split(/\s+/)
    .filter((t) => /-\[/.test(t) && !t.startsWith("[") && (t.match(/\[/g) || []).length > (t.match(/\]/g) || []).length)
    .map((t) => at(s.line, `${t}... : a space inside an arbitrary value splits the class; type an underscore`))),

  "tailwind-arbitrary-variant-underscore": stringCheck((s) => {
    const out = [];
    for (const t of s.text.split(/\s+/)) {
      if (!t) continue;
      const { variants } = splitToken(t);
      const bad = variants.find((v) => v.startsWith("[") && v.endsWith("]") && /[&)\]][A-Za-z]/.test(v.slice(1, -1)));
      if (bad) out.push(at(s.line, `${bad}: a descendant selector in an arbitrary variant needs an underscore for its space`));
      else if (/^\[[&@.]/.test(t) && !t.includes("]")) {
        out.push(at(s.line, `${t}... : a space inside an arbitrary variant splits the class; type an underscore`));
      }
    }
    return out;
  }),

  "tailwind-escaped-underscore-string-raw": stringCheck((s) => (s.escapes && /(^|[^\\])(\\\\)*\\_/.test(s.raw)
    ? [at(s.line, "\\_ in a JavaScript string loses its backslash: write the class with String.raw")] : [])),

  "tailwind-ambiguous-variable-type": stringCheck((s) => s.text.split(/\s+/).filter(Boolean)
    .map((t) => splitToken(t).utility)
    .filter((u) => /^(text|border(-[xytrblse])?|ring|ring-offset|outline|decoration|stroke)-(\(--[\w-]+\)|\[var\(--[\w-]+\)\])$/.test(u))
    .map((u) => at(s.line, `${u}: the variable may be a size or a colour; add a type hint such as length: or color:`))),

  "tailwind-grid-object-commas": stringCheck((s) => s.text.split(/\s+/).filter(Boolean)
    .map((t) => splitToken(t).utility)
    .filter((u) => {
      const m = u.match(/^(grid-cols|grid-rows|object)-\[(.*)\]$/);
      if (!m) return false;
      let depth = 0;
      for (const c of m[2]) {
        if (c === "(") depth++;
        else if (c === ")") depth--;
        else if (c === "," && depth === 0) return true;
      }
      return false;
    })
    .map((u) => at(s.line, `${u}: v4 no longer turns commas into spaces; separate the parts with underscores`))),

  "tailwind-peer-before-target": elementCheck((el) => {
    if (!el.parent || el.conditional) return [];
    const wanted = new Set();
    for (const t of el.classes) {
      for (const v of splitToken(t).variants) {
        const m = v.match(/^peer-(?:\[[^\]]*\]|[\w-]+)(?:\/([\w-]+))?$/);
        if (m) wanted.add(m[1] ? "peer/" + m[1] : "peer");
      }
    }
    const out = [];
    const siblings = el.parent.children.filter((c) => c === el || !c.conditional);
    const index = siblings.indexOf(el);
    for (const marker of wanted) {
      const has = (s) => s.classes.includes(marker);
      if (!siblings.slice(0, index).some(has) && siblings.slice(index + 1).some(has)) {
        out.push(at(el.line, `peer-* variant on an element before its ${marker} sibling: the peer must come first`));
      }
    }
    return out;
  }),

  "tailwind-child-variant-override": elementCheck((el) => {
    const parentStar = el.parent ? el.parent.classes.map(splitToken)
      .filter((t) => t.variants.length === 1 && t.variants[0] === "*").map((t) => t.utility) : [];
    if (!parentStar.length) return [];
    const keys = new Map(parentStar.map((u) => [utilityKey(u), u]).filter(([k]) => k));
    const own = el.classes.map(splitToken).filter((t) => t.variants.length === 0 && !t.important).map((t) => t.utility);
    return own.filter((u) => utilityKey(u) && keys.has(utilityKey(u)) && keys.get(utilityKey(u)) !== u)
      .map((u) => at(el.line, `${u} does not override the parent's *:${keys.get(utilityKey(u))}: same specificity, ` +
        "the child rule comes later"));
  }),

  "tailwind-container-size-block-units": elementCheck((el) => {
    if (!el.classes.some((t) => /\d(cqb|cqh|cqmin|cqmax)\b/.test(t))) return [];
    for (let p = el.parent; p; p = p.parent) {
      const c = p.classes.map((t) => splitToken(t)).filter((t) => t.variants.length === 0).map((t) => t.utility);
      if (c.some((u) => /^@container-size(\/[\w-]+)?$/.test(u))) return [];
      if (c.some((u) => /^@container(\/[\w-]+)?$/.test(u))) {
        return [at(el.line, "block-size container units (cqb, cqh) under @container: mark the container @container-size")];
      }
    }
    return [];
  }),

  "tailwind-hidden-attribute-display": elementCheck((el) => {
    if (!/^[a-z][a-z0-9-]*$/.test(el.tag)) return [];
    const hidden = el.attrs.get("hidden");
    if (hidden === undefined || hidden === false || typeof hidden === "object" || hidden === "until-found") return [];
    const display = el.classes.map(splitToken).find((t) => t.variants.length === 0 && DISPLAY.has(t.utility));
    return display ? [at(el.line, `hidden attribute with ${display.utility}: the attribute wins in v4; remove it to show the element`)] : [];
  }),

  "tailwind-outline-color-base": elementCheck((el) => {
    const toks = el.classes.map(splitToken);
    if (!toks.some((t) => t.variants.length === 0 && /^transition(-colors)?$/.test(t.utility))) return [];
    if (toks.some((t) => t.variants.length === 0 && outlineColor(t.utility))) return [];
    const state = toks.find((t) => t.variants.length > 0 && outlineColor(t.utility));
    if (state && globalOutlineColor()) return [];
    return state ? [at(el.line, `${state.variants.join(":")}:${state.utility} with no base outline colour: it fades from the default`)] : [];
  }),

  "tailwind-transform-none-reset": elementCheck((el) => {
    const toks = el.classes.map(splitToken);
    const reset = toks.find((t) => t.variants.length > 0 && t.utility === "transform-none");
    const moved = toks.some((t) => t.variants.length === 0 && /^-?(rotate|scale|translate)-/.test(t.utility) &&
      !/-none$/.test(t.utility));
    return reset && moved ? [at(el.line, `${reset.variants.join(":")}:transform-none no longer resets rotate, scale or ` +
      "translate: use their own none utilities")] : [];
  }),

  "tailwind-transition-list-transform": elementCheck((el) => {
    const toks = el.classes.map(splitToken);
    const list = toks.find((t) => /^transition-\[(?:[^\]]*,)?\s*transform\s*(?:,[^\]]*)?\]$/.test(t.utility));
    if (!list) return [];
    const named = new Set(list.utility.slice(12, -1).split(",").map((p) => p.trim()));
    const missing = [...new Set(toks.filter((t) => t.variants.length > 0).map((t) => (t.utility.match(/^-?(rotate|scale|translate)-/) || [])[1]).filter(Boolean))]
      .filter((p) => !named.has(p));
    return missing.length ? [at(el.line, `${list.utility}: ${missing.join(", ")} no longer set transform; ` +
      "name those properties")] : [];
  }),
};

// -- run -----------------------------------------------------------------------------------------------------------

const folder = fs.realpathSync(process.cwd());

export function run(rule) {
  const check = CHECKS[rule];
  if (!check) fail("unknown check: " + rule);
  const dash = process.argv.indexOf("--");
  const files = dash === -1 ? [] : process.argv.slice(dash + 1);
  if (files.length === 0) fail("no file given");
  let results;
  const judged = [];
  try {
    results = files.map((file, i) => {
      const real = fs.realpathSync(path.resolve(folder, file));
      if (real !== folder && !real.startsWith(folder + path.sep)) fail("outside the folder: " + file);
      const text = fs.readFileSync(real, "utf8");
      let sheets = null;
      let markup = null;
      const ctx = {
        file: real,
        text,
        sheets: () => (sheets ??= sheetsOf(real, text)),
        markup: () => (markup ??= markupOf(real, text)),
      };
      const messages = check(ctx).map((f) => ({ ruleId: rule, severity: 2, line: f.line, column: 1, message: f.message }));
      if (!broken.has(real)) judged.push(i);
      return messages.length ? { filePath: real, messages } : null;
    }).filter(Boolean);
  } catch (error) {
    fail("error: " + (error && error.message ? error.message : String(error)));
  }
  process.stderr.write(checkedLine(judged));
  process.stdout.write(JSON.stringify(results) + "\n");
  process.exit(results.length ? 1 : 0);
}

export const CHECK_NAMES = Object.keys(CHECKS);
