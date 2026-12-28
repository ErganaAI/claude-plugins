#!/usr/bin/env python3
"""The rule packs' checks at a push (plugins/ergana/scripts/pack-checks.py, pack-checks/*.mjs, pack-install.py and the
gate in ergana-hook.py), against fake package managers on PATH, a real `node`, loopback fake servers and a throwaway
HOME:

    python3 tests/pack-checks.test.py
"""
import atexit
import importlib.util
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import loopback  # noqa: E402
import npm_fixture  # noqa: E402
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN = os.path.join(ROOT, "plugins", "ergana")
SCRIPTS = os.path.join(PLUGIN, "scripts")
CHECKS = os.path.join(SCRIPTS, "pack-checks.py")
INSTALL = os.path.join(SCRIPTS, "pack-install.py")
HOOK = os.path.join(SCRIPTS, "ergana-hook.py")
CODED_NAME = "tailwind-theme-top-level"
CODED_SCRIPT = os.path.join(SCRIPTS, "pack-checks", CODED_NAME + ".mjs")
TMP = os.path.realpath(tempfile.mkdtemp())
# ~5,700 files a run: removed when the run ends, or every run leaves them in $TMPDIR.
atexit.register(shutil.rmtree, TMP, ignore_errors=True)
HOME = os.path.join(TMP, "home")
os.mkdir(HOME)
failed = []


def check(name, cond, detail=""):
    if cond:
        print("ok   " + name)
    else:
        print("FAIL %s: %s" % (name, str(detail)[:600]))
        failed.append(name)


def sh(*argv, cwd=None):
    return subprocess.run(argv, cwd=cwd, capture_output=True, text=True, check=True).stdout


def git(top, *args):
    return sh("git", "-C", top, "-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false", *args)


# -- fake package managers and node, on PATH: they log what they got and answer from files ------------------------
BIN = os.path.join(TMP, "bin")
os.mkdir(BIN)
LOG = os.path.join(TMP, "calls.log")
FAKE = """#!/bin/sh
{ echo "TOOL $(basename "$0")"; echo "CWD $(pwd -P)"; for a in "$@"; do echo "ARG $a"; done; env | grep -E '^(ERGANA|HOME=|PATH=)' | sed 's/^/ENV /'; echo END; } >>"$FAKE_LOG"
[ -n "$FAKE_SLEEP" ] && sleep "$FAKE_SLEEP"
[ -n "$FAKE_OUT" ] && cat "$FAKE_OUT"
[ -n "$FAKE_ERR" ] && cat "$FAKE_ERR" >&2
exit "${FAKE_RC:-0}"
"""
for name in ("pnpm", "yarn", "npm", "node"):
    with open(os.path.join(BIN, name), "w") as f:
        f.write(FAKE)
    os.chmod(os.path.join(BIN, name), 0o755)
REAL_PATH = os.environ["PATH"]
FAKE_PATH = BIN + os.pathsep + REAL_PATH


def calls():
    """The fake tools' log as a list of {tool, cwd, args, env}."""
    out, cur = [], None
    try:
        lines = open(LOG).read().split("\n")
    except OSError:
        return out
    for line in lines:
        if line.startswith("TOOL "):
            cur = {"tool": line[5:], "args": [], "env": []}
        elif cur is not None and line.startswith("CWD "):
            cur["cwd"] = line[4:]
        elif cur is not None and line.startswith("ARG "):
            cur["args"].append(line[4:])
        elif cur is not None and line.startswith("ENV "):
            cur["env"].append(line[4:])
        elif line == "END" and cur is not None:
            out.append(cur)
            cur = None
    return out


def reset():
    try:
        os.remove(LOG)
    except OSError:
        pass


def write(path, text=""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def new_repo(upstream=True, base_files=None):
    """A checkout with web/ (pnpm) and docs/ (npm) projects, pushed to a bare remote on main, then branched."""
    top = os.path.realpath(tempfile.mkdtemp(dir=TMP))
    bare = top + ".git"
    sh("git", "init", "-q", "--bare", "-b", "main", bare)
    sh("git", "init", "-q", "-b", "main", top)
    write(os.path.join(top, "web", "package.json"), "{}")
    write(os.path.join(top, "web", "pnpm-lock.yaml"))
    write(os.path.join(top, "web", "a.tsx"), "export const a = 1\n")
    write(os.path.join(top, "web", "b.ts"), "export const b = 1\n")
    write(os.path.join(top, "docs", "package.json"), "{}")
    write(os.path.join(top, "docs", "package-lock.json"))
    write(os.path.join(top, "docs", "c.js"), "x\n")
    write(os.path.join(top, ".gitignore"), "ignored.js\n")
    for rel, text in (base_files or {}).items():
        write(os.path.join(top, rel), text)
    git(top, "add", "-A")
    git(top, "commit", "-q", "-m", "first")
    git(top, "remote", "add", "origin", bare)
    git(top, "push", "-q", "-u", "origin", "main")
    git(top, "checkout", "-q", "-b", "feat/x")
    return top


def commit(top, files):
    for rel, text in files.items():
        write(os.path.join(top, rel), text)
    git(top, "add", "-A")
    git(top, "commit", "-q", "-m", "change")


def eslint_check(folders=("web",), rule_filter=None, **extra):
    c = {"pack": "nextjs", "check_id": "eslint-next", "kind": "tool", "tool": "eslint", "result": "eslint_json",
         "folders": list(folders)}
    if rule_filter is not None:
        c["rule_filter"] = rule_filter
    c.update(extra)
    return c


def coded_check(folders=("web",), **extra):
    c = {"pack": "tailwind", "check_id": "theme-top-level", "kind": "coded", "name": CODED_NAME,
         "result": "exit_code", "folders": list(folders)}
    c.update(extra)
    return c


def run_checks(top, checks, budget=30, session_top="same", env=None, path=FAKE_PATH, **more):
    e = {"PATH": path, "HOME": HOME, "FAKE_LOG": LOG, "GIT_CONFIG_GLOBAL": "/dev/null"}
    e.update(env or {})
    payload = {"top": top, "session_top": top if session_top == "same" else session_top, "checks": checks,
               "budget": budget, "plugin_root": PLUGIN}
    payload.update(more)
    p = subprocess.run([sys.executable, "-I", CHECKS], input=json.dumps(payload), capture_output=True, text=True,
                       env=e, cwd=top, timeout=budget + 60)
    try:
        return p, json.loads(p.stdout)
    except ValueError:
        return p, {}


def eslint_output(messages, path="/x/web/a.tsx"):
    return json.dumps([{"filePath": path, "messages": messages}])


def out_file(text):
    p = os.path.join(TMP, "out-%d.txt" % time.monotonic_ns())
    write(p, text)
    return p


# -- 1 untrusted server data runs nothing --------------------------------------------------------------------------
top = new_repo()
commit(top, {"web/a.tsx": "export const a = 2\n", "web/-x.tsx": "x\n"})
bad = {
    "tool curl": eslint_check(tool="curl"),
    "tool not a string": eslint_check(tool=["eslint"]),
    "tool npx": eslint_check(tool="npx"),
    "tool path": eslint_check(tool="/usr/bin/eslint"),
    "coded name ../x": coded_check(name="../x"),
    "coded name unknown": coded_check(name="rm-rf"),
    "unknown result kind": eslint_check(result="shell"),
    "unknown kind": eslint_check(kind="shell"),
    "args": eslint_check(args=["--mcp"]),
    "args -c": eslint_check(args=["-c", "./x.js"]),
    "args --fix": eslint_check(args=["--fix"]),
    "argv": eslint_check(argv=["eslint"]),
    "options": eslint_check(options={"fix": True}),
    "path": eslint_check(path="/tmp/eslint"),
    "coded with args": coded_check(args=["--x"]),
    "folder ..": eslint_check(folders=["../x"]),
    "folder absolute": eslint_check(folders=["/etc"]),
}
for name, c in bad.items():
    reset()
    p, out = run_checks(top, [c])
    check("runs nothing: " + name, calls() == [] and out.get("results") == [] and "not_run" in out.get("notes", []),
          (calls(), out, p.stderr))
reset()
outside = os.path.join(TMP, "outside")
write(os.path.join(outside, "package.json"), "{}")
write(os.path.join(outside, "z.ts"), "1\n")
os.symlink(outside, os.path.join(top, "linked"))
git(top, "add", "-A")
git(top, "commit", "-q", "-m", "link")
p, out = run_checks(top, [eslint_check(folders=["linked"])])
check("runs nothing: folder symlink escaping the checkout", calls() == [] and "not_run" in out.get("notes", []),
      (calls(), out))
reset()
other = new_repo()
p, out = run_checks(top, [eslint_check()], session_top=other)
check("runs nothing: push in a checkout that is not the session's", calls() == [] and "not_run" in out.get("notes", []),
      (calls(), out))
reset()
p, out = run_checks(top, [eslint_check()])
c = calls()
check("file names starting with - go after --", len(c) == 1 and c[0]["args"][-3:] == ["--", "-x.tsx", "a.tsx"], c)

# -- 2 environment ------------------------------------------------------------------------------------------------
reset()
run_checks(top, [eslint_check()], env={"ERGANA_TOKEN": "SECRET-1", "ERGANA_ORIGIN": "http://x", "ERGANA_AUTH_TEST": "1"})
c = calls()
envs = c[0]["env"] if c else []
check("child env has no ERGANA_*", c and not any(e.startswith("ENV ERGANA") or "ERGANA" in e for e in envs), envs)
check("child env keeps PATH and HOME", c and any(e.startswith("HOME=") for e in envs) and any(e.startswith("PATH=") for e in envs), envs)

# -- 3 templates by lockfile ---------------------------------------------------------------------------------------
FLAGS = ["--format", "json", "--max-warnings", "0", "--no-fix", "--"]
reset()
commit(top, {"web/a.tsx": "export const a = 3\n", "docs/c.js": "y\n", "web/-x.tsx": "y\n"})
git(top, "push", "-q", "-u", "origin", "feat/x")
commit(top, {"web/a.tsx": "export const a = 4\n", "docs/c.js": "z\n", "web/a.css": "a{}\n"})
run_checks(top, [eslint_check(folders=["web", "docs"], rule_filter=["react/jsx-key"])])
c = calls()
by = {x["tool"]: x for x in c}
check("pnpm-lock.yaml gives pnpm exec", by.get("pnpm", {}).get("args") == ["exec", "eslint"] + FLAGS + ["a.css", "a.tsx"], c)
check("package-lock.json gives npm exec --no --", by.get("npm", {}).get("args") == ["exec", "--no", "--", "eslint"] + FLAGS + ["c.js"], c)
check("never npx", not any(x["tool"] in ("npx", "dlx") for x in c))
check("rule_filter never in argv", not any("jsx-key" in a for x in c for a in x["args"]), c)
reset()
write(os.path.join(top, "web", "yarn.lock"))
os.remove(os.path.join(top, "web", "pnpm-lock.yaml"))
git(top, "add", "-A")
git(top, "commit", "-q", "-m", "yarn")
run_checks(top, [eslint_check(folders=["web"])])
c = calls()
check("yarn.lock gives yarn exec", c and c[0]["tool"] == "yarn" and c[0]["args"][:2] == ["exec", "eslint"], c)
reset()
run_checks(top, [coded_check()])
c = calls()
check("coded command is the template, node, the plugin's script, --, files",
      c and c[0]["tool"] == "node" and c[0]["args"] == [CODED_SCRIPT, "--", "a.css"], c)

# -- 8 cwd is the pack's folder -----------------------------------------------------------------------------------
reset()
run_checks(top, [eslint_check(folders=["web"])])
c = calls()
check("child cwd is the pack's folder, files relative to it",
      c and c[0]["cwd"] == os.path.join(top, "web") and all(not os.path.isabs(a) for a in c[0]["args"][-2:]), c)

# -- 4 changed files only, the 2,000 cap ---------------------------------------------------------------------------
top2 = new_repo()
commit(top2, {"web/a.tsx": "export const a = 9\n", "web/a.css": "a{}\n"})
reset()
run_checks(top2, [eslint_check(folders=["web", "docs"])])
c = calls()
check("a folder with no changed file is skipped", [x["cwd"] for x in c] == [os.path.join(top2, "web")], c)
check("an unchanged file is not passed", c and "b.ts" not in c[0]["args"] and "a.tsx" in c[0]["args"], c)
commit(top2, {"web/gen/f%d.ts" % i: "1\n" for i in range(2005)})
reset()
p, out = run_checks(top2, [eslint_check(folders=["web"])])
c = calls()
check("at most 2,000 files are parsed, with a warning", c and len([a for a in c[0]["args"] if a.endswith(".ts") or a.endswith(".tsx")]) <= 2000
      and "capped" in out.get("notes", []), (out, len(c)))

# -- 5 time ---------------------------------------------------------------------------------------------------------
reset()
t0 = time.monotonic()
p, out = run_checks(top2, [eslint_check(folders=["web"]), coded_check(folders=["web"])], budget=1,
                    env={"FAKE_SLEEP": "30"})
took = time.monotonic() - t0
res = out.get("results", [])
check("a sleeping check is killed past its budget: timed_out, time_budget_exhausted", took < 20 and
      [r["outcome"] for r in res] == ["timed_out"] and out.get("time_budget_exhausted") is True, (took, out))
check("no second check starts once the budget is gone", len(calls()) == 1, calls())

# -- 6 eslint results -------------------------------------------------------------------------------------------------
top3 = new_repo()
commit(top3, {"web/a.tsx": "export const a = 9\n"})
msg = lambda rule, i=1: {"ruleId": rule, "line": i, "message": "m" * 300, "severity": 2}


def eslint(rc, out_text="", err_text="", rule_filter=None, folder="web"):
    reset()
    env = {"FAKE_RC": str(rc), "FAKE_OUT": out_file(out_text), "FAKE_ERR": out_file(err_text)}
    p, out = run_checks(top3, [eslint_check(folders=[folder], rule_filter=rule_filter)], env=env)
    return (out.get("results") or [{}])[0]


r = eslint(1, eslint_output([msg("react/jsx-key", 4)], path=os.path.join(top3, "web", "a.tsx")))
check("eslint exit 1 with a rule message: failed with its rule_id and repo-relative file",
      r.get("outcome") == "failed" and r["findings"][0]["rule_id"] == "react/jsx-key"
      and r["findings"][0]["file"] == "web/a.tsx" and r["findings"][0]["line"] == 4
      and len(r["findings"][0]["message"]) == 200 and r.get("folder") == "web" and r.get("pack") == "nextjs"
      and r.get("check_id") == "eslint-next", r)
r = eslint(1, eslint_output([{"ruleId": None, "message": "parse", "severity": 2}]))
check("eslint exit 1 with no ruleId message: passed", r.get("outcome") == "passed", r)
r = eslint(0, eslint_output([]))
check("eslint exit 0: passed", r.get("outcome") == "passed", r)
r = eslint(2, "", "Oops! Something went wrong! :(")
check("eslint exit 2: error", r.get("outcome") == "error", r)
r = eslint(1, "not json")
check("unparsable output: error", r.get("outcome") == "error", r)
msgs = [msg("other/rule-%d" % i, i + 1) for i in range(22)] + [msg("react/jsx-key", 30 + i) for i in range(3)]
r = eslint(1, eslint_output(msgs), rule_filter=["react/jsx-key"])
check("rule_filter applies before the 20-finding cap: exactly the 3 inside",
      r.get("outcome") == "failed" and [f["rule_id"] for f in r["findings"]] == ["react/jsx-key"] * 3, r)
check("finding_count after the rule filter: 3, not 25", r.get("finding_count") == 3, r)
msgs = [msg("react/jsx-key", i + 1) for i in range(25)] + [msg("react/no-danger", 40 + i) for i in range(2)] \
    + [msg("other/rule", 50)]
r = eslint(1, eslint_output(msgs), rule_filter=["react/jsx-key", "react/no-danger"])
check("rule_counts (server#4026): a failed result counts its findings per rule, after the rule filter, before the cap",
      r.get("outcome") == "failed" and len(r["findings"]) == 20 and r.get("finding_count") == 27
      and r.get("rule_counts") == {"react/jsx-key": 25, "react/no-danger": 2}, r)
r = eslint(0, eslint_output([]), rule_filter=["react/jsx-key"])
check("rule_counts: none on a result that did not fail", r.get("outcome") == "passed" and "rule_counts" not in r, r)
own = [dict(msg("no-restricted-syntax", i + 1), message="The project bans this.") for i in range(20)]
ours = dict(msg("no-restricted-syntax", 40), message="custom-variant-directive: use @custom-variant")
reset()
env = {"FAKE_RC": "1", "FAKE_OUT": out_file(eslint_output(own + [ours])), "FAKE_ERR": out_file("")}
by = {"no-restricted-syntax": ["custom-variant-directive", "custom-variant"]}
r = (run_checks(top3, [eslint_check(rule_filter=["no-restricted-syntax"], by_message=by)], env=env)[1].get("results")
     or [{}])[0]
check("by_message applies before the 20-finding cap: 20 project findings, the pack's one kept",
      r.get("outcome") == "failed" and [f["line"] for f in r["findings"]] == [40] and r.get("finding_count") == 1, r)
reset()
env["FAKE_OUT"] = out_file(eslint_output(own))
r = (run_checks(top3, [eslint_check(rule_filter=["no-restricted-syntax"], by_message=by)], env=env)[1].get("results")
     or [{}])[0]
check("by_message: only the project's own findings: passed", r.get("outcome") == "passed", r)
reset()
r = (run_checks(top3, [eslint_check(rule_filter=["no-restricted-syntax"])], env=env)[1].get("results") or [{}])[0]
check("no by_message (an older server): every finding of the rule, as before",
      r.get("outcome") == "failed" and r.get("finding_count") == 20, r)
long = "plugin/" + "x" * 90  # a rule id past 80 characters: the server's by_message key is it cut at 80
reset()
env["FAKE_OUT"] = out_file(eslint_output([dict(msg(long, 7), message="custom-variant: use @custom-variant")]))
r = (run_checks(top3, [eslint_check(rule_filter=[long], by_message={long[:80]: ["custom-variant"]})], env=env)[1]
     .get("results") or [{}])[0]
check("by_message keyed by a rule id cut at 80: runs and keeps the pack's finding",
      r.get("outcome") == "failed" and [f["line"] for f in r["findings"]] == [7], r)
for bad in ({"other/rule": ["x"]}, {"no-restricted-syntax": "x"}, {"no-restricted-syntax": ["a b"]}, ["x"]):
    reset()
    p, out = run_checks(top3, [eslint_check(rule_filter=["no-restricted-syntax"], by_message=bad)], env=env)
    check("a malformed by_message runs nothing: %r" % (bad,), "not_run" in out.get("notes", []) and not out.get("results"), out)
r = eslint(1, eslint_output([msg("r%d" % i, i + 1) for i in range(25)]))
check("no filter: at most 20 findings", len(r.get("findings", [])) == 20, r)
check("finding_count is the count before the cap, after the filter", r.get("finding_count") == 25, r)

# -- Vue files, parse errors, files ESLint does not lint, paths -----------------------------------------------------
commit(top3, {"web/v.vue": "<template><div/></template>\n"})
r = eslint(0, eslint_output([], path=os.path.join(top3, "web", "v.vue")))
c = calls()
check("a changed .vue file reaches ESLint after --", c and "--" in c[0]["args"] and "v.vue" in c[0]["args"][c[0]["args"].index("--"):], c)
r = eslint(1, eslint_output([{"ruleId": None, "fatal": True, "message": "Parsing error: x", "line": 1, "severity": 2}],
                            path=os.path.join(top3, "web", "v.vue")))
check("a fatal ESLint message (a parse error) with exit 1: error, never passed", r.get("outcome") == "error", r)
r = eslint(1, eslint_output([{"ruleId": None, "fatal": True, "message": "Parsing error: x", "severity": 2},
                             msg("react/jsx-key", 2)], path=os.path.join(top3, "web", "v.vue")))
check("a finding beside a parse error: failed", r.get("outcome") == "failed" and r["findings"][0]["rule_id"] == "react/jsx-key", r)
NOCONF = {"ruleId": None, "severity": 1, "message": "File ignored because no matching configuration was supplied."}
two = json.dumps([{"filePath": os.path.join(top3, "web", "a.tsx"), "messages": [NOCONF]},
                  {"filePath": os.path.join(top3, "web", "v.vue"), "messages": []}])
r = eslint(1, two)
check("one file unconfigured beside a clean linted file: passed", r.get("outcome") == "passed", r)
r = eslint(1, json.dumps([{"filePath": os.path.join(top3, "web", "a.tsx"), "messages": [NOCONF]}]))
check("every file unconfigured: tool_missing", r.get("outcome") == "tool_missing", r)
r = eslint(1, json.dumps([{"filePath": os.path.join(top3, "web", "a.css"), "messages": [NOCONF]}]))
check("an unconfigured .css file alone (the project lints no CSS): passed, never tool_missing", r.get("outcome") == "passed", r)
r = eslint(1, json.dumps([{"filePath": os.path.join(top3, "web", "A.CSS"), "messages": [NOCONF]}]))
check("an unconfigured .CSS file alone, its extension in capitals: passed too", r.get("outcome") == "passed", r)
r = eslint(1, eslint_output([msg("no-restricted-syntax", 3)], path=os.path.join(top3, "web", "a.css")))
check("a finding in a .css file the project lints: failed", r.get("outcome") == "failed" and r["findings"][0]["rule_id"] == "no-restricted-syntax", r)
for label, path in (("outside the checkout", "/elsewhere/web/a.tsx"), ("a relative path out of it", "../../../etc/passwd")):
    r = eslint(1, eslint_output([msg("react/jsx-key", 4)], path=path))
    check("a finding in a file %s keeps no file" % label,
          r.get("outcome") == "failed" and r["findings"] and "file" not in r["findings"][0], r)
r = eslint(1, eslint_output([msg("react/jsx-key", 4)], path="a.tsx"))
check("a relative path inside the checkout becomes repo-relative",
      r.get("outcome") == "failed" and r["findings"][0].get("file") == "web/a.tsx", r)
big = [{"filePath": os.path.join(top3, "web", "a.tsx"), "source": "x" * 3000000,
        "messages": [{"ruleId": "react/jsx-key", "line": 2, "message": "m"}]}]
r = eslint(1, json.dumps(big))
check("a large ESLint JSON (over 1 MB) is parsed, not truncated into a pass", r.get("outcome") == "failed", r.get("outcome"))
reset()
p, out = run_checks(top3, [eslint_check(folders=["./web"])], env={"FAKE_RC": "0", "FAKE_OUT": out_file(eslint_output([]))})
check("a folder written ./web is normalised and run", len(calls()) == 1 and out["results"][0]["folder"] == "web", (calls(), out))
NOT_FOUND = {
    "pnpm": ("web", ' ERR_PNPM_RECURSIVE_EXEC_FIRST_FAIL  Command "eslint" not found'),
    "pnpm command not found": ("web", "sh: eslint: command not found"),
    "npm": ("docs", "npm error could not determine executable to run"),
    "npm not found": ("docs", "npm error eslint: not found"),
    "eslint module": ("web", "Error: Cannot find module 'eslint-config-next'"),
}
for name, (folder, err) in NOT_FOUND.items():
    commit(top3, {folder + "/touch.ts": name + "\n"})
    r = eslint(1, "", err, folder=folder)
    check("not found (%s): tool_missing" % name, r.get("outcome") == "tool_missing", r)
os.remove(os.path.join(top3, "web", "pnpm-lock.yaml"))
commit(top3, {"web/yarn.lock": "", "web/touch.ts": "yarn\n"})
r = eslint(1, "", 'error Command "eslint" not found.')
check("not found (yarn): tool_missing", r.get("outcome") == "tool_missing", r)
reset()
GITONLY = os.path.join(TMP, "git-only")
os.mkdir(GITONLY)
os.symlink(shutil.which("git"), os.path.join(GITONLY, "git"))
p, out = run_checks(top3, [eslint_check()], path=GITONLY)
check("no package manager on PATH: tool_missing", (out.get("results") or [{}])[0].get("outcome") == "tool_missing", out)

# -- 7 coded checks through pack-checks.py: the exit code is the outcome --------------------
# typescript for the Tailwind coded checks (and, next to them, the helper that runs one script directly)
TS_DIR = npm_fixture.install("typescript", check, os.path.join(TMP, "ts"))
TS = os.path.join(TS_DIR or "", "node_modules", "typescript")
have_ts = TS_DIR is not None


def coded(script, folder, *files):
    return subprocess.run(["node", script, "--"] + list(files), cwd=folder, capture_output=True, text=True,
                          env={"PATH": REAL_PATH, "HOME": HOME})

# through pack-checks: exit 1 is failed with findings, exit 2 with tool_missing is tool_missing, other exit 2 is error
top4 = new_repo()
commit(top4, {"web/a.tsx": "export const a = 5\n", "web/a.css": "a{}\n"})
for rc, err, want in ((1, "", "failed"), (0, "", "passed"), (2, "tool_missing: typescript", "tool_missing"),
                       (2, "boom", "error")):
    reset()
    out_text = eslint_output([{"ruleId": CODED_NAME, "line": 2, "message": "m"}], path=os.path.join(top4, "web", "a.tsx")) if rc == 1 else ""
    p, out = run_checks(top4, [coded_check()], env={"FAKE_RC": str(rc), "FAKE_OUT": out_file(out_text), "FAKE_ERR": out_file(err)})
    r = (out.get("results") or [{}])[0]
    check("coded exit %d (%s) is %s" % (rc, err or "-", want), r.get("outcome") == want and r.get("exit_code") == rc, r)
    if want == "failed":
        check("coded findings carry rule_id and file", r["findings"][0]["rule_id"] == CODED_NAME
              and r["findings"][0]["file"] == "web/a.tsx", r)

# -- the gate in ergana-hook.py and the server's answers -----------------------------------------------------------
class Fake:
    def __init__(self):
        self.calls, self.answers, self.down, self.slow = [], {}, False, {}
        outer = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                body = json.loads(raw)
                name = body["params"]["name"]
                outer.calls.append({"tool": name, "arguments": body["params"]["arguments"]})
                time.sleep(outer.slow.get(name, 0))
                answer = outer.answers.get(name, "{}")
                if callable(answer):  # an answer that depends on the call's arguments
                    answer = answer(body["params"]["arguments"])
                if answer == "HTTP500":
                    data = b"{}"
                    self.send_response(500)
                else:
                    data = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": answer}],
                                                                              "isError": False}}).encode()
                    self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.httpd = loopback.Server(("127.0.0.1", 0), H)
        self.httpd.daemon_threads = True
        self.origin = "http://127.0.0.1:%d" % self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def named(self, tool):
        return [c for c in self.calls if c["tool"] == tool]


