#!/usr/bin/env python3
"""The rule packs' pattern checks (kind pattern, engines 1 to 11): rules served as data, run by pack-checks.py with
pack-checks/pattern-engine.mjs (JavaScript and TypeScript on the vendored Babel parser; Python engine 10 on the
vendored Lezer parser through pack-checks/python.mjs; Python engine 1 on the stdlib ast), with a real `node` and git:

    python3 tests/pattern-checks.test.py

Each building block finds its fixture and passes its clean twin; every abuse of the rule (unknown field, regular
expression, module or path, engine 2, nesting, depth) runs nothing; what is read stays inside the folder and its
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

# each Python block of engine 10 (decorator and attr are engine 10's), on the engine directly: (rule's node, file
# text, the lines it finds)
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
    p = engine(folder, dict(py({"node": node}), engine=10), ["a.py"])
    got = [m["line"] for r in json.loads(p.stdout or "[]") for m in r["messages"]]
    check("python block, %s: lines %s" % (why, want), p.returncode == (1 if want else 0) and got == want,
          (p.returncode, got, p.stderr))
p = engine(folder, dict(py({"node": {"decorator": {"name": {"equals": "get"}}}}), engine=10), ["a.py"], env={"LOG": "parse"})
check("python: LOG=parse in the environment never reaches the engine's JSON", p.returncode == 1
      and json.loads(p.stdout)[0]["messages"][0]["line"] == 4, (p.returncode, p.stdout[:300]))

# no literal's text is ever a name: a string in a subscript callee, an attribute's subscript, a **{} key
write(os.path.join(folder, "lit.py"), 'd["sk_live_1"](1)\nx["sk_live_2"].y\nf(**{"sk_live_3": 1})\nsk_live_4 = 1\n')
SK = {"contains": "sk_live"}
for why, node in (("callee", {"call": {"callee": SK}}), ("attr", {"attr": {"name": SK}}),
                  ("keyword", {"call": {"callee": {"equals": "f"}, "keywords": [{"name": SK}]}}),
                  ("identifier", {"identifier": {"name": {"prefix": "sk_live_"}}})):
    p = engine(folder, dict(py({"node": node}), engine=10), ["lit.py"])
    got = [m["line"] for r in json.loads(p.stdout or "[]") for m in r["messages"]]
    check("python: a %s rule never reads a string literal's text" % why, got == ([4] if why == "identifier" else []),
          (p.returncode, got, p.stderr))

# the parser's marks: a bare yield is read; another mark makes the file unreadable when nothing is found
write(os.path.join(folder, "life.py"), "async def lifespan(app):\n    yield\n    x = (yield)\n")
write(os.path.join(folder, "marked.py"), "x = y[*a]\n\n\n\nset_cookie('a')\n")
SC = py({"node": {"call": {"callee": {"equals": "set_cookie"}}}})
SC10 = dict(SC, engine=10)
p = engine(folder, SC10, ["life.py"])
check("python: a bare yield is valid Python, the file passes", p.returncode == 0, (p.returncode, p.stderr))
write(os.path.join(folder, "clean.py"), "set_cookie('a')\n")
p = engine(folder, SC10, ["marked.py"])
check("python: a file the parser marks is never read, alone it is an error, never a pass", p.returncode == 2
      and p.stdout == "", (p.returncode, p.stdout, p.stderr))
p = engine(folder, SC10, ["marked.py", "clean.py"])
check("python: beside a finding elsewhere, a marked file gives none", p.returncode == 1 and [
    r["filePath"].endswith("clean.py") for r in json.loads(p.stdout)] == [True], (p.returncode, p.stdout))

# where the parser and Python split a literal differently, the file is unreadable, so its text never becomes a name:
# an f-string's `\{{`, a raw string continued by backslash-newline, an unclosed string, Python 2's print
SECRET = {"identifier": {"name": {"prefix": "sk_"}}}
for why, text in (("an f-string's \\{{", 'T = f"\\{{sk_live_51}}"\n'), ("a raw string's backslash-newline",
                  'K = r"p\\\nsk_live_52"\n'), ("an unclosed string", 'x = "abc\nsk_live_53 = 1\n'),
                  ("Python 2's print", 'print "x"\nsk_live_54 = 1\n')):
    write(os.path.join(folder, "split.py"), text)
    p = engine(folder, dict(py({"node": SECRET}), engine=10), ["split.py"])
    check("python: %s makes the file unreadable (exit 2, no finding)" % why, p.returncode == 2 and p.stdout == "",
          (p.returncode, p.stdout, p.stderr))
# a source encoding the engine does not read (PEP 263): its bytes could turn a literal into code
for codec, text in (("shift_jis", '# -*- coding: shift_jis -*-\nx = ["\u8868", "+sk_live_55+"]  # "]\n'),
                    ("utf-7", "# coding: utf-7\ny = f(+ACI,sk_live_56,+ACI)\n")):
    with open(os.path.join(folder, "enc.py"), "wb") as f:
        f.write(text.encode(codec if codec != "utf-7" else "ascii"))
    p = engine(folder, dict(py({"node": SECRET}), engine=10), ["enc.py"])
    check("python: a file declaring %s is unreadable (exit 2, no finding)" % codec, p.returncode == 2 and p.stdout == "",
          (p.returncode, p.stdout, p.stderr))
write(os.path.join(folder, "enc.py"), "# -*- coding: utf-8 -*-\nsk_live_57 = 1\n")
p = engine(folder, dict(py({"node": SECRET}), engine=10), ["enc.py"])
check("python: a file declaring utf-8 is read", p.returncode == 1, (p.returncode, p.stderr))
# single-byte codecs keep every ASCII byte; a coding line 2 below code is not a declaration (PEP 263)
for codec, text in (("cp1251", '# coding: cp1251\nx = "\u0436"\nsk_live_58 = 1\n'),
                    ("shift_jis below code", 'import os\n# coding: shift_jis\nsk_live_59 = 1\n')):
    with open(os.path.join(folder, "enc.py"), "wb") as f:
        f.write(text.encode("cp1251"))
    p = engine(folder, dict(py({"node": SECRET}), engine=10), ["enc.py"])
    check("python: a file with %s is read" % codec, p.returncode == 1, (p.returncode, p.stderr))
# names as Python reads them: NFKC (a fullwidth eval is eval)
write(os.path.join(folder, "nfkc.py"), "\uff45\uff56\uff41\uff4c('1')\nimport \uff53\uff55\uff42\n")
p = engine(folder, dict(py({"node": {"any": [{"call": {"callee": {"equals": "eval"}}}, {"import": {"from": {"equals": "sub"}}}]}}),
                        engine=10), ["nfkc.py"])
check("python: names are NFKC-normalized as Python reads them", p.returncode == 1 and [
    m["line"] for m in json.loads(p.stdout)[0]["messages"]] == [1, 2], (p.returncode, p.stdout, p.stderr))
write(os.path.join(folder, "ok.py"), 'a = f"\\n{sk_x}"\nb = r"\\\\"\nc = "q\\"q"\nd = """\nsk_y"""\n')
p = engine(folder, dict(py({"node": SECRET}), engine=10), ["ok.py"])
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
    p = engine(folder, dict(py({"node": node}), engine=10), ["more.py"])
    got = [m["line"] for r in json.loads(p.stdout or "[]") for m in r["messages"]]
    check("python: %s" % why, got == want, (p.returncode, got, p.stderr))
with open(os.path.join(folder, "cr.py"), "w", newline="") as f:
    f.write("import os\rdef f():\r    os.getenv('A')\r")
p = engine(folder, dict(py({"node": {"call": {"callee": {"equals": "getenv"}}}}), engine=10), ["cr.py"])
check("python: lone \\r line ends count as lines", p.returncode == 1 and json.loads(p.stdout)[0]["messages"][0]["line"] == 3,
      (p.returncode, p.stdout, p.stderr))

# limits: a malformed file whose error recovery grows past the parse heap, a tree past the node budget
write(os.path.join(folder, "bad.py"), "def f(: ((( [ { x = = \n" * 20000)
p = engine(folder, SC10, ["bad.py"])
check("python limits: a malformed file of 460 KB ends in exit 2 (capped), never a crash or a pass", p.returncode == 2
      and "capped" in p.stderr, (p.returncode, p.stderr[-300:]))
write(os.path.join(folder, "many.py"), "set_cookie()\n" * 2000)
p = engine(folder, SC10, ["many.py"], env={"ERGANA_PATTERN_LIMITS": "100"})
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
    p = engine(folder, dict(py({"node": node}), engine=10), ["fz%d.py" % k for k in range(12)])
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
out, by = results(top, [pattern(SC10, "many", folders=("api",), engine=10)])
check("python: 3000 findings (past a 64 KB pipe) are all counted, the check failed", by.get("many", {}).get("outcome")
      == "failed" and by["many"].get("finding_count") == 3000, {k: v for k, v in by.get("many", {}).items() if k != "findings"})

# without node an engine 10 Python check is tool_missing, never a pass; an engine 1 Python check still runs on the
# stdlib ast, as on main
nodeless = os.path.join(TMP, "nodeless")
os.mkdir(nodeless)
os.symlink(shutil.which("git", path=ENV["PATH"]), os.path.join(nodeless, "git"))
top = repo(PYBASE, {"api/views.py": "r.set_cookie('a')\n"})
payload = {"top": top, "session_top": top, "checks": [pattern(SC10, "py", folders=("api",), engine=10)], "budget": 60}
p = subprocess.run([sys.executable, "-I", CHECKS], input=json.dumps(payload), capture_output=True, text=True,
                   env=dict(ENV, PATH=nodeless), cwd=top, timeout=120)
check("python: without node an engine 10 Python pattern check is tool_missing, never a pass",
      [r.get("outcome") for r in json.loads(p.stdout or "{}").get("results", [])] == ["tool_missing"], (p.stdout, p.stderr))
payload["checks"] = [pattern(SC, "py", folders=("api",))]
p = subprocess.run([sys.executable, "-I", CHECKS], input=json.dumps(payload), capture_output=True, text=True,
                   env=dict(ENV, PATH=nodeless), cwd=top, timeout=120)
check("python: without node an engine 1 Python pattern check still runs on the stdlib ast",
      [r.get("outcome") for r in json.loads(p.stdout or "{}").get("results", [])] == ["failed"], (p.stdout, p.stderr))

# a file at the folder's root has no folder segment, on both sides: `segment` never matches it
ROOTSEG = [{"segment": {"contains": "."}}]
top = repo(dict(WEB, **PYBASE), {"web/r.ts": "useX()\n", "api/r.py": "useX()\n"})
out, by = results(top, [pattern(js({"node": {"call": {"callee": {"equals": "useX"}}}}, where=ROOTSEG), "segjs"),
                        pattern(py({"node": {"call": {"callee": {"equals": "useX"}}}}, where=ROOTSEG), "segpy",
                                folders=("api",))])
check("segment: a file at the folder's root matches no segment, on the JavaScript and the Python side alike",
      by.get("segjs", {}).get("outcome") == "passed" and by.get("segpy", {}).get("outcome") == "passed", out)

# engine 4: client_prop, how the Client Component a tag imports reads the prop it is passed
def props_rule(use):
    return dict(js({"node": {"jsx": {"attrs": [{"name": {"not": {"in": ["key", "ref"]}}, "client_prop": use}]}}},
                   where=[{"lacks": {"directive": {"equals": "use client"}}}]), engine=4)


CP = dict(WEB, **{
    "web/Badge.tsx": '"use client"\nexport default function Badge({ user, size }: { user: U; size: number }) {\n'
                     '  return <b data-s={size}>{user.name}</b>\n}\n',
    "web/Whole.tsx": '"use client"\nexport function Whole(props) {\n  return <Card {...props} />\n}\n',
    "web/Rest.tsx": '"use client"\nexport default function Rest({ user, ...rest }) {\n  return <b {...rest}>{user.name}</b>\n}\n',
    "web/Many.tsx": '"use client"\nexport const Many = (props) => <b>{props.user.a}{props.user.b}{props.user.c}</b>\n',
    "web/List.tsx": '"use client"\nexport default function List({ items }) {\n  return <ul>{items.length}{items.map((i) => <li key={i.id} />)}</ul>\n}\n',
    "web/Server.tsx": 'export default function Server({ user, size }) {\n  return <b data-s={size}>{user.name}</b>\n}\n',
})
top = repo(CP, {
    "web/bad.tsx": 'import Badge from "./Badge"\nexport default async function P() {\n'
                   '  const user = await getUser()\n  return <Badge user={user} size={2} extra="x" />\n}\n',
    "web/good.tsx": 'import Badge from "./Badge"\nimport { Whole } from "./Whole"\nimport Rest from "./Rest"\n'
                    'import { Many } from "./Many"\nimport Server from "./Server"\nimport List from "./List"\n'
                    'export default async function P() {\n  const user = await getUser()\n  const local = { name: "a" }\n'
                    '  return <>\n<Badge key="k" user={local} size={2} />\n<Whole user={user} extra="x" />\n'
                    '<Rest user={user} extra="x" />\n<Many user={user} />\n<Server user={user} extra="x" />\n<List items={user} />\n</>\n}\n',
})
web = os.path.join(top, "web")
p = engine(web, props_rule("unread"), ["bad.tsx", "good.tsx"])
check("client_prop unread: a prop the Client Component never reads is found; key, props passed whole, rest props,"
      " a server component pass", p.returncode == 1 and [(os.path.basename(f["filePath"]), m["line"]) for f in
      json.loads(p.stdout) for m in f["messages"]] == [("bad.tsx", 4)], (p.returncode, p.stdout, p.stderr))
p = engine(web, props_rule("few_fields"), ["bad.tsx", "good.tsx"])
check("client_prop few_fields: an awaited record of which the Client Component reads one field is found; a local"
      " object, three fields read, rest props, a method called on it (items.map) pass", p.returncode == 1 and [(os.path.basename(f["filePath"]), m["line"])
      for f in json.loads(p.stdout) for m in f["messages"]] == [("bad.tsx", 4)], (p.returncode, p.stdout, p.stderr))
out, by = results(top, [pattern(props_rule("unread"), "cp", engine=4)])
check("client_prop: pack-checks.py runs an engine 4 rule", by.get("cp", {}).get("outcome") == "failed"
      and lines(by["cp"]) == [("web/bad.tsx", 4)], out)
for why, rule in (("client_prop on an engine 3 rule", dict(props_rule("unread"), engine=3)),
                  ("an unknown client_prop", props_rule("read"))):
    out, by = results(top, [pattern(rule, "bad", engine=rule["engine"]), pattern(props_rule("unread"), "cp", engine=4)])
    check("abuse: %s is not run, the other check still runs" % why, "bad" not in by and "not_run" in out.get("notes", [])
          and by.get("cp", {}).get("outcome") == "failed", out)

# -- 3 abuse: a rule outside the grammar runs nothing, the push's other checks still run -----------------------------
good = pattern(HOOK, "hook")
bad_rules = {
    "an unknown field": dict(HOOK, extra=1),
    "a regular expression": js({"node": {"call": {"callee": {"regex": "^use"}}}}),
    "a module name": dict(HOOK, require="fs"),
    "a path": js({"node": {"call": {"callee": {"equals": "x"}}}}, where=[{"name": {"equals": "a"}, "path": "../x"}]),
    "engine 2": dict(HOOK, engine=2),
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
    "an engine 10 rule of language js": dict(HOOK, engine=10),
    "a python decorator with a JS option": dict(py({"node": {"decorator": {"name": {"equals": "get"}, "free": True}}}), engine=10),
    "a python attr with a value": dict(py({"node": {"attr": {"name": {"equals": "environ"}, "value": "string"}}}), engine=10),
    "a python decorator on engine 1": py({"node": {"decorator": {"name": {"equals": "get"}}}}),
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
    # An engine 10 rule is sent with its check of engine 10, so it is the grammar that refuses it, not the engines' match.
    out, by = results(top, [pattern(rule, "bad", engine=10) if rule.get("engine") == 10 else pattern(rule, "bad"), good])
    check("abuse: %s is not run (not_run), the other check still runs" % why, "bad" not in by
          and "not_run" in out.get("notes", []) and by.get("hook", {}).get("outcome") == "failed", out)
for why, extra in (("a check of engine 2", {"engine": 2}), ("a check carrying argv", {"argv": ["--x"]}),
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
top = repo(WEB, {"web/.hidden/h.tsx": "useX()\n", "web/ok.tsx": "f()\n"})
out, by = results(top, [pattern(HOOK, "hook")])
check("reads: a pushed file of a dot folder is said unread", by.get("hook", {}).get("outcome") == "passed" and out.get("notes") == ["unparsed"], out)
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
top = repo(PYBASE, {"api/.h.py": "r.set_cookie('a')\n", "api/ok.py": "f()\n"})
out, by = results(top, [pattern(SETCOOKIE, "py", folders=("api",))])
check("python reads: a pushed dotfile is said unread", by.get("py", {}).get("outcome") == "passed" and out.get("notes") == ["unparsed"], out)
top = repo(WEB, {"web/u.tsx": "export const A = () => <div>\n"})
out, by = results(top, [pattern(HOOK, "hook")])
check("reads: a pushed file the parser cannot read and no finding is an error", by.get("hook", {}).get("outcome")
      == "error", out)
# a pipe takes 64 KB at a time: the engine exits only once stdout has taken all of its JSON
many = os.path.realpath(tempfile.mkdtemp(dir=TMP))
names = ["f%03d.ts" % i for i in range(60)]
for n in names:
    write(os.path.join(many, n), "useA()\n" * 100)
p = engine(many, HOOK, names)
check("output: findings past 64 KB of JSON reach the caller whole", p.returncode == 1 and len(p.stdout) > 65536
      and sum(len(r["messages"]) for r in json.loads(p.stdout)) == 6000, (p.returncode, len(p.stdout)))

# -- 8 values and arguments (JavaScript side): V matchers, call argument conditions G, attr.is, property -------------
# The validator (pack-checks.py) learns these fields in a later task: until then the rules go to the engine directly.


def probe(code, report, name="a.tsx"):
    """The engine's verdict on one file: True (a finding), False (clean) or the exit code when it is an error."""
    folder = os.path.realpath(tempfile.mkdtemp(dir=TMP))
    write(os.path.join(folder, name), code + "\n")
    p = engine(folder, js(report) if "engine" not in report else report, [name])
    if p.returncode in (0, 1):
        return p.returncode == 1
    return p.returncode


