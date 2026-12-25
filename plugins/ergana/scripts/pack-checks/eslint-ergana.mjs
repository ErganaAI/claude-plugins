// The React, TypeScript and RGAA packs' `ergana/*` rules (DR-0402.D1): upstream rules wrapped to report only where the
// packs' items do. pack-checks/eslint-run.mjs adds them on top of the project's own config when a check's rule_filter
// names one, and the server's bench configs import this same module, so the bench measures what ships:
//
//   import { erganaPlugin } from ".../pack-checks/eslint-ergana.mjs";
//   const ergana = erganaPlugin({ reactHooks, eslintReact, builtinRules, typescriptEslint, typeChecked, jsxA11y });
//   // then plugins: { ergana }
//
// It imports nothing: the caller passes eslint-plugin-react-hooks, @eslint-react/eslint-plugin, ESLint's builtinRules
// (eslint/use-at-your-own-risk), @typescript-eslint/eslint-plugin and eslint-plugin-jsx-a11y, the project's own.
// ergana/button-has-associated-label reads 5 levels deep (control-has-associated-label's depth) unless its options say
// otherwise. unbound-method-outside-expect and no-non-null-assertion-on-values read types: each is built only when
// typeChecked says the files it runs on have a typed config (parserOptions.projectService or project). A wrapper whose
// upstream rule is absent (a plugin not given, an older version without that rule, no type information) is left out of
// the plugin, so its id is unknown and the check that names it reports it as not run, never as passed.

// Some rules fire on more than their items cover, so each is wrapped to report only there (a
// rule's own options cannot). The wrapper holds a rule's reports until the whole file is read,
// so `keep` can look at the reported node and its parents, and keeps every other behaviour.
const narrow = (rule, keep) => ({
  ...rule,
  create: (context) => {
    const held = [];
    const listeners = rule.create(
      Object.create(context, { report: { value: (d) => held.push(d) } }),
    );
    const exit = listeners["Program:exit"];
    return {
      ...listeners,
      "Program:exit"(node) {
        exit?.(node);
        for (const d of held) if (keep(d, context)) context.report(d);
      },
    };
  },
});
// The node a report points at: its own, or the innermost one at its start.
const nodeOf = (d, context) =>
  d.node ??
  context.sourceCode.getNodeByRangeIndex(context.sourceCode.getIndexFromLoc(d.loc.start ?? d.loc));
