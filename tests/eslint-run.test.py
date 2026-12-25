#!/usr/bin/env python3
"""An ESLint check of the rule packs run by pack-checks.py through pack-checks/eslint-run.mjs, with the real ESLint of
tests/fixtures/pack-tools (npm ci --ignore-scripts), a real `node` and git:

    python3 tests/eslint-run.test.py

Only the check's rule_filter rules run, with the CLI call's findings for them; an empty list runs the whole config; a
warning fails; an eslint-disable comment for a rule that does not run is no finding; the React pack's ergana/* rules
(pack-checks/eslint-ergana.mjs) run on the project's files, the index-key one on its bench cases, and the TypeScript and RGAA packs' on their bench cases
(the TypeScript pack's only with a typed config); a rule defined nowhere is not run, never passed; an ESLint
without flat config falls back to the CLI call, where the ergana/* rules are not run; Yarn PnP runs it with `yarn node`.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHECKS = os.path.join(ROOT, "plugins", "ergana", "scripts", "pack-checks.py")
RUNNER = os.path.join(ROOT, "plugins", "ergana", "scripts", "pack-checks", "eslint-run.mjs")
TMP = os.path.realpath(tempfile.mkdtemp())
HOME = os.path.join(TMP, "home")
os.mkdir(HOME)
ENV = {"PATH": os.environ["PATH"], "HOME": HOME, "GIT_CONFIG_GLOBAL": "/dev/null"}
FLAGS = ["--format", "json", "--max-warnings", "0", "--no-fix"]
CONFIG = ("export default [{files: ['**/*.js'], linterOptions: {reportUnusedDisableDirectives: 'error'},\n"
          "  rules: {'no-unused-vars': 'error', 'no-console': 'warn', eqeqeq: 'error'}}]\n")
failed = []


def check(name, cond, detail=""):
    if cond:
        print("ok   " + name)
    else:
        print("FAIL %s: %s" % (name, str(detail)[:900]))
        failed.append(name)


def sh(*argv, cwd=None):
    return subprocess.run(argv, cwd=cwd, capture_output=True, text=True, check=True, env=ENV).stdout


def git(top, *args):
    return sh("git", "-C", top, "-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false", *args)


def write(path, text=""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def repo(node_modules, lockfile="package-lock.json", extra=None):
    """A checkout with web/ (CONFIG, its node_modules made by `node_modules`) on main, pushed, then a branch."""
    top = os.path.realpath(tempfile.mkdtemp(dir=TMP))
    bare = top + ".git"
    sh("git", "init", "-q", "--bare", "-b", "main", bare)
    sh("git", "init", "-q", "-b", "main", top)
    base = {".gitignore": "node_modules\n", "web/package.json": '{"name": "web", "private": true}\n',
            "web/" + lockfile: "{}\n", "web/eslint.config.mjs": CONFIG}
    base.update(extra or {})
    for rel, text in base.items():
        write(os.path.join(top, rel), text)
    node_modules(os.path.join(top, "web", "node_modules"))
    git(top, "add", "-A")
    git(top, "commit", "-q", "-m", "base")
    git(top, "remote", "add", "origin", bare)
    git(top, "push", "-q", "-u", "origin", "main")
    git(top, "checkout", "-q", "-b", "feat")
    return top


def change(top, rel, text):
    write(os.path.join(top, rel), text)
    git(top, "add", "-A")
    git(top, "commit", "-q", "-m", "change")


def run_answer(top, rules, env=None, **more):
    """pack-checks.py's whole answer for one ESLint check of `rules` on web/."""
    check_ = {"pack": "react", "check_id": "eslint-react", "kind": "tool", "tool": "eslint", "result": "eslint_json",
              "folders": ["web"], "rule_filter": rules, **more}
    payload = {"top": top, "session_top": top, "checks": [check_], "budget": 120}
    p = subprocess.run([sys.executable, "-I", CHECKS], input=json.dumps(payload), capture_output=True, text=True,
                       env=env or ENV, cwd=top, timeout=300)
    try:
        return json.loads(p.stdout)
    except ValueError:
        return {"results": [{"error": p.stdout + p.stderr}]}


def run_rules(top, rules, env=None):
    return (run_answer(top, rules, env).get("results") or [{}])[0]


def found(r):
    return sorted((f["rule_id"], f["line"]) for f in r.get("findings", []))