srv = Fake()
d = os.path.join(HOME, ".config", "ergana", srv.origin.split("//")[1].replace(":", "_"))
os.makedirs(d, mode=0o700, exist_ok=True)
with open(os.path.join(d, "acme"), "w") as f:
    json.dump({"access": "TOKEN-1", "refresh": "R", "expires_at": int(time.time()) + 3600, "origin": srv.origin}, f)


def gate_repo():
    top = new_repo()
    write(os.path.join(top, ".ergana"), "workspace = acme\n")
    git(top, "add", "-A")
    git(top, "commit", "-q", "-m", "ergana")
    git(top, "push", "-q", "-u", "origin", "feat/x")
    commit(top, {"web/a.tsx": "export const a = 7\n"})
    return top


def hook(tool, args, cwd, stdin, origin=None, timeout=90, extra_env=None):
    env = {"PATH": FAKE_PATH, "HOME": HOME, "ERGANA_AUTH_TEST": "1", "ERGANA_AUTH_KEYCHAIN": "0",
           "ERGANA_ORIGIN": origin or srv.origin, "LANG": "en_US.UTF-8", "GIT_CONFIG_GLOBAL": "/dev/null",
           "CLAUDE_PROJECT_DIR": cwd, "FAKE_LOG": LOG}
    env.update(extra_env or {})
    return subprocess.run([sys.executable, "-I", HOOK, tool, str(timeout)] + args, input=json.dumps(stdin),
                          capture_output=True, text=True, env=env, cwd=cwd, timeout=timeout + 20)


PUSH = ["agent_type=.agent_type", "agent_id=.agent_id", "command=.tool_input.command"]


def push(top, answers, env=None, origin=None):
    srv.calls.clear()
    srv.answers = answers
    reset()
    return hook("before_edit", PUSH, top, {"session_id": "s1", "cwd": top, "agent_type": "main",
                                           "tool_input": {"command": "git push"}}, origin=origin, extra_env=env)


CHECK_WIRE = {"pack": "nextjs", "check_id": "eslint-next", "kind": "tool", "tool": "eslint", "result": "eslint_json",
              "folders": ["web"], "rule_filter": ["react/jsx-key"]}
top5 = gate_repo()
failing = {"FAKE_RC": "1", "FAKE_OUT": out_file(eslint_output([msg("react/jsx-key", 3)], path=os.path.join(top5, "web", "a.tsx")))}
LINE = "Ergana › A check of your rule packs failed."
p = push(top5, {"before_edit": json.dumps({"pack_checks": [CHECK_WIRE]}),
                "report_pack_checks": json.dumps({"decision": "refuse", "message": LINE, "additionalContext": "- web/a.tsx:3 key"})},
         env=failing)
out = json.loads(p.stdout) if p.stdout.strip() else {}
h = out.get("hookSpecificOutput", {})
check("refuse blocks the push with the server's line and the findings as additionalContext",
      p.returncode == 0 and h.get("permissionDecision") == "deny" and h.get("permissionDecisionReason") == LINE
      and h.get("additionalContext") == "- web/a.tsx:3 key" and h.get("hookEventName") == "PreToolUse", (p.stdout, p.stderr))
check("pack_checks never reaches Claude Code's output", "pack_checks" not in p.stdout)
reports = srv.named("report_pack_checks")
check("one report_pack_checks per push, with the results, no command", len(reports) == 1
      and reports[0]["arguments"]["results"][0]["outcome"] == "failed"
      and reports[0]["arguments"]["results"][0]["findings"][0]["rule_id"] == "react/jsx-key"
      and reports[0]["arguments"]["results"][0]["finding_count"] == 1
      and isinstance(reports[0]["arguments"].get("duration_ms"), int) and reports[0]["arguments"]["duration_ms"] >= 0
      and reports[0]["arguments"]["session_id"] == "s1" and "command" not in json.dumps(reports[0])
      # #2684: judged for the pushed repository, the same origin before_edit names
      and reports[0]["arguments"].get("repo") and reports[0]["arguments"]["repo"] == srv.named("before_edit")[-1]["arguments"].get("repo"),
      reports)
p = push(top5, {"before_edit": json.dumps({"pack_checks": [CHECK_WIRE]}), "report_pack_checks": json.dumps({"decision": "allow"})},
         env={"FAKE_RC": "0", "FAKE_OUT": out_file(eslint_output([]))})
check("allow lets the push through", p.returncode == 0 and "deny" not in p.stdout and "pack_checks" not in p.stdout, p.stdout)
ADVISED = "Ergana › A check of your rule packs failed (advisory): the push goes through."
p = push(top5, {"before_edit": json.dumps({"pack_checks": [CHECK_WIRE]}),
                "report_pack_checks": json.dumps({"decision": "allow", "message": ADVISED, "additionalContext": "- web/a.tsx:3 key"})},
         env=failing)
out = json.loads(p.stdout) if p.stdout.strip() else {}
h = out.get("hookSpecificOutput", {})
check("advisory (DR-0463.D1): the push goes through, the findings reach the agent, the line the developer",
      p.returncode == 0 and "permissionDecision" not in h and h.get("additionalContext") == "- web/a.tsx:3 key"
      and h.get("hookEventName") == "PreToolUse" and ADVISED in out.get("systemMessage", ""), (p.stdout, p.stderr))
p = push(top5, {"before_edit": json.dumps({"pack_checks": [CHECK_WIRE]}), "report_pack_checks": "HTTP500"}, env=failing)
check("a failing report_pack_checks prints the could-not-reach line and exits 1 (the push goes through)",
      p.returncode == 1 and p.stderr.strip().startswith("Ergana ›") and "deny" not in p.stdout, (p.returncode, p.stdout, p.stderr))
deny_first = json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                  "permissionDecisionReason": "Ergana › paused"}, "pack_checks": [CHECK_WIRE]})
p = push(top5, {"before_edit": deny_first}, env=failing)
check("a first answer that denies skips the checks and the report", calls() == [] and not srv.named("report_pack_checks")
      and "pack_checks" not in p.stdout and "paused" in p.stdout, (p.stdout, calls()))
p = push(top5, {"before_edit": json.dumps({"pack_checks": []})}, env=failing)
check("empty pack_checks: exit as today, no run, no report", calls() == [] and not srv.named("report_pack_checks")
      and "pack_checks" not in p.stdout, (p.stdout, calls()))
p = push(top5, {"before_edit": "{}", "plugin_settings": json.dumps({"rule_packs": []})}, env=failing)
check("no pack_checks: output unchanged", p.stdout.strip() == "{}" and calls() == [], (p.stdout, calls()))
p = push(top5, {"before_edit": json.dumps({"systemMessage": "Ergana › update", "pack_checks": [CHECK_WIRE]}),
                "report_pack_checks": json.dumps({"decision": "allow", "message": "Ergana › Rule pack checks skipped: time limit reached."})},
         env={"FAKE_SLEEP": "1", "FAKE_RC": "0", "FAKE_OUT": out_file(eslint_output([]))})
out = json.loads(p.stdout)
check("the server's warning joins the system message, the push is allowed", "time limit reached" in out.get("systemMessage", "")
      and "Ergana › update" in out["systemMessage"] and "hookSpecificOutput" not in out, p.stdout)
# the line of the note `unparsed` is true of a dotfile no engine reads, whatever the rule's language
top_dot = gate_repo()
commit(top_dot, {"web/.storybook/preview.tsx": "useX()\n"})
DOT_WIRE = {"pack": "nextjs", "check_id": "hook", "kind": "pattern", "engine": 1, "result": "exit_code", "folders": ["web"], "rule": {
    "engine": 1, "language": "js", "files": {"extensions": [".tsx"]}, "report": {"node": {"call": {"callee": {"equals": "useX"}}}}}}
for lang, said in (("en_US.UTF-8", "hidden files"), ("fr_FR.UTF-8", "fichiers cachés")):
    p = push(top_dot, {"before_edit": json.dumps({"pack_checks": [DOT_WIRE]}), "report_pack_checks": json.dumps({"decision": "allow"})},
             env={"LANG": lang, "LC_ALL": lang})
    out = json.loads(p.stdout or "{}")
    check("a pushed dotfile of a JS rule: the line names hidden files, not PostgreSQL (%s)" % lang[:2],
          said in out.get("systemMessage", "") and "PostgreSQL" not in out["systemMessage"], (p.stdout, p.stderr))
