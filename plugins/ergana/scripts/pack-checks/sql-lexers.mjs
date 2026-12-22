// The SQL strings of Go, Java, Kotlin, Ruby, PHP and C# files, for sql-strings.mjs: a small lexer per language turns a
// file into tokens (names, strings, operators; comments and blanks dropped), then the same rules as JS and Python pick
// the strings: the string argument of a known database call (the first positional one, or one named value, query or
// sql), and a string assigned to a name that starts with a capital SQL keyword. A string is a list of parts as
// sql-strings.mjs's header says: { text, line } and { hole: true } for an interpolation, or for a piece of a
// concatenation that is not a string. Escapes are read as SQL sees them (an escaped line break, tab or return is a
// space), raw strings keep their backslashes, and a line continuation starts the next part on its own line.
// Read: Go's "" and `` strings; Java's "" and text blocks; Kotlin's "" and """ with $x and ${x}; Ruby's '', "" with
// #{x}, %q %Q %() and heredocs (<<~X, <<-X, <<X, quoted or not); PHP's '', "" with $x and {$x}, heredocs and nowdocs,
// inside <?php only; C#'s "", @"", $"", raw """ strings and their $ forms. A string, heredoc, interpolation or comment
// that runs unclosed to the file's end makes the file unreadable (lexedLiterals answers null), never a silent pass; a
// Ruby regular expression is told from a division by what comes before it.

export const KEYWORDS = "select|insert|update|delete|with|create|alter|drop|truncate|merge|grant|revoke|explain|copy|call|" +
  "values|begin|vacuum|reindex|comment|lock|set";
const CAPITAL_SQL = new RegExp("^\\s*(?:" + KEYWORDS.toUpperCase() + ")\\b");

export const hole = { hole: true };
export const startsSql = (parts) => {
  const first = parts.find((p) => !p.hole && p.text.trim() !== "");
  return Boolean(first) && CAPITAL_SQL.test(first.text);
};

export const lineStarts = (text) => {
  const starts = [0];
  for (let i = 0; i < text.length; i++) if (text[i] === "\n") starts.push(i + 1);
  return starts;
};

export const lineAt = (starts, offset) => {
  let low = 0;
  let high = starts.length - 1;
  while (low < high) {
    const mid = (low + high + 1) >> 1;
    if (starts[mid] <= offset) low = mid;
    else high = mid - 1;
  }
  return low + 1;
};

// The extensions read here, by language.
export const LEXED = new Map([[".go", "go"], [".java", "java"], [".kt", "kotlin"], [".kts", "kotlin"], [".rb", "ruby"],
  [".php", "php"], [".cs", "csharp"]]);

const JVM_CALLS = /^(query|queryFor\w+|update|batchUpdate|execute|executeQuery|executeUpdate|executeLargeUpdate|addBatch|prepareStatement|prepareCall|nativeQuery|createNativeQuery|createQuery|createSQLQuery|sql|exec|fetch|fetchOne|fetchSingle|resultQuery|Query|NativeQuery|NamedQuery|NamedNativeQuery|SqlQuery|SqlUpdate|SqlBatch|SqlCall|Select|Insert|Update|Delete)$/;
const CALLS = {
  go: /^(Query|QueryRow|QueryContext|QueryRowContext|Queryx|QueryRowx|QueryxContext|QueryRowxContext|Exec|ExecContext|MustExec|MustExecContext|Prepare|PrepareContext|Preparex|PreparexContext|Select|SelectContext|Get|GetContext|NamedExec|NamedExecContext|NamedQuery|NamedQueryContext|Raw|Queue|In|Rebind)$/,
  java: JVM_CALLS,
  kotlin: JVM_CALLS,
  ruby: /^(execute|exec_query|exec_update|exec_insert|exec_delete|exec_params|exec_prepared|async_exec|exec|select_all|select_one|select_value|select_values|select_rows|find_by_sql|count_by_sql|query|run|fetch)$/,
  php: /^(query|exec|prepare|select|selectOne|insert|update|delete|statement|unprepared|raw|cursor|get_results|get_row|get_var|get_col|mysqli_query|mysqli_prepare|mysqli_real_query|pg_query|pg_query_params|pg_prepare|pg_send_query|executeQuery|executeStatement|executeUpdate|fetch\w*)$/,
  csharp: /^(ExecuteSql\w*|FromSql\w*|SqlQuery\w*|Query\w*|Execute\w*|SqlCommand|NpgsqlCommand|SqliteCommand|MySqlCommand|OracleCommand|NpgsqlBatchCommand|SqlDataAdapter|CommandDefinition)$/,
};
const NAMED = /^(value|query|sql)$/;
// Languages where a line break ends a statement, unless the line ends or the next starts with an operator that goes on.
const LINE_ENDS = new Set(["go", "kotlin", "ruby"]);
const GOES_ON = new Set(["+", ".", "->", "&.", "?.", "(", "[", "{", ",", "=", ":=", "||", "&&", "?", ":", "\\"]);
const RUBY_STOPS = new Set(["if", "unless", "while", "until", "rescue", "do", "and", "or", "then"]);
const RUBY_WORDS = new Set(["if", "unless", "while", "until", "when", "and", "or", "not", "return", "then", "else",
  "elsif", "case", "in", "puts", "print", "p"]);
