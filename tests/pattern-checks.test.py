#!/usr/bin/env python3
"""The rule packs' pattern checks (kind pattern, engines 1 and 2): rules served as data, run by pack-checks.py with
pack-checks/pattern-engine.mjs (JavaScript and TypeScript on the vendored Babel parser, Python on the vendored Lezer
parser through pack-checks/python.mjs), with a real `node` and git:

    python3 tests/pattern-checks.test.py

Each building block finds its fixture and passes its clean twin; every abuse of the rule (unknown field, regular
expression, module or path, engine 3, nesting, depth) runs nothing; what is read stays inside the folder and its
limits; a finding carries the check's id, its file and its line, never what matched.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN = os.path.join(ROOT, "plugins", "ergana")
SCRIPTS = os.path.join(PLUGIN, "scripts")
CHECKS = os.path.join(SCRIPTS, "pack-checks.py")
ENGINE = os.path.join(SCRIPTS, "pack-checks", "pattern-engine.mjs")
TMP = os.path.realpath(tempfile.mkdtemp())
HOME = os.path.join(TMP, "home")
os.mkdir(HOME)
ENV = {"PATH": os.environ["PATH"], "HOME": HOME, "GIT_CONFIG_GLOBAL": "/dev/null"}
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
    with open(path, "w") as f:
        f.write(text)


def repo(base, changed):
    """A checkout holding `base` on main (pushed), then `changed` committed on a branch: the push's files."""
    top = os.path.realpath(tempfile.mkdtemp(dir=TMP))
    bare = top + ".git"
    sh("git", "init", "-q", "--bare", "-b", "main", bare)
    sh("git", "init", "-q", "-b", "main", top)
    for rel, text in base.items():
        write(os.path.join(top, rel), text)
    git(top, "add", "-A")
    git(top, "commit", "-q", "-m", "base", "--allow-empty")
    git(top, "remote", "add", "origin", bare)
    git(top, "push", "-q", "-u", "origin", "main")
    git(top, "checkout", "-q", "-b", "feat")
    for rel, text in changed.items():
        write(os.path.join(top, rel), text)
    git(top, "add", "-A")
    git(top, "commit", "-q", "-m", "change")
    return top


def pattern(rule, check_id="p-check", folders=("web",), **extra):
    c = {"pack": "pk", "check_id": check_id, "kind": "pattern", "engine": 1, "rule": rule, "result": "exit_code",
         "folders": list(folders)}
    c.update(extra)
    return c


def run_checks(top, checks, budget=60):
    payload = {"top": top, "session_top": top, "checks": checks, "budget": budget}
    p = subprocess.run([sys.executable, "-I", CHECKS], input=json.dumps(payload), capture_output=True, text=True,
                       env=ENV, cwd=top, timeout=budget + 60)
    try:
        return json.loads(p.stdout)
    except ValueError:
        return {"error": p.stdout + p.stderr}


def results(top, checks):
    out = run_checks(top, checks)
    return out, {r["check_id"]: r for r in out.get("results", [])}


def engine(folder, rule, files, env=None):
    e = dict(ENV)
    e.update(env or {})
    return subprocess.run(["node", ENGINE, "--"] + files, cwd=folder, input=json.dumps({"check_id": "x", "rule": rule}),
                          capture_output=True, text=True, env=e, timeout=120)


def js(report, where=None, extensions=(".tsx", ".ts", ".jsx", ".js"), name=None):
    rule = {"engine": 1, "language": "js", "files": {"extensions": list(extensions)}, "report": report}
    if name:
        rule["files"]["name"] = name
    if where is not None:
        rule["where"] = where
    return rule


def py(report, where=None):
    rule = {"engine": 1, "language": "python", "files": {"extensions": [".py"]}, "report": report}
    if where is not None:
        rule["where"] = where
    return rule


def lines(result):
    return sorted((f["file"], f["line"]) for f in result.get("findings", []))


WEB = {"web/package.json": "{}"}

# -- 1 each block of the JavaScript side finds its fixture and passes its clean twin ---------------------------------
IMAGE = js({"node": {"jsx": {"tag_import": {"from": {"equals": "next/image"}, "name": {"equals": "default"}},
                             "spread": False, "attrs": [{"name": {"equals": "fill"}, "value_not": "false"},
                                                        {"name": {"equals": "sizes"}, "present": False}]}}},
           extensions=(".tsx", ".jsx"))
HOOK = js({"node": {"call": {"callee": {"any": [{"word_prefix": "use"}, {"in": ["createContext"]}]}}}})
cases = {
    "web/img.tsx": 'import Img from "next/image"\nexport const A = () => <div>\n  <Img fill src="/a.png" />\n</div>\n',
    "web/img-ok.tsx": 'import Img from "next/image"\nexport const A = () => <><Img fill sizes="50vw" src="/a" />'
                      '<Img fill={false} src="/b" /><Img {...p} fill /></>\n',
    "web/other-img.tsx": 'import Img from "./Img"\nexport const A = () => <Img fill src="/a" />\n',
    "web/hook.tsx": "export function A() {\n  const [a] = React.useState(1)\n  return a\n}\n",
    "web/user.ts": "export const u = user(1) + useless(2)\n",
}
top = repo(WEB, cases)
out, by = results(top, [pattern(IMAGE, "image"), pattern(HOOK, "hook")])
check("jsx: the default import of next/image with fill and no sizes, aliased: one finding", lines(by.get("image", {}))
      == [("web/img.tsx", 3)], out)