TOOLS = os.path.join(TMP, "pack-tools")
shutil.copytree(os.path.join(ROOT, "tests", "fixtures", "pack-tools"), TOOLS)
ci = subprocess.run(["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund"], cwd=TOOLS, capture_output=True,
                    text=True, env=dict(os.environ, HOME=HOME))
if ci.returncode != 0:
    if os.environ.get("CI"):
        check("npm ci of tests/fixtures/pack-tools", False, ci.stderr[-500:])
    else:
        print("skip: npm ci of tests/fixtures/pack-tools failed (%s)" % ci.stderr.strip()[-200:])
        sys.exit(0)
MODULES = os.path.join(TOOLS, "node_modules")


def without(*left_out):
    def node_modules(nm):
        os.mkdir(nm)
        for name in os.listdir(MODULES):
            if name not in left_out:
                os.symlink(os.path.join(MODULES, name), os.path.join(nm, name))
    return node_modules


top = repo(without("eslint-plugin-react-hooks"))
change(top, "web/a.js", "const unused = 1;\nconsole.log(1 == 2);\n")
cli = subprocess.run(["npm", "exec", "--no", "--", "eslint"] + FLAGS + ["--", "a.js"], cwd=os.path.join(top, "web"),
                     capture_output=True, text=True, env=ENV)
want = sorted((m["ruleId"], m["line"]) for m in json.loads(cli.stdout)[0]["messages"] if m["ruleId"] == "eqeqeq")
r = run_rules(top, ["eqeqeq"])
check("one rule gives the CLI call's findings for it, and only them",
      r.get("outcome") == "failed" and found(r) == want == [("eqeqeq", 2)], (r, want, cli.stderr))
r = run_rules(top, [])
check("an empty rule list runs the whole config",
      r.get("outcome") == "failed" and found(r) == [("eqeqeq", 2), ("no-console", 2), ("no-unused-vars", 1)], r)
r = run_rules(top, ["no-console"])
check("a warning fails the check", r.get("outcome") == "failed" and found(r) == [("no-console", 2)], r)
r = run_rules(top, ["no-unused-vars", "no-such-rule"])
check("a finding beside a rule defined nowhere stays failed", r.get("outcome") == "failed"
      and found(r) == [("no-unused-vars", 1)], r)
change(top, "web/a.js", "export const a = 1;\n")
r = run_rules(top, ["eqeqeq", "no-console"])
check("a clean file on core rules passes", r.get("outcome") == "passed" and r.get("exit_code") == 0, r)

change(top, "web/a.js", "// eslint-disable-next-line no-console\nconsole.log(1);\nexport const y = 2; // eslint-disable-line\n")
r = run_rules(top, ["eqeqeq"])
check("eslint-disable comments for rules that do not run are no finding and exit 0",
      r.get("outcome") == "passed" and r.get("exit_code") == 0, r)

for rules in (["no-such-rule"], ["react-hooks/purity"], ["ergana/hooks-static"], ["ergana/no-such-wrapper"]):
    r = run_rules(top, rules)
    check("%s, defined nowhere, is not run (tool_missing)" % rules[0], r.get("outcome") == "tool_missing", r)

change(top, "web/a.js", "export const z = [1].map((x) => { x; });\n")
r = run_rules(top, ["ergana/array-callback-return-map"])
check("an ergana/* rule (eslint-ergana.mjs) fires on the project's files",
      r.get("outcome") == "failed" and found(r) == [("ergana/array-callback-return-map", 1)], r)
r = run_rules(top, ["ergana/array-callback-return-map", "ergana/hooks-static"])
check("an ergana/* rule whose plugin is absent beside one that fires: the finding stays",
      r.get("outcome") == "failed" and found(r) == [("ergana/array-callback-return-map", 1)], r)

change(top, "web/x.ts", "export const n: number = 1;\n")
change(top, "web/a.js", "export const a = 1;\n")
r = run_rules(top, ["ergana/array-callback-return-map"])
check("an ergana/* rule runs only on the files the project's config lints (a .ts file it leaves out is no parse error)",
      r.get("outcome") == "passed", r)
change(top, "web/a.js", "let = ;\n")
r = run_rules(top, ["eqeqeq"])
check("a parse error on a core rule the config turns on stays error", r.get("outcome") == "error", r)
change(top, "web/a.js", "export const a = 1;\ndebugger;\n")
r = run_rules(top, ["no-debugger"])
check("a core rule the config never turns on is not run (tool_missing), not passed, and named (server#4022)",
      r.get("outcome") == "tool_missing" and r.get("unrun_rules") == ["no-debugger"], r)