const OPS = ["<=>", "===", "!==", "**=", "??=", "...", "==", "!=", "<=", ">=", "=>", "->", "::", ":=", "+=", "-=", "*=",
  "/=", ".=", "%=", "??", "?.", "&.", "&&", "||", "++", "--", "<<", ">>", ".."];
const IDENT = /[A-Za-z_\u0080-\uffff][\w\u0080-\uffff]*[?!]?/y;
const IDENT_PLAIN = /[A-Za-z_\u0080-\uffff][\w\u0080-\uffff]*/y;
const NUMBER = /\d[\w.]*/y;
const ESCAPE = /x[0-9a-fA-F]{1,2}|u\{[0-9a-fA-F]+\}|u[0-9a-fA-F]{4}|U[0-9a-fA-F]{8}|[0-7]{1,3}|[^]/y;
const ESCAPED = { n: " ", t: " ", r: " ", f: " ", v: " ", s: " ", b: "\b", a: "\x07", e: "\x1b" };

function escapeOf(e) {
  if (e.length === 1 && !/[0-7]/.test(e)) return e in ESCAPED ? ESCAPED[e] : e;
  const cp = /^[0-7]/.test(e) ? parseInt(e, 8) : parseInt(e.replace(/^[xuU]\{?|\}$/g, ""), 16);
  const c = cp >= 0 && cp <= 0x10ffff ? String.fromCodePoint(cp) : "?";
  return /[\n\r\u2028\u2029]/.test(c) ? " " : c;
}

// The index after the brace that closes the one at `at`, skipping the strings and the comments inside (`#` ones in
// Ruby, `//` ones elsewhere).
function closeBrace(src, at, ruby = false) {
  let depth = 0;
  for (let i = at; i < src.length; i++) {
    const c = src[i];
    if (ruby ? c === "#" && src[i + 1] !== "{" : c === "/" && src[i + 1] === "/") {
      while (i + 1 < src.length && src[i + 1] !== "\n") i++;
    } else if (c === "{") depth++;
    else if (c === "}" && --depth === 0) return i + 1;
    else if (c === '"' || c === "'") {
      for (i++; i < src.length && src[i] !== c; i++) if (src[i] === "\\") i++;
    }
  }
  return src.length;
}

// Interpolations: each answers, at a string's index, null, { end } for a hole, or { end, text } for text.
const kotlinHole = (src, i) => src[i] !== "$" ? null : src[i + 1] === "{" ? { end: closeBrace(src, i + 1) }
  : /[A-Za-z_]/.test(src[i + 1] || "") ? { end: i + 1 + /^[A-Za-z_]\w*/.exec(src.slice(i + 1, i + 200))[0].length } : null;
const rubyHole = (src, i) => src[i] === "#" && src[i + 1] === "{" ? { end: closeBrace(src, i + 1, true) } : null;
function phpHole(src, i) {
  if (src[i] === "{" && src[i + 1] === "$") return { end: closeBrace(src, i) };
  if (src[i] !== "$") return null;
  if (src[i + 1] === "{") return { end: closeBrace(src, i + 1) };
  const name = /^\$[A-Za-z_]\w*(?:\[[^\]\n]*\]|->[A-Za-z_]\w*)?/.exec(src.slice(i, i + 200));
  return name ? { end: i + name[0].length } : null;
}
const csharpHole = (braces) => (src, i) => {
  if (src[i] === "{") {
    if (src.startsWith("{".repeat(braces), i) && src[i + braces] !== "{") return { end: closeBrace(src, i) };
    if (braces === 1 && src[i + 1] === "{") return { end: i + 2, text: "{" };
  }
  return braces === 1 && src[i] === "}" && src[i + 1] === "}" ? { end: i + 2, text: "}" } : null;
};

