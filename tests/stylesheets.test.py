#!/usr/bin/env python3
"""The vendored stylesheet parsers (plugins/ergana/scripts/pack-checks/vendor/stylesheet-parsers.cjs, built from
scripts/stylesheet-parsers): the bundle is the one the README documents, loads only `path` and `url`, holds no `eval` or
`new Function`, and reads large stylesheets in linear time; and engine 6 of the pattern engine (pack-checks/stylesheets.mjs,
run by pattern-engine.mjs on rules of language "css"): each fact and predicate, the grammar pack-checks.py's pattern_ok
accepts, and the limits; with a real `node`:

    python3 tests/stylesheets.test.py
"""
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VENDOR = os.path.join(ROOT, "plugins", "ergana", "scripts", "pack-checks", "vendor")
BUNDLE = os.path.join(VENDOR, "stylesheet-parsers.cjs")
SCRIPTS = os.path.join(ROOT, "plugins", "ergana", "scripts")
ENGINE = os.path.join(SCRIPTS, "pack-checks", "pattern-engine.mjs")
TMP = os.path.realpath(tempfile.mkdtemp())
ENV = {"PATH": os.environ["PATH"], "HOME": TMP}
spec = importlib.util.spec_from_file_location("pack_checks", os.path.join(SCRIPTS, "pack-checks.py"))
pc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pc)
failed = []


def check(name, cond, detail=""):
    if cond:
        print("ok   " + name)
    else:
        print("FAIL %s: %s" % (name, str(detail)[:600]))
        failed.append(name)


def node(script, *args):
    return subprocess.run(["node", "-e", script, *args], capture_output=True, text=True, timeout=120)


with open(BUNDLE, "rb") as f:
    data = f.read()
with open(os.path.join(VENDOR, "README.md"), encoding="utf-8") as f:
    readme = f.read()

# -- vendor ------------------------------------------------------------------------------------------------------
pinned = re.search(r"`stylesheet-parsers\.cjs` sha256: `([0-9a-f]{64})`", readme)
check("vendor: the README pins the bundle's sha256", bool(pinned))
check("vendor: the bundle's sha256 matches the README's", bool(pinned) and hashlib.sha256(data).hexdigest() == pinned.group(1),
      hashlib.sha256(data).hexdigest())
text = data.decode("utf-8")
required = sorted(set(re.findall(r"\brequire\(\s*([\"'])(.*?)\1\s*\)", text)))
check("vendor: the bundle requires only path and url", sorted(m[1] for m in required) == ["path", "url"], required)
check("vendor: the bundle holds no eval or new Function", not re.search(r"\beval\s*\(|\bnew\s+Function\b|(?<![.\w])Function\s*\(", text))
check("vendor: the licences of every bundled package are shipped",
      all(("==== %s " % n) in open(os.path.join(VENDOR, "LICENSE-stylesheet-parsers"), encoding="utf-8").read()
          for n in ("postcss", "postcss-scss", "postcss-less", "nanoid", "picocolors")))

# -- the three parsers read stylesheets --------------------------------------------------------------------------
READ = r"""
const p = require(process.argv[1]);
const out = {};
out.keys = Object.keys(p).sort();
out.css = p.css(".a { color: red }").first.selector;
out.scss = p.scss(".a { .b { color: red } } // c").first.first.selector;
out.less = p.less(".a { .b; } // c").nodes.length;
try { p.css(".a {"); out.err = "none"; } catch (e) { out.err = e.name; }
console.log(JSON.stringify(out));
"""
r = node(READ, BUNDLE)
check("parsers: css, scss and less load and read", r.returncode == 0
      and r.stdout.strip() == '{"keys":["css","less","scss"],"css":".a","scss":".b","less":2,"err":"CssSyntaxError"}',
      r.stdout + r.stderr)

# -- timing: 200,000 lines of comments and of rules, each parser, under 5 seconds --------------------------------
TIMING = r"""
const p = require(process.argv[1]);
const n = 200000;
const lines = (f) => Array.from({ length: n }, (_, i) => f(i)).join("\n");
const inline = lines((i) => "// comment " + i);
const block = lines((i) => "/* comment " + i + " */");
const rules = lines((i) => ".a" + i + " { color: red; }");
const cases = { css: [block, rules], scss: [inline, block, rules], less: [inline, block, rules] };
const slow = [];
for (const [name, texts] of Object.entries(cases)) {
  texts.forEach((t, k) => {
    const start = Date.now();
    p[name](t);
    const ms = Date.now() - start;
    if (ms >= 5000) slow.push(name + "#" + k + ":" + ms);
  });
}
console.log(JSON.stringify(slow));
"""
r = node(TIMING, BUNDLE)
check("timing: each parser reads 200,000 lines of comments and of rules in under 5 seconds",
      r.returncode == 0 and r.stdout.strip() == "[]", r.stdout + r.stderr)

# ======================================================================================================================
# Engine 6: a rule of language "css" reads the at-rules of .css, .scss and .less files and .vue <style> blocks
# ======================================================================================================================
def folder(files):
    top = tempfile.mkdtemp(dir=TMP)
    for rel, text in files.items():
        os.makedirs(os.path.dirname(os.path.join(top, rel)), exist_ok=True)
        with open(os.path.join(top, rel), "w") as f:
            f.write(text)
    return top


def at(*names, **kw):
    """An at-rule matcher: at("variant", has_comma=True, enclosing=("media", False))."""
    a = {"name": list(names)}
    if "enclosing" in kw:
        name, present = kw.pop("enclosing")
        a["enclosing"] = {"name": [name] if isinstance(name, str) else list(name), "present": present}
    if kw:
        a["facts"] = kw
    return {"at": a}


def css(node, where=None, exts=(".css", ".scss", ".less", ".vue"), once=False, name=None, engine=6):
    r = {"engine": engine, "language": "css", "files": {"extensions": list(exts)}, "report": {"node": node}}
    if once:
        r["report"]["once"] = True
    if where is not None:
        r["where"] = where
    if name is not None:
        r["files"]["name"] = name
    return r


def run(top, r, files, limit=None):
    env = dict(ENV)
    if limit:
        env["ERGANA_PATTERN_LIMITS"] = str(limit)
    return subprocess.run(["node", ENGINE, "--"] + list(files), cwd=top, input=json.dumps({"check_id": "x", "rule": r}),
                          capture_output=True, text=True, env=env, timeout=120)


