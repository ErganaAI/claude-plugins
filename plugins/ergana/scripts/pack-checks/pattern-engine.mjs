// The pattern engine of the rule packs (DR-0399.D1, DR-0456.D1): it runs a check the server serves as data, a rule
// of a closed grammar, on the JavaScript and TypeScript files a push changes, from engine 6 (language "css") on its
// stylesheets (stylesheets.mjs: the at-rules of .css, .scss and .less files and .vue style blocks, DR-0466.D1), from
// engine 8 (language "vue") on its .vue single-file components and .html in-DOM templates (vue.mjs reads them
// as JSX-shaped templates, Babel-parsed scripts and expressions, and style-block element selectors, DR-0459.D1), and
// from engine 10 (language "python") on its .py and .pyi files (python.mjs reads them with the embedded
// @lezer/python parser, DR-0459.D1).
//
//   node pattern-engine.mjs -- <file>...      run by pack-checks.py in the checked folder, files relative to it
//
// stdin: {"check_id": <the check's id>, "rule": <the rule, already validated by pack-checks.py's valid()>}. The rule
// is never an argument. It names no module, no path and no regular expression: the engine loads the parsers it
// embeds (vendor/babel-parser.cjs, vendor/vue-compiler-dom.mjs through vue.mjs, and for Python python.mjs with
// vendor/node_modules/@lezer), and every string it compares
// is a name of the code (an identifier, a callee, a JSX or template tag or attribute name, a CSS element selector,
// a Python decorator or attribute name, an import source, a directive, a file name), never a literal's value, a
// template or a comment, except, from
// engine 2, a JSX element's class tokens compared by exact equality with the
// rule's closed lists (class-tokens.mjs) and, from engine 5, only the fixed facts class-tokens.mjs computes of a
// utility's bracketed value (a yes or a no each, DR-0464.D1), and, from engine 3, a value the rule lists (pattern-values.mjs: a literal of
// the code compared by exact equality, at most 20 in the whole rule), never a template's text, an expression or a
// concatenation. A finding carries the check's id, the file and the line, never what matched: a rule cannot read a
// value back out of the code. An engine 3 finding does confirm that the file holds one of the rule's listed values at
// that line. It reads only files with a code (or, for a vue rule, .vue/.html; for a css rule, a stylesheet; for a
// python rule, .py/.pyi) extension
// inside the folder (real
// path), no dotfile or dot folder, at most 5 MB each and MAX_READ_FILES / MAX_READ_BYTES in all, and visits at most
// MAX_NODES syntax nodes; past a limit the run is an error, never a pass or a refusal. It reports only on the files
// it is given (the push's); other files are read only to decide about those.
//
// The grammar (pack-checks.py's valid() refuses anything else; engine 6's, language "css", is in stylesheets.mjs's header):
//   rule    {engine: 1-5, 7 or 11, language: "js", files: {extensions: [...], name?: S}, where?: [P...], report: R}
//           | {engine: 8, language: "vue", files: {extensions: [".vue"|".html"...], name?: S}, where?: [P...], report: R}
//           | {engine: 10, language: "python", files: {extensions: [".py"|".pyi"...], name?: S}, where?: [P...], report: R}
//   R       {node: Q, outermost?: bool, once?: bool, pairs?: (with a jsx node, or any of jsx) {dirs: ["parent_children"|"parent"|"children"...],
//            name: S, segment: S, unless_ancestor: {name: S}}}
//   P       {name: S} | {segment: S} | {has: Q} | {lacks: Q} | {not: P} | {all: [P]} | {any: [P]}
//           | {modules: {follow: "rendered"|"imported", depth: 1-4, lacks: Q, trusted?: S, stop?: P}}
//           | {importers: {depth: 0-4, reaches: P, through?: P}}
//   Q       {call: {callee: S, args?: [G]}} | {jsx: {tag?: S, tag_last?: S, tag_import?: {from: S, name: S}, attrs?: [A],
//            spread?: bool, classes?: [C], parent?: R, earlier?: R, later?: R, ancestor?: R5, children?: "none"|"text" (engine 7),
//            attr_value?: bool (engine 7), descendant?: {node: Q, present?: bool} (engine 11, Q of jsx only)}}
//            | {fragment: {}} |
//            {attr: {name?: S, tag?: S, value?: K, is?: V, classes?: [C] (engine 5)}} | {child: {value: K}}
//           | {identifier: {name: S, free?: bool}} | {import: {from: S, bindings?: bool}} | {export_from: {}}
//           | {directive: S} | {heritage: {}} | {property: {name: [names], is?: V}} | {any: [Q]}
//           | {selector: {element: S, scoped?: bool}}                                  (vue only, engine 8)
//           jsx's self_closing?: bool (vue only, engine 8): the tag written <x/> (true) or not (false)
//   A       {name: S, present?: bool, value?: K, value_not?: K, is?: V, client_prop?: "unread"|"few_fields" (engine 4,
//           clientProp()), calls_only?: S (engine 11, callsOnly())}
//   V, G    the value matchers (a literal, a kind, an object's properties, not, any) and the conditions on a call's
//           arguments (an index, present, is): grammar, equality, three-valued matching (a spread hides what it may
//           hold, so it never reports) and limits in pattern-values.mjs's header.
//   Python  Q is {call: {callee: S, keywords?: [{name: S, present?: bool, value?: "none"|"true"|"false"|"string"}]}}
//           | {import: {from: S}} | {identifier: {name: S}} | {decorator: {name: S}} | {attr: {name: S}} | {any: [Q]},
//           decorator and attr engine 10 only; P has no modules or importers, R no pairs (python.mjs says what each
//           block reads)
//   K       "none" | "true" | "false" | "string" | "function" | "local_function_or_import"
//   S       {equals|prefix|suffix|contains|word|word_prefix: string, ignore_case?: bool} | {in: [string]}
//           | {capitalized: true} | {any: [S]} | {all: [S]} | {not: S}
//   C, R    engine 2 only: a JSX element's class tokens and its parent's and siblings' (class-tokens.mjs's header,
//           DR-0462.D1), each token compared only by exact equality with the rule's closed lists, never with S.
//           From engine 5 (DR-0464.D1) a token condition may also name a utility's root (exact equality) and fixed
//           facts of its bracketed value or of an arbitrary variant's, and R5 (ancestor) looks up any number of
//           levels for the nearest ancestor its classes or its stop hold for (class-tokens.mjs's header).
// `word` is the string followed by the end or a character that is not a lowercase letter (Nav in NavLink, not in
// Navy); `word_prefix` the same at the start (useState, use; not user). Exit 1 with findings (ESLint's JSON shape),
// 0 with none, 2 on an error (a limit hit, a rule past a limit of pattern-values.mjs, a pushed file the parser cannot
// read and no finding). Engine 7 adds to a jsx node what the element holds between its tags (children: "none", only
// white space; "text", only text) and whether it is an attribute's value, a render prop (attr_value; childrenAre() and
// attrValues()): both read the tree's shape, never a text or a value. For vue (engine 8): a template element is a
// jsx node (tag as written), `:x` the attribute x, `v-bind="o"` a spread, any other directive the attribute
// v-<name>[:<arg>] (@click is v-on:click, a dynamic argument is []), `{{ e }}` an expression child; scripts are the
// program's statements; modules, importers, pairs, identifier free and the local_function_or_import kind are refused.
// Engine 11 is engine 7 plus, on a jsx node, an element written between its tags, at any depth (descendant, present
// false for none; descends()), and, on an attribute, an inline function that does nothing but call methods S names
// (calls_only; callsOnly()): both read the tree's shape and names, never a text or a value.
import fs from "node:fs";
import { isBuiltin } from "node:module";
import path from "node:path";
import * as values from "./pattern-values.mjs";
import * as classTokens from "./class-tokens.mjs";
import * as stylesheets from "./stylesheets.mjs";
import * as python from "./python.mjs";
import { capitalized, str } from "./lib/strings.mjs";
import { Limit, MAX_NODES, SKIP, checkedLine, dotted, fail, finish, folder, hasExtension, realOrNull, reader, within } from "./lib/files.mjs";

