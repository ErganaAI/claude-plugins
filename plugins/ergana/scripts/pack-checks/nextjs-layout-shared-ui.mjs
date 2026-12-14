// A coded check of the Next.js rule pack (DR-0399.D1): an App Router page that itself renders the header,
// navigation or sidebar its sibling pages also render, while no layout they share renders it.
//
//   node nextjs-layout-shared-ui.mjs -- <file>...      run by pack-checks.py in the checked folder, files relative to it
//
// Parses with the folder's own `typescript` package (resolved from the folder: none is tool_missing). Only a given
// page file (page.tsx, page.jsx or page.js) under an `app` directory is checked; every other file passes. Its
// sibling pages are the pages of the same parent segment (its sibling segments' pages, the parent's own page and its
// child segments' pages), read from the folder. A shared element is a JSX element whose tag is a component named for
// a header, a navigation or a sidebar (Header, Nav, Navbar, Navigation, Sidebar, SideNav...) or a header, nav or
// aside element, written the same in the page and a sibling page (same tag, same attributes, same children, and for
// a component the same import), and rendered by no layout file from their common segment up to `app`. An element
// that differs between pages (a page title passed to PageHeader) is not shared UI, and a page that wraps itself in a
// shared layout component renders no such element itself. Prints ESLint's JSON shape (ruleId
// nextjs-layout-shared-ui). Exit 1 with a finding, 0 with none, 2 on its own error. It writes nothing and reads only
// files inside the folder.
import { createRequire } from "node:module";
import fs from "node:fs";
import path from "node:path";

const RULE = "nextjs-layout-shared-ui";
const PAGE = /^page\.(tsx|jsx|js)$/;
const LAYOUT = /^layout\.(tsx|jsx|js)$/;
const SHARED_NAME = /(Header|Sidebar|SideBar|SideNav|TopNav|Navbar|NavBar|Navigation|Nav(?![a-z]))/;
const SHARED_TAG = new Set(["header", "nav", "aside"]);
const SKIP = new Set(["node_modules", ".next", ".git"]);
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
  const kind = real.endsWith(".tsx") ? ts.ScriptKind.TSX : ts.ScriptKind.JSX;
  return ts.createSourceFile(real, fs.readFileSync(real, "utf8"), ts.ScriptTarget.Latest, true, kind);
}

// Import name -> where it comes from: a relative import resolved to a path without its extension, else the specifier.
function importsOf(source, dir) {
  const from = new Map();
  for (const statement of source.statements) {
    if (!ts.isImportDeclaration(statement) || !ts.isStringLiteral(statement.moduleSpecifier)) continue;
    const spec = statement.moduleSpecifier.text;
    const where = spec.startsWith(".") ? path.resolve(dir, spec).replace(/\.(tsx|jsx|ts|js)$/, "") : spec;
    const clause = statement.importClause;
    if (!clause) continue;
    if (clause.name) from.set(clause.name.text, where + "#default");
    const bindings = clause.namedBindings;
    if (bindings && ts.isNamedImports(bindings)) {
      for (const e of bindings.elements) from.set(e.name.text, where + "#" + (e.propertyName || e.name).text);
    }
    if (bindings && ts.isNamespaceImport(bindings)) from.set(bindings.name.text, where + "#*");
  }
  return from;
}

const tagOf = (node) => (ts.isJsxElement(node) ? node.openingElement.tagName : node.tagName);

// The shared-looking elements of a file, outermost only: key (import + normalized text) -> first node.
function sharedElements(file) {
  const real = fs.realpathSync(file);
  if (!within(real)) return new Map();
  const source = parse(real);
  const from = importsOf(source, path.dirname(real));
  const found = new Map();
  const visit = (node) => {
    if (ts.isJsxElement(node) || ts.isJsxSelfClosingElement(node)) {
      const tag = tagOf(node).getText(source);
      const last = tag.split(".").pop();
      const native = SHARED_TAG.has(tag);
      if (native || (/^[A-Z]/.test(last) && SHARED_NAME.test(last))) {
        const origin = native ? "" : from.get(tag.split(".")[0]) || path.dirname(real) + "#local";
        const key = origin + "|" + node.getText(source).replace(/\s+/g, " ");
        if (!found.has(key)) found.set(key, { node, source, tag });
        return;
      }
    }
    ts.forEachChild(node, visit);
  };
  visit(source);
  return found;
}

const pageIn = (dir) => {
  try {
    const name = fs.readdirSync(dir).find((n) => PAGE.test(n));
    return name ? path.join(dir, name) : null;
  } catch {
    return null;
  }
};
const subdirs = (dir) => {
  try {
    return fs.readdirSync(dir, { withFileTypes: true })
      .filter((d) => d.isDirectory() && !SKIP.has(d.name)).map((d) => path.join(dir, d.name));
  } catch {
    return [];
  }
};

// The layout files from dir up to the app directory, inclusive.
function layoutsUp(dir, app) {
  const out = [];
  for (let d = dir; ; d = path.dirname(d)) {
    const name = fs.existsSync(d) ? fs.readdirSync(d).find((n) => LAYOUT.test(n)) : null;
    if (name) out.push(path.join(d, name));
    if (d === app || d === path.dirname(d)) break;
  }
  return out;
}

function check(file) {
  const real = fs.realpathSync(path.resolve(folder, file));
  if (!within(real)) fail("outside the folder: " + file);
  if (!PAGE.test(path.basename(real))) return null;
  const dir = path.dirname(real);
  const parts = path.relative(folder, dir).split(path.sep);
  const at = parts.lastIndexOf("app");
  if (at === -1) return null;
  const app = path.join(folder, ...parts.slice(0, at + 1));
  // Each sibling page with the segment both share: the parent's for a sibling segment or the parent's own page,
  // this page's own for a child segment's page.
  const siblings = [];
  if (dir !== app) {
    const parent = path.dirname(dir);
    for (const d of subdirs(parent)) if (d !== dir && pageIn(d)) siblings.push([pageIn(d), parent]);
    if (pageIn(parent)) siblings.push([pageIn(parent), parent]);
  }
  for (const d of subdirs(dir)) if (pageIn(d)) siblings.push([pageIn(d), dir]);
  if (siblings.length === 0) return null;
  const mine = sharedElements(real);
  if (mine.size === 0) return null;
  const messages = [];
  const reported = new Set();
  for (const [other, common] of siblings) {
    const theirs = sharedElements(other);
    const inLayouts = new Set();
    for (const layout of layoutsUp(common, app)) for (const e of sharedElements(layout).values()) inLayouts.add(e.tag);
    for (const [key, e] of mine) {
      if (reported.has(key) || !theirs.has(key) || inLayouts.has(e.tag)) continue;
      reported.add(key);
      const pos = e.source.getLineAndCharacterOfPosition(e.node.getStart(e.source));
      messages.push({ ruleId: RULE, severity: 2, line: pos.line + 1, column: pos.character + 1,
        message: "<" + e.tag + "> is rendered the same in " + path.relative(folder, other).split(path.sep).join("/") +
          ": share it through a layout" });
    }
  }
  return messages.length ? { filePath: real, messages } : null;
}

let results;
try {
  results = files.map(check).filter(Boolean);
} catch (error) {
  fail("error: " + (error && error.message ? error.message : String(error)));
}
process.stdout.write(JSON.stringify(results) + "\n");
process.exit(results.length ? 1 : 0);
