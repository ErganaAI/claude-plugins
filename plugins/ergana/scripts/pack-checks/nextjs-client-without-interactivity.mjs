// A coded check of the Next.js rule pack (DR-0399.D1): a "use client" file that needs no client boundary, as it renders
// markup with no interactivity, so its directive needlessly ships it to the browser.
//
//   node nextjs-client-without-interactivity.mjs -- <file>...      run by pack-checks.py in the checked folder
//
// Parses with the folder's own `typescript` package (resolved from the folder: none is tool_missing). A given file is
// reported when it starts with the "use client" directive, renders JSX, and nothing in it needs the browser: no hook
// call (use, useState, useX, React.useX), no styled-jsx <style jsx> (client only), no on[A-Z] handler, ref or function passed as a prop or child, no browser
// API (window, document, localStorage, navigator, observers, timers...), no class component, no createContext,
// createPortal, startTransition, flushSync or next/dynamic, and every component it renders is either from a
// server-safe module (a component named as a value counts as rendered: react, next/link, next/image, next/script, icon packages) or a local module (relative, or a
// tsconfig/jsconfig `paths` alias) that has its own "use client" or itself needs none of the above, followed four
// modules deep. A component from any other package (it may need the boundary) or a module it cannot resolve makes
// the file pass. Only a file the folder shows rendered from a Server Component is reported: an App Router route file
// (page, layout, template, default, loading, not-found under `app`) without the directive imports it, directly or
// through modules without the directive, four deep; a file only client modules import adds nothing to the browser's
// JavaScript. Never reported: error and global-error files (required client), a provider (a file named for one,
// a createContext, a rendered X.Provider or XProvider), a file that re-exports (`export ... from`, the wrapper of a
// third-party component) or that renders no JSX. Prints ESLint's JSON shape (ruleId
// nextjs-client-without-interactivity). Exit 1 with a finding, 0 with none, 2 on its own error. It writes nothing and
// reads only files inside the folder (all of its source files, for their imports).
import { createRequire } from "node:module";
import fs from "node:fs";
import path from "node:path";

const RULE = "nextjs-client-without-interactivity";
const HOOK = /^use([A-Z0-9_]|$)/;
const BROWSER = new Set(["window", "document", "navigator", "localStorage", "sessionStorage", "location", "history",
  "screen", "matchMedia", "requestAnimationFrame", "cancelAnimationFrame", "requestIdleCallback", "IntersectionObserver",
  "ResizeObserver", "MutationObserver", "getComputedStyle", "alert", "confirm", "prompt", "indexedDB", "globalThis",
  "self", "addEventListener", "removeEventListener", "setTimeout", "setInterval", "clearTimeout", "clearInterval",
  "EventSource", "WebSocket", "Notification", "FileReader", "BroadcastChannel", "Worker"]);
const CLIENT_CALLS = new Set(["createContext", "createPortal", "startTransition", "flushSync"]);
const SAFE_MODULE = /^(react|next\/link|next\/image|next\/script|lucide-react|react-icons(\/.*)?|@heroicons\/react(\/.*)?|@radix-ui\/react-icons)$/;
const EXTENSIONS = [".tsx", ".ts", ".jsx", ".js"];
const MAX_DEPTH = 4;
const fail = (line) => {
  process.stderr.write(line + "\n");
  process.exit(2);
};

const folder = fs.realpathSync(process.cwd());
let ts;
try {
  ts = createRequire(path.join(folder, "package.json"))("typescript");
} catch {
  fail("tool_missing: typescript");
}

const dash = process.argv.indexOf("--");
const files = dash === -1 ? [] : process.argv.slice(dash + 1);
if (files.length === 0) fail("no file given");

const within = (real) => real === folder || real.startsWith(folder + path.sep);

function parse(real) {
  const kind = /\.(tsx|jsx|js)$/.test(real) ? ts.ScriptKind.TSX : ts.ScriptKind.TS;
  return ts.createSourceFile(real, fs.readFileSync(real, "utf8"), ts.ScriptTarget.Latest, true, kind);
}

function hasClientDirective(source) {
  for (const s of source.statements) {
    if (!ts.isExpressionStatement(s) || !ts.isStringLiteral(s.expression)) return false;
    if (s.expression.text === "use client") return true;
  }
  return false;
}

// The path a module specifier names, or null: a relative one, or a `paths` alias of the nearest tsconfig/jsconfig.
const configs = new Map();
function aliasesFor(dir) {
  if (configs.has(dir)) return configs.get(dir);
  let found = null;
  for (const name of ["tsconfig.json", "jsconfig.json"]) {
    const file = path.join(dir, name);
    if (!fs.existsSync(file)) continue;
    const parsed = ts.parseConfigFileTextToJson(file, fs.readFileSync(file, "utf8")).config || {};
    const options = parsed.compilerOptions || {};
    found = { base: path.resolve(dir, options.baseUrl || "."), paths: options.paths || {} };
    break;
  }
  if (!found) found = dir === folder || !within(path.dirname(dir)) ? { base: dir, paths: {} } : aliasesFor(path.dirname(dir));
  configs.set(dir, found);
  return found;
}

