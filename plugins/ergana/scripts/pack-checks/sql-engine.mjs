// The pattern engine's SQL language (DR-0456.D1, DR-0459.D1): it runs a check the server serves as data, a rule of a
// closed grammar, on the .sql files a push changes and the SQL strings of its code files (sql-strings.mjs),
// with PostgreSQL's own parser (libpg_query 18, vendored as
// vendor/libpg-query.cjs and .wasm, run by Node's WebAssembly: nothing installed, nothing fetched).
//
//   node sql-engine.mjs -- <file>...      one check, in the checked folder, files relative to it
//   node sql-engine.mjs                   a push's checks, stdin {"jobs": [...]}: run by pack-checks.py (end of file)
//
// stdin: {"check_id": <the check's id>, "rule": <the rule, already validated by pack-checks.py's _sql_node_ok()>}. The
// rule is never an argument. A finding carries the check's id, the file and the line, never what matched, and an error
// line is one of a few fixed texts: a rule cannot read a value back out of the code. It reads only the files its extensions name inside
// the folder (lib/files.mjs: real path, no dot segment, at most 5 MB each, 5000 files and 50 MB in all, function
// bodies and strings parsed again counted too) and visits at most MAX_NODES nodes; past a limit the run is an error, never a pass.
//
// A code file's SQL strings each become one text with every interpolation a $n (a name where SQL wants an identifier),
// else with driver placeholders (:name, %s, %(x)s, ?) replaced, else with every interpolation a name; a string no text
// parses is not SQL and is skipped, and a code file its own parser cannot read is unparsed like a refused .sql file.
// Which files a check reads stays the rule's files.extensions.
//
// The tree is libpg_query's JSON parse tree: a node is an object {Type: {field: value}}, Type a PostgreSQL parse node
// (CreateStmt, ColumnDef, Constraint, FuncCall, A_Const...); a field holding its default (false, 0, "", an empty list)
// is left out of it. The engine adds one field: on CREATE FUNCTION and DO whose body is one string (AS '...' or AS
// $$...$$, never AS 'file', 'symbol', never in c or internal), `body` = {Body: {language: S, quote: "dollar"|"single",
// parsed: bool, stmts: [...]}}, S the language in lower case ("plpgsql" for a DO without one, "" when unnamed). In sql
// or plpgsql, stmts are the body's SQL statements, or libpg_query's PLpgSQL_function tree, each of whose PLpgSQL_expr
// gets `stmts`, its SQL parsed; `parsed` is false when a part of the body could not be parsed or bodies nest deeper
// than MAX_BODY_DEPTH. In any other language the body is opaque text: parsed false, no stmts.
// For a rule of engine 12, a statement that runs a text (EXECUTE, FOR ... IN EXECUTE, RETURN QUERY EXECUTE, OPEN ... FOR
// EXECUTE) gets `executed`, that text parsed, when it is a string, format('...', ...) or pieces joined by || or concat():
// each piece only known at run time is a name of its own (HOLE), the same for the same expression. A text that does not
// parse, or holds SQL written inside another expression (a CASE), counts as a body not read whole, but for a file of the
// folder whose unread text can turn no finding into a pass (`seeks`); a variable's is opaque.
//
// The grammar (pack-checks.py's _sql_node_ok() refuses anything else):
//   rule  {engine: 9|12, language: "sql", files: {extensions: [E...], name?: S}, where?: [P...], report: R}
//   E     ".sql" | ".ts" | ".tsx" | ".js" | ".jsx" | ".mjs" | ".cjs" | ".vue" | ".py" | ".go" | ".java" | ".kt" | ".kts"
//         | ".rb" | ".php" | ".cs"  (a code file: its SQL strings)
//   R     {node: Q, outermost?: bool, once?: bool}
//   P     {name: S} | {segment: S} | {has: Q} | {lacks: Q} | {not: P} | {all: [P]} | {any: [P]}
//   Q     {node: N} | {any: [Q]}
//   N     {type: T, fields?: [F], has?: [H], lacks?: [H], also?: [J], unless?: [J]}
//   F     {path: K, in: [scalar]}          a value at the path equals one of the list (exact equality, DR-0459.D1); a
//                                         value absent from a node that holds the path's last field name equals
//                                         false, 0 and ""
//       | {path: K, name: S}              only on a path ending in a name field (pack-checks.py's SQL_NAME_FIELDS)
//       | {path: K, present: bool}        a value is there (an empty list is not)
//       | {path: K, count: {min?, max?}}  the number of items of the lists there
//   H     {match: Q, same?: [[K, K]], differs?: [[K, K]]}   a node inside this one (has: one at least; lacks: none)
//                                         that matches and, for each `same` pair, holds at its path a value this node
//                                         holds at its own; for each `differs` pair, both hold a value there and none
//                                         of the other's is one of this node's (differs: in has only)
//   J     {match: Q, scope: "file"|"folder", same: [[K, K]], differs?: [[K, K]]}   another node of the file, or of
//                                         any .sql file of the folder, the same way (also: one at least; unless:
//                                         none; differs: in also only). In a rule of engine 12, a name known at run
//                                         time only equals, in an unless, any name; in an also, the same
//                                         expression's; and a string literal ('s."I"', as ::regclass takes it) also equals
//                                         the last name it writes (I), known at run time only or not
//         scope "earlier" (engine 12): of an earlier statement of the file, or of the same DO block; "transaction" (engine 12, also only): of
//         the file, run in the same transaction (places())
//   K     [step...]: a field name or node type walked into, a list on the way walked item by item; or an integer i,
//         the item at position i of a list there (0 the first, -1 the last; none when the list is shorter, nothing
//         on a value that is not a list)
//   S     lib/strings.mjs's matcher, on names only: a path ending in a name field (pack-checks.py's SQL_NAME_FIELDS:
//         relname, schemaname, catalogname, colname, conname, idxname, indexname, policy_name, trigname, rulename,
//         rolename, typname, defname, name, refname, accessMethod and newname, the new name of a RENAME) or in
//         [L, "String", "sval"], L a name list (SQL_NAME_LISTS: funcname, names, defnames, typeName, domainname, the
//         qualified names of functions, types and domains), integer steps aside. A string literal (A_Const) is never a
//         name: its value is read only by `in`, exact equality.
// When the engine cannot tell (a value missing on either side of a `differs` pair, a position past a list's end, the
// path's node missing), the test is false: `differs` is refused in lacks and unless, so an unknown never reports. An
// `unless` over the folder that finds nothing is unknown, so false, when a .sql file of the folder cannot be read; that
// file is counted in the answer's "skipped:" line, and a join over the folder (also, unless) is refused under a
// negation (lacks, unless, a file predicate's lacks or not), which would turn its unknown into a finding.
// A node's line: its own location (a UTF-8 byte offset); under PL/pgSQL, its statement's line; else the smallest line
// inside it; else its statement's (in a LANGUAGE sql body, the body's statement's) first line after blanks and comments. Its end line (endLine): the line before the
// next line of its statement holding a node, else the statement's last line, blank and comment lines left out. Exit 1
// with findings (ESLint's JSON shape), 0 with none, 2 on an error (a limit hit, the parser failing, or pushed files it
// cannot read and none it can). A pushed file the parser cannot read (another dialect, psql's :VAR) is skipped and never
// counts as checked, nor does a file with a SQL or PL/pgSQL body it could not read whole, whose other findings stand;
// the answer's stderr then says "skipped: N file(s) the parser cannot read", N counting both, and those of the folder's
// .sql files a join over the folder met. An extension is matched whatever its case (INIT.SQL).
import { createRequire } from "node:module";
import { createHash, randomBytes } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { str } from "./lib/strings.mjs";
import { Limit, MAX_NODES, SKIP, dotted, enter, fail, finish, folder, hasExtension, realOrNull, reader } from "./lib/files.mjs";
import { sqlStrings } from "./sql-strings.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const MAX_BODY_DEPTH = 2;
const LIMITS = { fileBytes: 5 * 1024 * 1024, files: 5000, bytes: 50 * 1024 * 1024 };
// A check's own budgets and caches: run() starts them anew for each check.
let reads = reader(LIMITS);
let visited = 0;
const spend = () => {
  if (++visited > MAX_NODES) throw new Limit("node budget");
};

// ---- the parser: libpg_query's WebAssembly build, instantiated synchronously from its compiled module ----
let pg = null;
function parser() {
  if (pg) return pg;
  const factory = createRequire(import.meta.url)("./vendor/libpg-query.cjs");
  const m = { compiledWasm: new WebAssembly.Module(fs.readFileSync(path.join(here, "vendor", "libpg-query.wasm"))) };
  factory(m).catch(() => {});
  if (!m.readySync) throw new Error("parser start");
  pg = m;
  return pg;
}

// Runs `call` on the text as a C string; `again` counts its bytes against the read budget (a file's own text is counted
// once, when it is read). A value thrown inside the parser (a trap, its heap limit) is not caught here: it ends the run
// as an error, and the instance is never used again.
function withText(text, call, again = true) {
  if (again) reads.count(Buffer.byteLength(text));
  parser();
  const size = pg.lengthBytesUTF8(text) + 1;
  const ptr = pg._malloc(size);
  if (!ptr) throw new Error("parser memory");
  pg.stringToUTF8(text, ptr, size);
  try {
    return call(ptr);
  } finally {
    pg._free(ptr);
  }
}

