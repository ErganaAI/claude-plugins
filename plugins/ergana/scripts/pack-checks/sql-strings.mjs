// The SQL strings of a code file: the literal text of the database calls the file makes (the sql and $queryRaw tags,
// $queryRaw* and $executeRaw*, raw, query, unsafe and pg-promise calls in JS, TS and a .vue file's scripts and template;
// Python text, execute*, fetch*, raw and RunSQL; the calls of Go, Java, Kotlin, Ruby, PHP and C# in sql-lexers.mjs) and
// of constants that start with a capital SQL keyword, for the SQL checks (sql-engine.mjs).
// A literal is a list of parts: { text, line } (the file line of the part's first character) and { hole: true } for an
// interpolation; the list of a tagged template, SQL for sure, is `tagged`. A file is parsed only when it holds such a tag,
// or a quote, backtick or parenthesis followed, after any blanks and newlines, by an SQL keyword in any case.
import { Limit, hasExtension } from "./lib/files.mjs";
import { babel, children, parse as parseJs } from "./js.mjs";
import * as python from "./python.mjs";
import { KEYWORDS, LEXED, hole, lexedLiterals, lineAt, lineStarts, startsSql } from "./sql-lexers.mjs";
import { vueProgram } from "./vue.mjs";

// A quote (a triple-quoted string matches through its last quote), a backtick or a parenthesis, then a keyword, or a tag
// of JS_TAGS and its backtick (sql<T>`...`); in a Ruby or PHP file, also a heredoc's opening.
const OPENS_SQL = new RegExp("[\"'`(]\\s*(?:" + KEYWORDS + ")\\b|(?:\\bsql|\\$(?:query|execute)Raw\\w*)(?:<[^`]{0,200}>)?`", "i");
// a lexed language may also open SQL in a heredoc or (Ruby) a %-literal of any delimiter: %Q{SELECT ...}
const LEXED_OPENS = new RegExp("<<[~-]?\\s*[\"']?[A-Za-z_]|%[qQ]?[^\\w\\s]\\s*(?:" + KEYWORDS + ")\\b", "i");
const JS_FILE = /\.(tsx|ts|jsx|js|mjs|cjs)$/i;
const PY_FILE = /\.(py|pyi)$/i;

const JS_TAGS = /^(sql|\$queryRaw\w*|\$executeRaw\w*)$/;
const JS_CALLS = /^(sql|raw|query|unsafe|\$queryRaw\w*|\$executeRaw\w*|none|one|oneOrNone|many|manyOrNone|any|result|multi|multiResult|stream|func|proc)$/;
const PY_CALLS = /^(text|execute\w*|fetch\w*|raw|RunSQL)$/;

// -- JavaScript and TypeScript ---------------------------------------------------------------------------------------

const calleeName = (node) => node.type === "Identifier" ? node.name
  : (node.type === "MemberExpression" || node.type === "OptionalMemberExpression") && !node.computed && node.property.type === "Identifier"
    ? node.property.name : "";

// A JS escape or a source line break. Like Python's (below), an escape that makes a line break, a tab or a return reads
// as a space and a real line break as a newline, so each character keeps its file line; a line continuation ends the
// part and the next part starts on the next line.
const JS_ESCAPE = /\\(\r\n|[\n\r\u2028\u2029]|x[0-9a-fA-F]{2}|u\{[0-9a-fA-F]+\}|u[0-9a-fA-F]{4}|[0-3][0-7]{0,2}|[4-7][0-7]?|[^])|\r\n?|[\n\u2028\u2029]/g;
const JS_ESCAPED = { b: "\b", f: " ", n: " ", r: " ", t: " ", v: " " };
const jsEscape = (e) => {
  let c = e in JS_ESCAPED ? JS_ESCAPED[e] : e;
  if (/^[0-7]/.test(e)) c = String.fromCharCode(parseInt(e, 8));
  else if (e.length > 1) {
    const cp = parseInt(e.replace(/^[xu]\{?|\}$/g, ""), 16);
    c = cp <= 0x10ffff ? String.fromCodePoint(cp) : "?";
  }
  return /[\n\r\u2028\u2029]/.test(c) ? " " : c;
};