check("jsx: the finding carries the check's id, file and line, and nothing else", by.get("image", {}).get("findings")
      == [{"rule_id": "image", "message": "", "file": "web/img.tsx", "line": 3}], out)
check("jsx: a failing pattern check is failed with exit 1", by.get("image", {}).get("outcome") == "failed"
      and by["image"].get("exit_code") == 1, out)
check("call: useState through a member is found, user() and useless() are not", lines(by.get("hook", {}))
      == [("web/hook.tsx", 2)], out)

# attributes, children, free identifiers, imports, re-exports, heritage
CLIENTISH = js({"node": {"any": [
    {"attr": {"name": {"word_prefix": "on"}}}, {"attr": {"name": {"equals": "jsx"}, "tag": {"equals": "style"}}},
    {"attr": {"value": "local_function_or_import"}}, {"child": {"value": "function"}},
    {"identifier": {"name": {"in": ["window"]}, "free": True}},
    {"import": {"from": {"equals": "next/dynamic"}, "bindings": True}}, {"export_from": {}}, {"heritage": {}}]}})
cases = {
    "web/a1.tsx": "export const A = () => <button onClick={go}>x</button>\n",
    "web/a2.tsx": "export const A = () => <style jsx>{css}</style>\n",
    "web/a3.tsx": "function go() {}\nexport const A = () => <i x={go} />\n",
    "web/a4.tsx": "export const A = () => <L>{(v) => v}</L>\n",
    "web/a5.tsx": "export const w = window.innerWidth\n",
    "web/a6.tsx": 'import dynamic from "next/dynamic"\n',
    "web/a7.ts": 'export { a } from "./a1"\n',
    "web/a8.tsx": "class B extends C {}\n",
    "web/clean.tsx": 'import "next/dynamic"\nconst window = 1\nexport const A = ({ onX }) => <><i one="1" x={y} />'
                     '{window}{o.window}</>\nconst o = { window: 1 }\n',
}
top = repo(WEB, cases)
out, by = results(top, [pattern(CLIENTISH, "client")])
check("attr, child, free identifier, import, export from, heritage: each fixture found once, the clean file passes",
      [f for f, _ in lines(by.get("client", {}))] == ["web/a%d.%s" % (i, "ts" if i == 7 else "tsx") for i in range(1, 9)],
      out)

DIRECTIVE = js({"node": {"directive": {"equals": "use client"}}, "once": True},
               where=[{"has": {"any": [{"jsx": {}}, {"fragment": {}}]}},
                      {"lacks": {"call": {"callee": {"word_prefix": "use"}}}}],
               name={"not": {"contains": "provider", "ignore_case": True}})
cases = {
    "web/c1.tsx": '"use client"\n"use client"\nexport const A = () => <></>\n',
    "web/c2.tsx": '"use client"\nexport const A = () => { useMemo(f); return <b /> }\n',
    "web/c3.tsx": "export const A = () => <b />\n",
    "web/ThemeProvider.tsx": '"use client"\nexport const A = () => <b />\n',
    "web/c4.tsx": 'function f() { "use client" }\nexport const A = () => <b />\n',
}
top = repo(WEB, cases)
out, by = results(top, [pattern(DIRECTIVE, "directive")])
check("directive, where (has, lacks), file name not: only c1, once, at its first directive",
      lines(by.get("directive", {})) == [("web/c1.tsx", 1)], out)

# modules followed through a tsconfig paths alias (with comments and trailing commas), to depth 2
MODULES = js({"node": {"directive": {"equals": "use client"}}}, where=[
    {"modules": {"follow": "rendered", "depth": 2, "trusted": {"equals": "react"},
                 "stop": {"has": {"directive": {"equals": "use client"}}},
                 "lacks": {"call": {"callee": {"word_prefix": "use"}}}}}])
base = dict(WEB, **{
    "web/tsconfig.json": '{\n  // paths\n  "compilerOptions": { "paths": { "@/*": ["./src/*"], }, },\n}\n',
    "web/src/Plain.tsx": 'import Deep from "./Deep"\nexport default () => <Deep />\n',
    "web/src/Deep.tsx": "export default () => <i />\n",
    "web/src/Hooked.tsx": "export default () => useX()\n",
    "web/src/Client.tsx": '"use client"\nexport default () => useX()\n',
    "web/src/L1.tsx": 'import L2 from "./L2"\nexport default () => <L2 />\n',
    "web/src/L2.tsx": 'import L3 from "./L3"\nexport default () => <L3 />\n',
    "web/src/L3.tsx": "export default () => <i />\n",
})
cases = {
    "web/m1.tsx": '"use client"\nimport Plain from "@/Plain"\nimport { useState } from "react"\nexport default () => <Plain />\n',
    "web/m2.tsx": '"use client"\nimport Hooked from "@/Hooked"\nexport default () => <Hooked />\n',
    "web/m3.tsx": '"use client"\nimport Client from "@/Client"\nexport default () => <Client />\n',
    "web/m4.tsx": '"use client"\nimport Pkg from "some-package"\nexport default () => <Pkg />\n',
    "web/m5.tsx": '"use client"\nimport L1 from "./src/L1"\nexport default () => <L1 />\n',
    "web/m6.tsx": '"use client"\nimport Gone from "@/Gone"\nexport default () => <Gone />\n',
}
top = repo(base, cases)
out, by = results(top, [pattern(MODULES, "modules")])
check("modules: clean through the alias (m1) and past a module with its own directive (m3); a hook (m2), a package "
      "(m4), past the depth (m5) and unresolved (m6) are not clean", lines(by.get("modules", {}))
      == [("web/m1.tsx", 1), ("web/m3.tsx", 1)], out)