function existing(base) {
  for (const candidate of [base, ...EXTENSIONS.map((e) => base + e), ...EXTENSIONS.map((e) => path.join(base, "index" + e))]) {
    if (fs.existsSync(candidate) && fs.statSync(candidate).isFile()) return candidate;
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
    for (const target of targets) {
      const file = existing(path.resolve(base, target.replace("*", rest)));
      if (file) return { local: true, file };
    }
    return { local: true, file: null };
  }
  return { local: false, spec };
}

const isFunction = (node) => node && (ts.isArrowFunction(node) || ts.isFunctionExpression(node));

// Why a module needs the browser (a short reason), or null. `depth` counts the modules followed so far.
function needsClient(real, depth, seen) {
  if (seen.has(real)) return null;
  seen.add(real);
  const source = parse(real);
  const dir = path.dirname(real);
  const imported = new Map(); // local name -> its module specifier
  const declared = new Set();
  const functions = new Set();
  for (const s of source.statements) {
    if (ts.isImportDeclaration(s) && ts.isStringLiteral(s.moduleSpecifier) && s.importClause) {
      const spec = s.moduleSpecifier.text;
      if (spec === "next/dynamic") return "next/dynamic";
      const c = s.importClause;
      if (c.name) imported.set(c.name.text, spec);
      if (c.namedBindings && ts.isNamedImports(c.namedBindings)) for (const e of c.namedBindings.elements) imported.set(e.name.text, spec);
      if (c.namedBindings && ts.isNamespaceImport(c.namedBindings)) imported.set(c.namedBindings.name.text, spec);
    }
  }
  const collect = (node) => {
    if ((ts.isVariableDeclaration(node) || ts.isParameter(node) || ts.isBindingElement(node)) && ts.isIdentifier(node.name)) {
      declared.add(node.name.text);
      if (ts.isVariableDeclaration(node) && isFunction(node.initializer)) functions.add(node.name.text);
    }
    if ((ts.isFunctionDeclaration(node) || ts.isClassDeclaration(node)) && node.name) {
      declared.add(node.name.text);
      functions.add(node.name.text);
    }
    ts.forEachChild(node, collect);
  };
  collect(source);
  for (const name of imported.keys()) declared.add(name);

  const tagModules = new Set();
  let reason = null;
  const visit = (node) => {
    if (reason) return;
    if (ts.isCallExpression(node)) {
      const callee = node.expression;
      const name = ts.isIdentifier(callee) ? callee.text : ts.isPropertyAccessExpression(callee) ? callee.name.text : "";
      if (HOOK.test(name)) return void (reason = "calls " + name);
      if (CLIENT_CALLS.has(name)) return void (reason = "calls " + name);
    }
    if (ts.isHeritageClause(node)) return void (reason = "class component");
    if (ts.isJsxAttribute(node)) {
      const name = node.name.getText(source);
      if (/^on[A-Z]/.test(name)) return void (reason = "handler " + name);
      if (name === "ref") return void (reason = "ref");
      if (name === "jsx" && node.parent.parent.tagName.getText(source) === "style") return void (reason = "styled-jsx");
      const value = node.initializer && ts.isJsxExpression(node.initializer) ? node.initializer.expression : null;
      if (isFunction(value)) return void (reason = "function prop " + name);
      if (value && ts.isIdentifier(value) && (functions.has(value.text) || imported.has(value.text))) {
        return void (reason = "function or module value passed as " + name);
      }
    }
    if (ts.isJsxExpression(node) && node.parent && ts.isJsxElement(node.parent) && isFunction(node.expression)) {
      return void (reason = "function child");
    }
    if (ts.isIdentifier(node) && BROWSER.has(node.text) && !declared.has(node.text)) {
      const p = node.parent;
      const isName = (ts.isPropertyAccessExpression(p) && p.name === node) || (ts.isPropertyAssignment(p) && p.name === node) ||
        ts.isJsxAttribute(p) || (ts.isQualifiedName(p) && p.right === node);
      if (!isName) return void (reason = "uses " + node.text);
    }
    if (ts.isIdentifier(node) && /^[A-Z]/.test(node.text) && imported.has(node.text) && !ts.isImportSpecifier(node.parent) &&
        !ts.isImportClause(node.parent) && !ts.isNamespaceImport(node.parent)) {
      tagModules.add(imported.get(node.text)); // a component used as a value (const Element = X) is rendered too
    }
    if (ts.isJsxOpeningElement(node) || ts.isJsxSelfClosingElement(node)) {
      const tag = node.tagName.getText(source);
      const root = tag.split(".")[0];
      if (/Provider$/.test(tag)) return void (reason = "provider " + tag);
      if (imported.has(root)) tagModules.add(imported.get(root));
    }
    ts.forEachChild(node, visit);
  };
  visit(source);
  if (reason) return reason;
  for (const spec of tagModules) {
    if (SAFE_MODULE.test(spec)) continue;
    const where = resolve(spec, dir);
    if (!where.local) return "renders a component of " + spec;
    if (!where.file || !within(fs.realpathSync(where.file))) return "renders an unresolved " + spec;
    const child = fs.realpathSync(where.file);
    if (hasClientDirective(parse(child))) continue;
    if (depth >= MAX_DEPTH) return "renders " + spec + " too deep to follow";
    const inner = needsClient(child, depth + 1, seen);
    if (inner) return spec + ": " + inner;
  }
  return null;
}