scoped = repo(lambda nm: os.symlink(MODULES, nm), extra={"web/eslint.config.mjs": CONFIG.replace(
    "]\n", ", {files: ['**/*.jsx'], rules: {'no-debugger': 'error'}}]\n")})
change(scoped, "web/a.js", "export const a = 1;\ndebugger;\n")
r = run_rules(scoped, ["no-debugger"])
check("a rule the config turns on only for files the push does not change passes", r.get("outcome") == "passed", r)
plugin = repo(lambda nm: os.symlink(MODULES, nm), extra={"web/eslint.config.mjs": "import vue from 'eslint-plugin-vue';\n"
              + CONFIG.replace("[{files: ['**/*.js'],", "[{files: ['**/*.js'], plugins: {vue},")})
change(plugin, "web/a.js", "export const a = 1;\n")
r = run_rules(plugin, ["vue/no-dupe-keys"])
check("a plugin rule registered but never turned on is not run (tool_missing), not passed",
      r.get("outcome") == "tool_missing", r)

vue = repo(lambda nm: os.symlink(MODULES, nm), extra={"web/eslint.config.mjs": "import vue from 'eslint-plugin-vue';\n"
           "export default [...vue.configs['flat/essential'], {files: ['**/*.js'], rules: {eqeqeq: 'error'}}]\n"})
change(vue, "web/a.vue", "<template><p>{{ a }}</p></template>\n<script>\nexport default { data() { return { a: 1 } } }\n</script>\n")
r = run_rules(vue, ["ergana/array-callback-return-map", "vue/no-dupe-keys"])
check("a .vue-only push: the ergana/* rules have no file in their scope, not a missing tool", r.get("outcome") == "passed", r)


# The React pack's index-key wrapper, on the pack's bench cases (tests/fixtures/react-index-key, copied from
# ErganaAI/server's bench/react/cases/lists-no-index-key) and a case per constant list the code proves: every good and
# edge file is silent, every bad one alerts on its lines
INDEX_KEY = "ergana/no-array-index-key-data"
INDEX_KEY_CASES = os.path.join(ROOT, "tests", "fixtures", "react-index-key")
INDEX_KEY_FOUND = {"bad": [7], "bad-component-arm": [7], "bad-constant-objects": [11], "bad-from-items": [8],
                   "bad-input-index-arm": [5], "bad-length-reads-data": [6], "bad-nested-input-arm": [7],
                   "bad-repeated-no-id": [8], "bad-constant-address": [9, 10, 11],
                   "bad-list-not-constant": list(range(27, 40)), "bad-nested-changed": [12, 17], "bad-reordered-in-place": [11, 12],
                   "bad-self-reference": [12, 14], "bad-parts-with-id": [12, 13, 14], "bad-outer-index": [8, 9, 10],
                   "bad-literals-changed": [14, 15, 16], "bad-email-repeated": [9],
                   "bad-text-not-constant": list(range(11, 16))}
REACT_CONFIG = (
    "import eslintReact from '@eslint-react/eslint-plugin';\nimport reactHooks from 'eslint-plugin-react-hooks';\n"
    "import tseslint from 'typescript-eslint';\n"
    "export default [{files: ['**/*.tsx'], plugins: {'@eslint-react': eslintReact, 'react-hooks': reactHooks},\n"
    "  languageOptions: {parser: tseslint.parser, parserOptions: {ecmaFeatures: {jsx: true}}}}];\n")


def react_run(path, rule):
    """One case in its own checkout: an answer lists 20 findings at most."""
    top = repo(lambda nm: os.symlink(MODULES, nm), extra={"web/eslint.config.mjs": REACT_CONFIG})
    with open(path, encoding="utf-8") as f:
        change(top, "web/" + os.path.basename(path), f.read())
    return run_rules(top, [rule])


# The React pack's wrappers of the compiler's rules, on the alerts a file proves wrong and the faults beside them
RENDER_CASES = os.path.join(ROOT, "tests", "fixtures", "react-render")
RENDER_FOUND = {"refs-bad": [14, 20, 24, 32, 39, 40, 49, 56, 57, 63, 64, 70, 76, 82], "refs-bad-import-require": [6], "refs-bad-flush": [7],
                "refs-bad-own-debounce": [7], "immutability-bad": [8, 14, 20, 26, 32, 38, 44, 53]}
cases = [(os.path.join(INDEX_KEY_CASES, case), INDEX_KEY, INDEX_KEY_FOUND) for case in sorted(os.listdir(INDEX_KEY_CASES))]
cases += [(os.path.join(RENDER_CASES, case), "ergana/%s-items" % case.split("-")[0], RENDER_FOUND)
          for case in sorted(os.listdir(RENDER_CASES))]
