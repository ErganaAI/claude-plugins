// The class tokens of the pattern engine (DR-0462.D1, engine 2): what a rule may say about the classes of a JSX
// element, and the element relations Tailwind's variants depend on. pattern-engine.mjs compiles a jsx matcher's
// `classes`, `parent`, `earlier` and `later` with compile(); lib/tailwind4.mjs shares splitToken().
//
//   C  {token: T, present?: bool}             the element has (or, present false, lacks) a token T matches
//   T  {utility?: [name], variants?: "none" | "any" | {some: [name]} | {exactly: [name]}, important?: bool}
//   R  {classes: [C], present?: bool}         parent: the element's parent element; earlier / later: one of its
//                                             siblings before / after it. A relation holds only classes (one level).
//
// From engine 5 (DR-0464.D1), the bracketed value of a utility or an arbitrary variant:
//   T  also {root?: [name], value?: B, variant_value?: B}
//   B  {has_comma?: bool, has_space?: bool, untyped_variable?: bool, joined_selector?: bool,
//       names?: {some?: [name], none?: [name]}, units?: {some?: [name], none?: [name]}}
//   attr  also {classes?: [C]}               a className or class attribute whose own tokens hold C
//   ancestor {classes: [C], stop?: [C], present?: bool}   the nearest ancestor that `classes` or `stop` holds for is
//                                             one `classes` holds for and `stop` does not, any number of levels up.
// A utility splits at its first '-[' or '-(' into its root and its bracketed value ('grid-cols-[1fr,2fr]': root
// 'grid-cols'; 'text-(--x)': root 'text'; '[mask-type:alpha]': a value and no root); one without has neither, so
// `root` and `value` never hold for it. `root` is exact equality with the list. `value` holds when every fact it names
// is as given, `variant_value` when some arbitrary variant ('[&_p]', wholly bracketed) has them. The facts, the only
// things a rule learns of a value: has_space, the bracket never closes in the token (white space split the class),
// and every other fact is then false; has_comma, a comma outside nested brackets and parentheses; untyped_variable, the value is '(--name)'
// or '[var(--name)]', no type hint, ending the utility (no /50 modifier); joined_selector, a letter right after '&', ')' or ']' (a descendant selector
// missing its '_'); names, the parts between those commas, trimmed of spaces and '_', that are plain
// identifiers; units, the CSS units of UNITS (a closed set) right after a number, outside quotes and url() (50cqh:
// cqh). names and units are compared exactly with the lists: `some` holds when one of the list is there, `none` when
// none is. Quoted text never closes, splits or joins a value. Every scan is linear: no backtracking regular expression
// runs on the code's text.
//
// A class value is split on white space into tokens, and each token on ':' outside [] and () into its variants and
// its utility ('data-[state=open]:x' has the variant 'data-[state=open]'; 'grid-cols-[1fr,2fr]' is one utility); a
// leading or trailing '!' marks it important. Every comparison is exact equality with the rule's closed lists: no
// regular expression, prefix or substring. `some` holds when a variant is in the list, `exactly` when the variants are
// the list, in order. A token never leaves the engine: a match is a yes or a no.
//
// Class values are read only where a class goes (V1, V3): the className or class attribute's string, a template's
// static parts (a token touching a ${} is dropped), the branches of ?: (never its test), the right side of && and both
// sides of || and ?? (never a comparison's operand), array elements, the arguments of cn, clsx, cx, classnames,
// classNames, twMerge and twJoin and their objects' plain keys (never the values: conditions), and of cva and tv the
// base, the slots, the leaves under variants and the class of compoundVariants (never defaultVariants or the
// selectors). An element under a ?:, &&, || or ?? is conditional: it has no sure siblings, so earlier and later never
// hold for it and it is not a sibling of the others. An element inside another attribute's value has no parent.
// Every node read, token compared and sibling visited costs one step of the engine's node budget (`tick`).

const HELPERS = new Set(["cn", "clsx", "cx", "classnames", "classNames", "twMerge", "twJoin"]);
const CONFIGS = new Set(["cva", "tv"]);
const WRAPPERS = new Set(["TSAsExpression", "TSSatisfiesExpression", "TSNonNullExpression", "TSTypeAssertion", "ParenthesizedExpression"]);
const BRANCHES = new Set(["&&", "||", "??"]);