# importers: a route file imports the pushed file through a file without the directive
IMPORTERS = js({"node": {"directive": {"equals": "use client"}}}, where=[
    {"importers": {"depth": 1, "through": {"not": {"has": {"directive": {"equals": "use client"}}}},
                   "reaches": {"all": [{"name": {"equals": "page.tsx"}}, {"segment": {"equals": "app"}}]}}}])
base = dict(WEB, **{
    "web/app/page.tsx": 'import Mid from "../ui/Mid"\nexport default () => <Mid />\n',
    "web/ui/Mid.tsx": 'import A from "./A"\nexport default () => <A />\n',
    "web/ui/Wrap.tsx": '"use client"\nimport C from "./C"\nexport default () => <C />\n',
    "web/app/x/page.tsx": 'import Wrap from "../../ui/Wrap"\nexport default () => <Wrap />\n',
})
cases = {"web/ui/A.tsx": '"use client"\nexport default () => <i />\n',
         "web/ui/C.tsx": '"use client"\nexport default () => <i />\n'}
top = repo(base, cases)
out, by = results(top, [pattern(IMPORTERS, "importers")])
check("importers: reached from app/page.tsx through ui/Mid.tsx (A); not through a client file (C)",
      lines(by.get("importers", {})) == [("web/ui/A.tsx", 1)], out)

# pairs: an element written the same in a sibling page, unless a layout above renders that tag
PAIRS = js({"node": {"jsx": {"tag_last": {"word": "Nav"}}},
            "pairs": {"dirs": ["parent_children", "parent", "children"], "name": {"equals": "page.tsx"},
                      "segment": {"equals": "app"}, "unless_ancestor": {"name": {"equals": "layout.tsx"}}}},
           name={"equals": "page.tsx"})
nav = 'import SideNav from "../../../ui/SideNav"\n'
base = dict(WEB, **{
    "web/app/s/a/page.tsx": nav + "export default () => <div><SideNav  current={1} /></div>\n",
    "web/app/s/c/page.tsx": nav + "export default () => <SideNav current={2} />\n",
    "web/app/t/layout.tsx": 'import SideNav from "../../ui/SideNav"\nexport default ({ children }) => <SideNav />\n',
    "web/app/t/a/page.tsx": nav + "export default () => <SideNav />\n",
})
cases = {"web/app/s/b/page.tsx": nav + "export default () => <main>\n  <SideNav current={1} />\n</main>\n",
         "web/app/t/b/page.tsx": nav + "export default () => <SideNav />\n"}
top = repo(base, cases)
out, by = results(top, [pattern(PAIRS, "pairs")])
check("pairs: the same element in a sibling page is found (white space aside); one whose props differ is not; one a "
      "layout above renders is not; the unchanged sibling is never reported",
      lines(by.get("pairs", {})) == [("web/app/s/b/page.tsx", 3)], out)

# -- 2 the Python side ------------------------------------------------------------------------------------------------
COOKIE = py({"node": {"call": {"callee": {"equals": "set_cookie"}, "keywords": [
    {"name": {"equals": "secure"}, "value": "true", "present": False}]}}},
    where=[{"lacks": {"import": {"from": {"equals": "flask_talisman"}}}}])
PYBASE = {"api/pyproject.toml": "[project]\nname = 'api'\n"}
top = repo(PYBASE, {"api/views.py": "def v(r):\n    r.set_cookie('a', 'b')\n    r.set_cookie('a', 'b', secure=True)\n",
                    "api/safe.py": "import flask_talisman\nr.set_cookie('a', 'b')\n",
                    "api/broken.py": "def (:\n"})
out, by = results(top, [pattern(COOKIE, "cookie", folders=("api",))])
check("python: set_cookie without secure=True is found; a file importing flask_talisman passes; one finding only",
      lines(by.get("cookie", {})) == [("api/views.py", 2)] and by["cookie"]["outcome"] == "failed", out)
top = repo(PYBASE, {"api/broken.py": "def (:\n"})
out, by = results(top, [pattern(COOKIE, "cookie", folders=("api",))])
check("python: a pushed file the parser cannot read and no finding is an error, never a pass",
      by.get("cookie", {}).get("outcome") == "error", out)