// A string's parts from `from` to its closing `close` (or `until`), and the index after it. `esc`: "c" for C-like
// escapes (with line continuations), "q" for only \\ and \<quote>, null for none; `doubled`: a doubled close is one
// (C#'s verbatim ""); `oneLine`: a line break ends it.
function quoted(src, from, starts, o) {
  const parts = [];
  const until = o.until ?? src.length;
  let buf = "";
  let bufAt = from;
  let i = from;
  const flush = () => {
    if (buf) parts.push({ text: buf, line: lineAt(starts, bufAt) });
    buf = "";
  };
  const add = (text, at) => {
    if (!buf) bufAt = at;
    buf += text;
  };
  const done = () => {
    flush();
    if (!parts.length) parts.push({ text: "", line: lineAt(starts, from) });
    return parts;
  };
  while (i < until) {
    const c = src[i];
    if (c === "\\" && o.esc) {
      const n = src[i + 1];
      if (n === undefined) break;
      if (o.esc === "q") {
        add(n === "\\" || n === o.close ? n : c + n, i);
        i += 2;
        continue;
      }
      if (n === "\n" || n === "\r") {
        flush();
        i += n === "\r" && src[i + 2] === "\n" ? 3 : 2;
        continue;
      }
      ESCAPE.lastIndex = i + 1;
      const m = ESCAPE.exec(src);
      add(escapeOf(m[0]), i);
      i = ESCAPE.lastIndex;
      continue;
    }
    if (o.close && src.startsWith(o.close, i)) {
      if (o.doubled && src.startsWith(o.close, i + o.close.length)) {
        add(o.close, i);
        i += 2 * o.close.length;
        continue;
      }
      return { parts: done(), end: i + o.close.length };
    }
    if (o.oneLine && c === "\n") break;
    const h = o.hole && o.hole(src, i);
    if (h) {
      if (h.text !== undefined) add(h.text, i);
      else flush(), parts.push(hole);
      if (h.end >= src.length) unclosed = true;
      i = Math.min(h.end, until);
      continue;
    }
    if (c === "\r") add(src[i + 1] === "\n" ? "" : " ", i);
    else add(c, i);
    i++;
  }
  if (o.close && !o.oneLine && i >= src.length) unclosed = true;
  return { parts: done(), end: i };
}

// The index of a Ruby %-literal's or regular expression's closing delimiter, nesting paired ones. A regular expression
// ends at its line's end (a division misread stops there), unless `lines` (it opened at a line's end: a /x one).
function delimited(src, i, open, lines = false) {
  const close = { "(": ")", "[": "]", "{": "}", "<": ">" }[open] || open;
  let depth = 0;
  for (; i < src.length; i++) {
    const c = src[i];
    if (c === "\\") i++;
    else if (c === close && depth === 0) return i;
    else if (c === close) depth--;
    else if (c === open && open !== close) depth++;
    else if (c === "\n" && open === "/" && !lines) return i;
  }
  unclosed = true;
  return src.length;
}

const phpOpen = (src, at) => {
  const open = src.indexOf("<?", at);
  return open === -1 ? src.length : open + (src.startsWith("<?php", open) ? 5 : src.startsWith("<?=", open) ? 3 : 2);
};