/** A class token's variants and its utility: "md:hover:!bg-red-500" -> {variants: ["md", "hover"], utility, important}. */
export function splitToken(token) {
  const parts = [];
  let depth = 0;
  let start = 0;
  for (let i = 0; i < token.length; i++) {
    const c = token[i];
    if (c === "[" || c === "(") depth++;
    else if ((c === "]" || c === ")") && depth > 0) depth--;
    else if (c === ":" && depth === 0) {
      parts.push(token.slice(start, i));
      start = i + 1;
    }
  }
  const last = token.slice(start);
  const utility = last.replace(/^!/, "").replace(/!$/, "");
  return { variants: parts, utility, important: utility !== last };
}

/** A utility's root and its bracketed value's facts, or null when it has no bracketed value. */
export function bracketOf(utility) {
  let at = -1;
  if (utility[0] === "[") at = 0;
  else for (let i = 1; i < utility.length && at === -1; i++) if ((utility[i] === "[" || utility[i] === "(") && utility[i - 1] === "-") at = i;
  if (at === -1) return null;
  return { root: at ? utility.slice(0, at - 1) : null, ...valueFacts(utility.slice(at)) };
}

const IDENTIFIER = /^-{0,2}[A-Za-z][\w-]*$/;
const VARIABLE = /^--[\w-]+$/;
/** The CSS units `units` may report and a rule may list (pack-checks.py's UNITS): a closed set, never a word of the code. */
export const UNITS = new Set(["px", "em", "rem", "%", "ex", "ch", "lh", "rlh", "cap", "ic", "vh", "vw", "vi", "vb", "vmin",
  "vmax", "dvh", "dvw", "svh", "svw", "lvh", "lvw", "cqw", "cqh", "cqi", "cqb", "cqmin", "cqmax", "cm", "mm", "q", "in",
  "pt", "pc", "deg", "rad", "grad", "turn", "s", "ms", "hz", "khz", "dpi", "dpcm", "dppx", "x", "fr"]);
const letter = (c) => (c >= "a" && c <= "z") || (c >= "A" && c <= "Z");
const digit = (c) => c >= "0" && c <= "9";
const blank = (c) => c === "_" || c === " " || c === "\t" || c === "\n" || c === "\r";

/** The trimmed part, linear: no backtracking regular expression on the code's text. */
function trimmed(p) {
  let a = 0;
  let b = p.length;
  while (a < b && blank(p[a])) a++;
  while (b > a && blank(p[b - 1])) b--;
  return p.slice(a, b);
}

/** The units of `inner`'s numbers, outside quotes and url(), in one pass. */
function unitsOf(inner) {
  const out = new Set();
  let quote = null;
  let url = 0;
  for (let i = 0; i < inner.length; i++) {
    const c = inner[i];
    if (quote) {
      if (c === "\\") i++;
      else if (c === quote) quote = null;
    } else if (url) {
      if (c === "(") url++;
      else if (c === ")") url--;
    } else if (c === "'" || c === '"') quote = c;
    else if (c === "(" && inner.slice(Math.max(0, i - 3), i).toLowerCase() === "url") url = 1;
    else if ((digit(c) || (c === "." && digit(inner[i + 1] || ""))) &&
      !(i > 0 && (letter(inner[i - 1]) || digit(inner[i - 1]) || inner[i - 1] === "#" || inner[i - 1] === "."))) {
      let j = i;
      while (j < inner.length && (digit(inner[j]) || inner[j] === ".")) j++;
      let k = j;
      while (k < inner.length && (letter(inner[k]) || inner[k] === "%")) k++;
      const unit = inner.slice(j, k);
      if (UNITS.has(unit)) out.add(unit);
      i = k - 1;
    }
  }
  return out;
}

/**
 * The facts of a bracketed value: `text` starts with its '[' or '('; anything after its closer (a /50 modifier) is not
 * read. One linear pass; quoted text ('...' or "...") never closes the value, never splits it and never joins.
 */