# each Python block of engine 2, on the engine directly: (rule's node, file text, the lines it finds)
PYTEXT = """from fastapi import FastAPI, Depends as D
import os.path as p, json
from ..models import Item
@app.get("/items", response_model=Item, status_code=204)
async def read(q: int = Query(), *args, flag=None, **kw):
    os.environ["A"]
    router.routes.append(1)
    set_cookie("a", secure=(True))
    set_cookie("a", secure=f"x", httponly=b"y", samesite="a" "b")
    set_cookie("a", **{"secure": True})
    (helper)()
    yield
@router.websocket
def ws(): pass
try:
    pass
except E as err:
    pass
"""
PYBLOCKS = [
    ("call with a keyword", {"call": {"callee": {"equals": "get"}, "keywords": [{"name": {"equals": "response_model"}}]}}, [4]),
    ("call without a keyword", {"call": {"callee": {"equals": "get"}, "keywords": [
        {"name": {"equals": "response_model"}, "present": False}]}}, []),
    ("decorator", {"decorator": {"name": {"in": ["get", "websocket"]}}}, [4, 13]),
    ("attr", {"attr": {"name": {"in": ["environ", "routes", "append", "get"]}}}, [4, 6, 7, 7]),
    ("identifier: names read or written only", {"identifier": {"name": {"in": [
        "app", "read", "q", "args", "flag", "kw", "response_model", "secure", "err", "E", "Query", "D", "p", "Item", "ws"]}}},
     [4, 4, 5, 17]),
    ("keyword value true, parenthesized", {"call": {"callee": {"equals": "set_cookie"}, "keywords": [
        {"name": {"equals": "secure"}, "value": "true"}]}}, [8]),
    ("an f-string is no string, a bytes value no string, a joined str is one; **{} is no keyword", {"call": {
        "callee": {"equals": "set_cookie"}, "keywords": [{"name": {"in": ["secure", "httponly"]}, "value": "string"}]}}, []),
    ("a joined str is a string", {"call": {"callee": {"equals": "set_cookie"}, "keywords": [
        {"name": {"equals": "samesite"}, "value": "string"}]}}, [9]),
    ("a parenthesized callee", {"call": {"callee": {"equals": "helper"}}}, [11]),
    ("import: dotted, aliased, relative", {"import": {"from": {"in": ["os.path", "json", "..models", "fastapi"]}}}, [1, 2, 3]),
    ("import: an alias or an imported name is no source", {"import": {"from": {"in": ["p", "D", "Depends", "Item"]}}}, []),
    ("any", {"any": [{"decorator": {"name": {"equals": "websocket"}}}, {"import": {"from": {"equals": "json"}}}]}, [2, 13]),
]
folder = os.path.join(TMP, "pyblocks")
write(os.path.join(folder, "a.py"), PYTEXT)
for why, node, want in PYBLOCKS:
    p = engine(folder, dict(py({"node": node}), engine=2), ["a.py"])
    got = [m["line"] for r in json.loads(p.stdout or "[]") for m in r["messages"]]
    check("python block, %s: lines %s" % (why, want), p.returncode == (1 if want else 0) and got == want,
          (p.returncode, got, p.stderr))
p = engine(folder, dict(py({"node": {"decorator": {"name": {"equals": "get"}}}}), engine=2), ["a.py"], env={"LOG": "parse"})
check("python: LOG=parse in the environment never reaches the engine's JSON", p.returncode == 1
      and json.loads(p.stdout)[0]["messages"][0]["line"] == 4, (p.returncode, p.stdout[:300]))

# no literal's text is ever a name: a string in a subscript callee, an attribute's subscript, a **{} key
write(os.path.join(folder, "lit.py"), 'd["sk_live_1"](1)\nx["sk_live_2"].y\nf(**{"sk_live_3": 1})\nsk_live_4 = 1\n')
SK = {"contains": "sk_live"}
for why, node in (("callee", {"call": {"callee": SK}}), ("attr", {"attr": {"name": SK}}),
                  ("keyword", {"call": {"callee": {"equals": "f"}, "keywords": [{"name": SK}]}}),
                  ("identifier", {"identifier": {"name": {"prefix": "sk_live_"}}})):
    p = engine(folder, dict(py({"node": node}), engine=2), ["lit.py"])
    got = [m["line"] for r in json.loads(p.stdout or "[]") for m in r["messages"]]
    check("python: a %s rule never reads a string literal's text" % why, got == ([4] if why == "identifier" else []),
          (p.returncode, got, p.stderr))

# the parser's marks: a bare yield is read; another mark makes the file unreadable when nothing is found
write(os.path.join(folder, "life.py"), "async def lifespan(app):\n    yield\n    x = (yield)\n")
write(os.path.join(folder, "marked.py"), "x = y[*a]\n\n\n\nset_cookie('a')\n")
SC = py({"node": {"call": {"callee": {"equals": "set_cookie"}}}})
p = engine(folder, SC, ["life.py"])
check("python: a bare yield is valid Python, the file passes", p.returncode == 0, (p.returncode, p.stderr))
write(os.path.join(folder, "clean.py"), "set_cookie('a')\n")
p = engine(folder, SC, ["marked.py"])
check("python: a file the parser marks is never read, alone it is an error, never a pass", p.returncode == 2
      and p.stdout == "", (p.returncode, p.stdout, p.stderr))
p = engine(folder, SC, ["marked.py", "clean.py"])
check("python: beside a finding elsewhere, a marked file gives none", p.returncode == 1 and [
    r["filePath"].endswith("clean.py") for r in json.loads(p.stdout)] == [True], (p.returncode, p.stdout))

