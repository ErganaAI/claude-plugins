// The vue language of the pattern engine (DR-0459.D1): a .vue single-file component or an .html file (an in-DOM
// template) as the syntax tree pattern-engine.mjs walks, so its blocks apply to them as to JSX.
//
// The template is read by @vue/compiler-dom (vendor/vue-compiler-dom.mjs), every script and template expression by
// the vendored Babel, at the lines they hold in the file:
//   - an element is a JSXElement (its tag and self-closing slash as written); a static attribute a JSXAttribute with
//     a string; `:x` / `v-bind:x` the attribute x with its expression; `v-bind="o"` a spread; any other directive the
//     attribute `v-<name>[:<arg>]` (`@click` is `v-on:click`, `#default` is `v-slot:default`, `:[k]` is `v-bind:[k]`,
//     modifiers dropped) with its expression; `{{ e }}` an expression child; text a JSXText. An expression Babel
//     cannot read (a server template's `{{ x|e }}`) is an empty one, never an error.
//   - the script blocks of a .vue file (lang js, jsx, ts or tsx; none with src) are the Program's statements, so
//     imports, calls and identifiers are seen; an .html file's inline JavaScript too, when Babel reads it.
//   - each element selector of a style block (lang css, scss, less or postcss; none with src) is a CSSSelector node
//     {element, scoped}: `p` in `.a p`, `nav a`, nested SCSS rules. Comments, strings, interpolations, custom
//     properties, keyframe steps, at-rule preludes and what parentheses or brackets hold (`:deep(p)`, `[a=b]`) never
//     are: an element is the name a compound selector starts with, nothing else of the sheet.
// Nothing is read but the text given: a block's src is never followed. A .vue file whose script Babel cannot parse
// is unparsable (an exception), as a JavaScript file is.
import { parse as parseTemplate } from "./vendor/vue-compiler-dom.mjs";
import { hasExtension } from "./lib/files.mjs";
import { parseCss } from "./lib/tailwind4.mjs";

const ELEMENT = 1;
const TEXT = 2;
const INTERPOLATION = 5;
const ATTRIBUTE = 6;
const NO_JSX = ["typescript", "decorators-legacy"];
const WITH_JSX = ["jsx", "typescript", "decorators-legacy"];
const SCRIPT_LANGS = new Map([[undefined, WITH_JSX], ["js", WITH_JSX], ["jsx", WITH_JSX], ["tsx", WITH_JSX], ["ts", NO_JSX]]);
const HTML_SCRIPT_TYPES = new Set([undefined, "", "module", "text/javascript", "application/javascript"]);
const RAW_TEXT = new Set(["script", "style", "xmp", "iframe", "noembed", "noframes", "plaintext", "textarea", "title"]);
const STYLE_LANGS = new Set([undefined, "css", "scss", "less", "postcss", "pcss"]);
const ENTITIES = { amp: "&", lt: "<", gt: ">", quot: '"', apos: "'", nbsp: " " };

// A tag or attribute name as the grammar compares it; anything else (a server template's `{%`, a quoted string) is no name.
const NAME = /^[A-Za-z_][A-Za-z0-9_:.-]*(\[\])?$/;
const loc = (line) => ({ start: { line }, end: { line } });
const attrOf = (el, name) => el.props.find((p) => p.type === ATTRIBUTE && p.name === name);
const langOf = (el) => {
  const a = attrOf(el, "lang");
  return a ? (a.value ? a.value.content.toLowerCase() : "") : undefined;
};

// HTML's character references, as the browser reads them before Vue: the common named ones and numeric ones. The
// browser build's own decoder needs a DOM.
function decode(text) {
  return text.replace(/&(#x[0-9a-f]{1,6}|#[0-9]{1,7}|[a-z]{2,6});/gi, (m, ref) => {
    if (ref[0] !== "#") return ENTITIES[ref.toLowerCase()] ?? m;
    const code = ref[1] === "x" || ref[1] === "X" ? parseInt(ref.slice(2), 16) : parseInt(ref.slice(1), 10);
    return code > 0 && code <= 0x10ffff ? String.fromCodePoint(code) : m;
  });
}

