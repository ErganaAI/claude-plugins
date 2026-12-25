#!/usr/bin/env python3
"""A check's min_version in pack-checks.py: the version a project is on, read from its manifests and its installed copy,
and the folders under the minimum left out of the check. Run: python3 tests/min-version.test.py"""
import atexit
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHECKS = os.path.join(ROOT, "plugins", "ergana", "scripts", "pack-checks.py")
spec = importlib.util.spec_from_file_location("pack_checks", CHECKS)
pc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pc)
TMP = os.path.realpath(tempfile.mkdtemp())
atexit.register(shutil.rmtree, TMP, ignore_errors=True)
TOML = sys.version_info >= (3, 11)  # before it a pyproject.toml cannot be read: only the installed copy tells
failed = []


def check(name, cond, detail=""):
    print("ok   " + name if cond else "FAIL %s: %s" % (name, str(detail)[:600]))
    if not cond:
        failed.append(name)


def write(top, files):
    for rel, text in files.items():
        path = os.path.join(top, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text if isinstance(text, str) else json.dumps(text))


def tree(files):
    top = os.path.realpath(tempfile.mkdtemp(dir=TMP))
    write(top, files)
    return top


# -- the lowest version a constraint allows, against 4.3.0 (npm) or 0.95.1 (Python): True under, None not told -------
def under(spec, python, floor):
    bound = pc.lower_bound(spec, python)
    return None if bound is None else bound < pc.version_key(floor, False)


NPM = {
    "4.1.17": True, "4.3.0": False, "v4.3.0": False, "=4.2.9": True, "4.10.0": False, "5.0.0": False, "4": True, "4.3": False,
    "4.x": True, "4.3.x": False, "^4.0.14": True, "^4.3.0": False, "~4.2.1": True, "~4.3": False, ">=4.1 <5": True,
    ">= 4.3.0 < 5": False, ">4.2": False, ">4.2.1": True, ">4": False, "4.1 - 4.5": True, "4.3.0 - 5": False, "^3 || ^4": True,
    "^4.3 || ^5": False, "^4.3||^3.4": True, "4.3.0-beta.1": True, "^4.4.0-beta.1": False, "4.3.0+build": False,
    "0.0.0-insiders.f3a1b2": False, ">=4.3.0-0": False, ">=4.2.0-0": True, ">0": True,
    ">=0": None, ">=0.0.0": None, ">=0.0.0-0": None, "0.x": None, "^0": None, "^4 || >=0": None,
    ">=v0": None, "v0": None, ">=0.0.0-alpha": None, "=0.0.0-insiders.f3a1b2": False,
    "*": None, "": None, "x": None, "latest": None, "next": None, "<5": None, "catalog:": None, "catalog:css": None, "^": None,
    "file:../x": None, "git+https://x.test/a.git#v4.1.0": None, "https://x.test/a-4.1.0.tgz": None, "^4 || *": None,
    "owner/repo": None, "4.1.0 " * 60: None, None: None, 4: None}
PY = {
    "==0.79.1": True, "===0.79.1": True, "==0.79.*": True, "0.79.1": True, "^0.79.1": True, "~0.95.1": False, "~=0.95.1": False,
    "~=0.95": True, ">=0.95.1,<1": False, ">=0.79, !=0.80, <1.0": True, "<1.0,>=0.95.1": False, ">0.95": True, "==0.95.1rc1": True,
    "==0.95.1.dev3": True, "==0.95.1.post1": False, "==0.95.1-1": False, "==0.95.1+local": False, "==0.95.0.post2": True, "==1!0.1": False,
    "^0.79 || ^0.100": True, ">=0.100": False, ">=0": None, ">=0,<1": None, "==0.*": None, ">=0.dev0": None, ">=0.0a1": None, ">0": None, "": None, "*": None, "<1": None, "!=0.90": None, "@ https://x.test/a.whl": None}
for specs, python, floor in ((NPM, False, "4.3.0"), (PY, True, "0.95.1")):
    for spec, want in specs.items():
        got = under(spec, python, floor)
        check("%s %r against %s" % ("python" if python else "npm", str(spec)[:40], floor), got is want, got)

# -- the served key -----------------------------------------------------------------------------------------------------
TW = {"package": "tailwindcss", "version": "4.3.0"}
FA = {"package": "fastapi", "version": "0.95.1"}


def eslint(folders=("web",), **extra):
    return dict({"pack": "tailwind4", "check_id": "c", "kind": "tool", "tool": "eslint", "result": "eslint_json",
                 "folders": list(folders)}, **extra)


def ruff(folders=(".",), **extra):
    return dict(eslint(folders, tool="ruff", result="ruff_json"), **extra)