function valueFacts(text) {
  let depth = 0;
  let end = -1;
  let quote = null;
  let start = 1;
  let joined = false;
  const parts = [];
  for (let i = 0; i < text.length && end === -1; i++) {
    const c = text[i];
    if (quote) {
      if (c === "\\") i++;
      else if (c === quote) quote = null;
      continue;
    }
    if (c === "'" || c === '"') quote = c;
    else if (c === "[" || c === "(") depth++;
    else if (c === "]" || c === ")") {
      if (--depth === 0) end = i;
    } else if (c === "," && depth === 1) {
      parts.push(text.slice(start, i));
      start = i + 1;
    } else if (letter(c) && i > 1 && (text[i - 1] === "&" || text[i - 1] === ")" || text[i - 1] === "]")) joined = true;
  }
  if (end === -1) return { has_space: true, has_comma: false, untyped_variable: false, joined_selector: false, names: new Set(), units: new Set() };
  const inner = text.slice(1, end);
  parts.push(text.slice(start, end));
  return {
    has_space: false,
    has_comma: parts.length > 1,
    untyped_variable: end === text.length - 1 &&
      (text[0] === "(" ? VARIABLE.test(inner) : inner.startsWith("var(") && inner.endsWith(")") && VARIABLE.test(inner.slice(4, -1))),
    joined_selector: joined,
    names: new Set(parts.map(trimmed).filter((p) => IDENTIFIER.test(p))),
    units: unitsOf(inner),
  };
}

const words = (text) => text.split(/\s+/).filter(Boolean);
const keyName = (p) => (p.computed ? null : p.key.type === "Identifier" ? p.key.name : p.key.type === "StringLiteral" ? p.key.value : null);
const props = (node) => (node && node.type === "ObjectExpression" ? node.properties.filter((p) => p.type === "ObjectProperty") : []);
const unwrap = (node) => {
  let n = node;
  while (n && WRAPPERS.has(n.type)) n = n.expression;
  return n;
};

/** The class strings' tokens at a class-value position, pushed to `out`. */
function classValue(node, out, tick) {
  const n = unwrap(node);
  if (!n) return;
  tick();
  switch (n.type) {
    case "StringLiteral":
      for (const w of words(n.value)) out.push(w);
      return;
    case "TemplateLiteral":
      n.quasis.forEach((q, i) => {
        const text = q.value.cooked ?? q.value.raw;
        const ws = words(text);
        if (i > 0 && ws.length && !/^\s/.test(text)) ws.shift(); // touches the ${} before it
        if (i < n.expressions.length && ws.length && !/\s$/.test(text)) ws.pop(); // touches the ${} after it
        for (const w of ws) out.push(w);
      });
      for (const e of n.expressions) classValue(e, out, tick);
      return;
    case "ConditionalExpression":
      classValue(n.consequent, out, tick);
      classValue(n.alternate, out, tick);
      return;
    case "LogicalExpression":
      if (n.operator !== "&&") classValue(n.left, out, tick);
      classValue(n.right, out, tick);
      return;
    case "ArrayExpression":
      for (const e of n.elements) classValue(e, out, tick);
      return;
    case "CallExpression":
    case "OptionalCallExpression": {
      const name = n.callee.type === "Identifier" ? n.callee.name : null;
      if (HELPERS.has(name)) for (const a of n.arguments) helperArg(a, out, tick);
      else if (CONFIGS.has(name)) config(n, out, tick);
      return;
    }
    default:
  }
}

// A helper's argument: a class value, or an object whose plain keys are classes (its values are conditions).
function helperArg(node, out, tick) {
  const n = unwrap(node);
  if (n && n.type === "ObjectExpression") {
    tick();
    for (const p of props(n)) {
      const k = keyName(p);
      if (k !== null) for (const w of words(k)) out.push(w);
    }
  } else if (n && n.type === "ArrayExpression") {
    tick();
    for (const e of n.elements) helperArg(e, out, tick);
  } else if (n && n.type === "ConditionalExpression") {
    tick();
    helperArg(n.consequent, out, tick);
    helperArg(n.alternate, out, tick);
  } else if (n && n.type === "LogicalExpression") {
    tick();
    if (n.operator !== "&&") helperArg(n.left, out, tick);
    helperArg(n.right, out, tick);
  } else classValue(n, out, tick);
}

