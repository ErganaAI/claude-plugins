// The class tokens of the pattern engine (DR-0462.D1, engine 2): what a rule may say about the classes of a JSX
// element, and the element relations Tailwind's variants depend on. pattern-engine.mjs compiles a jsx matcher's
// `classes`, `parent`, `earlier` and `later` with compile(); lib/tailwind4.mjs shares splitToken().
//
//   C  {token: T, present?: bool}             the element has (or, present false, lacks) a token T matches
//   T  {utility?: [name], variants?: "none" | "any" | {some: [name]} | {exactly: [name]}, important?: bool}
//   R  {classes: [C], present?: bool}         parent: the element's parent element; earlier / later: one of its
//                                             siblings before / after it. A relation holds only classes (one level).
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

/** The class tokens of a JSX opening element, split. */
function elementTokens(opening, tick) {
  const out = [];
  for (const a of opening.attributes) {
    if (!isClassAttr(a) || !a.value) continue;
    classValue(a.value.type === "JSXExpressionContainer" ? a.value.expression : a.value, out, tick);
  }
  return out.map((t) => (tick(), splitToken(t)));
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

function tokenTest(t) {
  const utility = t.utility ? new Set(t.utility) : null;
  const v = t.variants;
  const some = v && typeof v === "object" && v.some ? new Set(v.some) : null;
  const exactly = v && typeof v === "object" && v.exactly ? v.exactly : null;
  return (tok) => {
    if (utility && !utility.has(tok.utility)) return false;
    if ("important" in t && tok.important !== t.important) return false;
    if (v === "none" && tok.variants.length) return false;
    if (v === "any" && !tok.variants.length) return false;
    if (some && !tok.variants.some((x) => some.has(x))) return false;
    if (exactly && (tok.variants.length !== exactly.length || tok.variants.some((x, i) => x !== exactly[i]))) return false;
    return true;
  };
}

function classesTest(list, tick) {
  const conds = list.map((c) => ({ test: tokenTest(c.token), present: c.present !== false }));
  return (e) => {
    charge(conds.length * e.tokens.length, tick);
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
  return parts.length ? (e) => parts.every((p) => p(e)) : null;
}