# where the parser and Python split a literal differently, the file is unreadable, so its text never becomes a name:
# an f-string's `\{{`, a raw string continued by backslash-newline, an unclosed string, Python 2's print
SECRET = {"identifier": {"name": {"prefix": "sk_"}}}
for why, text in (("an f-string's \\{{", 'T = f"\\{{sk_live_51}}"\n'), ("a raw string's backslash-newline",
                  'K = r"p\\\nsk_live_52"\n'), ("an unclosed string", 'x = "abc\nsk_live_53 = 1\n'),
                  ("Python 2's print", 'print "x"\nsk_live_54 = 1\n')):
    write(os.path.join(folder, "split.py"), text)
    p = engine(folder, dict(py({"node": SECRET}), engine=2), ["split.py"])
    check("python: %s makes the file unreadable (exit 2, no finding)" % why, p.returncode == 2 and p.stdout == "",
          (p.returncode, p.stdout, p.stderr))
# a source encoding the engine does not read (PEP 263): its bytes could turn a literal into code
for codec, text in (("shift_jis", '# -*- coding: shift_jis -*-\nx = ["\u8868", "+sk_live_55+"]  # "]\n'),
                    ("utf-7", "# coding: utf-7\ny = f(+ACI,sk_live_56,+ACI)\n")):
    with open(os.path.join(folder, "enc.py"), "wb") as f:
        f.write(text.encode(codec if codec != "utf-7" else "ascii"))
    p = engine(folder, dict(py({"node": SECRET}), engine=2), ["enc.py"])
    check("python: a file declaring %s is unreadable (exit 2, no finding)" % codec, p.returncode == 2 and p.stdout == "",
          (p.returncode, p.stdout, p.stderr))
write(os.path.join(folder, "enc.py"), "# -*- coding: utf-8 -*-\nsk_live_57 = 1\n")
p = engine(folder, dict(py({"node": SECRET}), engine=2), ["enc.py"])
check("python: a file declaring utf-8 is read", p.returncode == 1, (p.returncode, p.stderr))
# names as Python reads them: NFKC (a fullwidth eval is eval)
write(os.path.join(folder, "nfkc.py"), "\uff45\uff56\uff41\uff4c('1')\nimport \uff53\uff55\uff42\n")
p = engine(folder, py({"node": {"any": [{"call": {"callee": {"equals": "eval"}}}, {"import": {"from": {"equals": "sub"}}}]}}),
           ["nfkc.py"])
check("python: names are NFKC-normalized as Python reads them", p.returncode == 1 and [
    m["line"] for m in json.loads(p.stdout)[0]["messages"]] == [1, 2], (p.returncode, p.stdout, p.stderr))
write(os.path.join(folder, "ok.py"), 'a = f"\\n{sk_x}"\nb = r"\\\\"\nc = "q\\"q"\nd = """\nsk_y"""\n')
p = engine(folder, dict(py({"node": SECRET}), engine=2), ["ok.py"])
check("python: escapes and closed strings stay readable; a replacement field's name is a name", p.returncode == 1
      and [m["line"] for m in json.loads(p.stdout)[0]["messages"]] == [1], (p.returncode, p.stdout, p.stderr))

# review cases: walrus is no keyword, match value patterns hold names, a decorator's comment, a comment before a value,
# lone \r line ends
write(os.path.join(folder, "more.py"), "get(url, timeout := 5)\nmatch c:\n    case Settings.DEBUG: pass\n"
      "    case [x, *rest] as whole: pass\n@pytest.fixture  # noqa\ndef f(): pass\nset_cookie(secure=  # c\n  None)\n")
for why, node, want in (
        ("walrus is no keyword", {"call": {"callee": {"equals": "get"}, "keywords": [
            {"name": {"equals": "timeout"}, "present": False}]}}, [1]),
        ("walrus target is a name", {"identifier": {"name": {"equals": "timeout"}}}, [1]),
        ("a value pattern's name and attribute; captures are no names", {"any": [
            {"identifier": {"name": {"in": ["Settings", "x", "rest", "whole"]}}}, {"attr": {"name": {"equals": "DEBUG"}}}]},
         [3, 3]),
        ("a decorator with a trailing comment keeps its name", {"decorator": {"name": {"equals": "fixture"}}}, [5]),
        ("a comment before a keyword's value", {"call": {"callee": {"equals": "set_cookie"}, "keywords": [
            {"name": {"equals": "secure"}, "value": "none"}]}}, [7])):
    p = engine(folder, dict(py({"node": node}), engine=2), ["more.py"])
    got = [m["line"] for r in json.loads(p.stdout or "[]") for m in r["messages"]]
    check("python: %s" % why, got == want, (p.returncode, got, p.stderr))
with open(os.path.join(folder, "cr.py"), "w", newline="") as f:
    f.write("import os\rdef f():\r    os.getenv('A')\r")
p = engine(folder, py({"node": {"call": {"callee": {"equals": "getenv"}}}}), ["cr.py"])
check("python: lone \\r line ends count as lines", p.returncode == 1 and json.loads(p.stdout)[0]["messages"][0]["line"] == 3,
      (p.returncode, p.stdout, p.stderr))