def lit(*values):
    return {"literal": list(values)}


def obj(*props):
    return {"object": {"props": list(props)}}


def prop(name, is_=None, present=None):
    p = {"name": [name] if isinstance(name, str) else list(name)}
    if is_ is not None:
        p["is"] = is_
    if present is not None:
        p["present"] = present
    return p


def call(callee, *args):
    return {"node": {"call": {"callee": {"equals": callee}, "args": list(args)}}}


def arg(index, is_=None, present=None):
    g = {"index": index}
    if is_ is not None:
        g["is"] = is_
    if present is not None:
        g["present"] = present
    return g


def table(name, report, found, clean):
    for code in found:
        check("%s: finds %s" % (name, code), probe(code, report) is True, probe(code, report))
    for code in clean:
        check("%s: passes %s" % (name, code), probe(code, report) is False, probe(code, report))


table("args by index", call("set", arg(0, lit("trust proxy")), arg(1, lit(True))),
      ["app.set('trust proxy', true)"], ["app.set('trust proxy', false)", "app.set(x, true)", "app.set('trust proxy')"])
SECURE = call("cookie", arg(2, obj(prop("secure", lit(False)))))
table("named option", SECURE, ["res.cookie(n, v, {secure: false})", "res.cookie(n, v, {...o, secure: false})",
                               "res.cookie(n, v, {'secure': false})"],
      ["res.cookie(n, v, {secure: true})", "res.cookie(n, v, {...o})", "res.cookie(n, v, opts)",
       "res.cookie(n, v, {secure: false, ...o})", "res.cookie(n, v)", "res.cookie(n, v, {[k]: false})"])
