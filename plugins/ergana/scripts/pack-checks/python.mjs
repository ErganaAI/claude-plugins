// The Python side of the pattern engine (pattern-engine.mjs): it parses a .py or .pyi file with the parser the plugin
// ships (vendor/node_modules/@lezer/python, loaded by its path, never by a package name a parent folder could answer)
// and gives the engine a tree of plain nodes ({type, start, end, loc, kids}) marked with what Python's own ast would
// call them: py "Name" (a variable read or written: not a def or class name, a parameter, a keyword's name, an imported
// name, an `except ... as` name or a match capture), "Attribute" (x.name, `case A.B`, the dotted parts of a decorator), "Call"
// (callee: the bare name or the last attribute name, "" for any other callee; keywords: their name and the kind of
// their value), "Decorator" (name: its dotted name's last part; args when it is called) and "Import" (sources: `a.b` of
// `import a.b`, `..m` of `from ..m import x`). Every string a matcher sees is the text of a name token, never a
// literal's text: a keyword's value is only none, true, false, string or expression.
//
// A file is `broken`, and the engine reads nothing of it (a run with no finding and such a file is an error, never a
// pass), when the parser marks an error, when a string token is not closed (a raw string continued by a backslash and a
// newline: the parser ends it there, Python does not), when an f-string holds `\{` or `\}` (the parser reads an escape
// and then a replacement field, Python a backslash and literal text), when it is Python 2 (`print "x"`) or when it
// declares a source encoding other than UTF-8, ASCII or Latin-1 (the engine reads UTF-8: in Shift_JIS or UTF-7 a
// literal's bytes would read as other quotes). Names are compared NFKC-normalized, as Python reads them. Each of these
// is a place where the parser could read a literal's text as code, a name a rule could match. The parser also marks some
// valid Python: a bare `yield` (every lifespan handler) is let through; the others stay marks, listed in vendor/README.md.
import { createRequire } from "node:module";

// The heap a single file's parse may add: the parser's error recovery on a malformed file grows its memory far faster
// than the file (a few hundred KB can take gigabytes).
const MAX_PARSE_HEAP = 1024 * 1024 * 1024;

let parser = null;
function load() {
  // @lezer/lr prints a trace on stdout when LOG names "parse": stdout is the engine's JSON.
  delete process.env.LOG;
  parser = createRequire(import.meta.url)("./vendor/node_modules/@lezer/python/dist/index.cjs").parser;
}

// A coding declaration (PEP 263) on line 1, or on line 2 below a blank or comment line 1, whose
// codec is not ASCII-compatible: single-byte codecs keep every ASCII byte, so tokens read the same.
const CODING = /^[ \t\f]*#.*?coding[:=][ \t]*([-\w.]+)/;
const SAME_AS_UTF8 =
  /^(utf-?8(-sig|-unix|-dos|-mac)?|u8|utf|ascii|us-ascii|646|latin-?\d+|iso-?8859-?\d+|l\d|(cp|windows-)125\d|koi8-\w+)$/;