coded = {"pack": "tailwind4", "check_id": "c", "kind": "coded", "name": "tailwind-variant-comma-list", "result": "exit_code", "folders": ["."]}
for one in (eslint(), ruff(), coded):
    check("min_version is known on kind %s" % one["kind"], (pc.valid(dict(one, min_version=TW)) or {}).get("min_version") == TW)
check("a scoped package is a package", pc.valid(eslint(min_version={"package": "@tailwindcss/vite", "version": "4"})) is not None)
for bad in (None, "4.3.0", [], {}, {"package": "tailwindcss"}, dict(TW, more=1), dict(TW, version=4), dict(TW, version="^4.3"),
            dict(TW, version="4.3.0-beta"), dict(TW, version="0.0.0"), dict(TW, version="4.3\n"), dict(TW, version=""),
            dict(TW, package="../x"), dict(TW, package="@a/../b"), dict(TW, package="a/b"), dict(TW, package=""), dict(TW, package="/etc"),
            dict(TW, package=["tailwindcss"])):
    check("a malformed min_version is refused: %r" % (bad,), pc.valid(eslint(min_version=bad)) is None)


# -- the project's version: manifests, then the installed copy ------------------------------------------------------------
def left_out(files, folder="web", one=None, links=()):
    top = tree(files)
    for rel, target in links:
        os.makedirs(os.path.dirname(os.path.join(top, rel)), exist_ok=True)
        os.symlink(target, os.path.join(top, rel))
    os.makedirs(os.path.join(top, folder), exist_ok=True)
    return pc.under_floor(pc.valid(one or eslint(min_version=TW)), os.path.realpath(os.path.join(top, folder)), top)


def dev(spec, section="devDependencies"):
    return {section: {"tailwindcss": spec}}


def copy(version, name="tailwindcss"):
    return {"name": name, "version": version}


MOD = "node_modules/tailwindcss/package.json"
OUTSIDE = tree({"tailwindcss/package.json": copy("4.1.0"), "package.json": dev("^4.1.0"),
                "lib/python3.12/site-packages/fastapi-0.79.1.dist-info/METADATA": ""})
for name, files, want in (
    ("no manifest names it, none installed", {"web/package.json": {}}, False),
    ("under, not installed", {"web/package.json": dev("^4.1.0")}, True),
    ("at the minimum, not installed", {"web/package.json": dev("^4.3.0")}, False),
    ("the range is under, the copy newer", {"web/package.json": dev("^4.0.14"), "web/" + MOD: copy("4.3.1")}, False),
    ("the range is under, the copy too", {"web/package.json": dev("^4.0.14"), "web/" + MOD: copy("4.2.4")}, True),
    ("the range is at the minimum, the copy stale", {"web/package.json": dev("^4.3.0"), "web/" + MOD: copy("4.1.0")}, False),
    ("a copy hoisted to the root", {"web/package.json": dev("^4.0.14"), MOD: copy("4.3.1")}, False),
    ("the nearest copy wins", {"web/package.json": dev("^4.0.14"), MOD: copy("4.3.1"), "web/" + MOD: copy("4.1.0")}, True),
    ("catalog:, copy under", {"web/package.json": dev("catalog:"), "web/" + MOD: copy("4.1.0")}, True),
    ("catalog:, no copy", {"web/package.json": dev("catalog:")}, False),
    ("workspace:*, no copy", {"web/package.json": dev("workspace:*")}, False),
    ("workspace:^4.1.0, no copy", {"web/package.json": dev("workspace:^4.1.0")}, True),
    ("no manifest names it, copy under", {"web/package.json": {}, MOD: copy("4.1.0")}, True),
    ("the root's manifest names it", {"web/package.json": {}, "package.json": dev("^4.1.0")}, True),
    ("the nearest manifest wins", {"web/package.json": dev("^4.3.0"), "package.json": dev("^4.1.0")}, False),
    ("an unreadable manifest, nothing installed", {"web/package.json": "{", "package.json": dev("^4.1.0")}, False),
    ("an unreadable manifest, copy under", {"web/package.json": "{", MOD: copy("4.1.0")}, True),
    ("a manifest nested too deep to read", {"web/package.json": "[" * 200000, "package.json": dev("^4.1.0")}, False),
    ("sections of odd types", {"web/package.json": {"dependencies": ["tailwindcss"], "devDependencies": {"tailwindcss": 4}}}, False),
    ("peer range wide, dev range at the minimum", {"web/package.json": dict(dev(">=3", "peerDependencies"), **dev("^4.3.0"))}, False),
    ("one constraint under, the other unknown", {"web/package.json": dict(dev(">=3", "peerDependencies"), **dev("catalog:"))}, False),
    ("a pre-release of the minimum", {"web/package.json": dev("4.3.0-beta.2")}, True),
    ("an insiders copy", {"web/package.json": dev("^4.0.0"), "web/" + MOD: copy("0.0.0-insiders.1a2b")}, False),
    ("npm: alias of itself", {"web/package.json": dev("npm:tailwindcss@^4.1.0")}, True),
    ("npm: alias of another package", {"web/package.json": dev("npm:@acme/tailwind@1.0.0"), "web/" + MOD: copy("1.0.0", "@acme/tailwind")}, False),
    ("a copy without a version", {"web/package.json": dev("^4.1.0"), "web/" + MOD: {"name": "tailwindcss"}}, False),
    ("a broken copy", {"web/package.json": dev("^4.1.0"), "web/" + MOD: "{", MOD: copy("4.1.0")}, False),
    ("an emptied copy, a good one above", {"web/package.json": dev("^4.1.0"), "web/node_modules/tailwindcss/x": "", MOD: copy("4.3.1")}, False),
    ("any version for the peer, copy under", {"web/package.json": dict(dev(">=0.0.0", "peerDependencies"), **dev("^4.1.0")), MOD: copy("4.1.0")}, True),
):
    got = left_out(files)
    check("npm: %s: %s" % (name, "left out" if want else "runs"), got is want, got)