// Who imports whom, read once from every source file of the folder: resolved path -> importing paths. Import and
// re-export specifiers (never a dynamic import()) are read with a regular expression, not parsed: an import inside a
// comment counts too.
const SOURCE = /\.(tsx|ts|jsx|js|mjs)$/;
const SKIP = new Set(["node_modules", ".next", ".git", "dist", "build", "out", "coverage", ".vercel", ".turbo"]);
const SPECIFIER = /(?:\bfrom\s*|\bimport\s*)["'](\.[^"']+|[^"'./][^"']*)["']/g;
let importers = null;
function importersIndex() {
  if (importers) return importers;
  importers = new Map();
  const walk = (dir) => {
    let entries = [];
    try {
      entries = fs.readdirSync(dir, { withFileTypes: true });
    } catch {
      return;
    }
    for (const e of entries) {
      const full = path.join(dir, e.name);
      if (e.isDirectory()) {
        if (!SKIP.has(e.name)) walk(full);
      } else if (e.isFile() && SOURCE.test(e.name) && !e.name.endsWith(".d.ts")) {
        const text = fs.readFileSync(full, "utf8");
        for (const m of text.matchAll(SPECIFIER)) {
          const where = resolve(m[1], dir);
          if (!where.local || !where.file) continue;
          const target = fs.realpathSync(where.file);
          if (!importers.has(target)) importers.set(target, new Set());
          importers.get(target).add(full);
        }
      }
    }
  };
  walk(folder);
  return importers;
}

// An App Router file Next.js renders as a Server Component when it has no directive.
const ROUTE_FILE = /^(page|layout|template|default|loading|not-found)\.(tsx|jsx|js)$/;
const isRouteFile = (file) => ROUTE_FILE.test(path.basename(file)) && path.relative(folder, file).split(path.sep).includes("app");

// The server route file that renders `real` through modules without "use client", or null.
function serverRoute(real) {
  const index = importersIndex();
  const seen = new Set([real]);
  let level = [real];
  for (let depth = 0; depth <= MAX_DEPTH && level.length; depth++) {
    const next = [];
    for (const file of level) {
      for (const from of index.get(file) || []) {
        if (seen.has(from)) continue;
        seen.add(from);
        if (hasClientDirective(parse(from))) continue;
        if (isRouteFile(from)) return from;
        next.push(from);
      }
    }
    level = next;
  }
  return null;
}

const rendersJsx = (source) => {
  let found = false;
  const visit = (node) => {
    if (found) return;
    if (ts.isJsxElement(node) || ts.isJsxSelfClosingElement(node) || ts.isJsxFragment(node)) found = true;
    else ts.forEachChild(node, visit);
  };
  visit(source);
  return found;
};

function check(file) {
  const real = fs.realpathSync(path.resolve(folder, file));
  if (!within(real)) fail("outside the folder: " + file);
  const base = path.basename(real);
  if (/^(global-)?error\.(tsx|jsx|js|ts)$/.test(base) || /provider/i.test(base)) return null;
  const source = parse(real);
  if (!hasClientDirective(source) || !rendersJsx(source)) return null;
  if (source.statements.some((s) => ts.isExportDeclaration(s) && s.moduleSpecifier)) return null;
  if (needsClient(real, 0, new Set())) return null;
  const route = serverRoute(real);
  if (!route) return null;
  const directive = source.statements.find((s) => ts.isExpressionStatement(s) && ts.isStringLiteral(s.expression) &&
    s.expression.text === "use client");
  const at = source.getLineAndCharacterOfPosition(directive.getStart(source));
  return { filePath: real, messages: [{ ruleId: RULE, severity: 2, line: at.line + 1, column: at.character + 1,
    message: "\"use client\" on a file with no hook, handler or browser API, rendered from the Server Component " +
      path.relative(folder, route).split(path.sep).join("/") + ": render it as a Server Component" }] };
}

let results;
try {
  results = files.map(check).filter(Boolean);
} catch (error) {
  fail("error: " + (error && error.message ? error.message : String(error)));
}
process.stdout.write(JSON.stringify(results) + "\n");
process.exit(results.length ? 1 : 0);