table("present false", {"node": {"any": [call("json", arg(0, present=False))["node"],
                                          call("json", arg(0, obj(prop("limit", present=False))))["node"]]}},
      ["express.json()", "express.json({})", "express.json({strict: true})"],
      ["express.json({limit: '1mb'})", "express.json({...o})", "express.json(opts)"])
table("nested object", call("session", arg(0, obj(prop("cookie", obj(prop("secure", lit(False))))))),
      ["session({cookie: {secure: false}})"], ["session({cookie: {secure: true}})", "session({cookie: c})",
                                               "session({secure: false})"])
IMG = {"node": {"jsx": {"tag": {"equals": "Image"}, "attrs": [{"name": {"equals": "src"}, "is": lit("/a.svg")}]}}}
table("jsx attr is", IMG, ['<Image src="/a.svg" />', '<Image src={"/a.svg"} />', '<Image src={`/a.svg`} />',
                           '<Image src={"/a.svg" as const} />'],
      ['<Image src="/a.svgz" />', '<Image src="/A.svg" />', "<Image src={x} />", '<Image src={`/${x}.svg`} />',
       '<Image src={1} />', "<Image {...p} />", "<Image />", '<Image src="/a.svg" {...p} />',
       '<Image src="/a.svg" src="/b.svg" />', '<Image src="/a.svg" src={x} />'])
table("jsx attr is, last wins", IMG, ['<Image {...p} src="/a.svg" />', '<Image src="/b.svg" src="/a.svg" />'], [])
table("jsx attr is not, spread after", {"node": {"jsx": {"attrs": [{"name": {"equals": "src"},
                                                                     "is": {"not": lit("/a.svg")}}]}}},
      ['<A src="/b.svg" />'], ['<A src="/b.svg" {...p} />', '<A src="/a.svg" />'])
table("jsx attr is number", {"node": {"jsx": {"attrs": [{"name": {"in": ["quality", "tabIndex"]}, "is": lit(75, -1)}]}}},
      ["<A quality={75} />", "<A tabIndex={-1} />", "<A tabIndex={(-1)} />"],
      ['<A quality="75" />', "<A quality={76} />", "<A tabIndex={1} />", "<A tabIndex={-x} />"])
table("attr is, no value", {"node": {"attr": {"name": {"equals": "disabled"}, "is": lit(True)}}},
      ["<A disabled />", "<A disabled={true} />", "<A {...p} disabled />"],
      ["<A disabled={false} />", '<A disabled="true" />', "<A disabled={1} />", "<A disabled {...p} />",
       "<A disabled disabled={false} />"])
table("property", {"node": {"property": {"name": ["ssr"], "is": lit(False)}}},
      ["dynamic(f, {ssr: false})", "dynamic(f, {'ssr': false})", "dynamic(f, {ssr: false, x: 1})", "dynamic(f, {...o, ssr: false})"],
      ["dynamic(f, {ssr: true})", "dynamic(f, {'ssr ': false})", "dynamic(f, {SSR: false})", "dynamic(f, {[ssr]: false})",
       "dynamic(f, {ssr: false, ...o})", "dynamic(f, {ssr: o})", "const {ssr = false} = o", "dynamic(f, {ssr: false, ssr: true})"])
table("property, any value", {"node": {"property": {"name": ["a", "b"]}}}, ["f({a: 0})", "f({b: x})"], ["f({c: 1})"])
table("numeric key", {"node": {"property": {"name": ["1"], "is": lit(True)}}}, ["f({1: true})", "f({'1': true})"],
      ["f({2: true})", "f({1: false})"])
KINDS = {"string": ["'ls'", "`ls`"], "number": ["1", "-1", "(2)"], "boolean": ["true", "false"], "null": ["null"],
         "template": ["`ls ${d}`"], "concatenation": ["'ls ' + d", "d + 'ls'", "a + b + 'c'"], "object": ["{}", "{a: 1}"],
         "array": ["[]", "[1]"], "function": ["() => 1", "function () {}"], "identifier": ["d"], "member": ["a.b"],
         "call": ["f()"]}