def found(p):
    out = json.loads(p.stdout) if p.stdout.strip() else []
    return sorted((os.path.relpath(r["filePath"], TMP).split(os.sep, 1)[1], m["line"]) for r in out for m in r["messages"])


def reports(name, files, r, want, scan=None):
    """`r` on the folder `files` (name -> text) reports exactly `want`, a list of (file, line); the rule is valid."""
    check("valid: " + name, pc.pattern_ok(r), r)
    p = run(folder(files), r, scan or list(files))
    got = found(p) if p.returncode in (0, 1) else ("exit %d" % p.returncode, p.stderr)
    check(name, got == sorted(want) and p.returncode == (1 if want else 0), "got %s, want %s" % (got, want))


def lined(*numbers, file="a.css"):
    return [(file, n) for n in numbers]


# -- has_comma ---------------------------------------------------------------------------------------------------
SRC = "@variant hover, focus { a: b }\n@variant hover { a: b }\n@variant (a, b) { a: b }\n@variant 'a, b' { a: b }\n@variant [a,b] { a: b }\n"
reports("has_comma true finds the comma at the top level only", {"a.css": SRC}, css(at("variant", has_comma=True)), lined(1))
reports("has_comma false finds the others", {"a.css": SRC}, css(at("variant", has_comma=False)), lined(2, 3, 4, 5))

# -- names -------------------------------------------------------------------------------------------------------
SRC = '@import "x" reference;\n@import "x";\n@import url("x") layer(reference);\n@import "reference" supports(a b);\n@import "x" reference, other;\n'
reports("names some finds the identifier outside quotes and parentheses", {"a.css": SRC},
        css(at("import", names={"some": ["reference"]})), lined(1, 5))
reports("names none finds the rest", {"a.css": SRC}, css(at("import", names={"none": ["reference"]})), lined(2, 3, 4))
reports("names some and none together", {"a.css": SRC}, css(at("import", names={"some": ["reference"], "none": ["other"]})), lined(1))

# -- modules -----------------------------------------------------------------------------------------------------
SRC = ('@import "tailwindcss";\n@use "tailwindcss";\n@reference "tailwindcss";\n@import url("tailwindcss");\n'
       '@import url(tailwindcss);\n@import "other";\n@media "tailwindcss" { a { b: c } }\n@import url("other") layer(base);\n')
reports("modules some reads @import, @use, @reference and url()", {"a.css": SRC},
        css(at("import", "use", "reference", "media", modules={"some": ["tailwindcss"]})), lined(1, 2, 3, 4, 5))
reports("modules none finds what loads another module, and any other at-rule loads none",
        {"a.css": SRC}, css(at("import", "media", modules={"none": ["tailwindcss"]})), lined(6, 7, 8))

# -- animated ----------------------------------------------------------------------------------------------------
SRC = ("@theme {\n  --animate-wiggle: wiggle 1s ease-in-out infinite;\n  --animate-held: held 1s;\n  --animate-x: other, 1s;\n"
       "  @keyframes held { to { a: b } }\n}\n@keyframes wiggle { to { a: b } }\n@keyframes unused { to { a: b } }\n"
       "@keyframes other { to { a: b } }\n")
reports("animated true finds a @keyframes a theme animation uses and its @theme block lacks", {"a.css": SRC},
        css(at("keyframes", animated=True)), lined(7, 9))
reports("animated false finds the rest", {"a.css": SRC}, css(at("keyframes", animated=False)), lined(5, 8))
reports("animated with an enclosing at-rule absent", {"a.css": SRC},
        css(at("keyframes", animated=True, enclosing=("theme", False))), lined(7, 9))
reports("a name that is not a prefix word does not count as animated",
        {"a.css": "@theme {\n --animate-a: wiggle-fast 1s;\n}\n@keyframes wiggle { to { a: b } }\n"},
        css(at("keyframes", animated=True)), [])

# -- repeats_sibling ---------------------------------------------------------------------------------------------
SRC = ("@variant a { color: red; margin: 0 }\n@variant a {\n  margin:   0;\n  color: red }\n@variant a { color: blue }\n"
       "@utility b { color: red; margin: 0 }\n@variant a { color: red; .x { y: z } }\n@variant a { color: red; margin: 0 }\n"
       ".w { @variant a { color: red; margin: 0 } }\n@variant c { }\n@variant c { }\n")
reports("repeats_sibling true finds an at-rule whose declarations an earlier sibling of the same name holds", {"a.css": SRC},
        css(at("variant", "utility", repeats_sibling=True)), lined(2, 8))
reports("repeats_sibling false finds the rest", {"a.css": SRC}, css(at("variant", "utility", repeats_sibling=False)), lined(1, 5, 6, 7, 9, 10, 11))

# -- enclosing ---------------------------------------------------------------------------------------------------
SRC = "@variant a { b: c }\n@media x {\n  @variant a { b: c }\n  @supports y { .z { @variant a { b: c } } }\n}\n"
reports("enclosing present true holds at any level up", {"a.css": SRC}, css(at("variant", enclosing=("media", True))), lined(3, 4))
reports("enclosing present false", {"a.css": SRC}, css(at("variant", enclosing=("media", False))), lined(1))
reports("enclosing lists", {"a.css": SRC}, css(at("variant", enclosing=(("supports", "layer"), True))), lined(4))

# -- any ---------------------------------------------------------------------------------------------------------
reports("any of at-rule matchers", {"a.css": "@a x;\n@b x;\n@c x;\n"}, css({"any": [at("a"), at("c")]}), lined(1, 3))

# -- Less: a variable and a mixin call are not at-rules ------------------------------------------------------------
SRC = '@theme: blue;\n.apply();\n@plugin "x";\n@detached: { a: b };\n.m() { c: d }\n'
reports("a Less variable, a detached ruleset and a mixin call are not at-rules", {"a.less": SRC},
        css(at("theme", "apply", "plugin", "detached", "m")), lined(3, file="a.less"))
reports("a real @theme in Less is an at-rule", {"a.less": "@theme { a: b }\n"}, css(at("theme")), lined(1, file="a.less"))