// The parts of a string's or template piece's source text (no quotes), the first on `line`.
function jsPieces(raw, line) {
  const parts = [];
  let text = "";
  let at = 0;
  for (const m of raw.matchAll(JS_ESCAPE)) {
    text += raw.slice(at, m.index);
    at = m.index + m[0].length;
    const e = m[1];
    if (e === undefined) text += "\n";
    else if (/^[\n\r\u2028\u2029]/.test(e)) {
      if (text) parts.push({ text, line });
      line += text.split("\n").length;
      text = "";
    } else text += jsEscape(e);
  }
  text += raw.slice(at);
  if (text || !parts.length) parts.push({ text, line });
  return parts;
}

// The parts of a string-valued expression (a string, a template, a concatenation), or null for anything else.
function jsParts(node) {
  switch (node.type) {
    case "StringLiteral":
      return node.extra?.raw ? jsPieces(node.extra.raw.slice(1, -1), node.loc.start.line)
        : [{ text: node.value, line: node.loc.start.line }];
    case "TemplateLiteral": {
      const parts = [];
      node.quasis.forEach((quasi, i) => {
        if (i > 0) parts.push(hole);
        parts.push(...jsPieces(quasi.value.raw, quasi.loc.start.line));
      });
      return parts;
    }
    case "BinaryExpression": {
      if (node.operator !== "+") return null;
      const left = jsParts(node.left);
      const right = jsParts(node.right);
      if (!left && !right) return null;
      return [...(left || [hole]), ...(right || [hole])];
    }
    case "ParenthesizedExpression":
    case "TSAsExpression":
    case "TSSatisfiesExpression":
      return jsParts(node.expression);
    default:
      return null;
  }
}

function jsLiterals(ast, tick) {
  const found = [];
  const walk = (node) => {
    tick();
    let parts = null;
    if (node.type === "TaggedTemplateExpression") {
      if (JS_TAGS.test(calleeName(node.tag))) parts = Object.assign(jsParts(node.quasi), { tagged: true });
    } else if (node.type === "CallExpression" || node.type === "OptionalCallExpression") {
      if (node.arguments.length && JS_CALLS.test(calleeName(node.callee))) parts = jsParts(node.arguments[0]);
    } else if (node.type === "VariableDeclarator" && node.init) {
      const own = jsParts(node.init);
      if (own && startsSql(own)) parts = own;
    } else if (node.type === "AssignmentExpression" && node.operator === "=") {
      const own = jsParts(node.right);
      if (own && startsSql(own)) parts = own;
    }
    if (parts) {
      found.push(parts);
      return;
    }
    for (const [child] of children(node)) walk(child);
  };
  walk(ast.program);
  return found;
}

// -- Python ----------------------------------------------------------------------------------------------------------

const significant = (kids) => kids.filter((k) => k.type !== "Comment");