got = left_out({"web/package.json": dev("catalog:")}, links=[("web/node_modules/tailwindcss", os.path.join(OUTSIDE, "tailwindcss"))])
check("npm: a copy outside the checkout is not read: runs", got is False, got)
got = left_out({"web/package.json": dev("^4.1.0")}, links=[("web/node_modules", tree({"tailwindcss/package.json": copy("4.3.1")}))])
check("npm: a newer copy outside the checkout is not read, the range decides: left out", got is True, got)
fifo = tree({"package.json": dev("^4.1.0"), "node_modules/tailwindcss/x": ""})
os.mkfifo(os.path.join(fifo, MOD))
got = pc.load_packs()["read_manifest"](os.path.join(fifo, MOD), fifo)
check("a manifest that is a FIFO is not read, and does not block", got is None, got)
got = left_out({"web/package.json": dev("catalog:"), MOD: copy("4.1.0")}, links=[("web/node_modules", OUTSIDE)])
check("npm: node_modules outside the checkout hides the copies above it: runs", got is False, got)
got = left_out({"package.json": dev("^4.1.0")}, links=[("web/package.json", os.path.join(OUTSIDE, "package.json"))])
check("npm: a manifest outside the checkout is not read: runs", got is False, got)
got = left_out({"web/package.json": dev("^4.0.0"), "web/node_modules/.pnpm/t/" + MOD: copy("4.3.1")},
               links=[("web/node_modules/tailwindcss", ".pnpm/t/node_modules/tailwindcss")])
check("npm: pnpm's link inside the checkout is read: runs", got is False, got)

SITE = ".venv/lib/python3.12/site-packages/"
for name, files, want in (
    ("copy under", {"pyproject.toml": '[project]\ndependencies = ["fastapi"]\n', SITE + "fastapi-0.79.1.dist-info/METADATA": ""}, True),
    ("copy at the minimum", {SITE + "fastapi-0.95.1.dist-info/METADATA": ""}, False),
    ("any version, copy under", {"pyproject.toml": '[project]\ndependencies = ["fastapi>=0,<1"]\n', SITE + "fastapi-0.79.1.dist-info/METADATA": ""}, True),
    ("a copy with an odd version", {SITE + "fastapi-dev.dist-info/METADATA": ""}, False),
    ("another package's copy", {SITE + "fastapi_cli-0.0.7.dist-info/METADATA": ""}, False),
    ("two copies, one newer", {SITE + "fastapi-0.79.1.dist-info/M": "", ".venv/lib/python3.9/site-packages/fastapi-0.99.0.dist-info/M": ""}, False),
    ("PEP 621, under", {"pyproject.toml": '[project]\ndependencies = ["FastAPI[all]>=0.79,<1 ; python_version > \'3.8\'"]\n'}, TOML),
    ("PEP 621, above", {"pyproject.toml": '[project]\ndependencies = ["fastapi[all]>=0.110"]\n'}, False),
    ("PEP 621, no version", {"pyproject.toml": '[project]\ndependencies = ["fastapi"]\n'}, False),
    ("PEP 621, a URL", {"pyproject.toml": '[project]\ndependencies = ["fastapi @ https://x.test/fastapi-0.79.1.whl"]\n'}, False),
    ("PEP 621, another package", {"pyproject.toml": '[project]\ndependencies = ["fastapi-users==0.1"]\n'}, False),
    ("an extra", {"pyproject.toml": '[project.optional-dependencies]\nweb = ["fastapi==0.79.1"]\n'}, TOML),
    ("a dependency group", {"pyproject.toml": '[dependency-groups]\nweb = [{include-group = "x"}, "fastapi (>=0.79)"]\n'}, TOML),
    ("uv's dev list", {"pyproject.toml": '[tool.uv]\ndev-dependencies = ["fastapi~=0.79.1"]\n'}, TOML),
    ("Poetry, under", {"pyproject.toml": '[tool.poetry.dependencies]\nfastapi = "^0.79.1"\n'}, TOML),
    ("Poetry, a table", {"pyproject.toml": '[tool.poetry.group.web.dependencies]\nfastapi = {version = "0.79.1", extras = ["all"]}\n'}, TOML),
    ("Poetry, git", {"pyproject.toml": '[tool.poetry.dependencies]\nfastapi = {git = "https://x.test/a.git"}\n'}, False),
    ("Poetry, by Python version", {"pyproject.toml": '[tool.poetry.dependencies]\nfastapi = [{version = "0.79.1", python = "<3.8"}, {version = "^0.110"}]\n'}, False),
    ("unreadable, nothing installed", {"pyproject.toml": "[["}, False),
    ("package.json is not read", {"package.json": {"dependencies": {"fastapi": "0.1.0"}}}, False),
):
    got = left_out(files, ".", ruff(min_version=FA))
    check("python: %s: %s" % (name, "left out" if want else "runs"), got is want, got)
