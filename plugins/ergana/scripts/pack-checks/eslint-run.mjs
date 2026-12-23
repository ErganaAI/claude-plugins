// An ESLint check's run with the project's own ESLint, on the pack's rules only (pack-checks.py runs it).
//
//   node eslint-run.mjs -- <file>...      (in the pack's folder; `yarn node` under Yarn PnP)
//
// stdin:  {"rules": the check's rule_filter}. An empty list runs the whole config, as the command line did.
// stdout: ESLint's JSON (`--format json`), without the files' sources.
// exit:   0 no problem; 1 an error or a warning (the command line's --max-warnings 0); 2 a failure; 3 this ESLint has
//         no flat config or no ruleFilter: pack-checks.py runs the command line instead. When rules of the list ran
//         on no file, "rule not found or not enabled: <ids>" goes to stderr (pack-checks.py reads it as rules that did
//         not run), with exit 1 when the run has problems (another rule's findings, a file that failed to parse), else 2.
//         Otherwise "checked: [...]" does: the places in the arguments of the files linted with every rule of the list on.
//
// A listed rule that ran on no file (ESLint calls ruleFilter only for the rules a file's config turns on) is not run,
// unless every linted file failed to parse (that stays an error), the rule is on for a linted file that failed to parse,
// or an object of the project's config file turns it on for other files: then no changed file is in its scope, which is
// no missing tool. When that config file cannot be read here (a TypeScript config), a rule the linted files' config
// defines counts as run, as before.
//
// ESLint's ruleFilter skips every other rule of the config, so a run takes the time of the pack's rules, and an
// eslint-disable comment for a rule that does not run is never reported as unused. File names are paths, never globs
// (globInputPaths: false). The packages loaded are fixed names resolved from the folder (createRequire), never names
// from stdin. When the list names `ergana/*` rules, the wrappers of eslint-ergana.mjs are added on top of the project's
// config, built from the react-hooks, @eslint-react, @typescript-eslint and jsx-a11y plugins the config registers (else
// the folder's own), and ESLint's builtin rules; a wrapper whose upstream rule is absent is not built, and so is reported
// not found. A wrapper that reads types (ergana/unbound-method-outside-expect, ergana/no-non-null-assertion-on-values) is
// built only when a changed file's config is typed (parserOptions.projectService or project), and turned on for those
// files only.
import fs from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { erganaPlugin } from "./eslint-ergana.mjs";
import { checkedLine } from "./lib/files.mjs";

const JS = /\.[cm]?[jt]sx?$/;

const loader = (require) => async (name) => {
  try {
    const mod = await import(pathToFileURL(require.resolve(name)).href);
    return mod.default ?? mod;
  } catch {
    return null; // not installed here: the rules it brings are reported not found
  }
};

// Core rules live in the config's "@" plugin, a Map on ESLint 8 and lazy getters on a prototype from ESLint 9.
const defined = (config, id) => {
  const at = id.lastIndexOf("/");
  const rules = config?.plugins?.[at < 0 ? "@" : id.slice(0, at)]?.rules;
  const name = id.slice(at + 1);
  return rules instanceof Map ? rules.has(name) : !!rules && name in rules && !(name in Object.prototype);
};

// A rule's setting turns it on: "warn", "error", 1 or 2, alone or first in an array.
const on = (setting) => ["1", "2", "warn", "error"].includes(String(Array.isArray(setting) ? setting[0] : setting).toLowerCase());

// The config objects of the project's config files, as ESLint loaded them (the same URL, so the same module, never
// evaluated twice), or null when one cannot be read that way (a TypeScript config goes through jiti).
async function configObjects(eslint, files) {
  if (typeof eslint.findConfigFile !== "function") return null;
  const objects = [];
  for (const file of new Set(await Promise.all(files.map((f) => eslint.findConfigFile(f))))) {
    if (!file || !/\.[cm]?js$/.test(file)) return null;
    const url = pathToFileURL(file);
    url.searchParams.append("mtime", fs.statSync(file).mtime.getTime());
    try {
      const value = await (await import(url.href)).default;
      objects.push(...[value].flat(Infinity));
    } catch {
      return null;
    }
  }
  return objects.every((o) => o && typeof o === "object") ? objects : null;
}

// A config that gives typescript-eslint's rules the program they read types from: its parser, with a project. Another
// parser ignores those options (a .js file under an unscoped parserOptions block).
const typeChecked = (config) => {
  const o = config?.languageOptions?.parserOptions;
  return config?.languageOptions?.parser?.meta?.name === "typescript-eslint/parser" &&
    !!(o?.projectService || o?.project || o?.programs);
};

const registered = (config, key, name, load) =>
  config?.plugins?.[key] ?? Object.values(config?.plugins ?? {}).find((p) => p?.meta?.name === name) ?? load(name);