import { vueProgram } from "./vue.mjs";
import { babel, children, parse } from "./js.mjs";

// The literals and names the rule holds, counted across all its value matchers (at most 20 in the whole rule).
const tally = values.tally();

const MAX_FILE_BYTES = 5 * 1024 * 1024;
const MAX_READ_FILES = 20000;
const MAX_READ_BYTES = 200 * 1024 * 1024;
const CODE = /\.(tsx|ts|jsx|js|mjs|cjs)$/i;
const PY = /\.(py|pyi)$/i;
const VUE = /\.(vue|html)$/i;
const RESOLVE_EXTENSIONS = [".tsx", ".ts", ".jsx", ".js"];
const SCAN = /\.(tsx|ts|jsx|js|mjs)$/i;
// Import and re-export specifiers, read without parsing for the importers index (an import in a comment counts too).
const SPECIFIER = /(?:\bfrom\s*|\bimport\s*)["'](\.[^"']+|[^"'./][^"']*)["']/g;
// The imports SPECIFIER leaves out: the folder itself, and a call (`import('./a')`, `require('./a')`), read by parsing.
const ITSELF = /\b(?:from|import)\s*["']\.["']/;
const CALL = /\b(?:import|require)\s*\(/;

let visited = 0;

// The text of a code file of the folder, or null: outside the folder, a dot segment, another extension, too large.
const reads = reader({ fileBytes: MAX_FILE_BYTES, files: MAX_READ_FILES, bytes: MAX_READ_BYTES });
const readCode = (file, pattern = CODE) => reads.read(file, (real) => pattern.test(real));

let language = "js";
const parsed = new Map();
// The file's syntax tree and what the matchers need of it, or null when it cannot be read or parsed.
function info(file) {
  if (parsed.has(file)) return parsed.get(file);
  let found = null;
  // Only a vue rule reads .vue and .html files (a js rule's pairs or modules never do), only a python rule .py and .pyi.
  const vue = language === "vue" && VUE.test(file);
  const py = language === "python" && PY.test(file);
  const text = readCode(file, vue ? VUE : py ? PY : CODE);
  if (text !== null && py) {
    const tree = python.parse(text, tick, (reason) => {
      throw new Limit(reason);
    });
    found = { ast: { program: tree.root }, text, file, broken: tree.broken, imports: new Map() };
  } else if (text !== null) {
    try {
      const ast = vue ? { program: vueProgram(text, file, babel) } : parse(text, file);
      found = ast && facts(ast, text, file);
    } catch (error) {
      if (error instanceof Limit) throw error;
      found = null;
    }
  }
  parsed.set(file, found);
  return found;
}

// One step of the node budget: a node visited, a class token compared, a sibling looked at.
const tick = () => {
  if (++visited > MAX_NODES) throw new Limit("node budget");
};

// Visits each node with its parent and key; `visit` returning false skips the node's children.
function walk(node, visit, parent = null, key = null) {
  tick();
  if (visit(node, parent, key) === false) return;
  for (const [child, k] of children(node)) walk(child, visit, node, k);
}

const parenthesized = (node) => Boolean(node && node.extra && node.extra.parenthesized);
const isFunction = (node) => Boolean(node) && !parenthesized(node) &&
  (node.type === "ArrowFunctionExpression" || node.type === "FunctionExpression");

function bound(pattern, into) {
  if (!pattern) return;
  if (pattern.type === "Identifier") into.add(pattern.name);
  else if (pattern.type === "ObjectPattern") for (const p of pattern.properties) bound(p.type === "RestElement" ? p.argument : p.value, into);
  else if (pattern.type === "ArrayPattern") for (const e of pattern.elements) bound(e, into);
  else if (pattern.type === "AssignmentPattern") bound(pattern.left, into);
  else if (pattern.type === "RestElement") bound(pattern.argument, into);
  else if (pattern.type === "TSParameterProperty") bound(pattern.parameter, into);
}

const IMPORT_NAMES = new Set(["ImportSpecifier", "ImportDefaultSpecifier", "ImportNamespaceSpecifier"]);

// What the matchers read of a file: its imports (local name -> source, imported name, type only), the names it
// declares, its function names, the modules it renders in order (an imported name used as a JSX tag's root, or a
// capitalized imported name used anywhere).
function facts(ast, text, file) {
  const imports = new Map();
  for (const s of ast.program.body) {
    if (s.type !== "ImportDeclaration") continue;
    for (const spec of s.specifiers) {
      const imported = spec.type === "ImportDefaultSpecifier" ? "default" : spec.type === "ImportNamespaceSpecifier"
        ? "*" : spec.imported.type === "Identifier" ? spec.imported.name : spec.imported.value;
      imports.set(spec.local.name, { from: s.source.value, imported, typeOnly: s.importKind === "type", bindings: true });
    }
  }
  const declared = new Set(imports.keys());
  const functions = new Set();
  const rendered = [];
  const render = (spec) => {
    if (!rendered.includes(spec)) rendered.push(spec);
  };
  walk(ast.program, (node, parent) => {
    switch (node.type) {
      case "VariableDeclarator":
        bound(node.id, declared);
        if (node.id.type === "Identifier" && isFunction(node.init)) functions.add(node.id.name);
        break;
      case "FunctionDeclaration":
      case "TSDeclareFunction":
      case "ClassDeclaration":
        if (node.id) {
          declared.add(node.id.name);
          functions.add(node.id.name);
        }
        break;
      case "CatchClause":
        bound(node.param, declared);
        break;
      case "Identifier":
        if (capitalized(node.name) && imports.has(node.name) && !(parent && IMPORT_NAMES.has(parent.type))) {
          render(imports.get(node.name).from);
        }
        break;
      case "JSXIdentifier":
        if (capitalized(node.name) && imports.has(node.name)) render(imports.get(node.name).from);
        break;
      case "JSXOpeningElement": {
        const root = tagRoot(node.name);
        if (root && imports.has(root)) render(imports.get(root).from);
        break;
      }
      default:
    }
    for (const list of [node.params, node.parameters]) if (Array.isArray(list)) for (const p of list) bound(p, declared);
    return true;
  });
  return { ast, text, file, imports, declared, functions, rendered };
}

function tagText(name) {
  if (name.type === "JSXIdentifier") return name.name;
  if (name.type === "JSXMemberExpression") return tagText(name.object) + "." + name.property.name;
  if (name.type === "JSXNamespacedName") return name.namespace.name + ":" + name.name.name;
  return "";
}
const tagRoot = (name) => (name.type === "JSXIdentifier" ? name.name : name.type === "JSXMemberExpression"
  ? tagRoot(name.object) : null);
const attrName = (a) => (a.name.type === "JSXNamespacedName" ? a.name.namespace.name + ":" + a.name.name.name : a.name.name);

// ---- value kinds of a JSX attribute ----
function kind(value, f) {
  if (!value) return "none";
  if (value.type === "StringLiteral") return "string";
  if (value.type !== "JSXExpressionContainer") return "expression";
  const e = value.expression;
  if (e.type === "BooleanLiteral" && !parenthesized(e)) return e.value ? "true" : "false";
  if (isFunction(e)) return "function";
  if (e.type === "Identifier" && !parenthesized(e) && (f.functions.has(e.name) || f.imports.has(e.name))) {
    return "local_function_or_import";
  }
  return "expression";
}

// ---- engine 7: what a JSX element holds, and whether it is an attribute's value ----
// children "none": nothing but white space and empty `{}` between its tags (or none); "text": only text besides those.
// A child element, a fragment or an expression (which may hold anything) is neither.
function childrenAre(n, want) {
  for (const c of n.children) {
    tick();
    if (c.type === "JSXExpressionContainer" && c.expression.type === "JSXEmptyExpression") continue;
    if (c.type === "JSXText" && (want === "text" || !/\S/.test(c.value))) continue;
    return false;
  }
  return true;
}

// The JSX elements a file passes as an attribute's value (render={<a />}), through a ternary, && or ||, a type
// assertion, or an arrow function's expression body (render={(p) => <a {...p} />}): another component renders them,
// with children or props of its own.
function attrValues(program) {
  const out = new Set();
  const stack = [];
  walk(program, (n) => {
    if (n.type === "JSXAttribute" && n.value) stack.push(n.value);
    return true;
  });
  while (stack.length) {
    tick();
    const e = stack.pop();
    if (e.type === "JSXElement") out.add(e);
    else if (e.type === "JSXExpressionContainer" || e.type === "TSAsExpression" || e.type === "TSSatisfiesExpression" ||
      e.type === "TSNonNullExpression") stack.push(e.expression);
    else if (e.type === "ConditionalExpression") stack.push(e.consequent, e.alternate);
    else if (e.type === "LogicalExpression") stack.push(e.left, e.right);
    else if (e.type === "ArrowFunctionExpression" && e.body.type !== "BlockStatement") stack.push(e.body);
  }
  return out;
}

// Three-valued `all` and `any` (pattern-values.mjs's and3 and or3) over parts run one by one: a false part decides
// `all`, a true one `any`, without running the rest.
function every3(parts, run) {
  const seen = [];
  for (const part of parts) {
    const r = run(part);
    if (r === false) return false;
    seen.push(r);
  }
  return values.and3(seen);
}
function some3(parts, run) {
  const seen = [];
  for (const part of parts) {
    const r = run(part);
    if (r === true) return true;
    seen.push(r);
  }
  return values.or3(seen);
}

// ---- engine 11: an element written inside another, and a handler that only calls listed names ----
// Whether an element written between n's tags, at any depth (in an expression too: {on && <input />}, a .map's
// arrow), matches `match`. Only this file's code is read: what a component tag renders is not. Three-valued: one
// that matches decides true; else one the matcher cannot decide (an attribute a spread may override) leaves it
// unknown (null).
function descends(n, match, f) {
  let hit = false;
  for (const c of n.children) {
    walk(c, (x, p, k) => {
      if (hit === true) return false;
      if (x.type === "JSXElement") {
        const r = match(x, p, k, f);
        if (r === true || (r === null && hit === false)) hit = r;
      }
      return hit !== true;
    }, n, "children");
    if (hit === true) break;
  }
  return hit;
}

const isCall = (n) => n.type === "CallExpression" || n.type === "OptionalCallExpression";
const calleeName = (c) => (c.type === "Identifier" ? c.name
  : (c.type === "MemberExpression" || c.type === "OptionalMemberExpression") && !c.computed &&
    c.property.type === "Identifier" ? c.property.name : "");
// What a called object or an argument may be for the call to stay the handler's only effect: names, members and
// literals, through a type cast (its type is not read). A nested call, an assignment, a new, an await, a function:
// never only.
const INERT = new Set(["Identifier", "ThisExpression", "MemberExpression", "OptionalMemberExpression", "TSNonNullExpression",
  "StringLiteral", "NumericLiteral", "BooleanLiteral", "NullLiteral", "ObjectExpression", "ObjectProperty", "PrivateName"]);
const CASTS = new Set(["TSAsExpression", "TSSatisfiesExpression", "TSTypeAssertion"]);
function inert(node) {
  tick();
  if (CASTS.has(node.type)) return inert(node.expression);
  if (!INERT.has(node.type)) return false;
  for (const [c, k] of children(node)) if (!TYPE_KEYS.has(k) && !inert(c)) return false;
  return true;
}
// Whether an attribute's value is an inline function whose body does nothing but call methods `name` holds, each call
// on names, members and literals only: (e) => e.stopPropagation(), () => { ref.current?.focus(); }. A named
// handler (onClick={go}), a declaration, a condition, any other statement, or a parameter that is not a plain name
// (a default runs on every call) is not.
// `fn` is the attribute's value as pattern-values.mjs's jsxValue gives it (a container's expression).
function callsOnly(fn, name) {
  if (!isFunction(fn) || !fn.params.every((p) => p.type === "Identifier")) return false;
  const body = fn.body;
  const steps = body.type === "BlockStatement" ? body.body.map((s) => (s.type === "ExpressionStatement" ? s.expression : null)) : [body];
  return steps.length > 0 && steps.every((e) => {
    tick();
    if (!e || !isCall(e) || !name(calleeName(e.callee))) return false;
    // A method call only: a bare call (focus()) may be a local function of the same name that does anything.
    const c = e.callee;
    return (c.type === "MemberExpression" || c.type === "OptionalMemberExpression") && inert(c.object) &&
      e.arguments.every(inert);
  });
}

// ---- node matchers: a compiled query is (node, parent, key, facts) -> true, false or null (unknown) ----
// Unknown is what the engine cannot see: a call's argument behind a spread, a JSX attribute's value a later spread
// may override, an object property under a later spread (pattern-values.mjs). Only true reports.
function query(q) {
  if (language === "python") return python.query(q, str);
  const [op, arg] = Object.entries(q)[0];
  switch (op) {
    case "any": {
      const parts = arg.map(query);
      return (n, p, k, f) => some3(parts, (part) => part(n, p, k, f));
    }
    case "call": {
      const callee = str(arg.callee);
      const given = "args" in arg ? values.args(arg.args, tally) : null;
      return (n) => {
        if (!isCall(n) || !callee(calleeName(n.callee))) return false;
        return given ? given(n) : true;
      };
    }
    case "jsx": {
      const tag = arg.tag && str(arg.tag);
      const last = arg.tag_last && str(arg.tag_last);
      const from = arg.tag_import && str(arg.tag_import.from);
      const imported = arg.tag_import && str(arg.tag_import.name);
      // calls_only reads the value like `is` does: the last attribute of its name decides, and a later spread may
      // override it (unknown).
      const attrs = (arg.attrs || []).map((a) => {
        const is = "is" in a ? values.value(a.is, tally) : null;
        const only = "calls_only" in a ? str(a.calls_only) : null;
        return { name: str(a.name), present: a.present !== false, value: a.value, not: a.value_not, prop: a.client_prop,
          is: only ? (v) => values.and3([callsOnly(v, only), is ? is(v) : true]) : is };
      });
      const classes = classTokens.compile(arg, tick);
      const inValue = "attr_value" in arg ? arg.attr_value : null;
      const inside = arg.descendant ? { node: query(arg.descendant.node), present: arg.descendant.present !== false } : null;
      return (n, p, k, f) => {
        if (n.type !== "JSXElement") return false;
        const o = n.openingElement;
        const text = tagText(o.name);
        if (tag && !tag(text)) return false;
        if (last && !last(text.split(".").pop())) return false;
        if (from) {
          const i = o.name.type === "JSXIdentifier" && f.imports.get(o.name.name);
          if (!i || i.typeOnly || !from(i.from) || !imported(i.imported)) return false;
        }
        if (arg.spread === false && o.attributes.some((a) => a.type === "JSXSpreadAttribute")) return false;
        if (arg.self_closing !== undefined && Boolean(o.selfClosing) !== arg.self_closing) return false;
        let unknown = false;
        for (const a of attrs) {
          const named = o.attributes.filter((x) => x.type === "JSXAttribute" && a.name(attrName(x)) &&
            (!a.value || kind(x.value, f) === a.value) && (!a.not || kind(x.value, f) !== a.not) &&
            (!a.prop || clientProp(o, x, f) === a.prop));
          const hit = a.is ? values.jsxIs(o.attributes, named, a.is, attrName) : named.length > 0;
          if (hit === null) unknown = true;
          else if (hit !== a.present) return false;
        }
        if (arg.children && !childrenAre(n, arg.children)) return false;
        if (inValue !== null) {
          f.attrValues ??= attrValues(f.ast.program);
          if (f.attrValues.has(n) !== inValue) return false;
        }
        if (classes) {
          f.elements ??= classTokens.elementTable(f.ast.program, children, tick);
          const e = f.elements.get(n);
          if (!e || !classes(e)) return false;
        }
        if (inside) {
          const d = descends(n, inside.node, f);
          if (d === null) unknown = true;
          else if (d !== inside.present) return false;
        }
        return unknown ? null : true;
      };
    }
    case "fragment":
      return (n) => n.type === "JSXFragment";
    case "attr": {
      const name = arg.name && str(arg.name);
      const tag = arg.tag && str(arg.tag);
      const is = "is" in arg ? values.value(arg.is, tally) : null;
      const classes = classTokens.compileAttr(arg, tick);
      return (n, p, k, f) => {
        if (!(n.type === "JSXAttribute" && (!name || name(attrName(n))) &&
          (!tag || (p && p.type === "JSXOpeningElement" && tag(tagText(p.name)))) && (!arg.value || kind(n.value, f) === arg.value) &&
          (!classes || classes(n)))) return false;
        return is ? values.jsxIs(p.attributes, [n], is, attrName) : true;
      };
    }
    case "child":
      return (n, p, k, f) => n.type === "JSXExpressionContainer" && p && p.type === "JSXElement" && k === "children" &&
        kind(n, f) === arg.value;
    case "identifier": {
      const name = str(arg.name);
      return (n, p, k, f) => {
        if (n.type !== "Identifier" || !name(n.name)) return false;
        if (!arg.free) return true;
        if (f.declared.has(n.name)) return false;
        const named = p && (((p.type === "MemberExpression" || p.type === "OptionalMemberExpression") && k === "property" && !p.computed) ||
          (p.type === "ObjectProperty" && k === "key" && !p.computed) || (p.type === "TSQualifiedName" && k === "right"));
        return !named;
      };
    }
    case "property": {
      return values.property(arg, tally);
    }
    case "import": {
      const from = str(arg.from);
      return (n) => n.type === "ImportDeclaration" && from(n.source.value) && (!arg.bindings || n.specifiers.length > 0);
    }
    case "export_from":
      return (n) => (n.type === "ExportNamedDeclaration" && Boolean(n.source)) || n.type === "ExportAllDeclaration";
    case "directive": {
      const value = str(arg);
      return (n, p) => n.type === "Directive" && p && p.type === "Program" && value(n.value.value);
    }
    case "selector": {
      const element = str(arg.element);
      return (n) => n.type === "CSSSelector" && element(n.element) && (arg.scoped === undefined || n.scoped === arg.scoped);
    }
    case "heritage":
      return (n) => ((n.type === "ClassDeclaration" || n.type === "ClassExpression") && (Boolean(n.superClass) ||
        (n.implements || []).length > 0)) || (n.type === "TSInterfaceDeclaration" && (n.extends || []).length > 0);
    default:
      throw new Error("unknown node matcher " + op);
  }
}

// ---- engine 4: how a Client Component of the folder reads a prop a JSX element passes it ----
// "unread": the tag is imported from a file of the folder that starts with "use client", whose exported component
// (a top-level function, by the imported name) never reads the attribute's name; "few_fields": it reads only one or
// two fields of it, and the element passes a variable the file declares from an `await` (a fetched record, whole).
// Anything it cannot read for sure (rest props, props passed whole, a wrapped component, a computed key) is neither.
// ponytail: a local name shadowing the props parameter is not tracked; add scope analysis if a false alarm shows it.
const FIELDS_MAX = 2;
const TYPE_KEYS = new Set(["typeAnnotation", "typeParameters", "returnType", "typeArguments"]);

function topFunction(ast, name) {
  for (const s of ast.program.body) {
    const d = s.type === "ExportNamedDeclaration" || s.type === "ExportDefaultDeclaration" ? s.declaration || s : s;
    if (d.type === "FunctionDeclaration" && d.id && d.id.name === name) return d;
    if (d.type === "VariableDeclaration") {
      for (const v of d.declarations) if (v.id.type === "Identifier" && v.id.name === name && isFunction(v.init)) return v.init;
    }
  }
  return null;
}

function exported(ast, imported) {
  for (const s of ast.program.body) {
    if (imported === "default" && s.type === "ExportDefaultDeclaration") {
      const d = s.declaration;
      if (d.type === "FunctionDeclaration" || isFunction(d)) return d;
      return d.type === "Identifier" ? topFunction(ast, d.name) : null;
    }
    if (s.type !== "ExportNamedDeclaration" || s.source) continue;
    if (s.declaration) {
      const f = topFunction({ program: { body: [s.declaration] } }, imported);
      if (f) return f;
    }
    for (const sp of s.specifiers || []) {
      const as = sp.exported.type === "Identifier" ? sp.exported.name : sp.exported.value;
      if (as === imported && sp.local.type === "Identifier") return topFunction(ast, sp.local.name);
    }
  }
  return null;
}

const keyName = (p) => (p.type === "ObjectProperty" && !p.computed
  ? (p.key.type === "Identifier" ? p.key.name : p.key.type === "StringLiteral" ? p.key.value : null) : null);

// The member expressions called in `body` (`x.map()`): a method called on a value uses it whole, never one field.
function callees(body) {
  const out = new Set();
  walk(body, (n) => {
    if (n.type === "CallExpression" || n.type === "OptionalCallExpression") out.add(n.callee);
    return true;
  });
  return out;
}

// The fields read of `name` in `body` (`name.x` only), or null when it is used any other way (whole, computed, spread).
function fieldsOf(body, name) {
  const fields = new Set();
  const calls = callees(body);
  let whole = false;
  walk(body, (n, p, k) => {
    if (whole || TYPE_KEYS.has(k)) return false;
    if (n.type !== "Identifier" || n.name !== name) return true;
    if (p && (p.type === "MemberExpression" || p.type === "OptionalMemberExpression") && k === "property" && !p.computed) return true;
    if (p && p.type === "ObjectProperty" && k === "key" && !p.computed && !p.shorthand) return true;
    if (p && (p.type === "MemberExpression" || p.type === "OptionalMemberExpression") && k === "object" && !p.computed &&
      p.property.type === "Identifier" && !calls.has(p)) {
      fields.add(p.property.name);
      return true;
    }
    whole = true;
    return false;
  });
  return whole ? null : fields;
}

// How the function reads prop `prop`: "unread", a number of fields, "whole", or null when unknown.
function propUse(fn, prop) {
  const param = fn.params[0];
  if (!param) return "unread";
  const pattern = param.type === "AssignmentPattern" ? param.left : param;
  if (pattern.type === "ObjectPattern") {
    if (pattern.properties.some((p) => p.type === "RestElement" || keyName(p) === null)) return null;
    const hit = pattern.properties.find((p) => keyName(p) === prop);
    if (!hit) return "unread";
    const value = hit.value.type === "AssignmentPattern" ? hit.value.left : hit.value;
    if (value.type === "Identifier") {
      const fields = fieldsOf(fn.body, value.name);
      return fields === null ? "whole" : fields.size === 0 ? "unread" : fields.size;
    }
    if (value.type === "ObjectPattern" && value.properties.every((p) => keyName(p) !== null)) return value.properties.length || null;
    return null;
  }
  if (pattern.type !== "Identifier") return null;
  const props = fieldsOf(fn.body, pattern.name);
  if (!props) return null;
  if (!props.has(prop)) return "unread";
  const fields = new Set();
  const calls = callees(fn.body);
  let whole = false;
  walk(fn.body, (n, p, k) => {
    if (whole || TYPE_KEYS.has(k)) return false;
    if ((n.type === "MemberExpression" || n.type === "OptionalMemberExpression") && !n.computed &&
      n.object.type === "Identifier" && n.object.name === pattern.name && n.property.name === prop) {
      if (p && (p.type === "MemberExpression" || p.type === "OptionalMemberExpression") && k === "object" && !p.computed &&
        p.property.type === "Identifier" && !calls.has(p)) fields.add(p.property.name);
      else whole = true;
      return false;
    }
    return true;
  });
  return whole ? "whole" : fields.size || null;
}

// The names a file binds to an await (const x = await ...), one walk per file however many elements ask.
const awaitedNames = new WeakMap();
function awaited(f, name) {
  let names = awaitedNames.get(f);
  if (!names) {
    names = new Set();
    walk(f.ast.program, (n) => {
      if (n.type === "VariableDeclarator" && n.id.type === "Identifier" && n.init && n.init.type === "AwaitExpression")
        names.add(n.id.name);
      return true;
    });
    awaitedNames.set(f, names);
  }
  return names.has(name);
}

// Whether the file being judged met something the engine cannot tell and the rule takes as no match: a finding may be
// hidden, so the file is not named as checked. What is cached (propSeen, hasSeen) raises it again when it is reused.
let doubt = false;
const propSeen = new Map();
function clientProp(opening, attr, f) {
  const prop = attrName(attr);
  if (prop === "key" || prop === "ref") return null;
  if (opening.name.type !== "JSXIdentifier") {
    doubt = true;
    return null;
  }
  const i = f.imports.get(opening.name.name);
  if (!i) {
    // bound here by something else than a function (a dynamic import, an imported name): what it renders is not followed
    doubt ||= capitalized(opening.name.name) && !topFunction(f.ast, opening.name.name);
    return null;
  }
  if (i.typeOnly || i.imported === "*") return null;
  const where = resolve(i.from, path.dirname(f.file));
  const real = where.local && where.file ? realOrNull(where.file) : null;
  if (!real) {
    doubt ||= where.local || packaged(i.from, path.dirname(f.file)) !== true;
    return null;
  }
  const id = real + "\0" + i.imported + "\0" + prop;
  if (!propSeen.has(id)) {
    const g = info(real);
    const client = g && g.ast.program.directives.some((d) => d.value.value === "use client");
    const fn = g && exported(g.ast, i.imported);
    // null: what it cannot tell (a file that passes on another's component too); "server": no Client Component
    propSeen.set(id, !fn ? null : client ? propUse(fn, prop) : "server");
  }
  const use = propSeen.get(id);
  if (use === null || info(real)?.ast.program.partial) doubt = true;
  if (use === "unread") return "unread";
  if (typeof use !== "number" || use > FIELDS_MAX) return null;
  const v = attr.value;
  const e = v && v.type === "JSXExpressionContainer" ? v.expression : null;
  return e && e.type === "Identifier" && awaited(f, e.name) ? "few_fields" : null;
}

// Whether a node of the file matches: true when one does, else unknown when one may, else false. One walk per (file,
// matcher) for the whole run: a file reached from many pushed files (a shared layout) is not walked again, so it does
// not spend the node budget again.
const hasSeen = new WeakMap();
function has(f, match) {
  let byFile = hasSeen.get(match);
  if (!byFile) hasSeen.set(match, (byFile = new WeakMap()));
  const before = doubt;
  if (byFile.has(f)) {
    doubt ||= byFile.get(f).doubt;
    return byFile.get(f).found;
  }
  doubt = Boolean(f.ast.program.partial);
  let found = false;
  walk(f.ast.program, (n, p, k) => {
    if (found === true) return false;
    const r = match(n, p, k, f);
    if (r === true || (r === null && found === false)) found = r;
    return found !== true;
  });
  byFile.set(f, { found, doubt });
  doubt ||= before;
  return found;
}

// ---- module resolution: relative specifiers and the nearest tsconfig/jsconfig `paths` ----
function literal(node) {
  switch (node.type) {
    case "ObjectExpression": {
      const out = {};
      for (const p of node.properties) {
        if (p.type !== "ObjectProperty" || p.computed) continue;
        const key = p.key.type === "Identifier" ? p.key.name : p.key.value;
        if (typeof key === "string" && key !== "__proto__") out[key] = literal(p.value);
      }
      return out;
    }
    case "ArrayExpression":
      return node.elements.map((e) => (e ? literal(e) : null));
    case "StringLiteral":
    case "NumericLiteral":
    case "BooleanLiteral":
      return node.value;
    default:
      return null;
  }
}

const configs = new Map();
function aliasesFor(dir) {
  if (configs.has(dir)) return configs.get(dir);
  let found = null;
  for (const name of ["tsconfig.json", "jsconfig.json"]) {
    const file = path.join(dir, name);
    if (!fs.existsSync(file)) continue;
    let options = {};
    const text = readCode(file, /(ts|js)config\.json$/);
    try {
      const value = text === null ? {} : literal(babel.parseExpression("(" + text.replace(/^\uFEFF/, "") + "\n)"));
      options = (value && typeof value.compilerOptions === "object" && value.compilerOptions) || {};
    } catch (error) {
      if (error instanceof Limit) throw error;
    }
    const paths = options.paths && typeof options.paths === "object" && !Array.isArray(options.paths) ? options.paths : {};
    found = { base: path.resolve(dir, typeof options.baseUrl === "string" ? options.baseUrl : "."), paths };
    break;
  }
  if (!found) found = dir === folder || !within(path.dirname(dir)) ? { base: dir, paths: {} } : aliasesFor(path.dirname(dir));
  configs.set(dir, found);
  return found;
}

function existing(base) {
  for (const candidate of [base, ...RESOLVE_EXTENSIONS.map((e) => base + e),
    ...RESOLVE_EXTENSIONS.map((e) => path.join(base, "index" + e))]) {
    if (!within(path.resolve(candidate))) continue;
    try {
      if (fs.statSync(candidate).isFile()) return candidate;
    } catch {
      // not there
    }
  }
  return null;
}

function resolve(spec, dir) {
  if (spec.startsWith(".")) return { local: true, file: existing(path.resolve(dir, spec)) };
  const { base, paths } = aliasesFor(dir);
  for (const [pattern, targets] of Object.entries(paths)) {
    const star = pattern.indexOf("*");
    const head = star === -1 ? pattern : pattern.slice(0, star);
    if (star === -1 ? spec !== pattern : !spec.startsWith(head)) continue;
    const rest = star === -1 ? "" : spec.slice(head.length);
    for (const target of Array.isArray(targets) ? targets : []) {
      if (typeof target !== "string") continue;
      const file = existing(path.resolve(base, target.replace("*", rest)));
      if (file) return { local: true, file };
    }
    return { local: true, file: null };
  }
  return { local: false };
}

// Whether a specifier `resolve` does not follow is a package: a Node module, one Next.js holds itself, or one installed
// (or its types) at or above `dir`. Any other may name a file of the folder: a bare baseUrl, a tsconfig's `extends`,
// `#name`, a workspace package linked to a folder in it. "linked": a workspace package outside the folder, not read.
const packages = new Map();
function packaged(spec, dir) {
  if (existing(path.resolve(aliasesFor(dir).base, spec))) return false;
  const name = spec.split("/", spec.startsWith("@") ? 2 : 1).join("/");
  if (isBuiltin(spec) || /^[a-z][\w+.-]*:/i.test(spec) || name === "server-only" || name === "client-only") return true;
  const id = dir + "\0" + name;
  if (!packages.has(id)) packages.set(id, installed(name, dir));
  return packages.get(id);
}

function installed(name, dir) {
  for (let at = dir; ; at = path.dirname(at)) {
    for (const entry of [name, "@types/" + name.replace(/^@/, "").replace("/", "__")]) {
      const full = path.join(at, "node_modules", entry);
      if (!fs.existsSync(full)) continue;
      if (fs.realpathSync(full).split(path.sep).includes("node_modules")) return true;
      return realOrNull(full) ? false : "linked";
    }
    if (at === path.dirname(at)) return false;
  }
}

// ---- file predicates: a compiled predicate is (file) -> true, false or null (unknown) ----
// `has` is unknown when no node matches but one may, `lacks` and `not` keep unknown, `all` and `any` are three-valued,
// `modules` and `importers` are unknown when an unknown decides them, and a file is checked only when every `where`
// predicate is true.
// The folders between the checked folder and a file; none for a file at the folder's root (as pack-checks.py).
function segments(file) {
  const rel = path.relative(folder, path.dirname(file));
  return rel ? rel.split(path.sep) : [];
}

// False because the engine cannot see further, not because the file's code says so.
function unsure() {
  doubt = true;
  return false;
}

function predicate(pred) {
  const [op, arg] = Object.entries(pred)[0];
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
        if (!f) return unsure();
        const found = has(f, match);
        return op === "has" ? found : values.not3(found);
      };
    }
    case "not": {
      const inner = predicate(arg);
      return (file) => values.not3(inner(file));
    }
    case "all": {
      const parts = arg.map(predicate);
      return (file) => every3(parts, (p) => p(file));
    }
    case "any": {
      const parts = arg.map(predicate);
      return (file) => some3(parts, (p) => p(file));
    }
    case "modules":
      return modules(arg);
    case "importers":
      return importers(arg);
    default:
      throw new Error("unknown file predicate " + op);
  }
}