bad_wire = dict(CHECK_WIRE, args=["--fix"])
p = push(top5, {"before_edit": json.dumps({"pack_checks": [bad_wire]})}, env=failing)
check("a check with an argument prints the could-not-run line and runs nothing", calls() == [] and "could not run" in p.stdout
      and not srv.named("report_pack_checks"), (p.stdout, calls()))
# the checked repository is byte-identical after a run
def snapshot(top):
    return git(top, "status", "--porcelain", "--ignored") + sh("find", top, "-not", "-path", "*/.git/*", "-type", "f") + \
        sh("git", "-C", top, "rev-parse", "HEAD", "HEAD^{tree}")


before = snapshot(top5)
push(top5, {"before_edit": json.dumps({"pack_checks": [CHECK_WIRE]}), "report_pack_checks": json.dumps({"decision": "allow"})}, env=failing)
check("no hook, file or setting is written to the checked repository", snapshot(top5) == before)
# the push names its projects' folders to before_edit (pack_folders): the server serves pack_checks for those only
NEXT_PACK = {"pack": "nextjs", "applies_to": {"file": "package.json", "json_has_any": ["dependencies.next"], "max_depth": 3,
                                               "ignore": ["node_modules"]},
             "detect": {"file": "package.json", "json_has_any": ["devDependencies.eslint"]}}
SETTINGS = {"plugin_settings": json.dumps({"rule_packs": [NEXT_PACK]})}
NEXT = json.dumps({"dependencies": {"next": "15"}})
top7 = gate_repo()
commit(top7, {"web/package.json": NEXT, "docs/package.json": NEXT})
push(top7, dict(SETTINGS, before_edit="{}"))
sent = srv.named("before_edit")
check("a push sends pack_folders: the folder of the nearest package.json of each file it changes",
      sent and sent[0]["arguments"].get("pack_folders") == ["docs", "web"], sent)
# #2684: the packs are those of the pushed checkout's repository, never the session's last reported one
check("a push learns the packs on from plugin_settings for the session and the pushed repository",
      sent and sent[0]["arguments"].get("repo")
      and [{k: v for k, v in c["arguments"].items() if k != "plugin_version"} for c in srv.named("plugin_settings")]
      == [{"session_id": "s1", "repo": sent[0]["arguments"]["repo"]}], srv.named("plugin_settings"))
commit(top7, {"package.json": NEXT, "docs/guide/c.md": "x\n", "web/app/page.tsx": "x\n", "notes.txt": "x\n",
              "web/node_modules/x/package.json": NEXT, "web/node_modules/x/i.js": "x\n"})
git(top7, "rm", "-q", "docs/c.js")
git(top7, "commit", "-q", "-m", "drop")
push(top7, dict(SETTINGS, before_edit="{}"))
sent = srv.named("before_edit")
check("pack_folders: once each, sorted, '.' for the root, repo-relative, no ignored folder",
      sent and sent[0]["arguments"].get("pack_folders") == [".", "docs", "web"], sent)
folders7 = (sent[0]["arguments"].get("pack_folders") if sent else None) or ["/"]
check("pack_folders never carries an absolute path", not any(os.path.isabs(f) or top7 in f for f in folders7), sent)
for answer, why in (("HTTP500", "plugin_settings failing"), (json.dumps({"rule_packs": []}), "no pack on")):
    p = push(top7, {"before_edit": "{}", "plugin_settings": answer})
    sent = srv.named("before_edit")
    check("%s: the push sends pack_folders [] and goes through" % why,
          p.returncode == 0 and sent and sent[0]["arguments"].get("pack_folders") == [], (p.returncode, sent))
# R2: packs not learned (plugin_settings failing, or past its budget) never skip the checks silently: the push
# goes through with the not-run line; only an answer with no pack on sends [] with no line
NOT_RUN = "Ergana › a rule pack check could not run"
for answer, slow, why in (("HTTP500", 0, "plugin_settings failing"),
                          (SETTINGS["plugin_settings"], 20, "plugin_settings past its budget")):
    srv.slow = {"plugin_settings": slow}
    p = push(top7, {"before_edit": "{}", "plugin_settings": answer})
    srv.slow = {}
    out = json.loads(p.stdout) if p.stdout.strip() else {}
    check("R2: %s: the push goes through with the not-run line" % why,
          p.returncode == 0 and NOT_RUN in str(out.get("systemMessage", "")).split("\n")
          and "hookSpecificOutput" not in out, (p.returncode, p.stdout, p.stderr))
p = push(top7, {"before_edit": "{}", "plugin_settings": json.dumps({"rule_packs": []})})
check("R2: no pack on: no not-run line", p.returncode == 0 and NOT_RUN not in p.stdout, (p.stdout, p.stderr))
p = hook("before_edit", PUSH, top7, {"session_id": "s1", "cwd": top7, "agent_type": "main",
                                     "tool_input": {"command": "git commit -m x"}})
check("a commit sends no pack_folders", not any("pack_folders" in c["arguments"] for c in srv.named("before_edit")[1:]),
      srv.calls)
# R1: a folder is sent only when its package.json matches an active pack's applies_to (a pnpm workspace root
# without next is not a Next project, its web/ is)
top8 = gate_repo()
commit(top8, {"package.json": json.dumps({"private": True, "devDependencies": {"turbo": "1"}}),
              "pnpm-workspace.yaml": "packages: [web]\n", "web/package.json": json.dumps({"dependencies": {"next": "15"}})})
git(top8, "push", "-q", "origin", "feat/x")
commit(top8, {"scripts/x.js": "x\n", "web/a.tsx": "export const a = 8\n"})
push(top8, {"before_edit": "{}", "plugin_settings": json.dumps({"rule_packs": [NEXT_PACK]})})
sent = srv.named("before_edit")
check("R1: a monorepo root without next is not sent, its Next app is",
      sent and sent[0]["arguments"].get("pack_folders") == ["web"], sent)
reset()
run_checks(top8, [eslint_check(folders=[".", "web"])], env={"FAKE_RC": "0", "FAKE_OUT": out_file(eslint_output([]))})
c = calls()
check("R1: a file is checked only in its nearest project's folder, never under the root's as well",
      [(x["cwd"], [a for a in x["args"] if a.endswith((".js", ".tsx"))]) for x in c]
      == [(top8, ["scripts/x.js"]), (os.path.join(top8, "web"), ["a.tsx"])], c)
check("the hooks.json timeout of shell-gate.sh agrees with its before_edit argument and is 90",
      json.load(open(os.path.join(PLUGIN, "hooks", "hooks.json")))["hooks"]["PreToolUse"][1]["hooks"][1]["timeout"] == 90
      and " before_edit 90 " in open(os.path.join(SCRIPTS, "shell-gate.sh")).read())

# -- report_pack_tools is quiet, report_pack_checks is not -------------------------------------------------------
srv.answers = {"report_pack_tools": "HTTP500", "report_pack_checks": "HTTP500"}
p = hook("report_pack_tools", ["tools=.tools"], top5, {"session_id": "s1", "cwd": top5, "tools": []})
check("report_pack_tools failing prints nothing", p.returncode == 0 and p.stderr == "" and p.stdout == "", (p.returncode, p.stderr))
p = hook("report_pack_checks", ["results=.results"], top5, {"session_id": "s1", "cwd": top5, "results": []})
check("report_pack_checks failing prints a line and exits 1", p.returncode == 1 and p.stderr.startswith("Ergana ›"), (p.returncode, p.stderr))

# -- the session-start probe and the install answer ----------------------------------------------------------------
top6 = gate_repo()
write(os.path.join(top6, "web", "package.json"), json.dumps({"dependencies": {"next": "1"}, "devDependencies": {"eslint": "9"}}))
write(os.path.join(top6, "app2", "package.json"), json.dumps({"dependencies": {"next": "1"}}))
write(os.path.join(top6, "lib", "package.json"), json.dumps({"dependencies": {"left-pad": "1"}}))
write(os.path.join(top6, "node_modules", "x", "package.json"), json.dumps({"dependencies": {"next": "1"}}))
write(os.path.join(top6, "a", "b", "c", "package.json"), json.dumps({"dependencies": {"next": "1"}}))
git(top6, "add", "-A", "-f")
git(top6, "commit", "-q", "-m", "projects")
PACK = {"pack": "nextjs", "applies_to": {"file": "package.json", "json_has_any": ["dependencies.next"], "max_depth": 2,
                                          "ignore": ["node_modules"]},
        "detect": {"file": "package.json", "json_has_any": ["devDependencies.eslint"]}}
srv.calls.clear()
srv.answers = {"plugin_settings": json.dumps({"impeccable": {"enabled": False}, "rule_packs": [PACK]}),
               "report_pack_tools": json.dumps({"stored": 2, "offer": True, "pack_install": "OFFER: Install eslint?"})}
p = subprocess.run([sys.executable, "-I", INSTALL, "probe"], input=json.dumps({"session_id": "s1", "cwd": top6}),
                   capture_output=True, text=True, cwd=top6, timeout=60,
                   env={"PATH": REAL_PATH, "HOME": HOME, "ERGANA_AUTH_TEST": "1", "ERGANA_AUTH_KEYCHAIN": "0",
                        "ERGANA_ORIGIN": srv.origin, "CLAUDE_PROJECT_DIR": top6, "GIT_CONFIG_GLOBAL": "/dev/null"})
sent = srv.named("report_pack_tools")
tools = sorted((t["folder"], t["state"]) for t in sent[0]["arguments"]["tools"]) if sent else None
check("the probe reports each folder the pack applies to, present or missing, by file keys only",
      tools == [("app2", "missing"), ("web", "present")], (tools, p.stderr))
check("the probe prints the server's install offer", "OFFER: Install eslint?" in p.stdout, p.stdout)
hostile = json.loads(json.dumps(PACK))
hostile["detect"]["file"] = "../../.claude.json"
srv.answers = {"plugin_settings": json.dumps({"rule_packs": [hostile]}), "report_pack_tools": "{}"}
srv.calls.clear()
subprocess.run([sys.executable, "-I", INSTALL, "probe"], input=json.dumps({"session_id": "s1", "cwd": top6}),
               capture_output=True, text=True, cwd=top6, timeout=60,
               env={"PATH": REAL_PATH, "HOME": HOME, "ERGANA_AUTH_TEST": "1", "ERGANA_AUTH_KEYCHAIN": "0",
                    "ERGANA_ORIGIN": srv.origin, "CLAUDE_PROJECT_DIR": top6, "GIT_CONFIG_GLOBAL": "/dev/null"})
sent = srv.named("report_pack_tools")
check("the probe never reads a file a pack names outside plain file names", not sent or sent[0]["arguments"]["tools"] == [],
      sent)
srv.answers = {"plugin_settings": json.dumps({"rule_packs": []})}
srv.calls.clear()
p = subprocess.run([sys.executable, "-I", INSTALL, "probe"], input=json.dumps({"session_id": "s1", "cwd": top6}),
                   capture_output=True, text=True, cwd=top6, timeout=60,
                   env={"PATH": REAL_PATH, "HOME": HOME, "ERGANA_AUTH_TEST": "1", "ERGANA_AUTH_KEYCHAIN": "0",
                        "ERGANA_ORIGIN": srv.origin, "CLAUDE_PROJECT_DIR": top6, "GIT_CONFIG_GLOBAL": "/dev/null"})
check("no pack on: the probe reports nothing and prints nothing", not srv.named("report_pack_tools") and p.stdout == "", p.stdout)
srv.answers = {"answer_pack_install": json.dumps({"answer": "yes"})}
srv.calls.clear()
env6 = {"PATH": REAL_PATH, "HOME": HOME, "ERGANA_AUTH_TEST": "1", "ERGANA_AUTH_KEYCHAIN": "0", "ERGANA_ORIGIN": srv.origin,
        "CLAUDE_PROJECT_DIR": top6, "GIT_CONFIG_GLOBAL": "/dev/null"}
p = subprocess.run([sys.executable, "-I", INSTALL, "answer", "s1", "nextjs", "yes", "https://github.com/acme/web/pull/12"],
                   capture_output=True, text=True, cwd=top6, timeout=60, env=env6)
got = srv.named("answer_pack_install")
check("pack-install.py answer calls answer_pack_install with the session, pack, answer and link",
      got and {k: v for k, v in got[0]["arguments"].items() if k != "plugin_version"} == {"session_id": "s1", "pack": "nextjs", "answer": "yes",
                                      "pr_url": "https://github.com/acme/web/pull/12"}, (got, p.stderr))
srv.calls.clear()
p = subprocess.run([sys.executable, "-I", INSTALL, "answer", "s1", "nextjs", "yes", "http://evil/x"], capture_output=True,
                   text=True, cwd=top6, timeout=60, env=env6)
check("a link that is not a pull request is refused before any call", p.returncode != 0 and not srv.calls, (p.returncode, srv.calls))

# -- real tools: ESLint with eslint-plugin-vue from tests/fixtures/pack-tools (npm ci --ignore-scripts) ---------------
FIXTURE = os.path.join(ROOT, "tests", "fixtures", "pack-tools")
TOOLS = os.path.join(TMP, "pack-tools")
TOOLS_OK = npm_fixture.install("pack-tools", check, TOOLS) is not None


def real_run(top, folder="web"):
    p, out = run_checks(top, [eslint_check(folders=[folder])], path=REAL_PATH, budget=120)
    return (out.get("results") or [{}])[0]


if TOOLS_OK:
    topv = new_repo()
    shutil.copy(os.path.join(TOOLS, "package.json"), os.path.join(topv, "web", "package.json"))
    shutil.copy(os.path.join(TOOLS, "package-lock.json"), os.path.join(topv, "web", "package-lock.json"))
    os.remove(os.path.join(topv, "web", "pnpm-lock.yaml"))
    os.symlink(os.path.join(TOOLS, "node_modules"), os.path.join(topv, "web", "node_modules"))
    write(os.path.join(topv, ".gitignore"), "node_modules\n")
    write(os.path.join(topv, "web", "eslint.config.mjs"),
          "import vue from 'eslint-plugin-vue'\nexport default [...vue.configs['flat/essential']]\n")
    git(topv, "add", "-A")
    git(topv, "commit", "-q", "-m", "tooling")
    git(topv, "push", "-q", "-u", "origin", "feat/x")
    commit(topv, {"web/ItemList.vue": "<template>\n  <ul>\n    <li v-for=\"i in items\">{{ i }}</li>\n  </ul>\n</template>\n"})
    r = real_run(topv)
    f = (r.get("findings") or [{}])[0]
    check("real ESLint: a .vue with v-for and no :key fails with vue/require-v-for-key, repo-relative file and line",
          r.get("outcome") == "failed" and f.get("rule_id") == "vue/require-v-for-key" and f.get("file") == "web/ItemList.vue"
          and f.get("line") == 3, r)
    commit(topv, {"web/ItemList.vue": "<template>\n  <ul>\n    <li v-for=\"i in items\" :key=\"i\">{{ i }}</li>\n  </ul>\n</template>\n"})
    check("real ESLint: the same component with :key passes", real_run(topv).get("outcome") == "passed", real_run(topv))
    commit(topv, {"web/ItemList.vue": "<template>\n  <div/>\n</template>\n<script>\nconst = ;\n</script>\n"})
    r = real_run(topv)
    check("real ESLint: a .vue that does not parse is error", r.get("outcome") == "error", r)

# -- Ruff runs only when the project has it: .venv/bin/ruff in the pack's folder or a parent up to the checkout ----------
def ruff_check(folders=("web",), **extra):
    c = {"pack": "fastapi", "check_id": "ruff", "kind": "tool", "tool": "ruff", "result": "ruff_json", "folders": list(folders)}
    c.update(extra)
    return c


def fake_ruff(where):
    path = os.path.join(where, ".venv", "bin", "ruff")
    write(path, FAKE)
    os.chmod(path, 0o755)
    return path


def ruff_json(*entries):
    return json.dumps([{"code": c, "filename": f, "location": {"row": r, "column": 1}, "message": m} for c, f, r, m in entries])


topr = new_repo()
commit(topr, {"web/x.py": "x = 1\n", "web/y.pyi": "y: int\n", "web/z.txt": "z\n", "web/w.js": "w\n"})
reset()
p, out = run_checks(topr, [ruff_check()])
check("ruff: no .venv/bin/ruff is tool_missing and nothing runs",
      calls() == [] and [r["outcome"] for r in out.get("results", [])] == ["tool_missing"] and "not_run" not in out.get("notes", []),
      (calls(), out, p.stderr))
write(os.path.join(topr, "web", ".venv", "bin", "ruff"), FAKE)
os.chmod(os.path.join(topr, "web", ".venv", "bin", "ruff"), 0o644)
reset()
p, out = run_checks(topr, [ruff_check()])
check("ruff: a .venv/bin/ruff that is not executable is tool_missing and nothing runs",
      calls() == [] and [r["outcome"] for r in out.get("results", [])] == ["tool_missing"], (calls(), out))
shutil.rmtree(os.path.join(topr, "web", ".venv"))
fake_ruff(topr)
reset()
p, out = run_checks(topr, [ruff_check()], env={"FAKE_OUT": out_file("[]")})
c = calls()
check("ruff: a fake executable .venv/bin/ruff in a parent folder gets the exact command, cwd the pack's folder",
      len(c) == 1 and c[0]["tool"] == "ruff" and c[0]["cwd"] == os.path.join(topr, "web")
      and c[0]["args"] == ["check", "--output-format", "json", "--no-fix", "--force-exclude", "--", "x.py", "y.pyi"]
      and [r["outcome"] for r in out.get("results", [])] == ["passed"], (c, out))