// Whether PostgreSQL's lexer would take a time that grows with the square of the text: at each /* it reads again the
// whole run of operator characters it is in, and at each + too, an operator that ends with one being cut to its first
// character. 1e8 characters read again take about 0.2 s.
const rescans = (text) => (text.match(/[~!@#^&|`?+\-*/%<>=]{2,}/g) || [])
  .reduce((cost, run) => cost + run.length * (run.match(/\/\*|\+/g) || []).length, 0) > 1e8;

// The statements of an SQL text, or null when PostgreSQL's grammar refuses it; `again` as in withText(). A text left
// unread for its time marks the file, so that it never counts as checked.
function parseSql(text, again = true) {
  if (text.includes("\0")) return null;
  if (rescans(text)) {
    textUnread = true;
    return null;
  }
  return withText(text, (ptr) => {
    const result = pg._wasm_parse_query_raw(ptr);
    if (!result) throw new Error("parser memory");
    try {
      if (pg.getValue(result + 8, "i32")) return null;
      const tree = pg.getValue(result, "i32");
      if (!tree) throw new Error("parser memory");
      return JSON.parse(pg.UTF8ToString(tree)).stmts || [];
    } finally {
      pg._wasm_free_parse_result(result);
    }
  }, again);
}

// The PL/pgSQL functions of one CREATE FUNCTION or DO statement's text, or null.
function parsePlpgsql(text) {
  if (text.includes("\0")) return null;
  return withText(text, (ptr) => {
    const result = pg._wasm_parse_plpgsql(ptr);
    if (!result) throw new Error("parser memory");
    try {
      const out = pg.UTF8ToString(result);
      return out.startsWith("{") ? JSON.parse(out).plpgsql_funcs || null : null;
    } finally {
      pg._wasm_free_string(result);
    }
  });
}

// ---- the tree ----
const own = (v, key) => v !== null && typeof v === "object" && !Array.isArray(v) && Object.hasOwn(v, key);

// [Type, object] of a node {Type: {...}}, or null.
function wrapper(v) {
  if (!v || typeof v !== "object" || Array.isArray(v)) return null;
  const keys = Object.keys(v);
  if (keys.length !== 1 || !/^[A-Z]/.test(keys[0])) return null;
  const inner = v[keys[0]];
  return inner && typeof inner === "object" && !Array.isArray(inner) ? [keys[0], inner] : null;
}

// Every node [Type, object] inside `value` (itself included), in source order; with `inline`, every other object
// too (a field's struct written without its type, such as a statement's `relation`), as ["", object].
function* nodes(value, inline = false) {
  const stack = [value];
  while (stack.length) {
    const v = stack.pop();
    if (!v || typeof v !== "object") continue;
    spend();
    if (Array.isArray(v)) {
      for (let i = v.length - 1; i >= 0; i--) stack.push(v[i]);
      continue;
    }
    const w = wrapper(v);
    const obj = w ? w[1] : v;
    if (w) yield w;
    else if (inline) yield ["", obj];
    const keys = Object.keys(obj);
    for (let i = keys.length - 1; i >= 0; i--) stack.push(obj[keys[i]]);
  }
}

const CODE_FILE = /\.(tsx|ts|jsx|js|mjs|cjs|vue|py|go|java|kt|kts|rb|php|cs)$/i;
const isSql = (p) => hasExtension(p, [".sql"]);
const readable = (p) => isSql(p) || CODE_FILE.test(p);

let parsed = new Map();
// Whether the file being read holds SQL the parser refuses: a string that starts like a statement (it may be prose), or,
// in `bodyUnread`, a function body or, in `textUnread`, the text of an EXECUTE in one or a tagged template's statement.
let partial = false;
let bodyUnread = false;
let textUnread = false;
const homes = new WeakMap(); // the first line of the statement of a LANGUAGE sql body each of its nodes is in
let executes = false; // whether the rule reads the text of PL/pgSQL's EXECUTE (engine 12)
const STATEMENT = /^\s*(select|insert|update|delete|merge|with|create|alter|drop|truncate|grant|revoke)\b/i;
// A file's statements and the line of its nodes, or null when it cannot be read or parsed. A code file's statements are
// those of its SQL strings (sql-strings.mjs); a code file its own parser cannot read counts as unparsed, like a .sql
// file PostgreSQL refuses (DR-0432.D1).
function info(real) {
  if (parsed.has(real)) return parsed.get(real);
  let found = null;
  partial = false;
  bodyUnread = false;
  textUnread = false;
  const text = reads.read(real, readable);
  if (text !== null) {
    if (isSql(real)) {
      const stmts = parseSql(text, false);
      if (stmts) found = facts(Buffer.from(text, "utf8"), stmts, fileLines(Buffer.from(text, "utf8")));
    } else {
      found = codeFacts(text, real);
    }
  }
  if (found) {
    found.text = text;
    found.partial = partial || bodyUnread || textUnread;
    found.bodyUnread = bodyUnread;
    found.textUnread = textUnread;
  }
  parsed.set(real, found);
  return found;
}

// The statements of every SQL string of a code file, each node on its line of the file; null when the file's own
// parser cannot read it.
function codeFacts(text, real) {
  const { literals, failed, partial: unreadPart } = sqlStrings(text, real, spend);
  if (failed) return null;
  partial ||= Boolean(unreadPart);
  const found = { roots: [], lines: new Map(), ends: new Map(), starts: new Map() };
  for (const parts of literals) {
    const one = literal(parts);
    if (!one) {
      partial ||= STATEMENT.test(built(parts, false, false).text);
      textUnread ||= Boolean(parts.tagged) && refusedStatement(parts); // not prose, so said unread
      continue;
    }
    for (const raw of one.roots) found.roots.push(raw);
    for (const [node, n] of one.lines) found.lines.set(node, n);
    for (const [raw, n] of one.ends) found.ends.set(raw, n);
  }
  return found;
}

// The other words a statement of PostgreSQL or another dialect starts with; each may also name a column or a function.
const OTHER_STATEMENT = /^(select|with|insert|update|delete|analyze|begin|call|cluster|comment|copy|declare|describe|exec|execute|explain|import|lock|optimize|pragma|prepare|refresh|reindex|rename|replace|show|start|use|vacuum)\b(?!\s+as\b)/i;

// Whether a tagged template the parser refuses is a statement, not a fragment of one: it starts like one after its
// comments, or, in parentheses or by a word that may be a name, and is no expression, alias or sort key either.
function refusedStatement(parts) {
  const bytes = Buffer.from(built(parts, false, false).text, "utf8");
  let at = skipBlank(bytes, 0);
  const text = bytes.toString("utf8", at);
  if (STATEMENT.test(text)) return true;
  while (bytes[at] === 40) at = skipBlank(bytes, at + 1);
  const after = (words) => literal([{ text: words, line: 1 }, ...parts]);
  return OTHER_STATEMENT.test(bytes.toString("utf8", at)) && !after("SELECT 1 ORDER BY ")
    && !(/^(\w+\s*)?\(/.test(text) && after("SELECT "));
}

const HOLE_AFTER = /(?:\.|\b(?:from|join|into|update|table|schema))\s*$/i;
const HOLE_BEFORE = /^[\w."]/;
const DRIVER = /\?\?|\?|%\([^)]*\)s|%s|(?<![:\w]):[A-Za-z_]\w*/g;

// The text of a string's parts as SQL, with the line of each of its bytes. A hole is $n, or a name where SQL wants an
// identifier (`names` all: every hole; else only after . FROM JOIN INTO UPDATE TABLE SCHEMA or before a name
// character, a . or a "); `driver` also turns the placeholders of database drivers (:name not ::, %s, %(x)s, ? as $n,
// ?? as a name) into holes. Linear in the parts and their holes.
function built(parts, names, driver) {
  const out = [];
  const unitLines = [];
  let tail = "";
  let n = 0;
  let cur = 1;
  // Adds a piece starting on `line`; a newline in it moves the line on.
  const put = (piece, line) => {
    out.push(piece);
    for (let i = 0; i < piece.length; i++) {
      unitLines.push(line);
      if (piece.charCodeAt(i) === 10) line++;
    }
    tail = (tail + piece).slice(-16);
    cur = line;
  };
  for (let i = 0; i < parts.length; i++) {
    const part = parts[i];
    if (part.hole) {
      const next = parts[i + 1];
      const before = !next || next.hole ? !!next : HOLE_BEFORE.test(next.text);
      n += 1;
      put(names || before || HOLE_AFTER.test(tail) ? "h" + n : "$" + n, cur);
      continue;
    }
    if (!driver) {
      put(part.text, part.line);
      continue;
    }
    let at = 0;
    let line = part.line;
    DRIVER.lastIndex = 0;
    for (let m = DRIVER.exec(part.text); m; m = DRIVER.exec(part.text)) {
      put(part.text.slice(at, m.index), line);
      line = cur;
      n += 1;
      put(m[0] === "??" ? "h" + n : "$" + n, line);
      at = m.index + m[0].length;
    }
    put(part.text.slice(at), line);
  }
  const text = out.join("");
  const bytes = [];
  for (let i = 0; i < text.length; i++) {
    const c = text.charCodeAt(i);
    const size = c < 0x80 ? 1 : c < 0x800 ? 2 : c >= 0xd800 && c <= 0xdbff ? 4 : c >= 0xdc00 && c <= 0xdfff ? 0 : 3;
    for (let k = 0; k < size; k++) bytes.push(unitLines[i]);
  }
  return { text, bytes };
}

// The facts of one string literal (a list of parts), or null when it is not SQL: its text is parsed with every
// interpolation a $n (a name where SQL wants an identifier), else with driver placeholders replaced, else with every
// hole a name; the first PostgreSQL accepts wins, and a text equal to one already refused is not parsed again.
function literal(parts) {
  const tried = new Set();
  for (const [names, driver] of [[false, false], [false, true], [true, false]]) {
    const { text, bytes } = built(parts, names, driver);
    if (tried.has(text)) continue;
    tried.add(text);
    const stmts = parseSql(text);
    if (!stmts) continue;
    const lineAt = (offset) => bytes[Math.min(Math.max(offset, 0), bytes.length - 1)] || 1;
    return facts(Buffer.from(text, "utf8"), stmts, lineAt);
  }
  return null;
}

// The line of a byte offset of a file's text.
function fileLines(bytes) {
  const breaks = [];
  for (let i = bytes.indexOf(10); i !== -1; i = bytes.indexOf(10, i + 1)) breaks.push(i);
  return (offset) => {
    let lo = 0;
    let hi = breaks.length;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (breaks[mid] < offset) lo = mid + 1;
      else hi = mid;
    }
    return lo + 1;
  };
}

function facts(bytes, stmts, lineAt) {
  const lines = new Map();
  const ends = new Map();
  for (const raw of stmts) {
    const from = raw.stmt_location || 0;
    lines.set(raw, lineAt(skipBlank(bytes, from)));
    ends.set(raw, lineAt(lastByte(bytes, from, raw.stmt_len ? from + raw.stmt_len : bytes.length)));
    place(raw.stmt, (o) => o, 0, lines, lineAt);
    attachBody(raw, bytes, (o) => o, lines, lineAt, 0);
  }
  return { roots: stmts, lines, ends, starts: new Map() };
}

// The offset of a statement's last byte before `to`, blanks and semicolons left out.
// ponytail: a comment after the file's last statement still counts as part of it (its end line reaches further).
function lastByte(bytes, from, to) {
  while (to > from + 1 && (bytes[to - 1] <= 32 || bytes[to - 1] === 59)) to--;
  return to - 1;
}

// The first byte at or after `at` that is not white space or a comment.
function skipBlank(bytes, at) {
  for (;;) {
    while (at < bytes.length && (bytes[at] === 32 || (bytes[at] >= 9 && bytes[at] <= 13))) at++;
    if (bytes[at] === 45 && bytes[at + 1] === 45) {
      while (at < bytes.length && bytes[at] !== 10) at++;
    } else if (bytes[at] === 47 && bytes[at + 1] === 42) {
      const close = bytes.indexOf("*/", at + 2);
      at = close === -1 ? bytes.length : close + 2;
    } else {
      return at;
    }
  }
}

// The line of each node of `value` that has a location (its byte offset, `toFile` giving the file's byte offset), or
// every node's line `fixed`.
function place(value, toFile, fixed, lines, lineAt) {
  for (const [, obj] of nodes(value, true)) {
    if (fixed) lines.set(obj, fixed);
    else if (typeof obj.location === "number" && obj.location >= 0) lines.set(obj, lineAt(toFile(obj.location)));
  }
}

const hex = (b) => (b >= 48 && b <= 57) || (b >= 65 && b <= 70) || (b >= 97 && b <= 102);
// The source offset (in `unit`) of each byte of a quoted body's value, from `start` (just after the opening quote) on:
// '' is one quote; in an E'' string (`escapes`), PostgreSQL's backslash escapes; in a U&'' one, those of the character
// `unicode`; a string continued on another line ('a'\n'b') goes on after its next quote. The value's bytes are checked
// against `value`; null when they differ.
function sourceOffsets(unit, start, escapes, unicode, value) {
  const out = [];
  const bytes = [];
  const emit = (from, chunk) => {
    for (const b of chunk) {
      out.push(from);
      bytes.push(b);
    }
  };
  let i = start;
  while (i < unit.length) {
    const b = unit[i];
    if (b === 39) {
      if (unit[i + 1] === 39) {
        emit(i, [39]);
        i += 2;
        continue;
      }
      // A continuation: white space and -- comments holding a newline, then a quote.
      let j = i + 1;
      let newline = false;
      for (;;) {
        if (unit[j] === 10 || unit[j] === 13) newline = true;
        if (unit[j] === 32 || (unit[j] >= 9 && unit[j] <= 13)) j++;
        else if (unit[j] === 45 && unit[j + 1] === 45) while (j < unit.length && unit[j] !== 10 && unit[j] !== 13) j++;
        else break;
      }
      if (newline && unit[j] === 39) {
        i = j + 1;
        continue;
      }
      out.push(i);
      break;
    }
    if (unicode && b === unicode.charCodeAt(0)) {
      // the character twice is itself; else 4 hexadecimal digits, or + and 6, two of these for a surrogate pair
      const code = (j) => (unit[j] === b && /^(?:[0-9a-f]{4}|\+[0-9a-f]{6})/i.exec(unit.toString("latin1", j + 1, j + 8)) || [""])[0];
      const first = code(i);
      const second = /^(?:\+00)?d[89ab]/i.test(first) ? code(i + 1 + first.length) : "";
      const points = [first, second].filter(Boolean).map((digits) => parseInt(digits.replace("+", ""), 16));
      if (first ? points.some((n) => n > 0x10ffff) : unit[i + 1] !== b) return null;
      emit(i, first ? Buffer.from(String.fromCodePoint(...points), "utf8") : [b]);
      i += first ? 1 + first.length + (second ? 1 + second.length : 0) : 2;
      continue;
    }
    if (escapes && b === 92 && i + 1 < unit.length) {
      const c = unit[i + 1];
      const simple = { 98: 8, 102: 12, 110: 10, 114: 13, 116: 9 }[c];
      if (simple !== undefined) {
        emit(i, [simple]);
        i += 2;
      } else if (c >= 48 && c <= 55) {
        let j = i + 1;
        let n = 0;
        while (j < i + 4 && unit[j] >= 48 && unit[j] <= 55) n = n * 8 + unit[j++] - 48;
        emit(i, [n & 255]);
        i = j;
      } else if (c === 120 && hex(unit[i + 2])) {
        const j = hex(unit[i + 3]) ? i + 4 : i + 3;
        emit(i, [parseInt(unit.subarray(i + 2, j).toString("latin1"), 16)]);
        i = j;
      } else if ((c === 117 || c === 85) && unit.subarray(i + 2, i + (c === 117 ? 6 : 10)).every(hex)
                 && i + (c === 117 ? 6 : 10) <= unit.length) {
        const j = i + (c === 117 ? 6 : 10);
        let cp = parseInt(unit.subarray(i + 2, j).toString("latin1"), 16);
        let end = j;
        if (cp >= 0xd800 && cp <= 0xdbff && unit[j] === 92 && unit[j + 1] === 117 && unit.subarray(j + 2, j + 6).every(hex)) {
          const low = parseInt(unit.subarray(j + 2, j + 6).toString("latin1"), 16);
          if (low >= 0xdc00 && low <= 0xdfff) {
            cp = 0x10000 + ((cp - 0xd800) << 10) + (low - 0xdc00);
            end = j + 6;
          }
        }
        if (cp > 0x10ffff || (cp >= 0xd800 && cp <= 0xdfff)) return null;
        emit(i, Buffer.from(String.fromCodePoint(cp), "utf8"));
        i = end;
      } else {
        // Any other escaped character stands for itself (one character, its UTF-8 bytes).
        let j = i + 2;
        while (j < unit.length && (unit[j] & 0xc0) === 0x80) j++;
        emit(i, unit.subarray(i + 1, j));
        i = j;
      }
      continue;
    }
    emit(i, [b]);
    i += 1;
  }
  return Buffer.from(bytes).equals(value) ? out : null;
}

const BODY_LANGUAGES = new Set(["sql", "plpgsql"]);

// When `raw` (a statement of the text `unit`, whose byte offsets `toFile` turns into the file's) is a CREATE FUNCTION or
// DO statement with a one-string body, gives it its `body` field: parsed in SQL or PL/pgSQL, opaque in any other. A SQL
// or PL/pgSQL body not read whole marks the file (`bodyUnread`).
function attachBody(...args) {
  if (readBody(...args) === false) bodyUnread = true;
}

// attachBody()'s work: false when the body is SQL or PL/pgSQL and was not read whole.
function readBody(raw, unit, toFile, lines, lineAt, depth) {
  const w = wrapper(raw.stmt);
  if (!w || (w[0] !== "CreateFunctionStmt" && w[0] !== "DoStmt")) return;
  const [type, obj] = w;
  const options = ((type === "DoStmt" ? obj.args : obj.options) || []).map((o) => o && o.DefElem).filter(Boolean);
  const option = (name) => options.find((d) => d.defname === name);
  const as = option("as");
  const lang = option("language");
  const language = lang ? String((lang.arg && lang.arg.String && lang.arg.String.sval) || "").toLowerCase()
    : type === "DoStmt" ? "plpgsql" : "";
  const items = as && as.arg ? (as.arg.List ? as.arg.List.items || [] : [as.arg]) : [];
  if (items.length !== 1 || !items[0].String || language === "c" || language === "internal") return;
  const source = items[0].String.sval || "";
  const at = typeof as.arg_location === "number" ? as.arg_location : -1;
  if (at < 0 || at >= unit.length) return !BODY_LANGUAGES.has(language);
  const quote = unit[at] === 36 ? "dollar" : "single";
  const start = quote === "dollar" ? unit.indexOf(36, at + 1) + 1 : unit.indexOf(39, at) + 1;
  const body = { language, quote, parsed: false, stmts: [] };
  obj.body = { Body: body };
  if (!BODY_LANGUAGES.has(language)) return;
  if (rescans(source)) return false; // an escape may write what the statement's own text did not show
  if (depth >= MAX_BODY_DEPTH) return false;
  const from = raw.stmt_location || 0;
  const whole = unit.subarray(from, raw.stmt_len ? from + raw.stmt_len : unit.length);
  const text = Buffer.from(source, "utf8");
  // A dollar-quoted body is the source as is; a quoted one maps each of its value's bytes back to the source, or
  // (escapes it cannot follow) to its opening quote.
  const kind = String.fromCharCode(unit[at]).toLowerCase();
  const unicode = kind === "u" ? (/\buescape\s*'([^'])'/i.exec(whole.toString("latin1", start - from)) || ["", "\\"])[1] : "";
  const offsets = quote === "dollar" ? null : sourceOffsets(unit, start, kind === "e", unicode, text);
  const inBody = quote === "dollar" ? (o) => toFile(start + o)
    : offsets ? (o) => toFile(offsets[Math.min(o, offsets.length - 1)]) : () => toFile(at);
  if (language === "sql") {
    const inner = source.trim() ? parseSql(source) : [];
    if (!inner) return false;
    for (const r of inner) {
      place(r.stmt, inBody, 0, lines, lineAt);
      const first = lineAt(inBody(skipBlank(text, r.stmt_location || 0)));
      for (const [, o] of nodes(r.stmt, true)) homes.set(o, first);
      attachBody(r, text, inBody, lines, lineAt, depth + 1);
    }
    body.stmts = inner;
    body.parsed = true;
    return true;
  }
  const create = whole.toString("utf8");
  const funcs = parsePlpgsql(create) || parseRows(create);
  if (!funcs || funcs.length !== 1) return false;
  body.stmts = funcs;
  // the file's line of a line of the body's value, whose newlines an E'' string may write \n
  const starts = [0];
  for (let i = text.indexOf(10); i !== -1; i = text.indexOf(10, i + 1)) starts.push(i + 1);
  body.parsed = plpgsql(funcs[0], (n) => lineAt(inBody(starts[Math.min(n, starts.length) - 1])), lines, depth);
  return body.parsed;
}

// libpg_query has no catalogue: it takes a table%ROWTYPE variable for a scalar and refuses the body at `v.column := ...`.
// Under a type name it does not know, the variable takes any field. So each table%ROWTYPE of the text, in a string or a
// comment too, is parsed as a mark no part of the text holds, its newlines kept for the lines, and the tree gets the
// text back, with the nodes libpg_query gives such a variable: a PLpgSQL_var, and a row of one field where a statement
// writes to it. Null when there is none or the body is still refused.
const NAME = String.raw`(?:"[^"'\\]{1,63}"|[\w$\u0080-\uffff]{1,63})`; // bounded, so the search stays linear
const ROWTYPE = new RegExp(String.raw`(?<![\w$"\u0080-\uffff])${NAME}(?:\s{0,9}\.\s{0,9}${NAME}){0,2}\s{0,9}%\s{0,9}rowtype\b`, "gi");
function parseRows(text) {
  let mark = "ergana_row_";
  while (text.toLowerCase().includes(mark)) mark += "_";
  const types = [];
  const newlines = (type) => type.replace(/[^\n]/g, "");
  const marked = text.replace(ROWTYPE, (type) => mark + (types.push(type) - 1) + "x" + newlines(type));
  const funcs = types.length ? parsePlpgsql(marked) : null;
  const marks = new RegExp(mark + "(\\d+)x(\\n*)", "g");
  const isMark = new RegExp("^" + mark + "\\d+x$");
  // `line`: the line of the statement `v` is in, undefined among the declarations
  const restore = (v, line) => {
    if (typeof v === "string") return v.replace(marks, (_, i, after) => types[i] + after.slice(newlines(types[i]).length));
    if (!v || typeof v !== "object") return v;
    if (Array.isArray(v)) return v.map((item) => restore(item, line));
    return Object.fromEntries(Object.entries(v).map(([key, x]) => {
      if (key === "PLpgSQL_rec" && isMark.test(x.datatype?.PLpgSQL_type?.typname)) {
        const { dno, ...variable } = x;
        if (line === undefined) return ["PLpgSQL_var", restore(variable)];
        return ["PLpgSQL_row", { refname: "(unnamed row)", lineno: line, fields: [{ name: x.refname, varno: dno }] }];
      }
      return [key, restore(x, key.startsWith("PLpgSQL_stmt_") ? x.lineno : line)];
    }));
  };
  return restore(funcs);
}

// Places the PL/pgSQL tree's lines (`lineOf` a statement's lineno, a line of the body's value) and parses each of its
// SQL expressions into the expression's `stmts`, the body of a function it creates included; false when one cannot be
// parsed.
function plpgsql(func, lineOf, lines, depth) {
  let ok = true;
  // places the statements of a text on the body's line `at` and reads the bodies of the functions it creates
  const embed = (stmts, query, at) => {
    const text = Buffer.from(query, "utf8");
    const lineIn = fileLines(text);
    for (const r of stmts) {
      place(r.stmt, 0, lineOf(at), lines, null);
      attachBody(r, text, (o) => o, lines, (o) => lineOf(at + lineIn(o) - 1), depth + 1);
    }
    return stmts;
  };
  const stack = [[func, 1]];
  while (stack.length) {
    const [v, line] = stack.pop();
    if (!v || typeof v !== "object") continue;
    spend();
    if (Array.isArray(v)) {
      for (const item of v) stack.push([item, line]);
      continue;
    }
    const w = wrapper(v);
    if (!w) {
      for (const item of Object.values(v)) stack.push([item, line]);
      continue;
    }
    const [type, obj] = w;
    const at = typeof obj.lineno === "number" && obj.lineno > 0 ? obj.lineno : line;
    lines.set(obj, lineOf(at));
    if (type === "PLpgSQL_expr" && typeof obj.query === "string") {
      const stmts = expression(obj.query, obj.parseMode);
      if (!stmts) ok = false;
      else obj.stmts = embed(stmts, obj.query, at);
      continue;
    }
    for (const item of Object.values(obj)) stack.push([item, at]);
    const run = executes ? obj.dynquery || (RUNS_TEXT.has(type) && obj.query) : null;
    const text = run ? executed(run.PLpgSQL_expr) : null;
    if (text !== null) {
      const stmts = parseSql(text);
      if (stmts) obj.executed = embed(stmts, text, at);
      else textUnread = true;
    }
  }
  return ok;
}

// PostgreSQL cuts a name at 63 bytes: a longer one with a run-time piece becomes one such piece between the first and
// last bytes it is known by, the same for the same name. Strings and comments are met whole, so that a quote inside one
// opens no name; none of these can fail once begun, which keeps it linear.
const TOKENS = /[eE]'[^'\\]*(?:\\[^][^'\\]*)*(?:'|$)|'[^']*(?:'|$)|--[^\n]*|\/\*[^]*?(?:\*\/|$)|"[^"]*(?:"|$)|[\w\u0080-\uffff]+/g;
const digest = (text) => HOLE + createHash("sha256").update(HOLE + text).digest("hex").slice(0, 6);
const uncut = (text) => text.replace(TOKENS, (written) => {
  if (/^(?:[eE]?'|--|\/\*)/.test(written)) return written;
  const quote = written[0] === '"' ? '"' : "";
  const name = quote ? written.slice(1, -1) : written.toLowerCase();
  if (!name.includes(HOLE) || Buffer.byteLength(name) <= 63) return written;
  const start = name.slice(0, name.indexOf(HOLE));
  if (Buffer.byteLength(start) >= 63) return written; // all PostgreSQL keeps is known
  if (/\s/.test(name)) textUnread = true; // or SQL, between the lone quotes of a dollar string or a nested comment
  const end = name.slice(name.lastIndexOf(HOLE) + HOLE.length + 6);
  const ascii = Buffer.byteLength(name) === name.length; // else 8 characters, 24 bytes at most, on each side
  const last = end.slice(ascii ? -16 : -8);
  return quote + start.slice(0, ascii ? 50 - last.length : 8) + digest(name) + last + quote;
});
const RUNS_TEXT = new Set(["PLpgSQL_stmt_dynexecute", "PLpgSQL_stmt_dynfors"]);
// Random, so that no name of a file is taken for one, nor a rule tells an expression's text from it.
const HOLE = "e" + randomBytes(3).toString("hex");
const HOLES = new RegExp(HOLE + "[0-9a-f]{6}", "g");
// A string that may write SQL: it starts with a comment or a statement's first word, or holds a call.
const WRITES_SQL = /^[\s(]*(?:--|\/\*|(?:select|insert|update|delete|merge|with|values|table|explain|create|alter|drop|truncate|grant|revoke|do|begin|set|call|reindex|comment|vacuum|refresh|analyze|cluster|lock|copy|execute|perform)\b)|\w\(/i;
const COMPARES = new Set(["=", "<>", "!=", "<", ">", "<=", ">=", "~~", "!~~", "~~*", "!~~*"]);
const KEYS = new Set(["->", "->>"]); // their right side names a JSON key
let holes = new WeakMap();
// A name for a piece of SQL known at run time only: the same for the same expression, wherever it is written. SQL written
// inside that expression is not read.
function hole(node) {
  if (!node || typeof node !== "object") return HOLE + "000000";
  if (!holes.has(node)) {
    const text = JSON.stringify(node, (k, v) => (k === "location" ? undefined : v));
    holes.set(node, digest(text));
    const compared = new Set(); // the constants only compared with something: no part of the text
    for (const [type, o] of nodes(node)) {
      if (type === "CaseWhen") compared.add(o.expr && o.expr.A_Const);
      const operator = type === "A_Expr" && o.kind !== "AEXPR_NULLIF" && at(o, ["name", "String", "sval"]).join(); // NULLIF returns its side
      if (operator && (COMPARES.has(operator) || KEYS.has(operator))) {
        for (const side of KEYS.has(operator) ? [o.rexpr] : [o.lexpr, o.rexpr].flat()) {
          const { A_Const, List, A_ArrayExpr } = uncast(side);
          for (const c of [{ A_Const }, ...((List && List.items) || (A_ArrayExpr && A_ArrayExpr.elements) || [])]) compared.add(uncast(c).A_Const);
        }
      }
      if (type === "A_Const" && o.sval && !compared.has(o) && WRITES_SQL.test(o.sval.sval || "")) textUnread = true;
    }
  }
  return holes.get(node);
}

// The SQL an EXECUTE's text writes, or null when all of it is known at run time only.
function executed(expr) {
  const stmts = expr && typeof expr.query === "string" ? expression(expr.query, expr.parseMode) : null;
  const target = stmts && stmts.length === 1 && at(stmts[0], ["stmt", "SelectStmt", "targetList", 0, "ResTarget", "val"])[0];
  const text = target ? sqlText(target) : "";
  return /[^\s;]/.test(text.replace(HOLES, "")) ? uncut(text) : null;
}

const uncast = (node) => {
  while (own(node, "TypeCast")) node = node.TypeCast.arg;
  return node || {};
};
const constant = (c) => (c.sval ? c.sval.sval || "" : c.ival ? String(c.ival.ival || 0) : c.fval ? c.fval.fval : c.boolval ? String(Boolean(c.boolval.boolval)) : "");
const joined = (node) => own(node, "A_Expr") && scalars(at(node, ["A_Expr", "name", "String", "sval"])).join() === "||";
function sqlText(node) {
  const w = wrapper(node);
  if (!w) return "";
  const [type, obj] = w;
  if (type === "A_Const") return constant(obj);
  if (type === "TypeCast") return sqlText(obj.arg);
  if (joined(node)) {
    const pieces = [];
    let left = node;
    for (; joined(left); left = left.A_Expr.lexpr) pieces.push(sqlText(left.A_Expr.rexpr)); // a loop: a chain may be long
    return sqlText(left) + pieces.reverse().join("");
  }
  const name = type === "FuncCall" ? scalars(at(obj, ["funcname", -1, "String", "sval"]))[0] : "";
  if (name === "quote_literal" || name === "quote_nullable") return "''";
  if (name === "concat") return (obj.args || []).map(sqlText).join("");
  const [format, ...args] = obj.args || [];
  if (name !== "format" || !at(format, ["A_Const", "sval"]).length) return hole(node);
  let next = 0;
  return sqlText(format).replace(/%(?:(\d+)\$)?-?\d*([sIL%])/g, (_, position, kind) => {
    if (kind === "%") return "%";
    if (position) next = Number(position) - 1;
    const arg = args[next++];
    // a constant argument is its own text, a name quoted
    const known = own(arg, "A_Const") ? constant(arg.A_Const) : null;
    if (kind === "L") return "''";
    if (typeof known !== "string") return hole(arg);
    return kind === "I" ? '"' + known.replaceAll('"', '""') + '"' : known;
  });
}

// A PL/pgSQL expression as SQL: a whole statement (mode 0), an expression (2), an assignment's value (3 to 5).
function expression(query, mode) {
  if (!mode) return parseSql(query);
  if (mode === 2) return parseSql("SELECT " + query);
  // The operator is the first one with SQL on both sides: a[t::int] and a[1:2] hold others. The target's subscripts are
  // read too.
  for (const { 0: operator, index } of query.matchAll(/:=|=/g)) {
    const target = parseSql("SELECT " + query.slice(0, index));
    const value = target && parseSql("SELECT " + query.slice(index + operator.length));
    if (!value) continue;
    const subscripts = target[0].stmt.SelectStmt.targetList?.[0].ResTarget.val.A_Indirection?.indirection || [];
    return [...value, ...subscripts.filter((s) => s.A_Indices).map((stmt) => ({ stmt }))];
  }
  return null;
}

// ---- matchers ----
// The values at a path: a list on the way is walked item by item; only own fields are read.
function at(obj, keys) {
  let level = [obj];
  for (const key of keys) {
    const next = [];
    for (const v of level) {
      spend();
      if (typeof key === "number") {
        const item = Array.isArray(v) ? v[key < 0 ? v.length + key : key] : undefined;
        if (item !== undefined) next.push(item);
      } else if (Array.isArray(v)) {
        for (const item of v) if (own(item, key)) next.push(item[key]);
      } else if (own(v, key)) {
        next.push(v[key]);
      }
    }
    level = next;
  }
  return level;
}
const scalars = (values) => values.flat(Infinity).filter((v) => v === null || typeof v !== "object");
const DEFAULTS = [false, 0, ""];

function field(f) {
  if ("in" in f) {
    const wanted = f.in;
    const last = f.path[f.path.length - 1];
    // A missing value is its default only on a node that would hold it: not past a list's end, not on another node.
    const absent = typeof last === "string" && wanted.some((v) => DEFAULTS.includes(v));
    const holder = (v) => v !== null && typeof v === "object" && (!Array.isArray(v) || v.some(holder));
    return (obj) => {
      const values = scalars(at(obj, f.path));
      if (values.length) return values.some((v) => wanted.includes(v));
      return absent && at(obj, f.path.slice(0, -1)).some(holder);
    };
  }
  if ("name" in f) {
    const m = str(f.name);
    return (obj) => scalars(at(obj, f.path)).some((v) => typeof v === "string" && m(v));
  }
  if ("present" in f) return (obj) => at(obj, f.path).some((v) => v !== null && !(Array.isArray(v) && !v.length)) === f.present;
  const { min = 0, max = Infinity } = f.count;
  return (obj) => {
    const n = at(obj, f.path).reduce((sum, v) => sum + (Array.isArray(v) ? v.length : 0), 0);
    return n >= min && n <= max;
  };
}

// The relation a string literal names as ::regclass takes it ('s."I"'), or null. Longer than two names, it is none.
function written(v) {
  const m = typeof v === "string" && v.length < 135 ? /^(?:(?:"([^"]+)"|([\w$]+))\.)?(?:"([^"]+)"|([\w$]+))$/.exec(v) : null;
  return m && { schemaname: m[1] || m[2], relname: m[3] || m[4] };
}
const unknown = (v) => typeof v === "string" && v.includes(HOLE);
// True when, for each pair of paths, the other node holds at its path a value this one holds at its own; in a rule of
// engine 12 with `loose`, a name known at run time only is any name, but a literal's: it may be any text.
function shares(pairs, mine, other, loose = false) {
  return pairs.every(([a, b]) => {
    const left = new Set(scalars(at(mine, a)));
    const values = scalars(at(other, b));
    const literal = b.slice(-2).join() === "sval,sval";
    if (executes && literal) {
      for (const name of values.map(written)) if (name) values.push(name.relname);
    }
    const any = executes && loose && left.size > 0;
    const mineUnknown = any && [...left].some(unknown);
    return values.some((v) => {
      spend();
      return left.has(v) || mineUnknown || (any && !literal && unknown(v));
    });
  });
}

// Where each node of a file runs: its statement's position (at), those of a PL/pgSQL body counted too, and its
// transaction (run), as numbers; the transaction is null for a block that commits by itself. A file is one transaction,
// as most migration tools run it, but for its own BEGIN and COMMIT and Liquibase's changesets; one that holds a statement
// PostgreSQL refuses in a transaction, or a comment telling its tool to open none, runs statement by statement outside
// them (a changeset by itself).
const APART = new Set(["CreatedbStmt", "DropdbStmt", "AlterSystemStmt", "CreateTableSpaceStmt", "DropTableSpaceStmt"]);
const COMMITS = new Set(["PLpgSQL_stmt_commit", "PLpgSQL_stmt_rollback"]);
// a line that says only that, after its tool's name (goose, sqlx, tern), or a setting (dbmate, Liquibase, Flyway, atlas)
const NO_TRANSACTION = new RegExp([
  String.raw`^[ \t]*-{2,}!?[ \t]*(?:\+\w+[ \t]+)?(?:[+\w][\w+:.-]*[ \t]+)?(?:no|disable)[ _-]?(?:transaction|tx)[ \t\r-]*$`,
  String.raw`^[ \t]*--[ \t]*no-transaction\b`,
  String.raw`^[ \t]*--.*\b(?:transaction[:=]|(?:run|execute)intransaction[ \t]*[:=][ \t]*)["']?(?:false|off|none)\b`,
  String.raw`^[ \t]*--.*\btxmode[ \t]+none\b`].join("|"), "im");
const LIQUIBASE = /^[ \t]*--[ \t]*liquibase[ \t]+formatted[ \t]+sql/im;
const CHANGESET = /^[ \t]*--[ \t]*changeset[ \t]+(?:"[^"]+"|[^\s:][^:]*):\s*\S/i;
function runsApart(stmt) {
  const [type, s] = Object.entries(stmt)[0] || [];
  return APART.has(type) || Boolean(s && (s.concurrent || s.is_vacuumcmd)) && ["IndexStmt", "DropStmt", "VacuumStmt"].includes(type)
    || (type === "ReindexStmt" && scalars(at(s, ["params", "DefElem", "defname"])).includes("concurrently"))
    || (type === "AlterTableStmt" && at(s, ["cmds", "AlterTableCmd", "def", "PartitionCmd", "concurrent"]).includes(true))
    || (type === "DoStmt" && [...nodes(s)].some(([t]) => COMMITS.has(t)));
}
function places(f) {
  if (f.places) return f.places;
  // the file in parts, a changeset each: its first line, and whether it runs statement by statement
  const all = f.text.split("\n");
  const starts = [0, ...(LIQUIBASE.test(f.text) ? all.flatMap((text, i) => (CHANGESET.test(text) ? [i + 1] : [])) : [])];
  const parts = starts.map((first, i) => ({ first, alone: NO_TRANSACTION.test(all.slice(Math.max(first - 1, 0), i + 1 < starts.length ? starts[i + 1] - 1 : all.length).join("\n")) }));
  const partOf = new Map();
  let part = 0;
  for (const raw of f.roots) {
    while (part + 1 < parts.length && parts[part + 1].first < f.lines.get(raw)) part++;
    partOf.set(raw, parts[part]);
    if (!parts[part].alone) parts[part].alone = runsApart(raw.stmt);
  }
  f.places = new Map();
  let n = 0;
  let position = 0;
  let open = false;
  let current = parts[0];
  for (const raw of f.roots) {
    const kind = raw.stmt.TransactionStmt ? raw.stmt.TransactionStmt.kind || "TRANS_STMT_BEGIN" : "";
    const begins = /_(BEGIN|START)$/.test(kind);
    const edge = begins ? !open : /_(COMMIT|ROLLBACK|PREPARE)$/.test(kind); // PostgreSQL ignores a BEGIN in a transaction
    const next = partOf.get(raw) !== current;
    current = partOf.get(raw);
    if (next) open = false;
    if (edge || next || (current.alone && !open)) n++;
    if (edge) open = begins;
    position++;
    const inside = [...nodes(raw.stmt)];
    const run = inside.some(([t]) => t === "PLpgSQL_stmt_commit") ? null : n;
    for (const [t, o] of inside) {
      if (t.startsWith("PLpgSQL_stmt_")) position++;
      f.places.set(o, { at: position, run });
    }
  }
  return f.places;
}

// True when, for each pair of paths, both nodes hold a value there and none the other holds is one this one holds.
function differs(pairs, mine, other) {
  return pairs.every(([a, b]) => {
    const left = new Set(scalars(at(mine, a)));
    const right = scalars(at(other, b));
    return left.size > 0 && right.length > 0 && right.every((v) => {
      spend();
      return !left.has(v);
    });
  });
}

// A compiled query: (type, object, file) -> bool; every matcher it calls gets the file too.
function query(q) {
  if (q.any) {
    const parts = q.any.map(query);
    return (t, o, f) => parts.some((p) => p(t, o, f));
  }
  const n = q.node;
  const fields = (n.fields || []).map(field);
  const inside = (list, want) => (list || []).map((h) => {
    const match = query(h.match);
    const same = h.same || [];
    const diff = h.differs || [];
    return (obj, f) => {
      for (const [t, o] of nodes(obj)) if (o !== obj && match(t, o, f) && shares(same, obj, o) && differs(diff, obj, o)) return want;
      return !want;
    };
  });
  const tests = [...inside(n.has, true), ...inside(n.lacks, false), ...joins(n.also, true), ...joins(n.unless, false)];
  return (type, obj, f) => type === n.type && fields.every((t) => t(obj)) && tests.every((t) => t(obj, f));
}

// What in a match may be true of something missing.
const ABSENCE = /"(?:lacks|unless|not|count)"|false|""|[[,]0[,\]]/;
// The nodes of a file or of the folder another node is compared with, matched once per (join, file).
function joins(list, want) {
  if ((list || []).some((j) => j.scope === "folder" && (want || ABSENCE.test(JSON.stringify(j.match))))) seeks = true;
  return (list || []).map((j) => {
    const match = query(j.match);
    const diff = j.differs || [];
    const cache = new Map();
    const hits = (f) => {
      if (!cache.has(f)) {
        const found = [];
        for (const raw of f.roots) for (const [t, o] of nodes(raw.stmt)) if (match(t, o, f)) found.push(o);
        cache.set(f, found);
      }
      return cache.get(f);
    };
    return (obj, f) => {
      const mine = j.scope === "earlier" || j.scope === "transaction" ? places(f).get(obj) : null;
      for (const other of j.scope === "folder" ? folderFiles() : [f]) {
        for (const o of hits(other)) {
          if (mine) {
            spend();
            const its = places(f).get(o);
            if (j.scope === "earlier" && its.at >= mine.at) break; // hits come in source order
            if (j.scope === "transaction" && (mine.run === null || its.run !== mine.run)) continue;
          }
          if (o !== obj && shares(j.same, obj, o, !want) && differs(diff, obj, o)) return want;
        }
      }
      // none found: unknown for `unless` when a .sql file of the folder could not be read
      return !want && !(j.scope === "folder" && unread.size);
    };
  });
}

let all = null;
let unread = new Set(); // the files the parser cannot read, pushed or of the folder: an `unless` over the folder cannot tell
let unreadBodies = new Set(); // the files read but for a function body, pushed or of the folder
let unreadTexts = new Set(); // the pushed files read but for the text of an EXECUTE or a tagged template
let seeks = false; // whether the rule has a join over the folder that an unread text there may turn into a pass
let pushedCode = [];
// The real path of every .sql file of the folder (no dot folder, no build folder), in name order.
function* sqlPaths(dir = folder) {
  let entries = [];
  try {
    entries = fs.readdirSync(dir, { withFileTypes: true });
  } catch {
    return;
  }
  entries.sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0));
  for (const e of entries) {
    if (e.name.startsWith(".")) continue;
    const full = path.join(dir, e.name);
    if (e.isDirectory()) {
      if (!SKIP.has(e.name)) yield* sqlPaths(full);
    } else if (isSql(e.name)) {
      const real = realOrNull(full);
      if (real) yield real;
    }
  }
}
// Every .sql file of the folder the parser reads, then the pushed code files the rule reads (their SQL strings; V5): a
// folder-wide join sees both.
function folderFiles() {
  if (all) return all;
  all = [];
  for (const real of [...sqlPaths(), ...pushedCode]) {
    const f = info(real);
    if (f) all.push(f);
    else unread.add(real);
    if (f && (f.bodyUnread || (seeks && f.textUnread))) unreadBodies.add(real);
  }
  return all;
}

// ---- file predicates ----
function segments(file) {
  const rel = path.relative(folder, path.dirname(file));
  return rel ? rel.split(path.sep) : [];
}

function predicate(p) {
  const [op, arg] = Object.entries(p)[0];
  switch (op) {
    case "name": {
      const m = str(arg);
      return (file) => m(path.basename(file));
    }
    case "segment": {
      const m = str(arg);
      return (file) => segments(file).some(m);
    }
    case "has":
    case "lacks": {
      const match = query(arg);
      return (file) => {
        const f = info(file);
        return Boolean(f) && (matches(f, match, false).length > 0) === (op === "has");
      };
    }
    case "not": {
      const inner = predicate(arg);
      return (file) => !inner(file);
    }
    case "all": {
      const parts = arg.map(predicate);
      return (file) => parts.every((x) => x(file));
    }
    case "any": {
      const parts = arg.map(predicate);
      return (file) => parts.some((x) => x(file));
    }
    default:
      throw new Error("unknown file predicate");
  }
}

// ---- reporting ----
function matches(f, match, outermost) {
  const found = [];
  const inner = new Set();
  for (const raw of f.roots) {
    for (const [t, o] of nodes(raw.stmt)) {
      if (inner.has(o) || !match(t, o, f)) continue;
      found.push([o, raw]);
      if (outermost) for (const [, below] of nodes(o)) inner.add(below);
    }
  }
  return found;
}

function line(f, obj, raw) {
  if (f.lines.has(obj)) return f.lines.get(obj);
  let first = Infinity;
  for (const [, o] of nodes(obj, true)) if (f.lines.has(o)) first = Math.min(first, f.lines.get(o));
  return first === Infinity ? homes.get(obj) || f.lines.get(raw) : first;
}

// A node's last line: the line before the next line of its statement that holds a located node after its own last one,
// or its statement's last line when none does, blank and comment lines before it left out. Lines made only of keywords (ON DELETE CASCADE, FOR UPDATE, a closing
// parenthesis) thus belong to the node before them, so a push that changes any line of a finding counts it as changed
// (DR-0484.D1).
function lastLine(f, obj, raw) {
  let last = line(f, obj, raw);
  for (const [, o] of nodes(obj, true)) if (f.lines.has(o)) last = Math.max(last, f.lines.get(o));
  if (!f.starts.has(raw)) {
    const found = new Set();
    for (const [, o] of nodes(raw.stmt, true)) if (f.lines.has(o) || homes.has(o)) found.add(f.lines.get(o) || homes.get(o));
    f.starts.set(raw, [...found].sort((a, b) => a - b));
  }
  const next = f.starts.get(raw).find((n) => n > last);
  let end = next ? next - 1 : Math.max(last, f.ends.get(raw) || last);
  // ponytail: blank and `--` lines are left out, a /* */ comment's lines are not
  f.rows ||= f.text.split("\n");
  while (end > last && /^\s*(--.*)?$/.test(f.rows[end - 1] || "")) end--;
  return end;
}

function run(rule, files) {
  const name = rule.files.name ? str(rule.files.name) : () => true;
  const where = (rule.where || []).map(predicate);
  const match = query(rule.report.node);
  const results = [];
  let unparsed = 0;
  const judged = new Set();
  let checked = 0;
  const chosen = [];
  for (const file of files) {
    const real = realOrNull(path.resolve(folder, file));
    if (!real || dotted(real) || !hasExtension(real, rule.files.extensions) || !name(path.basename(real))) continue;
    chosen.push(real);
  }
  pushedCode = chosen.filter((real) => !isSql(real));
  for (const real of chosen) {
    const f = info(real);
    if (!f) {
      unparsed += 1;
      unread.add(real);
      continue;
    }
    checked += 1;
    if (!f.partial) judged.add(real);
    if (f.bodyUnread) unreadBodies.add(real);
    else if (f.textUnread) unreadTexts.add(real);
    if (!where.every((p) => p(real))) continue;
    let found = matches(f, match, Boolean(rule.report.outermost));
    if (rule.report.once) found = found.slice(0, 1);
    const seen = new Map(); // a finding's line: its last line, the largest of the nodes found on it
    for (const [o, raw] of found) {
      const n = line(f, o, raw);
      seen.set(n, Math.max(seen.get(n) || n, lastLine(f, o, raw)));
    }
    if (seen.size) {
      const messages = [...seen].map(([n, end]) => ({ ruleId: null, severity: 2, line: n, endLine: end }));
      results.push({ filePath: real, messages });
    }
  }
  // a folder file a join could not read may hide a finding of any pushed file
  if (all && unread.size + unreadBodies.size) judged.clear();
  return { results, unparsed, checked, judged };
}

// One check on its files: { code, out, err } as the engine's exit code, stdout and stderr (the header's).
function check(input, files) {
  reads = reader(LIMITS);
  visited = 0;
  parsed = new Map();
  all = null;
  unread = new Set();
  unreadBodies = new Set();
  unreadTexts = new Set();
  pushedCode = [];
  holes = new WeakMap();
  seeks = false;
  executes = Boolean(input && input.rule && input.rule.engine === 12);
  if (!Array.isArray(files) || !files.length || !files.every((f) => typeof f === "string")) {
    return { code: 2, out: "", err: "no file given" };
  }
  if (!input || typeof input !== "object") return { code: 2, out: "", err: "error: no rule on stdin" };
  const id = typeof input.check_id === "string" ? input.check_id : "pattern";
  let outcome;
  try {
    outcome = run(input.rule, files);
  } catch (error) {
    // The parser may be left broken (a trap, its heap limit): the next check starts a new one.
    pg = null;
    // A fixed text: a message from the parser or the runtime may quote the code.
    return { code: 2, out: "", err: error instanceof Limit ? "capped: limit" : error instanceof RangeError ? "capped: depth" : "error: engine" };
  }
  for (const r of outcome.results) for (const m of r.messages) m.ruleId = id;
  // A folder file a join could not read is skipped too: its note says the check did not see everything.
  const said = " file(s) the parser cannot read";
  if (outcome.unparsed && !outcome.checked) return { code: 2, out: "", err: "error: " + outcome.unparsed + said };
  const skipped = unread.size + new Set([...unreadBodies, ...unreadTexts]).size;
  const err = skipped ? "skipped: " + skipped + said : "";
  const checked = files.flatMap((f, i) => (outcome.judged.has(realOrNull(path.resolve(folder, f))) ? [i] : []));
  return { code: outcome.results.length ? 1 : 0, out: JSON.stringify(outcome.results) + "\n", err, checked };
}

// PostgreSQL's own types a column is commonly given: unqualified, a name of pg_catalog wins over a schema's (unless
// search_path names pg_catalog after that schema). Any other type (serial, an enum, a domain) may bring a value of its
// own. INTEGER, TIMESTAMP... parse as pg_catalog.<name>.
const PLAIN_TYPES = new Set(("text uuid json jsonb bytea date time timetz timestamp timestamptz interval bool int2 int4 "
  + "int8 float4 float8 numeric money varchar bpchar name oid xml inet cidr macaddr macaddr8 tsvector tsquery point line "
  + "lseg box path polygon circle int4range int8range numrange tsrange tstzrange daterange").split(" "));
const GIVES_VALUE = ["CONSTR_DEFAULT", "CONSTR_GENERATED", "CONSTR_IDENTITY"];
// The statements that by themselves neither add nor remove a row of a table that is still there; an ALTER TABLE of
// MOVES_ROWS does.
const SCHEMA_ONLY = new Set(["CreateStmt", "IndexStmt", "AlterTableStmt", "DropStmt", "RenameStmt", "CreateEnumStmt",
  "AlterEnumStmt", "CommentStmt"]);
// A comment that may open a part of the file run apart from the rest: a migration's way back (goose, dbmate, tern,
// MyBatis, Play, Liquibase...) or a Liquibase changeset. A word matched by mistake only keeps an alert.
const COMMENT = /--.*|\/\*[^]*?(?:\*\/|$)/g;
const RUN_APART = /\b(?:downs?|downgrade|drop below|undo|roll[ -]?back|revert|backwards?|changeset)\b/i;
const MOVES_ROWS = ["AT_AttachPartition", "AT_DetachPartition", "AT_AddInherit", "AT_DropInherit"];

// Whether an ALTER TABLE only passes on an empty table: ADD COLUMN ... NOT NULL that gives existing rows no value.
function provesEmpty(s) {
  return s.objtype === "OBJECT_TABLE" && (s.cmds || []).some(({ AlterTableCmd: c }) => {
    const column = c && c.subtype === "AT_AddColumn" && !c.missing_ok && c.def && c.def.ColumnDef;
    if (!column) return false;
    const type = ((column.typeName && column.typeName.names) || []).map((n) => n.String && n.String.sval);
    if (!(type.length === 1 ? PLAIN_TYPES.has(type[0]) : type[0] === "pg_catalog")) return false;
    const rules = (column.constraints || []).map((r) => r.Constraint || {});
    return rules.some((r) => r.contype === "CONSTR_NOTNULL" && !r.is_no_inherit)
      && !rules.some((r) => GIVES_VALUE.includes(r.contype));
  });
}

// The line spans of a .sql file's statements on a table the file itself created before them, so empty and not yet
// written by anyone but this file, or proves empty: CREATE INDEX and ALTER TABLE, for pack-checks.py, which drops
// Squawk's NEW_TABLE_RULES findings there. A table is new after
// CREATE TABLE (temporary, a partition, AS SELECT) or CREATE MATERIALIZED VIEW; DROP, a RENAME from or onto its name, SET SCHEMA, SET search_path
// (for unqualified names) and, for every table, a schema renamed or a set_config() of search_path end that. So does another table that becomes its partition or child (ATTACH PARTITION, INHERIT), or one of its
// descendants': altering it then alters that table too, and its rows. Names match exactly as PostgreSQL
// folds them: schema-qualified on one side only is not the same table; the bare name is enough to end newness. Squawk's findings carry a line, so a span that
// shares a line with an index or ALTER TABLE on another table is left out: that statement's finding stays.
// A table is proven empty by an ALTER TABLE that provesEmpty(). An existing table has other writers, so unlike a
// created one it stays so only while the statements are SCHEMA_ONLY; the proof also holds back over the CREATE INDEX
// and ALTER TABLE that directly precede it, since none of them removes a row. It ends when the name may have become
// another table's: a schema or anything but a table or a column renamed, a schema dropped, a table of that name dropped
// or renamed under another spelling (t, app.t). A file with a RUN_APART comment gets no proof.
// ponytail: a full child table (INHERITS) that already had the column lets the ALTER pass; the file cannot show it.
// ponytail: a function an ALTER TABLE or CREATE INDEX runs (DEFAULT, USING, CHECK) may fill the table after the proof,
// or empty it before; nothing here reads what a function does.
// ponytail: a table made with IF NOT EXISTS may have existed, live and full; telling needs the database's state. A third
// element "exists" marks its spans: it counts as new for the two rules the bench measured there (15 false alarms to 1
// true), pack-checks.py's MAY_EXIST_RULES, and as old for the others.
// A third element "index" marks the span of a CREATE INDEX that PostgreSQL cannot build CONCURRENTLY, whatever the table
// holds: ON ONLY, or on a table of `parents` (partitionedTables). Only require-concurrent-index-creation is false there.
// A third element "attach" marks an ALTER TABLE, on a table of `keyed` (partitionedTables), whose every constraint added without NOT VALID is a foreign key the
// project validates under that name on other tables (validatedOn), as PostgreSQL 17 and older want it: each partition
// first, then the partitioned table, which scans nothing. Only constraint-missing-not-valid is false there.
function newTableSpans(f, { parents, keyed }, validated) {
  const made = new Map(); // table: "created", "exists" (perhaps before the file) or "proven" empty
  const key = tableKey;
  const of = (rel) => (rel && rel.relname ? key(rel.schemaname, rel.relname) : null);
  const seen = []; // the CREATE INDEX and ALTER TABLE: {table, span, empty}
  const endProofs = () => {
    for (const [k, how] of [...made]) if (how === "proven") made.delete(k);
  };
  const end = (name) => { // the tables of that name, whatever the schema: it may now be another table's
    for (const k of [...made.keys()]) if (JSON.parse(k)[1] === name) made.delete(k);
  };
  const above = new Map(); // a table's bare name: those of its parents, and of the table itself before a RENAME
  const link = (child, parent) => above.set(child, (above.get(child) || new Set()).add(parent));
  const meets = (name, how) => { // the tables of that name and their ancestors get the rows of an old table (no `how`) or a perhaps old one
    for (const n of (function* up(at, met) {
      if (met.has(at)) return;
      met.add(at);
      yield at;
      for (const next of above.get(at) || []) yield* up(next, met);
    })(name, new Set())) {
      for (const k of [...made.keys()]) {
        if (JSON.parse(k)[1] !== n) continue;
        if (how) made.set(k, how);
        else made.delete(k);
      }
    }
  };
  const create = (rel, s) => {
    const table = of(rel);
    if (!s.if_not_exists) made.set(table, "created");
    else if (made.get(table) !== "created") made.set(table, "exists");
  };
  const runsWhole = !(f.text.match(COMMENT) || []).some((c) => RUN_APART.test(c));
  let since = 0; // the first of `seen` a proof still reaches back to
  for (const raw of f.roots) {
    const [type, s] = Object.entries(raw.stmt || {})[0] || [];
    const moves = type === "AlterTableStmt"
      && (s.cmds || []).some((c) => c.AlterTableCmd && MOVES_ROWS.includes(c.AlterTableCmd.subtype));
    if (moves) since = seen.length + 1; // this statement too met the rows it moves
    else if (type !== "IndexStmt" && type !== "AlterTableStmt") since = seen.length;
    if (moves || !SCHEMA_ONLY.has(type) || s.removeType === "OBJECT_SCHEMA"
      || (type === "RenameStmt" && s.renameType !== "OBJECT_TABLE" && s.renameType !== "OBJECT_COLUMN")) endProofs();
    if (type === "CreateStmt") {
      create(s.relation, s);
      for (const { RangeVar: parent } of s.inhRelations || []) link(s.relation.relname, parent.relname);
    } else if (type === "CreateTableAsStmt") create(s.into && s.into.rel, s);
    else if (type === "DropStmt" && ["OBJECT_TABLE", "OBJECT_MATVIEW"].includes(s.removeType)) {
      for (const o of s.objects || []) {
        end(((o.List && o.List.items) || []).map((i) => i.String && i.String.sval).pop());
      }
    } else if (type === "RenameStmt" && ["OBJECT_TABLE", "OBJECT_MATVIEW"].includes(s.renameType)) {
      const how = made.get(of(s.relation));
      end(s.relation.relname);
      end(s.newname);
      link(s.newname, s.relation.relname);
      link(s.relation.relname, s.newname);
      if (how) made.set(key(s.relation.schemaname, s.newname), how);
    } else if (type === "AlterObjectSchemaStmt" && s.relation) end(s.relation.relname);
    else if ((type === "RenameStmt" && s.renameType === "OBJECT_SCHEMA") || configsPath(raw.stmt)) made.clear();
    else if (type === "VariableSetStmt" && s.name === "search_path") {
      for (const k of [...made.keys()]) if (JSON.parse(k)[0] === "") made.delete(k);
    } else if (type === "IndexStmt" || type === "AlterTableStmt") {
      const table = of(s.relation);
      for (const { AlterTableCmd: c } of s.cmds || []) {
        const [child, parent] = c && c.subtype === "AT_AttachPartition" ? [c.def.PartitionCmd.name, s.relation]
          : c && c.subtype === "AT_AddInherit" ? [s.relation, c.def.RangeVar] : [];
        if (!child) continue;
        const how = made.get(of(child));
        if (!how || how === "exists") meets(parent.relname, how);
        link(child.relname, parent.relname);
      }
      if (type === "AlterTableStmt" && runsWhole && !made.has(table) && provesEmpty(s)) {
        made.set(table, "proven");
        for (const before of seen.slice(since)) if (before.table === table) before.empty = true;
      }
      const index = type === "IndexStmt";
      const proves = (tables) => tables.has(table) && !(setsPath(f) && !s.relation.schemaname);
      const added = scanning(s);
      const attach = added.length > 0 && proves(keyed) && added.every((c) => {
        const on = c.contype === "CONSTR_FOREIGN" && validated.get(c.conname);
        return Boolean(on) && !on.has(s.relation.relname);
      });
      const parent = index && (!s.relation.inh || proves(parents));
      seen.push({ table, span: [f.lines.get(raw), f.ends.get(raw)], empty: made.has(table), exists: made.get(table) === "exists", index, parent, attach });
    }
  }
  const alone = (list, others) => list.map((x) => x.span)
    .filter(([a, b]) => !others.some(({ span: [c, d] }) => c <= b && a <= d));
  const sure = (x) => x.empty && !x.exists;
  const whole = alone(seen.filter(sure), seen.filter((x) => !sure(x)));
  return [
    ...whole,
    ...alone(seen.filter((x) => x.empty), seen.filter((x) => !x.empty)).filter((x) => !whole.includes(x))
      .map((x) => [...x, "exists"]),
    ...alone(seen.filter((x) => x.parent && !x.empty), seen.filter((x) => x.index && !x.parent && !x.empty))
      .map((x) => [...x, "index"]),
    ...alone(seen.filter((x) => x.attach && !x.empty), seen.filter((x) => !x.attach && !x.empty)).map((x) => [...x, "attach"]),
  ];
}

// The constraints an ALTER TABLE adds without NOT VALID.
const scanning = (s) => (s.cmds || []).flatMap(({ AlterTableCmd: c }) => (c && c.subtype === "AT_AddConstraint" && c.def.Constraint
  && !c.def.Constraint.skip_validation ? [c.def.Constraint] : []));
// The foreign keys with a name a file adds without NOT VALID, each with its table.
const foreignKeys = (f) => f.roots.flatMap(({ stmt: { AlterTableStmt: s } }) => (s ? scanning(s) : [])
  .filter((c) => c.contype === "CONSTR_FOREIGN" && c.conname).map((c) => ({ name: c.conname, table: s.relation })));

// The constraints of the project's .sql files a VALIDATE CONSTRAINT names, each with the tables it is on (a table known at
// run time only is a name of its own), read only when a pushed file adds a named foreign key without NOT VALID to a table of `keyed`.
function validatedOn(pushed, keyed, ends) {
  const found = new Map();
  const names = pushed.flatMap(foreignKeys).filter(({ table }) => keyed.has(tableKey(table.schemaname, table.relname))).map((k) => k.name);
  for (const real of names.length ? sqlPaths() : []) {
    if (Date.now() >= ends) return new Map();
    if (segments(real).some((d) => TEST_FOLDERS.has(d.toLowerCase()))) continue;
    const text = reads.read(real, readable);
    if (!text || !/\bvalidate\s+constraint\b/i.test(text) || !names.some((n) => text.includes(n))) continue;
    const f = info(real);
    for (const { stmt } of f ? f.roots : []) for (const [type, s] of nodes(stmt)) {
      if (type !== "AlterTableStmt") continue;
      for (const { AlterTableCmd: c } of s.cmds || []) {
        if (c && c.subtype === "AT_ValidateConstraint") found.set(c.name, (found.get(c.name) || new Set()).add(s.relation.relname));
      }
    }
  }
  return found;
}

const tableKey = (schema, name) => JSON.stringify([schema || "", name]);
// Whether the file sets search_path, by SET or set_config(): its unqualified names may be another schema's.
const setsPath = (f) => f.roots.some(({ stmt }) => (stmt.VariableSetStmt && stmt.VariableSetStmt.name === "search_path") || configsPath(stmt));
function configsPath(stmt) {
  const tree = stmt && stmt.SelectStmt ? JSON.stringify(stmt) : "";
  return tree.includes('"set_config"') && /"search_path"/i.test(tree);
}

// Which tables the project's .sql files prove partitioned, among those `pushed` files index or add a foreign key to: created PARTITION BY, given
// a partition (PARTITION OF, ATTACH PARTITION) or losing one (DETACH PARTITION). The order of the files is not known, so
// a name that another relation also takes (CREATE, AS SELECT, SELECT INTO, RENAME, SET SCHEMA) proves nothing, nor one a
// file the parser cannot read holds, nor one in a schema that another is renamed to (an unqualified name after any such
// rename). A test folder's file (TEST_FOLDERS) proves nothing but may take a name. A DROP is no such sign: a down migration has one. Names match as in newTableSpans; an
// unqualified one proves nothing in a file that sets search_path. Only a file that holds an indexed name is parsed; past
// `ends` (Date.now()) nothing is proven. The answer's `keyed` are those a foreign key is added to: a query of pg_inherits
// whose inhparent = the table proves these too, as a migration loops on the partitions; not `parents`, a table others inherit from
// being indexed CONCURRENTLY like any.
// ponytail: files sqlPaths leaves out (dot and build folders) are not seen, so a plain table made there denies nothing.
// ponytail: a table migrations replaced by a partitioned one of the same name keeps its alerts, and a plain table made
// inside a DO block or outside .sql files is not seen; both would need the migrations run in order.
const TEST_FOLDERS = new Set(["test", "tests", "__tests__", "spec", "specs", "e2e", "fixtures", "__fixtures__", "testdata"]);
const RELATIONS = new Set(["OBJECT_TABLE", "OBJECT_MATVIEW", "OBJECT_VIEW", "OBJECT_FOREIGN_TABLE", "OBJECT_INDEX", "OBJECT_SEQUENCE"]);
// Whether a text may rename a schema; the parser then tells. Two words anywhere: linear, and no comment hides them.
const mayRenameSchema = (text) => /\bschema\b/i.test(text) && /\brename\b/i.test(text);
const NONE = { parents: new Set(), keyed: new Set() };
function partitionedTables(pushed, ends) {
  const names = new Set(pushed.flatMap((f) => f.roots.flatMap(({ stmt }) => (stmt.IndexStmt ? [stmt.IndexStmt.relation.relname] : []))
    .concat(foreignKeys(f).map((k) => k.table.relname))));
  const holds = [...names].map((n) => [n, new RegExp("(?<![\\w$])" + n.replaceAll('"', '""').replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + "(?![\\w$])", "i")]);
  const proven = new Set();
  const inherited = new Set(); // as a query of pg_inherits names them
  const plain = new Map(); // a bare name: the schemas ("" when not said) of the plain tables that have it
  const renamed = new Set(); // the names schemas were renamed to
  const deny = (schema, name) => plain.set(name, (plain.get(name) || new Set()).add(schema || ""));
  for (const real of sqlPaths()) {
    if (Date.now() >= ends) return NONE;
    const text = reads.read(real, readable);
    if (text === null) return NONE;
    const held = holds.filter(([, re]) => re.test(text));
    const schemas = mayRenameSchema(text);
    if (!held.length && !schemas) continue;
    const f = info(real);
    if (!f) {
      if (schemas) return NONE;
      for (const [n] of held) deny("", n);
      continue;
    }
    const moved = setsPath(f);
    const tested = segments(real).some((d) => TEST_FOLDERS.has(d.toLowerCase()));
    const prove = (rel, into = proven) => {
      if (rel && !tested && (rel.schemaname || !moved)) into.add(tableKey(rel.schemaname, rel.relname));
    };
    // CREATE SCHEMA app CREATE TABLE t: the tables it makes are statements of their own, in that schema
    const statements = f.roots.flatMap(({ stmt }) => [stmt, ...((stmt && stmt.CreateSchemaStmt && stmt.CreateSchemaStmt.schemaElts) || [])
      .map((e) => (e.CreateStmt ? { CreateStmt: { ...e.CreateStmt, relation: { schemaname: stmt.CreateSchemaStmt.schemaname, ...e.CreateStmt.relation } } } : e))]);
    for (const [type, s] of /\bpg_inherits\b/i.test(text) ? f.roots.flatMap(({ stmt }) => [...nodes(stmt)]) : []) {
      if (type !== "SelectStmt") continue;
      const from = [...nodes(s.fromClause)];
      const names = from.flatMap(([t, o]) => (t === "RangeVar" && o.relname === "pg_inherits" ? [o.alias ? o.alias.aliasname : o.relname] : []));
      if (!names.length) continue;
      const terms = [s.whereClause, ...from.flatMap(([t, o]) => (t === "JoinExpr" ? [o.quals] : []))]; // those that all hold
      for (const term of terms) { // it grows as an AND is met
        if (own(term, "BoolExpr") && term.BoolExpr.boolop === "AND_EXPR") for (const t of term.BoolExpr.args) terms.push(t);
        if (!own(term, "A_Expr") || term.A_Expr.kind !== "AEXPR_OP" || at(term, ["A_Expr", "name", "String", "sval"]).join() !== "=") continue;
        const sides = [term.A_Expr.lexpr, term.A_Expr.rexpr].map(uncast);
        const column = sides.map((side) => scalars(at(side, ["ColumnRef", "fields", "String", "sval"])))
          .find((c) => c[c.length - 1] === "inhparent" && (c.length === 1 || names.includes(c[c.length - 2])));
        const call = sides.find((side) => at(side, ["FuncCall", "funcname", -1, "String", "sval"]).includes("to_regclass"));
        const named = call ? uncast(at(call, ["FuncCall", "args", 0])[0]) : sides.find((side) => own(side, "A_Const"));
        if (column && own(named, "A_Const")) prove(written(constant(named.A_Const)), inherited);
      }
    }
    for (const stmt of statements) {
      const [type, s] = Object.entries(stmt || {})[0] || [];
      const made = type === "CreateTableAsStmt" ? s.into && s.into.rel : type === "SelectStmt" ? s.intoClause && s.intoClause.rel : null;
      if (made) deny(made.schemaname, made.relname);
      else if (type === "CreateStmt") {
        if (!s.partspec) deny(s.relation.schemaname, s.relation.relname);
        else if (s.relation.relpersistence !== "t") prove(s.relation);
        if (s.partbound) for (const r of s.inhRelations || []) prove(r.RangeVar);
      } else if (type === "RenameStmt" && s.renameType === "OBJECT_SCHEMA") renamed.add(s.newname);
      else if (type === "RenameStmt" && RELATIONS.has(s.renameType)) deny(s.relation.schemaname, s.newname);
      else if (type === "AlterObjectSchemaStmt" && RELATIONS.has(s.objectType)) deny(s.newschema, s.relation.relname);
      else if (type === "AlterTableStmt" && s.objtype === "OBJECT_TABLE"
        && (s.cmds || []).some((c) => c.AlterTableCmd && ["AT_AttachPartition", "AT_DetachPartition"].includes(c.AlterTableCmd.subtype))) {
        prove(s.relation);
      }
    }
  }
  const free = (k) => {
    const [schema, name] = JSON.parse(k);
    if (schema ? renamed.has(schema) : renamed.size) return false;
    const taken = plain.get(name);
    return !taken || (schema && !taken.has(schema) && !taken.has(""));
  };
  const parents = new Set([...proven].filter(free));
  return { parents, keyed: new Set([...parents, ...[...inherited].filter(free)]) };
}

let input;
try {
  input = JSON.parse(fs.readFileSync(0, "utf8"));
} catch {
  fail("error: no rule on stdin");
}
if (input && Array.isArray(input.new_tables) && typeof input.folder === "string") {
  // stdin {"new_tables": [file...], "folder": <absolute>, "project": <absolute, in it>, "seconds": n}: stdout
  // {file: [[first line, last line]...]} for each .sql file of the folder that parses and has statements newTableSpans
  // names. With a project, a second line answers again with the parents its .sql files prove partitioned, and a third with
  // the constraints they validate, read for at most `seconds`; the line before stands when one fails or runs out of time. Exit 0.
  const read = new Map();
  const answer = (tables, validated = new Map()) => {
    const spans = {};
    for (const [file, f] of read) {
      const found = newTableSpans(f, tables, validated);
      if (found.length) spans[file] = found;
    }
    fs.writeSync(1, JSON.stringify(spans) + "\n");
  };
  try {
    executes = true; // validatedOn() reads a partition's VALIDATE run by EXECUTE
    enter(input.folder);
    for (const file of input.new_tables) {
      const real = typeof file === "string" ? realOrNull(path.resolve(input.folder, file)) : null;
      if (!real || dotted(real) || !isSql(real)) continue;
      const f = info(real);
      if (f) read.set(file, f);
    }
    answer(NONE);
    if (typeof input.project === "string") {
      enter(input.project);
      const ends = Date.now() + 1000 * (Number(input.seconds) || 0);
      const pushed = [...read.values()];
      const tables = partitionedTables(pushed, ends);
      answer(tables);
      const validated = validatedOn(pushed, tables.keyed, ends);
      if (validated.size) answer(tables, validated);
    }
  } catch {
    // a limit or a parser failure: the line written stands, and with none every finding stays
  }
  process.exit(0);
}
if (input && Array.isArray(input.jobs)) {
  // A push's SQL checks, one process for all (the parser starts once): stdin {"jobs": [{check_id, rule, folder,
  // files}...]}, each a check in its folder (an absolute path); stdout one JSON line {code, out, err, checked} a check, in
  // order, written as each ends, so a crash of the process keeps the answers before it. Exit 0.
  for (const job of input.jobs) {
    let answer;
    try {
      enter(job.folder);
      answer = check(job, job.files);
    } catch {
      answer = { code: 2, out: "", err: "error: engine" };
    }
    fs.writeSync(1, JSON.stringify(answer) + "\n");
  }
  process.exit(0);
}
const dash = process.argv.indexOf("--");
const answer = check(input, dash === -1 ? [] : process.argv.slice(dash + 1));
if (answer.err) process.stderr.write(answer.err + "\n");
finish(answer.out, answer.code);