# limits: a malformed file whose error recovery grows past the parse heap, a tree past the node budget
write(os.path.join(folder, "bad.py"), "def f(: ((( [ { x = = \n" * 20000)
p = engine(folder, SC, ["bad.py"])
check("python limits: a malformed file of 460 KB ends in exit 2 (capped), never a crash or a pass", p.returncode == 2
      and "capped" in p.stderr, (p.returncode, p.stderr[-300:]))
write(os.path.join(folder, "many.py"), "set_cookie()\n" * 2000)
p = engine(folder, SC, ["many.py"], env={"ERGANA_PATTERN_LIMITS": "100"})
check("python limits: past the node budget the run is an error (exit 2, capped)", p.returncode == 2 and "capped" in p.stderr,
      (p.returncode, p.stderr))

# fuzz: random name rules over random Python files holding secret literals (half of them also in the forms where the
# parser and Python split a literal differently); a finding is the check's id, a line, a file, and a rule on the literals'
# text (no name holds "EAK") finds nothing: no finding-or-not oracle on a literal
import random
rng = random.Random(459)
NAMES = ["app", "get", "post", "route", "Depends", "environ", "secure", "token", "x", "y", "f"]
for i in range(12):
    lines_ = []
    forms = 11 if i % 2 else 8
    for n in range(40):
        a, b, c = rng.choice(NAMES), rng.choice(NAMES), rng.choice(NAMES)
        lines_.append(rng.choice([
            '%s.%s("LEAK%d", %s="LEAK%d")' % (a, b, n, c, n), '@%s.%s(%s=b"LEAK%d")\ndef %s(): pass' % (a, b, c, n, a),
            'import %s as %s' % (a, b), 'from .%s import %s' % (a, b), '%s["LEAK%d"](%s)' % (a, n, b),
            '%s = f"LEAK%d{%s}"' % (a, n, b), '# LEAK%d %s' % (n, a), 'def %s(%s="LEAK%d"): yield' % (a, b, n),
            '%s = f"\\{{LEAK%d}}"' % (a, n), '%s = r"x\\\nLEAK%d"' % (a, n), '%s = "LEAK%d' % (a, n)][:forms]))
    write(os.path.join(folder, "fz%d.py" % i), "\n".join(lines_) + "\n")
leaks, shapes, oracles = [], [], []
for i in range(60):
    leaf = rng.choice([{"equals": rng.choice(NAMES)}, {"prefix": "LEA"}, {"contains": "EAK"}, {"word": "LEAK1"},
                       {"suffix": rng.choice(["1", "K", "p"])}])
    node = rng.choice([{"call": {"callee": leaf, "keywords": [{"name": leaf, "value": rng.choice(["string", "none"])}]}},
                       {"decorator": {"name": leaf}}, {"attr": {"name": leaf}}, {"identifier": {"name": leaf}},
                       {"import": {"from": leaf}}])
    p = engine(folder, dict(py({"node": node}), engine=2), ["fz%d.py" % k for k in range(12)])
    leaks.append("LEAK" in p.stdout or "LEAK" in p.stderr)
    out_ = json.loads(p.stdout or "[]")
    shapes.append(p.returncode in (0, 1, 2) and all(set(r) == {"filePath", "messages"} and all(
        set(m) == {"ruleId", "severity", "line"} for m in r["messages"]) for r in out_))
    if leaf in ({"prefix": "LEA"}, {"contains": "EAK"}, {"word": "LEAK1"}):
        oracles.append(out_ == [])
check("fuzz: 60 random Python rules over 12 random files never put a literal in their output", not any(leaks), leaks)
check("fuzz: every Python finding is the check's id, the file and a line", all(shapes), shapes)
check("fuzz: a rule on a literal's text never finds anything (%d such rules)" % len(oracles), oracles and all(oracles), oracles)

# a run with more findings than a pipe holds reaches pack-checks.py whole (the engine never cuts its own stdout)
top = repo(PYBASE, {"api/many.py": "r.set_cookie('a')\n" * 3000})
out, by = results(top, [pattern(SC, "many", folders=("api",))])
check("python: 3000 findings (past a 64 KB pipe) are all counted, the check failed", by.get("many", {}).get("outcome")
      == "failed" and by["many"].get("finding_count") == 3000, {k: v for k, v in by.get("many", {}).items() if k != "findings"})

# without node the Python check is tool_missing: Python rules run in the one engine, never a pass
nodeless = os.path.join(TMP, "nodeless")
os.mkdir(nodeless)
os.symlink(shutil.which("git", path=ENV["PATH"]), os.path.join(nodeless, "git"))
top = repo(PYBASE, {"api/views.py": "r.set_cookie('a')\n"})
payload = {"top": top, "session_top": top, "checks": [pattern(SC, "py", folders=("api",))], "budget": 60}
p = subprocess.run([sys.executable, "-I", CHECKS], input=json.dumps(payload), capture_output=True, text=True,
                   env=dict(ENV, PATH=nodeless), cwd=top, timeout=120)
check("python: without node a Python pattern check is tool_missing, never a pass",
      [r.get("outcome") for r in json.loads(p.stdout or "{}").get("results", [])] == ["tool_missing"], (p.stdout, p.stderr))

