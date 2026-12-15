#!/usr/bin/env python3
"""The vendored stylesheet parsers (plugins/ergana/scripts/pack-checks/vendor/stylesheet-parsers.cjs, built from
scripts/stylesheet-parsers): the bundle is the one the README documents, loads only `path` and `url`, holds no `eval` or
`new Function`, and reads large stylesheets in linear time, with a real `node`:

    python3 tests/stylesheets.test.py
"""
import hashlib
import os
import re
import subprocess
import sys

sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VENDOR = os.path.join(ROOT, "plugins", "ergana", "scripts", "pack-checks", "vendor")
BUNDLE = os.path.join(VENDOR, "stylesheet-parsers.cjs")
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

print()
if failed:
    print("FAILED: " + ", ".join(failed))
    sys.exit(1)
print("all ok")