async function main() {
  const dash = process.argv.indexOf("--");
  const files = dash < 0 ? [] : process.argv.slice(dash + 1);
  const given = JSON.parse(fs.readFileSync(0, "utf8"))?.rules;
  const wanted = Array.isArray(given) ? given.filter((id) => typeof id === "string") : [];
  const want = new Set(wanted);
  const ours = wanted.filter((id) => id.startsWith("ergana/"));
  const cwd = process.cwd();
  const load = loader(createRequire(path.join(cwd, "package.json")));

  const api = await load("eslint");
  const ESLint = api && (api.loadESLint ? await api.loadESLint() : api.ESLint);
  if (typeof ESLint !== "function" || ESLint.configType !== "flat") return 3;
  const seen = new Set();
  const options = { cwd, globInputPaths: false };
  if (want.size) options.ruleFilter = ({ ruleId }) => want.has(ruleId) && !!seen.add(ruleId);
  // the ergana/* rules go only on the changed files the project's config lints, as the command line would
  const base = ours.length ? new ESLint({ cwd }) : null;
  const targets = new Map();
  for (const f of base ? files.filter((f) => JS.test(f)) : []) {
    const config = await base.calculateConfigForFile(f);
    if (config) targets.set(path.resolve(cwd, f), config);
  }
  if (targets.size) {
    const config = targets.values().next().value;
    const tsConfig = [...targets].find(([f]) => /\.[cm]?tsx?$/.test(f))?.[1] ?? config;
    const typed = new Set([...targets].filter(([, c]) => typeChecked(c)).map(([f]) => f));
    const ergana = erganaPlugin({
      reactHooks: await registered(config, "react-hooks", "eslint-plugin-react-hooks", load),
      eslintReact: await registered(config, "@eslint-react", "@eslint-react/eslint-plugin", load),
      builtinRules: (await load("eslint/use-at-your-own-risk"))?.builtinRules,
      // from a TypeScript file's config, when one changed: a project may register it for those files only
      typescriptEslint: (await registered(tsConfig, "@typescript-eslint", "@typescript-eslint/eslint-plugin", load)) ??
        (await load("typescript-eslint"))?.plugin, // the meta package, under pnpm the only one the folder resolves
      typeChecked: typed.size > 0,
      // from the first changed file's config that registers it: a project may register it for JSX files only
      jsxA11y: await registered([...targets.values()].find((c) => c.plugins?.["jsx-a11y"]) ?? config, "jsx-a11y",
        "eslint-plugin-jsx-a11y", load),
    });
    const built = ours.filter((id) => Object.hasOwn(ergana.rules, id.slice(7)));
    const errors = (ids) => Object.fromEntries(ids.map((id) => [id, "error"]));
    // a rule that reads types runs only on the files whose config gives them: elsewhere it would throw
    const typedOnly = built.filter((id) => ergana.rules[id.slice(7)].meta?.docs?.requiresTypeChecking);
    options.overrideConfig = [
      { files: [(f) => targets.has(f)], plugins: { ergana }, rules: errors(built.filter((id) => !typedOnly.includes(id))) },
      { files: [(f) => typed.has(f)], rules: errors(typedOnly) },
    ];
  }
  let eslint;
  try {
    eslint = new ESLint(options);
  } catch (error) {
    if (/ruleFilter/.test(String(error?.message))) return 3; // a flat ESLint without ruleFilter
    throw error;
  }
  const results = await eslint.lintFiles(files);
  let problems = 0;
  for (const r of results) {
    delete r.source;
    problems += r.errorCount + r.warningCount;
  }
  process.stdout.write(JSON.stringify(results));
  // with no changed JavaScript file the config lints (a .vue or .css push), no ergana/* rule had a file in its scope
  let missing = want.size ? wanted.filter((id) => !seen.has(id) && (targets.size || !id.startsWith("ergana/"))) : [];
  const linted = [];
  for (const r of missing.length ? results : []) {
    const config = await eslint.calculateConfigForFile(r.filePath);
    if (config) linted.push({ file: r.filePath, config, fatal: r.messages.some((m) => m.fatal) });
  }
  if (linted.some((l) => !l.fatal)) {
    missing = missing.filter((id) => !linted.some((l) => on(l.config.rules?.[id])));
    const objects = missing.length ? await configObjects(eslint, linted.map((l) => l.file)) : null;
    missing = objects
      ? missing.filter((id) => !objects.some((o) => on(o.rules?.[id])))
      : missing.filter((id) => !linted.some((l) => defined(l.config, id)));
    if (missing.length) {
      process.stderr.write(`rule not found or not enabled: ${missing.join(" ")}\n`);
      return problems ? 1 : 2;
    }
  }
  // the files ESLint read with every rule of the list on (checkedLine): a message with no rule is a parse error or an
  // ignored file
  const judged = new Set();
  for (const r of want.size ? results : []) {
    const rules = (await eslint.calculateConfigForFile(r.filePath))?.rules;
    if (rules && wanted.every((id) => on(rules[id])) && r.messages.every((m) => m.ruleId)) judged.add(r.filePath);
  }
  process.stderr.write(checkedLine(files.flatMap((f, i) => (judged.has(path.resolve(cwd, f)) ? [i] : []))));
  return problems ? 1 : 0;
}

main().then(
  (code) => {
    process.exitCode = code;
  },
  (error) => {
    process.stderr.write(`${error?.stack ?? error}\n`);
    process.exitCode = 2;
  },
);