// True when every module the file renders (or imports), followed `depth` modules deep, lacks `lacks`: a module
// `trusted` names is not followed, one `stop` holds for ends its branch. A module that holds `lacks`, a package or a
// module it cannot resolve inside the folder, an unparsable code file or a chain past the depth makes it false. With
// none of those, a module that may hold `lacks`, or a branch an unknown `stop` may have ended, makes it unknown (null).
// A file without a code extension (an image, a stylesheet, JSON) is a leaf and holds.
function modules(arg) {
  const lacks = query(arg.lacks);
  const trusted = arg.trusted ? str(arg.trusted) : () => false;
  const stop = arg.stop ? predicate(arg.stop) : () => false;
  return (root) => {
    // A file's verdict, kept so a second branch reaching it gets the same one (true while it is being walked: a cycle).
    const seen = new Map();
    const clean = (file, depth) => {
      if (seen.has(file)) return seen.get(file);
      seen.set(file, true);
      const verdict = walkModule(file, depth);
      seen.set(file, verdict);
      return verdict;
    };
    const walkModule = (file, depth) => {
      if (!CODE.test(file)) return true;
      const f = info(file);
      if (!f) return unsure();
      const self = depth > 0 ? values.not3(has(f, lacks)) : true;
      if (self === false) return false;
      const branches = [self];
      const specs = arg.follow === "imported" ? [...new Set([...f.imports.values()].map((i) => i.from))] : f.rendered;
      for (const spec of specs) {
        if (trusted(spec)) continue;
        const where = resolve(spec, path.dirname(file));
        if (!where.local || !where.file) return unsure();
        const child = realOrNull(where.file);
        if (!child) return unsure();
        const stopped = CODE.test(child) ? stop(child) : false;
        if (stopped === true) continue;
        const below = depth >= arg.depth ? unsure() : clean(child, depth + 1);
        // An unknown `stop` may have ended the branch: what lies below it can no longer make the file false.
        const branch = stopped === null ? (below === true ? true : null) : below;
        if (branch === false) return false;
        branches.push(branch);
      }
      return values.and3(branches);
    };
    return clean(root, 0);
  };
}