const functionOf = (node) => {
  for (let n = node?.parent; n; n = n.parent) if (/Function/.test(n.type)) return n;
  return null;
};
// A component or a Hook: named like one, or the function given to memo() or forwardRef().
const isComponentOrHook = (fn) => {
  const name = fn.id?.name ?? (fn.parent?.type === "VariableDeclarator" ? fn.parent.id.name : "");
  if (/^(use[A-Z0-9]|[A-Z])/.test(name ?? "")) return true;
  const callee = fn.parent?.type === "CallExpression" ? fn.parent.callee : null;
  const called = callee?.property?.name ?? callee?.name;
  return called === "memo" || called === "forwardRef";
};
// The name a call goes through, by exact match: useQuery or obj.useQuery.
const callName = (node) => {
  if (node?.type !== "CallExpression") return null;
  const callee = node.callee;
  if (callee?.type === "Identifier") return callee.name;
  return callee?.type === "MemberExpression" && !callee.computed && callee.property?.type === "Identifier"
    ? callee.property.name
    : null;
};
// A name in a closed list, matched exactly: never a prefix or substring.
const listed = (list, name) => typeof name === "string" && list.includes(name);
// Every AST node under node, its parent link skipped.
const eachNode = (node, fn) => {
  if (!node || typeof node !== "object") return;
  if (Array.isArray(node)) {
    for (const child of node) eachNode(child, fn);
    return;
  }
  if (!node.type) return;
  fn(node);
  for (const [k, v] of Object.entries(node)) if (k !== "parent") eachNode(v, fn);
};
// The variable an identifier refers to, walking outwards through its scopes.
const variableOf = (context, node) => {
  for (let scope = context.sourceCode.getScope(node); scope; scope = scope.upper) {
    const variable = scope.set.get(node.name);
    if (variable) return variable;
  }
  return null;
};
// Whether code under node reads the subscribed identifier itself: never a property name, and only
// an identifier that resolves to the same variable.
const mentions = (context, node, id) => {
  const variable = variableOf(context, id);
  let found = false;
  eachNode(node, (n) => {
    if (found || n.type !== "Identifier" || n.name !== id.name) return;
    const parent = n.parent;
    if (parent?.type === "MemberExpression" && parent.property === n && !parent.computed) return;
    if (parent?.type === "Property" && parent.key === n && !parent.computed) return;
    if (variable && variableOf(context, n) !== variable) return;
    found = true;
  });
  return found;
};
// Whether the component or Hook around an Effect returns the setter as a value (never inside JSX).
const returnedSetter = (effect, name) => {
  const owner = functionOf(effect);
  if (!owner) return false;
  let found = false;
  const scan = (node) => {
    if (found || !node || typeof node !== "object" || /^JSX/.test(node.type ?? "")) return;
    if (Array.isArray(node)) return node.forEach(scan);
    if (node.type === "Identifier" && node.name === name) found = true;
    else for (const [k, v] of Object.entries(node)) if (k !== "parent") scan(v);
  };
  eachNode(owner.body, (n) => {
    // A return inside a nested function (the Effect's own cleanup) is not the owner's return.
    if (n.type === "ReturnStatement" && functionOf(n) === owner) scan(n.argument);
  });
  return found;
};
// Method names that subscribe to an external event source, and Hooks returning async external data.
const SUBSCRIBES = ["on", "addEventListener", "subscribe", "addListener"];
// Form controls whose typed text is lost when their rows shift.
const FORM_CONTROLS = ["input", "textarea", "select"];
// An element that holds a form control or a component (capitalised or member tag) at any depth.
const holdsState = (element) => {
  let found = false;
  eachNode(element, (n) => {
    if (n.type !== "JSXOpeningElement") return;
    const t = n.name?.type === "JSXIdentifier" ? n.name.name : null;
    if (t === null || listed(FORM_CONTROLS, t) || /^[A-Z]/.test(t)) found = true;
  });
  return found;
};
// A state setter or dispatch: the second name of a useState or useReducer pair.
const isSetter = (context, callee) => {
  if (callee?.type !== "Identifier") return false;
  const def = variableOf(context, callee)?.defs?.[0]?.node;
  return (
    def?.type === "VariableDeclarator" &&
    def.id.type === "ArrayPattern" &&
    def.id.elements[1]?.type === "Identifier" &&
    def.id.elements[1].name === callee.name &&
    listed(["useState", "useReducer"], callName(def.init))
  );
};
// Whether an Effect does more than compute and set state: a call of its own whose result it drops
// (http.setUrl(url), setTimeout(...), console.log(...)), a subscription aside (weighed below by
// what the set reads), or a set state inside a function it hands on (a frame, a timer, a promise,
// an event), its returned cleanup aside.
const doesMoreThanSetState = (context, effect) => {
  let more = false;
  eachNode(effect.body, (n) => {
    if (more) return;
    if (/Function/.test(n.type)) {
      if (n.parent?.type === "ReturnStatement" && functionOf(n.parent) === effect) return;
      eachNode(n.body, (m) => {
        if (m.type === "CallExpression" && isSetter(context, m.callee)) more = true;
      });
      return;
    }
    if (n.type !== "ExpressionStatement" || functionOf(n) !== effect) return;
    let call = n.expression;
    while (call && /^(ChainExpression|AwaitExpression|UnaryExpression)$/.test(call.type))
      call = call.expression ?? call.argument;
    if (call?.type !== "CallExpression" || isSetter(context, call.callee)) return;
    if (call.callee.type === "MemberExpression" && listed(SUBSCRIBES, call.callee.property?.name)) return;
    more = true;
  });
  return more;
};
// A query Hook's fields that say its request failed.
const QUERY_ERRORS = ["isError", "error", "isLoadingError", "isRefetchError", "failureReason"];
const ASYNC_HOOKS = ["useQuery", "useSuspenseQuery", "useInfiniteQuery", "useSession", "useSWR", "useFetch"];
// react-hooks/hooks reports two things: Hooks used as values or changed at runtime (its items),
// and Hooks called conditionally or below the top level (hooks-top-level's, beside rules-of-hooks).
const hookOrder = /^Error: Hooks must (always be called in a consistent order|be called at the top level)/;
// A list made from a length (Array.from({ length: 5 }), [...Array(3)]) holds no data to key by.
const madeFromLength = /^(\[\s*\.\.\.\s*)?(new\s+)?Array(\.from)?\(\s*(\{\s*length\b|[\w.]+\s*\))/;
// A JSX attribute that only styles an element: a value read there is no item's data.
const STYLE_ATTRS = ["style", "className"];
// A property naming an item's own identity, read beside the index in a composite key.
const idProperty = /^(id|key|uuid|slug|handle|_id)$|Id$/;
// The callback's parameters, item first and index second.
const paramsOf = (context, fn) =>
  context.sourceCode.getDeclaredVariables(fn).filter((v) => v.defs.some((def) => def.type === "Parameter"));
// An expression without its `as const`, casts, `!` and optional chain.
const TRANSPARENT = /^(TS(As|Satisfies|NonNull)Expression|TSTypeAssertion|ChainExpression)$/;
const bare = (node) => {
  let n = node;
  while (n && TRANSPARENT.test(n.type)) n = n.expression;
  return n;
};
// The const a name refers to, with its bare initialiser.
const constInit = (context, id) => {
  const variable = variableOf(context, id);
  const def = variable?.defs?.[0];
  if (def?.type !== "Variable" || def.parent?.kind !== "const") return null;
  const init = bare(def.node.init);
  return init ? { init, variable, def } : null;
};
// Answers once per variable, with `none` while its own answer is being worked out: a const that reads
// itself (const a = [...a], as a file saved mid-edit may hold) proves nothing and never loops.
const oncePerVariable = (answer, none) => {
  const known = new WeakMap();
  return (context, found) => {
    if (!known.has(found.variable)) {
      known.set(found.variable, none);
      known.set(found.variable, answer(context, found));
    }
    return known.get(found.variable);
  };
};
const atModule = (variable) => ["module", "global"].includes(variable.scope.type);
// A value that is the same on every render: literals, functions, names imported or declared const at
// module level, and arrays, objects, templates and operators of those.
const constantConst = oncePerVariable((context, found) => constantValue(context, found.init), false);
const constantValue = (context, node) => {
  const n = bare(node);
  const constant = (child) => constantValue(context, child);
  switch (n?.type) {
    case "Literal":
    case "ArrowFunctionExpression":
    case "FunctionExpression":
      return true;
    case "TemplateLiteral":
      return n.expressions.every(constant);
    case "UnaryExpression":
      return constant(n.argument);
    case "BinaryExpression":
      return constant(n.left) && constant(n.right);
    case "ArrayExpression":
      return n.elements.every(constant);
    case "ObjectExpression":
      return n.properties.every((p) => p.type === "Property" && !p.computed && constant(p.value));
    case "Identifier": {
      if (variableOf(context, n)?.defs?.[0]?.type === "ImportBinding") return true;
      const found = constInit(context, n);
      return !!found && (atModule(found.variable) || (found.def.node.id === found.def.name && constantConst(context, found)));
    }
    default:
      return false;
  }
};
// A string whose text is written in this file.
const constantTextConst = oncePerVariable((context, found) => constantText(context, found.init), false);
const constantText = (context, node) => {
  const n = bare(node);
  if (n?.type === "Literal") return typeof n.value === "string";
  if (n?.type === "TemplateLiteral") return constantValue(context, n);
  if (n?.type === "BinaryExpression" && n.operator === "+")
    return constantValue(context, n) && (constantText(context, n.left) || constantText(context, n.right));
  if (n?.type !== "Identifier") return false;
  const found = constInit(context, n);
  return !!found && found.def.node.id === found.def.name && constantTextConst(context, found);
};
// An array literal of literals (or of such arrays): data that never changes.
const literalArray = (node) =>
  node?.type === "ArrayExpression" &&
  node.elements.every(
    (e) =>
      e?.type === "Literal" ||
      (e?.type === "TemplateLiteral" && e.expressions.length === 0) ||
      literalArray(e),
  );
const MUTATORS = ["push", "pop", "shift", "unshift", "splice", "sort", "reverse", "fill", "copyWithin"];
// Whether an expression is assigned to (alone or by destructuring), incremented or deleted.
const written = (node) => {
  let target = node;
  while (TRANSPARENT.test(target.parent?.type)) target = target.parent;
  const p = target.parent;
  return (
    (/^(AssignmentExpression|AssignmentPattern|ForOfStatement|ForInStatement)$/.test(p?.type) && p.left === target) ||
    /^(ArrayPattern|RestElement)$/.test(p?.type) ||
    (p?.type === "Property" && p.parent.type === "ObjectPattern") ||
    p?.type === "UpdateExpression" ||
    (p?.type === "UnaryExpression" && p.operator === "delete")
  );
};
const keyName = (p) => (p.type !== "Property" || p.computed ? null : (p.key.name ?? String(p.key.value)));
// The value an object literal gives a field, undefined when a spread or a computed key may set it.
const fieldOf = (object, name) =>
  object?.type === "ObjectExpression" && object.properties.every((p) => keyName(p) !== null)
    ? bare(object.properties.findLast((p) => keyName(p) === name)?.value)
    : undefined;
// Whether one use of a list only reads it. `path` leads from the list to the nested one that must not
// change either: the field that holds it in each item, or null when the item is that list. A use that
// hands the list over (an argument, a prop, a return value, another name) may change it.
const onlyRead = (context, node, path) => {
  let use = node;
  while (TRANSPARENT.test(use.parent?.type)) use = use.parent;
  const p = use.parent;
  if (p?.type === "TSTypeQuery") return true;
  if (p?.type === "SpreadElement" || (p?.type === "ForOfStatement" && p.right === use)) return path.length === 0;
  if (p?.type !== "MemberExpression" || p.object !== use || written(p)) return false;
  const name = p.computed ? null : p.property.name;
  if (listed(MUTATORS, name) || (name === null && p.parent.type === "CallExpression" && p.parent.callee === p)) return false;
  if (name === "length") return true;
  const call = p.parent;
  const fn = call?.type === "CallExpression" && call.callee === p ? call.arguments[0] : null;
  // A callback's third parameter is the list itself.
  if (listed(["map", "forEach"], name) && fn?.params?.length > 2) return false;
  if (path.length === 0) return true;
  if (!listed(["map", "forEach"], name) || !/Function/.test(fn?.type ?? "")) return false;
  if (fn.params.length === 0) return true;
  if (fn.params[0].type !== "Identifier" || fn.params[0].name === "this") return false;
  const [field, ...rest] = path;
  return variableOf(context, fn.params[0], fn).references.every(({ identifier }) => {
    if (field === null) return onlyRead(context, identifier, rest);
    const read = identifier.parent;
    if (read?.type !== "MemberExpression" || read.object !== identifier || read.computed || written(read)) return false;
    return read.property.name !== field || onlyRead(context, read, rest);
  });
};
// A map() callback that gives each part of a text as another text: (line) => line.trim().
const TEXT_METHODS = ["trim", "trimStart", "trimEnd", "slice", "toLowerCase", "toUpperCase", "replace", "replaceAll"];
const textOfPart = (context, fn) => {
  if (fn?.type !== "ArrowFunctionExpression" || fn.params[0]?.type !== "Identifier") return false;
  let n = bare(fn.body);
  while (
    n?.type === "CallExpression" &&
    n.callee.type === "MemberExpression" &&
    !n.callee.computed &&
    listed(TEXT_METHODS, n.callee.property.name) &&
    n.arguments.every((a) => constantValue(context, a))
  )
    n = bare(n.callee.object);
  return n?.type === "Identifier" && n.name === fn.params[0].name;
};
// The constant list an expression reads, or null when the code does not prove one. `arrays` are the
// literals it may be (one per outer item for a nested list), or null for the parts of a constant text;
// `variable` is the const that holds it and `path` the way from there to the list (onlyRead).
const listOfConst = oncePerVariable((context, { init, variable, def }) => {
  // const [first, ...rest] = list: rest holds the list's own order.
  const rest = def.name.parent;
  const isRest = rest?.type === "RestElement" && rest.parent === def.node.id && rest.parent.type === "ArrayPattern";
  if ((def.node.id !== def.name && !isRest) || init.type === "Identifier") return null;
  // A module's list is made once, whatever its items read.
  const once = atModule(variable) && init.type === "ArrayExpression" && !isRest;
  const list =
    once && !init.elements.some((e) => e?.type === "SpreadElement") ? { arrays: [init], path: [] } : listOf(context, init);
  return list && !list.variable ? { ...list, variable } : null;
}, null);
const listOf = (context, node) => {
  const n = bare(node);
  if (n?.type === "ArrayExpression") {
    if (n.elements.length !== 1 || n.elements[0]?.type !== "SpreadElement")
      return constantValue(context, n) ? { arrays: [n], path: [] } : null;
    // A spread copies a list, or the characters of a row of a constant matrix of strings.
    const copied = bare(n.elements[0].argument);
    return listOf(context, copied) ?? rowsOf(context, copied, (e) => (constantText(context, e) ? null : undefined), []);
  }
  if (n?.type === "CallExpression" && n.callee.type === "MemberExpression" && !n.callee.computed) {
    const { object, property } = n.callee;
    if (property.name === "split")
      return constantText(context, object) && n.arguments.every((a) => constantValue(context, a))
        ? { arrays: null, path: [] }
        : null;
    if (property.name !== "map" || !textOfPart(context, n.arguments[0])) return null;
    const parts = listOf(context, object);
    return parts?.arrays === null ? parts : null;
  }
  if (n?.type === "MemberExpression" && !n.computed) {
    const field = n.property.name;
    return rowsOf(context, bare(n.object), (e) => fieldOf(bare(e), field), [field]);
  }
  if (n?.type !== "Identifier") return null;
  const found = constInit(context, n);
  if (!found) return rowsOf(context, n, bare, [null]);
  return listOfConst(context, found);
};
// The list each item of an outer constant list holds, item being the parameter of its map(): `pick`
// gives it from an item's node, an array literal (null for a constant text, undefined when unknown).
const rowsOf = (context, item, pick, step) => {
  const param = item?.type === "Identifier" ? variableOf(context, item) : null;
  const def = param?.defs?.[0];
  if (def?.type !== "Parameter" || def.node.params[0] !== def.name || param.references.some((r) => r.isWrite())) return null;
  const call = def.node.parent;
  if (
    call?.type !== "CallExpression" ||
    call.arguments[0] !== def.node ||
    call.callee.type !== "MemberExpression" ||
    call.callee.property?.name !== "map"
  )
    return null;
  const outer = listOf(context, call.callee.object);
  if (!outer?.arrays || !outer.variable) return null;
  const rows = outer.arrays.flatMap((a) => a.elements.map((e) => (e ? pick(e) : undefined)));
  if (rows.length > 0 && rows.every((r) => r === null)) return { ...outer, arrays: null };
  return rows.every((r) => r?.type === "ArrayExpression" && !r.elements.some((e) => e?.type === "SpreadElement"))
    ? { ...outer, arrays: rows, path: [...outer.path, ...step] }
    : null;
};
// Fields that name an item when no two items share their value: an address or an option's value.
const ADDRESSES = ["href", "url", "to", "path", "link", "src", "value"];
// Whether a list's items carry nothing to key by: literals, or objects with no id and no address of their
// own. Items the file does not spell out (a call, a name, a spread) may carry one.
const noIdToTake = (context, array) => {
  if (literalArray(array)) return true;
  const items = array.elements.map(bare);
  if (items.every((e) => e?.type !== "ObjectExpression"))
    return items.every((e) => constantText(context, e) || (e?.type === "ArrayExpression" && noIdToTake(context, e)));
  if (!items.every((e) => e?.type === "ObjectExpression" && e.properties.every((p) => keyName(p) !== null))) return false;
  if (items.some((e) => e.properties.some((p) => idProperty.test(keyName(p)) || /ID$/.test(keyName(p))))) return false;
  return !ADDRESSES.some((name) => {
    const values = items.map((e) => fieldOf(e, name));
    if (values.includes(undefined)) return false;
    const texts = values.filter((v) => v.type === "Literal").map((v) => v.value);
    return new Set(texts).size === texts.length;
  });
};
// A list nothing is ever inserted into, removed from or reordered, whose items have no id to take: a
// position always names the same item. Each step is proven from the code; what is not stays reported.
const constantList = (context, node) => {
  const list = listOf(context, node);
  if (!list || !(list.arrays ?? []).every((a) => noIdToTake(context, a))) return false;
  if (!list.variable) return true;
  // A module's list of plain literals, exported or handed over or not: only code that changes it counts.
  const own = bare(list.variable.defs[0].node.init);
  if (atModule(list.variable) && literalArray(own) && own.elements.length > 0)
    return !list.variable.references.some(({ identifier }) => {
      let use = identifier;
      while (TRANSPARENT.test(use.parent.type)) use = use.parent;
      const p = use.parent;
      return p.type === "MemberExpression" && p.object === use && (written(p) || listed(MUTATORS, p.property.name));
    });
  // An exported list is handed to every file that imports it.
  if (/^Export/.test(list.variable.defs[0].parent.parent.type)) return false;
  return list.variable.references.every((r) => r.init || onlyRead(context, r.identifier, list.path));
};
// Which arm of a conditional a placeholder sits in: the test compares a parameter of fn with a
// string, null or undefined (page === "ellipsis", day === null). Returns that arm's key and the
// parameter's variable, or null.
const placeholderArm = (context, test, fn) => {
  if (test?.type !== "BinaryExpression" || !["===", "==", "!==", "!="].includes(test.operator)) return null;
  const sentinel = (n) =>
    (n.type === "Literal" && (typeof n.value === "string" || n.value === null)) ||
    (n.type === "Identifier" && n.name === "undefined");
  const other = sentinel(test.left) ? test.right : sentinel(test.right) ? test.left : null;
  if (other?.type !== "Identifier") return null;
  const variable = paramsOf(context, fn).find((v) => v === variableOf(context, other));
  if (!variable) return null;
  return { arm: test.operator.startsWith("!") ? "alternate" : "consequent", variable };
};
const within = (node, ancestor) => {
  for (let n = node; n; n = n.parent) if (n === ancestor) return true;
  return false;
};
const EFFECTS = ["useEffect", "useLayoutEffect", "useInsertionEffect"];
const inEffect = (node) => {
  for (let fn = functionOf(node); fn; fn = functionOf(fn))
    if (fn.parent?.type === "CallExpression" && fn.parent.arguments[0] === fn && listed(EFFECTS, callName(fn.parent))) return true;
  return false;
};
// Whether an identifier is a state typed as a DOM element or nothing: useState<HTMLInputElement | null>(null).
// A name the file declares or imports itself (type HTMLBoxElement = {...}) is no DOM type.
const holdsElement = (context, id) => {
  const def = id?.type === "Identifier" ? variableOf(context, id)?.defs[0] : null;
  const pair = def?.node.type === "VariableDeclarator" && def.node.id.type === "ArrayPattern" ? def.node : null;
  if (pair?.id.elements[0] !== def?.name || callName(pair?.init) !== "useState") return false;
  const type = (pair.init.typeArguments ?? pair.init.typeParameters)?.params[0];
  const types = (type?.type === "TSUnionType" ? type.types : [type]).filter((t) => !/^TS(Null|Undefined)Keyword$/.test(t?.type));
  return (
    types.length > 0 &&
    types.every(
      (t) =>
        t?.type === "TSTypeReference" &&
        /^(HTML|SVG)(\w+)?Element$/.test(t.typeName.name ?? "") &&
        !variableOf(context, t.typeName)?.defs.length,
    )
  );
};
// Whether a function is handed to lodash's debounce with no options: it then runs from a timer, never at
// once. Options may ask for a first call at once (leading), and flush() runs a waiting call. In
// useRef(debounce(fn)).current the statement reads a ref itself, and this report is the only one on it.
const LODASH_DEBOUNCE = /^lodash(-es)?[./]debounce(\.js)?$/;
const debounced = (context, fn) => {
  const call = fn?.parent;
  if (call?.type !== "CallExpression" || call.arguments[0] !== fn || call.arguments.length > 2) return false;
  if (call.arguments[1]?.type === "SpreadElement") return false;
  for (let n = call.parent; n && !/Function|Statement/.test(n.type); n = n.parent)
    if (n.type === "MemberExpression" && n.property.name === "current") return false;
  const def = call.callee.type === "Identifier" ? variableOf(context, call.callee)?.defs[0] : null;
  if (def?.type !== "ImportBinding" || /\bflush\b/.test(context.sourceCode.text)) return false;
  // import debounce = require("lodash/debounce") has no source here: not proven.
  const from = def.parent?.source?.value;
  const name = def.node.type === "ImportSpecifier" ? `${from}/${def.node.imported.name}` : from;
  return def.node.type !== "ImportNamespaceSpecifier" && LODASH_DEBOUNCE.test(name);
};
const browserSource = /\b(localStorage|sessionStorage|document|window|navigator|matchMedia)\b/;
const noMemoOrCallback = /\b(?:React\.)?use(?:Memo|Callback|ImperativeHandle)\b/;

// A field read through names only: a.b, a?.b.c or this.a, never computed (a[i]), with no call in
// the chain (f().b, a.get()?.b), and never process.env.X.
const fieldOfNames = (node) => {
  let n = node?.type === "ChainExpression" ? node.expression : node;
  if (n?.type !== "MemberExpression" || n.computed) return false;
  const o = n.object;
  if (o.type === "MemberExpression" && !o.computed && o.object.type === "Identifier" &&
    o.object.name === "process" && o.property.name === "env") return false;
  while (n.type === "MemberExpression") {
    if (n.computed) return false;
    n = n.object;
  }
  return n.type === "Identifier" || n.type === "ThisExpression";
};

// A field a variant may lack: fieldOfNames, declared optional or holding undefined, or holding null
// where the project declares it (its own types are what the item asks to remodel). Not a field only
// a library declares null until set (a React ref's current, an event's currentTarget, an input's
// form), nor an index signature's lookup (an element's dataset). It reads types: names alone cannot
// tell those apart, so it runs only on files with a typed config.
const missingField = (node, context) => {
  const services = context.sourceCode.parserServices;
  if (!fieldOfNames(node) || !services?.program) return false;
  const n = node.type === "ChainExpression" ? node.expression : node;
  const symbol = services.getSymbolAtLocation(n.property);
  if (!symbol?.declarations?.length) return false;
  if (symbol.declarations.some((decl) => decl.questionToken)) return true;
  const program = services.program;
  const checker = program.getTypeChecker();
  const type = checker.getTypeOfSymbol(symbol);
  const base = checker.getBaseConstraintOfType(type) ?? type;
  const parts = base.isUnion() ? base.types : [base];
  if (parts.includes(checker.getUndefinedType?.())) return true;
  const own = symbol.declarations.some((decl) => {
    const file = decl.getSourceFile();
    return !program.isSourceFileDefaultLibrary(file) && !file.fileName.includes("/node_modules/");
  });
  return own && parts.includes(checker.getNullType?.());
};

// The method unbound-method reports (a.m, or m in const { m } = a) is a class's own (declared or
// expression), never one an interface, a props type or an object literal declares.
const classMethod = (node, context) => {
  const services = context.sourceCode.parserServices;
  const checker = services.program.getTypeChecker();
  let symbols;
  if (node.type === "MemberExpression") symbols = [services.getSymbolAtLocation(node.property)];
  else {
    const type = services.getTypeAtLocation(node.parent.parent);
    symbols = (type.isUnion() ? type.types : [type]).map((t) => t.getProperty(node.name));
  }
  return symbols.some((s) => s?.declarations?.some((decl) => {
    const owner = decl.parent.symbol; // the class, interface, type literal or object literal declaring it
    return !!owner && checker.getDeclaredTypeOfSymbol(owner).isClass();
  }));
};

// The uses of a method that cannot lose its this (safeUse), each proven from the code or its types: a
// use none of them proves is reported.

// What a name refers to, through its imports.
const ALIAS = 2097152; // TypeScript's SymbolFlags.Alias
const symbolOf = (node, context) => {
  const services = context.sourceCode.parserServices;
  const symbol = services.getSymbolAtLocation(node);
  return symbol && symbol.flags & ALIAS ? services.program.getTypeChecker().getAliasedSymbol(symbol) : symbol;
};
// A file's tree and scopes: this file's own, or another file of the program read with the same
// parser, its nodes linked to their parents as ESLint links this file's. Null when it cannot be read.
const parsed = new WeakMap();
const treeOf = (file, context) => {
  if (file === context.sourceCode.parserServices.program.getSourceFile(context.filename)) return context.sourceCode;
  if (!parsed.has(file)) {
    let tree = null;
    try {
      tree = context.languageOptions.parser.parseForESLint(file.text, {
        filePath: file.fileName, range: true, loc: true, sourceType: "module",
        ecmaFeatures: { jsx: /x$/.test(file.fileName) },
      });
      eachNode(tree.ast, (n) => {
        for (const [k, v] of Object.entries(n)) {
          if (k !== "parent") for (const child of [v].flat()) if (child?.type) child.parent = n;
        }
      });
    } catch {
      tree = null; // a syntax this parser refuses: nothing is proven, so the alert stays
    }
    parsed.set(file, tree);
  }
  return parsed.get(file);
};
// The declarations a tree holds, walked once however many uses ask for them.
const DECLARATIONS = ["FunctionDeclaration", "VariableDeclarator", "MethodDefinition"];
const declarationsIn = new WeakMap();
const declarationsOf = (ast) => {
  if (!declarationsIn.has(ast)) {
    const found = [];
    eachNode(ast, (n) => {
      if (listed(DECLARATIONS, n.type)) found.push(n);
    });
    declarationsIn.set(ast, found);
  }
  return declarationsIn.get(ast);
};
// The nodes of these types that write a symbol's declarations, each with its file's scopes.
const declaredAs = (symbol, types, context) =>
  (symbol?.declarations ?? []).flatMap((decl) => {
    const file = decl.getSourceFile();
    const tree = file.isDeclarationFile ? null : treeOf(file, context);
    const node = tree && declarationsOf(tree.ast).findLast((n) => listed(types, n.type) && n.range[1] === decl.getEnd());
    return node ? [{ node, scopes: tree.scopeManager }] : [];
  });
// The outermost node with the same value: through a?.b, x!, and a type assertion.
const SAME_VALUE = ["ChainExpression", "TSNonNullExpression", "TSAsExpression", "TSTypeAssertion", "TSSatisfiesExpression"];
const sameValue = (node) => {
  let n = node;
  while (listed(SAME_VALUE, n.parent?.type)) n = n.parent;
  return n;
};
// A value read for its type, its truth or its identity only.
const onlyProbed = (node) => {
  const n = sameValue(node);
  const p = n.parent;
  switch (p?.type) {
    case "UnaryExpression":
      return listed(["typeof", "!", "void"], p.operator);
    case "BinaryExpression":
      return listed(["===", "!==", "==", "!="], p.operator) || (p.operator === "instanceof" && p.left === n);
    case "IfStatement":
    case "WhileStatement":
    case "DoWhileStatement":
    case "ForStatement":
      return p.test === n;
    case "ConditionalExpression":
      return p.test === n || onlyProbed(p);
    case "LogicalExpression": // a && b gives a only when a is falsy, so never a method
      return (p.operator === "&&" && p.left === n) || onlyProbed(p);
    case "TSTypeQuery":
    case "TSTypePredicate":
      return true;
  }
  return false;
};
// An argument of a function that only probes it: a declared function or a const one, whose code is read.
const givenToProbe = (node, context) => {
  const arg = sameValue(node);
  const call = arg.parent;
  const at = call?.type === "CallExpression" ? call.arguments.indexOf(arg) : -1;
  if (at < 0 || call.arguments.slice(0, at).some((a) => a.type === "SpreadElement")) return false;
  const name = call.callee.type === "MemberExpression" ? call.callee.property : call.callee;
  if (name.type !== "Identifier") return false;
  const symbol = symbolOf(name, context);
  return declaredAs(symbol, ["FunctionDeclaration", "VariableDeclarator"], context).some(({ node: decl, scopes }) => {
    const fn = decl.type === "FunctionDeclaration" ? decl : decl.parent.kind === "const" ? decl.init : null;
    if (!/Function/.test(fn?.type ?? "")) return false;
    const given = fn.params.filter((a) => a.name !== "this")[at];
    const param = given?.type === "AssignmentPattern" ? given.left : given;
    const variable = scopes.getDeclaredVariables(fn).find((v) => v.defs.some((d) => d.type === "Parameter" && d.name === param));
    return !!variable && !scopes.acquire(fn, true).set.get("arguments")?.references.length &&
      variable.references.every((r) => !r.isRead() || onlyProbed(r.identifier));
  });
};
// expect(...), a test's own.
const isExpect = (node) =>
  node?.type === "CallExpression" && node.callee.type === "Identifier" && node.callee.name === "expect";
// expect(x).toBe(m), .not.toEqual(m): a matcher that compares, declared to take any value, never a callback.
const compared = (node, context) => {
  const arg = sameValue(node);
  const call = arg.parent;
  const callee = call?.type === "CallExpression" && call.arguments[0] === arg ? call.callee : null;
  if (callee?.type !== "MemberExpression" || callee.computed ||
    !listed(["toBe", "toEqual", "toStrictEqual"], callee.property.name)) return false;
  let from = callee.object;
  while (from.type === "MemberExpression") from = from.object;
  if (!isExpect(from)) return false;
  const checker = context.sourceCode.parserServices.program.getTypeChecker();
  const declarations = symbolOf(callee.property, context)?.declarations ?? [];
  return declarations.length > 0 && declarations.every((decl) => {
    const param = (decl.parameters ?? decl.type?.parameters)?.[0];
    return !!param && !decl.body && !checker.getTypeAtLocation(param).getCallSignatures().length;
  });
};
// m.call(o), m.apply(o, args), m.bind(o): this is given.
const givenThis = (node) => {
  const n = sameValue(node);
  const member = n.parent;
  if (member?.type !== "MemberExpression" || member.object !== n || member.computed ||
    !listed(["call", "apply", "bind"], member.property.name)) return false;
  const [receiver] = member.parent.type === "CallExpression" && member.parent.callee === member ? member.parent.arguments : [];
  if (!receiver) return false;
  let value = receiver;
  while (/^TS/.test(value.type)) value = value.expression;
  return value.type !== "SpreadElement" && !(value.type === "Literal" && value.value === null) &&
    !(value.type === "Identifier" && value.name === "undefined") && value.type !== "UnaryExpression";
};
// A method saved in a local variable whose every read probes it, compares it, gives it its this, or
// puts it back under its name on the object it came from (a test's spy, a patched prototype).
const savedOnly = (node, context) => {
  const pattern = node.parent?.type === "Property" && node.parent.parent.type === "ObjectPattern" ? node.parent.parent : null;
  let holder, source;
  if (pattern) {
    const value = node.parent.value;
    holder = value.type === "AssignmentPattern" ? value.left : value;
    source = pattern.parent.type === "VariableDeclarator" ? pattern.parent.init : null;
  } else {
    const n = sameValue(node);
    const p = n.parent;
    if (p.type === "VariableDeclarator") holder = p.id;
    else if (p.type === "AssignmentExpression" && p.operator === "=" && p.right === n &&
      p.parent.type === "ExpressionStatement") holder = p.left;
    source = node.object;
  }
  if (holder?.type !== "Identifier") return false;
  const variable = variableOf(context, holder);
  if (!variable || variable.scope.type === "global" ||
    variable.defs.some((d) => d.parent?.parent?.type === "ExportNamedDeclaration")) return false;
  const name = node.type === "Identifier" ? node.name : node.computed ? null : node.property.name;
  const text = (n) => context.sourceCode.getText(n);
  const root = (n) => (n.type === "MemberExpression" ? root(n.object) : n);
  const putBack = (id) => {
    const p = id.parent;
    if (p.type !== "AssignmentExpression" || p.operator !== "=" || p.right !== id ||
      p.parent.type !== "ExpressionStatement") return false;
    const { left } = p;
    if (!source || left.type !== "MemberExpression" || left.computed || left.property.name !== name) return false;
    const from = root(source);
    const to = root(left.object);
    return text(left.object) === text(source) && from.type === "Identifier" && to.type === "Identifier" &&
      variableOf(context, from) === variableOf(context, to);
  };
  const reads = variable.references.filter((r) => r.isRead()).map((r) => r.identifier);
  return reads.length > 0 && reads.every((id) => onlyProbed(id) || givenToProbe(id, context) ||
    compared(id, context) || givenThis(id) || putBack(id));
};
// A static method taken from its class by name (never from a value that may hold a subclass), whose
// code reads neither this nor super.
const staticWithoutThis = (node, context) => {
  if (node.type !== "MemberExpression" || node.computed || node.object.type !== "Identifier") return false;
  const method = symbolOf(node.property, context);
  const owner = symbolOf(node.object, context);
  if (!method?.declarations?.every((decl) => owner?.declarations?.includes(decl.parent))) return false;
  return declaredAs(method, ["MethodDefinition"], context).some(({ node: decl }) => {
    if (!decl.static || decl.decorators?.length || !decl.value.body) return false;
    let reads = false;
    eachNode(decl.value, (n) => {
      if (n.type !== "ThisExpression" && n.type !== "Super" && !(n.type === "JSXIdentifier" && n.name === "this")) return;
      let fn = functionOf(n);
      while (fn?.type === "ArrowFunctionExpression") fn = functionOf(fn);
      if (fn === decl.value) reads = true;
    });
    return !reads;
  });
};
const safeUse = (node, context) =>
  givenToProbe(node, context) || compared(node, context) || savedOnly(node, context) || staticWithoutThis(node, context);

// A typescript-eslint rule a wrapper runs only where a typed config gives it types (eslint-run.mjs
// reads requiresTypeChecking), and leaves out without one, so its check is reported not run.
const typedOnly = (rule, typeChecked) => rule && typeChecked
  ? { ...rule, meta: { ...rule.meta, docs: { ...rule.meta?.docs, requiresTypeChecking: true } } }
  : undefined;

// The RGAA pack's jsx-a11y rules. An element whose content or label comes from elsewhere: a render
// prop (`render={<a href="#" />}`, `render={(p) => <a {...p} />}`), which the parent component
// fills, or a self-closing element that spreads its props, a wrapper whose children and htmlFor
// arrive through them.
const PASS_THROUGH = [
  "ArrowFunctionExpression",
  "FunctionExpression",
  "ReturnStatement",
  "BlockStatement",
  "JSXExpressionContainer",
  "ConditionalExpression",
  "LogicalExpression",
];
// The JSX attribute an element is given to, through functions, returns and conditions, or null.
const givenTo = (opening) => {
  let n = opening.parent?.parent;
  while (n && listed(PASS_THROUGH, n.type)) n = n.parent;
  return n?.type === "JSXAttribute" ? n : null;
};
const filledElsewhere = (opening) =>
  !!givenTo(opening) ||
  (opening.selfClosing && opening.attributes.some((a) => a.type === "JSXSpreadAttribute"));
// A label that holds a component (`<CheckboxField />`) may hold its field there.
const holdsComponent = (opening) => {
  const walk = (el) =>
    (el.children ?? []).some(
      (c) =>
        c.type === "JSXElement" &&
        (/^[A-Z]/.test(c.openingElement.name?.name ?? "") ||
          c.openingElement.name?.type === "JSXMemberExpression" ||
          walk(c)),
    );
  return walk(opening.parent);
};
// An image given to an icon slot (`customIcon={<img />}`), which criterion 1.2 (decorative images) judges.
const inIconSlot = (opening) => /icon/i.test(givenTo(opening)?.name?.name ?? "");
const attrValue = (opening, name) =>
  opening.attributes.find((a) => a.type === "JSXAttribute" && a.name?.name === name)?.value?.value;
const hasAttr = (opening, names) =>
  opening.attributes.some((a) => a.type === "JSXAttribute" && listed(names, a.name?.name));
// The element's type as jsx-a11y reads it: the project's settings may map a component to an element
// (components: { Button: "button" }) or name a prop that sets it (polymorphicPropName: "as").
const elementType = (opening, context) => {
  const settings = context.settings?.["jsx-a11y"] ?? {};
  let type = opening.name?.name;
  const as = settings.polymorphicPropName ? attrValue(opening, settings.polymorphicPropName) : undefined;
  if (typeof as === "string" && (!Array.isArray(settings.polymorphicAllowList) || settings.polymorphicAllowList.includes(type)))
    type = as;
  const map = settings.components;
  return map && typeof type === "string" && Object.hasOwn(map, type) ? map[type] : type;
};
// Criterion 11.9's buttons: a link's name is 6.2's anchor-has-content.
const isButton = (opening, context) => {
  const tag = elementType(opening, context);
  if (tag === "button" || attrValue(opening, "role") === "button") return true;
  return tag === "input" && listed(["button", "submit", "reset", "image"], attrValue(opening, "type"));
};
// 7.3's rules report elements the keyboard still works: a handler that only stops the event, a
// label or wrapper holding a focusable control (its own keyboard path), an option or menu item
// whose widget owns the keyboard, a named region given tabIndex 0 so the keyboard can scroll it.
const FOCUSABLE = ["button", "input", "select", "textarea"];
const OWNED_ROLES = ["option", "menuitem", "menuitemcheckbox", "menuitemradio", "treeitem", "gridcell", "tab"];
const isHandler = (a) => a.type === "JSXAttribute" && /^on[A-Z]/.test(a.name?.name ?? "");
// A handler that only stops the event or moves focus to another element (looking it up first):
// every call it makes is one of these, so the element's action is the target's own.
const FOCUS_CALLS = ["stopPropagation", "preventDefault", "focus", "closest", "querySelector", "getElementById"];
const onlyStops = (a) => {
  const fn = a.value?.expression;
  if (!listed(["ArrowFunctionExpression", "FunctionExpression"], fn?.type)) return false;
  const made = [];
  eachNode(fn.body, (n) => {
    if (n.type === "CallExpression") made.push(n.callee?.property?.name ?? n.callee?.name);
  });
  return made.length > 0 && made.every((name) => listed(FOCUS_CALLS, name));
};
const focusable = (opening) => {
  const tag = opening.name?.name ?? "";
  const tab = opening.attributes.find((a) => a.type === "JSXAttribute" && a.name?.name === "tabIndex");
  const tabValue = tab?.value?.expression?.value ?? tab?.value?.value;
  return listed(FOCUSABLE, tag) ||
    (tag === "a" && attrValue(opening, "href") !== undefined) || (tab && Number(tabValue) >= 0) ||
    hasAttr(opening, ["contentEditable"]);
};
const holdsFocusable = (opening) => {
  const walk = (el) => (el.children ?? []).some(
    (c) => c.type === "JSXElement" && (focusable(c.openingElement) || walk(c)),
  );
  return walk(opening.parent);
};
// Events no person triggers to act (a load, a scroll, a hover effect): no keyboard path is owed.
const NOT_ACTIONS = /^on(Load|Error|Scroll|Wheel|Touch(Move|Start|End)|Mouse(Enter|Leave|Over|Out|Move)|Animation|Transition)/;
// A key handler on an element given a tabIndex is its keyboard path.
const ownKeys = (opening, a) => /^onKey/.test(a.name.name) && hasAttr(opening, ["tabIndex"]);
// A wrapper whose children are mapped components (a menu's items): its click is the items' own.
const holdsMappedItems = (opening) =>
  (opening.parent.children ?? []).some((c) => {
    const e = c.type === "JSXExpressionContainer" ? c.expression : null;
    if (e?.type !== "CallExpression" || e.callee?.property?.name !== "map") return false;
    const fn = e.arguments[0];
    const body = fn?.body?.type === "BlockStatement" ? null : fn?.body;
    return body?.type === "JSXElement" && /^[A-Z]/.test(body.openingElement.name?.name ?? "");
  });
const keyboardWorks = (opening) =>
  opening.attributes
    .filter(isHandler)
    .filter((a) => !NOT_ACTIONS.test(a.name.name) && !ownKeys(opening, a))
    .every(onlyStops) ||
  holdsMappedItems(opening) ||
  holdsFocusable(opening) ||
  listed(OWNED_ROLES, attrValue(opening, "role"));
const scrollRegion = (node) => {
  const opening = node.type === "JSXAttribute" ? node.parent : node;
  return attrValue(opening, "role") === "region" && hasAttr(opening, ["aria-label", "aria-labelledby"]);
};
// The rule with its first options object's defaults set, the caller's own options over them.
const withDefaults = (rule, defaults) =>
  rule && {
    ...rule,
    create: (context) =>
      rule.create(
        Object.create(context, { options: { value: [{ ...defaults, ...context.options?.[0] }] } }),
      ),
  };

export function erganaPlugin({ reactHooks, eslintReact, builtinRules, typescriptEslint, typeChecked, jsxA11y } = {}) {
  const hooks = reactHooks?.rules ?? {};
  const ts = typescriptEslint?.rules ?? {};
  const a11y = jsxA11y?.rules ?? {};
  const notKeyboard = (d) => !keyboardWorks(d.node);
  const upstream = {
    "array-callback-return-map": [
      builtinRules?.get("array-callback-return"),
      // Only a map() callback with no return at all, the page's case; one that returns on some
      // paths (expectedAtEnd) is not this item's.
      (d) => d.node.parent?.callee?.property?.name === "map" && d.messageId === "expectedInside",
    ],
    "exhaustive-deps-effects": [
      hooks["exhaustive-deps"],
      (d) => !noMemoOrCallback.test(d.message ?? ""),
    ],
    "rules-of-hooks-outside-playwright": [
      hooks["rules-of-hooks"],
      (_, context) => !/from\s+["']@playwright\/test["']/.test(context.sourceCode.text),
    ],
    "hooks-static": [hooks.hooks, (d) => !hookOrder.test(d.message ?? "")],
    "hooks-order": [hooks.hooks, (d, context) => {
      const message = d.message ?? "";
      if (!hookOrder.test(message)) return false;
      // The compiler reports a Hook inside any nested function, a component declared inside
      // another (const Dialog = () => { useState() }) too. A Hook whose own function is named
      // like a component or Hook is at that function's top level; a condition there is still
      // rules-of-hooks' (and this rule's own "consistent order" report).
      if (!/be called at the top level/.test(message)) return true;
      const fn = functionOf(nodeOf(d, context));
      return !(fn && functionOf(fn) && isComponentOrHook(fn));
    }],
    "immutability-items": [hooks.immutability, (d, context) => {
      const message = d.message ?? "";
      // Reading a function before its declaration is no item of the pack.
      if (/is accessed before it is declared/.test(message)) return false;
      // A value from outside written in render: only in the component's or Hook's own body,
      // never in a function nested in it (a handler the compiler cannot tell from render code).
      const node = nodeOf(d, context);
      const fn = functionOf(node);
      const nested = fn != null && !isComponentOrHook(fn);
      if (/Modifying a variable defined outside a component or hook/.test(message)) return !nested;
      // A DOM element kept in state, changed in an Effect: the DOM is changed there, never in render.
      if (inEffect(node) && holdsElement(context, node)) return false;
      // A ref's current written: refs are there to be written, and a write while rendering is
      // refs-not-in-render's, through ergana/refs-items.
      let write = node;
      while (write && write.type !== "AssignmentExpression" && write !== fn) write = write.parent;
      const target = write?.type === "AssignmentExpression" ? write.left : null;
      return !(target?.type === "MemberExpression" && target.property.name === "current");
    }],
    "set-state-in-effect-items": [hooks["set-state-in-effect"], (d, context) => {
      // A value an Effect reads from a browser source (storage, the document) and copies into
      // state is held by no prop or state: none of the rule's items covers it.
      const node = nodeOf(d, context);
      let call = node;
      while (call && call.type !== "CallExpression") call = call.parent;
      const effect = functionOf(node);
      if (!call || !effect) return true;
      const read = (text) => browserSource.test(text);
      const deps = effect.parent?.type === "CallExpression" ? effect.parent.arguments[1] : null;
      // An Effect with an array that does more than compute and set state syncs with something
      // outside React. (Without an array, a set state loops whatever else the Effect does.)
      if (deps && doesMoreThanSetState(context, effect)) return false;
      // An Effect run once on mount ([]) that sets a constant (setMounted(true)) records that the
      // component has mounted on the client: no prop or state holds that value.
      if (
        deps?.type === "ArrayExpression" &&
        deps.elements.length === 0 &&
        call.arguments.length > 0 &&
        call.arguments.every((a) => a.type === "Literal")
      )
        return false;
      // An Effect that sets state only when a query Hook's result says so (if (!isError) return)
      // and copies none of that query's values reacts to a network event, which no prop or state
      // holds; a set that copies the query's data (setItems(data.items)) is still derived.
      const queryOf = (id) => {
        const def = variableOf(context, id)?.defs?.[0];
        return def?.type === "Variable" && listed(ASYNC_HOOKS, callName(def.node?.init)) ? def.node : null;
      };
      const gates = [];
      for (let n = call; n && n !== effect; n = n.parent) {
        if ((n.parent?.type === "IfStatement" || n.parent?.type === "ConditionalExpression") && n !== n.parent.test)
          gates.push(n.parent.test);
        // Earlier statements of the same block that return early: if (!isError) return;
        if (n.parent?.type === "BlockStatement")
          for (const st of n.parent.body) {
            if (st === n) break;
            if (st.type === "IfStatement" && st.consequent.type === "ReturnStatement" && !st.alternate) gates.push(st.test);
          }
      }
      // Only the query's error (isError, query.error): its data, if (data?.flag), is derivable.
      const queries = new Set();
      for (const test of gates)
        eachNode(test, (m) => {
          const query = m.type === "Identifier" ? queryOf(m) : null;
          if (!query) return;
          const def = variableOf(context, m).defs[0].name;
          const field =
            m.parent?.type === "MemberExpression" && m.parent.object === m && !m.parent.computed
              ? m.parent.property?.name
              : def.parent?.type === "Property" && def.parent.value === def
                ? def.parent.key?.name
                : def.name;
          if (listed(QUERY_ERRORS, field)) queries.add(query);
        });
      if (queries.size > 0) {
        let copies = false;
        for (const a of call.arguments)
          eachNode(a, (m) => {
            if (m.type === "Identifier" && queries.has(queryOf(m))) copies = true;
          });
        if (!copies) return false;
      }
      // An Effect run once on mount ([]) that reads such a source, whatever it then sets.
      if (deps?.type === "ArrayExpression" && deps.elements.length === 0 && read(context.sourceCode.getText(effect.body)))
        return false;
      if (call.arguments.some((a) => read(context.sourceCode.getText(a)))) return false;
      // Or a local of the Effect whose value came from such a source (JSON.parse(stored)).
      const names = [];
      const collect = (n) => {
        if (n?.type === "Identifier") names.push(n);
        else if (n && typeof n === "object")
          for (const [k, v] of Object.entries(n))
            if (k !== "parent") (Array.isArray(v) ? v : [v]).forEach((c) => c?.type && collect(c));
      };
      call.arguments.forEach(collect);
      // The conditions the set call sits under count as its inputs (if (stored === "true")).
      for (let n = call.parent; n && n !== effect; n = n.parent)
        if (n.type === "IfStatement" || n.type === "ConditionalExpression") {
          if (read(context.sourceCode.getText(n.test))) return false;
          collect(n.test);
        }
      // An Effect that subscribes to an object's event source and sets state from that same
      // object syncs with an external system; nothing is derived from props or state in render.
      const triggers = [];
      eachNode(effect.body, (n) => {
        if (
          n.type === "CallExpression" &&
          n.callee?.type === "MemberExpression" &&
          !n.callee.computed &&
          listed(SUBSCRIBES, n.callee.property?.name) &&
          n.callee.object?.type === "Identifier"
        )
          triggers.push(n.callee.object);
      });
      if (triggers.some((id) => mentions(context, call.arguments[0], id))) return false;
      // An Effect that sets state under a condition on data from an external query or session
      // Hook, where the setter is returned to callers (who can set it too), adjusts state from
      // async data that a render-time derivation could not replace.
      if (
        call.callee?.type === "Identifier" &&
        returnedSetter(effect, call.callee.name)
      ) {
        let fromQuery = false;
        for (let n = call.parent; n && n !== effect && !fromQuery; n = n.parent) {
          if (n.type !== "IfStatement" && n.type !== "ConditionalExpression") continue;
          eachNode(n.test, (m) => {
            if (fromQuery || m.type !== "Identifier") return;
            for (let scope = context.sourceCode.getScope(m); scope; scope = scope.upper) {
              const variable = scope.set.get(m.name);
              if (!variable) continue;
              const def = variable.defs?.[0];
              if (
                def?.type === "Variable" &&
                def.node?.type === "VariableDeclarator" &&
                listed(ASYNC_HOOKS, callName(def.node.init))
              )
                fromQuery = true;
              break;
            }
          });
        }
        if (fromQuery) return false;
      }
      return !names.some((id) => {
        for (let scope = context.sourceCode.getScope(call); scope; scope = scope.upper) {
          const local = scope.set.get(id.name);
          if (local) return read(context.sourceCode.getText(local.defs[0]?.node.init ?? id));
          if (scope.block === effect) return false;
        }
        return false;
      });
    }],
    "refs-items": [hooks.refs, (d, context) => {
      // The ruling's one exception, in any empty check: if (!ref.current) ref.current = make()
      // fills the ref once, on the first render, while it is still empty, and may then call the
      // new value's own methods (ref.current.init(props)) and drop what they return. The compiler
      // accepts the read in `=== null` and flags the one in `!ref.current`, and those calls in both.
      const node = nodeOf(d, context);
      // The report points at the start of the function handed over, its first parameter's in (x => ...).
      const fn = /Function/.test(node.type) ? node : functionOf(node);
      if (fn?.range[0] === node.range[0] && debounced(context, fn)) return false;
      let fill = node;
      while (fill && fill.type !== "IfStatement") fill = fill.parent;
      if (!fill || fill.alternate) return true;
      const { test } = fill;
      const empty =
        test.type === "UnaryExpression" && test.operator === "!"
          ? test.argument
          : test.type === "BinaryExpression" && /^===?$/.test(test.operator) && test.right.raw === "null"
            ? test.left
            : null;
      const current = (n) =>
        n?.type === "MemberExpression" && !n.computed && n.property.name === "current" && n.object.type === "Identifier"
          ? n.object.name
          : null;
      const ref = current(empty);
      if (!ref) return true;
      const [first, ...rest] = fill.consequent.type === "BlockStatement" ? fill.consequent.body : [fill.consequent];
      const fillsRef = (st) =>
        st?.type === "ExpressionStatement" &&
        st.expression.type === "AssignmentExpression" &&
        st.expression.operator === "=" &&
        current(st.expression.left) === ref;
      const callsIt = (st) => {
        let n = st.type === "ExpressionStatement" && st.expression.type === "CallExpression" ? st.expression : null;
        while (n && current(n) !== ref) n = n.type === "CallExpression" ? n.callee : n.type === "MemberExpression" ? n.object : null;
        return n !== null;
      };
      if (!fillsRef(first) || !rest.every((st) => fillsRef(st) || callsIt(st))) return true;
      // What a call is given (init(other.current)) is read while rendering all the same.
      return !(within(node, test) || rest.some((st) => callsIt(st) && node.range[0] === st.range[0]));
    }],
    "no-array-index-key-data": [eslintReact?.rules?.["no-array-index-key"], (d, context) => {
      const node = nodeOf(d, context);
      // The callback whose index is reported: the one declaring the name (an outer row index
      // in a nested cell key), else the nearest one.
      const def = node?.type === "Identifier" ? variableOf(context, node)?.defs?.[0] : null;
      const fn = def?.type === "Parameter" ? def.node : functionOf(node);
      const call = fn?.parent;
      if (call?.type !== "CallExpression" || call.arguments.at(-1) !== fn) return true;
      const params = paramsOf(context, fn);
      const index = params.length > 1 ? params.at(-1) : null;
      let attr = node;
      while (attr && !(attr.type === "JSXAttribute" && attr.name?.name === "key")) attr = attr.parent;
      const isMap = call.callee?.type === "MemberExpression" && call.callee.property?.name === "map";
      if (attr && isMap) {
        // A composite key whose index only tells apart copies of one item: the index joined with
        // the item's own id (`${product.handle}${i}`) never points to another item.
        let joined = node;
        while (
          joined.parent?.type === "TemplateLiteral" ||
          (joined.parent?.type === "BinaryExpression" && joined.parent.operator === "+")
        )
          joined = joined.parent;
        let readsId = false;
        eachNode(joined, (n) => {
          if (
            n.type === "MemberExpression" &&
            !n.computed &&
            idProperty.test(n.property?.name ?? "") &&
            n.object?.type === "Identifier" &&
            params.some((v) => v !== index && v === variableOf(context, n.object))
          )
            readsId = true;
        });
        if (joined !== node && readsId) return false;
        // Inside the key itself, the placeholder arm of a conditional key
        // (day === null ? `e-${i}` : day.id): that arm's items hold no data.
        for (let n = node.parent; n && n !== attr; n = n.parent) {
          if (n.type !== "ConditionalExpression") continue;
          const found = placeholderArm(context, n.test, fn);
          if (found && within(node, n[found.arm])) return false;
        }
        // A placeholder arm of the item's JSX (p === "ellipsis" ? <span key={i} /> : ...) that
        // renders a constant element reading no item of the list.
        const element = attr.parent?.type === "JSXOpeningElement" ? attr.parent.parent : null;
        const branch = element?.parent;
        const found = branch?.type === "ConditionalExpression" ? placeholderArm(context, branch.test, fn) : null;
        if (
          // Only the matched arm, holding no form control or component anywhere inside: typed
          // text or component state would move to the wrong row.
          found &&
          branch[found.arm] === element &&
          !holdsState(element) &&
          !mentions(context, element, found.variable.identifiers[0])
        ) {
          // The arm is a constant placeholder: its only identifier may sit inside its key.
          const inKey = new Set();
          eachNode(attr.value, (n) => {
            if (n.type === "Identifier") inKey.add(n);
          });
          let readsOutsideKey = false;
          eachNode(element, (n) => {
            if (n.type === "Identifier" && !inKey.has(n)) readsOutsideKey = true;
          });
          if (!readsOutsideKey) return false;
        }
        // In an inner list, a key that reads nothing of that list's own item or index is the same for all.
        const inner = functionOf(attr);
        const innerParams = inner === fn ? [] : paramsOf(context, inner);
        let readsInner = inner === fn;
        eachNode(joined, (n) => {
          if (n.type === "Identifier" && innerParams.includes(variableOf(context, n))) readsInner = true;
        });
        if (readsInner && constantList(context, call.callee.object)) return false;
      }
      // Skip a placeholder list: made from a length and its item never read.
      let source = isMap
        ? call.callee.object
        : call.callee.type === "MemberExpression" && call.callee.property.name === "from"
          ? call.arguments[0]
          : null;
      // A list made from a length and kept in a const (const rows = Array(3).fill(undefined)).
      if (source?.type === "Identifier") source = constInit(context, source)?.init ?? source;
      const text = source ? context.sourceCode.getText(source) : "";
      if (!madeFromLength.test(text) && !(call.callee.property?.name === "from" && /^\{\s*length\b/.test(text))) return true;
      if (params.some((v) => v !== index && v.references.length > 0)) return true;
      // The index is then the item's only identity, unless it reads another array (values[i]);
      // a read that only styles the element (style={{ width: widths[i] }}) is no data.
      return (index?.references ?? []).some((r) => {
        if (!(r.identifier.parent?.type === "MemberExpression" && r.identifier.parent.computed)) return false;
        let a = r.identifier.parent;
        while (a && a.type !== "JSXAttribute" && a !== fn) a = a.parent;
        return !(a?.type === "JSXAttribute" && listed(STYLE_ATTRS, a.name?.name));
      });
    }],
    // The TypeScript pack. unbound-method, on a class's method only, not on a reference handed to
    // a test's expect(), which reads it and never calls it, nor on one assigned as another object's
    // property (a.toString = b.toString), which is called on that object, nor on a use that cannot
    // lose this (safeUse).
    "unbound-method-outside-expect": [typeChecked ? ts["unbound-method"] : undefined, (d, context) => {
      const parent = d.node?.parent;
      const expected = isExpect(parent) && parent.arguments.includes(d.node);
      const reattached = parent?.type === "AssignmentExpression" && parent.right === d.node &&
        parent.left.type === "MemberExpression";
      return !expected && !reattached && classMethod(d.node, context) && !safeUse(d.node, context);
    }],
    // no-non-null-assertion, only on a field a variant may lack (shape.radius!).
    "no-non-null-assertion-on-values": [typedOnly(ts["no-non-null-assertion"], typeChecked),
      (d, context) => missingField(d.node?.expression, context)],
    // The RGAA pack (eslint-plugin-jsx-a11y), each rule where the code can show the fault.
    "anchor-has-content": [a11y["anchor-has-content"], (d) => !filledElsewhere(d.node)],
    "heading-has-content": [a11y["heading-has-content"], (d) => !filledElsewhere(d.node)],
    "label-has-associated-control": [
      a11y["label-has-associated-control"],
      (d) => !filledElsewhere(d.node) && !holdsComponent(d.node),
    ],
    "alt-text": [a11y["alt-text"], (d) => !inIconSlot(d.node)],
    "click-events-have-key-events": [a11y["click-events-have-key-events"], notKeyboard],
    "no-static-element-interactions": [a11y["no-static-element-interactions"], notKeyboard],
    "no-noninteractive-element-interactions": [a11y["no-noninteractive-element-interactions"], notKeyboard],
    "no-noninteractive-tabindex": [a11y["no-noninteractive-tabindex"], (d) => !scrollRegion(d.node)],
    // control-has-associated-label on buttons only, reading 5 levels deep unless told otherwise.
    "button-has-associated-label": [
      withDefaults(a11y["control-has-associated-label"], { depth: 5 }),
      (d, context) => isButton(d.node, context) && !filledElsewhere(d.node),
    ],
  };
  const rules = {};
  for (const [id, [rule, keep]] of Object.entries(upstream)) if (rule) rules[id] = narrow(rule, keep);
  return { meta: { name: "ergana" }, rules };
}