# -- SCSS --------------------------------------------------------------------------------------------------------
reports("scss: nested rules and // comments", {"a.scss": "// c @variant a\n.a { @variant b, c { d: e } }\n"},
        css(at("variant", has_comma=True)), lined(2, file="a.scss"))

# -- where predicates --------------------------------------------------------------------------------------------
FILES = {"a.css": "@theme { a: b }\n@variant a, b { c: d }\n", "b.css": "@variant a, b { c: d }\n",
         "web/c.scss": "@theme { a: b }\n@variant a, b { c: d }\n", "web/ui/d.less": "@variant a, b { c: d }\n"}
Q = at("variant", has_comma=True)
reports("where name", FILES, css(Q, [{"name": {"equals": "b.css"}}]), lined(1, file="b.css"))
reports("where segment", FILES, css(Q, [{"segment": {"equals": "ui"}}]), lined(1, file="web/ui/d.less"))
reports("where lang", FILES, css(Q, [{"lang": ["scss", "less"]}]), lined(2, file="web/c.scss") + lined(1, file="web/ui/d.less"))
reports("where has", FILES, css(Q, [{"has": at("theme")}]), lined(2, file="a.css") + lined(2, file="web/c.scss"))
reports("where lacks", FILES, css(Q, [{"lacks": at("theme")}]), lined(1, file="b.css") + lined(1, file="web/ui/d.less"))
reports("where not", FILES, css(Q, [{"not": {"has": at("theme")}}]), lined(1, file="b.css") + lined(1, file="web/ui/d.less"))
reports("where all", FILES, css(Q, [{"all": [{"lang": ["css"]}, {"has": at("theme")}]}]), lined(2, file="a.css"))
reports("where any", FILES, css(Q, [{"any": [{"name": {"equals": "b.css"}}, {"lang": ["less"]}]}]),
        lined(1, file="b.css") + lined(1, file="web/ui/d.less"))
reports("where predicates all hold", FILES, css(Q, [{"lang": ["css"]}, {"lacks": at("theme")}]), lined(1, file="b.css"))
reports("files.name narrows the files", FILES, css(Q, name={"equals": "d.less"}), lined(1, file="web/ui/d.less"))
reports("files.extensions narrows the files", FILES, css(Q, exts=(".less",)), lined(1, file="web/ui/d.less"))

# -- report once per stylesheet ----------------------------------------------------------------------------------
SRC = "@variant a, b { c: d }\n@variant e, f { c: d }\n"
reports("every at-rule is reported", {"a.css": SRC}, css(Q), lined(1, 2))
reports("once reports the first at-rule of the stylesheet", {"a.css": SRC}, css(Q, once=True), lined(1))

# -- a .vue file: its style blocks, with the file's own lines ------------------------------------------------------
VUE = ('<template><div/></template>\n<style>\n.a {}\n@variant a, b { c: d }\n</style>\n<script>x</script>\n'
       '<STYLE scoped lang="scss">\n.b { @variant c, d { e: f } }\n</STYLE>\n<style lang="stylus">\n@variant g, h\n</style>\n'
       '<style lang="less">\n\n@variant i, j { k: l }\n@v: 1;\n</style>\n<styles>@variant m, n { o: p }</styles>\n')
reports("a .vue file reports the file's own lines of every style block", {"a.vue": VUE}, css(Q), lined(4, 8, 15, file="a.vue"))
reports("a .vue block's lang is css, scss, less, and a block of another lang is not read", {"a.vue": VUE},
        css(Q, [{"lang": ["scss"]}]), lined(8, file="a.vue"))
reports("a .vue block with no lang is css", {"a.vue": VUE}, css(Q, [{"lang": ["css"]}]), lined(4, file="a.vue"))
reports("once holds per style block", {"a.vue": VUE.replace("@variant c, d", "@variant c, d { e: f } @variant c2, d2")},
        css(Q, once=True), lined(4, 8, 15, file="a.vue"))
reports("a .vue file without a closing style tag reads nothing after it", {"a.vue": "<style>\n@variant a, b { c: d }\n</style>\n<style>\n@variant a, b { c: d }\n"},
        css(Q), lined(2, file="a.vue"))
reports("a .vue file with a style tag that has no end reads nothing", {"a.vue": "<style\n@variant a, b {}"}, css(Q), [])
reports("a .vue file with no style block holds no stylesheet", {"a.vue": "<template><p/></template>\n"}, css(at("x")), [])
reports("a .vue file's lines after a non-ASCII character that lowercases to more characters",
        {"a.vue": "<template>İİİ</template>\n<style>\n@variant a, b { c: d }\n</style>\n"}, css(Q), lined(3, file="a.vue"))
reports("a .vue file written with CRLF line ends", {"a.vue": "<template/>\r\n<style>\r\n@variant a, b { c: d }\r\n</style>\r\n"},
        css(Q), lined(3, file="a.vue"))

# -- the grammar: anything else runs nothing ---------------------------------------------------------------------
GOOD = css(at("variant", has_comma=True))
check("grammar: an engine 6 css rule is valid", pc.pattern_ok(GOOD))
check("grammar: a check whose engine is its rule's is valid",
      pc.valid({"pack": "p", "check_id": "c", "kind": "pattern", "engine": 6, "rule": GOOD, "result": "exit_code", "folders": ["web"]}) is not None)
check("grammar: a rule with every predicate and fact is valid", pc.pattern_ok(css(
    {"any": [at("a", "b", enclosing=("c", False), names={"some": ["x"], "none": ["y"]}, modules={"some": ["m"]}, has_comma=False,
              animated=True, repeats_sibling=False)]},
    [{"name": {"equals": "a"}}, {"segment": {"in": ["a"]}}, {"lang": ["css", "scss"]}, {"has": at("a")}, {"lacks": at("b")},
     {"not": {"lang": ["less"]}}, {"all": [{"lang": ["css"]}]}, {"any": [{"lang": ["css"]}]}], once=True, name={"equals": "a.css"})))