got = left_out({}, ".", ruff(min_version=FA), links=[(".venv", OUTSIDE)])
check("python: a .venv outside the checkout is not read: runs", got is False, got)

# -- a push: a monorepo with one project under the minimum and one above --------------------------------------------------
BIN = tree({"node": "#!/bin/sh\necho \"$(pwd -P)\" >>\"$LOG\"\nexit 0\n", "npm": "#!/bin/sh\necho \"$(pwd -P)\" >>\"$LOG\"\necho '[]'\n"})
for tool in ("node", "npm"):
    os.chmod(os.path.join(BIN, tool), 0o755)
LOG = os.path.join(BIN, "log")
top = tree({"old/package.json": dev("^4.1.0"), "old/a.css": "a{}\n", "new/package.json": dev("^4.3.0"), "new/a.css": "a{}\n"})
git = ["git", "-C", top, "-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false"]
for args in (["init", "-q", "-b", "work"], ["add", "-A"], ["commit", "-q", "-m", "first"]):
    subprocess.run(git + args, check=True, capture_output=True)


def push(checks, script=CHECKS):
    """(stdout, the folders a tool ran in) of a push's checks."""
    open(LOG, "w").close()
    p = subprocess.run([sys.executable, "-I", script], input=json.dumps({"top": top, "session_top": top, "checks": checks, "budget": 60}),
                       capture_output=True, text=True, cwd=top,
                       env={"PATH": BIN + os.pathsep + os.environ["PATH"], "HOME": BIN, "LOG": LOG, "GIT_CONFIG_GLOBAL": "/dev/null"})
    with open(LOG) as f:
        return p.stdout, sorted({os.path.relpath(line.strip(), top) for line in f})


for label, one in (("coded", dict(coded, folders=["old", "new"])), ("eslint", eslint(["old", "new"], rule_filter=["r"]))):
    out, ran = push([dict(one, min_version=TW)])
    answer = json.loads(out)
    check("%s: only the project above the minimum has a result, and nothing says the other was left out" % label,
          [r["folder"] for r in answer["results"]] == ["new"] and ran == ["new"] and answer["notes"] == [], (out, ran))
    out, ran = push([dict(one, folders=["old"], min_version=TW)])
    answer = json.loads(out)
    check("%s: no project above the minimum: no result, no note, nothing run" % label, answer["results"] == [] and answer["notes"] == [] and ran == [], (out, ran))
    without, met = push([one]), push([dict(one, min_version=dict(TW, version="4.1.0"))])
    check("%s: without the key, both folders, and the same bytes as with a minimum both reach" % label,
          without == met and without[1] == ["new", "old"], (without, met))
out, ran = push([dict(coded, folders=["old", "new"], min_version=TW), dict(coded, folders=["old"], check_id="other")])
check("another check still runs in the folder left out", [(r["check_id"], r["folder"]) for r in json.loads(out)["results"]] == [("c", "new"), ("other", "old")], out)

print()
if failed:
    print("FAILED: " + ", ".join(failed))
    sys.exit(1)
print("all ok")