for name, extra in {"args": {"args": ["--fix"]}, "argv": {"argv": ["ruff"]}, "path": {"path": "/tmp/ruff"},
                    "ruff with eslint_json": {"result": "eslint_json"}, "eslint with ruff_json": {"tool": "eslint"}}.items():
    reset()
    p, out = run_checks(topr, [ruff_check(**extra)])
    check("ruff: unknown fields run nothing: " + name, calls() == [] and out.get("results") == [] and "not_run" in out.get("notes", []),
          (calls(), out))
for name, body in {"code invalid-syntax": ruff_json(("invalid-syntax", "x.py", 1, "Expected an expression")),
                   "no code": json.dumps([{"code": None, "filename": "x.py", "location": {"row": 1}, "message": "bad"}])}.items():
    reset()
    p, out = run_checks(topr, [ruff_check()], env={"FAKE_OUT": out_file(body), "FAKE_RC": "1"})
    r = (out.get("results") or [{}])[0]
    check("ruff: a syntax error (%s) is error with no finding" % name, r.get("outcome") == "error" and r.get("findings") == [], r)
reset()
body = ruff_json(("invalid-syntax", "x.py", 1, "bad"), ("FAST002", "x.py", 4, "Do not use Depends as a default"))
p, out = run_checks(topr, [ruff_check()], env={"FAKE_OUT": out_file(body), "FAKE_RC": "1"})
r = (out.get("results") or [{}])[0]
check("ruff: a finding beside a syntax error is failed, the syntax error not a finding",
      r.get("outcome") == "failed" and [f["rule_id"] for f in r["findings"]] == ["FAST002"], r)
body = ruff_json(("FAST002", os.path.join(topr, "web", "x.py"), 4, "inside"), ("F401", "/elsewhere/q.py", 2, "outside"),
                 ("E501", "../../x.py", 3, "up"))
reset()
p, out = run_checks(topr, [ruff_check()], env={"FAKE_OUT": out_file(body), "FAKE_RC": "1"})
r = (out.get("results") or [{}])[0]
fs = {f["rule_id"]: f for f in r.get("findings", [])}
check("ruff: an absolute filename inside the checkout is repo-relative with its line; outside carries no file",
      r.get("outcome") == "failed" and fs["FAST002"] == {"rule_id": "FAST002", "message": "inside", "file": "web/x.py", "line": 4}
      and "file" not in fs["F401"] and "file" not in fs["E501"] and fs["F401"]["line"] == 2, r)
for rc in ("2", "101"):
    reset()
    p, out = run_checks(topr, [ruff_check()], env={"FAKE_OUT": out_file("[]"), "FAKE_RC": rc})
    check("ruff: exit %s is error" % rc, [r["outcome"] for r in out.get("results", [])] == ["error"], out)
reset()
p, out = run_checks(topr, [ruff_check()], env={"FAKE_OUT": out_file("not json"), "FAKE_RC": "1"})
check("ruff: exit 1 with no JSON is error", [r["outcome"] for r in out.get("results", [])] == ["error"], out)

# a Ruff check gives each changed .py/.pyi to the deepest of the check's own folders holding it
topq2 = new_repo()
commit(topq2, {"a.py": "a = 1\n", "api/x.py": "x = 1\n", "libs/m/pyproject.toml": "[project]\n", "libs/m/z.py": "z = 1\n",
               "web/package.json": "{}", "web/w.py": "w = 1\n"})
fake_ruff(topq2)
reset()
p, out = run_checks(topq2, [ruff_check(folders=[".", "api"])], env={"FAKE_OUT": out_file("[]")})
got = sorted((os.path.relpath(c["cwd"], topq2), [a for a in c["args"][6:]]) for c in calls())
check("ruff: folders . and api: api/x.py goes to api only, the rest (a.py, a workspace member's, a nested package's) to .",
      got == [(".", ["a.py", "libs/m/z.py", "web/w.py"]), ("api", ["x.py"])], (got, out))

# a Ruff check with a rule_filter that would pass reads the resolved settings of its changed files (`--show-settings`) and
# answers tool_missing when no changed file enables a rule of the filter; the fake answers that call from FAKE_SET_*
FAKE_RUFF = FAKE.replace(
    '[ -n "$FAKE_SLEEP" ]',
    'case " $* " in *" --show-settings "*)\n[ -n "$FAKE_SET_SLEEP" ] && sleep "$FAKE_SET_SLEEP"\n'
    '[ -n "$FAKE_SET_OUT" ] && cat "$FAKE_SET_OUT"\nexit "${FAKE_SET_RC:-0}";;\nesac\n[ -n "$FAKE_SLEEP" ]')
assert FAKE_RUFF != FAKE


def settings_out(*codes):
    return "Resolved settings for: \"/x/web/x.py\"\n\n# Linter Settings\nlinter.exclude = []\nlinter.rules.enabled = [\n" \
           + "".join("\tsome-rule (%s),\n" % c for c in codes) + "]\nlinter.rules.should_fix = [\n]\n"


topf = new_repo()
commit(topf, {"web/x.py": "x = 1\n", "web/y.pyi": "y: int\n", "web/sub/z.py": "z = 1\n"})
write(os.path.join(topf, "web", ".venv", "bin", "ruff"), FAKE_RUFF)
os.chmod(os.path.join(topf, "web", ".venv", "bin", "ruff"), 0o755)
SETTINGS = ["check", "--show-settings", "--force-exclude", "--"]


def settings_calls():
    return [c for c in calls() if "--show-settings" in c["args"]]


def fake_filtered(settings, rc="0", rule_filter=("FAST002",), main="[]", main_rc="0", **env):
    reset()
    e = {"FAKE_OUT": out_file(main), "FAKE_RC": main_rc, "FAKE_SET_OUT": out_file(settings), "FAKE_SET_RC": rc}
    e.update(env)
    p, out = run_checks(topf, [ruff_check(rule_filter=list(rule_filter))], env=e)
    return (out.get("results") or [{}])[0], out


r, out = fake_filtered(settings_out("FAST001", "FAST002"))
c = settings_calls()
check("ruff rule_filter: the settings are read with the exact command line, cwd the pack's folder, one call once the rule is found",
      r.get("outcome") == "passed" and len(c) == 1 and c[0]["args"] == SETTINGS + ["sub/z.py"] and c[0]["cwd"] == os.path.join(topf, "web"),
      (calls(), r))
r, out = fake_filtered(settings_out("E501"))
c = settings_calls()
check("ruff rule_filter: one settings call per folder of the changed files while the rule is not found, then tool_missing",
      r.get("outcome") == "tool_missing" and [x["args"] for x in c] == [SETTINGS + ["sub/z.py"], SETTINGS + ["x.py"]], (calls(), r))
check("unrun_rules (server#4022): the rule the project's Ruff never enables is named", r.get("unrun_rules") == ["FAST002"], r)
r, out = fake_filtered(settings_out("FAST001"), rule_filter=("FAST002", "FAST001", "FAST003"))
check("unrun_rules: only the rules not enabled, sorted", r.get("outcome") == "tool_missing"
      and r.get("unrun_rules") == ["FAST002", "FAST003"], r)
r, out = fake_filtered(settings_out("FAST002"), rc="2")
check("ruff rule_filter: settings exiting non-zero prove nothing: tool_missing", r.get("outcome") == "tool_missing", (r, out))
for name, body in {"empty": "", "another version's output": "Resolved settings for: x\nlinter.rules = [E501]\n"}.items():
    r, out = fake_filtered(body)
    check("ruff rule_filter: settings exiting 0 with no rule list (%s) is tool_missing, never a pass" % name,
          r.get("outcome") == "tool_missing", (r, out))
r, out = fake_filtered("", rule_filter=(), )
check("ruff: without a rule_filter no settings are read", r.get("outcome") == "passed" and settings_calls() == [], (calls(), r))
r, out = fake_filtered(settings_out("E501"), main=ruff_json(("FAST002", "x.py", 1, "m")), main_rc="1")
check("ruff rule_filter: a failed run reads no settings", r.get("outcome") == "failed" and settings_calls() == [], (calls(), r))
t0 = time.monotonic()
reset()
p, out = run_checks(topf, [ruff_check(rule_filter=["FAST002"])], budget=2,
                    env={"FAKE_OUT": out_file("[]"), "FAKE_SET_SLEEP": "20", "FAKE_SET_OUT": out_file(settings_out("FAST002"))})
r = (out.get("results") or [{}])[0]
check("ruff rule_filter: the settings call runs out of the time left: timed_out and the budget exhausted",
      r.get("outcome") == "timed_out" and out.get("time_budget_exhausted") is True and time.monotonic() - t0 < 15, (r, out))

# -- real Ruff 0.17.3 (pip --require-hashes --only-binary, linked as the project's .venv/bin/ruff) -------------------
RUFF_DIR = os.path.join(TMP, "ruff-tools")
pip = subprocess.run([sys.executable, "-m", "pip", "install", "--require-hashes", "--only-binary", ":all:", "--target", RUFF_DIR,
                      "--no-input", "--disable-pip-version-check", "-r", os.path.join(FIXTURE, "requirements.txt")],
                     capture_output=True, text=True, env={**os.environ, "HOME": HOME})
RUFF_OK = pip.returncode == 0 and os.access(os.path.join(RUFF_DIR, "bin", "ruff"), os.X_OK)
if not RUFF_OK:
    if os.environ.get("CI"):
        check("pip install of tests/fixtures/pack-tools/requirements.txt", False, pip.stderr[-500:])
    else:
        print("skip real Ruff cases: pip install of tests/fixtures/pack-tools/requirements.txt failed (%s)" % pip.stderr.strip()[-200:])


def ruff_run(top, folder="api"):
    p, out = run_checks(top, [ruff_check(folders=[folder])], path=REAL_PATH, budget=120)
    return (out.get("results") or [{}])[0]


if RUFF_OK:
    topw = new_repo()
    write(os.path.join(topw, ".gitignore"), ".venv\n")
    write(os.path.join(topw, "api", "pyproject.toml"), '[project]\nname = "api"\n\n[tool.ruff.lint]\nselect = ["FAST"]\n')
    git(topw, "add", "-A")
    git(topw, "commit", "-q", "-m", "tooling")
    git(topw, "push", "-q", "-u", "origin", "feat/x")
    os.makedirs(os.path.join(topw, "api", ".venv", "bin"))
    os.symlink(os.path.join(RUFF_DIR, "bin", "ruff"), os.path.join(topw, "api", ".venv", "bin", "ruff"))
    head = "from fastapi import APIRouter, Depends\n"
    commit(topw, {"api/routes.py": head + "router = APIRouter()\n\n\ndef dep():\n    return 1\n\n\n@router.get('/')\n"
                                   "async def read(x: int = Depends(dep)):\n    return x\n"})
    r = ruff_run(topw)
    f = (r.get("findings") or [{}])[0]
    check("real Ruff: Depends as a parameter default fails with FAST002, repo-relative file and line",
          r.get("outcome") == "failed" and f.get("rule_id") == "FAST002" and f.get("file") == "api/routes.py" and f.get("line") == 10, r)
    commit(topw, {"api/routes.py": "from typing import Annotated\n\n" + head + "router = APIRouter()\n\n\ndef dep():\n    return 1\n\n\n"
                                  "@router.get('/')\nasync def read(x: Annotated[int, Depends(dep)]):\n    return x\n"})
    r = ruff_run(topw)
    check("real Ruff: the Annotated form passes", r.get("outcome") == "passed", r)
    commit(topw, {"api/routes.py": "def broken(:\n"})
    r = ruff_run(topw)
    check("real Ruff: a file Ruff cannot parse is error", r.get("outcome") == "error", r)

    # a rule_filter the project's own configuration never enables is tool_missing (the settings are read with the real Ruff)
    FASTIC = "from fastapi import APIRouter, Depends\n\nrouter = APIRouter()\n\n\ndef dep():\n    return 1\n\n\n" \
             "@router.get('/')\nasync def read(x: int = Depends(dep)):\n    return x\n"

    def ruff_repo(config, files):
        top = new_repo()
        write(os.path.join(top, ".gitignore"), ".venv\n")
        for rel, text in config.items():
            write(os.path.join(top, rel), text)
        git(top, "add", "-A")
        git(top, "commit", "-q", "-m", "tooling")
        git(top, "push", "-q", "-u", "origin", "feat/x")
        os.makedirs(os.path.join(top, "api", ".venv", "bin"))
        os.symlink(os.path.join(RUFF_DIR, "bin", "ruff"), os.path.join(top, "api", ".venv", "bin", "ruff"))
        commit(top, files)
        return top

    def filtered_run(top):
        p, out = run_checks(top, [ruff_check(folders=["api"], rule_filter=["FAST002"])], path=REAL_PATH, budget=120)
        return (out.get("results") or [{}])[0]

    def lint(*lines):
        return '[project]\nname = "api"\n\n[tool.ruff.lint]\n' + "".join(l + "\n" for l in lines)

    ANNOTATED = FASTIC.replace("x: int = Depends(dep)", "x: Annotated[int, Depends(dep)]").replace(
        "from fastapi", "from typing import Annotated\n\nfrom fastapi")
    r = filtered_run(ruff_repo({"api/pyproject.toml": lint('select = ["E"]')}, {"api/routes.py": FASTIC}))
    check("real Ruff, rule_filter: a project that selects only E gives tool_missing", r.get("outcome") == "tool_missing", r)
    r = filtered_run(ruff_repo({"api/pyproject.toml": lint('select = ["FAST"]')}, {"api/routes.py": FASTIC}))
    check("real Ruff, rule_filter: FAST selected, Depends as a default fails with FAST002",
          r.get("outcome") == "failed" and (r.get("findings") or [{}])[0].get("rule_id") == "FAST002", r)
    r = filtered_run(ruff_repo({"api/pyproject.toml": lint('select = ["FAST"]')}, {"api/routes.py": ANNOTATED}))
    check("real Ruff, rule_filter: FAST selected, the Annotated form passes", r.get("outcome") == "passed", r)
    r = filtered_run(ruff_repo({"api/pyproject.toml": '[project]\nname = "api"\n\n[tool.ruff]\nextend = "../base.toml"\n',
                                "base.toml": '[lint]\nselect = ["FAST"]\n'}, {"api/routes.py": ANNOTATED}))
    check("real Ruff, rule_filter: FAST selected by extend of a parent file counts", r.get("outcome") == "passed", r)
    nested = {"api/pyproject.toml": lint('select = ["FAST"]'), "api/sub/ruff.toml": '[lint]\nselect = ["E"]\n'}
    r = filtered_run(ruff_repo(nested, {"api/sub/n.py": "n = 1\n"}))
    check("real Ruff, rule_filter: a nested ruff.toml without FAST gives tool_missing for its file alone",
          r.get("outcome") == "tool_missing", r)
    r = filtered_run(ruff_repo(nested, {"api/sub/n.py": "n = 1\n", "api/routes.py": ANNOTATED}))
    check("real Ruff, rule_filter: the same nested file beside a file of the parent's config passes (judged across the files)",
          r.get("outcome") == "passed", r)
    r = filtered_run(ruff_repo({"api/pyproject.toml": lint('select = ["FAST"]', 'ignore = ["FAST002"]')}, {"api/routes.py": FASTIC}))
    check("real Ruff, rule_filter: FAST002 ignored by the project gives tool_missing", r.get("outcome") == "tool_missing", r)
    r = filtered_run(ruff_repo({"api/pyproject.toml": lint('select = ["FAST"]', 'per-file-ignores = {"routes.py" = ["FAST002"]}')},
                               {"api/routes.py": FASTIC}))
    check("real Ruff, rule_filter: a per-file ignore of the changed file stays the project's choice: passed",
          r.get("outcome") == "passed", r)
    excl = {"api/pyproject.toml": lint('select = ["FAST"]').replace("[tool.ruff.lint]", '[tool.ruff]\nextend-exclude = ["gen"]\n\n[tool.ruff.lint]'),
            "api/sub/ruff.toml": '[lint]\nselect = ["E"]\n'}
    r = filtered_run(ruff_repo(excl, {"api/gen/a.py": "a = 1\n", "api/sub/n.py": "n = 1\n"}))
    check("real Ruff, rule_filter: a file the project excludes proves nothing, the other folder without FAST gives tool_missing",
          r.get("outcome") == "tool_missing", r)
    r = filtered_run(ruff_repo(excl, {"api/gen/a.py": "a = 1\n", "api/routes.py": ANNOTATED}))
    check("real Ruff, rule_filter: a file the project excludes beside a file with FAST passes", r.get("outcome") == "passed", r)
    same = {"api/pyproject.toml": lint('select = ["FAST"]').replace("[tool.ruff.lint]", '[tool.ruff]\nextend-exclude = ["*_pb2.py"]\n\n[tool.ruff.lint]')}
    r = filtered_run(ruff_repo(same, {"api/a_pb2.py": "a = 1\n", "api/routes.py": ANNOTATED}))
    check("real Ruff, rule_filter: an excluded file first in its folder does not hide the folder's next file: passed",
          r.get("outcome") == "passed", r)

    # the files a result names as checked: those Ruff lints with every rule of the filter (server#3792)
    def names(r, *paths):
        return r.get("checked_files", []) == sorted(hashlib.sha256(p.encode()).hexdigest() for p in paths)

    config = {"api/pyproject.toml": lint('select = ["FAST"]', 'per-file-ignores = {"x/*" = ["S101"]}').replace(
        "[tool.ruff.lint]", '[tool.ruff]\nextend-exclude = ["gen"]\n\n[tool.ruff.lint]'),
        "api/sub/ruff.toml": '[lint]\nselect = ["E"]\n',
        "api/ign/ruff.toml": '[lint]\nselect = ["FAST"]\nper-file-ignores = {"i.py" = ["FAST002"]}\n',
        "api/lintex/ruff.toml": '[lint]\nselect = ["FAST"]\nexclude = ["l.py"]\n'}
    files = {"api/ok.py": ANNOTATED, "api/gen/g.py": "g = 1\n", "api/sub/s.py": "s = 1\n", "api/ign/i.py": FASTIC,
             "api/lintex/l.py": FASTIC, "api/quiet.py": "import os  # noqa\n"}
    topc = ruff_repo(config, files)
    r = filtered_run(topc)
    check("real Ruff, checked files: none excluded, without the rule, ignored per file or with a noqa",
          r.get("outcome") == "passed" and names(r, "api/ok.py"), r)
    commit(topc, {"api/routes.py": FASTIC, "api/broken.py": "def broken(:\n"})
    r = filtered_run(topc)
    check("real Ruff, checked files: on a failure too, a file with a syntax error left out", r.get("outcome") == "failed"
          and r["findings"][0]["file"] == "api/routes.py" and names(r, "api/ok.py", "api/routes.py"), r)