JS_NODE = {"call": {"callee": {"equals": "f"}}}
bad = {
    "an unknown rule field": dict(GOOD, extra=1),
    "an unknown at field": css({"at": {"name": ["a"], "regex": "x"}}),
    "an unknown fact": css(at("a", wide=True)),
    "an unknown matcher": css({"call": {"callee": {"equals": "f"}}}),
    "an empty at-rule matcher": css({"at": {}}),
    "an at-rule matcher that is a string": css({"at": "x"}),
    "an at-rule matcher that is a list": css({"at": []}),
    "an at-rule matcher that is null": css({"at": None}),
    "a lacks of a non-table at": css(at("a"), [{"lacks": {"at": 1}}]),
    "a string matcher where the name list goes": css({"at": {"name": {"equals": "a"}}}),
    "a string matcher in the name list": css({"at": {"name": [{"equals": "a"}]}}),
    "a string as the name list": css({"at": {"name": "a"}}),
    "an empty name list": css({"at": {"name": []}}),
    "a name past 200 characters": css({"at": {"name": ["x" * 201]}}),
    "a name list past 500": css({"at": {"name": ["n%d" % i for i in range(501)]}}),
    "a string matcher as the names fact": css(at("a", names={"some": {"equals": "a"}})),
    "a string matcher in the names list": css(at("a", names={"some": [{"equals": "a"}]})),
    "an empty names fact": css(at("a", names={})),
    "an empty names list": css(at("a", names={"some": []})),
    "a names fact with another key": css(at("a", names={"all": ["a"]})),
    "a string matcher as the modules fact": css(at("a", modules={"none": {"prefix": "x"}})),
    "a prefix in the modules list": css(at("a", modules={"some": [{"prefix": "x"}]})),
    "an empty facts": css({"at": {"name": ["a"], "facts": {}}}),
    "a non-boolean has_comma": css(at("a", has_comma="yes")),
    "a non-boolean animated": css(at("a", animated=1)),
    "a non-boolean repeats_sibling": css(at("a", repeats_sibling="no")),
    "a string matcher as the enclosing name": css({"at": {"name": ["a"], "enclosing": {"name": {"equals": "b"}}}}),
    "a non-boolean enclosing present": css({"at": {"name": ["a"], "enclosing": {"name": ["b"], "present": "no"}}}),
    "an enclosing with another key": css({"at": {"name": ["a"], "enclosing": {"name": ["b"], "level": 1}}}),
    "an enclosing without a name": css({"at": {"name": ["a"], "enclosing": {"present": False}}}),
    "an any of nothing": css({"any": []}),
    "an at-rule matcher nested past the depth": css(__import__("functools").reduce(lambda q, _: {"any": [q]}, range(14), at("a"))),
    "a lang as a string matcher": css(at("a"), [{"lang": {"equals": "css"}}]),
    "an empty lang list": css(at("a"), [{"lang": []}]),
    "a lang list of strings matchers": css(at("a"), [{"lang": [{"equals": "css"}]}]),
    "a modules predicate": css(at("a"), [{"modules": {"follow": "rendered", "depth": 1, "lacks": at("a")}}]),
    "an importers predicate": css(at("a"), [{"importers": {"depth": 1, "reaches": {"name": {"equals": "a"}}}}]),
    "a where of two keys": css(at("a"), [{"lang": ["css"], "name": {"equals": "a"}}]),
    "an unknown predicate": css(at("a"), [{"size": 1}]),
    "an outermost in a css rule": dict(GOOD, report={"node": at("a"), "outermost": True}),
    "a pairs in a css rule": dict(GOOD, report={"node": at("a"), "pairs": {"dirs": ["parent"], "name": {"equals": "a"},
                                                                          "segment": {"equals": "a"}, "unless_ancestor": {"name": {"equals": "a"}}}}),
    "a non-boolean once": dict(GOOD, report={"node": at("a"), "once": "yes"}),
    "a css rule below engine 6 (5)": css(at("a"), engine=5),
    "a css rule below engine 6 (2)": css(at("a"), engine=2),
    "a css rule at engine 1": css(at("a"), engine=1),
    "engine 7": css(at("a"), engine=7),
    "engine 6.0": css(at("a"), engine=6.0),
    "engine true": css(at("a"), engine=True),
    "an engine 6 rule on js": {"engine": 6, "language": "js", "files": {"extensions": [".js"]}, "report": {"node": JS_NODE}},
    "an engine 6 rule on python": {"engine": 6, "language": "python", "files": {"extensions": [".py"]}, "report": {"node": JS_NODE}},
    "an engine 6 matcher in an engine 5 js rule": {"engine": 5, "language": "js", "files": {"extensions": [".js"]}, "report": {"node": at("a")}},
    "an engine 6 predicate in an engine 5 js rule": {"engine": 5, "language": "js", "files": {"extensions": [".js"]},
                                                      "where": [{"lang": ["css"]}], "report": {"node": JS_NODE}},
    "a js extension in a css rule": css(at("a"), exts=(".js",)),
    "a .vue extension in a js rule": {"engine": 5, "language": "js", "files": {"extensions": [".vue"]}, "report": {"node": JS_NODE}},
    "an unknown language": dict(GOOD, language="sass"),
    "no extensions": css(at("a"), exts=()),
    "a .sass extension": css(at("a"), exts=(".sass",)),
    "a rule past 32768 characters": css({"any": [at("n%d" % i, "x" * 180 + str(i)) for i in range(180)]}),
}
for why, r in bad.items():
    check("grammar: refused, %s" % why, not pc.pattern_ok(r))
    check("grammar: not run, %s" % why, pc.valid({"pack": "p", "check_id": "c", "kind": "pattern", "engine": r.get("engine", 6) if type(r.get("engine")) is int else 6,
                                                  "rule": r, "result": "exit_code", "folders": ["web"]}) is None)
check("grammar: a check whose engine is not its rule's is not run",
      pc.valid({"pack": "p", "check_id": "c", "kind": "pattern", "engine": 5, "rule": GOOD, "result": "exit_code", "folders": ["web"]}) is None)

# -- an unparsable stylesheet --------------------------------------------------------------------------------------
SECRET = "SECRETWORD0451"
BROKEN = ".a { color: " + SECRET + "; \n"
top = folder({"a.css": BROKEN})
p = run(top, css(Q), ["a.css"])
check("unparsable: no finding exits 2", p.returncode == 2 and "1 file(s) the parser cannot read" in p.stderr, (p.returncode, p.stdout, p.stderr))
check("unparsable: the stylesheet's text is in neither stdout nor stderr", SECRET not in p.stdout + p.stderr and "color" not in p.stdout + p.stderr,
      p.stdout + p.stderr)
