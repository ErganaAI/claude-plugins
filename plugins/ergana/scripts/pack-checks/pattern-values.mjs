// The value matchers of the pattern engine (DR-0456.D1, DR-0459.D1): what a rule may say about the value of an
// argument, an object property or a JSX attribute. pattern-engine.mjs compiles them with value(), args() and
// property(); a rule past a limit throws a ValueError there, which is exit 2 with no finding, never a pass.
//
//   V  {literal: [L...]}                 L is a string, a finite number, true, false or null
//    | {kind: "string"|"number"|"boolean"|"null"|"template"|"concatenation"|"object"|"array"|"function"
//             |"identifier"|"member"|"call"}
//    | {object: {props: [{name: [names], present?: bool, is?: V}]}}
//    | {not: V} | {any: [V]}
//   G  {index?: 0-19, present?: bool, is?: V}       a condition on a call's arguments (all of them must hold)
//   node matcher {property: {name: [names], is?: V}}  an object property, wherever it is written
//
// Equality is exact and type-sensitive: 1 is not "1", true is not 1. TypeScript wrappers (as, satisfies, !, <T>,
// parentheses) are unwrapped; -1 is the number -1; a template with no expression is a string; `kind: template` is a
// template with one; `kind: concatenation` is a `+` with a string or template on a side. An object key (identifier,
// quoted or numeric) is compared only by exact equality with one of the rule's names (never a string matcher), and a
// JSX attribute with no value is true. A literal is never read back out of the code: a match is a yes or a no.
//
// A match is true, false or unknown (null), and only true reports (V7). A spread argument or a spread object may hold
// anything, so what it may hide is unknown, and so is `not` of an unknown: f(...xs) never matches {index: 0, is:
// {not: {literal: ["a"]}}}, and {...o} never matches a rule on o's property `secure`. A later property overrides an
// earlier one and a spread overrides what precedes it, so only what comes after decides; the same holds for a JSX
// element's attributes. `not` of a value that is not a literal (a variable, a call) is true: {not: {literal: ["a"]}}
// matches f(x). `new F(...)` is not a call.
//
// Limits (V1, V4), checked again here: at most MAX_ENTRIES literals and names in the whole rule, each string of at
// most MAX_TEXT code points (an emoji is one), lists of 1 to MAX_ENTRIES items, nesting at most MAX_DEPTH.

const MAX_ENTRIES = 20;
const MAX_TEXT = 200;
const MAX_DEPTH = 12;
const MAX_INDEX = 19;

export class ValueError extends Error {}

// The count of literals and names a rule holds so far; one per rule.
export const tally = () => ({ entries: 0 });

// A string's length in code points: an emoji is one.
const codePoints = (s) => [...s].length;

function shape(v, what, required, optional = []) {
  if (!v || typeof v !== "object" || Array.isArray(v)) throw new ValueError(what + " is not an object");
  for (const k of Object.keys(v)) if (!required.includes(k) && !optional.includes(k)) throw new ValueError("unknown field " + k + " in " + what);
  for (const k of required) if (!(k in v)) throw new ValueError(what + " lacks " + k);
}

function list(v, what, item) {
  if (!Array.isArray(v) || v.length < 1 || v.length > MAX_ENTRIES) throw new ValueError(what + " is not a list of 1 to " + MAX_ENTRIES);
  return v.map(item);
}

function count(t, n) {
  t.entries += n;
  if (t.entries > MAX_ENTRIES) throw new ValueError("more than " + MAX_ENTRIES + " literals and names in the rule");
}

function text(s, what) {
  if (typeof s !== "string" || codePoints(s) > MAX_TEXT) throw new ValueError(what + " is not a string of at most " + MAX_TEXT + " code points");
  return s;
}

// The names of an object's properties, matched by exact equality only; each counts toward the cap.
export function names(v, t, what = "name") {
  const out = list(v, what, (s) => {
    if (text(s, what) === "") throw new ValueError(what + " is empty");
    return s;
  });
  count(t, out.length);
  return new Set(out);
}

const flag = (v, what) => {
  if (typeof v !== "boolean") throw new ValueError(what + " is not a boolean");
  return v;
};

// ---- three-valued logic: true, false, or null for unknown ----
export const and3 = (results) => (results.includes(false) ? false : results.includes(null) ? null : true);
export const or3 = (results) => (results.includes(true) ? true : results.includes(null) ? null : false);
export const not3 = (r) => (r === null ? null : !r);

// ---- what an expression is, syntactically ----
const WRAPPERS = new Set(["TSAsExpression", "TSSatisfiesExpression", "TSNonNullExpression", "TSTypeAssertion", "ParenthesizedExpression"]);
const unwrap = (node) => {
  while (node && WRAPPERS.has(node.type)) node = node.expression;
  return node;
};

