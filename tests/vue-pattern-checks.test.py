#!/usr/bin/env python3
"""The vue language of the rule packs' pattern checks (engine 8, DR-0459.D1): .vue single-file components and .html
in-DOM templates read by pack-checks/vue.mjs (the vendored @vue/compiler-dom and Babel), run by pack-checks.py with a
real `node` and git:

    python3 tests/vue-pattern-checks.test.py

Each block finds its bad case at its line and passes its good twin; a rule outside the grammar runs nothing; what is
read stays inside the folder and its limits, a limit hit is an error; no string matcher ever sees a value, a comment
or a string, and no output ever carries what matched.
"""
import hashlib
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "plugins", "ergana", "scripts")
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


def pattern(rule, check_id="v-check", engine=8):
    return {"pack": "pk", "check_id": check_id, "kind": "pattern", "engine": engine, "rule": rule, "result": "exit_code",
            "folders": ["web"]}


def results(top, checks, budget=60):
    payload = {"top": top, "session_top": top, "checks": checks, "budget": budget}
    p = subprocess.run([sys.executable, "-I", CHECKS], input=json.dumps(payload), capture_output=True, text=True,
                       env=ENV, cwd=top, timeout=budget + 60)
    try:
        out = json.loads(p.stdout)
    except ValueError:
        out = {"error": p.stdout + p.stderr}
    return out, {r["check_id"]: r for r in out.get("results", [])}


def engine(folder, rule, files, env=None):
    e = dict(ENV)
    e.update(env or {})
    return subprocess.run(["node", ENGINE, "--"] + files, cwd=folder, input=json.dumps({"check_id": "x", "rule": rule}),
                          capture_output=True, text=True, env=e, timeout=120)


def vue(node, extensions=(".vue",), where=None, engine_=8, **report):
    rule = {"engine": engine_, "language": "vue", "files": {"extensions": list(extensions)}, "report": dict(report, node=node)}
    if where is not None:
        rule["where"] = where
    return rule


def lines(result):
    return sorted((f["file"], f["line"]) for f in result.get("findings", []))