for ext in (".scss", ".less"):
    p = run(folder({"a" + ext: "@variant a, b {\n" + SECRET + " {{{ ;\n"}), css(Q), ["a" + ext])
    check("unparsable: %s with no finding exits 2, its text nowhere" % ext, p.returncode == 2 and "cannot read" in p.stderr and SECRET not in p.stdout + p.stderr,
          (p.returncode, p.stdout, p.stderr))
p = run(folder({"a.vue": "<style>\n.a { " + SECRET + "\n</style>\n"}), css(Q), ["a.vue"])
check("unparsable: a .vue style block exits 2, its text nowhere", p.returncode == 2 and "cannot read" in p.stderr and SECRET not in p.stdout + p.stderr, (p.returncode, p.stdout, p.stderr))
top = folder({"a.css": "@variant a, b { c: d }\n", "b.css": BROKEN})
p = run(top, css(Q), ["a.css", "b.css"])
check("unparsable: a finding elsewhere exits 1 with it", p.returncode == 1 and found(p) == lined(1) and SECRET not in p.stdout + p.stderr,
      (p.returncode, p.stdout, p.stderr))
top = folder({"a.css": ".a { b: c }\n", "b.css": BROKEN})
p = run(top, css(Q), ["a.css", "b.css"])
check("unparsable: no finding anywhere and one unparsable file exits 2", p.returncode == 2 and "1 file(s) the parser cannot read" in p.stderr, (p.returncode, p.stdout, p.stderr))
top = folder({"a.css": ".a { b: c }\n"})
p = run(top, css(Q), ["a.css"])
check("a clean stylesheet exits 0", p.returncode == 0 and p.stdout.strip() == "[]", (p.returncode, p.stdout, p.stderr))

# -- read limits: the same as the other engines'; a sourceMappingURL reads nothing -------------------------------------
top = folder({"a.css": "@variant a, b {}\n/*# sourceMappingURL=a.css.map */\n", "a.css.map": "{not json",
              "b.css": "@variant a, b {}\n/*# sourceMappingURL=data:application/json;base64,bm90IGpzb24= */\n",
              "c.css": "@variant a, b {}\n/*# sourceMappingURL=../../../../../../etc/hosts */\n/*# sourceMappingURL=/etc/hosts */\n",
              "d.css": "@variant a, b {}\n/*# sourceMappingURL=d.css.map */\n", "d.css.map": ""})
os.mkfifo(os.path.join(top, "d.css.map.fifo"))
os.remove(os.path.join(top, "d.css.map"))
os.symlink("d.css.map.fifo", os.path.join(top, "d.css.map"))
t0 = time.time()
p = run(top, css(Q), ["a.css", "b.css", "c.css", "d.css"])
check("sourceMappingURL: a comment pointing at a file or an inline map reads nothing (not even a pipe)",
      p.returncode == 1 and [r[1] for r in found(p)] == [1, 1, 1, 1] and time.time() - t0 < 20, (p.returncode, p.stdout, p.stderr))
top = folder({".hidden.css": "@variant a, b {}\n", ".d/e.css": "@variant a, b {}\n", "big.css": "@variant a, b {}\n" + "/* " + "x" * (5 * 1024 * 1024) + " */\n"})
p = run(top, css(Q), [".hidden.css", ".d/e.css"])
check("a dotfile and a dot folder are not read", p.returncode == 0 and p.stdout.strip() == "[]", (p.returncode, p.stdout, p.stderr))
p = run(top, css(Q), ["big.css"])
check("a stylesheet over 5 MB is unparsable, exit 2", p.returncode == 2 and "cannot read" in p.stderr and "[" not in p.stdout, (p.returncode, p.stdout[:100], p.stderr))
outside = tempfile.mkdtemp(dir=TMP)
open(os.path.join(outside, "o.css"), "w").write("@variant a, b {}\n")
top = folder({"a.css": ".a { b: c }\n"})
os.symlink(os.path.join(outside, "o.css"), os.path.join(top, "link.css"))
p = run(top, css(Q), ["link.css"])
check("a link out of the folder is not read", p.returncode == 0 and p.stdout.strip() == "[]", (p.returncode, p.stdout, p.stderr))

# -- limits: capped under a low budget, never a timeout ----------------------------------------------------------------
N = 100000
top = folder({"a.css": "".join("@variant v%d { a: b }\n" % (i % 3) for i in range(N))})
t0 = time.time()
p = run(top, css(at("variant", repeats_sibling=True)), ["a.css"], limit=5000)
check("limits: 100,000 sibling @variant blocks end as capped under a low budget", p.returncode == 2 and p.stderr.startswith("capped") and time.time() - t0 < 30,
      (p.returncode, p.stderr, time.time() - t0))
t0 = time.time()
p = run(top, css(at("variant", repeats_sibling=True)), ["a.css"])
check("limits: the same stylesheet under the full budget finishes", p.returncode in (0, 1) and time.time() - t0 < 60, (p.returncode, p.stderr[:200], time.time() - t0))
top = folder({"a.vue": "<style></style>\n" * N})
t0 = time.time()
p = run(top, css(Q), ["a.vue"], limit=5000)
check("limits: 100,000 style blocks end as capped under a low budget", p.returncode == 2 and p.stderr.startswith("capped") and time.time() - t0 < 30,
      (p.returncode, p.stderr, time.time() - t0))
top = folder({"a.vue": "<style>\n" * N})
t0 = time.time()
p = run(top, css(Q), ["a.vue"])
check("limits: 100,000 style tags with no closing tag are read in one pass", p.returncode == 0 and time.time() - t0 < 30, (p.returncode, p.stderr[:200], time.time() - t0))
top = folder({"a.css": "".join("@media a { " for _ in range(5000)) + "@variant a, b { c: d }" + "}" * 5000})
t0 = time.time()
p = run(top, css(at("variant", has_comma=True, enclosing=("media", True))), ["a.css"])
check("limits: 5,000 nested at-rules are read", p.returncode in (0, 1) and time.time() - t0 < 30, (p.returncode, p.stderr[:200], time.time() - t0))
top = folder({"a.css": "".join("@a%d { " % i for i in range(60000)) + "@variant a, b { c: d }" + "}" * 60000})
t0 = time.time()
p = run(top, css(at("variant", has_comma=True)), ["a.css"])
check("limits: 60,000 nested at-rules end as a finding or an error, never a crash of the engine",
      p.returncode in (1, 2) and "RangeError" not in p.stderr and time.time() - t0 < 60, (p.returncode, p.stderr[:200], time.time() - t0))