// {t: its class, value?: its value}; "other" for anything a rule has no word for.
function classify(node) {
  node = unwrap(node);
  if (!node) return { t: "other" };
  switch (node.type) {
    case "StringLiteral":
      return { t: "string", value: node.value };
    case "NumericLiteral":
      return { t: "number", value: node.value };
    case "BooleanLiteral":
      return { t: "boolean", value: node.value };
    case "NullLiteral":
      return { t: "null", value: null };
    case "UnaryExpression": {
      const a = unwrap(node.argument);
      if ((node.operator === "-" || node.operator === "+") && a && a.type === "NumericLiteral") {
        return { t: "number", value: node.operator === "-" ? -a.value : a.value };
      }
      return { t: "other" };
    }
    case "TemplateLiteral": {
      if (node.expressions.length > 0) return { t: "template" };
      const cooked = node.quasis[0].value.cooked;
      return typeof cooked === "string" ? { t: "string", value: cooked } : { t: "other" };
    }
    case "BinaryExpression": {
      const texty = (x) => ["string", "template", "concatenation"].includes(classify(x).t);
      return node.operator === "+" && (texty(node.left) || texty(node.right)) ? { t: "concatenation" } : { t: "other" };
    }
    case "ObjectExpression":
      return { t: "object", node };
    case "ArrayExpression":
      return { t: "array" };
    case "ArrowFunctionExpression":
    case "FunctionExpression":
      return { t: "function" };
    case "Identifier":
      return { t: "identifier" };
    case "MemberExpression":
    case "OptionalMemberExpression":
      return { t: "member" };
    case "CallExpression":
    case "OptionalCallExpression":
      return { t: "call" };
    default:
      return { t: "other" };
  }
}

const KINDS = new Set(["string", "number", "boolean", "null", "template", "concatenation", "object", "array", "function",
  "identifier", "member", "call"]);
const LITERAL_TYPES = new Set(["string", "number", "boolean", "null"]);

// The key an object property is written with, or null when it is computed from an expression (unknown).
function keyName(p) {
  const k = p.key;
  if (!k) return null;
  if (!p.computed && k.type === "Identifier") return k.name;
  if (k.type === "StringLiteral") return k.value;
  if (k.type === "NumericLiteral" || k.type === "BigIntLiteral") return String(k.value);
  if (p.computed && k.type === "TemplateLiteral" && k.expressions.length === 0) return k.quasis[0].value.cooked ?? null;
  return null;
}

// What a property's value is: a node, or null when a getter or setter makes it unknown.
const valueOf = (p) => {
  if (p.type === "ObjectMethod") return p.kind === "method" ? { type: "FunctionExpression" } : null;
  return p.value;
};

// The last definition of the names in an object and whether a later spread or computed key may override it.
function definition(properties, names) {
  let found = null;
  let overridden = false;
  for (const p of properties) {
    if (p.type !== "ObjectProperty" && p.type !== "ObjectMethod") {
      overridden = true;
      continue;
    }
    const key = keyName(p);
    if (key === null) overridden = true;
    else if (names.has(key)) {
      found = p;
      overridden = false;
    }
  }
  return { found, overridden };
}

// One condition of an object's property: {name: [names], present?, is?}.
function propCondition(spec, t, depth) {
  shape(spec, "a property condition", ["name"], ["present", "is"]);
  const set = names(spec.name, t);
  const present = "present" in spec ? flag(spec.present, "present") : true;
  if (!present && "is" in spec) throw new ValueError("a property that must be absent has no value to match");
  const is = "is" in spec ? compile(spec.is, t, depth + 1) : null;
  return (properties) => {
    const { found, overridden } = definition(properties, set);
    if (!found) return overridden ? null : !present;
    if (!present) return false;
    if (!is) return true;
    const value = valueOf(found);
    return overridden || value === null ? null : is(value);
  };
}