// Who imports whom among the folder's source files: real path -> importing paths, read once. What it does not
// hold: `unlisted`, the files an import it does not follow names (a call, `./a.js` for a.ts); `computed`, the starts of
// the paths a computed import may name; `unfollowed`, whether an import may name any file of the folder (an alias), or a
// source file was not read.
// ponytail: one such import leaves out every file with no certain importer; keep the names it may match if that costs.
let index = null;
const unlisted = new Set();
const computed = new Set();
let unfollowed = false;
const missed = (file) => unfollowed || unlisted.has(file) || [...computed].some((start) => file.startsWith(start));

function astray(spec, dir, code) {
  const plain = spec.replace(/\?.*$/, "");
  const where = resolve(plain, dir);
  const found = where.file || resolve(plain.replace(/\.[cm]?jsx?$/, ""), dir).file;
  if (found) unlisted.add(realOrNull(found));
  if (found || plain.startsWith(".") || unfollowed) return;
  // an alias to no source file of the folder, unless another of the aliases may be the one that applies
  if (where.local ? aliased(plain, dir) === 1 : packaged(plain, dir)) return;
  unfollowed = code().partial || code().specs.has(spec);
}

const aliased = (spec, dir) => Object.keys(aliasesFor(dir).paths).filter((p) => spec.startsWith(p.split("*")[0])).length;