# a file at the folder's root has no folder segment, on both sides: `segment` never matches it
ROOTSEG = [{"segment": {"contains": "."}}]
top = repo(dict(WEB, **PYBASE), {"web/r.ts": "useX()\n", "api/r.py": "useX()\n"})
out, by = results(top, [pattern(js({"node": {"call": {"callee": {"equals": "useX"}}}}, where=ROOTSEG), "segjs"),
                        pattern(py({"node": {"call": {"callee": {"equals": "useX"}}}}, where=ROOTSEG), "segpy",
                                folders=("api",))])
check("segment: a file at the folder's root matches no segment, on the JavaScript and the Python side alike",
      by.get("segjs", {}).get("outcome") == "passed" and by.get("segpy", {}).get("outcome") == "passed", out)

# -- 3 abuse: a rule outside the grammar runs nothing, the push's other checks still run -----------------------------
good = pattern(HOOK, "hook")
bad_rules = {
    "an unknown field": dict(HOOK, extra=1),
    "a regular expression": js({"node": {"call": {"callee": {"regex": "^use"}}}}),
    "a module name": dict(HOOK, require="fs"),
    "a path": js({"node": {"call": {"callee": {"equals": "x"}}}}, where=[{"name": {"equals": "a"}, "path": "../x"}]),
    "engine 3": dict(HOOK, engine=3),
    "a bool as engine": dict(HOOK, engine=True),
    "a string literal's value": js({"node": {"string": {"prefix": "sk_live_"}}}),
    "a comment": js({"node": {"comment": {"contains": "password"}}}),
    "a message template": dict(HOOK, message="{{name}}"),
    "a depth over 4": js({"node": {"directive": {"equals": "x"}}}, where=[
        {"modules": {"follow": "rendered", "depth": 5, "lacks": {"heritage": {}}}}]),
    "nesting past the limit": js({"node": {"call": {"callee": json.loads('{"not": ' * 20 + '{"equals": "a"}' + "}" * 20)}}}),
    "an extension of another language": js({"node": {"heritage": {}}}, extensions=(".env",)),
    "a pairs block on python": py({"node": {"call": {"callee": {"equals": "x"}}}, "pairs": {}}),
    "a python rule with a JS block": py({"node": {"heritage": {}}}),
    "a python decorator with a JS option": py({"node": {"decorator": {"name": {"equals": "get"}, "free": True}}}),
    "a python attr with a value": py({"node": {"attr": {"name": {"equals": "environ"}, "value": "string"}}}),
    "a literal to compare as a value": js({"node": {"attr": {"name": {"equals": "src"}, "value": {"equals": "x"}}}}),
    "a list as a child's value": js({"node": {"child": {"value": ["string"]}}}),
    "a table as a python keyword's value": py({"node": {"call": {"callee": {"equals": "f"}, "keywords": [
        {"name": {"equals": "secure"}, "value": {"equals": "x"}}]}}}),
    "a list as the language": dict(HOOK, language=["js"]),
    "a pairs block on a node that is not JSX": js({"node": {"call": {"callee": {"equals": "x"}}}, "pairs": {
        "dirs": ["parent_children"], "name": {"prefix": "page"}, "segment": {"equals": "app"},
        "unless_ancestor": {"name": {"prefix": "layout"}}}}),
}
top = repo(WEB, {"web/hook.tsx": "export const a = () => useX()\n", "web/s.ts": 'const k = "sk_live_abc"\n// password\n'})
for why, rule in bad_rules.items():
    out, by = results(top, [pattern(rule, "bad"), good])
    check("abuse: %s is not run (not_run), the other check still runs" % why, "bad" not in by
          and "not_run" in out.get("notes", []) and by.get("hook", {}).get("outcome") == "failed", out)
for why, extra in (("a check of engine 3", {"engine": 3}), ("a check carrying argv", {"argv": ["--x"]}),
                   ("a check naming a script", {"name": "nextjs-image-fill-sizes"})):
    out, by = results(top, [pattern(HOOK, "bad", **extra), good])
    check("abuse: %s is not run" % why, "bad" not in by and "not_run" in out.get("notes", []), out)
out = run_checks(top, [pattern(HOOK, "h%d" % i) for i in range(101)], budget=300)
check("abuse: past 100 pattern checks a push runs no more and says not_run", len(out.get("results", [])) == 100
      and "not_run" in out.get("notes", []), {k: v for k, v in out.items() if k != "results"})
check("abuse: no output ever carries the matched text", "sk_live" not in json.dumps(out) and "useX" not in json.dumps(out))

# -- the Python parser: dist/index.cjs of each @lezer module's published tarball, unchanged (vendor/README.md); each
# loads from vendor/, never from a node_modules folder above the plugin
import hashlib  # noqa: E402

LEZER = {"python": "fa3d2fbf5133e50dc735faa14746084b08ba73df38d7d4c68da39617095c4ef1",
         "lr": "ae624f4cc7c1deb62b5fbe7848eac742a899b25f6dcc6e69f614811917794369",
         "common": "73df8c26112cd05a8b84366dc04276fe770f66b3292c27d4a3e0a021cafc4490",
         "highlight": "85fc7960707870c896961f786778a4ac27098d75f2dd6c4ffd8f6bc25ca0cd2e"}