// cva(base, config) and tv(config): the base, slots, the leaves under variants and compoundVariants' class.
function config(call, out, tick) {
  let rest = call.arguments;
  const first = unwrap(rest[0]);
  if (first && first.type !== "ObjectExpression") {
    classValue(first, out, tick);
    rest = rest.slice(1);
  }
  for (const p of props(unwrap(rest[0]))) {
    tick();
    const k = keyName(p);
    const v = unwrap(p.value);
    if (k === "base") classValue(v, out, tick);
    else if (k === "slots") for (const s of props(v)) classValue(s.value, out, tick);
    else if (k === "variants") {
      for (const group of props(v)) {
        for (const option of props(unwrap(group.value))) {
          const leaf = unwrap(option.value);
          if (leaf && leaf.type === "ObjectExpression") for (const s of props(leaf)) classValue(s.value, out, tick);
          else classValue(leaf, out, tick);
        }
      }
    } else if (k === "compoundVariants" && v && v.type === "ArrayExpression") {
      for (const item of v.elements) {
        for (const q of props(unwrap(item))) if (keyName(q) === "class" || keyName(q) === "className") classValue(q.value, out, tick);
      }
    }
  }
}

const attrName = (a) => (a.name.type === "JSXNamespacedName" ? a.name.namespace.name + ":" + a.name.name.name : a.name.name);
const isClassAttr = (a) => a.type === "JSXAttribute" && (attrName(a) === "className" || attrName(a) === "class");

/** The class tokens of JSX attributes (those of className or class only), split. */
function attrTokens(attrs, tick) {
  const out = [];
  for (const a of attrs) {
    if (!isClassAttr(a) || !a.value) continue;
    classValue(a.value.type === "JSXExpressionContainer" ? a.value.expression : a.value, out, tick);
  }
  return out.map((t) => (tick(), splitToken(t)));
}
const elementTokens = (opening, tick) => attrTokens(opening.attributes, tick);

/**
 * Engine 5: the test an attr matcher's `classes` adds, on that attribute's own tokens (a finding then sits on the
 * attribute's line), or null when it has none: (attribute node) -> bool. Each attribute is split once.
 */
export function compileAttr(arg, tick) {
  if (!arg.classes) return null;
  const test = classesTest(arg.classes, tick);
  const seen = new WeakMap();
  return (a) => {
    if (!seen.has(a)) seen.set(a, { tokens: attrTokens([a], tick) });
    return test(seen.get(a));
  };
}

/**
 * The file's JSX elements: node -> {tokens, parent, conditional, children}. `children(node)` yields a Babel node's
 * [child, key] pairs in source order (the engine's), `tick()` spends one step of the budget.
 */
export function elementTable(program, children, tick) {
  const table = new Map();
  const visit = (node, parent, cond) => {
    tick();
    if (node.type === "JSXElement") {
      const o = node.openingElement;
      const e = { tokens: elementTokens(o, tick), parent, conditional: cond, children: [] };
      table.set(node, e);
      if (parent) parent.children.push(e);
      for (const c of node.children) visit(c, e, false);
      for (const a of o.attributes) {
        if (a.type === "JSXSpreadAttribute") visit(a.argument, null, false);
        else if (!isClassAttr(a) && a.value) visit(a.value.type === "JSXExpressionContainer" ? a.value.expression : a.value, null, false);
      }
      return;
    }
    const branch = node.type === "ConditionalExpression" || (node.type === "LogicalExpression" && BRANCHES.has(node.operator));
    for (const [c] of children(node)) visit(c, parent, cond || branch);
  };
  visit(program, null, false);
  return table;
}

// ---- compiled conditions: each is (entry) -> bool. Each spends one tick per token or sibling it may look at, all
// charged before it looks: the count never depends on where a match sits, so a budget hit tells nothing of it. ----
const charge = (n, tick) => {
  for (let i = 0; i < n; i++) tick();
};

// The test of a B: (facts) -> bool.
function factsTest(b) {
  const flags = ["has_comma", "has_space", "untyped_variable", "joined_selector"].filter((k) => k in b);
  const lists = ["names", "units"].filter((k) => k in b).map((k) => [k, new Set(b[k].some || []), new Set(b[k].none || []), "some" in b[k]]);
  // The value's few names are looked up in the rule's sets: the work follows the code's value, never the lists' length.
  // Each listed fact's names cost a step each (`cost`), charged by classesTest for every token before any is tested.
  const hit = (found, set) => {
    for (const n of found) if (set.has(n)) return true;
    return false;
  };
  const test = (f) => flags.every((k) => f[k] === b[k]) &&
    lists.every(([k, some, none, hasSome]) => (!hasSome || hit(f[k], some)) && !hit(f[k], none));
  test.cost = (f) => lists.reduce((n, [k]) => n + f[k].size, 0);
  return test;
}