# -- Squawk: runs only when the project has node_modules/.bin/squawk ----------------------------------------------------
def squawk_check(folders=("web",), rule_filter=("require-concurrent-index-creation",), **extra):
    c = {"pack": "postgres", "check_id": "squawk", "kind": "tool", "tool": "squawk", "result": "squawk_json",
         "folders": list(folders)}
    if rule_filter is not None:
        c["rule_filter"] = list(rule_filter)
    c.update(extra)
    return c


def squawk_json(*entries):
    return json.dumps([{"file": f, "line": l, "column": 0, "level": "Warning", "message": m, "note": None, "help": None,
                        "rule_name": r, "column_end": 3, "line_end": l} for r, f, l, m in entries])


def fake_squawk(where):
    path = os.path.join(where, "node_modules", ".bin", "squawk")
    write(path, FAKE)
    os.chmod(path, 0o755)
    return path


tops = new_repo()
commit(tops, {"web/m.sql": "select 1;\n", "web/n.txt": "n\n", "web/w.js": "w\n", "web/dir[1]/o*.sql": "select 2;\n"})
reset()
p, out = run_checks(tops, [squawk_check()])
check("squawk: no node_modules/.bin/squawk is tool_missing and nothing runs",
      calls() == [] and [r["outcome"] for r in out.get("results", [])] == ["tool_missing"] and "not_run" not in out.get("notes", []),
      (calls(), out, p.stderr))
fake_squawk(tops)
body = squawk_json(("require-concurrent-index-creation", "m.sql", 0, "blocks writes"), ("prefer-robust-stmts", "m.sql", 0, "outside"))
reset()
p, out = run_checks(tops, [squawk_check()], env={"FAKE_OUT": out_file(body), "FAKE_RC": "1"})
c = [x for x in calls() if x["tool"] == "squawk"]  # node is asked too, for the finding's partitioned parents
r = (out.get("results") or [{}])[0]
check("squawk: a fake executable gets exactly --reporter json -- files (glob-escaped), cwd the pack's folder",
      len(c) == 1 and c[0]["tool"] == "squawk" and c[0]["cwd"] == os.path.join(tops, "web")
      and c[0]["args"] == ["--reporter", "json", "--", "dir[[]1]/o[*].sql", "m.sql"], (c, out))
check("squawk: line 0 is sent as 1, a finding outside the rule filter is dropped",
      r.get("outcome") == "failed" and r.get("findings") == [{"rule_id": "require-concurrent-index-creation", "message": "blocks writes",
                                                             "file": "web/m.sql", "line": 1}], r)
reset()
p, out = run_checks(tops, [squawk_check(rule_filter=None)], env={"FAKE_OUT": out_file(body), "FAKE_RC": "1"})
check("squawk: without a rule filter every rule is a finding",
      len((out.get("results") or [{}])[0].get("findings", [])) == 2, out)
reset()
p, out = run_checks(tops, [squawk_check()], env={"FAKE_OUT": out_file(squawk_json(("prefer-robust-stmts", "m.sql", 0, "x"))), "FAKE_RC": "1"})
check("squawk: exit 1 with only findings outside the filter passes",
      [r["outcome"] for r in out.get("results", [])] == ["passed"], out)
reset()
p, out = run_checks(tops, [squawk_check()], env={"FAKE_OUT": out_file("[]")})
check("squawk: exit 0 passes", [r["outcome"] for r in out.get("results", [])] == ["passed"], out)
for name, extra in {"args": {"args": ["--fix"]}, "path": {"path": "/tmp/squawk"}, "squawk with eslint_json": {"result": "eslint_json"},
                    "eslint with squawk_json": {"tool": "eslint"}}.items():
    reset()
    p, out = run_checks(tops, [squawk_check(**extra)])
    check("squawk: unknown fields run nothing: " + name, calls() == [] and out.get("results") == [] and "not_run" in out.get("notes", []),
          (calls(), out))
for label, bad in {"a syntax-error entry in every file": squawk_json(("syntax-error", "m.sql", 0, "missing select clause"),
                                                                  ("syntax-error", "dir[1]/o*.sql", 0, "missing select clause")),
                   "an entry with no rule_name": json.dumps([{"file": "m.sql", "line": 0, "message": "x"}]),
                   "not JSON": "not json", "a JSON object": "{}"}.items():
    reset()
    p, out = run_checks(tops, [squawk_check()], env={"FAKE_OUT": out_file(bad), "FAKE_RC": "1"})
    check("squawk: exit 1 with %s is error" % label, [r["outcome"] for r in out.get("results", [])] == ["error"], out)
reset()
p, out = run_checks(tops, [squawk_check()], env={"FAKE_OUT": out_file(squawk_json(("syntax-error", "m.sql", 0, "bad"),
                    ("require-concurrent-index-creation", "m.sql", 1, "blocks"))), "FAKE_RC": "1"})
r = (out.get("results") or [{}])[0]
check("squawk: a finding beside a syntax error is failed, the syntax error not a finding",
      r.get("outcome") == "failed" and [f["rule_id"] for f in r["findings"]] == ["require-concurrent-index-creation"], r)
# a file Squawk cannot parse (psql's :VAR) is skipped with the note `unparsed`; the push's other files stand
reset()
p, out = run_checks(tops, [squawk_check()], env={"FAKE_OUT": out_file(squawk_json(("syntax-error", "m.sql", 0, "bad"))),
                                                 "FAKE_RC": "0"})
check("squawk: a syntax error in one of two files passes the other with the note unparsed, never a pass of that file alone",
      [r["outcome"] for r in out.get("results", [])] == ["passed"] and "unparsed" in out.get("notes", []), out)
reset()
p, out = run_checks(tops, [squawk_check()], env={"FAKE_OUT": out_file(squawk_json(("syntax-error", "m.sql", 0, "bad"),
                    ("require-concurrent-index-creation", "dir[1]/o*.sql", 1, "blocks"))), "FAKE_RC": "1"})
r = (out.get("results") or [{}])[0]
check("squawk: a syntax error in one file keeps the other file's finding, with the note unparsed",
      r.get("outcome") == "failed" and [f["file"] for f in r["findings"]] == ["web/dir[1]/o*.sql"] and "unparsed" in out.get("notes", []),
      out)
reset()
p, out = run_checks(tops, [squawk_check()], env={"FAKE_OUT": out_file(squawk_json(("require-concurrent-index-creation", "m.sql", 0, "b"))),
                                                 "FAKE_RC": "1"})
check("squawk: no note unparsed when every file parsed", "unparsed" not in out.get("notes", []), out)
body = squawk_json(*[("require-concurrent-index-creation", f, 4, f) for f in ("sub/a.sql", os.path.join(tops, "web", "x.sql"),
                                                                           "/elsewhere/q.sql", "../../x.sql")])
reset()
p, out = run_checks(tops, [squawk_check()], env={"FAKE_OUT": out_file(body), "FAKE_RC": "1"})
fs = {f["message"]: f for f in (out.get("results") or [{}])[0].get("findings", [])}
check("squawk: a file relative to the pack's folder or absolute inside the checkout is repo-relative; outside carries no file",
      fs.get("sub/a.sql", {}).get("file") == "web/sub/a.sql" and fs.get(os.path.join(tops, "web", "x.sql"), {}).get("file") == "web/x.sql"
      and "file" not in fs.get("/elsewhere/q.sql", {"file": 1}) and "file" not in fs.get("../../x.sql", {"file": 1})
      and all(f["line"] == 5 for f in fs.values()), fs)
for rc in ("2", "101"):
    reset()
    p, out = run_checks(tops, [squawk_check()], env={"FAKE_OUT": out_file("[]"), "FAKE_RC": rc})
    check("squawk: exit %s is error" % rc, [r["outcome"] for r in out.get("results", [])] == ["error"], out)

# -- real squawk-cli 2.74.0 (tests/fixtures/pack-tools, linked as the project's node_modules) ---------------------------
if TOOLS_OK:
    tops2 = new_repo()
    os.symlink(os.path.join(TOOLS, "node_modules"), os.path.join(tops2, "web", "node_modules"))
    write(os.path.join(tops2, ".gitignore"), "node_modules\n")
    git(tops2, "add", "-A")
    git(tops2, "commit", "-q", "-m", "tooling")
    git(tops2, "push", "-q", "-u", "origin", "feat/x")

    def squawk_run(top, **kw):
        p, out = run_checks(top, [squawk_check(**kw)], path=REAL_PATH, budget=120)
        return (out.get("results") or [{}])[0]

    commit(tops2, {"web/m.sql": "select 1;\nCREATE INDEX idx ON t (c);\n"})
    r = squawk_run(tops2)
    f = (r.get("findings") or [{}])[0]
    check("real Squawk: CREATE INDEX without CONCURRENTLY on line 2 fails with require-concurrent-index-creation at line 2",
          r.get("outcome") == "failed" and r.get("finding_count") == 1 and f.get("rule_id") == "require-concurrent-index-creation"
          and f.get("file") == "web/m.sql" and f.get("line") == 2, r)
    commit(tops2, {"web/m.sql": "select 1;\nCREATE INDEX CONCURRENTLY idx ON t (c);\n"})
    r = squawk_run(tops2)
    check("real Squawk: CREATE INDEX CONCURRENTLY passes with the pack's filter though Squawk exits 1",
          r.get("outcome") == "passed" and r.get("exit_code") == 1, r)
    r = squawk_run(tops2, rule_filter=None)
    check("real Squawk: with no filter its other warnings fail", r.get("outcome") == "failed", r)
    commit(tops2, {"web/a[1].sql": "select 1;\nCREATE INDEX idx ON t (c);\n"})
    r = squawk_run(tops2)
    f = (r.get("findings") or [{}])[0]
    check("real Squawk: a file named a[1].sql is linted", r.get("outcome") == "failed" and f.get("file") == "web/a[1].sql", r)
    commit(tops2, {"web/a[1].sql": "select 1;\n", "web/m.sql": "selec 1 from;;\n"})
    p, out = run_checks(tops2, [squawk_check()], path=REAL_PATH, budget=120)
    check("real Squawk: SQL it cannot parse beside a file it can is the note unparsed, the other file passed",
          [r["outcome"] for r in out.get("results", [])] == ["passed"] and "unparsed" in out.get("notes", []), out)

    def squawk_repo(files):
        top = new_repo()
        os.symlink(os.path.join(TOOLS, "node_modules"), os.path.join(top, "web", "node_modules"))
        write(os.path.join(top, ".gitignore"), "node_modules\n")
        commit(top, {"web/" + k: v for k, v in files.items()})
        return top

    BOTH = ("require-concurrent-index-creation", "constraint-missing-not-valid")
    r = squawk_run(squawk_repo({"m.sql": "selec 1 from;;\n"}))
    check("real Squawk: SQL it cannot parse, alone in the push, is error", r.get("outcome") == "error", r)
    GW = "CREATE TABLE :GRAPHILE_WORKER_SCHEMA.jobs (id bigint);\nCREATE INDEX i ON :GRAPHILE_WORKER_SCHEMA.jobs (id);\n"
    p, out = run_checks(squawk_repo({"gw.sql": GW, "m.sql": "CREATE INDEX j ON old (b);\n"}), [squawk_check(rule_filter=BOTH)],
                        path=REAL_PATH, budget=120)
    r = (out.get("results") or [{}])[0]
    check("real Squawk: psql placeholders in one file: that file unparsed, the other's true alarm kept",
          r.get("outcome") == "failed" and [(f["file"], f["line"]) for f in r["findings"]] == [("web/m.sql", 1)]
          and "unparsed" in out.get("notes", []), out)
    NEW_TABLE = ("CREATE TABLE t (id bigint, b bigint);\nCREATE INDEX i ON t (b);\nALTER TABLE t\n"
                 "  ADD CONSTRAINT c FOREIGN KEY (b) REFERENCES u (id);\nCREATE INDEX j ON old (b);\n"
                 "ALTER TABLE old ADD CONSTRAINT d CHECK (b > 0);\n")
    r = squawk_run(squawk_repo({"m.sql": NEW_TABLE, "n.sql": "CREATE INDEX k ON t (b);\n"}), rule_filter=BOTH)
    check("real Squawk: an index or a constraint on a table the same file created before is no finding; on an old "
          "table, or one another file created, it stays",
          r.get("outcome") == "failed" and sorted((f["file"], f["line"], f["rule_id"]) for f in r["findings"])
          == [("web/m.sql", 5, "require-concurrent-index-creation"), ("web/m.sql", 6, "constraint-missing-not-valid"),
              ("web/n.sql", 1, "require-concurrent-index-creation")], r)
    r = squawk_run(squawk_repo({"m.sql": "CREATE TABLE t (id bigint, b bigint);\nCREATE INDEX i ON t (b);\n"}),
                   rule_filter=BOTH)
    check("real Squawk: only statements on new tables: passed", r.get("outcome") == "passed", r)
    r = squawk_run(squawk_repo({"m.sql": "CREATE TABLE IF NOT EXISTS t (id bigint, b bigint);\nCREATE INDEX i ON t (b);\n"}),
                   rule_filter=BOTH)
    check("real Squawk: a table CREATE TABLE IF NOT EXISTS made earlier in the file counts as new: passed",
          r.get("outcome") == "passed", r)
    r = squawk_run(squawk_repo({"m.sql": 'ALTER TABLE "t" ADD "c" text NOT NULL;\nCREATE INDEX i ON t (c);\n'
                                         "ALTER TABLE t ADD CONSTRAINT k CHECK (b > 0);\nCREATE INDEX j ON old (b);\n",
                                "n.sql": "ALTER TABLE t ADD COLUMN c text NOT NULL DEFAULT '';\nCREATE INDEX i ON t (c);\n"}),
                   rule_filter=BOTH)
    check("real Squawk: a table proven empty by a NOT NULL column with no default has no finding, in a file that creates "
          "no table; an old table's, or one whose column has a default, stay",
          r.get("outcome") == "failed" and sorted((f["file"], f["line"], f["rule_id"]) for f in r["findings"])
          == [("web/m.sql", 4, "require-concurrent-index-creation"), ("web/n.sql", 2, "require-concurrent-index-creation")], r)
    PARTS = "CREATE INDEX CONCURRENTLY i1 ON t1 (b);\nALTER INDEX i ATTACH PARTITION i1;\n"
    r = squawk_run(squawk_repo({"m.sql": "CREATE INDEX i ON ONLY t (b);\n" + PARTS}), rule_filter=BOTH)
    check("real Squawk: CREATE INDEX ... ON ONLY then each partition's: passed", r.get("outcome") == "passed", r)
    top = squawk_repo({"db/a.sql": "CREATE TABLE t (id bigint, b bigint) PARTITION BY RANGE (id);\nCREATE TABLE t1 PARTITION OF t DEFAULT;\n"})
    git(top, "push", "-q", "-u", "origin", "feat/x")
    commit(top, {"web/db/m.sql": PARTS.split("\n")[0] + "\nCREATE INDEX i ON t (b);\n",
                 "web/db/n.sql": "CREATE INDEX j ON old (b);\nCREATE INDEX k ON t1 (b);\nALTER TABLE t ADD CONSTRAINT c CHECK (b > 0);\n"})
    r = squawk_run(top, rule_filter=BOTH)
    check("real Squawk: an index on a parent another migration partitions has no finding; one on a partition or an "
          "unknown table, and a constraint on the parent, stay",
          r.get("outcome") == "failed" and sorted((f["file"], f["line"], f["rule_id"]) for f in r["findings"])
          == [("web/db/n.sql", 1, BOTH[0]), ("web/db/n.sql", 2, BOTH[0]), ("web/db/n.sql", 3, BOTH[1])], r)
    r = squawk_run(squawk_repo({"m.sql": "CREATE TABLE t (id bigint, b bigint);\nALTER TABLE t ADD CONSTRAINT u UNIQUE (b);\n"
                                         "ALTER TABLE old ADD CONSTRAINT v UNIQUE (b);\n",
                                "n.sql": "ALTER TABLE e ADD COLUMN c text NOT NULL;\nALTER TABLE e ADD CONSTRAINT w PRIMARY KEY (c);\n"}),
                   rule_filter=("disallowed-unique-constraint",))
    check("real Squawk: a unique constraint on a table created above or proven empty is no finding; on an old table it stays",
          r.get("outcome") == "failed" and [(f["file"], f["line"]) for f in r["findings"]] == [("web/m.sql", 3)], r)
    r = squawk_run(squawk_repo({"m.sql": "CREATE TABLE t (id bigint);\nALTER TABLE t ADD COLUMN u uuid DEFAULT gen_random_uuid();\n"
                                         "ALTER TABLE old ADD COLUMN u uuid DEFAULT gen_random_uuid();\n",
                                "n.sql": "CREATE TABLE p (id bigint);\nALTER TABLE old INHERIT p;\n"
                                         "ALTER TABLE p ADD COLUMN u uuid DEFAULT gen_random_uuid();\n"}),
                   rule_filter=("adding-field-with-default",))
    check("real Squawk: a volatile default on a table created above rewrites no row, no finding; on an old table, or a new parent an old one inherits, it stays",
          r.get("outcome") == "failed"
          and sorted((f["file"], f["line"]) for f in r["findings"]) == [("web/m.sql", 3), ("web/n.sql", 3)], r)
    r = squawk_run(squawk_repo({"m.sql": "CREATE TABLE IF NOT EXISTS t (id int);\n"
                                         "ALTER TABLE t ADD COLUMN IF NOT EXISTS u uuid DEFAULT gen_random_uuid();\n"
                                         "ALTER TABLE t ADD CONSTRAINT x UNIQUE (u);\nCREATE INDEX i ON t (u);\n"
                                         "ALTER TABLE t ADD CONSTRAINT c CHECK (id > 0);\n"}),
                   rule_filter=BOTH + ("adding-field-with-default", "disallowed-unique-constraint"))
    check("real Squawk: a table IF NOT EXISTS made may be old and full: a volatile default and a unique constraint stay",
          r.get("outcome") == "failed" and sorted((f["line"], f["rule_id"]) for f in r["findings"])
          == [(2, "adding-field-with-default"), (3, "disallowed-unique-constraint")], r)
    r = squawk_run(squawk_repo({"m.sql": "CREATE TABLE t (id bigint, b bigint);\nCREATE INDEX i ON t (b);\n"}), rule_filter=None)
    check("real Squawk: Squawk's other rules on a new table are untouched (prefer-robust-stmts stays)",
          "prefer-robust-stmts" in [f["rule_id"] for f in r.get("findings", [])]
          and "require-concurrent-index-creation" not in [f["rule_id"] for f in r.get("findings", [])], r)