// What a file's code really imports, for what the index's text search cannot tell: a string or a comment can look like
// an import, and a call's path can be computed.
function imported(text, file) {
  const out = { partial: false, specs: new Set(), calls: [] };
  const read = (n) => {
    if (n.source) out.specs.add(n.source.value);
    if (n.type === "CallExpression" && n.arguments[0] && (n.callee.type === "Import" || n.callee.name === "require")) {
      const spec = ends(n.arguments[0]);
      out.calls.push(spec);
      if (spec.whole) out.specs.add(spec.start);
    }
    for (const [c] of children(n)) read(c);
  };
  try {
    const { program } = parse(text, file);
    out.partial = Boolean(program.partial);
    read(program);
  } catch {
    out.partial = true;
  }
  return out;
}

// The fixed start and end of a string expression, and whether they are all of it.
function ends(n) {
  if (n.type === "StringLiteral") return { start: n.value, end: n.value, whole: true };
  if (n.type === "TemplateLiteral")
    return { start: n.quasis[0].value.cooked, end: n.quasis.at(-1).value.cooked, whole: n.quasis.length === 1 };
  if (n.type === "BinaryExpression" && n.operator === "+") return { start: ends(n.left).start, end: ends(n.right).end, whole: false };
  return { start: "", end: "", whole: false };
}

