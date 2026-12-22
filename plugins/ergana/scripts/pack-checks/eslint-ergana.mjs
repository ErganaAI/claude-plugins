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
// The const a name refers to, with its initialiser unwrapped from `as const` and casts.
const constInit = (context, id) => {
  const def = variableOf(context, id)?.defs?.[0];
  if (def?.type !== "Variable" || def.parent?.kind !== "const") return null;
  let init = def.node.init;
  while (init && /^TS(As|Satisfies|NonNull)Expression$/.test(init.type)) init = init.expression;
  return init ? { init, variable: variableOf(context, id) } : null;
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
// A list that is never inserted into, removed from or reordered: a module const holding an array
// literal of literals that no code mutates, an element of one mapped outside, or its spread.
const constantList = (context, node) => {
  if (node?.type === "ArrayExpression" && node.elements.length === 1 && node.elements[0]?.type === "SpreadElement")
    return constantList(context, node.elements[0].argument);
  if (node?.type !== "Identifier") return false;
  const def = variableOf(context, node)?.defs?.[0];
  if (def?.type === "Parameter") {
    const outer = def.node;
    const call = outer.parent;
    return (
      outer.params[0] === def.name &&
      call?.type === "CallExpression" &&
      call.arguments[0] === outer &&
      call.callee?.type === "MemberExpression" &&
      call.callee.property?.name === "map" &&
      constantList(context, call.callee.object)
    );
  }
  const found = constInit(context, node);
  if (!found || !["module", "global"].includes(found.variable.scope.type) || !literalArray(found.init)) return false;
  return !found.variable.references.some((r) => {
    const member = r.identifier.parent;
    return member?.type === "MemberExpression" && member.object === r.identifier && listed(MUTATORS, member.property?.name);
  });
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
      // fills the ref once, on the first render, while it is still empty. The compiler accepts
      // `=== null` and flags the read in `!ref.current`.
      const node = nodeOf(d, context);
      let test = node;
      while (test && !(test.parent?.type === "IfStatement" && test.parent.test === test)) test = test.parent;
      const fill = test?.parent;
      if (!fill || fill.alternate) return true;
      const empty = test.type === "UnaryExpression" && test.operator === "!" ? test.argument : null;
      if (empty?.type !== "MemberExpression" || empty.property?.name !== "current" || empty.object?.type !== "Identifier")
        return true;
      const ref = empty.object.name;
      const body = fill.consequent.type === "BlockStatement" ? fill.consequent.body : [fill.consequent];
      const fillsRef = (st) =>
        st.type === "ExpressionStatement" &&
        st.expression.type === "AssignmentExpression" &&
        st.expression.operator === "=" &&
        st.expression.left.type === "MemberExpression" &&
        st.expression.left.property?.name === "current" &&
        st.expression.left.object?.type === "Identifier" &&
        st.expression.left.object.name === ref;
      return !(body.length > 0 && body.every(fillsRef));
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
        // A constant list (a module array of literals, never mutated): nothing is ever inserted,
        // removed or reordered, so a position always names the same item.
        if (constantList(context, call.callee.object)) return false;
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
    // property (a.toString = b.toString), which is called on that object.
    "unbound-method-outside-expect": [typeChecked ? ts["unbound-method"] : undefined, (d, context) => {
      const parent = d.node?.parent;
      const expected = parent?.type === "CallExpression" && parent.callee.type === "Identifier" &&
        parent.callee.name === "expect" && parent.arguments.includes(d.node);
      const reattached = parent?.type === "AssignmentExpression" && parent.right === d.node &&
        parent.left.type === "MemberExpression";
      return !expected && !reattached && classMethod(d.node, context);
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