export function vueProgram(text, file, babel) {
  const html = hasExtension(file, [".html"]);
  let partial = false; // whether some of the file was not read: a syntax error, a block in another language or file
  const root = parseTemplate(text, { parseMode: html ? "html" : "sfc", decodeEntities: (s) => s, comments: false,
    onError: () => (partial = true), onWarn: () => {} });
  const scripts = [];
  const styles = [];

  // Babel at the block's own place in the file, so lines are the file's; its directives are the program's.
  const directives = [];
  const parseScript = (node, plugins) => {
    const { program, errors } = babel.parse(node.content, { sourceType: "module", errorRecovery: true, allowReturnOutsideFunction: true,
      allowImportExportEverywhere: true, allowUndeclaredExports: true, plugins, startLine: node.loc.start.line,
      startColumn: node.loc.start.column - 1 });
    partial ||= errors.length > 0;
    directives.push(...program.directives);
    return program.body;
  };

  // A template expression, or for an event handler a statement list as an arrow's body (`@click="a++; b()"`). Babel
  // reads it strictly, with no error recovery: text that is not JavaScript (a Mustache comment `{{! x }}` in an
  // .html file, prose) is an empty expression, never names. A stack overflow is the run's error, never empty.
  const empty = (line) => ({ type: "JSXEmptyExpression", loc: loc(line) });
  const expression = (exp, handler) => {
    const line = exp.loc.start.line;
    const source = decode(exp.content);
    if (!source.trim() || (html && source.startsWith("!"))) return empty(line);
    const options = { startLine: line, startColumn: exp.loc.start.column - 1, plugins: ["typescript"] };
    for (const form of handler ? [source, "()=>{" + source + "\n}"] : [source]) {
      try {
        const node = babel.parseExpression(form, options);
        // A handler of comments only has no statement: empty, not a function.
        return form === source || node.body.body.length ? node : empty(line);
      } catch (error) {
        if (error instanceof RangeError) throw error;
      }
    }
    partial = true;
    return empty(line);
  };
  const container = (exp, line, handler = false) => ({ type: "JSXExpressionContainer", loc: loc(line),
    expression: exp ? expression(exp, handler) : empty(line) });

  const attribute = (p) => {
    const line = p.loc.start.line;
    if (p.type === ATTRIBUTE) {
      if (!NAME.test(p.name)) return null;
      return { type: "JSXAttribute", name: { type: "JSXIdentifier", name: p.name }, loc: loc(line),
        value: p.value ? { type: "StringLiteral", value: decode(p.value.content), loc: loc(p.value.loc.start.line) } : null };
    }
    if (p.name === "bind" && !p.arg) return { type: "JSXSpreadAttribute", argument: container(p.exp, line).expression, loc: loc(line) };
    const exp = p.name === "for" && p.forParseResult ? p.forParseResult.source : p.exp;
    // A dynamic argument is `[]`, never its text.
    const arg = p.arg ? (p.arg.isStatic ? p.arg.content : "[]") : "";
    const name = p.name === "bind" && p.arg.isStatic ? arg : "v-" + p.name + (arg ? ":" + arg : "");
    if (!NAME.test(name)) return null;
    // `:x` alone binds x to x (Vue 3.4): an expression all the same.
    const value = exp || p.name === "bind" ? container(exp, line, p.name === "on") : null;
    return { type: "JSXAttribute", name: { type: "JSXIdentifier", name }, value, loc: loc(line) };
  };

  const style = (el, scoped) => {
    const lang = langOf(el);
    const inner = el.children[0];
    if (STYLE_LANGS.has(lang) && !attrOf(el, "src") && inner && inner.type === TEXT) {
      cssElements(inner.content, inner.loc.start.line, scoped, lang, styles);
    } else if (attrOf(el, "src") || inner) {
      partial = true;
    }
  };

  // An .html file's inline script, when it is JavaScript Babel reads (a server template's tags in it are not).
  const inlineScript = (el) => {
    const inner = el.children[0];
    const type = attrOf(el, "type");
    if (attrOf(el, "src") || !HTML_SCRIPT_TYPES.has(type && type.value ? type.value.content.toLowerCase() : undefined)
        || !inner || inner.type !== TEXT) {
      partial ||= Boolean(inner) && !/json$/i.test(type?.value?.content || ""); // JSON is data
      return;
    }
    try {
      scripts.push(...parseScript(inner, WITH_JSX));
    } catch (error) {
      if (error instanceof RangeError) throw error;
      partial = true;
    }
  };

  // The props of an element, less a server template's tags written among them (`{% if a %}disabled{% endif %}`,
  // `{{ x }}`): a name holding an opening or closing mark, and every name while one is open, is no attribute. The
  // marks of one name are read in order (`%}disabled{%` closes, then opens again).
  const props = (list) => {
    const kept = [];
    let open = false;
    for (const p of list) {
      const raw = p.type === ATTRIBUTE ? p.name : p.rawName || "";
      let skip = open;
      for (const mark of raw.matchAll(/\{[{%#]|[}%#]\}/g)) {
        open = mark[0][0] === "{";
        skip = true;
      }
      partial ||= skip;
      if (skip) continue;
      const a = attribute(p);
      if (a) kept.push(a);
    }
    return kept;
  };

  // An element whose content a browser reads as raw text: Vue's tokenizer reads some of it as markup (inside <svg> or
  // <math>, or <xmp>), which would make a string's content a tag; its children are none.
  const children = (list) => list.map(convert).filter(Boolean);
  function convert(node) {
    if (node.type === TEXT) return { type: "JSXText", value: node.content, loc: loc(node.loc.start.line) };
    if (node.type === INTERPOLATION) return container(node.content, node.loc.start.line);
    if (node.type !== ELEMENT) return null;
    const tag = node.tag.toLowerCase();
    if (html && tag === "script") inlineScript(node);
    if (html && tag === "style") style(node, false);
    const line = node.loc.start.line;
    return { type: "JSXElement", loc: loc(line), children: RAW_TEXT.has(tag) ? [] : children(node.children),
      openingElement: { type: "JSXOpeningElement", name: { type: "JSXIdentifier", name: NAME.test(node.tag) ? node.tag : "", loc: loc(line) },
        selfClosing: Boolean(node.isSelfClosing), attributes: props(node.props), loc: loc(line) } };
  }

  const templates = [];
  if (html) {
    templates.push({ type: "VueTemplate", children: children(root.children), loc: loc(1) });
  } else {
    for (const block of root.children) {
      if (block.type !== ELEMENT) continue;
      const lang = langOf(block);
      const src = Boolean(attrOf(block, "src"));
      if (block.tag === "template" && (lang === undefined || lang === "html")) {
        templates.push({ type: "VueTemplate", children: children(block.children), loc: loc(block.loc.start.line) });
        partial ||= src;
      } else if (block.tag === "script" && SCRIPT_LANGS.has(lang) && !src && block.children[0]) {
        scripts.push(...parseScript(block.children[0], SCRIPT_LANGS.get(lang)));
      } else if (block.tag === "style") {
        style(block, Boolean(attrOf(block, "scoped")));
      } else if ((block.tag === "template" || block.tag === "script") && (src || block.children.length)) {
        partial = true;
      }
    }
  }
  // In the file's order, so `once` reports the first match and findings come by line.
  const body = [...scripts, ...templates, ...styles].sort((a, b) => a.loc.start.line - b.loc.start.line);
  return { type: "Program", body, directives, partial, sourceType: "module", loc: loc(1) };
}

// ---- style blocks: element selectors, on lib/tailwind4.mjs's stylesheet reader ----
export function cssElements(css, firstLine, scoped, lang, out) {
  const visit = (node, inKeyframes) => {
    for (const child of node.children || []) {
      if (child.type === "at") visit(child, inKeyframes || /^(-[a-z]+-)?keyframes$/i.test(child.name));
      if (child.type !== "rule") continue;
      const s = child.selector;
      // A rule whose prelude reads as a declaration (`font: bold {`, a missing semicolon) holds a value: no element.
      if (!inKeyframes && !s.includes("\u0001") && !s.startsWith("--") && !/:(\s|$)/.test(s.replace(/\([^()]*\)|\[[^\]]*\]/g, ""))
          && !(lang === "less" && /\bwhen\b/.test(s))) {
        elementsOf(s, child.line, scoped, out);
      }
      visit(child, inKeyframes);
    }
  };
  visit(parseCss(css, firstLine, lang || "css"), false);
}

// The names the compounds of a selector list start with: `a, .b p > span` gives a, p and span.
function elementsOf(selector, line, scoped, out) {
  let depth = 0;
  let boundary = true;
  let at = line;
  for (let i = 0; i < selector.length; i++) {
    const c = selector[i];
    if (c === "\n") at += 1;
    if (c === "(" || c === "[") {
      depth += 1;
      boundary = false;
    } else if (c === ")" || c === "]") {
      depth = Math.max(0, depth - 1);
    } else if (depth > 0) {
      continue;
    } else if (/[\s,>+~]/.test(c)) {
      boundary = true;
    } else if (boundary && /[A-Za-z]/.test(c)) {
      let end = i + 1;
      while (end < selector.length && /[\w-]/.test(selector[end])) end += 1;
      if (selector[end] !== "|") out.push({ type: "CSSSelector", element: selector.slice(i, end), scoped, loc: loc(at) });
      i = end - 1;
      boundary = false;
    } else {
      boundary = false;
    }
  }
}
