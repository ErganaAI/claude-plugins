// A coded check of the Next.js rule pack (DR-0399.D1): a next/image element with `fill` and no `sizes`.
//
//   node nextjs-image-fill-sizes.mjs -- <file>...      run by pack-checks.py in the checked folder, files relative to it
//
// Parses each .tsx/.jsx file with the folder's own `typescript` package (resolved from the folder: none is
// tool_missing) and reports each JSX element whose tag is the default import of 'next/image' (an alias is fine)
// with a `fill` attribute and no `sizes` attribute. A spread attribute makes the props unknown: not reported.
// Prints ESLint's JSON shape (ruleId nextjs-image-fill-sizes). Exit 1 with a finding, 0 with none, 2 on its own
// error. It writes nothing and reads only the files it is given, which must be inside the folder.
import { createRequire } from "node:module";
import fs from "node:fs";
import path from "node:path";

const RULE = "nextjs-image-fill-sizes";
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

const attributeName = (attribute) => (ts.isJsxAttribute(attribute) ? attribute.name.getText() : null);

function imagesOf(source) {
  const names = new Set();
  for (const statement of source.statements) {
    if (!ts.isImportDeclaration(statement) || !ts.isStringLiteral(statement.moduleSpecifier)) continue;
    if (statement.moduleSpecifier.text !== "next/image") continue;
    const clause = statement.importClause;
    if (!clause || clause.isTypeOnly) continue;
    if (clause.name) names.add(clause.name.text);
    if (clause.namedBindings && ts.isNamedImports(clause.namedBindings)) {
      for (const element of clause.namedBindings.elements) {
        if (element.propertyName && element.propertyName.text === "default") names.add(element.name.text);
      }
    }
  }
  return names;
}

function check(file) {
  const real = fs.realpathSync(path.resolve(folder, file));
  if (real !== folder && !real.startsWith(folder + path.sep)) fail("outside the folder: " + file);
  const text = fs.readFileSync(real, "utf8");
  const kind = real.endsWith(".jsx") ? ts.ScriptKind.JSX : ts.ScriptKind.TSX;
  const source = ts.createSourceFile(real, text, ts.ScriptTarget.Latest, true, kind);
  const images = imagesOf(source);
  const messages = [];
  const visit = (node) => {
    if ((ts.isJsxSelfClosingElement(node) || ts.isJsxOpeningElement(node)) && ts.isIdentifier(node.tagName) &&
        images.has(node.tagName.text)) {
      const props = node.attributes.properties;
      const unknown = props.some((p) => ts.isJsxSpreadAttribute(p));
      const fill = props.find((p) => attributeName(p) === "fill");
      const off = fill && fill.initializer && ts.isJsxExpression(fill.initializer) && fill.initializer.expression &&
        fill.initializer.expression.kind === ts.SyntaxKind.FalseKeyword;
      if (fill && !off && !unknown && !props.some((p) => attributeName(p) === "sizes")) {
        const at = source.getLineAndCharacterOfPosition(node.getStart(source));
        messages.push({ ruleId: RULE, severity: 2, line: at.line + 1, column: at.character + 1,
          message: "next/image with fill needs a sizes attribute" });
      }
    }
    ts.forEachChild(node, visit);
  };
  visit(source);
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