with ThreadPoolExecutor(4) as pool:
    for (path, rule, lines), r in zip(cases, pool.map(lambda c: react_run(*c[:2]), cases)):
        case = os.path.basename(path)
        want = lines.get(case[:-4], [])
        # The compiler may report one line twice.
        got = sorted(set(found(r)))
        check("%s: %s %s" % (rule[7:], case, "alerts on its lines" if want else "is silent"),
              r.get("outcome") == ("failed" if want else "passed") and got == [(rule, n) for n in want], r)


# The TypeScript pack's wrappers, on the pack's bench cases (tests/fixtures/ts-wrappers, copied from ErganaAI/server's
# bench/typescript/cases) and a .tsx case each, with the project's typescript-eslint
CASES = os.path.join(ROOT, "tests", "fixtures", "ts-wrappers")
TSCONFIG = '{"compilerOptions": {"strict": true, "jsx": "react-jsx", "noEmit": true, "skipLibCheck": true},\n' \
    ' "include": ["**/*.ts", "**/*.tsx"]}\n'
TS = ("import tseslint from 'typescript-eslint';\n"
      "export default tseslint.config(tseslint.configs.base, {files: ['**/*.ts', '**/*.tsx']%s});\n")
TYPED = TS % ", languageOptions: {parserOptions: {projectService: true, tsconfigRootDir: import.meta.dirname}}"
NON_NULL, UNBOUND = "ergana/no-non-null-assertion-on-values", "ergana/unbound-method-outside-expect"
UNBOUND_FOUND = [("web/unbound-bad-class-expression.ts", 8), ("web/unbound-bad-component.tsx", 10),
                 ("web/unbound-bad-generic.ts", 10), ("web/unbound-bad-generic.ts", 11), ("web/unbound-bad.ts", 10)]
# React's types, as @types/react declares a ref: a field null until set that the project's code cannot remodel
write(os.path.join(MODULES, "@types", "react", "index.d.ts"),
      "export interface RefObject<T> {\n  current: T | null;\n}\nexport declare function useRef<T>(initial: null): RefObject<T>;\n")


def ts_repo(config, cases=tuple(os.path.join(CASES, case) for case in os.listdir(CASES))):
    top = repo(lambda nm: os.symlink(MODULES, nm), extra={"web/eslint.config.mjs": config, "web/tsconfig.json": TSCONFIG})
    for case in cases:
        for name in os.listdir(case):
            shutil.copy(os.path.join(case, name), os.path.join(top, "web", os.path.basename(case) + "-" + name))
    git(top, "add", "-A")
    git(top, "commit", "-q", "-m", "cases")
    return top


def found_in(r):
    return sorted((f.get("file"), f["line"]) for f in r.get("findings", []))


typed = ts_repo(TYPED)
r = run_rules(typed, [NON_NULL])
check("no-non-null-assertion-on-values: a field a variant may lack fails (optional, | undefined, the project's own"
      " | null, a constrained type parameter, .tsx), its 8 edge cases (a React ref's current, DOM values) and good pass",
      r.get("outcome") == "failed" and found_in(r) == [
          ("web/non-null-bad-component.tsx", 7), ("web/non-null-bad-null.ts", 5), ("web/non-null-bad-null.ts", 10),
          ("web/non-null-bad-null.ts", 13), ("web/non-null-bad-undefined.ts", 8), ("web/non-null-bad.ts", 9),
          ("web/non-null-bad.ts", 11)], r)
r = run_rules(typed, [UNBOUND])
check("unbound-method-outside-expect: a detached class method fails (.ts, .tsx, generic, class expression, destructured), expect(),"
      " reattached, props and object-literal methods and good pass",
      r.get("outcome") == "failed" and found_in(r) == UNBOUND_FOUND, r)
# the uses that cannot lose this: each edge.ts is silent, its bad.ts is the same use where the method is really detached
SAFE_USES = {"compared": [16, 17, 18], "probe": [14, 15, 16, 17, 18], "saved": [14, 18, 23, 27, 30, 31, 34],
             "static": [19, 20, 21, 22, 28]}
for use, lines in SAFE_USES.items():
    r = run_rules(ts_repo(TYPED, [os.path.join(ROOT, "tests", "fixtures", "ts-safe-uses", use)]), [UNBOUND])
    check("unbound-method-outside-expect: %s, silent where the method keeps its this, an alert where it is detached" % use,
          r.get("outcome") == "failed" and found_in(r) == [("web/%s-bad.ts" % use, line) for line in lines], found_in(r) or r)