const foreignCoding = (text) => {
  const [first = "", second = ""] = text.split(/\r\n?|\n/, 2);
  const lines = /^[ \t\f]*(#.*)?$/.test(first) ? [first, second] : [first];
  return lines.some((line) => {
    const m = CODING.exec(line);
    return Boolean(m) && !SAME_AS_UTF8.test(m[1].toLowerCase().replace(/_/g, "-"));
  });
};

// Line starts after \n, \r\n or a lone \r, as Python counts lines.
function lineStarts(text) {
  const starts = [0];
  for (const m of text.matchAll(/\r\n?|\n/g)) starts.push(m.index + m[0].length);
  return starts;
}

function lineOf(starts, at) {
  let low = 0;
  let high = starts.length - 1;
  while (low < high) {
    const mid = (low + high + 1) >> 1;
    if (starts[mid] <= at) low = mid;
    else high = mid - 1;
  }
  return low + 1;
}

// The text of a name token (VariableName, PropertyName), never of anything else.
const NAMES = new Set(["VariableName", "PropertyName"]);

// Parents whose direct VariableName children are never a Name: what Python's ast keeps as a plain string.
const NOT_NAME = new Set(["FunctionDefinition", "ClassDefinition", "ImportStatement", "ScopeStatement", "TypeParam",
  "TypeParamList"]);

// The kind of a keyword's value, as engine 1 read it on Python's ast (a Constant None, True, False or str).
function kind(node, text) {
  while (node && node.type === "ParenthesizedExpression") {
    const inner = node.kids.filter((k) => k.type !== "(" && k.type !== ")");
    if (inner.length !== 1) return "expression";
    node = inner[0];
  }
  if (!node) return "expression";
  if (node.type === "None") return "none";
  if (node.type === "Boolean") return text.slice(node.start, node.end) === "True" ? "true" : "false";
  // A string's prefix (the letters before its quote) tells bytes from str; its text is never read.
  const str = (s) => s.type === "String" && !/[bB]/.test(text.slice(s.start, s.start + 3).split(/["']/)[0]);
  if (str(node)) return "string";
  if (node.type === "ContinuedString" && node.kids.length && node.kids.every(str)) return "string";
  return "expression";
}

// A node's children without comments; `=` and not `:=` (the parser gives both the AssignOp type).
const code = (kids) => kids.filter((k) => k.type !== "Comment");
const equals = (k) => Boolean(k) && k.type === "AssignOp" && k.end - k.start === 1;

// The keyword arguments of an ArgList: `name = value` pairs; `*a`, `**k` and `a := 1` are none.
function keywords(args, text) {
  const found = [];
  const kids = code(args.kids);
  for (let i = 0; i + 1 < kids.length; i++) {
    if (kids[i].type === "VariableName" && equals(kids[i + 1])) found.push({ name: kids[i].text, kind: kind(kids[i + 2], text) });
  }
  return found;
}

// Whether a string token ends with the quote it opened with, not escaped: the parser ends an unclosed string at the
// end of its line. Only the quotes and the backslashes before the last one are read.
function closed(s, text) {
  const t = text.slice(s.start, s.end);
  const open = /^[A-Za-z]*("""|'''|"|')/.exec(t);
  if (!open || t.length < open[0].length + open[1].length || !t.endsWith(open[1])) return false;
  let slashes = 0;
  for (let i = t.length - open[1].length - 1; i >= open[0].length && t[i] === "\\"; i--) slashes += 1;
  return slashes % 2 === 0;
}

function calleeName(node) {
  while (node && node.type === "ParenthesizedExpression" && node.kids.length === 3) node = node.kids[1];
  return node && (node.py === "Name" || node.py === "Attribute") ? node.name : "";
}

// A bare `yield`: the parser wants a value after it and marks an empty error there.
const bareYield = (node, kids, i) => kids[i].start === kids[i].end && (node.type === "YieldStatement" ||
  node.type === "YieldExpression") && kids.slice(0, i).every((k) => k.type === "yield" || k.type === "Comment");

let broken = false;

// Marks a node's direct name tokens and the node itself with what Python's ast calls them.
function mark(node, text) {
  const kids = node.kids;
  if (node.type === "PrintStatement") broken = true;
  for (let i = 0; i < kids.length; i++) {
    const kid = kids[i];
    if (kid.type === "⚠" && !bareYield(node, kids, i)) broken = true;
    if ((kid.type === "String" || kid.type === "FormatString") && !closed(kid, text)) broken = true;
    if (node.type === "FormatString" && kid.type === "Escape" && /^\\[{}]$/.test(text.slice(kid.start, kid.end))) broken = true;
  }
  const sig = code(kids);
  for (let i = 0; i < sig.length; i++) {
    const kid = sig[i];
    if (kid.type !== "VariableName") continue;
    const before = i > 0 ? sig[i - 1] : null;
    const after = i + 1 < sig.length ? sig[i + 1] : null;
    let name = true;
    if (NOT_NAME.has(node.type) || node.type === "CapturePattern") name = false;
    else if (node.type === "ParamList") name = equals(before);
    else if (node.type === "ArgList") name = !equals(after);
    else if (node.type === "TryStatement" || node.type === "AsPattern") name = !before || before.type !== "as";
    else if (node.type === "KeywordPattern") name = Boolean(before);
    else if (node.type === "Decorator" && before && before.type === ".") {
      kid.py = "Attribute";
      kid.name = kid.text;
      continue;
    }
    if (name) {
      kid.py = "Name";
      kid.name = kid.text;
    }
  }
  switch (node.type) {
    case "MemberExpression":
    case "AttributePattern": {
      const last = kids[kids.length - 1];
      if (kids.length >= 3 && kids[kids.length - 2].type === "." && last.type === "PropertyName") {
        node.py = "Attribute";
        node.name = last.text;
      }
      break;
    }
    case "ArgList":
      node.keywords = keywords(node, text);
      break;
    case "CallExpression": {
      const args = kids.find((k) => k.type === "ArgList");
      node.py = "Call";
      node.callee = calleeName(kids[0]);
      node.keywords = args ? args.keywords : [];
      break;
    }
    case "Decorator": {
      const at = sig.findIndex((k) => k.type === "ArgList");
      const dotted = sig.slice(1, at === -1 ? sig.length : at);
      const plain = dotted.length % 2 === 1 && dotted.every((k, i) => k.type === (i % 2 ? "." : "VariableName"));
      node.py = "Decorator";
      node.name = plain ? dotted[dotted.length - 1].text : "";
      if (at !== -1) node.args = sig[at].keywords;
      break;
    }
    case "ImportStatement": {
      const sources = [];
      const piece = (k) => (k.type === "VariableName" ? k.text : k.type === "." ? "." : k.type === "Ellipsis" ? "..." : "");
      if (kids.length && kids[0].type === "from") {
        let source = "";
        for (const k of kids.slice(1)) {
          if (k.type === "import") break;
          source += piece(k);
        }
        sources.push(source);
      } else {
        let source = "";
        let alias = false;
        for (const k of kids.slice(1)) {
          if (k.type === ",") {
            sources.push(source);
            source = "";
            alias = false;
          } else if (k.type === "as") alias = true;
          else if (!alias) source += piece(k);
        }
        sources.push(source);
      }
      node.py = "Import";
      node.sources = sources.filter(Boolean);
      break;
    }
    default:
  }
  // A name token's text served the marks above; the matchers see only `name`, set on what Python calls a name.
  for (const kid of kids) delete kid.text;
}

// {root, broken}: the file's tree of plain nodes and whether it holds an error mark. `tick` is called once per node
// (the engine's node budget) and `fail(reason)` throws the engine's limit error: a parse past its heap or a tree too
// deep to build ends there, never in a pass.
export function parse(text, tick, fail) {
  if (!parser) load();
  const starts = lineStarts(text);
  broken = foreignCoding(text);
  try {
    const run = parser.startParse(text);
    const base = process.memoryUsage().heapUsed;
    let tree;
    for (let steps = 1; !(tree = run.advance()); steps++) {
      if (steps % 1024 === 0 && process.memoryUsage().heapUsed - base > MAX_PARSE_HEAP) fail("parse memory");
    }
    const cursor = tree.cursor();
    const build = () => {
      tick();
      const node = { type: cursor.type.isError ? "⚠" : cursor.name, start: cursor.from, end: cursor.to,
        loc: { start: { line: lineOf(starts, cursor.from) } }, kids: [] };
      if (NAMES.has(node.type)) node.text = text.slice(cursor.from, cursor.to).normalize("NFKC");
      if (cursor.firstChild()) {
        do node.kids.push(build()); while (cursor.nextSibling());
        cursor.parent();
      }
      mark(node, text);
      return node;
    };
    const root = build();
    if (root.type === "⚠") broken = true;
    delete root.text;
    return { root, broken };
  } catch (error) {
    if (error instanceof RangeError) fail("parse depth");
    throw error;
  }
}

// A compiled matcher of a Python block, (node) -> bool; `str` is the engine's string matcher compiler.
export function query(q, str) {
  const [op, arg] = Object.entries(q)[0];
  switch (op) {
    case "any": {
      const parts = arg.map((x) => query(x, str));
      return (n) => parts.some((part) => part(n));
    }
    case "call": {
      const callee = str(arg.callee);
      const wanted = (arg.keywords || []).map((k) => ({ name: str(k.name), present: k.present !== false, value: k.value }));
      return (n) => {
        const call = n.py === "Call" ? { callee: n.callee, keywords: n.keywords }
          : n.py === "Decorator" && n.args ? { callee: n.name, keywords: n.args } : null;
        if (!call || !callee(call.callee)) return false;
        return wanted.every((w) => call.keywords.some((k) => w.name(k.name) && (!w.value || k.kind === w.value)) === w.present);
      };
    }
    case "import": {
      const from = str(arg.from);
      return (n) => n.py === "Import" && n.sources.some(from);
    }
    case "identifier": {
      const name = str(arg.name);
      return (n) => n.py === "Name" && name(n.name);
    }
    case "attr": {
      const name = str(arg.name);
      return (n) => n.py === "Attribute" && name(n.name);
    }
    case "decorator": {
      const name = str(arg.name);
      return (n) => n.py === "Decorator" && name(n.name);
    }
    default:
      throw new Error("unknown Python node matcher " + op);
  }
}