function called({ start, end, whole }, dir, code) {
  if (whole) return astray(start, dir, code);
  if (/\.\w+$/.test(end) && !SCAN.test(end)) return; // ./messages/${locale}.json
  if (/^\.\.?\//.test(start)) computed.add(path.join(dir, start));
  else unfollowed = true;
}

function importersIndex() {
  if (index) return index;
  index = new Map();
  const scan = (dir) => {
    let entries = [];
    try {
      entries = fs.readdirSync(dir, { withFileTypes: true });
    } catch {
      return;
    }
    for (const e of entries) {
      if (e.name.startsWith(".")) continue;
      const full = path.join(dir, e.name);
      if (e.isDirectory()) {
        if (!SKIP.has(e.name)) scan(full);
      } else if (e.isFile() && SCAN.test(e.name) && !hasExtension(e.name, [".d.ts"])) {
        const text = readCode(full, SCAN);
        if (text === null) {
          unfollowed = true;
          continue;
        }
        let read = null;
        const code = () => (read ||= imported(text, full));
        for (const m of text.matchAll(SPECIFIER)) {
          const where = resolve(m[1], dir);
          if (!where.local || !where.file) {
            astray(m[1], dir, code);
            continue;
          }
          const target = realOrNull(where.file);
          if (!target) continue;
          if (!index.has(target)) index.set(target, new Set());
          index.get(target).add(full);
        }
        if (ITSELF.test(text)) astray(".", dir, code);
        if (CALL.test(text)) for (const call of code().calls) called(call, dir, code);
      }
    }
  };
  scan(folder);
  return index;
}

// True when a file `reaches` holds for imports this one, directly or through files `through` holds for, `depth`
// files deep (0: directly). With no such chain, one that goes through a file `through` may hold for, or ends at a
// file `reaches` may hold for, makes it unknown (null); else false.
function importers(arg) {
  const reaches = predicate(arg.reaches);
  const through = arg.through ? predicate(arg.through) : () => true;
  return (root) => {
    const all = importersIndex();
    // A file reached -> whether a certain chain reaches it; one first reached through an unknown is walked again
    // once a certain chain reaches it.
    const certain = new Map([[root, true]]);
    const verdicts = new Map();
    const verdict = (from) => {
      if (!verdicts.has(from)) {
        const t = through(from);
        verdicts.set(from, { through: t, reaches: t === false ? false : reaches(from) });
      }
      return verdicts.get(from);
    };
    let unknown = false;
    let level = [[root, true]];
    for (let depth = 0; depth <= arg.depth && level.length; depth++) {
      const next = [];
      for (const [file, sure] of level) {
        for (const from of all.get(file) || []) {
          if (from === root) continue; // never its own importer, through a cycle
          const v = verdict(from);
          if (v.through === false) continue;
          const chain = sure && v.through === true;
          if (v.reaches === true && chain) return true;
          if (v.reaches !== false) unknown = true;
          if (certain.has(from) && (certain.get(from) || !chain)) continue;
          certain.set(from, chain);
          next.push([from, chain]);
        }
      }
      level = next;
    }
    // nor is a longer chain followed
    if ([...certain.keys()].some(missed) || (arg.depth > 0 && level.length)) doubt = true;
    return unknown ? null : false;
  };
}

// ---- reporting ----
const line = (node) => node.loc.start.line;

function matches(f, match, outermost) {
  const found = [];
  walk(f.ast.program, (n, p, k) => {
    const r = match(n, p, k, f);
    if (r === null) doubt = true;
    if (r !== true) return true;
    found.push(n);
    return !outermost;
  });
  return found;
}

const firstMatching = (dir, name) => {
  try {
    const hit = fs.readdirSync(dir).find(name);
    return hit ? path.join(dir, hit) : null;
  } catch {
    return null;
  }
};
const subdirs = (dir) => {
  try {
    return fs.readdirSync(dir, { withFileTypes: true })
      .filter((d) => d.isDirectory() && !SKIP.has(d.name) && !d.name.startsWith(".")).map((d) => path.join(dir, d.name));
  } catch {
    return [];
  }
};

// An element's identity across files: where its tag comes from (a relative import resolved, without its extension;
// a package; a local component) and its text with runs of white space made one.
function identity(f, node) {
  const text = tagText(node.openingElement.name);
  const root = text.split(".")[0];
  const native = /^[a-z]/.test(root) && !f.imports.has(root);
  let origin = "";
  if (!native) {
    const i = f.imports.get(root);
    if (i) {
      const where = i.from.startsWith(".") ? path.resolve(path.dirname(f.file), i.from).replace(/\.(tsx|jsx|ts|js)$/, "") : i.from;
      origin = where + "#" + i.imported;
    } else {
      origin = path.dirname(f.file) + "#local";
    }
  }
  return { key: origin + "|" + f.text.slice(node.start, node.end).replace(/\s+/g, " "), tag: text };
}

function elements(file, match) {
  const real = realOrNull(file);
  const f = real && info(real);
  if (!f || f.ast.program.partial) doubt = true;
  if (!f) return new Map();
  const found = new Map();
  for (const node of matches(f, match, true)) {
    const id = identity(f, node);
    if (!found.has(id.key)) found.set(id.key, { node, tag: id.tag });
  }
  return found;
}

// The pairs report: an element of the file written the same in a sibling file (`dirs` around the file's folder,
// the first entry `name` holds in each), unless a file `unless_ancestor` names, from the folder both share up to
// the `segment` folder, renders an element with the same tag.
function pairs(real, spec, match) {
  const name = str(spec.name);
  const segment = str(spec.segment);
  const ancestor = str(spec.unless_ancestor.name);
  const dir = path.dirname(real);
  const parts = path.relative(folder, dir).split(path.sep);
  let at = -1;
  for (let i = parts.length - 1; i >= 0; i--) {
    if (segment(parts[i])) {
      at = i;
      break;
    }
  }
  if (at === -1) return [];
  const top = path.join(folder, ...parts.slice(0, at + 1));
  const others = [];
  for (const rel of spec.dirs) {
    if (rel !== "children" && dir === top) continue;
    if (rel === "parent_children") {
      const parent = path.dirname(dir);
      for (const d of subdirs(parent)) {
        const hit = d !== dir && firstMatching(d, name);
        if (hit) others.push([hit, parent]);
      }
    } else if (rel === "parent") {
      const parent = path.dirname(dir);
      const hit = firstMatching(parent, name);
      if (hit) others.push([hit, parent]);
    } else if (rel === "children") {
      for (const d of subdirs(dir)) {
        const hit = firstMatching(d, name);
        if (hit) others.push([hit, dir]);
      }
    }
  }
  if (!others.length) return [];
  const mine = elements(real, match);
  if (!mine.size) return [];
  const found = [];
  const reported = new Set();
  for (const [other, common] of others) {
    const theirs = elements(other, match);
    const above = new Set();
    for (let d = common; ; d = path.dirname(d)) {
      const hit = firstMatching(d, ancestor);
      if (hit) for (const e of elements(hit, match).values()) above.add(e.tag);
      if (d === top || d === path.dirname(d)) break;
    }
    for (const [key, e] of mine) {
      if (reported.has(key) || !theirs.has(key) || above.has(e.tag)) continue;
      reported.add(key);
      found.push(e.node);
    }
  }
  return found;
}

// The given files the rule's `files` choose, as real paths (a dotfile, another extension or name is not the rule's).
function chosen(rule, files) {
  const extensions = rule.files.extensions;
  const name = rule.files.name ? str(rule.files.name) : () => true;
  const reals = [];
  for (const file of files) {
    const real = realOrNull(path.resolve(folder, file));
    if (real && !dotted(real) && hasExtension(real, extensions) && name(path.basename(real))) reals.push(real);
  }
  return reals;
}

function run(rule, files) {
  language = rule.language;
  const reals = chosen(rule, files);
  if (rule.language === "css") return stylesheets.run(rule, reals, { read: readCode, segments, str, tick });
  const where = (rule.where || []).map(predicate);
  const match = query(rule.report.node);
  const results = [];
  const judged = new Set();
  let unparsed = 0;
  for (const real of reals) {
    const f = info(real);
    // A Python file the parser marks is not read at all: its marks are where a literal could be read as code.
    if (!f || f.broken) {
      unparsed += 1;
      continue;
    }
    doubt = Boolean(f.ast.program.partial);
    const holds = every3(where, (p) => p(real));
    // A Python rule reads no other file: its tree is dropped once the file is judged.
    if (language === "python") parsed.delete(real);
    let nodes = holds !== true ? []
      : rule.report.pairs ? pairs(real, rule.report.pairs, match) : matches(f, match, Boolean(rule.report.outermost));
    if (holds !== null && !doubt) judged.add(real);
    if (rule.report.once) nodes = nodes.slice(0, 1);
    if (nodes.length) results.push({ filePath: real, messages: nodes.map((n) => ({ ruleId: null, severity: 2, line: line(n) })) });
  }
  return { results, unparsed, judged };
}

let input;
try {
  input = JSON.parse(fs.readFileSync(0, "utf8"));
} catch {
  fail("error: no rule on stdin");
}
const dash = process.argv.indexOf("--");
const files = dash === -1 ? [] : process.argv.slice(dash + 1);
if (!files.length) fail("no file given");
const id = typeof input.check_id === "string" ? input.check_id : "pattern";
let outcome;
try {
  outcome = run(input.rule, files);
} catch (error) {
  fail((error instanceof Limit ? "capped: " : "error: ") + (error && error.message ? error.message : String(error)));
}
for (const r of outcome.results) for (const m of r.messages) m.ruleId = id;
if (!outcome.results.length && outcome.unparsed) fail("error: " + outcome.unparsed + " file(s) the parser cannot read");
process.stderr.write(checkedLine(files.flatMap((f, i) => (outcome.judged.has(realOrNull(path.resolve(folder, f))) ? [i] : []))));
finish(JSON.stringify(outcome.results) + "\n", outcome.results.length ? 1 : 0);