r = run_rules(typed, [NON_NULL, UNBOUND, "@typescript-eslint/no-explicit-any"])
check("both wrappers in one check beside an upstream rule: both findings",
      r.get("outcome") == "failed" and len(found_in(r)) == 12, r)

untyped = ts_repo(TS % "")
r = run_rules(untyped, [UNBOUND])
check("unbound-method-outside-expect without a typed config is not run (tool_missing), never passed nor a crash",
      r.get("outcome") == "tool_missing", r)
r = run_rules(untyped, [NON_NULL])
check("no-non-null-assertion-on-values without a typed config is not run (tool_missing): names alone cannot tell a"
      " ref's current or a DOM value from a variant's field", r.get("outcome") == "tool_missing", r)


# typescript-eslint scoped to TypeScript files, its parserOptions on every file: a .js file (espree) gets no types
mixed = ts_repo("import tseslint from 'typescript-eslint';\n"
                "export default tseslint.config({files: ['**/*.ts', '**/*.tsx'], extends: [tseslint.configs.base]},\n"
                "  {languageOptions: {parserOptions: {projectService: true, tsconfigRootDir: import.meta.dirname}}});\n")
change(mixed, "web/a.js", "const o = {m() { return this; }};\nexport const f = o.m;\n")
r = run_rules(mixed, [UNBOUND])
check("unbound-method-outside-expect runs on the typed .ts files only: a .js file under typed parserOptions is no crash",
      r.get("outcome") == "failed" and found_in(r) == UNBOUND_FOUND, r)

# A typed config whose tsconfig leaves the tests out: the type checker cannot find the test file. Only that file is not
# checked (an error result beside the others', never passed, its reason in `unchecked`); the other files get every rule.
TESTS_OUT = TSCONFIG.replace('"include": ["**/*.ts", "**/*.tsx"]', '"include": ["**/*.ts", "**/*.tsx"], "exclude": ["test"]')
outside = repo(lambda nm: os.symlink(MODULES, nm), extra={"web/eslint.config.mjs": TYPED, "web/tsconfig.json": TESTS_OUT})
change(outside, "web/test/b.test.ts", "class D {\n  m() { return this; }\n}\nexport const g = new D().m;\n")
change(outside, "web/a.ts", "export const a = 1;\n")
answer = run_answer(outside, [UNBOUND])
outcomes = [r.get("outcome") for r in answer.get("results", [])]
unchecked = answer.get("unchecked") or []
check("a file the type checker cannot find is not checked (error, never passed), the other files pass",
      outcomes == ["passed", "error"] and [u.get("file") for u in unchecked] == ["web/test/b.test.ts"]
      and "not found by the project service" in unchecked[0].get("reason", "") and TMP not in json.dumps(unchecked), answer)
change(outside, "web/a.ts", "class C {\n  m() { return this; }\n}\nexport const f = new C().m;\n")
answer = run_answer(outside, [UNBOUND])
results = answer.get("results", [])
check("beside it, the other files' findings still fail the check, and the file is still not checked",
      [r.get("outcome") for r in results] == ["failed", "error"] and found_in(results[0]) == [("web/a.ts", 4)]
      and [u.get("file") for u in answer.get("unchecked") or []] == ["web/test/b.test.ts"], answer)

# A typed rule skipped for want of type information is not run, beside another rule's findings as when the run passes
any_rule = ts_repo(TS % ", rules: {'@typescript-eslint/no-explicit-any': 'error'}")
change(any_rule, "web/z.ts", "export const z: any = 1;\n")
results = run_answer(any_rule, [UNBOUND, "@typescript-eslint/no-explicit-any"]).get("results", [])
check("unbound-method-outside-expect without a typed config is not run (tool_missing) beside another rule's findings",
      [r.get("outcome") for r in results] == ["failed", "tool_missing"]
      and ("web/z.ts", 1) in found_in(results[0]), results)


bare_js = repo(without("typescript-eslint", "@typescript-eslint", "typescript"))
change(bare_js, "web/a.js", "export const a = 1;\n")
for rules in ([NON_NULL], [UNBOUND]):
    r = run_rules(bare_js, rules)
    check("%s on a project without typescript-eslint is not run (tool_missing)" % rules[0], r.get("outcome") == "tool_missing", r)