top = folder({"a.css": "".join("@variant a, b { c: d }\n" for _ in range(2000))})
p = run(top, css(at("variant", has_comma=True, enclosing=("media", False), repeats_sibling=True)), ["a.css"], limit=100000)
check("limits: a rule's work is charged to the budget", p.returncode in (0, 1, 2), (p.returncode, p.stderr[:200]))

# -- end to end: pack-checks.py runs an engine 6 check and routes the files to the engine --------------------------------
CHECKS = os.path.join(SCRIPTS, "pack-checks.py")


def sh(*argv):
    return subprocess.run(argv, capture_output=True, text=True, check=True, env=dict(ENV, GIT_CONFIG_NOSYSTEM="1")).stdout


def git(top, *args):
    return sh("git", "-C", top, "-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false", *args)


def repo(base, changed):
    """A checkout holding `base` on main (pushed), then `changed` committed on a branch: the push's files."""
    top = os.path.realpath(tempfile.mkdtemp(dir=TMP))
    sh("git", "init", "-q", "--bare", "-b", "main", top + ".git")
    sh("git", "init", "-q", "-b", "main", top)
    for files in (base, changed):
        for rel, text in files.items():
            os.makedirs(os.path.dirname(os.path.join(top, rel)), exist_ok=True)
            with open(os.path.join(top, rel), "w") as f:
                f.write(text)
        git(top, "add", "-A")
        git(top, "commit", "-q", "-m", "c", "--allow-empty")
        if files is base:
            git(top, "remote", "add", "origin", top + ".git")
            git(top, "push", "-q", "-u", "origin", "main")
            git(top, "checkout", "-q", "-b", "feat")
    return top


def checks(top, cs):
    payload = {"top": top, "session_top": top, "checks": cs, "budget": 60}
    p = subprocess.run([sys.executable, "-I", CHECKS], input=json.dumps(payload), capture_output=True, text=True, env=ENV, cwd=top, timeout=120)
    try:
        return json.loads(p.stdout)
    except ValueError:
        return {"error": p.stdout + p.stderr}


def pattern_check(rule, check_id="css-check"):
    return {"pack": "pk", "check_id": check_id, "kind": "pattern", "engine": rule["engine"], "rule": rule, "result": "exit_code", "folders": ["web"]}


top = repo({"web/package.json": "{}", "web/old.css": "@variant a, b { c: d }\n"},
           {"web/a.css": "\n@variant a, b { c: d }\n", "web/b.scss": ".a { @variant c, d { e: f } }\n", "web/c.less": "@theme: blue;\n",
            "web/d.vue": "<template/>\n<style>\n\n@variant a, b {}\n</style>\n", "web/e.js": "variant();\n", "web/f.css": ".a { b: c }\n"})
out = checks(top, [pattern_check(css(Q)), pattern_check(css(Q, exts=(".css",)), "only-css"), pattern_check(css(Q, engine=5), "engine-5"),
                   pattern_check({"engine": 6, "language": "js", "files": {"extensions": [".js"]}, "report": {"node": at("a")}}, "js-6")])
by = {r["check_id"]: r for r in out.get("results", [])}
lines_of = lambda r: sorted((f["file"], f["line"]) for f in r.get("findings", []))  # noqa: E731
check("pack-checks.py runs an engine 6 check on the css, scss and vue files of the push", "css-check" in by
      and lines_of(by["css-check"]) == [("web/a.css", 2), ("web/b.scss", 1), ("web/d.vue", 4)], out)
check("pack-checks.py gives a check only the extensions its rule lists", "only-css" in by and lines_of(by["only-css"]) == [("web/a.css", 2)], out)
check("pack-checks.py runs nothing of a css rule below engine 6 or an engine 6 rule on js",
      "engine-5" not in by and "js-6" not in by and "not_run" in out.get("notes", []), out)

# ======================================================================================================================
# Tailwind's four stylesheet checks as data (DR-0466.D1): each rule beside its script, on the bench cases copied to
# tests/fixtures/stylesheets from the server's pack-tailwind4 bench (copied only: the bench is not run here)
# ======================================================================================================================
BENCH = os.path.join(ROOT, "tests", "fixtures", "stylesheets")
PACK = os.path.join(SCRIPTS, "pack-checks")
TAILWIND = ["tailwindcss"] + ["tailwindcss/" + sub + ext for sub in ("theme", "preflight", "utilities", "index") for ext in ("", ".css")]
IS_TAILWIND = {"has": at("import", modules={"some": TAILWIND})}
ISOLATED = {"any": [{"name": {"suffix": ".vue"}}, {"name": {"suffix": ".module.css", "ignore_case": True}}]}
REFERENCED = {"any": [at("reference"), at("import", names={"some": ["reference"]})]}
FEATURES = {"any": [at("apply", "tailwind", "theme", "variant", "custom-variant", "utility", "reference"),
                    at("import", modules={"some": TAILWIND})]}
ALL = (".css", ".scss", ".less", ".vue")
DATA = {
    # the script reports the --animate-* declaration, the rule the @keyframes it names (the one documented difference)
    "tailwind-keyframes-in-theme": css(at("keyframes", animated=True, enclosing=("theme", False)), where=[IS_TAILWIND], exts=ALL),
    "tailwind-variant-comma-list": css(at("variant", repeats_sibling=True), exts=ALL),
    "tailwind-isolated-styles-reference": css(at("apply", "variant"), where=[ISOLATED, {"lang": ["css", "postcss", "pcss"]},
                                                                          {"lacks": REFERENCED}], exts=(".css", ".vue"), once=True),
    "tailwind-no-preprocessor": css(FEATURES, where=[{"lang": ["scss", "less"]}], exts=(".scss", ".less", ".vue"), once=True),
}
BENCH_FILES = sorted(os.path.join(d, f) for d in os.listdir(BENCH) for f in os.listdir(os.path.join(BENCH, d)))
check("the bench holds its 48 files, a bad and a good one per case", len(BENCH_FILES) == 48
      and all(os.path.basename(f).split(".")[0] in ("bad", "good") for f in BENCH_FILES), BENCH_FILES)
