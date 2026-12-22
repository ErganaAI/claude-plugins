// An ESLint check's run with the project's own ESLint, on the pack's rules only (pack-checks.py runs it).
//
//   node eslint-run.mjs -- <file>...      (in the pack's folder; `yarn node` under Yarn PnP)
//
// stdin:  {"rules": the check's rule_filter}. An empty list runs the whole config, as the command line did.
// stdout: ESLint's JSON (`--format json`), without the files' sources.
// exit:   0 no problem; 1 an error or a warning (the command line's --max-warnings 0); 2 a failure, or "rule not
//         found: <ids>" on stderr when no rule of the list reported anything and some of them exist in no linted
//         file's config (pack-checks.py reads it as a rule that did not run); 3 this ESLint has no flat config or no
//         ruleFilter: pack-checks.py runs the command line instead.
//
// ESLint's ruleFilter skips every other rule of the config, so a run takes the time of the pack's rules, and an
// eslint-disable comment for a rule that does not run is never reported as unused. File names are paths, never globs
// (globInputPaths: false). The packages loaded are fixed names resolved from the folder (createRequire), never names
// from stdin. When the list names `ergana/*` rules, the wrappers of eslint-ergana.mjs are added on top of the project's
// config, built from the react-hooks and @eslint-react plugins the config registers (else the folder's own), and
// ESLint's builtin rules; a wrapper whose upstream rule is absent is not built, and so is reported not found.
import fs from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { erganaPlugin } from "./eslint-ergana.mjs";

const JS = /\.[cm]?[jt]sx?$/;

const loader = (require) => async (name) => {
  try {
    const mod = await import(pathToFileURL(require.resolve(name)).href);
    return mod.default ?? mod;
  } catch {
    return null; // not installed here: the rules it brings are reported not found
  }
};

// Core rules live in the config's "@" plugin (a Map); a plugin's rules are its own properties, never inherited ones.
const defined = (config, id) => {
  const at = id.lastIndexOf("/");
  const rules = config?.plugins?.[at < 0 ? "@" : id.slice(0, at)]?.rules;
  const name = id.slice(at + 1);
  return rules instanceof Map ? rules.has(name) : Object.hasOwn(rules ?? {}, name);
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
  const first = files.find((f) => JS.test(f));
  if (ours.length && first) {
    const config = await new ESLint({ cwd }).calculateConfigForFile(first);
    const ergana = erganaPlugin({
      reactHooks: await registered(config, "react-hooks", "eslint-plugin-react-hooks", load),
      eslintReact: await registered(config, "@eslint-react", "@eslint-react/eslint-plugin", load),
      builtinRules: (await load("eslint/use-at-your-own-risk"))?.builtinRules,
    });
    const rules = Object.fromEntries(ours.filter((id) => Object.hasOwn(ergana.rules, id.slice(7))).map((id) => [id, "error"]));
    options.overrideConfig = [{ files: ["**/*.{js,jsx,ts,tsx,mjs,cjs,mts,cts}"], plugins: { ergana }, rules }];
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
  let kept = 0;
  for (const r of results) {
    delete r.source;
    problems += r.errorCount + r.warningCount;
    kept += r.messages.filter((m) => want.has(m.ruleId)).length;
  }
  process.stdout.write(JSON.stringify(results));
  if (want.size && !kept) {
    let missing = wanted.filter((id) => !seen.has(id));
    let linted = false;
    for (const f of files) {
      if (!missing.length) break;
      const config = await eslint.calculateConfigForFile(f);
      if (!config) continue;
      linted = true;
      missing = missing.filter((id) => !defined(config, id));
    }
    if (linted && missing.length) {
      process.stderr.write(`rule not found: ${missing.join(" ")}\n`);
      return 2;
    }
  }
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