# The RGAA pack's jsx-a11y wrappers, on the pack's bench cases (tests/fixtures/rgaa-wrappers, copied from ErganaAI/server's
# bench/rgaa41/cases: each rule's bad, good and edge cases, 7.3's 14 keyboard edges among them) and extra/: the two
# rules no bench case catches, button-has-associated-label's depth of 5 (its text 4 levels deep), and odd JSX. The
# findings are the bench config's own (bench/rgaa41/fixtures/eslint.config.mjs) on the same files.
RGAA_CASES = os.path.join(ROOT, "tests", "fixtures", "rgaa-wrappers")
A11Y = ("import jsxA11y from 'eslint-plugin-jsx-a11y';\nimport tseslint from 'typescript-eslint';\n"
        "export default [{files: ['**/*.tsx'], languageOptions: {parser: tseslint.parser}}, jsxA11y.flatConfigs.recommended];\n")
KEYBOARD = [("web/script-keyboard-pointer-bad.tsx", 3), ("web/script-keyboard-pointer-edge-click-only-with-icon.tsx", 7),
            ("web/script-keyboard-pointer-edge-click-over-mapped-text.tsx", 6),
            ("web/script-keyboard-pointer-edge-click-then-focus.tsx", 3),
            ("web/script-keyboard-pointer-edge-link-no-href.tsx", 2)]
RGAA = {
    "ergana/click-events-have-key-events": KEYBOARD + [("web/extra-noninteractive-bad.tsx", 4), ("web/extra-odd-jsx.tsx", 10),
                                                       ("web/extra-odd-jsx.tsx", 11)],
    "ergana/no-static-element-interactions": KEYBOARD + [("web/extra-odd-jsx.tsx", 9), ("web/extra-odd-jsx.tsx", 11)],
    "ergana/no-noninteractive-element-interactions": [("web/extra-noninteractive-bad.tsx", 4)],
    "ergana/no-noninteractive-tabindex": [("web/extra-tabindex-bad.tsx", 2)],
    "ergana/anchor-has-content": [("web/links-have-name-bad.tsx", 3)],
    "ergana/heading-has-content": [("web/structure-headings-bad.tsx", 4)],
    "ergana/label-has-associated-control": [("web/extra-odd-jsx.tsx", 12), ("web/forms-field-label-bad.tsx", 4)],
    "ergana/alt-text": [("web/extra-odd-jsx.tsx", 14), ("web/images-informative-alt-bad.tsx", 3)],
    "ergana/button-has-associated-label": [("web/forms-button-name-bad.tsx", 6)],
}
rgaa = repo(lambda nm: os.symlink(MODULES, nm), extra={"web/eslint.config.mjs": A11Y})
for case in os.listdir(RGAA_CASES):
    for name in os.listdir(os.path.join(RGAA_CASES, case)):
        shutil.copy(os.path.join(RGAA_CASES, case, name), os.path.join(rgaa, "web", case + "-" + name))
git(rgaa, "add", "-A")
git(rgaa, "commit", "-q", "-m", "cases")
for rule, want in RGAA.items():
    r = run_rules(rgaa, [rule])
    check("%s: the bench config's findings on the RGAA cases, every other case passes" % rule,
          r.get("outcome") == "failed" and found_in(r) == sorted(want), r)
r = run_rules(rgaa, list(RGAA))
check("the nine RGAA wrappers in one check: every finding", r.get("outcome") == "failed"
      and r.get("finding_count") == sum(map(len, RGAA.values())), r)

bare_a11y = repo(without("eslint-plugin-jsx-a11y"))
change(bare_a11y, "web/a.js", "export const z = [1].map((x) => { x; });\n")
r = run_rules(bare_a11y, ["ergana/alt-text", "ergana/array-callback-return-map"])
check("without eslint-plugin-jsx-a11y its wrappers are not built; the other ergana/* rules still run",
      r.get("outcome") == "failed" and found(r) == [("ergana/array-callback-return-map", 1)], r)
r = run_rules(bare_a11y, ["ergana/alt-text"])
check("ergana/alt-text on a project without eslint-plugin-jsx-a11y is not run (tool_missing)",
      r.get("outcome") == "tool_missing", r)
ids = subprocess.run(["node", "--input-type=module", "-e", "import { erganaPlugin } from %s;\n"
                      "console.log(JSON.stringify(Object.keys(erganaPlugin({ builtinRules: new Map() }).rules)))"
                      % json.dumps(os.path.join(os.path.dirname(RUNNER), "eslint-ergana.mjs"))],
                     capture_output=True, text=True)