# -- `folders` finds each pack's applies_to file: pyproject.toml for a Python pack, with and without tomllib ------------
PY_PACK = {"pack": "fastapi", "applies_to": {"file": "pyproject.toml", "json_has_any": ["project.dependencies"],
                                              "max_depth": 3, "ignore": [".venv"]},
           "detect": {"file": "pyproject.toml", "json_has_any": ["tool.ruff"]}}
NO_TOMLLIB = os.path.join(TMP, "no_tomllib.py")
write(NO_TOMLLIB, "import runpy, sys\nsys.modules['tomllib'] = None\n"
                  "sys.argv = sys.argv[1:]\nrunpy.run_path(sys.argv[0], run_name='__main__')\n")


def check_toml(name, cond, detail=""):
    """A case that reads TOML's keys: skipped before Python 3.11, which has no tomllib (the plugin runs on 3.9 too,
    as the cases without tomllib show)."""
    if importlib.util.find_spec("tomllib"):
        check(name, cond, detail)
    else:
        print("skip %s: no tomllib before Python 3.11" % name)


def folders_of(top, packs, toml=True):
    argv = [sys.executable, "-I"] + ([] if toml else [NO_TOMLLIB]) + [CHECKS, "folders", top]
    r = subprocess.run(argv, input=json.dumps(packs), capture_output=True, text=True, timeout=60, cwd=top,
                       env={"PATH": REAL_PATH, "HOME": HOME, "GIT_CONFIG_GLOBAL": "/dev/null"})
    try:
        return json.loads(r.stdout)
    except ValueError:
        return (r.stdout, r.stderr)


topp = new_repo()
commit(topp, {"api/pyproject.toml": '[project]\nname = "api"\ndependencies = ["fastapi"]\n', "api/app/main.py": "x = 1\n",
              "tools/pyproject.toml": '[tool.ruff]\nline-length = 100\n', "tools/t.py": "x = 1\n",
              "web/a.tsx": "export const a = 2\n"})
check_toml("folders: a changed api/app/main.py names api, the folder of its pyproject.toml with project.dependencies",
      folders_of(topp, [PY_PACK]) == ["api"], folders_of(topp, [PY_PACK]))
check_toml("folders: a pyproject.toml without the pack's keys names no folder (tools/ has [tool.ruff] only)",
      "tools" not in folders_of(topp, [PY_PACK]), folders_of(topp, [PY_PACK]))
check("folders without tomllib: a pyproject.toml that exists counts as holding the keys, so tools/ is named too",
      folders_of(topp, [PY_PACK], toml=False) == ["api", "tools"], folders_of(topp, [PY_PACK], toml=False))
write(os.path.join(topp, "web", "package.json"), NEXT)
git(topp, "add", "-A")
git(topp, "commit", "-q", "-m", "next")
check_toml("folders: a package.json pack names web, and the Python pack api",
      folders_of(topp, [NEXT_PACK, PY_PACK]) == ["api", "web"], folders_of(topp, [NEXT_PACK, PY_PACK]))
write(os.path.join(topp, "web", "pyproject.toml"), '[project]\nname = "w"\ndependencies = ["x"]\n')
git(topp, "add", "-A")
git(topp, "commit", "-q", "-m", "both")
check_toml("folders: a folder holding both package.json and pyproject.toml is named once, by either pack",
      folders_of(topp, [NEXT_PACK, PY_PACK]) == ["api", "web"], folders_of(topp, [NEXT_PACK, PY_PACK]))

# -- 7c the Tailwind CSS v4 pack's coded checks (pack-checks/lib/tailwind4.mjs) ---------------------------------------

_spec = importlib.util.spec_from_file_location("pack_checks", CHECKS)
pc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pc)
check("every coded check has its script", all(os.path.isfile(os.path.join(SCRIPTS, "pack-checks", n + ".mjs"))
                                              for n in pc.CODED), sorted(pc.CODED))
TW = "@import \"tailwindcss\";\n"
#: name: (file, faulty, correct)
TAILWIND = {
    "theme-top-level": ("a.css", TW + "@media print { @theme { --color-x: red; } }", TW + "@theme { --color-x: red; }"),
    "keyframes-in-theme": ("a.css", TW + "@theme { --animate-w: w 1s; }\n@keyframes w { to { opacity: 0; } }",
                           TW + "@theme { --animate-w: w 1s; @keyframes w { to { opacity: 0; } } }"),
    "keyframes-outside-theme": ("a.css", TW + "@theme { --color-x: red; @keyframes s { to { opacity: 0; } } }",
                                TW + "@theme { --color-x: red; }\n@keyframes s { to { opacity: 0; } }"),
    "theme-inline-references": ("a.css", TW + "@theme { --font-body: var(--f); }", TW + "@theme inline { --font-body: var(--f); }"),
    "color-inline-references": ("a.css", TW + "@theme { --color-c: var(--c); }", TW + "@theme inline { --color-c: var(--c); }"),
    "breakpoint-units": ("a.css", "@theme { --breakpoint-xs: 30rem; --breakpoint-3xl: 1920px; }",
                         "@theme { --breakpoint-xs: 30rem; --breakpoint-3xl: 120rem; }"),
    "element-styles-base-layer": ("a.css", TW + "h1 { font-size: 2rem; }", TW + "@layer base { h1 { font-size: 2rem; } }"),
    "dark-variant-directive": ("a.css", TW + "@media (prefers-color-scheme: dark) { .s { color: white; } }",
                               TW + ".s { @variant dark { color: white; } }\n@media (prefers-color-scheme: dark) { :root { --c: #000; } }"),
    "variant-stacking": ("a.css", ".l { @variant hover { @variant focus { color: red; } } }", ".l { @variant hover:focus { color: red; } }"),
    "variant-comma-list": ("a.css", ".l { @variant hover { color: red; } @variant focus { color: red; } }",
                           ".l { @variant hover, focus { color: red; } }"),
    "utility-nesting": ("a.css", "@utility sh { x: 1; }\n@utility sh::-webkit-scrollbar { display: none; }",
                        "@utility sh { x: 1; &::-webkit-scrollbar { display: none; } }"),
    "theme-function-dot": ("a.css", ".s { padding: theme(spacing.12); }", ".s { padding: var(--spacing-12); }"),
    "theme-function-var": ("a.css", ".s { color: theme(--color-red-500); }", "@utility t { color: --theme(--color-red-500); }"),
    "theme-function-media": ("a.css", "@media (min-width: theme(screens.xl)) { .l { x: 1; } }",
                             "@media (min-width: theme(--breakpoint-xl)) { .l { x: 1; } }"),
    "no-tailwind-directives": ("a.css", "@tailwind base;\n@tailwind utilities;", TW),
    "theme-vars-unprefixed": ("a.css", "@import \"tailwindcss\" prefix(tw);\n@theme { --tw-color-a: red; }",
                              "@import \"tailwindcss\" prefix(tw);\n@theme { --color-a: red; }"),
    "isolated-styles-reference": ("a.vue", "<style scoped>\n@import \"../main.css\";\n.c { @apply p-4; }\n</style>",
                                  "<style scoped>\n@reference \"../main.css\";\n.c { @apply p-4; }\n</style>"),
    "apply-needs-reference": ("a.module.css", ".p { @apply bg-brand-50 md:p-6; }", "@reference \"../app.css\";\n.p { @apply bg-brand-50; }"),
    "no-preprocessor": ("a.scss", "$g: 1rem;\n.t { @apply flex; gap: $g; }", "$g: 1rem;\n.t { display: flex; gap: $g; }"),
    "no-resolve-config": ("a.js", "import resolveConfig from \"tailwindcss/resolveConfig\";\n", "export const a = 1;\n"),
    "arbitrary-value-spaces": ("a.tsx", "export const A = () => <div className=\"grid grid-cols-[1fr 2fr]\" />;\n",
                               "export const A = () => <div className={`grid grid-cols-[${n}]`} />;\n"),
    "arbitrary-variant-underscore": ("a.tsx", "export const A = () => <div className=\"[&p]:mb-4\" />;\n",
                                     "export const A = () => <div className=\"[&_p]:mb-4 [&>svg]:size-4 [&:nth-child(2)]:p-1\" />;\n"),
    "escaped-underscore-string-raw": ("a.tsx", "export const A = () => <i className={\"content-['a\\_b']\"} />;\n",
                                      "export const A = () => <i className={String.raw`content-['a\\_b']`} />;\n"),
    "ambiguous-variable-type": ("a.tsx", "export const A = () => <h2 className=\"text-(--size)\" />;\n",
                                "export const A = () => <h2 className=\"text-(length:--size) bg-(--c)\" />;\n"),
    "grid-object-commas": ("a.tsx", "export const A = () => <div className=\"grid-cols-[max-content,auto]\" />;\n",
                           "export const A = () => <div className=\"grid-cols-[repeat(2,1fr)] object-[50%_25%]\" />;\n"),
    "peer-before-target": ("a.tsx", "export const A = () => <label><span className=\"peer-invalid:block\" /><input className=\"peer\" /></label>;\n",
                           "export const A = () => <label><input className=\"peer\" /><span className=\"peer-invalid:block\" /></label>;\n"),
    "child-variant-override": ("a.tsx", "export const A = () => <div className=\"*:bg-gray-100\"><b className=\"bg-red-600\" /></div>;\n",
                               "export const A = () => <div className=\"*:bg-gray-100\"><b className=\"text-white\" /></div>;\n"),
    "container-size-block-units": ("a.tsx", "export const A = () => <div className=\"@container\"><p className=\"h-[50cqh]\" /></div>;\n",
                                   "export const A = () => <div className=\"@container-size\"><p className=\"h-[50cqh]\" /></div>;\n"),
    "hidden-attribute-display": ("a.tsx", "export const A = () => <div hidden className=\"flex\" />;\n",
                                 "export const A = ({ o }) => <div hidden={!o} className=\"flex\" />;\n"),
    "outline-color-base": ("a.tsx", "export const A = () => <a className=\"outline transition-colors hover:outline-blue-500\" />;\n",
                           "export const A = () => <a className=\"outline outline-transparent transition-colors hover:outline-blue-500\" />;\n"),
    "transform-none-reset": ("a.tsx", "export const A = () => <img className=\"scale-110 hover:transform-none\" />;\n",
                             "export const A = () => <img className=\"scale-110 hover:scale-none\" />;\n"),
    "transition-list-transform": ("a.tsx", "export const A = () => <b className=\"scale-100 hover:scale-105 transition-[opacity,transform]\" />;\n",
                                  "export const A = () => <b className=\"scale-100 hover:scale-105 transition-[opacity,transform,scale]\" />;\n"),
}
check("the Tailwind table covers every tailwind- check", sorted("tailwind-" + n for n in TAILWIND)
      == sorted(n for n in pc.CODED if n.startswith("tailwind-")))
if have_ts:
    tw = os.path.join(TMP, "tw")
    write(os.path.join(tw, "package.json"), "{}")
    os.makedirs(os.path.join(tw, "node_modules"))
    os.symlink(TS, os.path.join(tw, "node_modules", "typescript"))
    for n, (name, faulty, correct) in TAILWIND.items():
        script = os.path.join(SCRIPTS, "pack-checks", "tailwind-" + n + ".mjs")
        for text, code in ((faulty, 1), (correct, 0)):
            write(os.path.join(tw, name), text)
            p = coded(script, tw, name)
            ids = {m["ruleId"] for f in json.loads(p.stdout or "[]") for m in f["messages"]}
            check("tailwind-%s: %s exits %d" % (n, "faulty" if code else "correct", code),
                  p.returncode == code and ids == ({"tailwind-" + n} if code else set()), (p.returncode, p.stdout, p.stderr))
            os.remove(os.path.join(tw, name))
    #: code the review found flagged wrongly once (name: (file, text)): each passes
    passes = [
        ("theme-function-var", "a.css", ".s { color: theme(--color-red-500 / 50%); }"),
        ("no-tailwind-directives", "a.css", TW + "@tailwind utilities source(none);"),
        ("no-preprocessor", "a.scss", "@use '@angular/material' as mat;\n$t: mat.define-light-theme((color: x));"),
        ("theme-inline-references", "a.css", TW + "@theme { --spacing-gutter: calc(var(--spacing) * 4); }"),
        ("color-inline-references", "a.css", TW + "@theme { --color-b: color-mix(in oklab, var(--color-blue-500) 80%, white); }"),
        ("keyframes-outside-theme", "a.css", TW + "@theme { @keyframes s2 { to { opacity: 0; } } }\n@theme inline { --animate-s2: s2 1s; }"),
        ("child-variant-override", "a.tsx", "export const A = () => <div className=\"*:flex-1 *:p-4\"><b className=\"flex-col !p-2\" /></div>;\n"),
        ("transition-list-transform", "a.tsx", "export const A = () => <b className=\"-translate-x-1/2 transition-[opacity,transform]\" />;\n"),
        ("escaped-underscore-string-raw", "a.tsx", "export const A = () => <i className={cn(\"content-['a\\\\_b']\")} />;\n"),
        ("hidden-attribute-display", "a.tsx", "export const A = () => <Column hidden className=\"flex\" />;\n"),
        ("peer-before-target", "a.tsx", "export const A = ({ o }) => <div>{o ? <i className=\"peer-checked:x\" /> : <b className=\"peer\" />}</div>;\n"),
        ("isolated-styles-reference", "a.module.css", "@import \"../app.css\" reference;\n.c { @apply p-4; }"),
    ]
    for n, name, text in passes:
        write(os.path.join(tw, name), text)
        p = coded(os.path.join(SCRIPTS, "pack-checks", "tailwind-" + n + ".mjs"), tw, name)
        check("tailwind-%s passes %s" % (n, text[:60]), p.returncode == 0, (p.returncode, p.stdout, p.stderr))
        os.remove(os.path.join(tw, name))
    p = subprocess.run([sys.executable, "-c", "import importlib.util as u; s = u.spec_from_file_location('p', %r); "
                        "m = u.module_from_spec(s); s.loader.exec_module(m); print('.css' in m.CODED['tailwind-no-preprocessor'])"
                        % CHECKS], capture_output=True, text=True)
    check("tailwind-no-preprocessor also reads plain .css files, which pass", p.stdout.strip() == "True", p.stdout)
    write(os.path.join(tw, "plain.css"), ".t { display: flex; }")
    p = coded(os.path.join(SCRIPTS, "pack-checks", "tailwind-no-preprocessor.mjs"), tw, "plain.css")
    check("tailwind-no-preprocessor: a plain .css file passes", p.returncode == 0, (p.returncode, p.stdout))
    os.remove(os.path.join(tw, "plain.css"))
    write(os.path.join(tw, "base.css"), TW + "@layer base { * { @apply border-border outline-ring/50; } }")
    write(os.path.join(tw, "a.tsx"), "export const A = () => <a className=\"transition-colors focus-visible:outline-red-500\" />;\n")
    p = coded(os.path.join(SCRIPTS, "pack-checks", "tailwind-outline-color-base.mjs"), tw, "a.tsx")
    check("tailwind-outline-color-base: a stylesheet giving every element an outline colour passes", p.returncode == 0,
          (p.returncode, p.stdout))
    os.remove(os.path.join(tw, "base.css"))
    os.remove(os.path.join(tw, "a.tsx"))
    write(os.path.join(tw, "x.css"), ".a { color: red; }")
    p = coded(os.path.join(SCRIPTS, "pack-checks", "tailwind-theme-top-level.mjs"), tw, "../outside.css")
    check("tailwind check: a file outside the folder is its own error, exit 2", p.returncode == 2, (p.returncode, p.stderr))
    bare = os.path.join(TMP, "tw-bare")
    write(os.path.join(bare, "a.tsx"), "export const A = () => <div />;\n")
    write(os.path.join(bare, "a.css"), "@tailwind base;\n")
    p = coded(os.path.join(SCRIPTS, "pack-checks", "tailwind-peer-before-target.mjs"), bare, "a.tsx")
    check("tailwind markup check without typescript: tool_missing, exit 2", p.returncode == 2 and "tool_missing" in p.stderr,
          (p.returncode, p.stderr))
    p = coded(os.path.join(SCRIPTS, "pack-checks", "tailwind-no-tailwind-directives.mjs"), bare, "a.css")
    check("tailwind stylesheet check needs no typescript", p.returncode == 1, (p.returncode, p.stderr))