for kind, own in KINDS.items():
    for samples in KINDS.values():
        for code in samples:
            got = probe("exec(%s)" % code, call("exec", arg(0, {"kind": kind})))
            check("kind %s on exec(%s)" % (kind, code), got is (code in own), got)
table("equality is type-sensitive", call("f", arg(0, lit("1"))), ["f('1')", "f(('1'))", "f('1' as any)", "f('1'!)"],
      ["f(1)", "f(true)", "f(null)", "f('01')", "f(x)"])
table("number is not a string", call("f", arg(0, lit(1))), ["f(1)", "f(1 as number)", "f(1 satisfies number)"],
      ["f('1')", "f(true)", "f(2)", "f(1n)"])
check("TS type assertion is unwrapped", probe("f(<number>1)", call("f", arg(0, lit(1))), "a.ts") is True)
table("boolean and null", call("f", arg(0, lit(True, None))), ["f(true)", "f(null)"], ["f(1)", "f(0)", "f(undefined)", "f('true')"])
table("not over unknown", call("f", arg(0, {"not": lit("a")})), ["f('b')", "f(1)", "f(x)", "f('b', ...xs)"],
      ["f('a')", "f(...xs)", "f(...xs, 'b')", "f()"])
table("any", call("f", arg(0, {"any": [lit("a"), {"kind": "number"}]})), ["f('a')", "f(3)"], ["f('b')", "f(x)", "f(...xs)"])
table("any index", call("f", {"is": lit("a")}), ["f('a')", "f(1, 'a')", "f(1, 'a', ...xs)"], ["f('b')", "f(...xs)", "f()"])
table("not over a spread object", call("f", arg(0, obj(prop("a", {"not": lit(1)})))), ["f({a: 2})", "f({...o, a: 2})"],
      ["f({a: 1})", "f({...o})", "f({a: 2, ...o})", "f({})"])
table("object methods and shorthand", call("f", arg(0, obj(prop("a", {"kind": "function"})))),
      ["f({a() {}})", "f({a: () => 1})"], ["f({get a() { return 1 }})", "f({a})", "f({a: 1})"])