check("erganaPlugin() without jsxA11y builds no RGAA wrapper, as before", ids.stdout.strip() == "[]", ids)
ids = subprocess.run(["node", "--input-type=module", "-e", "import { erganaPlugin } from %s;\nimport a from %s;\n"
                      "console.log(JSON.stringify(Object.keys(erganaPlugin({ jsxA11y: a }).rules).sort()))"
                      % (json.dumps(os.path.join(os.path.dirname(RUNNER), "eslint-ergana.mjs")),
                         json.dumps(os.path.join(MODULES, "eslint-plugin-jsx-a11y", "lib", "index.js")))],
                     capture_output=True, text=True)
check("erganaPlugin({ jsxA11y }) builds the nine RGAA wrappers",
      ids.stdout.strip() == json.dumps(sorted(r[7:] for r in RGAA)).replace(", ", ","), ids)

# jsx-a11y installed, not registered: the folder's own; registered for .tsx files only and absent from the folder (a
# shared config's dependency): taken from the .tsx file's config, though the .ts file comes first
A11Y_IMPORT = "import jsxA11y from %s;\n" % json.dumps(os.path.join(MODULES, "eslint-plugin-jsx-a11y", "lib", "index.js"))
IMG = "export const I = () => <img src=\"a.png\" />;\n"
unregistered = repo(lambda nm: os.symlink(MODULES, nm), extra={"web/eslint.config.mjs": A11Y.replace(
    ", jsxA11y.flatConfigs.recommended", "")})
change(unregistered, "web/b.tsx", IMG)
r = run_rules(unregistered, ["ergana/alt-text"])
check("jsx-a11y installed but not registered: the folder's own builds the wrappers",
      r.get("outcome") == "failed" and found_in(r) == [("web/b.tsx", 1)], r)
tsx_only = repo(without("eslint-plugin-jsx-a11y"), extra={"web/eslint.config.mjs": A11Y_IMPORT + (
    "import tseslint from 'typescript-eslint';\nexport default [{files: ['**/*.{ts,tsx}'], languageOptions: "
    "{parser: tseslint.parser}}, {...jsxA11y.flatConfigs.recommended, files: ['**/*.tsx']}];\n")})
change(tsx_only, "web/a.ts", "export const a = 1;\n")
change(tsx_only, "web/b.tsx", IMG)
r = run_rules(tsx_only, ["ergana/alt-text"])
check("jsx-a11y registered for .tsx files only: taken from that file's config, not the .ts file's",
      r.get("outcome") == "failed" and found_in(r) == [("web/b.tsx", 1)], r)

# the project's jsx-a11y settings: a component mapped to a button, or made one by its polymorphic prop, is a button
mapped = repo(lambda nm: os.symlink(MODULES, nm), extra={"web/eslint.config.mjs": A11Y.replace(
    "jsxA11y.flatConfigs.recommended]", "jsxA11y.flatConfigs.recommended, {settings: {'jsx-a11y': "
    "{components: {Button: 'button'}, polymorphicPropName: 'as'}}}]")})
change(mapped, "web/b.tsx", "export const B = () => (\n  <>\n    <Button />\n    <Box as=\"button\" />\n"
       "    <Box as=\"div\" />\n  </>\n);\n")
r = run_rules(mapped, ["ergana/button-has-associated-label"])
check("button-has-associated-label reads the project's jsx-a11y settings (components, polymorphicPropName)",
      r.get("outcome") == "failed" and found_in(r) == [("web/b.tsx", 3), ("web/b.tsx", 4)], r)


def old_eslint(nm):
    """An ESLint module with no flat config for eslint-run.mjs; .bin/eslint is the real CLI, for the fallback."""
    write(os.path.join(nm, "eslint", "package.json"), '{"name": "eslint", "main": "index.js"}\n')
    write(os.path.join(nm, "eslint", "index.js"), "exports.ESLint = class ESLint {};\n")
    os.makedirs(os.path.join(nm, ".bin"))
    os.symlink(os.path.join(MODULES, ".bin", "eslint"), os.path.join(nm, ".bin", "eslint"))


# -- the files a result names as checked (tests/checked-files.test.py has the other engines) ---------------------------
def names(r, *paths):
    return r.get("checked_files", []) == sorted(hashlib.sha256(p.encode()).hexdigest() for p in paths)