# the probe reports no state for a detect file it cannot read (a TOML file without tomllib)
topq = gate_repo()
write(os.path.join(topq, "api", "pyproject.toml"), '[project]\nname = "api"\ndependencies = ["fastapi"]\n[tool.ruff]\n')
git(topq, "add", "-A")
git(topq, "commit", "-q", "-m", "api")


def probe_states(toml):
    srv.calls.clear()
    srv.answers = {"plugin_settings": json.dumps({"rule_packs": [PY_PACK]}), "report_pack_tools": "{}"}
    argv = [sys.executable, "-I"] + ([] if toml else [NO_TOMLLIB]) + [INSTALL, "probe"]
    subprocess.run(argv, input=json.dumps({"session_id": "s1", "cwd": topq}), capture_output=True, text=True, cwd=topq,
                   timeout=60, env={"PATH": REAL_PATH, "HOME": HOME, "ERGANA_AUTH_TEST": "1", "ERGANA_AUTH_KEYCHAIN": "0",
                                    "ERGANA_ORIGIN": srv.origin, "CLAUDE_PROJECT_DIR": topq, "GIT_CONFIG_GLOBAL": "/dev/null"})
    sent = srv.named("report_pack_tools")
    return sorted((t["folder"], t["state"]) for t in sent[0]["arguments"]["tools"]) if sent else None


check_toml("probe: a pyproject.toml with [tool.ruff] is present", probe_states(True) == [("api", "present")], probe_states(True))
check("probe without tomllib: no state for the detect file it cannot read", probe_states(False) == [], probe_states(False))

# -- changed lines: a finding on a line the push did not change is sent apart (DR-0484.D1) ---------------------------
def numbered(n, prefix="line"):
    return "".join("%s %d\n" % (prefix, i) for i in range(1, n + 1))


def lm(line, end=None, rule="r/x"):
    m = {"ruleId": rule, "message": "m", "severity": 2}
    if line is not None:
        m["line"] = line
    if end is not None:
        m["endLine"] = end
    return m


def split_run(top, found, **more):
    """found: {repo path: [eslint messages]}; the fake eslint answers them with exit 1."""
    reset()
    data = [{"filePath": os.path.join(top, rel), "messages": ms} for rel, ms in found.items()]
    env = {"FAKE_RC": "1", "FAKE_OUT": out_file(json.dumps(data)), "FAKE_ERR": out_file("")}
    p, out = run_checks(top, [eslint_check()], env=env, **more)
    return out, (out.get("results") or [{}])[0]


def lines_of(r, key="findings"):
    return [f.get("line") for f in r.get(key, [])]


top_l = new_repo(base_files={"web/e.ts": numbered(5), "web/big.ts": numbered(40), "web/r.ts": numbered(20, "rename"),
                             "web/p.ts": numbered(20, "pure"), "web/d.ts": numbered(10, "del")})
git(top_l, "mv", "web/r.ts", "web/r2.ts")
git(top_l, "mv", "web/p.ts", "web/p2.ts")
d_lines = numbered(10, "del").split("\n")
del d_lines[4]
commit(top_l, {"web/e.ts": numbered(5).replace("line 3", "edited"),
               "web/big.ts": numbered(39) + "last changed\n",
               "web/n.ts": numbered(3, "new"),
               "web/r2.ts": numbered(20, "rename").replace("rename 10", "renamed ten"),
               "web/d.ts": "\n".join(d_lines)})
out, r = split_run(top_l, {"web/e.ts": [lm(3), lm(5)]}, lines=True)
check("lines: a finding on a changed line is kept, one on another line goes to older, both counted",
      out.get("changed_lines") is True and lines_of(r) == [3] and lines_of(r, "older") == [5] and r.get("finding_count") == 1
      and r.get("older_count") == 1 and r.get("outcome") == "failed", (out, r))
out, r = split_run(top_l, {"web/e.ts": [lm(3), lm(3, rule="r/y"), lm(5), lm(4, rule="r/z")]}, lines=True)
check("rule_counts split by changed lines: only the changed findings are counted",
      r.get("rule_counts") == {"r/x": 1, "r/y": 1}, r)
# where by_message (the pack's own findings of a shared rule) meets changed lines: the project's finding on a changed
# line is neither shown nor counted, kept or older; the pack's are split on the changed lines as any other
def by_run(found):
    reset()
    data = [{"filePath": os.path.join(top_l, "web/e.ts"), "messages": found}]
    env = {"FAKE_RC": "1", "FAKE_OUT": out_file(json.dumps(data)), "FAKE_ERR": out_file("")}
    check_ = eslint_check(rule_filter=["no-restricted-syntax"], by_message={"no-restricted-syntax": ["custom-variant"]})
    return (run_checks(top_l, [check_], env=env, lines=True)[1].get("results") or [{}])[0]


project = dict(lm(3, rule="no-restricted-syntax"), message="The project bans this.")
pack = dict(lm(3, rule="no-restricted-syntax"), message="custom-variant: use @custom-variant")
r = by_run([project])
check("by_message and changed lines: the project's finding on a changed line neither shows nor refuses",
      r.get("outcome") == "passed" and not r.get("findings") and not r.get("older") and not r.get("finding_count"), r)
r = by_run([project, pack, dict(pack, line=5)])
check("by_message and changed lines: the pack's findings split on changed lines, the project's left out",
      r.get("outcome") == "failed" and lines_of(r) == [3] and lines_of(r, "older") == [5]
      and r.get("finding_count") == 1 and r.get("older_count") == 1, r)
out, r = split_run(top_l, {"web/big.ts": [lm(i) for i in range(1, 26)] + [lm(40)]}, lines=True)
check("lines: 25 older findings before one changed: the changed one is kept, 20 older shown, 25 counted",
      lines_of(r) == [40] and r.get("finding_count") == 1 and len(r.get("older", [])) == 20 and r.get("older_count") == 25, r)
out, r = split_run(top_l, {"web/n.ts": [lm(2)]}, lines=True)
check("lines: a new file is all changed", lines_of(r) == [2] and r.get("older_count") == 0, r)
out, r = split_run(top_l, {"web/r2.ts": [lm(10), lm(3)]}, lines=True)
check("lines: a rename with an edit: only the edited line is changed", lines_of(r) == [10] and lines_of(r, "older") == [3], r)
out, r = split_run(top_l, {"web/p2.ts": [lm(4)]}, lines=True)
check("lines: a pure rename: every finding is older, the result stays failed with no finding",
      r.get("outcome") == "failed" and r.get("findings") == [] and r.get("finding_count") == 0 and lines_of(r, "older") == [4]
      and r.get("older_count") == 1, r)
out, r = split_run(top_l, {"web/d.ts": [lm(3), lm(4), lm(5), lm(6)]}, lines=True)
check("lines: a deleted line marks the line before and the line after it",
      lines_of(r) == [4, 5] and lines_of(r, "older") == [3, 6], r)
out, r = split_run(top_l, {"web/e.ts": [lm(None), lm(5)]}, lines=True)
check("lines: a finding with no line on a changed file is changed", len(r.get("findings", [])) == 1
      and "line" not in r["findings"][0] and lines_of(r, "older") == [5], r)
out, r = split_run(top_l, {"web/e.ts": [lm(1, 5)]}, lines=True)
check("lines: an ESLint span across a changed line is changed", lines_of(r) == [1] and r.get("older_count") == 0
      and "_end" not in r["findings"][0] and "endLine" not in r["findings"][0], r)
out, r = split_run(top_l, {"web/e.ts": [lm(1, 2)]}, lines=True)
check("lines: a span that misses every changed line is older", r.get("findings") == [] and r.get("older_count") == 1, r)
top_u = new_repo(base_files={"web/u.ts": numbered(5), "web/é.ts": numbered(5)})
commit(top_u, {"web/u.ts": numbered(5).replace("line 2", "edited"), "web/é.ts": numbered(5).replace("line 4", "edited")})
write(os.path.join(top_u, "web", "u.ts"), "added on top\n" + numbered(5).replace("line 2", "edited"))
out, r = split_run(top_u, {"web/u.ts": [lm(1), lm(3), lm(5)]}, lines=True)
check("lines: an uncommitted edit counts as changed, line numbers as the tools read them",
      lines_of(r) == [1, 3] and lines_of(r, "older") == [5], r)
out, r = split_run(top_u, {"web/é.ts": [lm(4), lm(1)]}, lines=True)
check("lines: an accented path is read, not a fallback", out.get("changed_lines") is True and lines_of(r) == [4]
      and lines_of(r, "older") == [1], (out, r))
for key in ("diff.noprefix", "diff.mnemonicPrefix"):
    git(top_u, "config", key, "true")
    out, r = split_run(top_u, {"web/é.ts": [lm(4), lm(1)]}, lines=True)
    git(top_u, "config", "--unset", key)
    check("lines: %s in the user's config still splits" % key, out.get("changed_lines") is True and lines_of(r) == [4]
          and lines_of(r, "older") == [1], (out, r))
top_h = new_repo(base_files={"web/h.ts": numbered(8)})
commit(top_h, {"web/h.ts": numbered(8).replace("line 3", "edited").replace("line 6", "edited")})
git(top_h, "config", "diff.interHunkContext", "5")
out, r = split_run(top_h, {"web/h.ts": [lm(3), lm(4), lm(6)]}, lines=True)
check("lines: diff.interHunkContext in the user's config does not join two edits", lines_of(r) == [3, 6]
      and lines_of(r, "older") == [4], (out, r))
plain_out, plain = split_run(top_l, {"web/e.ts": [lm(3), lm(5)]})
check("no lines key: the output is today's (no changed_lines, no older)", "changed_lines" not in plain_out
      and "older" not in plain and "older_count" not in plain and lines_of(plain) == [3, 5] and plain.get("finding_count") == 2,
      (plain_out, plain))
for odd in (False, "yes", 1):
    out, r = split_run(top_l, {"web/e.ts": [lm(3), lm(5)]}, lines=odd)
    check("lines %r (not true): the output is today's" % (odd,), out == plain_out, (out, plain_out))

# a slow git on the deleted-files diff: the changed lines' reading comes out of the budget, never past it
SLOWGIT = os.path.join(TMP, "slow-git")
os.mkdir(SLOWGIT)
with open(os.path.join(SLOWGIT, "git"), "w") as f:
    f.write('#!/bin/sh\ncase " $* " in *" --diff-filter=D "*) exec sleep 6;; esac\nexec "%s" "$@"\n' % shutil.which("git"))
os.chmod(os.path.join(SLOWGIT, "git"), 0o755)
reset()
began = time.monotonic()
p, out = run_checks(top_l, [eslint_check()], budget=4, lines=True, path=SLOWGIT + os.pathsep + FAKE_PATH,
                    env={"FAKE_SLEEP": "30"})
took = time.monotonic() - began
check("lines: a slow git on the deleted files does not push the checks past the budget (run %.1f s, budget 4 s)" % took,
      took < 6.5 and out.get("time_budget_exhausted") is True
      and [r.get("outcome") for r in out.get("results", [])] == ["timed_out"], (took, out, p.stderr[-500:]))

top_n = os.path.realpath(tempfile.mkdtemp(dir=TMP))
sh("git", "init", "-q", "-b", "trunk", top_n)
write(os.path.join(top_n, "web", "package.json"), "{}")
write(os.path.join(top_n, "web", "pnpm-lock.yaml"))
write(os.path.join(top_n, "web", "a.ts"), numbered(5))
git(top_n, "add", "-A")
git(top_n, "commit", "-q", "-m", "first")
out, r = split_run(top_n, {"web/a.ts": [lm(3), lm(5)]}, lines=True)
check("lines: no base, the changed lines cannot be known: changed_lines false, today's findings, no older",
      out.get("changed_lines") is False and lines_of(r) == [3, 5] and "older" not in r and "older_count" not in r, (out, r))

top_c = new_repo(base_files={"web/h.ts": numbered(5)})
commit(top_c, {"web/huge.ts": ("x" * 999 + "\n") * 17500})
out, r = split_run(top_c, {"web/h.ts": [lm(3)]}, lines=True)
check("lines: a git output cut at its cap: changed_lines false, today's findings, no older",
      out.get("changed_lines") is False and lines_of(r) == [3] and "older" not in r, (out, r))

# -- changed lines: lines merged from the default branch are not the push's (#240) ----------------------------------
def edited(n, prefix, repl):
    return "".join(("%s\n" % repl[i]) if i in repl else "%s %d\n" % (prefix, i) for i in range(1, n + 1))


def git_rc(top, *args):
    return subprocess.run(["git", "-C", top, "-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false", *args],
                          capture_output=True, text=True).returncode


def found_of(r, key="findings"):
    return sorted((os.path.basename(f.get("file", "")), f.get("line")) for f in r.get(key, []))


