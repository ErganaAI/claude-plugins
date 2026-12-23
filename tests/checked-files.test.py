#!/usr/bin/env python3
"""The files a pack result names as checked (ErganaAI/server#3792), through pack-checks.py with a real `node` and git:

    python3 tests/checked-files.test.py

checked_files holds the sha256 of a file's path as a finding names it, only for a pushed file every rule of the check
read: the server reads an old alert on such a file as fixed, so every doubt leaves the file out. ESLint's own cases are
in eslint-run.test.py, Ruff's in pack-checks.test.py.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHECKS = os.path.join(ROOT, "plugins", "ergana", "scripts", "pack-checks.py")
TMP = os.path.realpath(tempfile.mkdtemp())
ENV = {"PATH": os.environ["PATH"], "HOME": TMP, "GIT_CONFIG_GLOBAL": "/dev/null"}
failed = []


def check(name, cond, detail=""):
    print(("ok   " + name) if cond else "FAIL %s: %s" % (name, str(detail)[:900]))
    if not cond:
        failed.append(name)


def git(top, *args):
    subprocess.run(["git", "-C", top, "-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false"] + list(args),
                   capture_output=True, check=True, env=ENV)


def write(path, text=""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def commit(top, files):
    for rel, text in files.items():
        write(os.path.join(top, rel), text)
    git(top, "add", "-A")
    git(top, "commit", "-q", "-m", "change")


def repo(changed, base=None):
    """A checkout holding `base` on main (pushed), then `changed` committed on a branch: the push's files."""
    top = os.path.realpath(tempfile.mkdtemp(dir=TMP))
    git(top, "init", "-q", "-b", "main")
    commit(top, dict({"web/package.json": "{}"}, **(base or {})))
    git(top, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(top, "checkout", "-q", "-b", "feat")
    commit(top, changed)
    return top


def run(top, rule_or_check, budget=60, env=None, **extra):
    """The first result of one check on web/, a pattern rule or a whole check."""
    one = rule_or_check if "pack" in rule_or_check else {
        "pack": "pk", "check_id": "c", "kind": "pattern", "engine": rule_or_check["engine"], "rule": rule_or_check,
        "result": "exit_code", "folders": ["web"]}
    payload = dict({"top": top, "session_top": top, "checks": [one], "budget": budget}, **extra)
    p = subprocess.run([sys.executable, "-I", CHECKS], input=json.dumps(payload), capture_output=True, text=True,
                       env=env or ENV, cwd=top, timeout=120)
    return (json.loads(p.stdout).get("results") or [{}])[0]


def sha(*paths):
    return sorted(hashlib.sha256(p.encode()).hexdigest() for p in paths)


def named(r, *paths):
    return r.get("checked_files", []) == sha(*paths)


def rule(language, engine, extensions, node, **more):
    return dict({"engine": engine, "language": language, "files": {"extensions": extensions}, "report": {"node": node}}, **more)


JS = rule("js", 1, [".ts", ".tsx"], {"call": {"callee": {"equals": "bad"}}})
PY = rule("python", 1, [".py"], {"call": {"callee": {"equals": "bad"}}})
SQL = rule("sql", 9, [".sql", ".ts"], {"node": {"type": "CreateStmt", "fields": [
    {"path": ["relation", "relname"], "name": {"prefix": "pg_"}}]}})
CODED = {"pack": "tw", "check_id": "tw", "kind": "coded", "name": "tailwind-peer-before-target", "result": "exit_code",
         "folders": ["web"]}

# -- a pass and a failure name their files as their findings do -----------------------------------------------------
for language, r_, ext, bad, clean, broken in (
        ("js", JS, ".ts", "bad()\n", "ok()\n", "const = (\n"),
        ("python", PY, ".py", "bad()\n", "ok()\n", "def f(:\n"),
        ("sql", SQL, ".sql", "create table pg_x (a int);\n", "create table x (a int);\n", "create tabel (;\n")):
    top = repo({"web/dir é/a" + ext: bad, "web/b" + ext: clean})
    r = run(top, r_)
    file = (r.get("findings") or [{}])[0].get("file")
    check("%s: a failed check names the finding's own file string, hashed, and the clean file" % language,
          r.get("outcome") == "failed" and file == "web/dir é/a" + ext and named(r, file, "web/b" + ext), r)
    commit(top, {"web/dir é/a" + ext: clean})
    r = run(top, r_)
    check("%s: once fixed, the pass names the same hash" % language,
          r.get("outcome") == "passed" and named(r, file, "web/b" + ext), r)
    commit(top, {"web/broken" + ext: broken})
    r = run(top, r_)
    check("%s: a file the parser cannot read is not named, beside one it read" % language,
          sha("web/broken" + ext)[0] not in r.get("checked_files", []), r)
    commit(top, {"web/b" + ext: bad})
    r = run(top, r_)
    check("%s: nor when the check fails on another file" % language,
          r.get("outcome") == "failed" and named(r, "web/dir é/a" + ext, "web/b" + ext), r)
    r = run(repo({"web/broken" + ext: broken}), r_)
    check("%s: a check in error names nothing" % language, r.get("outcome") == "error" and "checked_files" not in r, r)

# -- what each engine could not read whole --------------------------------------------------------------------------
r = run(repo({"web/a.ts": "db.query('create tabel pg_x (a int)')\n", "web/b.ts": "say('hello')\n"}), SQL)
check("sql: a string that starts like SQL and does not parse leaves its file out", named(r, "web/b.ts"), r)
r = run(repo({"web/a.sql": "create function f() returns void language sql as $$ selec 1 $$;\n",
              "web/b.sql": "create function g() returns void language sql as $$ select 1 $$;\n"}), SQL)
check("sql: a function body that does not parse leaves its file out", named(r, "web/b.sql"), r)

VUE = rule("vue", 8, [".vue"], {"call": {"callee": {"equals": "bad"}}})
r = run(repo({"web/a.vue": "<template><p :title=\"a b c\" /></template>\n", "web/b.vue": "<template><p :title=\"a\" /></template>\n"}), VUE)
check("vue: an expression that does not parse leaves its file out", r.get("outcome") == "passed" and named(r, "web/b.vue"), r)

r = run(repo({"web/a.html": "<p class=\"x\"></p>\n"}), CODED)
check("a coded check names the files it read", r.get("outcome") == "passed" and named(r, "web/a.html"), r)

CSS = rule("css", 6, [".css"], {"at": {"name": ["bad"]}})
r = run(repo({"web/a.css": "@bad x;\n", "web/b.css": "a { color: red\n"}), CSS)
check("css: a stylesheet that does not parse is not named", named(r, "web/a.css"), r)

# -- which files: pushed, still there, as pushed, a path the server takes -------------------------------------------
top = repo({"web/new.ts": "ok()\n", "web/kept.ts": "ok(2)\n"},
           base={"web/gone.ts": "ok()\n", "web/kept.ts": "ok()\n", "web/other.ts": "ok()\n"})
git(top, "rm", "-q", "web/gone.ts")
git(top, "mv", "web/new.ts", "web/renamed.ts")
git(top, "commit", "-q", "-m", "move")
r = run(top, JS)
check("a deleted file, a renamed one's old path and a file the push leaves alone are not named",
      named(r, "web/kept.ts", "web/renamed.ts"), r)
write(os.path.join(top, "web", "kept.ts"), "ok(3)\n")
r = run(top, JS)
check("a file whose text on disk is not the pushed one is not named", named(r, "web/renamed.ts"), r)
os.symlink("other.ts", os.path.join(top, "web", "link.ts"))
git(top, "add", "-A")
git(top, "commit", "-q", "-m", "link")
r = run(top, JS)
check("a link to a file the push leaves alone names nothing", named(r, "web/kept.ts", "web/renamed.ts"), r)
git(top, "update-ref", "-d", "refs/remotes/origin/main")
git(top, "branch", "-D", "main")
r = run(top, JS)
check("with no base every tracked file is checked and none is named", r.get("outcome") == "passed" and "checked_files" not in r, r)

long = "web/" + "/".join(["d" * 95] * 3) + "/"
at = long + "a" * (297 - len(long)) + ".ts"
r = run(repo({at: "ok()\n", long + "a" * (298 - len(long)) + ".ts": "ok()\n", "web/a\nb.ts": "ok()\n", "web/b.ts": "ok()\n"}), JS)
check("a path of 300 characters is named, one of 301 or with a control character is not",
      len(at) == 300 and named(r, at, "web/b.ts"), r)
r = run(repo({"web/f%03d.ts" % i: "ok()\n" for i in range(130)}), JS)
got = r.get("checked_files", [])
check("at most 100 are named, sorted, none twice", len(got) == 100 and got == sorted(set(got)), len(got))

# -- a cut list, a check that did not end ---------------------------------------------------------------------------
r = run(repo({"web/a.ts": "bad()\n" * 20, "web/b.ts": "ok()\n"}), JS)
check("20 findings, the whole list: files named", named(r, "web/a.ts", "web/b.ts"), r)
r = run(repo({"web/a.ts": "bad()\n" * 21, "web/b.ts": "ok()\n"}), JS)
check("21 findings, a cut list: no file named", r.get("finding_count") == 21 and "checked_files" not in r, r)
top = repo({"web/a.ts": "bad()\n" * 21 + "ok()\n"}, base={"web/a.ts": "bad()\n" * 21})
r = run(top, JS, lines=True)
check("a cut list of older findings: no file named", r.get("older_count") == 21 and "checked_files" not in r, r)
BIN = os.path.join(TMP, "bin")


def tool(path, body):
    write(path, "#!/bin/sh\n" + body)
    os.chmod(path, 0o755)


SAYS = "echo 'checked: [0]' >&2\n"
for what, body, outcome in (("timed out", SAYS + "sleep 20", "timed_out"), ("in error", SAYS + "exit 2", "error"),
                            ("whose tool is missing", SAYS + "echo tool_missing >&2; exit 2", "tool_missing")):
    tool(os.path.join(BIN, "node"), body)
    r = run(repo({"web/a.ts": "ok()\n"}), JS, budget=3, env=dict(ENV, PATH=BIN + os.pathsep + ENV["PATH"]))
    check("a check %s names nothing, whatever its engine said" % what, r.get("outcome") == outcome and "checked_files" not in r, r)

# -- Squawk: a fake one, answering from web/out.json ----------------------------------------------------------------
SQUAWK = {"pack": "pg", "check_id": "sq", "kind": "tool", "tool": "squawk", "result": "squawk_json", "folders": ["web"],
          "rule_filter": ["ban-drop-table"]}


def squawk(files, entries=(), **more):
    top = repo(dict(files, **{".gitignore": "node_modules\n"}))
    tool(os.path.join(top, "web", "node_modules", ".bin", "squawk"),
         "cat <<'E'\n%s\nE\nexit %d\n" % (json.dumps([{"file": f, "line": 0, "rule_name": n, "message": "m"} for f, n in entries]),
                                         bool(entries)))
    return run(top, dict(SQUAWK, **more))


TWO = {"web/a.sql": "drop table a;\n", "web/b.sql": "select 1;\n"}
r = squawk(TWO, [("a.sql", "ban-drop-table")])
check("Squawk: a failure names both files", r.get("outcome") == "failed" and named(r, "web/a.sql", "web/b.sql"), r)
r = squawk(TWO, [("a.sql", "syntax-error")])
check("Squawk: a file it cannot parse is not named", r.get("outcome") == "passed" and named(r, "web/b.sql"), r)
r = squawk(dict(TWO, **{"web/a.sql": "-- squawk-ignore ban-drop-table\ndrop table a;\n"}))
check("Squawk: a file with a comment that turns a rule off is not named", named(r, "web/b.sql"), r)
r = squawk(dict(TWO, **{".squawk.toml": "excluded_rules = []\n"}))
check("Squawk: with a .squawk.toml no file is named", r.get("outcome") == "passed" and "checked_files" not in r, r)
r = squawk(TWO, rule_filter=[])
check("a tool with no rule_filter names nothing", r.get("outcome") == "passed" and "checked_files" not in r, r)

shutil.rmtree(TMP, ignore_errors=True)
print()
if failed:
    print("FAILED: " + ", ".join(failed))
    sys.exit(1)
print("all ok")