BENCH_TOP = folder({f: open(os.path.join(BENCH, f), encoding="utf-8").read() for f in BENCH_FILES})


def script_found(name, top, files):
    p = subprocess.run(["node", os.path.join(PACK, name + ".mjs"), "--"] + list(files), cwd=top, capture_output=True, text=True,
                       env=ENV, timeout=120)
    out = json.loads(p.stdout) if p.stdout.strip() else []
    return p.returncode, sorted((os.path.relpath(r["filePath"], top), m["line"]) for r in out for m in r["messages"])


def keyframes_line(text):
    """The line of the @keyframes an --animate-* declaration of the script's finding names."""
    return next(i + 1 for i, l in enumerate(text.split("\n")) if l.startswith("@keyframes"))


for name, rule in DATA.items():
    check("%s: the rule is valid" % name, pc.pattern_ok(rule), rule)
    code, theirs = script_found(name, BENCH_TOP, BENCH_FILES)
    p = run(BENCH_TOP, rule, BENCH_FILES)
    ours = found(p) if p.returncode in (0, 1) else ("exit %d" % p.returncode, p.stderr)
    want = theirs
    if name == "tailwind-keyframes-in-theme":
        want = [(f, keyframes_line(open(os.path.join(BENCH, f), encoding="utf-8").read())) for f, _ in theirs]
    bad = [f for f, _ in theirs]
    check("%s: the script reports bad files only, at least one" % name, code == 1 and bad
          and all(os.path.basename(f).startswith("bad.") for f in bad), (code, theirs))
    check("%s: the rule reports the script's files, at its lines, on the 48 bench files" % name,
          ours == want and p.returncode == 1, "rule %s, script %s, want %s %s" % (ours, theirs, want, p.stderr))
    check("%s: every good file is clean in both" % name, not [f for f, _ in theirs + (ours if isinstance(ours, list) else [])
                                                              if os.path.basename(f).startswith("good.")], (theirs, ours))

# -- a Tailwind import, by exact name -----------------------------------------------------------------------------------
KEYFRAMES = "@theme { --animate-spin: spin 1s; }\n@keyframes spin { to { a: b } }\n"
rule = DATA["tailwind-keyframes-in-theme"]
for module in TAILWIND:
    reports("a sheet importing %s is a Tailwind sheet" % module, {"a.css": '@import "%s";\n%s' % (module, KEYFRAMES)}, rule, lined(3))
for module in ("tailwindcss/other", "tailwindcss/theme.scss", "tailwindcss-x", "tailwind", "@tailwindcss/vite", "tailwindcss/"):
    reports("a sheet importing %s is not one" % module, {"a.css": '@import "%s";\n%s' % (module, KEYFRAMES)}, rule, [])
reports("url() imports of Tailwind count", {"a.css": '@import url("tailwindcss/theme.css");\n' + KEYFRAMES}, rule, lined(3))
reports("a sheet with no import is not one", {"a.css": KEYFRAMES}, rule, [])

# -- the four checks on .vue files: several blocks, a block's lang, CRLF ---------------------------------------------------
ISO, PRE = DATA["tailwind-isolated-styles-reference"], DATA["tailwind-no-preprocessor"]
reports("isolated: a .vue file's block without @reference is found, the block with it is not",
        {"a.vue": '<template/>\r\n<style>\r\n@reference "x.css";\r\n.a { @apply b; }\r\n</style>\r\n<style scoped>\r\n.c { @apply d; }\r\n</style>\r\n'},
        ISO, lined(7, file="a.vue"))
reports("isolated: @import ... reference counts as a reference", {"a.vue": '<style>\n@import "x.css" reference;\n.a { @apply b; }\n</style>\n'}, ISO, [])
reports("isolated: a .module.css file needs one, a plain .css file does not",
        {"a.module.css": ".a { @apply b; }\n", "b.css": ".a { @apply b; }\n"}, ISO, lined(1, file="a.module.css"))
reports("isolated: a scss block is no-preprocessor's, not isolated's", {"a.vue": '<style lang="scss">\n.a { @apply b; }\n</style>\n'}, ISO, [])
reports("no-preprocessor: a .vue scss block importing Tailwind is found, its css block is not",
        {"a.vue": '<style>\n@import "tailwindcss";\n</style>\n<style lang="scss">\n\n@import "tailwindcss";\n</style>\n'
                  '<style lang="less">\n@import (reference) "tailwindcss";\n</style>\n'},
        PRE, lined(6, 9, file="a.vue"))

# -- a hostile stylesheet costs linear time and hides nothing else (security review, DR-0466.D1) --------------------------
reports("a .vue block whose lang is an Object property name is skipped, the file's other blocks read",
        {"a.vue": '<style lang="constructor">a{}</style>\n<style lang="__proto__">a{}</style>\n<style>\n@variant a, b { c: d }\n</style>\n'},
        css(Q), lined(4, file="a.vue"))
reports("url( then CRLF before the quoted module", {"a.css": '@import url(\r\n"tailwindcss");\n' + KEYFRAMES}, rule, lined(4))
SCSS_CAP = 128 * 1024
r = node(r"""
import(process.argv[1]).then(({ sheets, MAX_SCSS }) => {
const t0 = Date.now();
const big = sheets("a.vue", '<style lang="x">a{}</style>'.repeat(200000), () => {});
const many = sheets("a.vue", "<style>a{}</style>".repeat(80000), () => {});
const parens = sheets("a.scss", "a{b:" + "(".repeat(5e6), () => {});
const atCap = sheets("a.scss", "a{}" + " ".repeat(MAX_SCSS - 3), () => {});
console.log(JSON.stringify([MAX_SCSS, big.length, many.length, parens, atCap.length, Date.now() - t0 < 5000]));
});
""", os.path.join(PACK, "stylesheets.mjs"))
check("a 5 MB .vue file of style tags and a 5 MB scss of open parentheses take under 5 seconds; an scss sheet over 128 KB "
      "is unparsed, one at 128 KB read", r.returncode == 0 and json.loads(r.stdout) == [SCSS_CAP, 0, 80000, None, 1, True],
      r.stdout + r.stderr)