WEB = {"web/package.json": "{}"}
UPPER = {"any": [{"contains": c} for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"]}

# -- 0 the vendored parser ----------------------------------------------------------------------------------------------
with open(os.path.join(SCRIPTS, "pack-checks", "vendor", "vue-compiler-dom.mjs"), "rb") as f:
    check("vendored parser: vue-compiler-dom.mjs is @vue/compiler-dom 3.5.47's dist/compiler-dom.esm-browser.js",
          hashlib.sha256(f.read()).hexdigest() == "ef1494ca873dbce195f8919164a532b8fcf383feee44bbe0c381c29e919f5017")

# -- 1 the vue pack's blocks: each finds its bad case at its line, its good twin passes ---------------------------------
SELF_CLOSING = vue({"jsx": {"tag": {"any": [{"contains": "-"}, {"capitalized": True}]}, "self_closing": True}}, (".html",))
CASING = vue({"jsx": {"tag": {"capitalized": True}}}, (".html",))
PROPS = vue({"attr": {"tag": {"contains": "-"}, "name": UPPER}}, (".html",))
SCOPED = vue({"selector": {"element": {"not": {"in": ["html", "body"]}}, "scoped": True}})
PARENT = vue({"identifier": {"name": {"equals": "$parent"}}})
cases = {
    "web/index.html": '<!doctype html>\n<html><body>\n<div id="app">\n  <my-comp greeting-text="hi" />\n'
                      '  <MyComp></MyComp>\n  <my-comp :greetingText="x"></my-comp>\n  <br/><img src="a.png" />\n'
                      '</div>\n</body></html>\n',
    "web/ok.html": '<!doctype html>\n<html><body>\n<div id="app">\n  <my-comp greeting-text="hi"></my-comp>\n'
                   '  <input disabled>\n</div>\n</body></html>\n',
    "web/Bad.vue": '<template>\n  <div @click="$parent.close()">\n    {{ $parent.title }}\n  </div>\n</template>\n'
                   '<script>\nexport default { mounted() { this.$parent.x = 1 } }\n</script>\n'
                   '<style scoped lang="scss">\n.a {\n  p { color: red }\n  &:hover { color: blue }\n}\n'
                   'nav a, .b > span:not(.x) { color: red }\n</style>\n',
    "web/Good.vue": '<template>\n  <MyComp/>\n  <div :title="parent" @click="emit(\'close\')">{{ title }}</div>\n'
                    '</template>\n<script setup lang="ts">\nconst id = <T,>(x: T): T => x\n</script>\n'
                    '<style scoped>\n.a .b, .c:hover > .d { color: red }\n.c :deep(button) {}\n'
                    '@keyframes spin { from { opacity: 0 } to { opacity: 1 } }\n@media (min-width: 1px) { .e {} }\n'
                    'html, body { margin: 0 }\n</style>\n<style>\nli { color: red }\n</style>\n',
}
top = repo(WEB, cases)
out, by = results(top, [pattern(SELF_CLOSING, "self"), pattern(CASING, "casing"), pattern(PROPS, "props"),
                        pattern(SCOPED, "scoped"), pattern(PARENT, "parent")])
check("jsx self_closing: a self-closed component in an in-DOM template is found; closed ones and void elements are not",
      lines(by.get("self", {})) == [("web/index.html", 4)], out)
check("jsx tag: a PascalCase component in an in-DOM template is found; kebab-case passes",
      lines(by.get("casing", {})) == [("web/index.html", 5)], out)
check("attr with tag: a camelCase prop on a component (:greetingText) is found; greeting-text passes",
      lines(by.get("props", {})) == [("web/index.html", 6)], out)
check("selector scoped: p nested in SCSS and nav, a, span are found; classes, :deep(), keyframes, an unscoped style "
      "and an excluded name are not", lines(by.get("scoped", {})) == [("web/Bad.vue", 11), ("web/Bad.vue", 14),
                                                                      ("web/Bad.vue", 14), ("web/Bad.vue", 14)], out)
check("identifier: $parent in an event handler, an interpolation and the script is found; a prop named parent is not",
      lines(by.get("parent", {})) == [("web/Bad.vue", 2), ("web/Bad.vue", 3), ("web/Bad.vue", 7)], out)
check("a finding carries the check's id, file and line, and nothing else", by.get("casing", {}).get("findings")
      == [{"rule_id": "casing", "message": "", "file": "web/index.html", "line": 5}], out)

# script blocks: imports, calls; template elements by their import; children; spreads; directives as attributes
SCRIPT = vue({"any": [{"call": {"callee": {"equals": "useStore"}}}, {"import": {"from": {"equals": "vuex"}}}]})
TAGIMPORT = vue({"jsx": {"tag_import": {"from": {"suffix": ".vue"}, "name": {"equals": "default"}}, "spread": False}})
CHILD = vue({"child": {"value": "function"}})
DIRECTIVE = vue({"attr": {"name": {"in": ["v-on:click", "v-html", "v-slot:default", "v-for"]}}})
cases = {
    "web/S.vue": '<script setup lang="ts">\nimport { useStore } from "vuex"\nconst s = useStore()\n</script>\n'
                 '<template>\n  <Card v-bind="attrs" />\n  <Card />\n  <p>{{ (v) => v }}</p>\n'
                 '  <b @click="go" v-html="h" #default="{ x }" v-for="i in list" />\n</template>\n'
                 '<script>\nimport Card from "./Card.vue"\nfunction helper() {}\n</script>\n',
    "web/T.vue": '<template><card /><p>{{ value }}</p><b @mouseover="go" /></template>\n',
}
top = repo(WEB, cases)
out, by = results(top, [pattern(SCRIPT, "script"), pattern(TAGIMPORT, "tag"), pattern(CHILD, "child"),
                        pattern(DIRECTIVE, "dir")])
check("call and import in a script setup block, at their lines", lines(by.get("script", {}))
      == [("web/S.vue", 2), ("web/S.vue", 3)], out)
check("jsx tag_import: a component imported from a .vue file, without a spread (v-bind=o is one)",
      lines(by.get("tag", {})) == [("web/S.vue", 7)], out)
check("child: an interpolation holding a function", lines(by.get("child", {}))
      == [("web/S.vue", 8)], out)
check("directives as attributes: @click, v-html, #default and v-for are found once each, @mouseover is not",
      lines(by.get("dir", {})) == [("web/S.vue", 9)] * 4, out)

# a SCSS // comment holding /* hides nothing after it
top = repo(WEB, {"web/C.vue": '<style scoped lang="scss">\n// matches src/*.vue\np { color: red }\n</style>\n'})
out, by = results(top, [pattern(SCOPED, "scoped")])
check("selector: a // comment holding /* does not hide the rules after it", lines(by.get("scoped", {}))
      == [("web/C.vue", 3)], out)

# the code reviews' cases: url(//...) in SCSS hides nothing; a blank expression is no function; a server template's
# else/endif are no attributes; findings come in the file's order; a script's directive is seen
top = repo(WEB, {
    "web/U.vue": '<template><b/></template>\n<style scoped lang="scss">\n@import url(//fonts.example.com/css);\n'
                 '.a { color: red }\np { margin: 0 }\n</style>\n',
    "web/E.vue": '<template>\n  <div :x="" @click=" " @keyup="/* noop */">{{ }}</div>\n  <i @click="a++; b()" />\n</template>\n',
    "web/k.html": '<div {% if a %}disabled{% else %}hidden{% endif %} id="x"></div>\n',
    "web/O.vue": '<template>\n  <Foo/>\n</template>\n<script>\n"use client"\nimport Foo from "./Foo.vue"\n</script>\n'})
FUNCTION = vue({"any": [{"child": {"value": "function"}}, {"attr": {"value": "function"}}]})
JINJA = vue({"attr": {"name": {"in": ["else", "endif", "hidden", "if", "a"]}}}, (".html",))
FIRST = vue({"any": [{"jsx": {"tag": {"equals": "Foo"}}}, {"identifier": {"name": {"equals": "Foo"}}}]}, once=True)
DIRECTIVE_VUE = vue({"directive": {"equals": "use client"}})
out, by = results(top, [pattern(SCOPED, "url"), pattern(FUNCTION, "fn"), pattern(JINJA, "jinja"), pattern(FIRST, "first"),
                        pattern(DIRECTIVE_VUE, "directive")])
check("selector: an unquoted url(//...) in SCSS is no comment, the rules after it are read", lines(by.get("url", {}))
      == [("web/U.vue", 5)], out)
check("expressions: blank or comment-only ones are empty, not functions; a handler's statements are one",
      lines(by.get("fn", {})) == [("web/E.vue", 3)], out)
check("a server template's {% else %} and {% endif %} among attributes are no attributes",
      by.get("jinja", {}).get("outcome") == "passed", out)
check("once: the first match in the file's order (the template's tag before the script's import)",
      lines(by.get("first", {})) == [("web/O.vue", 2)], out)
check("directive: a script block's directive is the program's", lines(by.get("directive", {})) == [("web/O.vue", 5)], out)

# a JavaScript rule never reads a .vue or .html sibling, even through pairs
PAIRS_HTML = {"engine": 1, "language": "js", "files": {"extensions": [".tsx"]}, "report": {
    "node": {"jsx": {"tag": {"equals": "Nav"}}}, "pairs": {"dirs": ["parent_children"], "name": {"suffix": ".html"},
                                                            "segment": {"equals": "app"}, "unless_ancestor": {"name": {"equals": "none.tsx"}}}}}
top = repo(dict(WEB, **{"web/app/a/x.html": "<Nav></Nav>\n"}), {"web/app/b/page.tsx": "export default () => <Nav></Nav>\n"})
out, by = results(top, [pattern(PAIRS_HTML, "pairs", engine=1)])
check("a js rule's pairs never reads an .html sibling as Vue", by.get("pairs", {}).get("outcome") == "passed", out)

# nested interpolations are read in one pass (a file of 100 KB in well under the budget)
deep = "<template><b/></template>\n<style lang=\"scss\">\n.a { b: " + "#{" * 50000 + "x" + "}" * 50000 + " }\n</style>\n"
top = repo(WEB, {"web/I.vue": deep})
start = __import__("time").time()
p = engine(os.path.join(top, "web"), SCOPED, ["I.vue"])
check("nested interpolations: one pass (100 KB in under 5 s)", p.returncode == 0 and __import__("time").time() - start < 5,
      (p.returncode, p.stderr[-200:]))

# -- 2 what a template holds that is not Vue, or not readable, is never an error --------------------------------------
NOTHING = vue({"identifier": {"name": {"equals": "neverThere"}}}, (".vue", ".html"))
cases = {
    "web/jinja.html": "<html><body>{{ user.name|title }}{% if x %}<p>{{ x }}</p>{% endif %}\n"
                      "<script>var a = {{ data|tojson }};</script></body></html>\n",
    "web/angular.html": '<input #name (click)="go()" [value]="v" *ngIf="ok">\n<my-x></my-x>\n',
    "web/entities.vue": '<template><b :title="a &amp;&amp; b" :x="&quot;q&quot;">&nbsp;&lt;</b></template>\n',
    "web/broken-template.vue": '<template><div><p></template>\n<style>.a { p {</style>\n',
    "web/src.vue": '<template src="./t.html"></template>\n<script src="../../outside.js"></script>\n'
                   '<style src="./s.css" scoped></style>\n',
    "web/pug.vue": '<template lang="pug">\ndiv(a)\n</template>\n<style lang="stylus">\np\n  color red\n</style>\n',
}
top = repo(WEB, cases)
out, by = results(top, [pattern(NOTHING, "nothing")])
check("a Jinja and an Angular .html, entities, a broken template, src blocks, pug and stylus: read, passed, no error",
      by.get("nothing", {}).get("outcome") == "passed", out)
top = repo(WEB, {"web/bad-script.vue": "<template><p/></template>\n<script>\nconst = ;\nfunction (\n</script>\n"})
out, by = results(top, [pattern(NOTHING, "nothing")])
check("a .vue whose script the parser cannot read, with no finding, is an error, never a pass",
      by.get("nothing", {}).get("outcome") == "error", out)

# -- 3 abuse: outside the grammar, nothing runs ------------------------------------------------------------------------
GOOD = pattern(PARENT, "good")
bad_rules = {
    "a vue rule of engine 1": dict(PARENT, engine=1),
    "engine 3": dict(PARENT, engine=3),
    "selector on js": {"engine": 2, "language": "js", "files": {"extensions": [".tsx"]},
                       "report": {"node": {"selector": {"element": {"equals": "p"}}}}},
    "self_closing on js": {"engine": 2, "language": "js", "files": {"extensions": [".tsx"]},
                           "report": {"node": {"jsx": {"self_closing": True}}}},
    "a js rule of engine 8": {"engine": 8, "language": "js", "files": {"extensions": [".js"]},
                               "report": {"node": {"jsx": {}}}},
    "a js extension on vue": vue({"jsx": {}}, (".tsx",)),
    "modules on vue": vue({"jsx": {}}, where=[{"modules": {"follow": "imported", "depth": 1, "lacks": {"jsx": {}}}}]),
    "importers on vue": vue({"jsx": {}}, where=[{"importers": {"depth": 1, "reaches": {"name": {"equals": "a"}}}}]),
    "pairs on vue": vue({"jsx": {}}, pairs={"dirs": ["parent"], "name": {"equals": "a"}, "segment": {"equals": "b"},
                                            "unless_ancestor": {"name": {"equals": "c"}}}),
    "an unknown selector field": vue({"selector": {"element": {"equals": "p"}, "value": "x"}}),
    "a selector without element": vue({"selector": {"scoped": True}}),
    "a string as scoped": vue({"selector": {"element": {"equals": "p"}, "scoped": "yes"}}),
    "a regular expression": vue({"selector": {"element": {"regex": "^p"}}}),
    "a string as self_closing": vue({"jsx": {"self_closing": "true"}}),
    "a free identifier on vue": vue({"identifier": {"name": {"equals": "window"}, "free": True}}),
    "local_function_or_import on vue": vue({"attr": {"value": "local_function_or_import"}}),
}
top = repo(WEB, {"web/P.vue": "<script>\nthis.$parent\n</script>\n"})
for why, rule in bad_rules.items():
    out, by = results(top, [pattern(rule, "bad", engine=rule["engine"]), GOOD])
    check("abuse: %s is not run (not_run), the other check still runs" % why, "bad" not in by
          and "not_run" in out.get("notes", []) and by.get("good", {}).get("outcome") == "failed", out)
out, by = results(top, [pattern(PARENT, "bad", engine=1), GOOD])
check("abuse: a check of engine 1 carrying a vue rule is not run", "bad" not in by and "not_run" in out.get("notes", []), out)

# -- 4 what the engine reads: inside the folder, within its limits -----------------------------------------------------
outside = os.path.join(TMP, "outside")
write(os.path.join(outside, "Secret.vue"), "<script>\nthis.$parent\n</script>\n")
top = repo(WEB, {"web/big.vue": "<script>\nthis.$parent\n</script>\n" + "<!-- x -->\n" * (5 * 1024 * 1024 // 10 + 10),
                 "web/.hidden/h.vue": "<script>\nthis.$parent\n</script>\n",
                 "web/.d.vue": "<script>\nthis.$parent\n</script>\n"})
os.symlink(os.path.join(outside, "Secret.vue"), os.path.join(top, "web", "Linked.vue"))
git(top, "add", "-A")
git(top, "commit", "-q", "-m", "link")
out, by = results(top, [pattern(PARENT, "p")])
check("reads: a file over 5 MB, a dot folder, a dotfile and a symlink out of the folder are never read (error, no "
      "finding)", by.get("p", {}).get("outcome") == "error" and not by["p"]["findings"], out)
p = engine(os.path.join(top, "web"), PARENT, ["Linked.vue", "../../outside/Secret.vue"])
check("reads: a pushed path or symlink leading outside the folder is never read", p.returncode == 0
      and json.loads(p.stdout or "null") == [], (p.returncode, p.stdout, p.stderr))
top = repo(WEB, {"web/many.vue": "<template>" + "<i/>" * 3000 + "</template>\n"})
p = engine(os.path.join(top, "web"), vue({"jsx": {"tag": {"equals": "b"}}}), ["many.vue"], env={"ERGANA_PATTERN_LIMITS": "100"})
check("limits: past the node budget the run is an error (exit 2, capped), never a pass", p.returncode == 2
      and "capped" in p.stderr, (p.returncode, p.stderr))
top = repo(WEB, {"web/deep.vue": "<template>" + "<i>" * 20000 + "</i>" * 20000 + "</template>\n",
                 "web/deep.html": "<p>{{ " + "(" * 20000 + "a" + ")" * 20000 + " }}</p>\n"})
for name in ("deep.vue", "deep.html"):
    p = engine(os.path.join(top, "web"), vue({"jsx": {"tag": {"equals": "b"}}}, (".vue", ".html")), [name])
    check("limits: deep nesting (%s) is an error (exit 2), never a pass" % name, p.returncode == 2, (p.returncode, p.stderr[-300:]))

# -- 5 no string matcher sees a value, a comment or a string; no output carries what matched ---------------------------
MARK = "zqx"
PROBES = [vue({"jsx": {"tag": {"contains": MARK}}}, (".vue", ".html")),
          vue({"attr": {"name": {"contains": MARK}}}, (".vue", ".html")),
          vue({"selector": {"element": {"contains": MARK}}}, (".vue", ".html")),
          vue({"identifier": {"name": {"contains": MARK}}}, (".vue", ".html")),
          vue({"call": {"callee": {"contains": MARK}}}, (".vue", ".html")),
          vue({"import": {"from": {"contains": "nope" + MARK}}}, (".vue", ".html"))]
probe = {
    "web/Probe.vue": '<template>\n  <!-- <%s-x/> -->\n  <p title="%s" class="a %s">%s {{ "%s" }}</p>\n</template>\n'
                     '<script>\n// %s()\nconst s = "%s"; const t = `${"%s"}`\n</script>\n'
                     '<style scoped lang="scss">\n/* %s { } */\n// %s { }\n.a { --v: %s; content: "%s { }"; }\n'
                     '.b { --w: { %s: 1 } }\n#{%s} { }\n.c[data-x="%s y"] { }\n.d:not(%s) { }\n</style>\n'
                     % ((MARK,) * 16),
    "web/probe2.vue": '<style scoped lang="scss">\n// see src/*.vue\n@for $i from 1 through 6 { h#{$i} { margin: 0 } }\n'
                      '.x { color: red }\n</style>\n',
    "web/probe3.html": '<button {%% if %s %%}disabled{%% endif %%} {{ %s }}>x</button>\n<a :[\'%s\']="y"></a>\n' % ((MARK,) * 3),
    "web/probe4.html": '{{! %s }}\n{{!-- deploy %s --}}\n<p>{{ our pin is %s }}</p>\n'
                       '<svg><script>const t = "<%s-a>";</script></svg><math><style>a::after{content:"<%s-b>"}</style></math>\n'
                       '<xmp><%s-c></xmp>\n' % ((MARK,) * 6),
    "web/probe5.vue": '<style scoped lang="scss">\n.btn// was: %s\n{ color: red; }\n.card { color: %s\n  p { margin: 0 } }\n'
                      '.f { font: %s { family: x } }\n</style>\n' % ((MARK,) * 3),
    "web/probe.html": '<html><head><title>%s</title><script type="text/x-template"><%s-y/></script></head>\n'
                      '<body><textarea><%s-z/></textarea><p data-a="%s">{{ "%s" }}</p>\n'
                      '<script>var k = "%s";</script><style>/* %s {} */ p[x="%s"] {}</style></body></html>\n' % ((MARK,) * 8),
}
top = repo(WEB, probe)
out, by = results(top, [pattern(r, "probe%d" % i) for i, r in enumerate(PROBES)]
                 + [pattern(vue({"selector": {"element": {"prefix": "h"}}}), "interp")])
check("probe: a selector holding an interpolation (h#{$i}) is no element", by.get("interp", {}).get("outcome")
      == "passed", out)
check("probe: prefix/contains on tag, attribute, selector, identifier, callee and import names never match text of a "
      "value, a comment, a string, a custom property, an interpolation, a dynamic argument or a server template's tag", [by.get("probe%d" % i, {}).get("outcome")
                                                                             for i in range(len(PROBES))] == ["passed"] * len(PROBES), out)

rng = random.Random(459)
PIECES = ['<p title="{m}">{m}</p>', "<{t} {a}=\"{m}\" />", '<{t} :{a}="{m} && x">{{{{ "{m}" }}}}</{t}>',
          "<!-- {m} -->", "<b @click=\"go('{m}')\">x</b>", "<textarea>{m}</textarea>"]
STYLE = [".a {{ --k: {m}; }}", "/* {m} */ p {{ }}", '.b {{ content: "{m}" }}', "nav {{ }}", "[x='{m}'] {{ }}"]
fuzz = dict(WEB)
seeded = []
for i in range(30):
    marks = ["s%dk_%08x" % (i, rng.getrandbits(32)) for _ in range(6)]
    seeded += marks
    tpl = "\n".join(rng.choice(PIECES).format(m=rng.choice(marks), t=rng.choice(["div", "my-comp", "MyComp", "p"]),
                                              a=rng.choice(["title", "fooBar", "data-x"])) for _ in range(12))
    css = "\n".join(rng.choice(STYLE).format(m=rng.choice(marks)) for _ in range(6))
    script = "const a = '%s'\nconst b = `%s`\n// %s\nthis.$parent\n" % tuple(rng.choice(marks) for _ in range(3))
    if i % 2:
        fuzz["web/f%d.vue" % i] = "<template>\n%s\n</template>\n<script>\n%s</script>\n<style scoped>\n%s\n</style>\n" % (tpl, script, css)
    else:
        fuzz["web/f%d.html" % i] = "<html><body>\n%s\n<script>\n%s</script><style>\n%s\n</style></body></html>\n" % (tpl, script, css)
top = repo(WEB, fuzz)
rules = [SELF_CLOSING, CASING, PROPS, SCOPED, PARENT, vue({"jsx": {}}, (".vue", ".html")),
         vue({"attr": {}}, (".vue", ".html")), vue({"selector": {"element": {"prefix": "s"}}}, (".vue", ".html"))]
out, by = results(top, [pattern(r, "f%d" % i) for i, r in enumerate(rules)])
text = json.dumps(out)
found = sum(len(r.get("findings", [])) for r in out.get("results", []))
check("fuzz: 30 files, 8 rules, %d findings: no output carries a seeded value" % found, found > 0
      and not any(m in text for m in seeded), {k: v for k, v in out.items() if k != "results"})

print()
if failed:
    print("FAILED: " + ", ".join(failed))
    sys.exit(1)
print("all ok")
shutil.rmtree(TMP, ignore_errors=True)