def many(n, shape):
    """A rule with n literals and names split across any, not, props and args."""
    parts = [n // 4, n // 4, n // 4, n - 3 * (n // 4)]
    lits = lambda k: lit(*["v%d_%d" % (shape, i) for i in range(k)])
    names = ["n%d_%d" % (shape, i) for i in range(parts[2])]
    return call("f", arg(0, {"any": [lits(parts[0]), {"not": lits(parts[1])}]}),
                arg(1, obj({"name": names})), {"index": 2, "is": lits(parts[3])})


EDGE = {"len": lambda n: lit("x" * n), "emoji": lambda n: lit("\U0001F600" * n),
        "name": lambda n: obj({"name": ["y" * n]}), "names": lambda n: obj({"name": ["\U0001F600" * n]})}
boundary = [("20 entries", call("f", arg(0, lit(*["v%d" % i for i in range(20)]))), 0),
            ("20 entries split across any, not, props and args", many(20, 1), 0),
            ("20 names", call("f", arg(0, obj({"name": ["n%d" % i for i in range(20)]}))), 0),
            ("21 entries", call("f", arg(0, lit(*["v%d" % i for i in range(21)]))), 2),
            ("21 entries split across any, not, props and args", many(21, 2), 2),
            ("21 names", call("f", arg(0, obj({"name": ["n%d" % i for i in range(21)]}))), 2),
            ("21 names in a property matcher", {"node": {"property": {"name": ["n%d" % i for i in range(21)]}}}, 2),
            ("20 names in a property matcher", {"node": {"property": {"name": ["n%d" % i for i in range(20)]}}}, 0),
            ("a literal of 200 code points", call("f", arg(0, EDGE["len"](200))), 0),
            ("a literal of 201 code points", call("f", arg(0, EDGE["len"](201))), 2),
            ("a literal of 150 emoji (300 UTF-16 units)", call("f", arg(0, EDGE["emoji"](150))), 0),
            ("a literal of 201 emoji", call("f", arg(0, EDGE["emoji"](201))), 2),
            ("a name of 200 code points", call("f", arg(0, EDGE["name"](200))), 0),
            ("a name of 201 code points", call("f", arg(0, EDGE["name"](201))), 2),
            ("a name of 150 emoji", call("f", arg(0, EDGE["names"](150))), 0),
            ("an argument index of 19", call("f", arg(19, lit(1))), 0),
            ("an argument index of 20", call("f", arg(20, lit(1))), 2),
            ("an unknown matcher", call("f", arg(0, {"regex": "a"})), 2),
            ("a literal that is a list", call("f", arg(0, lit([1]))), 2),
            ("an empty literal list", call("f", arg(0, lit())), 2)]
for why, report, want in boundary:
    folder = os.path.realpath(tempfile.mkdtemp(dir=TMP))
    write(os.path.join(folder, "a.tsx"), "f(1)\n")
    p = engine(folder, js(report), ["a.tsx"])
    check("boundary engine: %s exits %s" % (why, "2 with no finding" if want == 2 else "0 or 1"),
          (p.returncode == 2 and not p.stdout.strip()) if want == 2 else p.returncode in (0, 1), (p.returncode, p.stdout, p.stderr))
def js2(report, **extra):
    return dict(js(report), engine=3, **extra)


for why, report, want in boundary:
    top = repo(WEB, {"web/a.tsx": "f(1)\nuseX()\n"})
    out, by = results(top, [pattern(js2(report), "edge", engine=3), pattern(HOOK, "hook")])
    if want == 2:
        check("boundary pack-checks.py: %s is not run" % why, "edge" not in by and "not_run" in out.get("notes", [])
              and by.get("hook", {}).get("outcome") == "failed", out)
    else:
        check("boundary pack-checks.py: %s runs" % why, "edge" in by and "not_run" not in out.get("notes", []), out)

# -- engine 3: the plugin's grammar check (V3, V9, V11), by pack-checks.py -----------------------------------------------
CALL = call("set", arg(0, lit("trust proxy")), arg(1, lit(True)))
GOOD2 = {
    "call args": js2(CALL),
    "kind and not": js2(call("f", arg(0, {"not": {"kind": "string"}}), arg(1, {"any": [lit(None, 1.5, -3), {"kind": "number"}]}))),
    "present false": js2(call("f", arg(2, present=False))),
    "object props": js2(call("session", arg(0, obj(prop("secure", lit(False)), prop("a", present=False))))),
    "jsx attr is": js2({"node": {"jsx": {"attrs": [{"name": {"equals": "src"}, "is": lit("/a.svg")}]}}}),
    "attr is": js2({"node": {"attr": {"name": {"equals": "disabled"}, "is": lit(True)}}}),
    "property": js2({"node": {"property": {"name": ["ssr"], "is": lit(False)}}}),
    "an empty literal string": js2(call("f", arg(0, lit("")))),
    "the safe integer limits": js2(call("f", arg(0, lit(9007199254740991, -9007199254740991)))),
    "engine 3 with no new field": js2({"node": {"call": {"callee": {"equals": "f"}}}}),
}
VALUE = lambda v: js2(call("f", arg(0, v)))  # noqa: E731
BAD2 = {
    "a string matcher inside literal": VALUE(lit({"prefix": "x"})),
    "a list inside literal": VALUE(lit([1])),
    "an object inside literal": VALUE(lit({"a": 1})),
    "an empty literal": VALUE(lit()),
    "NaN": VALUE(lit(float("nan"))),
    "Infinity": VALUE(lit(float("inf"))),
    "-Infinity": VALUE(lit(float("-inf"))),
    "9007199254740993": VALUE(lit(9007199254740993)),
    "-9007199254740993": VALUE(lit(-9007199254740993)),
    "9007199254740992.0": VALUE(lit(9007199254740992.0)),
    "1e300": VALUE(lit(1e300)),
    "a 400-digit integer": VALUE(lit(10 ** 400)),
    "a negative 400-digit integer": VALUE(lit(-10 ** 400)),
    "a literal string of 201 code points": VALUE(lit("x" * 201)),
    "an unknown kind": VALUE({"kind": "regexp"}),
    "a kind that is a list": VALUE({"kind": ["string"]}),
    "a value with two fields": VALUE({"kind": "string", "literal": ["a"]}),
    "an unknown matcher": VALUE({"prefix": "a"}),
    "an empty any": VALUE({"any": []}),
    "a not that is a list": VALUE({"not": [lit(1)]}),
    "an empty props": VALUE(obj()),
    "an unknown field in a prop": VALUE(obj({"name": ["a"], "regex": "x"})),
    "a prop with no name": VALUE(obj({"present": True})),
    "a prop name that is a string matcher": VALUE(obj({"name": {"equals": "a"}})),
    "a prop name that is a bare string": VALUE(obj({"name": "a"})),
    "an empty prop name": VALUE(obj({"name": [""]})),
    "an absent prop with a value": VALUE(obj(prop("a", lit(1), present=False))),
    "a prop present that is not a boolean": VALUE(obj({"name": ["a"], "present": 1})),
    "a string matcher as a property name": js2({"node": {"property": {"name": {"equals": "ssr"}}}}),
    "a property with an unknown field": js2({"node": {"property": {"name": ["a"], "regex": "x"}}}),
    "a property with no name": js2({"node": {"property": {"is": lit(1)}}}),
    "an argument index of 20": js2(call("f", arg(20, lit(1)))),
    "an argument index of -1": js2(call("f", arg(-1, lit(1)))),
    "an argument index of true": js2(call("f", {"index": True, "is": lit(1)})),
    "an argument index of 1.0": js2(call("f", {"index": 1.0, "is": lit(1)})),
    "an argument index of a string": js2(call("f", {"index": "0", "is": lit(1)})),
    "an unknown field in an argument": js2(call("f", {"index": 0, "regex": "x"})),
    "an argument condition with nothing": js2(call("f", {})),
    "an absent argument with no index": js2(call("f", {"present": False})),
    "an absent argument with a value": js2(call("f", arg(0, lit(1), present=False))),
    "no argument conditions": js2({"node": {"call": {"callee": {"equals": "f"}, "args": []}}}),
    "21 argument conditions": js2(call("f", *[arg(i % 20, lit(i)) for i in range(21)])),
    "args that is a table": js2({"node": {"call": {"callee": {"equals": "f"}, "args": {"index": 0}}}}),
    "21 literals across the rule": js2(many(21, 3)),
    "values nested deeper than the limit": VALUE(json.loads('{"not": ' * 13 + '{"kind": "string"}' + "}" * 13)),
    "an unknown field in a jsx attr": js2({"node": {"jsx": {"attrs": [{"name": {"equals": "a"}, "regex": "x"}]}}}),
    "a jsx attr is that is a string": js2({"node": {"jsx": {"attrs": [{"name": {"equals": "a"}, "is": "x"}]}}}),
    "an attr is that is a list": js2({"node": {"attr": {"name": {"equals": "a"}, "is": [lit(1)]}}}),
    "engine 4": dict(js2(CALL), engine=4),
    "engine 3 on python with no new field": dict(py({"node": {"call": {"callee": {"equals": "f"}}}}), engine=3),
    "a value field in an engine 2 rule (call args)": dict(js(CALL), engine=2),
    "a value field in an engine 2 rule (property)": dict(js({"node": {"property": {"name": ["a"]}}}), engine=2),
    "engine true": dict(js2(CALL), engine=True),
    "engine as a string": dict(js2(CALL), engine="3"),
    "engine 3.0": dict(js2(CALL), engine=3.0),
    "a new field in an engine 1 rule (call args)": js(CALL),
    "a new field in an engine 1 rule (jsx attr is)": js({"node": {"jsx": {"attrs": [{"name": {"equals": "a"}, "is": lit(1)}]}}}),
    "a new field in an engine 1 rule (attr is)": js({"node": {"attr": {"name": {"equals": "a"}, "is": lit(1)}}}),
    "a new field in an engine 1 rule (property)": js({"node": {"property": {"name": ["a"]}}}),
    "a new field in a python rule (args)": dict(py({"node": {"call": {"callee": {"equals": "f"}, "args": [arg(0, lit(1))]}}}), engine=3),
    "a new field in a python rule (property)": dict(py({"node": {"property": {"name": ["a"]}}}), engine=3),
    "a new field in a python rule (is on a keyword)": dict(py({"node": {"call": {"callee": {"equals": "f"}, "keywords": [
        {"name": {"equals": "a"}, "is": lit(1)}]}}}), engine=3),
}
top = repo(WEB, {"web/hook.tsx": "export const a = () => useX()\n", "web/a.tsx": "set('trust proxy', true)\n", "web/p.py": "f()\n"})
for why, rule in GOOD2.items():
    out, by = results(top, [pattern(rule, "ok", engine=3)])
    check("engine 3: %s runs" % why, "ok" in by and "not_run" not in out.get("notes", []), out)
out, by = results(top, [pattern(GOOD2["call args"], "ok", engine=3)])
check("engine 3: the call-args rule runs and reports its finding", by.get("ok", {}).get("outcome") == "failed", out)
for why, rule in BAD2.items():
    check_engine = rule["engine"] if type(rule.get("engine")) is int and rule["engine"] in (1, 2) else 3
    out, by = results(top, [pattern(rule, "bad", engine=check_engine), pattern(HOOK, "hook")])
    check("abuse: %s is not run (not_run)" % why, "bad" not in by and "not_run" in out.get("notes", [])
          and by.get("hook", {}).get("outcome") == "failed", out)
for why, rule, engine_of_check in (("a check of engine 1 holding a rule of engine 3", js2(CALL), 1),
                                   ("a check of engine 3 holding a rule of engine 1", js(HOOK["report"]), 3),
                                   ("a check of engine 3 holding a rule of engine 1 with a new field", js(CALL), 3),
                                   ("a check of engine 4", js2(CALL), 4), ("a check of engine true", js2(CALL), True),
                                   ("a check of engine 3.0", js2(CALL), 3.0)):
    out, by = results(top, [pattern(rule, "bad", engine=engine_of_check), pattern(HOOK, "hook")])
    check("abuse: %s is not run" % why, "bad" not in by and "not_run" in out.get("notes", [])
          and by.get("hook", {}).get("outcome") == "failed", out)
out, by = results(top, [pattern(HOOK, "h1", engine=1), pattern(js2(HOOK["report"]), "h2", engine=3)])
check("engine 1 and engine 3 checks run side by side", "h1" in by and "h2" in by and "not_run" not in out.get("notes", []), out)

# -- 9 fuzz: no output holds a literal of the scanned files ----------------------------------------------------------
# Random files hold random marked literals (strings, numbers, secret-like tokens); random engine 3 rules list some of
# them (and some absent ones). Every run's stdout and stderr, through the engine and through pack-checks.py, hold none
# of the literals, and each finding is the check's id, file and line only. ERGANA_FUZZ_SEED repeats a run.
import random

SEED = int(os.environ.get("ERGANA_FUZZ_SEED") or random.SystemRandom().randrange(1 << 30))
print("fuzz seed %d" % SEED)
rnd = random.Random(SEED)
HEX = "0123456789abcdef"


def fuzz_literal():
    kind = rnd.choice(["string", "number", "token"])
    tail = "".join(rnd.choice(HEX) for _ in range(12))
    if kind == "string":
        return "zq marker %s \u00e9" % tail
    if kind == "number":
        return rnd.randrange(10 ** 11, 10 ** 12)
    return rnd.choice(["sk_live_", "ghp_", "AKIA", "eyJhbGci"]) + tail


def code_of(v):
    return json.dumps(v, ensure_ascii=False) if isinstance(v, str) else str(v)


def pieces_of(v):
    """The strings that must never reach an output: the value as data and as source."""
    return {str(v), code_of(v).strip('"')}


def raw_checks(top, checks):
    payload = {"top": top, "session_top": top, "checks": checks, "budget": 60}
    return subprocess.run([sys.executable, "-I", CHECKS], input=json.dumps(payload), capture_output=True, text=True,
                          env=ENV, cwd=top, timeout=120)


for run in range(6):
    files, every = {}, set()
    for i in range(rnd.randrange(2, 5)):
        body = []
        for _ in range(rnd.randrange(1, 6)):
            a, b = fuzz_literal(), fuzz_literal()
            every |= {code_of(a), code_of(b)} | pieces_of(a) | pieces_of(b)
            body.append("f(%s, {key: %s})" % (code_of(a), code_of(b)))
            files.setdefault("literals", []).append((a, b))
        files["web/f%d.tsx" % i] = "\n".join(body) + "\n"
    pairs = files.pop("literals")
    listed = [a for a, _ in rnd.sample(pairs, rnd.randrange(1, min(len(pairs), 20) + 1))] + [fuzz_literal()]
    rule = js2(call("f", arg(0, lit(*listed))))
    every |= {x for v in listed for x in pieces_of(v)}
    top = repo(WEB, files)
    tag = "fuzz run %d (seed %d)" % (run, SEED)
    p = raw_checks(top, [pattern(rule, "fz", engine=3)])
    seen = [x for x in every if x in p.stdout or x in p.stderr]
    check("%s: pack-checks.py output holds no literal of the files or the rule" % tag, not seen, seen[:3])
    out = json.loads(p.stdout)
    found = {f["file"] for f in out["results"][0]["findings"]}
    check("%s: each finding is the check's id, file and line only" % tag, out["results"][0]["findings"]
          and all(set(f) == {"rule_id", "message", "file", "line"} and f["rule_id"] == "fz" and f["message"] == ""
                  and isinstance(f["line"], int) for f in out["results"][0]["findings"]), out)
    check("%s: the findings sit in the files holding a listed literal" % tag, found and all(
        any(code_of(v) in files[name] for v in listed) for name in found), out)
    names = sorted(n for n in files)
    p = engine(os.path.join(top, "web"), rule, [os.path.basename(n) for n in names])
    seen = [x for x in every if x in p.stdout or x in p.stderr]
    check("%s: the engine's stdout and stderr hold no literal" % tag, p.returncode in (0, 1) and not seen,
          (p.returncode, seen[:3]))
    # past the limit of 20 literals: exit 2, and the error does not quote them
    over = js2(call("f", arg(0, lit(*[fuzz_literal() for _ in range(21)]))))
    over_literals = {x for v in over["report"]["node"]["call"]["args"][0]["is"]["literal"] for x in pieces_of(v)}
    p = engine(os.path.join(top, "web"), over, [os.path.basename(n) for n in names])
    seen = [x for x in over_literals if x in p.stdout or x in p.stderr]
    check("%s: past the limits the run is an error that quotes no literal" % tag, p.returncode == 2 and not seen,
          (p.returncode, seen[:3]))

# -- 9 engine 7: children (what an element holds between its tags) and attr_value (a render prop) --------------------
def e7(**jsx):
    return dict(js({"node": {"jsx": dict({"tag": {"equals": "a"}}, **jsx)}}), engine=7)


EMPTY = e7(children="none")
TEXT = e7(children="text")
for code, want in (('<a href="/x" />', True), ('<a href="/x"></a>', True), ('<a href="/x">\n   {/* none */}\n</a>', True),
                   ('<a href="/x">&nbsp;</a>', True), ('<a href="/x">Pricing</a>', False), ('<a href="/x">{label}</a>', False),
                   ('<a href="/x"><img alt="Home" /></a>', False), ('<a href="/x"><></></a>', False)):
    check("children none: %s is %s" % (code, "found" if want else "passed"), probe("const C = () => " + code, EMPTY) is want)
for code, want in (('<a href="/x">Pricing</a>', True), ('<a href="/x" />', True), ('<a href="/x">Go <b>now</b></a>', False),
                   ('<a href="/x">{label}</a>', False), ('<a href="/x">Go {label}</a>', False)):
    check("children text: %s is %s" % (code, "found" if want else "passed"), probe("const C = () => " + code, TEXT) is want)
VALUE = e7(attr_value=True)
NOT_VALUE = e7(attr_value=False)
for code, want in (('<B render={<a href="/x" />}>Go</B>', True), ('<B render=<a href="/x" />>Go</B>', True),
                   ('<B render={on ? <a href="/x" /> : <b />}>Go</B>', True), ('<B render={on && <a href="/x" />}>Go</B>', True),
                   ('<B render={(p) => <a href="/x" {...p} />}>Go</B>', True), ('<B render={<a href="/x" /> as any}>Go</B>', True),
                   ('<B>{<a href="/x" />}</B>', False), ('<B><a href="/x" /></B>', False),
                   ('<B render={() => { return <a href="/x" /> }}>Go</B>', False), ('<B render={<i><a href="/x" /></i>}>Go</B>', False)):
    check("attr_value: %s is %s" % (code, "an attribute's value" if want else "not one"),
          probe("const C = () => " + code, VALUE) is want and probe("const C = () => " + code, NOT_VALUE) is (not want))
# the three WCAG 2.2 rules this engine serves: an empty link, an empty heading, a label tied to nothing
UNNAMED = {"name": {"in": ["aria-label", "aria-labelledby", "title", "children", "dangerouslySetInnerHTML"]}, "present": False}
LINK = e7(spread=False, children="none", attr_value=False, attrs=[UNNAMED])
for code, want in (('<a href="/x" />', True), ('<a href="/x" aria-label="Home" />', False), ('<a href="/x" {...props} />', False),
                   ('<Item render={<a href="#" />}><span>Song</span></Item>', False), ('<a href="/x">Song</a>', False)):
    check("empty link rule: %s is %s" % (code, "found" if want else "passed"), probe("const C = () => " + code, LINK) is want)
LABEL = dict(js({"node": {"jsx": {"tag": {"equals": "label"}, "spread": False, "children": "text", "attr_value": False,
                                  "attrs": [{"name": {"in": ["htmlFor", "for", "id"]}, "present": False}]}}}), engine=7)
for code, want in (('<label>Email</label>', True), ('<label htmlFor="e">Email</label>', False),
                   ('<label>Email <input /></label>', False), ('<label {...props} />', False), ('<label id="l">Email</label>', False)):
    check("unattached label rule: %s is %s" % (code, "found" if want else "passed"), probe("const C = () => " + code, LABEL) is want)
top = repo(WEB, {"web/a.tsx": 'export const C = () => <a href="/x" />\n'})
out, by = results(top, [pattern(LINK, "e7", engine=7)])
check("engine 7: pack-checks.py runs an engine 7 rule", by.get("e7", {}).get("outcome") == "failed"
      and lines(by["e7"]) == [("web/a.tsx", 1)], out)
for why, rule in (("children on an engine 4 rule", dict(EMPTY, engine=4)), ("attr_value on an engine 4 rule", dict(VALUE, engine=4)),
                  ("children on an engine 5 rule", dict(EMPTY, engine=5)), ("children on a css rule", dict(EMPTY, engine=6)),
                  ("an unknown children value", e7(children="elements")), ("a children list", e7(children=["none"])),
                  ("a non-boolean attr_value", e7(attr_value="yes"))):
    out, by = results(top, [pattern(rule, "bad", engine=rule["engine"]), pattern(LINK, "e7", engine=7)])
    check("abuse: %s is not run, the other check still runs" % why, "bad" not in by and "not_run" in out.get("notes", [])
          and by.get("e7", {}).get("outcome") == "failed", out)

# -- unknown under lacks: a call or JSX attribute the engine cannot see leaves the file undecided, never reported ----
SECURE_SET = {"call": {"callee": {"equals": "setCookie"}, "args": [arg(1, obj(prop("secure", lit(True))))]}}
BLANK = {"attr": {"name": {"equals": "target"}, "is": lit("_blank")}}
NO_REL = {"jsx": {"attrs": [{"name": {"equals": "rel"}, "present": False, "is": lit("noopener")}]}}
ON_SET = {"node": {"call": {"callee": {"equals": "setCookie"}}}}
ON_A = {"node": {"jsx": {"tag": {"equals": "a"}}}}


def where(report, *preds):
    return js(report, where=list(preds))


for what, rule, code, want in (
        ("lacks setCookie secure true", where(ON_SET, {"lacks": SECURE_SET}), 'setCookie("a", {secure: true, ...defaults})', False),
        ("lacks setCookie secure true", where(ON_SET, {"lacks": SECURE_SET}), "setCookie(...xs)", False),
        ("has setCookie secure true", where(ON_SET, {"has": SECURE_SET}), 'setCookie("a", {secure: true, ...defaults})', False),
        ("lacks setCookie secure true", where(ON_SET, {"lacks": SECURE_SET}), 'setCookie("a", {secure: true})', False),
        ("has setCookie secure true", where(ON_SET, {"has": SECURE_SET}), 'setCookie("a", {secure: true})', True),
        ("lacks setCookie secure true", where(ON_SET, {"lacks": SECURE_SET}), 'setCookie("a", {secure: false})', True),
        ("lacks setCookie secure true", where(ON_SET, {"lacks": SECURE_SET}), 'setCookie("a", {...defaults, secure: true})', False),
        ("lacks an attr target _blank", where(ON_A, {"lacks": BLANK}), 'const C = () => <a target="_blank" {...props} />', False),
        ("not has an attr target _blank", where(ON_A, {"not": {"has": BLANK}}), 'const C = () => <a target="_blank" {...props} />', False),
        ("lacks an attr target _blank", where(ON_A, {"lacks": BLANK}), 'const C = () => <a target="_blank" />', False),
        ("has an attr target _blank", where(ON_A, {"has": BLANK}), 'const C = () => <a target="_blank" />', True),
        ("lacks an attr target _blank", where(ON_A, {"lacks": BLANK}), 'const C = () => <a href="/x" />', True),
        ("not has an attr target _blank", where(ON_A, {"not": {"has": BLANK}}), 'const C = () => <a href="/x" />', True),
        ("lacks a jsx without rel noopener", where(ON_A, {"lacks": NO_REL}), "const C = () => <a {...props} />", False),
        ("lacks a jsx without rel noopener", where(ON_A, {"lacks": NO_REL}), "const C = () => <a />", False),
        ("has a jsx without rel noopener", where(ON_A, {"has": NO_REL}), "const C = () => <a />", True),
        ("lacks a jsx without rel noopener", where(ON_A, {"lacks": NO_REL}), 'const C = () => <a rel="noopener" />', True),
        ("all of lacks and a known false", where(ON_A, {"all": [{"lacks": BLANK}, {"name": {"equals": "b.tsx"}}]}),
         'const C = () => <a target="_blank" {...props} />', False),
        ("any of lacks and a known true", where(ON_A, {"any": [{"lacks": BLANK}, {"name": {"equals": "a.tsx"}}]}),
         'const C = () => <a target="_blank" {...props} />', True)):
    got = probe(code, rule)
    check("unknown under lacks: where %s on %s is %s" % (what, code, "reported" if want else "not reported"), got is want, got)

# `modules` and `importers` keep an unknown: under `not`, a module or importer that may hold BLANK leaves A undecided,
# while one that certainly holds it still decides
def probe_files(files, report, checked="A.tsx"):
    folder = os.path.realpath(tempfile.mkdtemp(dir=TMP))
    for name, code in files.items():
        write(os.path.join(folder, name), code + "\n")
    p = engine(folder, report, [checked])
    return p.returncode == 1 if p.returncode in (0, 1) else p.returncode


NOT_MODULES = where({"node": {"jsx": {}}}, {"not": {"modules": {"follow": "rendered", "depth": 1, "lacks": BLANK}}})
NOT_IMPORTERS = where({"node": {"jsx": {}}}, {"not": {"importers": {"depth": 0, "reaches": {"lacks": BLANK}}}})
RENDERS_CHILD = 'import Child from "./Child"\nexport default () => <Child />'
for what, rule, files, want in (
        ("not modules, a child that may hold target _blank", NOT_MODULES,
         {"A.tsx": RENDERS_CHILD, "Child.tsx": 'export default (props) => <a target="_blank" {...props} />'}, False),
        ("not modules, a child that holds target _blank", NOT_MODULES,
         {"A.tsx": RENDERS_CHILD, "Child.tsx": 'export default () => <a target="_blank" />'}, True),
        ("not importers, an importer that may hold target _blank", NOT_IMPORTERS,
         {"A.tsx": "export default () => <i />",
          "P.tsx": 'import A from "./A"\nexport default (props) => <a target="_blank" {...props}><A /></a>'}, False),
        ("not importers, an importer that holds target _blank", NOT_IMPORTERS,
         {"A.tsx": "export default () => <i />",
          "P.tsx": 'import A from "./A"\nexport default () => <a target="_blank"><A /></a>'}, True),
        # the checked file is never its own importer, through an import cycle (review R3)
        ("importers in a cycle, the checked file alone holds target _blank",
         where({"node": {"jsx": {}}}, {"importers": {"depth": 1, "reaches": {"has": BLANK}}}),
         {"A.tsx": 'import B from "./B"\nexport default () => <a target="_blank"><B /></a>',
          "B.tsx": 'import A from "./A"\nexport const b = () => <i />'}, False)):
    got = probe_files(files, rule)
    check("unknown under lacks: %s is %s" % (what, "reported" if want else "not reported"), got is want, got)

# -- 10 engine 11: descendant (an element written inside another) and calls_only (a handler that only calls names) ---
def e11(**jsx):
    return dict(js({"node": {"jsx": dict({"tag": {"equals": "div"}}, **jsx)}}), engine=11)


NATIVE = {"jsx": {"tag": {"in": ["input", "select", "textarea", "button", "label"]}}}
HOLDS = e11(descendant={"node": NATIVE})
LACKS = e11(descendant={"node": NATIVE, "present": False})
# (code, found by HOLDS, found by LACKS): a component tag is not read through, an <i> is not the rule's div
for code, holds, lacks in (('<div><input /></div>', True, False), ('<div><p><span><label>Name</label></span></p></div>', True, False),
                           ('<div>{on && <select />}</div>', True, False), ('<div>{xs.map((x) => <button key={x} />)}</div>', True, False),
                           ('<div><Field /></div>', False, True), ('<div>Name</div>', False, True), ('<div />', False, True),
                           ('<div><span>{label}</span></div>', False, True), ('<i><input /></i>', False, False)):
    check("descendant: %s is %s, %s" % (code, holds, lacks),
          probe("const C = () => " + code, HOLDS) is holds and probe("const C = () => " + code, LACKS) is lacks)
# the matched element itself is not its own descendant; an inner element that matches stays found on its own line
check("descendant: an element is not its own descendant", probe('const C = () => <div id="a"><span /></div>',
      e11(descendant={"node": {"jsx": {"tag": {"equals": "div"}, "attrs": [{"name": {"equals": "id"}}]}}})) is False)
check("descendant: the inner Q's attributes are compared", probe('const C = () => <div><input type="checkbox" /></div>',
      e11(descendant={"node": {"jsx": {"tag": {"equals": "input"}, "attrs": [{"name": {"equals": "type"}}]}}})) is True
      and probe('const C = () => <div><input /></div>',
                e11(descendant={"node": {"jsx": {"tag": {"equals": "input"}, "attrs": [{"name": {"equals": "type"}}]}}})) is False)
ONLY = {"name": {"equals": "onClick"}, "calls_only": {"in": ["stopPropagation", "focus"]}}
STOPS = e11(attrs=[ONLY])
for code, want in (('<div onClick={(e) => e.stopPropagation()} />', True), ('<div onClick={function (e) { e.stopPropagation(); }} />', True),
                   ('<div onClick={() => { ref.current?.focus(); }} />', True), ('<div onClick={() => ref.current!.focus({ preventScroll: true })} />', True),
                   ('<div onClick={(e) => { e.stopPropagation(); e.preventDefault(); }} />', False),
                   ('<div onClick={(e) => { e.stopPropagation(); go(); }} />', False), ('<div onClick={() => go()} />', False),
                   ('<div onClick={() => {}} />', False), ('<div onClick={stop} />', False), ('<div onClick={on && stop} />', False),
                   ('<div onClick={() => find().focus()} />', False), ('<div onClick={() => el.focus(go())} />', False),
                   ('<div onClick={() => { if (on) el.focus(); }} />', False), ('<div onClick={() => { const el = get(); el.focus(); }} />', False),
                   ('<div onClick={() => (x = 1, el.focus())} />', False), ('<div onClick={() => el.focus(...args)} />', False),
                   ('<div onClick={() => el[k].focus()} />', True), ('<div onClick={() => el[go()].focus()} />', False),
                   ('<div onClick={(() => el.focus())} />', False), ('<div onClick={() => focus()} />', False), ('<div onClick={(e, x = go()) => e.stopPropagation()} />', False),
                   ('<div onClick={({ a = go() }) => el.focus()} />', False), ('<div onClick={(e: E) => e.stopPropagation()} />', True),
                   ('<div onClick={() => (el as HTMLElement).focus()} />', True), ('<div onClick={() => (e.target as any).focus()} />', True),
                   ('<div onClick={() => (go() as HTMLElement).focus()} />', False), ('<div onMouseDown={(e) => e.stopPropagation()} />', False)):
    check("calls_only: %s is %s" % (code, "only calls" if want else "not"), probe("const C = () => " + code, STOPS) is want)
# the WCAG 2.2 and RGAA keyboard rule this engine serves: a static element clicked with no key handler, no native
# control inside and a handler that does more than stop the event or move the focus
KEYS = {"name": {"in": ["onKeyDown", "onKeyUp", "onKeyPress"]}, "present": False}
CLICK = dict(js({"node": {"jsx": {"tag": {"in": ["div", "span", "li"]}, "attrs": [
    {"name": {"equals": "onClick"}}, KEYS, dict(ONLY, present=False)], "descendant": {"node": NATIVE, "present": False}}}},
    extensions=(".tsx", ".jsx")), engine=11)
for code, want in (('<div onClick={open}>More</div>', True), ('<div onClick={onAddon && onAddon}><span>{children}</span></div>', True),
                   ('<div onClick={open} onKeyDown={key}>More</div>', False), ('<div onClick={(e) => e.stopPropagation()}><A /></div>', False),
                   ('<div onClick={pick}><input type="checkbox" /><label>Pick</label></div>', False),
                   ('<li onClick={() => { e.stopPropagation(); open(); }}>Go</li>', True)):
    check("keyboard rule: %s is %s" % (code, "found" if want else "passed"), probe("const C = () => " + code, CLICK) is want)
top = repo(WEB, {"web/a.tsx": 'export const C = () => <div onClick={open}>More</div>\n'})
out, by = results(top, [pattern(CLICK, "e11", engine=11)])
check("engine 11: pack-checks.py runs an engine 11 rule", by.get("e11", {}).get("outcome") == "failed"
      and lines(by["e11"]) == [("web/a.tsx", 1)], out)
for why, rule in (("descendant on an engine 7 rule", dict(HOLDS, engine=7)), ("calls_only on an engine 7 rule", dict(STOPS, engine=7)),
                  ("descendant on a python rule", dict(HOLDS, language="python", extensions=[".py"])),
                  ("a descendant that is not a jsx node", e11(descendant={"node": {"call": {"callee": {"equals": "f"}}}})),
                  ("a descendant with no node", e11(descendant={"present": False})), ("a null descendant", e11(descendant=None)),
                  ("a descendant with an unknown field", e11(descendant={"node": NATIVE, "depth": 2})),
                  ("a non-boolean descendant present", e11(descendant={"node": NATIVE, "present": "no"})),
                  ("a descendant given as a bare node", e11(descendant=NATIVE)),
                  ("a calls_only regular expression", e11(attrs=[{"name": {"equals": "onClick"}, "calls_only": {"regex": "stop.*"}}])),
                  ("a calls_only bare string", e11(attrs=[{"name": {"equals": "onClick"}, "calls_only": "stopPropagation"}])),
                  ("calls_only on an attr node", dict(js({"node": {"attr": {"name": {"equals": "onClick"},
                                                                            "calls_only": {"equals": "focus"}}}}), engine=11))):
    out, by = results(top, [pattern(rule, "bad", engine=rule["engine"]), pattern(CLICK, "e11", engine=11)])
    check("abuse: %s is not run, the other check still runs" % why, "bad" not in by and "not_run" in out.get("notes", [])
          and by.get("e11", {}).get("outcome") == "failed", out)
# engine 11 keeps an unknown (#229): a handler a later spread may override, or an element inside whose attribute a
# spread may override, leaves the element undecided under has and lacks alike, never reported
TYPED = {"jsx": {"tag": {"equals": "input"}, "attrs": [{"name": {"equals": "type"}, "is": lit("checkbox")}]}}
for what, rule, code, want in (
        ("calls_only before a spread", STOPS, '<div onClick={(e) => e.stopPropagation()} {...p} />', False),
        ("calls_only absent, before a spread", e11(attrs=[dict(ONLY, present=False)]), '<div onClick={open} {...p} />', False),
        ("calls_only after a spread", STOPS, '<div {...p} onClick={(e) => e.stopPropagation()} />', True),
        ("calls_only absent, after a spread", e11(attrs=[dict(ONLY, present=False)]), '<div {...p} onClick={open} />', True),
        ("keyboard rule, a handler before a spread", CLICK, '<div onClick={open} {...p}>More</div>', False),
        ("descendant whose attribute a spread may override", e11(descendant={"node": TYPED}),
         '<div><input type="checkbox" {...p} /></div>', False),
        ("no descendant whose attribute a spread may override", e11(descendant={"node": TYPED, "present": False}),
         '<div><input type="checkbox" {...p} /></div>', False),
        ("descendant, one undecided and one certain", e11(descendant={"node": TYPED}),
         '<div><input type="checkbox" {...p} /><input type="checkbox" /></div>', True),
        ("no descendant, one undecided and one certain", e11(descendant={"node": TYPED, "present": False}),
         '<div><input type="checkbox" {...p} /><input type="checkbox" /></div>', False),
        ("no descendant, none can match", e11(descendant={"node": TYPED, "present": False}),
         '<div><input type="text" /></div>', True),
        ("lacks a descendant that may match", dict(js({"node": {"jsx": {}}}, where=[{"lacks": {"jsx": {
            "tag": {"equals": "div"}, "descendant": {"node": TYPED}}}}]), engine=11),
         '<div><input type="checkbox" {...p} /></div>', False)):
    got = probe("const C = () => " + code, rule)
    check("engine 11 unknown: %s, %s is %s" % (what, code, "reported" if want else "not reported"), got is want, got)
# descendant walks inside each clicked element: past the node budget the run is an error, never a pass
deep = "<div onClick={f}>" * 300 + "</div>" * 300
folder = os.path.realpath(tempfile.mkdtemp(dir=TMP))
write(os.path.join(folder, "a.tsx"), "const C = () => " + deep + "\n")
p = engine(folder, CLICK, ["a.tsx"], env={"ERGANA_PATTERN_LIMITS": "20000"})
check("descendant: past the node budget the run is an error", p.returncode == 2, (p.returncode, p.stderr[:200]))
p = engine(folder, CLICK, ["a.tsx"])
check("descendant: 300 nested clicked elements stay within the default budget", p.returncode == 1, (p.returncode, p.stderr[:200]))

# The parity of the three coded Next.js checks with their rules (parity.py, parity_cases.py on the bench repos) lives
# outside this repository: the orchestrating session runs it, it is not part of this file.

print()
if failed:
    print("FAILED: " + ", ".join(failed))
    sys.exit(1)
print("all ok")
shutil.rmtree(TMP, ignore_errors=True)