// The tokens of a file: { t: "id" | "str" | "op" | "other", v, parts?, nl } (`nl`: a line break before it).
export function tokens(src, lang, tick = () => {}) {
  const starts = lineStarts(src);
  const out = [];
  let i = lang === "php" ? phpOpen(src, 0) : 0;
  let nl = false;
  let heredocEnd = -1; // Ruby: where the line's heredoc bodies end, so the next line starts there
  const push = (tok) => {
    tick();
    tok.nl = nl;
    nl = false;
    out.push(tok);
  };
  const str = (r) => {
    push({ t: "str", parts: r.parts });
    i = r.end;
  };
  const other = (end) => {
    push({ t: "other" });
    i = end;
  };
  // Ruby: a value may start here (a regular expression, a %-literal or a plain heredoc), not an operand's end.
  const valueNext = () => {
    const p = out[out.length - 1];
    if (!p || nl) return true;
    if (p.t === "op") return !")]}".includes(p.v);
    if (p.t === "id") return RUBY_WORDS.has(p.v) || (src[i - 1] === " " && src[i + 1] !== " " && src[i + 1] !== "=");
    return false;
  };
  while (i < src.length) {
    const c = src[i];
    const d = src[i + 1];
    if (c === "\n") {
      nl = true;
      i = heredocEnd > i ? heredocEnd : i + 1;
      heredocEnd = -1;
      continue;
    }
    if (c === " " || c === "\t" || c === "\r" || c === "\f" || c === "\v") {
      i++;
      continue;
    }
    // comments
    if ((c === "/" && d === "/" && lang !== "ruby") || (c === "#" && (lang === "ruby" || (lang === "php" && d !== "[")))) {
      while (i < src.length && src[i] !== "\n" && !(lang === "php" && src.startsWith("?>", i))) i++;
      continue;
    }
    if (c === "/" && d === "*" && lang !== "ruby") {
      let depth = 0;
      while (i < src.length) {
        if (src.startsWith("/*", i)) {
          depth++;
          i += 2;
        } else if (src.startsWith("*/", i)) {
          i += 2;
          if (lang !== "kotlin" || --depth === 0) {
            depth = -1;
            break;
          }
        } else {
          if (src[i] === "\n") nl = true;
          i++;
        }
      }
      if (depth !== -1) unclosed = true;
      continue;
    }
    if (lang === "ruby" && (i === 0 || src[i - 1] === "\n")) {
      if (src.startsWith("=begin", i)) {
        const end = src.indexOf("\n=end", i);
        if (end === -1) unclosed = true;
        i = end === -1 ? src.length : end + 5;
        continue;
      }
      if (src.startsWith("__END__", i)) break;
    }
    if (lang === "php" && c === "?" && d === ">") {
      i = phpOpen(src, i + 2);
      push({ t: "op", v: ";" });
      continue;
    }
    // strings
    if (lang === "go") {
      if (c === '"') { str(quoted(src, i + 1, starts, { close: '"', esc: "c", oneLine: true })); continue; }
      if (c === "`") { str(quoted(src, i + 1, starts, { close: "`", esc: null })); continue; }
      if (c === "'") { other(quoted(src, i + 1, starts, { close: "'", esc: "c", oneLine: true }).end); continue; }
    } else if (lang === "java" || lang === "kotlin") {
      const k = lang === "kotlin";
      if (src.startsWith('"""', i)) {
        let from = i + 3;
        if (!k) {
          const eol = src.indexOf("\n", from);
          from = eol === -1 ? src.length : eol + 1;
        }
        str(quoted(src, from, starts, { close: '"""', esc: k ? null : "c", hole: k ? kotlinHole : null }));
        continue;
      }
      if (c === '"') { str(quoted(src, i + 1, starts, { close: '"', esc: "c", oneLine: true, hole: k ? kotlinHole : null })); continue; }
      if (c === "'") { other(quoted(src, i + 1, starts, { close: "'", esc: "c", oneLine: true }).end); continue; }
    } else if (lang === "csharp") {
      const m = (c === '"' || c === "$" || c === "@") && /^(\$*)(@?)(\$*)("+)/.exec(src.slice(i, i + 64));
      if (m && !(m[1] && m[3])) {
        const dollars = m[1].length + m[3].length;
        const at = i + m[0].length - m[4].length;
        const q = m[4].length;
        const holes = dollars ? csharpHole(dollars) : null;
        if (q >= 3 && !m[2]) {
          let from = at + q;
          const eol = /^[ \t]*\r?\n/.exec(src.slice(from, from + 200));
          if (eol) from += eol[0].length;
          str(quoted(src, from, starts, { close: '"'.repeat(q), esc: null, hole: holes }));
        } else if (q === 2 && !m[2]) {
          str({ parts: [{ text: "", line: lineAt(starts, i) }], end: at + 2 });
        } else if (m[2]) {
          str(quoted(src, at + 1, starts, { close: '"', esc: null, doubled: true, hole: holes }));
        } else {
          str(quoted(src, at + 1, starts, { close: '"', esc: "c", oneLine: true, hole: holes }));
        }
        continue;
      }
      if (c === "'") { other(quoted(src, i + 1, starts, { close: "'", esc: "c", oneLine: true }).end); continue; }
    } else if (lang === "php") {
      if (c === "'") { str(quoted(src, i + 1, starts, { close: "'", esc: "q" })); continue; }
      if (c === '"') { str(quoted(src, i + 1, starts, { close: '"', esc: "c", hole: phpHole })); continue; }
      if (c === "`") { other(quoted(src, i + 1, starts, { close: "`", esc: "c" }).end); continue; }
      const m = c === "<" && /^<<<[ \t]*(["']?)([A-Za-z_]\w*)\1\r?\n/.exec(src.slice(i, i + 200));
      if (m) {
        const from = i + m[0].length;
        const close = new RegExp("^[ \\t]*" + m[2] + "(?!\\w)", "m");
        const found = close.exec(src.slice(from));
        // the line break before the closing name is not the string's
        if (!found) unclosed = true;
        const until = found ? Math.max(from, from + found.index - 1) : src.length;
        const nowdoc = m[1] === "'";
        push({ t: "str", parts: quoted(src, from, starts, { until, esc: nowdoc ? null : "c", hole: nowdoc ? null : phpHole }).parts });
        i = found ? from + found.index + found[0].length : src.length;
        continue;
      }
    } else if (lang === "ruby") {
      // ?" ?' (a character) and $" $' (globals) hold no string
      // (after a name, ?' and ?" open a ternary's string: cond ?'a' : 'b')
      const afterName = out[out.length - 1]?.t === "id" && !RUBY_WORDS.has(out[out.length - 1].v) && !nl;
      if (c === "?" && valueNext() && d && !/\s/.test(d) && !(afterName && (d === "'" || d === '"'))) {
        other(i + (d === "\\" ? 3 : 2));
        continue;
      }
      if (c === "$" && (d === '"' || d === "'")) { other(i + 2); continue; }
      if (c === "'") { str(quoted(src, i + 1, starts, { close: "'", esc: "q" })); continue; }
      if (c === '"') { str(quoted(src, i + 1, starts, { close: '"', esc: "c", hole: rubyHole })); continue; }
      if (c === "`") { other(quoted(src, i + 1, starts, { close: "`", esc: "c" }).end); continue; }
      const h = c === "<" && d === "<" && /^<<([~-]?)(["'`]?)([A-Za-z_]\w*)\2/.exec(src.slice(i, i + 200));
      // after a name, <<"text" appends unless a later line closes a heredoc named text
      const prev = out[out.length - 1];
      const append = h && prev?.t === "id" && !RUBY_WORDS.has(prev.v) && !nl && !h[1]
        && !new RegExp("\\n" + h[3] + "[ \\t]*\\r?(\\n|$)").test(src.slice(i));
      if (h && !append && (h[1] || h[2] || valueNext())) {
        const eol = src.indexOf("\n", i);
        const from = heredocEnd > i ? heredocEnd : eol === -1 ? src.length : eol + 1;
        const close = new RegExp("^" + (h[1] ? "[ \\t]*" : "") + h[3] + "[ \\t]*\\r?$", "m");
        const found = close.exec(src.slice(from));
        if (!found) unclosed = true;
        const until = found ? from + found.index : src.length;
        const plain = h[2] === "'";
        push({ t: h[2] === "`" ? "other" : "str",
          parts: quoted(src, from, starts, { until, esc: plain ? null : "c", hole: plain ? null : rubyHole }).parts });
        const end = found ? src.indexOf("\n", until) : -1;
        heredocEnd = end === -1 ? src.length : end + 1;
        i += h[0].length;
        continue;
      }
      const p = c === "%" && /^%([qQwWiIrsx]?)([^\w\s])/.exec(src.slice(i, i + 3));
      if (p && valueNext()) {
        const from = i + p[0].length;
        const end = delimited(src, from, p[2]);
        if (p[1] === "" || p[1] === "q" || p[1] === "Q") {
          push({ t: "str", parts: quoted(src, from, starts, { until: end, esc: p[1] === "q" ? "q" : "c",
            hole: p[1] === "q" ? null : rubyHole }).parts });
        } else push({ t: "other" });
        i = end + 1;
        continue;
      }
      if (c === "/" && valueNext()) {
        // a / at a line's end opens a multi-line regex only after an operator or a keyword: after a name it divides
        const last = out[out.length - 1];
        const lines = (d === "\n" || d === "\r") && !(last?.t === "id" && !RUBY_WORDS.has(last.v));
        other(delimited(src, i + 1, "/", lines) + 1);
        continue;
      }
    }
    // names, numbers, operators
    // `@` is a sigil in Ruby only: a Java or Kotlin annotation and PHP's error suppression leave the name after it alone
  const sigil = (c === "$" && (lang === "php" || lang === "ruby")) || (c === "@" && lang === "ruby")
      ? c + (lang === "ruby" && d === "@" ? "@" : "") : "";
    if (/[A-Za-z_\u0080-\uffff]/.test(src[i + sigil.length] || "")) {
      const ident = lang === "ruby" ? IDENT : IDENT_PLAIN;
      ident.lastIndex = i + sigil.length;
      const m = ident.exec(src);
      push({ t: "id", v: sigil + m[0] });
      i = ident.lastIndex;
      continue;
    }
    if (c >= "0" && c <= "9") {
      NUMBER.lastIndex = i;
      NUMBER.exec(src);
      other(NUMBER.lastIndex);
      continue;
    }
    const op = OPS.find((o) => src.startsWith(o, i)) || c;
    push({ t: "op", v: op });
    i += op.length;
  }
  return out;
}

const OPEN = new Set(["(", "[", "{"]);
const CLOSE = new Set([")", "]", "}"]);
const DOTS = new Set([".", "&.", "?."]);

// The end of an expression starting at `from`: a ; or (`commas`) a , or a closing bracket at its depth, or the end of
// its line in a language where a line ends a statement.
function exprEnd(toks, from, lang, commas = true) {
  let depth = 0;
  for (let k = from; k < toks.length; k++) {
    spend(); // a scan per call or assignment: counted, so unclosed ones cannot run quadratic past the run's limit
    const t = toks[k];
    if (depth === 0 && k > from && t.nl && LINE_ENDS.has(lang)) {
      const before = toks[k - 1];
      if (!(before.t === "op" && GOES_ON.has(before.v)) && !(t.t === "op" && DOTS.has(t.v))) return k;
    }
    if (t.t === "op" && OPEN.has(t.v)) depth++;
    else if (t.t === "op" && CLOSE.has(t.v)) {
      if (depth === 0) return k;
      depth--;
    } else if (depth === 0) {
      if (t.t === "op" && (t.v === ";" || (commas && t.v === ","))) return k;
      if (lang === "ruby" && t.t === "id" && RUBY_STOPS.has(t.v)) return k;
    }
  }
  return toks.length;
}

// Whether [from, to) is only method calls on the string before it ("".trimIndent(), <<~SQL.squish), never in PHP or Go.
function methodsOnly(toks, from, to, lang) {
  if (from === to) return true;
  if (lang === "php" || lang === "go") return false;
  for (let k = from; k < to;) {
    if (!(toks[k].t === "op" && DOTS.has(toks[k].v)) || toks[k + 1]?.t !== "id") return false;
    k += 2;
    if (k < to && toks[k].v === "(") k = exprEnd(toks, k + 1, lang, false) + 1;
    if (k > to) return false;
  }
  return true;
}

// The parts of the tokens [from, to) as a string expression, and the indexes of the string tokens it holds; null when
// no piece of it is a string. A piece that is not a string, or a string followed by more than calls of its methods, is
// a hole.
function stringExpr(toks, from, to, lang) {
  while (to - from >= 2 && toks[from].v === "(" && exprEnd(toks, from + 1, lang, false) === to - 1) {
    from++;
    to--;
  }
  if (from >= to) return null;
  const plus = lang === "php" ? "." : "+";
  const pieces = [];
  let depth = 0;
  let start = from;
  for (let k = from; k < to; k++) {
    const t = toks[k];
    if (t.t === "op" && OPEN.has(t.v)) depth++;
    else if (t.t === "op" && CLOSE.has(t.v)) depth--;
    else if (depth === 0 && t.t === "op" && t.v === plus) {
      pieces.push([start, k]);
      start = k + 1;
    } else if (depth === 0 && lang === "ruby" && t.t === "str" && k > start && toks[k - 1].t === "str") {
      pieces.push([start, k]); // "a" "b": Ruby joins adjacent strings
      start = k;
    }
  }
  pieces.push([start, to]);
  const parts = [];
  const strings = [];
  for (const [a, b] of pieces) {
    if (a >= b) return null;
    const inner = toks[a].v === "(" && exprEnd(toks, a + 1, lang, false) === b - 1 ? stringExpr(toks, a, b, lang) : null;
    if (inner) {
      parts.push(...inner.parts);
      strings.push(...inner.strings);
    } else if (toks[a].t === "str" && methodsOnly(toks, a + 1, b, lang)) {
      parts.push(...toks[a].parts);
      strings.push(a);
    } else parts.push(hole);
  }
  return strings.length ? { parts, strings } : null;
}

// The arguments of a call: [from, to, name] each, from after `open` to its closing bracket (or, `bare`, from `open` to
// the end of the line: a Ruby call without parentheses).
function argsOf(toks, open, lang, bare) {
  const args = [];
  let k = bare ? open : open + 1;
  for (;;) {
    const end = exprEnd(toks, k, lang);
    if (end > k) {
      const named = toks[k].t === "id" && toks[k + 1]?.t === "op" && (toks[k + 1].v === "=" || toks[k + 1].v === ":") && end > k + 2;
      args.push(named ? [k + 2, end, toks[k].v] : [k, end, null]);
    }
    if (toks[end]?.v !== ",") return args;
    k = end + 1;
  }
}

// The index after a generic argument list `<...>` starting at `at`, or -1.
function afterGenerics(toks, at) {
  let depth = 0;
  for (let k = at; k < toks.length && k < at + 40; k++) {
    const t = toks[k];
    if (t.t === "op" && t.v === "<") depth++;
    else if (t.t === "op" && t.v === ">") depth--;
    else if (t.t === "op" && t.v === ">>") depth -= 2;
    else if (!(t.t === "id" || (t.t === "op" && [".", ",", "?", "[", "]", "*", "::"].includes(t.v)))) return -1;
    if (depth <= 0) return depth === 0 ? k + 1 : -1;
  }
  return -1;
}

// The SQL string literals (lists of parts) of a file of language `lang`, in source order, or null when a string,
// heredoc or comment runs unclosed to the file's end (the lexer misread it, so the rest of the file was not read);
// `tick` counts the tokens.
let spend = () => {};
let unclosed = false;

export function lexedLiterals(src, lang, tick = () => {}) {
  spend = tick;
  unclosed = false;
  const toks = tokens(src, lang, tick);
  if (unclosed) return null;
  const calls = CALLS[lang];
  const used = new Set();
  const found = [];
  const take = (r) => {
    if (!r || r.strings.some((s) => used.has(s))) return;
    for (const s of r.strings) used.add(s);
    found.push(r.parts);
  };
  for (let k = 0; k < toks.length; k++) {
    const t = toks[k];
    if (t.t === "id" && calls.test(t.v)) {
      const open = toks[k + 1]?.v === "<" && lang !== "php" && lang !== "ruby" ? afterGenerics(toks, k + 1) : k + 1;
      const paren = open > 0 && toks[open]?.t === "op" && toks[open].v === "(";
      const bare = !paren && lang === "ruby" && toks[open]?.t === "str" && !toks[open].nl;
      if (!paren && !bare) continue;
      for (const [a, b, name] of argsOf(toks, open, lang, bare)) {
        if (name !== null && !NAMED.test(name)) continue;
        const r = stringExpr(toks, a, b, lang);
        if (r) {
          take(r);
          break;
        }
      }
    } else if (t.t === "op" && (t.v === "=" || t.v === ":=") && toks[k - 1]?.t === "id") {
      const r = stringExpr(toks, k + 1, exprEnd(toks, k + 1, lang), lang);
      if (r && startsSql(r.parts)) take(r);
    }
  }
  return found;
}