LEZER_DIR = os.path.join(SCRIPTS, "pack-checks", "vendor", "node_modules", "@lezer")
for name, digest in LEZER.items():
    with open(os.path.join(LEZER_DIR, name, "dist", "index.cjs"), "rb") as f:
        check("vendored parser: @lezer/%s's dist/index.cjs is the pinned one" % name,
              hashlib.sha256(f.read()).hexdigest() == digest)
resolve = ("const r = require('module').createRequire(process.argv[1] + '/python/dist/index.cjs');"
           "for (const n of ['lr', 'common', 'highlight']) console.log(r.resolve('@lezer/' + n));")
p = subprocess.run(["node", "-e", resolve, LEZER_DIR], capture_output=True, text=True, env=ENV, cwd=TMP)
check("vendored parser: @lezer/python's own requires resolve inside vendor/", p.returncode == 0 and p.stdout.split() == [
    os.path.join(LEZER_DIR, n, "dist", "index.cjs") for n in ("lr", "common", "highlight")], (p.stdout, p.stderr))

# -- 4 what the engine reads: inside the folder, code files, within its limits ---------------------------------------
outside = os.path.join(TMP, "outside")
write(os.path.join(outside, "Secret.tsx"), "export default () => <i />\n")
base = dict(WEB, **{"web/tsconfig.json": '{"compilerOptions": {"baseUrl": "/", "paths": {"@o/*": ["%s/*"]}}}' % outside})
top = repo(base, {
    "web/x1.tsx": '"use client"\nimport S from "@o/Secret"\nexport default () => <S />\n',
    "web/x2.tsx": '"use client"\nimport S from "../../outside/Secret"\nexport default () => <S />\n',
})
os.symlink(os.path.join(outside, "Secret.tsx"), os.path.join(top, "web", "Linked.tsx"))
write(os.path.join(top, "web", "x3.tsx"), '"use client"\nimport S from "./Linked"\nexport default () => <S />\n')
FOLLOW = js({"node": {"directive": {"equals": "use client"}}}, where=[
    {"modules": {"follow": "rendered", "depth": 2, "lacks": {"heritage": {}}}}])
p = engine(os.path.join(top, "web"), FOLLOW, ["x1.tsx", "x2.tsx", "x3.tsx"])
check("reads: an alias, a relative path or a symlink to a file outside the folder is never followed (not clean)",
      p.returncode == 0 and json.loads(p.stdout or "null") == [], (p.returncode, p.stdout, p.stderr))
os.symlink(os.path.join(outside, "Secret.tsx"), os.path.join(top, "web", "Pushed.tsx"))
p = engine(os.path.join(top, "web"), js({"node": {"jsx": {}}}), ["Pushed.tsx", "../../outside/Secret.tsx"])
check("reads: a pushed path or symlink leading outside the folder is never read", p.returncode == 0
      and json.loads(p.stdout or "null") == [], (p.returncode, p.stdout, p.stderr))

big = "export const a = useX()\n" + "// x\n" * (5 * 1024 * 1024 // 5 + 10)
top = repo(WEB, {"web/big.tsx": big, "web/.hidden/h.tsx": "useX()\n", "web/.env.tsx": "useX()\n"})
out, by = results(top, [pattern(HOOK, "hook")])
check("reads: a file over 5 MB is not read (error), a dot folder and a dotfile are never reported",
      by.get("hook", {}).get("outcome") == "error" and not by["hook"]["findings"], out)
top = repo(WEB, {"web/many.tsx": "useX()\n" * 2000})
p = engine(os.path.join(top, "web"), HOOK, ["many.tsx"], env={"ERGANA_PATTERN_LIMITS": "100"})
check("limits: past the node budget the run is an error (exit 2, capped), never a pass", p.returncode == 2
      and "capped" in p.stderr, (p.returncode, p.stderr))
SETCOOKIE = py({"node": {"call": {"callee": {"equals": "set_cookie"}}}})
write(os.path.join(outside, "leak.py"), "r.set_cookie('a')\n")
top = repo(PYBASE, {"api/.hidden/h.py": "r.set_cookie('a')\n", "api/big.py": "r.set_cookie('a')\n" + "#\n" * (3 * 1024 * 1024)})
os.symlink(os.path.join(outside, "leak.py"), os.path.join(top, "api", "linked.py"))
git(top, "add", "-A")
git(top, "commit", "-q", "-m", "link")
out, by = results(top, [pattern(SETCOOKIE, "py", folders=("api",))])
check("python reads: a dot folder, a symlink out of the folder and a file over 5 MB are never read (error, no finding)",
      by.get("py", {}).get("outcome") == "error" and not by["py"]["findings"], out)
top = repo(WEB, {"web/u.tsx": "export const A = () => <div>\n"})
out, by = results(top, [pattern(HOOK, "hook")])
check("reads: a pushed file the parser cannot read and no finding is an error", by.get("hook", {}).get("outcome")
      == "error", out)

print()
if failed:
    print("FAILED: " + ", ".join(failed))
    sys.exit(1)
print("all ok")
shutil.rmtree(TMP, ignore_errors=True)