# -- fuzz: random stylesheets and rules, and no word of the stylesheet on stdout or stderr -------------------------------
import random

rng = random.Random(466)
WORDS = ["zq%dx%s" % (i, "".join(rng.choice("abcdefghjkmnpqrstuvwy") for _ in range(6))) for i in range(60)]
AT_NAMES = ["theme", "keyframes", "variant", "import", "use", "reference", "media", "layer", "utility", "apply", "supports"]
SPECIALS = ["{", "}", ";", ",", '"', "'", "(", ")", "[", "]", "/*", "*/", "\\", "<style>", "</style>", "@", "url(", "\n", "//"]


def word():
    return rng.choice(WORDS)


def piece(depth):
    kind = rng.randrange(9)
    if kind == 0 or depth > 3:
        return "  %s: %s %s;\n" % ("--animate-" + word() if rng.random() < .4 else word(), word(), word())
    if kind == 1:
        return "/* %s */\n" % word()
    if kind == 2:
        return "@import %s;\n" % rng.choice(['"tailwindcss"', 'url("%s")' % word(), '"tailwindcss/theme.css" layer(%s)' % word(), '"%s" %s' % (word(), word())])
    if kind == 3:
        return rng.choice(SPECIALS) + word() + "\n"
    if kind == 4:
        return "@%s %s%s;\n" % (rng.choice(AT_NAMES), word(), rng.choice(["", ", " + word(), " (" + word() + ")"]))
    body = "".join(piece(depth + 1) for _ in range(rng.randrange(4)))
    if kind == 5:
        return ".%s %s{\n%s}\n" % (word(), word(), body)
    head = "@%s %s%s" % (rng.choice(AT_NAMES), word(), rng.choice(["", ", " + word(), " " + word()]))
    return "%s {\n%s}\n" % (head, body)


def stylesheet():
    text = "".join(piece(0) for _ in range(rng.randrange(1, 14)))
    if rng.random() < .3:
        text = text[:rng.randrange(len(text) + 1)]
    if rng.random() < .3:
        text += rng.choice(SPECIALS) + word()
    return text


def names(n=3):
    return rng.sample(AT_NAMES, rng.randrange(1, n + 1))


def fact():
    pick = rng.randrange(5)
    if pick == 0:
        return {"has_comma": rng.random() < .5}
    if pick == 1:
        return {"names": {rng.choice(["some", "none"]): [word(), "reference"]}}
    if pick == 2:
        return {"modules": {rng.choice(["some", "none"]): rng.sample(TAILWIND + [word()], 3)}}
    if pick == 3:
        return {"animated": rng.random() < .5}
    return {"repeats_sibling": rng.random() < .5}


def query(depth=0):
    if depth < 2 and rng.random() < .2:
        return {"any": [query(depth + 1), query(depth + 1)]}
    a = {"name": names()}
    if rng.random() < .4:
        a["enclosing"] = {"name": names(), "present": rng.random() < .5}
    if rng.random() < .7:
        a["facts"] = fact()
    return {"at": a}


def predicate(depth=0):
    pick = rng.randrange(8 if depth < 2 else 5)
    if pick == 0:
        return {"name": "a.css"}
    if pick == 1:
        return {"segment": "web"}
    if pick == 2:
        return {"lang": ["css", "scss"]}
    if pick == 3:
        return {"has": query()}
    if pick == 4:
        return {"lacks": query()}
    if pick == 5:
        return {"not": predicate(depth + 1)}
    return {rng.choice(["all", "any"]): [predicate(depth + 1), predicate(depth + 1)]}


def random_rule():
    r = {"engine": 6, "language": "css", "files": {"extensions": [".css", ".scss", ".less", ".vue"]}, "report": {"node": query()}}
    if rng.random() < .5:
        r["where"] = [predicate() for _ in range(rng.randrange(1, 3))]
    if rng.random() < .3:
        r["report"]["once"] = True
    return r


leaks = []
unsafe = []
runs = valid_rules = findings = 0
for i in range(150):
    sheets = {"a.css": stylesheet(), "web/b.scss": stylesheet(), "c.less": stylesheet(),
              "d.vue": "<template/>\n<style%s>\n%s</style>\n" % (rng.choice(["", ' lang="scss"', ' lang="stylus"']), stylesheet())}
    rule = random_rule()
    if not pc.pattern_ok(rule):
        continue
    valid_rules += 1
    p = run(folder(sheets), rule, list(sheets))
    runs += 1
    if p.returncode not in (0, 1, 2):
        unsafe.append((i, p.returncode, p.stderr[:200]))
        continue
    seen = p.stdout + "\n" + p.stderr
    texts = " ".join(sheets.values())
    leaks += [(i, w) for w in WORDS if w in seen and w in texts]
    if p.stdout.strip():
        try:
            out = json.loads(p.stdout)
        except ValueError:
            unsafe.append((i, "stdout is not JSON", p.stdout[:200]))
            continue
        for r_ in out:
            for m in r_["messages"]:
                findings += 1
                if sorted(m) != ["line", "ruleId", "severity"] or m["ruleId"] != "x":
                    unsafe.append((i, "a finding with more than id, file and line", m))
            if set(r_) != {"filePath", "messages"} or os.path.relpath(r_["filePath"], TMP).startswith(".."):
                unsafe.append((i, "a result with more than a file", sorted(r_)))
check("fuzz: %d random stylesheets and rules ran (%d valid, %d findings)" % (runs, valid_rules, findings), runs >= 100 and findings > 0,
      (runs, valid_rules, findings))
check("fuzz: no word of a stylesheet is on stdout or stderr", not leaks, leaks[:5])
check("fuzz: every run exits 0, 1 or 2 and every finding is an id, a file and a line", not unsafe, unsafe[:5])

print()
if failed:
    print("FAILED: " + ", ".join(failed))
    sys.exit(1)
print("all ok")