// A Python escape as SQL reads it. A newline, tab or return escape reads as a space, never as a line break, so each
// later character keeps its file line; SQL reads both as white space.
const PY_ESCAPE = /\\(\r\n|\n|[\\'"abfnrtv]|x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|U[0-9a-fA-F]{8}|[0-7]{1,3}|N\{[^}]*\})/g;
const ESCAPED = { "\\": "\\", "'": "'", '"': '"', a: "\x07", b: "\b", f: " ", n: " ", r: " ", t: " ", v: " " };
const unescape = (s) => s.replace(PY_ESCAPE, (m, e) => {
  if (e === "\n" || e === "\r\n") return "";
  if (e in ESCAPED) return ESCAPED[e];
  const cp = /^[0-7]/.test(e) ? parseInt(e, 8) : e[0] === "N" ? NaN : parseInt(e.slice(1), 16);
  const c = cp >= 0 && cp <= 0x10ffff ? String.fromCodePoint(cp) : "?";
  return /[\n\r\u2028\u2029]/.test(c) ? " " : c;
});

// The parts of a Python string token: a String, or a FormatString whose replacements are holes; null for bytes.
function pyString(node, text, starts) {
  const open = /^([A-Za-z]*)("""|'''|"|')/.exec(text.slice(node.start, node.end));
  if (!open) return null;
  const prefix = open[1].toLowerCase();
  if (prefix.includes("b")) return null;
  const value = prefix.includes("r") ? (s) => s : unescape;
  const from = node.start + open[0].length;
  const to = node.end - open[2].length;
  const parts = [];
  let at = from;
  // A line continuation ends the piece, so the next one starts on its own file line.
  const piece = (end) => {
    const base = at;
    for (const m of prefix.includes("r") ? [] : text.slice(base, end).matchAll(/\\(\\|\r?\n)/g)) {
      if (m[1] === "\\") continue;
      const stop = base + m.index;
      if (stop > at) parts.push({ text: value(text.slice(at, stop)), line: lineAt(starts, at) });
      at = stop + m[0].length;
    }
    if (end > at) parts.push({ text: value(text.slice(at, end)), line: lineAt(starts, at) });
  };
  if (node.type === "FormatString") {
    for (const kid of node.kids) {
      if (kid.type !== "FormatReplacement") continue;
      piece(kid.start);
      parts.push(hole);
      at = kid.end;
    }
  }
  piece(to);
  if (!parts.length) parts.push({ text: "", line: lineAt(starts, from) });
  return parts;
}

function pyParts(node, text, starts) {
  switch (node.type) {
    case "String":
    case "FormatString":
      return pyString(node, text, starts);
    case "ContinuedString": {
      const parts = [];
      for (const kid of significant(node.kids)) {
        const own = pyParts(kid, text, starts);
        if (!own) return null;
        parts.push(...own);
      }
      return parts;
    }
    case "ParenthesizedExpression": {
      const inner = significant(node.kids).filter((k) => k.type !== "(" && k.type !== ")");
      return inner.length === 1 ? pyParts(inner[0], text, starts) : null;
    }
    case "BinaryExpression": {
      const kids = significant(node.kids);
      if (kids.length !== 3 || kids[1].type !== "ArithOp" || text.slice(kids[1].start, kids[1].end) !== "+") return null;
      const left = pyParts(kids[0], text, starts);
      const right = pyParts(kids[2], text, starts);
      if (!left && !right) return null;
      return [...(left || [hole]), ...(right || [hole])];
    }
    default:
      return null;
  }
}

function pyLiterals(root, text, tick) {
  const starts = lineStarts(text);
  const found = [];
  const walk = (node) => {
    tick();
    let parts = null;
    if (node.py === "Call" && PY_CALLS.test(node.callee)) {
      const args = node.kids.find((k) => k.type === "ArgList");
      const first = args && significant(args.kids).find((k) => k.type !== "(");
      if (first) parts = pyParts(first, text, starts);
    } else if (node.type === "AssignStatement") {
      const value = significant(node.kids).at(-1);
      const own = value && node.kids.length >= 3 ? pyParts(value, text, starts) : null;
      if (own && startsSql(own)) parts = own;
    }
    if (parts) {
      found.push(parts);
      return;
    }
    for (const kid of node.kids) walk(kid);
  };
  walk(root);
  return found;
}

// The SQL literals of a file's text, as { literals } in source order (`partial`: some of a JS, TS or Vue file was not read), or { literals: [], failed: true } when its JS,
// TS, Vue or Python cannot be parsed, or a lexed language's file has a string or comment never closed. `tick` counts the nodes visited (it throws the run's Limit).
export function sqlStrings(text, file, tick = () => {}) {
  const js = JS_FILE.test(file);
  const vue = hasExtension(file, [".vue"]);
  const lexed = LEXED.get(file.slice(file.lastIndexOf(".")).toLowerCase());
  if ((!js && !vue && !lexed && !PY_FILE.test(file)) || !(OPENS_SQL.test(text) || (lexed && LEXED_OPENS.test(text)))) {
    return { literals: [] };
  }
  try {
    if (lexed) {
      const literals = lexedLiterals(text, lexed, tick);
      return literals ? { literals } : { literals: [], failed: true };
    }
    if (js || vue) {
      // a .vue file: its script blocks and template expressions, at their lines in the file
      const ast = vue ? { program: vueProgram(text, file, babel) } : parseJs(text, file);
      return ast ? { literals: jsLiterals(ast, tick), partial: ast.program.partial } : { literals: [], failed: true };
    }
    const tree = python.parse(text, tick, (reason) => {
      throw new Limit(reason);
    });
    // A file the parser marks broken could have a literal read as code (python.mjs's header): it is not read.
    return tree.broken ? { literals: [], failed: true } : { literals: pyLiterals(tree.root, text, tick) };
  } catch (error) {
    if (error instanceof Limit) throw error;
    return { literals: [], failed: true };
  }
}