const bracketOfToken = (tok) => (tok.bracket === undefined ? (tok.bracket = bracketOf(tok.utility)) : tok.bracket);
const variantValues = (tok) => (tok.variantFacts ??= tok.variants.filter((x) => x[0] === "[" && x.endsWith("]")).map(valueFacts));

function tokenTest(t) {
  const utility = t.utility ? new Set(t.utility) : null;
  const root = t.root ? new Set(t.root) : null;
  const value = t.value ? factsTest(t.value) : null;
  const variantValue = t.variant_value ? factsTest(t.variant_value) : null;
  const v = t.variants;
  const some = v && typeof v === "object" && v.some ? new Set(v.some) : null;
  const exactly = v && typeof v === "object" && v.exactly ? v.exactly : null;
  const test = (tok) => {
    if (utility && !utility.has(tok.utility)) return false;
    if (root || value) {
      const b = bracketOfToken(tok);
      if (!b || (root && !root.has(b.root)) || (value && !value(b))) return false;
    }
    if (variantValue && !variantValues(tok).some(variantValue)) return false;
    if ("important" in t && tok.important !== t.important) return false;
    if (v === "none" && tok.variants.length) return false;
    if (v === "any" && !tok.variants.length) return false;
    if (some && !tok.variants.some((x) => some.has(x))) return false;
    if (exactly && (tok.variants.length !== exactly.length || tok.variants.some((x, i) => x !== exactly[i]))) return false;
    return true;
  };
  // The names a test may look up in this token, whatever the other checks say (charged up front by classesTest).
  test.cost = (tok) => {
    const b = value ? bracketOfToken(tok) : null;
    return (b ? value.cost(b) : 0) + (variantValue ? variantValues(tok).reduce((n, f) => n + variantValue.cost(f), 0) : 0);
  };
  return test;
}

function classesTest(list, tick) {
  const conds = list.map((c) => ({ test: tokenTest(c.token), present: c.present !== false }));
  return (e) => {
    charge(conds.length * e.tokens.length, tick);
    for (const c of conds) for (const tok of e.tokens) charge(c.test.cost(tok), tick);
    return conds.map((c) => e.tokens.some(c.test) === c.present).every(Boolean);
  };
}

/** The test a jsx matcher's class fields add, or null when it has none: (entry) -> bool. */
export function compile(arg, tick) {
  const parts = [];
  if (arg.classes) parts.push(classesTest(arg.classes, tick));
  if (arg.parent) {
    const test = classesTest(arg.parent.classes, tick);
    const present = arg.parent.present !== false;
    parts.push((e) => (Boolean(e.parent) && test(e.parent)) === present);
  }
  for (const side of ["earlier", "later"]) {
    if (!arg[side]) continue;
    const test = classesTest(arg[side].classes, tick);
    const present = arg[side].present !== false;
    parts.push((e) => {
      if (!e.parent || e.conditional) return false;
      charge(e.parent.children.length, tick);
      const sure = e.parent.children.filter((c) => c === e || !c.conditional);
      const at = sure.indexOf(e);
      const others = side === "earlier" ? sure.slice(0, at) : sure.slice(at + 1);
      return others.map(test).some(Boolean) === present;
    });
  }
  if (arg.ancestor) {
    const test = classesTest(arg.ancestor.classes, tick);
    const stop = arg.ancestor.stop ? classesTest(arg.ancestor.stop, tick) : () => false;
    const present = arg.ancestor.present !== false;
    parts.push((e) => {
      // Every ancestor is tested, both ways, before the nearest decides: the budget spent never says where it sits.
      const seen = [];
      for (let p = e.parent; p; p = p.parent) {
        tick();
        seen.push([stop(p), test(p)]);
      }
      const nearest = seen.find(([s, t]) => s || t);
      return (Boolean(nearest) && !nearest[0]) === present;
    });
  }
  return parts.length ? (e) => parts.every((p) => p(e)) : null;
}