def trunk_scenario(trunk="main", conflict=False, how="merge", local_only=False, rename_after=False):
    """feat/x with a first commit pushed; the default branch moves on (an edit, a new file, a renamed file) and is pushed;
    the branch takes it in (merge or rebase), then the author edits more. Returns the checkout."""
    top = new_repo(base_files={"web/e.ts": numbered(10), "web/r.ts": numbered(10, "ren")})
    mine = {8: "author"}
    theirs = {2: "trunk"}
    if conflict:
        mine[4], theirs[4] = "author four", "trunk four"
    commit(top, {"web/e.ts": edited(10, "line", mine)})
    git(top, "push", "-q", "-u", "origin", "feat/x")
    if trunk == "main":
        git(top, "checkout", "-q", "main")
    else:
        git(top, "checkout", "-q", "-b", trunk, "main")
    os.remove(os.path.join(top, "web", "r.ts"))
    commit(top, {"web/e.ts": edited(10, "line", theirs), "web/new.ts": numbered(6, "new"),
                 "web/r2.ts": edited(10, "ren", {5: "trunk ren"})})
    if not local_only:
        git(top, "push", "-q", "origin", trunk)
        if trunk != "main":
            git(top, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/" + trunk)
    git(top, "checkout", "-q", "feat/x")
    src = trunk if local_only else "origin/" + trunk
    if how == "rebase":
        git(top, "rebase", "-q", src)
    else:
        rc = git_rc(top, "merge", "-q", "--no-edit", src)
        if conflict:
            assert rc != 0
            write(os.path.join(top, "web", "e.ts"), edited(10, "line", {2: "trunk", 4: "resolved", 8: "author"}))
            git(top, "add", "-A")
            git(top, "commit", "-q", "--no-edit")
        else:
            assert rc == 0
    if rename_after:
        git(top, "mv", "web/new.ts", "web/new2.ts")
        write(os.path.join(top, "web", "new2.ts"), edited(6, "new", {4: "renamed edit"}))
        git(top, "add", "-A")
        git(top, "commit", "-q", "-m", "rename")
    with open(os.path.join(top, "web", "e.ts")) as f:
        later = f.read().replace("line 9", "author later")
    commit(top, {"web/e.ts": later})
    return top


def trunk_run(top):
    found = {"web/e.ts": [lm(2), lm(4), lm(8), lm(9)], "web/new.ts": [lm(2), lm(4)], "web/new2.ts": [lm(2), lm(4)],
             "web/r2.ts": [lm(5), lm(1)]}
    return split_run(top, {k: v for k, v in found.items() if os.path.exists(os.path.join(top, k))}, lines=True)


top_t = trunk_scenario()
out, r = trunk_run(top_t)
check("merged default branch: only the author's line is a finding, the lines main brought are older",
      out.get("changed_lines") is True and found_of(r) == [("e.ts", 9)]
      and {("e.ts", 2), ("new.ts", 2), ("r2.ts", 5), ("e.ts", 8)} <= set(found_of(r, "older")), (out, r))
top_t = trunk_scenario(conflict=True)
out, r = trunk_run(top_t)
check("merged default branch: a line the author resolved in a conflict is a finding, main's own line is older",
      found_of(r) == [("e.ts", 4), ("e.ts", 9)] and ("e.ts", 2) in found_of(r, "older"), (out, r))
top_t = trunk_scenario(trunk="develop")
out, r = trunk_run(top_t)
check("merged default branch: origin/HEAD names the branch when it is not main (origin/main stale)",
      found_of(r) == [("e.ts", 9)] and ("e.ts", 2) in found_of(r, "older"), (out, r))
top_t = trunk_scenario(how="rebase")
out, r = trunk_run(top_t)
check("rebased branch: main's lines are older, the author's lines since the old fork point are changed",
      found_of(r) == [("e.ts", 8), ("e.ts", 9)] and {("e.ts", 2), ("r2.ts", 5)} <= set(found_of(r, "older")), (out, r))
top_t = trunk_scenario(rename_after=True)
out, r = trunk_run(top_t)
check("merged default branch: a file main brought and the author renamed after keeps only the author's edit",
      found_of(r) == [("e.ts", 9), ("new2.ts", 4)] and ("new2.ts", 2) in found_of(r, "older"), (out, r))
top_t = trunk_scenario()
git(top_t, "push", "-q", "origin", "feat/x")
with open(os.path.join(top_t, "web", "e.ts")) as f:
    after_push = f.read().replace("line 7", "after push")
commit(top_t, {"web/e.ts": after_push})
out, r = split_run(top_t, {"web/e.ts": [lm(2), lm(7), lm(9)]}, lines=True)
check("main already merged and pushed on the branch: only the new commit's line is a finding",
      found_of(r) == [("e.ts", 7)] and found_of(r, "older") == [("e.ts", 2), ("e.ts", 9)], (out, r))

# the splits that stay as today: no usable default branch ref, a local main the remote never had, a push on main
top_t = trunk_scenario()
git(top_t, "update-ref", "refs/remotes/origin/main", git(top_t, "rev-parse", "origin/main~1").strip())
out, r = trunk_run(top_t)
check("stale origin/main: main's newer lines still count as changed (today's split)",
      out.get("changed_lines") is True and ("e.ts", 2) in found_of(r) and ("e.ts", 9) in found_of(r), (out, r))
top_t = trunk_scenario()
git(top_t, "update-ref", "-d", "refs/remotes/origin/main")
out, r = trunk_run(top_t)
check("no origin/main: today's split, main's lines count as changed",
      out.get("changed_lines") is True and ("e.ts", 2) in found_of(r) and ("e.ts", 9) in found_of(r), (out, r))
top_t = trunk_scenario(local_only=True)
out, r = trunk_run(top_t)
check("a local main the remote never had: its lines count as changed",
      out.get("changed_lines") is True and ("e.ts", 2) in found_of(r) and ("e.ts", 9) in found_of(r), (out, r))
top_m = new_repo(base_files={"web/e.ts": numbered(10)})
git(top_m, "checkout", "-q", "main")
commit(top_m, {"web/e.ts": edited(10, "line", {3: "pushed"})})
out, r = split_run(top_m, {"web/e.ts": [lm(3), lm(6)]}, lines=True)
check("a push on the default branch: the commit's lines are changed, the rest older",
      out.get("changed_lines") is True and found_of(r) == [("e.ts", 3)] and found_of(r, "older") == [("e.ts", 6)], (out, r))

# -- changed lines: a file moved from a place the check does not cover is checked for the first time (server#3996) ------
def moved_repo(moves, edits=None, base_files=None):
    """A push that moves each old path to its new one, unedited but for `edits`."""
    top = new_repo(base_files=dict({old: numbered(20, old) for old in moves}, **(base_files or {})))
    for old, new in moves.items():
        os.makedirs(os.path.dirname(os.path.join(top, new)), exist_ok=True)
        git(top, "mv", old, new)
    commit(top, dict({"web/a.tsx": "export const a = 2\n"}, **(edits or {})))
    return top


def moved_run(old, new, edit=None, base_files=None, path=FAKE_PATH, **extra):
    """(changed lines, older lines) of the findings on lines 3 and 10 of `new`, line 10 edited when `edit`."""
    text = numbered(20, old).replace("%s 10\n" % old, "edited\n")
    top = moved_repo({old: new}, {new: text} if edit else None, base_files)
    reset()
    data = [{"filePath": os.path.join(top, new), "messages": [lm(3), lm(10)]}]
    env = {"FAKE_RC": "1", "FAKE_OUT": out_file(json.dumps(data)), "FAKE_ERR": out_file("")}
    p, out = run_checks(top, [eslint_check(**extra)], env=env, lines=True, path=path)
    r = (out.get("results") or [{}])[0]
    return lines_of(r), lines_of(r, "older")


ROOT_PROJECT = {"package.json": "{}"}
NOTREE = os.path.join(TMP, "no-ls-tree")
os.mkdir(NOTREE)
with open(os.path.join(NOTREE, "git"), "w") as f:
    f.write('#!/bin/sh\ncase " $* " in *" ls-tree "*) exit 1;; esac\nexec "%s" "$@"\n' % shutil.which("git"))
os.chmod(os.path.join(NOTREE, "git"), 0o755)
for name, args, more, expected in (
        ("from an ignored folder (dist/)", ("web/dist/x.ts", "web/src/x.ts"), {}, ([3, 10], [])),
        ("from a folder outside any project", ("tools/x.ts", "web/src/x.ts"), {}, ([3, 10], [])),
        ("from a file the tool does not read", ("web/x.txt", "web/src/x.ts"), {}, ([3, 10], [])),
        ("between two folders of a project", ("web/lib/x.ts", "web/src/x.ts"), {}, ([], [3, 10])),
        ("between two of the check's projects", ("docs/x.ts", "web/src/x.ts"), {"folders": ("web", "docs")}, ([], [3, 10])),
        ("from a project the check does not name (it may be covered: unknown)", ("docs/x.ts", "web/src/x.ts"), {},
         ([], [3, 10])),
        ("from the root's project, which the check does not name (unknown)", ("tools/x.ts", "web/src/x.ts"),
         {"base_files": ROOT_PROJECT}, ([], [3, 10])),
        ("from a folder whose old project is written :odd", (":odd/x.ts", "web/src/x.ts"),
         {"base_files": {":odd/package.json": "{}"}}, ([], [3, 10])),
        ("from outside any project, which git cannot tell", ("tools/x.ts", "web/src/x.ts"),
         {"path": NOTREE + os.pathsep + FAKE_PATH}, ([], [3, 10])),
        ("with an edit, from an ignored folder", ("web/dist/x.ts", "web/src/x.ts"), {"edit": True}, ([3, 10], [])),
        ("with an edit, between two covered folders", ("web/lib/x.ts", "web/src/x.ts"), {"edit": True}, ([10], [3]))):
    got = moved_run(*args, **more)
    check("moved %s: %s" % (name, "all changed" if not expected[1] else "today's rule"), got == expected, got)

# the old place's project is the one it had before the push: a whole project moved, its package.json too
top_v = moved_repo({"old/package.json": "new/package.json", "old/x.ts": "new/x.ts"})
reset()
env = {"FAKE_RC": "1", "FAKE_ERR": out_file(""),
       "FAKE_OUT": out_file(json.dumps([{"filePath": os.path.join(top_v, "new/x.ts"), "messages": [lm(3)]}]))}
r = (run_checks(top_v, [eslint_check(folders=("new",))], env=env, lines=True)[1].get("results") or [{}])[0]
check("moved with its whole project: today's rule", lines_of(r) == [] and lines_of(r, "older") == [3], r)

# coverage is per check: ESLint never read the .less file, the stylesheet check did
top_v = moved_repo({"web/x.less": "web/src/x.css"})
reset()
env = {"FAKE_RC": "1", "FAKE_ERR": out_file(""),
       "FAKE_OUT": out_file(json.dumps([{"filePath": os.path.join(top_v, "web/src/x.css"), "messages": [lm(3)]}]))}
css = {"pack": "tailwind", "check_id": "css", "kind": "pattern", "engine": 6, "result": "exit_code", "folders": ["web"],
       "rule": {"engine": 6, "language": "css", "files": {"extensions": [".css", ".less"]},
                "report": {"node": {"at": {"name": ["theme"]}}}}}
res = {x["check_id"]: x for x in run_checks(top_v, [eslint_check(), css], env=env, lines=True)[1].get("results", [])}
check("moved: covered by one check only, all changed for the other one alone",
      lines_of(res.get("eslint-next", {})) == [3] and lines_of(res.get("css", {})) == []
      and lines_of(res.get("css", {}), "older") == [3], res)

# Python: the old place's project is its pyproject.toml's, a root package.json says nothing of it
def ruff_moved(old, base_files):
    top = moved_repo({old: "api/x.py"}, base_files=dict({"api/pyproject.toml": ""}, **base_files))
    write(os.path.join(top, "api", ".venv", "bin", "ruff"), FAKE)
    os.chmod(os.path.join(top, "api", ".venv", "bin", "ruff"), 0o755)
    found = [{"filename": os.path.join(top, "api/x.py"), "code": "F401", "message": "m", "location": {"row": 3, "column": 1},
              "end_location": {"row": 3, "column": 2}}]
    env = {"FAKE_RC": "1", "FAKE_OUT": out_file(json.dumps(found)), "FAKE_ERR": out_file("")}
    ruff = {"pack": "fastapi", "check_id": "ruff", "kind": "tool", "tool": "ruff", "result": "ruff_json", "folders": ["api"]}
    r = (run_checks(top, [ruff], env=env, lines=True)[1].get("results") or [{}])[0]
    return lines_of(r), lines_of(r, "older")


got = ruff_moved("scripts/x.py", ROOT_PROJECT)
check("moved Python file from outside any Python project: all changed", got == ([3], []), got)
got = ruff_moved("other/x.py", {"other/pyproject.toml": ""})
check("moved Python file from a Python project the check does not name: today's rule", got == ([], [3]), got)

# the default branch made the move: nothing of it is the push's
top_v = new_repo(base_files={"web/dist/x.ts": numbered(20)})
commit(top_v, {"web/a.tsx": "export const a = 2\n"})
git(top_v, "push", "-q", "-u", "origin", "feat/x")
git(top_v, "checkout", "-q", "main")
os.makedirs(os.path.join(top_v, "web", "src"))
git(top_v, "mv", "web/dist/x.ts", "web/src/x.ts")
git(top_v, "commit", "-q", "-m", "move")
git(top_v, "push", "-q", "origin", "main")
git(top_v, "checkout", "-q", "feat/x")
git(top_v, "merge", "-q", "--no-edit", "origin/main")
out, r = split_run(top_v, {"web/src/x.ts": [lm(3)]}, lines=True)
check("moved by the default branch, merged in: no line is the push's", lines_of(r) == [] and lines_of(r, "older") == [3],
      (out, r))
git(top_v, "mv", "web/src/x.ts", "web/src/y.ts")
git(top_v, "commit", "-q", "-m", "again")
out, r = split_run(top_v, {"web/src/y.ts": [lm(3)]}, lines=True)
check("moved by the default branch, then by the push between covered folders: today's rule",
      lines_of(r) == [] and lines_of(r, "older") == [3], (out, r))

# -- unrun_rules through eslint-run.mjs (here the fake node): the rules it names as not run ------------------------------
top_e = new_repo()
write(os.path.join(top_e, "web", "node_modules", ".bin", "eslint"), "#!/bin/sh\nexit 0\n")
os.chmod(os.path.join(top_e, "web", "node_modules", ".bin", "eslint"), 0o755)
commit(top_e, {"web/a.tsx": "export const a = 2\n"})


def runner(rc, out_text, err_text, rule_filter):
    reset()
    env = {"FAKE_RC": str(rc), "FAKE_OUT": out_file(out_text), "FAKE_ERR": out_file(err_text)}
    return run_checks(top_e, [eslint_check(rule_filter=rule_filter)], env=env)[1].get("results") or [{}]


results = runner(2, "", "rule not found or not enabled: react/jsx-key ergana/no-x\n", ["react/jsx-key", "ergana/no-x"])
check("unrun_rules: the runner's exit 2 names the rules not run; an ergana/* wrapper is no project setting to enable",
      [x.get("outcome") for x in results] == ["tool_missing"] and results[0].get("unrun_rules") == ["react/jsx-key"],
      results)
results = runner(2, "", "rule not found or not enabled: ergana/no-x\n", ["ergana/no-x"])
check("unrun_rules: none when only ergana/* wrappers did not run", [x.get("outcome") for x in results] == ["tool_missing"]
      and "unrun_rules" not in results[0], results)
found = eslint_output([msg("react/jsx-key", 1)], path=os.path.join(top_e, "web", "a.tsx"))
results = runner(1, found, "rule not found or not enabled: react/no-danger\n", ["react/jsx-key", "react/no-danger"])
check("unrun_rules beside findings: the added tool_missing result names the rule, the failed one counts its own",
      [x.get("outcome") for x in results] == ["failed", "tool_missing"] and results[1].get("unrun_rules") == ["react/no-danger"]
      and "unrun_rules" not in results[0] and results[0].get("rule_counts") == {"react/jsx-key": 1}, results)

# -- claude-plugins#267: past the server's 200 results a push sends several reports, every result once ----------------
many = [dict(CHECK_WIRE, check_id="c%03d" % i) for i in range(201)]
passing = {"FAKE_RC": "0", "FAKE_OUT": out_file(eslint_output([]))}


def batch_answers(answer):
    return {"before_edit": json.dumps({"pack_checks": many}), "report_pack_checks": answer}


def has(arguments, check_id):
    return any(x.get("check_id") == check_id for x in arguments["results"])


REFUSE = json.dumps({"decision": "refuse", "message": LINE, "additionalContext": "- c200"})
p = push(top5, batch_answers(json.dumps({"decision": "allow"})), env=passing)
reports = sorted(srv.named("report_pack_checks"), key=lambda c: len(c["arguments"]["results"]), reverse=True)
sent = [x["check_id"] for c in reports for x in c["arguments"]["results"]]
check("201 results: two reports of 200 and 1, every result sent once, the push allowed",
      [len(c["arguments"]["results"]) for c in reports] == [200, 1] and sorted(sent) == sorted(c["check_id"] for c in many)
      and p.returncode == 0 and "deny" not in p.stdout, (p.returncode, p.stdout, p.stderr, [len(c["arguments"]["results"]) for c in reports]))
check("one duration per push: only the first report carries duration_ms, every report the repo",
      [("duration_ms" in c["arguments"]) for c in reports] == [True, False]
      and all(c["arguments"].get("repo") for c in reports), [c["arguments"].keys() for c in reports])
topm = gate_repo()
commit(topm, {"web/m.py": "x = 1\n"})
p = push(topm, {"before_edit": json.dumps({"pack_checks": [dict(ruff_check(), pack="nextjs", check_id="no-ruff")] + many}),
                "report_pack_checks": json.dumps({"decision": "allow"})}, env=passing)
sent = [[(x["check_id"], x["outcome"]) for x in c["arguments"]["results"]] for c in srv.named("report_pack_checks")]
check("a missing tool is in the last report: the state it gives its pack and folder is the one kept",
      [len(part) for part in sent] == [200, 2] and sent[-1][-1] == ("no-ruff", "tool_missing"), [part[-2:] for part in sent])
p = push(top5, batch_answers(lambda a: REFUSE if has(a, "c200") else json.dumps({"decision": "allow"})), env=passing)
h = (json.loads(p.stdout) if p.stdout.strip() else {}).get("hookSpecificOutput", {})
check("a refusal in the second report refuses the push", p.returncode == 0 and h.get("permissionDecision") == "deny"
      and h.get("permissionDecisionReason") == LINE and h.get("additionalContext") == "- c200", (p.stdout, p.stderr))
p = push(top5, batch_answers(lambda a: REFUSE if has(a, "c200") else "HTTP500"), env=passing)
h = (json.loads(p.stdout) if p.stdout.strip() else {}).get("hookSpecificOutput", {})
check("a report that fails to send never undoes another report's refusal: the push is refused",
      p.returncode == 0 and h.get("permissionDecision") == "deny" and h.get("permissionDecisionReason") == LINE,
      (p.returncode, p.stdout, p.stderr))


def refuse_then_hang(a):
    if has(a, "c200"):
        time.sleep(30)  # past the part's own timeout: this part never answers
    return REFUSE


p = push(top5, batch_answers(refuse_then_hang), env=passing)
h = (json.loads(p.stdout) if p.stdout.strip() else {}).get("hookSpecificOutput", {})
check("a refusal in the first report stands when the second times out: the push is refused",
      p.returncode == 0 and h.get("permissionDecision") == "deny" and h.get("permissionDecisionReason") == LINE,
      (p.returncode, p.stdout, p.stderr))
p = push(top5, batch_answers(lambda a: "HTTP500" if has(a, "c000") else json.dumps({"decision": "allow"})), env=passing)
check("no refusal and one report failing: the could-not-reach line, exit 1 (the push goes through)",
      p.returncode == 1 and p.stderr.strip().startswith("Ergana ›") and "deny" not in p.stdout, (p.returncode, p.stdout, p.stderr))
p = push(top5, batch_answers(json.dumps({"decision": "allow", "message": ADVISED, "additionalContext": "- x"})), env=passing)
out = json.loads(p.stdout) if p.stdout.strip() else {}
check("the same advisory line from two reports is shown once, both contexts reach the agent",
      out.get("systemMessage", "").count(ADVISED) == 1
      and out.get("hookSpecificOutput", {}).get("additionalContext") == "- x\n\n- x", p.stdout)

# -- the vendored parser: the file of @babel/parser 7.29.19's published tarball (vendor/README.md) -----------------
with open(os.path.join(SCRIPTS, "pack-checks", "vendor", "babel-parser.cjs"), "rb") as f:
    check("vendored parser: babel-parser.cjs is @babel/parser 7.29.19's lib/index.js", hashlib.sha256(f.read()).hexdigest()
          == "3a241d43b5ab6f6a4a1cba77e79ffc47f579184b18f8c8fe41457cbd0fd1d796")

print()
if failed:
    print("FAILED: " + ", ".join(failed))
    sys.exit(1)
print("all ok")
shutil.rmtree(TMP, ignore_errors=True)