some = repo(lambda nm: os.symlink(MODULES, nm), extra={"web/eslint.config.mjs": (
    "export default [{ignores: ['ignored.js']}, {files: ['**/*.js'], rules: {eqeqeq: 'error'}},\n"
    "  {files: ['off.js'], rules: {eqeqeq: 'off'}}, {files: ['a.js'], rules: {'no-console': 'warn'}}]\n")})
for rel in ("a", "b", "off", "ignored"):
    write(os.path.join(some, "web", rel + ".js"), "export const x = 1;\n")
write(os.path.join(some, "web", "says.js"), "/* eslint eqeqeq: 0 */\nexport const x = 1;\n")
change(some, "web/bad.js", "export const x = 1 == 2;\n")
r = run_rules(some, ["eqeqeq"])
check("checked files: those with the rule on, not one that turns it off, in the config or a comment, nor an ignored one",
      r.get("outcome") == "failed" and r["findings"][0].get("file") == "web/bad.js"
      and names(r, "web/a.js", "web/b.js", "web/bad.js"), r)
r = run_rules(some, ["eqeqeq", "no-console"])
check("checked files: only those with every rule of the check on", names(r, "web/a.js"), r)
r = run_rules(some, ["eqeqeq", "no-such-rule"])
check("checked files: none, on the failure either, when a rule did not run", r.get("outcome") == "failed" and names(r), r)
change(some, "web/b.js", "const = ;\n")
answer = run_answer(some, ["eqeqeq"])["results"]
check("checked files: a file ESLint cannot parse is left out, its own error result names none",
      [x["outcome"] for x in answer] == ["failed", "error"] and names(answer[0], "web/a.js", "web/bad.js")
      and names(answer[1]), answer)
r = run_rules(some, [])
check("checked files: none when the check runs the whole config", names(r), r)
r = (run_answer(some, ["eqeqeq"], by_message={"eqeqeq": ["item-a"]}).get("results") or [{}])[0]
check("checked files: none for a rule split by message, whose config may no longer hold one of them",
      r.get("outcome") == "passed" and names(r), r)
change(some, "web/ok.tsx", "export const A = () => <p className=\"x\" />;\n")
change(some, "web/broken.tsx", "export const A = () => <p className=\"x\" ;\n")
coded = {"pack": "tw", "check_id": "tw", "kind": "coded", "name": "tailwind-transform-none-reset", "result": "exit_code",
         "folders": ["web"]}
p = subprocess.run([sys.executable, "-I", CHECKS], input=json.dumps(
    {"top": some, "session_top": some, "checks": [coded], "budget": 120}), capture_output=True, text=True, env=ENV, cwd=some)
r = json.loads(p.stdout)["results"][0]
read = [hashlib.sha256(("web/%s.tsx" % n).encode()).hexdigest() in r.get("checked_files", []) for n in ("ok", "broken")]
check("checked files: a coded check leaves out a file TypeScript finds a syntax error in", read == [True, False], r)

old = repo(old_eslint)
change(old, "web/a.js", "const unused = 1;\nconsole.log(1 == 2);\n")
r = run_rules(old, ["eqeqeq"])
check("an ESLint without flat config falls back to the CLI call, same findings",
      r.get("outcome") == "failed" and found(r) == [("eqeqeq", 2)] and names(r), r)
change(old, "web/a.js", "export const a = 1;\n")
r = run_rules(old, ["eqeqeq", "ergana/array-callback-return-map"])
check("on the CLI fallback an ergana/* rule is not run, never passed", r.get("outcome") == "tool_missing", r)

# Yarn PnP: no node_modules, a .pnp.cjs; a fake yarn logs what it is given
BIN = os.path.join(TMP, "bin")
LOG = os.path.join(TMP, "yarn.log")
write(os.path.join(BIN, "yarn"), '#!/bin/sh\nfor a in "$@"; do echo "$a"; done >"%s"\necho "[]"\n' % LOG)
os.chmod(os.path.join(BIN, "yarn"), 0o755)
pnp = repo(lambda nm: None, lockfile="yarn.lock", extra={"web/.pnp.cjs": "// pnp\n"})
change(pnp, "web/a.js", "export const a = 1;\n")
r = run_rules(pnp, ["eqeqeq"], env=dict(ENV, PATH=BIN + os.pathsep + ENV["PATH"]))
with open(LOG) as f:
    args = f.read().split("\n")[:-1]
check("Yarn PnP runs eslint-run.mjs with `yarn node`", args == ["node", RUNNER, "--", "a.js"]
      and r.get("outcome") == "passed", (args, r))

print()
if failed:
    print("FAILED: " + ", ".join(failed))
    sys.exit(1)
print("all ok")
