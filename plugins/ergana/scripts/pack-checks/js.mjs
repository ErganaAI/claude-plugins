// The JavaScript and TypeScript side of the pattern engine: it owns the Babel parse of a JS/TS file (the parser the
// plugin ships, vendor/babel-parser.cjs, loaded by its path) and the walk over a Babel node's children, for
// pattern-engine.mjs and sql-strings.mjs.
import { createRequire } from "node:module";

export const babel = createRequire(import.meta.url)("./vendor/babel-parser.cjs");

const NO_JSX = /\.(ts|mjs|cjs)$/i;
const NOT_CHILDREN = new Set(["loc", "start", "end", "extra", "leadingComments", "trailingComments",
  "innerComments", "range", "comments", "tokens", "errors"]);

// The syntax tree (a Babel File) of a JS/TS file's text, or null when it cannot be parsed. `program.partial`: Babel read
// past a syntax error.
export function parse(text, file) {
  try {
    const plugins = NO_JSX.test(file) ? ["typescript", "decorators-legacy"] : ["jsx", "typescript", "decorators-legacy"];
    const ast = babel.parse(text, { sourceType: "module", errorRecovery: true, allowReturnOutsideFunction: true,
      allowImportExportEverywhere: true, allowUndeclaredExports: true, plugins });
    ast.program.partial = ast.errors.length > 0;
    return ast;
  } catch {
    return null;
  }
}

// Every child node of a Babel node, in source order, with its key.
export function* children(node) {
  for (const key of Object.keys(node)) {
    if (NOT_CHILDREN.has(key)) continue;
    const value = node[key];
    if (Array.isArray(value)) {
      for (const item of value) if (item && typeof item.type === "string") yield [item, key];
    } else if (value && typeof value.type === "string") {
      yield [value, key];
    }
  }
}