// A value matcher: (expression node) -> true, false or null.
function compile(v, t, depth) {
  if (depth > MAX_DEPTH) throw new ValueError("values nested deeper than " + MAX_DEPTH);
  if (!v || typeof v !== "object" || Array.isArray(v) || Object.keys(v).length !== 1) throw new ValueError("a value matcher has exactly one field");
  const [op, arg] = Object.entries(v)[0];
  switch (op) {
    case "literal": {
      const all = list(arg, "literal", (l) => {
        if (typeof l === "string") return text(l, "a literal");
        if ((typeof l === "number" && Number.isFinite(l)) || typeof l === "boolean" || l === null) return l;
        throw new ValueError("a literal is a string, a number, true, false or null");
      });
      count(t, all.length);
      return (node) => {
        const c = classify(node);
        return LITERAL_TYPES.has(c.t) && all.some((l) => l === c.value && (l === null ? c.t === "null" : typeof l === c.t));
      };
    }
    case "kind": {
      if (!KINDS.has(arg)) throw new ValueError("unknown kind");
      return (node) => classify(node).t === arg;
    }
    case "object": {
      shape(arg, "an object matcher", ["props"]);
      const conditions = list(arg.props, "props", (s) => propCondition(s, t, depth));
      return (node) => {
        const c = classify(node);
        return c.t === "object" ? and3(conditions.map((cond) => cond(c.node.properties))) : false;
      };
    }
    case "not": {
      const inner = compile(arg, t, depth + 1);
      return (node) => not3(inner(node));
    }
    case "any": {
      const parts = list(arg, "any", (x) => compile(x, t, depth + 1));
      return (node) => or3(parts.map((p) => p(node)));
    }
    default:
      throw new ValueError("unknown value matcher " + op);
  }
}

export const value = (v, t) => compile(v, t, 1);

// The value of a JSX attribute as an expression: no value is true, {x} is x, "x" is a string.
export function jsxValue(attribute) {
  const v = attribute.value;
  if (!v) return { type: "BooleanLiteral", value: true };
  if (v.type === "JSXExpressionContainer") return v.expression;
  return v;
}

// A JSX element's named attributes against `is`: the last attribute of each name decides, a spread after it may
// override it (unknown), and with none named a spread may hold one (unknown). `named` are the attributes the rule's
// name and kind select; one overridden by a later attribute of its name is not compared.
const elements = new WeakMap(); // one pass per element, not per attribute: an element with n attributes costs O(n)
export function jsxIs(attributes, named, is, nameOf) {
  if (!elements.has(attributes)) {
    const at = new Map();
    const last = new Map();
    let spread = -1;
    attributes.forEach((a, i) => {
      at.set(a, i);
      if (a.type === "JSXSpreadAttribute") spread = i;
      else last.set(nameOf(a), i);
    });
    elements.set(attributes, { at, last, spread });
  }
  const { at, last, spread } = elements.get(attributes);
  if (named.length === 0) return spread === -1 ? false : null;
  return or3(named.map((x) => {
    const i = at.get(x);
    if (last.get(nameOf(x)) !== i) return false;
    return i < spread ? null : is(jsxValue(x));
  }));
}

// Conditions on a call's arguments: (call node) -> true, false or null.
export function args(spec, t) {
  const conditions = list(spec, "args", (g) => {
    shape(g, "an argument condition", [], ["index", "present", "is"]);
    const index = "index" in g ? g.index : null;
    if (index !== null && !(Number.isInteger(index) && index >= 0 && index <= MAX_INDEX)) throw new ValueError("an argument index is 0 to " + MAX_INDEX);
    const present = "present" in g ? flag(g.present, "present") : true;
    if (!present && (index === null || "is" in g)) throw new ValueError("an absent argument needs an index and no value");
    if (index === null && !("is" in g)) throw new ValueError("an argument condition needs an index or a value");
    const is = "is" in g ? compile(g.is, t, 1) : null;
    return (list) => {
      const spread = list.findIndex((a) => a.type === "SpreadElement");
      const before = spread === -1 ? list : list.slice(0, spread);
      if (index === null) return or3([...before.map(is), ...(spread === -1 ? [] : [null])]);
      if (spread !== -1 && index >= spread) return null;
      if (index >= list.length) return !present;
      return present ? (is ? is(list[index]) : true) : false;
    };
  });
  return (node) => and3(conditions.map((c) => c(node.arguments)));
}

// A node matcher on an object property: {name: [names], is?: V}; (node, parent) -> true, false or null.
export function property(spec, t) {
  shape(spec, "a property matcher", ["name"], ["is"]);
  const set = names(spec.name, t);
  const is = "is" in spec ? compile(spec.is, t, 1) : null;
  const objects = new WeakMap(); // one pass per object, not per property: an object with n keys costs O(n)
  return (n, p) => {
    if ((n.type !== "ObjectProperty" && n.type !== "ObjectMethod") || !p || p.type !== "ObjectExpression") return false;
    const key = keyName(n);
    if (key === null || !set.has(key)) return false;
    if (!is) return true;
    if (!objects.has(p)) objects.set(p, definition(p.properties, set));
    const last = objects.get(p);
    const value = valueOf(n);
    if (last.found !== n) return false; // a later property of its name overrides it
    return last.overridden || value === null ? null : is(value);
  };
}
