#!/usr/bin/env python3
"""The class-token block of the pattern engine (engine 2, DR-0462.D1, and engine 5's bracketed-value facts, DR-0464.D1):
pack-checks/class-tokens.mjs through
pack-checks/pattern-engine.mjs, and its grammar in pack-checks.py, with a real `node`:

    python3 tests/class-tokens.test.py

Each condition finds its bad fixture and passes its good twin; only class-value positions give tokens; a limit hit is
exit 2 with no finding; every malformed rule runs nothing; no output carries a token of the code (fuzz). The parity
cases run the Tailwind pack's data rules (TAILWIND4_RULES) next to their scripts (pack-checks/tailwind-*.mjs, which
need the folder's `typescript`, installed pinned from tests/fixtures/typescript by tests/npm_fixture.py) on the pack's bench cases (tests/fixtures/class-tokens/<item>/, copied from the
server's bench/tailwind4/cases): the same findings, as (file, line) sets.
"""
import importlib.util
import json
import os
import random
import shutil
import string
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import npm_fixture  # noqa: E402
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "plugins", "ergana", "scripts")
ENGINE = os.path.join(SCRIPTS, "pack-checks", "pattern-engine.mjs")
BENCH = os.path.join(ROOT, "tests", "fixtures", "class-tokens")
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
        print("FAIL %s: %s" % (name, str(detail)[:900]))
        failed.append(name)


def folder(files):
    top = tempfile.mkdtemp(dir=TMP)
    for rel, text in files.items():
        os.makedirs(os.path.dirname(os.path.join(top, rel)), exist_ok=True)
        with open(os.path.join(top, rel), "w") as f:
            f.write(text)
    return top


def rule(node, engine=2):
    return {"engine": engine, "language": "js", "files": {"extensions": [".tsx", ".jsx", ".ts", ".js"]}, "report": {"node": node}}


def run(top, r, files=("a.tsx",), limit=None):
    env = dict(ENV)
    if limit:
        env["ERGANA_PATTERN_LIMITS"] = str(limit)
    p = subprocess.run(["node", ENGINE, "--"] + list(files), cwd=top, input=json.dumps({"check_id": "x", "rule": r}),
                       capture_output=True, text=True, env=env, timeout=120)
    return p


def lines(p):
    out = json.loads(p.stdout) if p.stdout.strip() else []
    return sorted(m["line"] for r in out for m in r["messages"])


def tok(**t):
    return {"token": t}


def jsx(**a):
    return {"jsx": a}


def found(name, source, node, want, engine=2):
    """`node` (a jsx matcher, engine 2 unless given) on a.tsx holding `source` reports exactly the lines `want`."""
    r = rule(node, engine)
    check("valid: " + name, pc.pattern_ok(r), r)
    p = run(folder({"a.tsx": source}), r)
    got = lines(p) if p.returncode in (0, 1) else ("exit %d" % p.returncode, p.stderr)
    check(name, got == want, "got %s, want %s" % (got, want))


# ---- the token splitter ----
splits = subprocess.run(["node", "--input-type=module", "-e", """
import { splitToken } from %s;
const cases = ["md:hover:!bg-red-500", "data-[state=open]:x", "[&:hover]:grid-cols-[1fr,2fr]", "grid-cols-[1fr,2fr]",
  "supports-(display:grid):grid", "bg-red-500!", "*:p-2", "-rotate-3"];
console.log(JSON.stringify(cases.map(splitToken)));
""" % json.dumps(os.path.join(SCRIPTS, "pack-checks", "class-tokens.mjs"))], capture_output=True, text=True, check=True)
s = json.loads(splits.stdout)
check("split: variants and an important utility", s[0] == {"variants": ["md", "hover"], "utility": "bg-red-500", "important": True})
check("split: a colon inside [] stays in its variant", s[1] == {"variants": ["data-[state=open]"], "utility": "x", "important": False})
check("split: an arbitrary variant keeps its colon, a comma stays in the utility",
      s[2] == {"variants": ["[&:hover]"], "utility": "grid-cols-[1fr,2fr]", "important": False})
check("split: grid-cols-[1fr,2fr] is one utility", s[3]["variants"] == [] and s[3]["utility"] == "grid-cols-[1fr,2fr]")
check("split: a colon inside () stays in its variant", s[4]["variants"] == ["supports-(display:grid)"])
check("split: a trailing ! is important", s[5]["utility"] == "bg-red-500" and s[5]["important"])
check("split: *: is a variant, a leading - stays", s[6]["variants"] == ["*"] and s[7]["utility"] == "-rotate-3")

# ---- each condition, a bad line and a good one ----
SRC = """export const A = () => (
  <div className="flex md:hover:bg-red-500 !p-2">
    <p className="block" />
    <span className={ok ? "hidden" : "grid"} />
  </div>
);
"""
found("utility list", SRC, jsx(classes=[tok(utility=["grid", "block"])]), [3, 4])
found("variants none", SRC, jsx(classes=[tok(utility=["bg-red-500"], variants="none")]), [])
found("variants any", SRC, jsx(classes=[tok(utility=["bg-red-500"], variants="any")]), [2])
found("variants some", SRC, jsx(classes=[tok(variants={"some": ["hover"]})]), [2])
found("variants exactly, in order", SRC, jsx(classes=[tok(variants={"exactly": ["md", "hover"]})]), [2])
found("variants exactly, another order", SRC, jsx(classes=[tok(variants={"exactly": ["hover", "md"]})]), [])
found("important", SRC, jsx(classes=[tok(utility=["p-2"], important=True)]), [2])
found("not important", SRC, jsx(classes=[tok(utility=["p-2"], important=False)]), [])
found("present false", SRC, jsx(tag={"equals": "p"}, classes=[tok(utility=["flex"]), ]), [])
found("present false: lacks", SRC, jsx(classes=[{"token": {"utility": ["flex"]}, "present": False}]), [3, 4])
found("parent", SRC, jsx(parent={"classes": [tok(utility=["flex"])]}), [3, 4])
found("parent absent", SRC, jsx(parent={"classes": [tok(utility=["flex"])], "present": False}), [2])

SIB = """export const B = () => (
  <label>
    <span className="peer-invalid:block" />
    <input className="peer" />
    <em className="peer-invalid:block" />
    {open && <b className="peer-invalid:block" />}
    {open ? <i className="peer" /> : null}
  </label>
);
"""
PEER = tok(utility=["peer"], variants="none")
found("later", SIB, jsx(classes=[tok(variants={"some": ["peer-invalid"]})], later={"classes": [PEER]}), [3])
found("earlier", SIB, jsx(classes=[tok(variants={"some": ["peer-invalid"]})], earlier={"classes": [PEER]}), [5])
found("earlier absent and later: the peer after its target", SIB,
      jsx(classes=[tok(variants={"some": ["peer-invalid"]})], later={"classes": [PEER]}, earlier={"classes": [PEER], "present": False}), [3])
found("a conditional element has no sure sibling", SIB,
      jsx(tag={"equals": "b"}, earlier={"classes": [PEER], "present": True}), [])

# ---- only class-value positions give tokens (V1, V3) ----
POS = """export const C = () => (
  <>
    <a className={plan === "secret-plan" ? "x" : "y"} />
    <b className={cn("base", { "keyed": plan === "secret-two" }, ok && "right", "left-or" || "z")} />
    <i className={`pre-${v} mid ${w}-post end`} />
    <u className={cva("btn", { variants: { size: { sm: "small" } }, defaultVariants: { size: "sm" },
      compoundVariants: [{ size: "sm", class: "compound" }] })} />
    <s className={f("not-a-helper")} />
    <q className={cn(on && { "nested-key": x }, on ? { "branch-key": y } : null)} />
    <dfn className={cn?.("optional-call")} />
    <A icon=<b className="attr-element" /> {...{ slot: <i className="spread-element" /> }} />
  </>
);
"""
for name, want in (("secret-plan", []), ("x", [3]), ("secret-two", []), ("keyed", [4]), ("base", [4]), ("right", [4]),
                   ("left-or", [4]), ("pre-", []), ("mid", [5]), ("-post", []), ("end", [5]), ("btn", [6]), ("small", [6]),
                   ("sm", []), ("compound", [6]), ("not-a-helper", []), ("nested-key", [9]), ("branch-key", [9]),
                   ("optional-call", [10]), ("attr-element", [11]), ("spread-element", [11])):
    found("position: %s" % name, POS, jsx(classes=[tok(utility=[name])]), want)

# ---- limits: exit 2 with no finding, also when spent on siblings ----
many = "export const D = () => (<ul>%s</ul>);\n" % "".join('<li className="a" />' for _ in range(400))
top = folder({"a.tsx": many})
plain = run(top, rule(jsx(tag={"equals": "li"})), limit=20000)
check("limits: the plain rule fits the budget", plain.returncode == 1, plain.stderr)
heavy = run(top, rule(jsx(tag={"equals": "li"}, later={"classes": [tok(utility=["zzz"])]})), limit=20000)
check("limits: siblings spend the budget: exit 2, no finding", heavy.returncode == 2 and heavy.stdout == "" and
      "node budget" in heavy.stderr, (heavy.returncode, heavy.stdout[:200], heavy.stderr))
check("limits: same rule, no budget given, runs", run(top, rule(jsx(tag={"equals": "li"}, later={"classes": [tok(utility=["zzz"])]}))).returncode == 0)

# where a token sits never changes the budget spent: a budget hit tells nothing of it
def placed(at):
    li = ['<li className="%s" />' % " ".join("G" if i == at and row == 7 else "t%d" % i for i in range(60)) for row in range(40)]
    return folder({"a.tsx": "export const E = () => (<ul>%s</ul>);\n" % "".join(li)})


probe = rule(jsx(later={"classes": [tok(utility=["G"])] * 20 + [tok(utility=["never"])]}))
early, late = placed(2), placed(55)
same = [(lim, run(early, probe, limit=lim).returncode, run(late, probe, limit=lim).returncode) for lim in range(200000, 2000001, 100000)]
check("limits: a token's place in the class list never changes the exit code", all(a == b for _, a, b in same)
      and {a for _, a, _ in same} == {0, 2}, same)

# ---- the grammar: anything else runs nothing ----
GOOD = jsx(classes=[tok(utility=["a"])])
check("grammar: an engine 2 class rule is valid", pc.pattern_ok(rule(GOOD)))
check("grammar: a check whose engine is its rule's is valid",
      pc.valid({"pack": "p", "check_id": "c", "kind": "pattern", "engine": 2, "rule": rule(GOOD), "result": "exit_code", "folders": ["web"]}) is not None)
bad_rules = {
    "classes in an engine 1 rule": rule(GOOD, engine=1),
    "engine 6": rule(GOOD, engine=6),
    "engine true": rule(GOOD, engine=True),
    "engine 2.0": rule(GOOD, engine=2.0),
    "engine 2 on Python": {"engine": 2, "language": "python", "files": {"extensions": [".py"]}, "report": {"node": {"call": {"callee": {"equals": "f"}}}}},
    "a string matcher as the utility": rule(jsx(classes=[tok(utility={"prefix": "bg-"})])),
    "a string matcher in the list": rule(jsx(classes=[tok(utility=[{"prefix": "bg-"}])])),
    "an empty list": rule(jsx(classes=[tok(utility=[])])),
    "a list past 500": rule(jsx(classes=[tok(utility=["u%d" % i for i in range(501)])])),
    "a name past 200 characters": rule(jsx(classes=[tok(utility=["x" * 201])])),
    "an empty token": rule(jsx(classes=[tok()])),
    "an unknown token field": rule(jsx(classes=[tok(utility=["a"], regex="^a")])),
    "an unknown variants form": rule(jsx(classes=[tok(variants="all")])),
    "variants with two forms": rule(jsx(classes=[tok(variants={"some": ["a"], "exactly": ["a"]})])),
    "a non-boolean present": rule(jsx(classes=[{"token": {"utility": ["a"]}, "present": "no"}])),
    "a relation nested in a relation": rule(jsx(parent={"classes": [tok(utility=["a"])], "parent": {"classes": [tok(utility=["a"])]}})),
    "a jsx matcher in a relation": rule(jsx(later={"classes": [tok(utility=["a"])], "jsx": {}})),
    "an absent token in an attr matcher's classes": rule({"attr": {"classes": [{"token": {"utility": ["a"]}, "present": False}]}}, 5),
    "a relation without classes": rule(jsx(earlier={"present": False})),
    "a rule past 32768 characters": rule(jsx(classes=[tok(utility=["x" * 190 + str(i) for i in range(200)])])),
}
for why, r in bad_rules.items():
    check("grammar refuses " + why, not pc.pattern_ok(r))
check("grammar refuses a check whose engine differs from its rule's",
      pc.valid({"pack": "p", "check_id": "c", "kind": "pattern", "engine": 1, "rule": rule(GOOD), "result": "exit_code", "folders": ["web"]}) is None)

# ---- engine 5: a utility's root and its bracketed value's facts (DR-0464.D1) ----
facts = subprocess.run(["node", "--input-type=module", "-e", """
import { bracketOf, UNITS } from %s;
const cases = ["grid-cols-[1fr,2fr]", "text-(--x)", "text-(length:--x)", "border-[var(--c)]", "grid-cols-[1fr",
  "transition-[opacity,_transform]", "h-[calc(100cqh-2rem)]", "bg-[#5cqb12]/50", "[mask-type:alpha]", "w-10",
  "content-['9px_secret',url(9cqh_x.png)]", "grid-cols-[repeat(2,minmax(0,1fr))]", "bg-(--brand)/50",
  "content-['a,secret,b']", "bg-[url('a),secret,b')]", "content-['a)b']", "content-['(']", "[&[data-x='a']p]"];
const out = cases.map((c) => { const b = bracketOf(c); return b && { ...b, names: [...b.names], units: [...b.units] }; });
console.log(JSON.stringify({ out, units: [...UNITS] }));
""" % json.dumps(os.path.join(SCRIPTS, "pack-checks", "class-tokens.mjs"))], capture_output=True, text=True, check=True)
F = json.loads(facts.stdout)
b = F["out"]
check("facts: root and a top-level comma", b[0]["root"] == "grid-cols" and b[0]["has_comma"] and not b[0]["has_space"], b[0])
check("facts: (--x) is an untyped variable, (length:--x) is not", b[1]["root"] == "text" and b[1]["untyped_variable"]
      and not b[2]["untyped_variable"], (b[1], b[2]))
check("facts: [var(--c)] is an untyped variable", b[3]["untyped_variable"] and b[3]["root"] == "border", b[3])
check("facts: an unclosed bracket is has_space and nothing else", b[4]["has_space"] and not b[4]["has_comma"]
      and b[4]["names"] == [] and b[4]["units"] == [], b[4])
check("facts: names trimmed of _ and spaces", sorted(b[5]["names"]) == ["opacity", "transform"], b[5])
check("facts: units after numbers, in calc", sorted(b[6]["units"]) == ["cqh", "rem"], b[6])
check("facts: a hex colour has no unit, the /50 modifier is not read", b[7]["units"] == [], b[7])
check("facts: an arbitrary property has a value and no root", b[8]["root"] is None and b[8]["names"] == [], b[8])
check("facts: a utility without brackets has none", b[9] is None)
check("facts: quotes and url() give no unit and no name (V1, V4)", b[10]["units"] == [] and b[10]["names"] == [], b[10])
check("facts: a comma inside parentheses is not top-level", not b[11]["has_comma"], b[11])
check("facts: (--x)/50 is not an untyped variable: a modifier follows (as the script)", not b[12]["untyped_variable"], b[12])
check("facts: commas inside quotes split nothing (V4)", all(x["names"] == [] and not x["has_comma"] for x in b[13:15]), b[13:15])
check("facts: a quoted ) or ( neither closes nor opens", not b[15]["has_space"] and not b[16]["has_space"], b[15:17])
check("facts: joined_selector after a closing ]", b[17]["joined_selector"], b[17])
check("grammar: the two unit sets are the same", sorted(F["units"]) == sorted(pc.UNITS), (F["units"], pc.UNITS))

FACTS_SRC = """export const G = () => (
  <main>
    <h2 className="text-(--size) border-(length:--w)" />
    <div
      className="grid grid-cols-[1fr 2fr] [&p]:mt-2" />
    <img className="object-[50%,25%] [&_p]:mt-2" />
    <b className="transition-[opacity,transform] hover:scale-105" />
  </main>
);
"""
found("e5 root and untyped_variable", FACTS_SRC, jsx(classes=[tok(root=["text"], value={"untyped_variable": True})]), [3], 5)
found("e5 untyped_variable false", FACTS_SRC, jsx(classes=[tok(root=["border"], value={"untyped_variable": False})]), [3], 5)
found("e5 has_space on the class attribute's line", FACTS_SRC, {"attr": {"classes": [tok(value={"has_space": True})]}}, [5], 5)
found("e5 has_space on the element's line", FACTS_SRC, jsx(classes=[tok(value={"has_space": True})]), [4], 5)
found("e5 has_comma", FACTS_SRC, jsx(classes=[tok(root=["object", "grid-cols"], value={"has_comma": True})]), [6], 5)
found("e5 root is exact: grid is not grid-cols", FACTS_SRC, jsx(classes=[tok(root=["grid"])]), [], 5)
found("e5 variant_value joined_selector", FACTS_SRC, jsx(classes=[tok(variant_value={"joined_selector": True})]), [4], 5)
found("e5 names some and none", FACTS_SRC, jsx(classes=[tok(root=["transition"], value={"names": {"some": ["transform"], "none": ["scale"]}})]), [7], 5)
found("e5 names none excludes", FACTS_SRC, jsx(classes=[tok(root=["transition"], value={"names": {"none": ["transform"]}})]), [], 5)

ANC = """export const H = () => (
  <div className="@container">
    <section className="@container-size">
      <p className="h-[50cqh]" />
    </section>
    <ul>
      <li>
        <p className="text-[5cqb]" />
      </li>
    </ul>
    <p className="w-[5cqw]" />
  </div>
);
"""
CQ = tok(value={"units": {"some": ["cqb", "cqh"]}})
NEAR = {"classes": [tok(utility=["@container"], variants="none")], "stop": [tok(utility=["@container-size"], variants="none")]}
found("e5 ancestor: the nearest container decides, any depth", ANC, jsx(classes=[CQ], ancestor=NEAR), [8], 5)
found("e5 ancestor present false", ANC, jsx(classes=[CQ], ancestor=dict(NEAR, present=False)), [4], 5)


def nest(depth, match_at):
    """An element `depth` levels deep whose ancestor at `match_at` levels up holds @container."""
    opens = "".join('<div className="%s">' % ("@container" if depth - i == match_at else "x%d" % i) for i in range(depth))
    return folder({"a.tsx": "export const I = () => (%s<p className='h-[5cqh]' />%s);\n" % (opens, "</div>" * depth)})


probe5 = rule(jsx(classes=[CQ], ancestor=NEAR), 5)
near, far = nest(30, 1), nest(30, 29)
check("e5 ancestor: both depths report", lines(run(near, probe5)) == [1] and lines(run(far, probe5)) == [1])
same5 = [(lim, run(near, probe5, limit=lim).returncode, run(far, probe5, limit=lim).returncode) for lim in range(100, 3000, 50)]
check("e5 limits: the matching ancestor's depth never changes the exit code (V2)", all(a == c for _, a, c in same5)
      and {a for _, a, _ in same5} == {1, 2}, same5)
capped = run(far, probe5, limit=60)
check("e5 limits: a budget hit in the ancestor walk exits 2 with no finding", capped.returncode == 2 and capped.stdout == "", capped)

import time  # noqa: E402
huge = folder({"a.tsx": 'export const J = () => <p className="w-[%s] x-[a%sb] y-[%s]" />;\n' % ("1" * 400000, "_" * 400000, "9." * 200000)})
t0 = time.time()
slow = run(huge, rule({"attr": {"classes": [tok(value={"units": {"some": ["px"]}, "names": {"some": ["zz"]}})]}}, 5))
check("e5 facts: a 400 KB bracketed value is read in linear time (V3)", slow.returncode == 0 and time.time() - t0 < 5,
      (slow.returncode, time.time() - t0, slow.stderr[:200]))

many = folder({"a.tsx": 'export const J = () => <p className="w-[%s]" />;\n' % ",".join("n%d" % i for i in range(1000))})
names = rule(jsx(classes=[tok(value={"names": {"some": ["zz"]}})]), 5)
check("e5 limits: a value's names count against the budget", run(many, names, limit=200).returncode == 2
      and run(many, names, limit=2000).returncode == 0, (run(many, names, limit=200), run(many, names, limit=2000)))

# the names charged never depend on where the matching token sits: `some` stopping at it spends no fewer ticks
others = " ".join("w-[%s]" % ",".join("m%d_%d" % (j, i) for i in range(100)) for j in range(5))
hit = "w-[%s]" % ",".join(["zz"] + ["k%d" % i for i in range(100)])
first, last = (folder({"a.tsx": 'export const J = () => <p className="%s" />;\n' % c}) for c in (hit + " " + others, others + " " + hit))
names_at = [(lim, run(first, names, limit=lim).returncode, run(last, names, limit=lim).returncode) for lim in range(50, 2000, 50)]
check("e5 limits: the matching token's place never changes the names charged", all(a == b for _, a, b in names_at)
      and {a for _, a, _ in names_at} == {1, 2}, names_at)

E5 = jsx(classes=[tok(root=["text"], value={"has_space": True})])
check("grammar: an engine 5 facts rule is valid", pc.pattern_ok(rule(E5, 5)) and pc.pattern_ok(rule(jsx(classes=[CQ], ancestor=NEAR), 5))
      and pc.pattern_ok(rule({"attr": {"name": {"equals": "className"}, "classes": [CQ]}}, 5)))
for why, r in {
    "root in an engine 4 rule": rule(E5, 4),
    "ancestor in an engine 4 rule": rule(jsx(ancestor=NEAR), 4),
    "attr classes in an engine 4 rule": rule({"attr": {"classes": [CQ]}}, 4),
    "a unit outside the closed set (V1)": rule(jsx(classes=[tok(value={"units": {"some": ["secret"]}})]), 5),
    "an unknown fact": rule(jsx(classes=[tok(value={"has_regex": True})]), 5),
    "a fact that is not a boolean": rule(jsx(classes=[tok(value={"has_comma": "yes"})]), 5),
    "an empty facts object": rule(jsx(classes=[tok(value={})]), 5),
    "an empty names object": rule(jsx(classes=[tok(value={"names": {}})]), 5),
    "a names form other than some/none": rule(jsx(classes=[tok(value={"names": {"all": ["a"]}})]), 5),
    "a string matcher as a root": rule(jsx(classes=[tok(root={"prefix": "text"})]), 5),
    "an empty root list": rule(jsx(classes=[tok(root=[])]), 5),
    "a stop on parent": rule(jsx(parent={"classes": [CQ], "stop": [CQ]}), 5),
    "an ancestor without classes": rule(jsx(ancestor={"stop": [CQ]}), 5),
    "an ancestor nested in an ancestor": rule(jsx(ancestor={"classes": [CQ], "ancestor": NEAR}), 5),
}.items():
    check("grammar refuses " + why, not pc.pattern_ok(r))

# ---- fuzz: no output carries a token of the code ----
rng = random.Random(462)
alphabet = string.ascii_letters + string.digits + "-_[]():!/.#%=&,*@"
for round_ in range(40):
    tokens = ["".join(rng.choice(alphabet) for _ in range(rng.randint(4, 14))) for _ in range(30)]
    tokens += ["%s-[%s,%s]" % (rng.choice(tokens), rng.choice(tokens), rng.choice(tokens)) for _ in range(10)]
    els = []
    for i in range(12):
        picked = " ".join(rng.sample(tokens, rng.randint(1, 6)))
        els.append('<div className=%s>' % json.dumps(picked) + ("" if i % 3 else "<span className={cn(%s)} />" % json.dumps(picked)) + "</div>")
    top = folder({"a.tsx": "export const F = () => (<main>%s</main>);\n" % "".join(els)})
    listed = rng.sample(tokens, 10)
    if round_ % 2:
        r = rule(jsx(classes=[tok(utility=listed)], later={"classes": [tok(variants="none")], "present": rng.random() < 0.5}))
    else:  # engine 5: roots and facts of the bracketed values, the ancestor walk, a class attribute's own tokens
        facts5 = {"has_comma": rng.random() < 0.5, "names": {"some": listed}, "units": {"none": ["px"]}}
        r = rule({"any": [jsx(classes=[tok(root=listed, value=facts5)], ancestor={"classes": [tok(variant_value={"has_space": False})]}),
                          {"attr": {"classes": [tok(value={"has_space": True})]}}]}, 5)
    p = run(top, r, limit=rng.choice([None, None, 400]))
    out = p.stdout + p.stderr
    leaks = [t for t in tokens if t in out.replace(top, "")]
    shape = p.returncode == 2 or all(set(f) == {"filePath", "messages"} and all(set(m) == {"ruleId", "severity", "line"} for m in f["messages"])
                                     for f in json.loads(p.stdout))
    if leaks or not shape or p.returncode not in (0, 1, 2):
        check("fuzz round %d" % round_, False, (leaks, p.returncode, out[:300]))
        break
else:
    check("fuzz: 40 rounds (half engine 5), no output holds a token, findings are id, file and line", True)

# ---- parity: the Tailwind pack's data rules against their scripts, on the bench cases ----
COLORS = ("slate gray zinc neutral stone taupe mauve mist olive red orange amber yellow lime green emerald teal cyan sky "
          "blue indigo violet purple fuchsia pink rose").split()
SHADES = ("50", "100", "200", "300", "400", "500", "600", "700", "800", "900", "950")
PALETTE = ["%s-%s" % (c, s) for c in COLORS for s in SHADES] + ["black", "white", "transparent", "current", "inherit"]
DISPLAY = ["block", "inline-block", "inline", "flex", "inline-flex", "grid", "inline-grid", "table", "inline-table",
           "table-row", "table-cell", "contents", "flow-root", "list-item"]
STATES = ("hover focus focus-within focus-visible active visited target first last only odd even first-of-type "
          "last-of-type only-of-type empty disabled enabled checked indeterminate default optional required valid invalid "
          "user-valid user-invalid in-range out-of-range placeholder-shown details-content autofill read-only open inert").split()
SPACING = ["px", "0", "0.5", "1", "1.5", "2", "2.5", "3", "3.5", "4", "5", "6", "7", "8", "9", "10", "11", "12", "14", "16",
           "20", "24", "28", "32", "36", "40", "44", "48", "52", "56", "60", "64", "72", "80", "96", "full", "1/2", "1/3",
           "2/3", "1/4", "2/4", "3/4"]
MOVES = [sign + u for sign in ("", "-") for u in
         ["%s-%s" % (r, n) for r in ("rotate", "rotate-x", "rotate-y", "rotate-z") for n in ("0", "1", "2", "3", "6", "12", "45", "90", "180")]
         + ["%s-%s" % (r, n) for r in ("scale", "scale-x", "scale-y", "scale-z") for n in ("0", "50", "75", "90", "95", "100", "105", "110", "125", "150")]
         + ["%s-%s" % (r, n) for r in ("translate", "translate-x", "translate-y") for n in SPACING]]
LOWER_TAG = {"all": [{"not": {"capitalized": True}}, {"not": {"contains": "."}}, {"not": {"contains": ":"}}]}


def family(root):
    return ["%s-%s" % (root, p) for p in PALETTE]


# item -> (script, data rule). On code beyond the bench cases, three are narrower than their script (they miss what their
# closed lists or value kinds leave out, never report more): hidden-attribute (no hidden="..." string), transform-none
# (default scales only), peer (built-in states, unnamed peers only). Two are broader, so not a safe swap for the script:
# outline-color (no exemption when a stylesheet gives * an outline colour, which a JS rule cannot read) and
# child-variant (also reports a child repeating the parent's own *: value: "a different member of the same list" is
# not exact equality).
TAILWIND4_RULES = {
    "upgrade-hidden-attribute-wins": ("tailwind-hidden-attribute-display", rule({"any": [
        jsx(tag=LOWER_TAG, attrs=[{"name": {"equals": "hidden"}, "value": v}], classes=[tok(utility=DISPLAY, variants="none")])
        for v in ("none", "true")]})),
    "upgrade-reset-transform-individually": ("tailwind-transform-none-reset", rule(jsx(classes=[
        tok(utility=["transform-none"], variants="any"), tok(utility=MOVES, variants="none")]))),
    "upgrade-outline-color-both-states": ("tailwind-outline-color-base", rule(jsx(classes=[
        tok(utility=["transition", "transition-colors"], variants="none"),
        {"token": {"utility": family("outline"), "variants": "none"}, "present": False},
        tok(utility=family("outline"), variants="any")]))),
    "states-peer-before-target": ("tailwind-peer-before-target", rule(jsx(
        classes=[tok(variants={"some": ["peer-" + s for s in STATES]})],
        later={"classes": [tok(utility=["peer"], variants="none", important=False)]},
        earlier={"classes": [tok(utility=["peer"], variants="none", important=False)], "present": False}))),
    "states-child-variant-overrides-fail": ("tailwind-child-variant-override", rule({"any": [
        jsx(classes=[tok(utility=family(root), variants="none", important=False)],
            parent={"classes": [tok(utility=family(root), variants={"exactly": ["*"]})]}) for root in ("bg", "text")]})),
}

# Engine 5 (DR-0464.D1): the six checks that read inside a utility's brackets. The four string checks report the class
# attribute's line (attr), as their scripts report the class string's. Compared with the script on other code: the
# rules read JSX class attributes only (the scripts also read cn()/cva() strings outside an attribute, and .html, .vue,
# .svelte, .astro templates); custom-underscore-for-spaces also reports '[& p]' (the script leaves a leading '[' to the
# variant check) and a '-(' value split by a space; upgrade-transition-list-individual-props reads only the default
# scales and the arbitrary values of the moved properties, and names trimmed of '_' (the script misses
# 'transition-[opacity,_transform]'); responsive-size-container-for-block-units reads units only in a utility's
# brackets (not in a variant) and plain '@container' / '@container-size' only: named containers are missed, and a
# named '@container-size/x' between the element and a plain '@container' is not seen as the nearest (the rule
# reports, the script does not). upgrade-transition-list-individual-props reads every transition list of the element
# (the script only the first: two lists on one element, 'md:transition-[...]', may report where it does not).
AMBIGUOUS = ["text", "ring", "ring-offset", "outline", "decoration", "stroke", "border"] + ["border-" + x for x in "xytrblse"]
MOVED = ("rotate", "scale", "translate")


def moved_roots(prop):
    return [sign + r for sign in ("", "-") for r in ([prop] + ["%s-%s" % (prop, a) for a in ("x", "y", "z")])]


TAILWIND5_RULES = {
    "custom-type-hint-ambiguous-values": ("tailwind-ambiguous-variable-type", rule({"attr": {"classes": [
        tok(root=AMBIGUOUS, value={"untyped_variable": True})]}}, 5)),
    "custom-underscore-for-spaces": ("tailwind-arbitrary-value-spaces", rule({"attr": {"classes": [
        tok(value={"has_space": True})]}}, 5)),
    "states-arbitrary-variant-underscores": ("tailwind-arbitrary-variant-underscore", rule({"attr": {"classes": [
        tok(variant_value={"joined_selector": True})]}}, 5)),
    "upgrade-grid-object-arbitrary-underscores": ("tailwind-grid-object-commas", rule({"attr": {"classes": [
        tok(root=["grid-cols", "grid-rows", "object"], value={"has_comma": True})]}}, 5)),
    "upgrade-transition-list-individual-props": ("tailwind-transition-list-transform", rule({"any": [
        jsx(classes=[tok(root=["transition"], value={"names": {"some": ["transform"], "none": [prop]}}), moved])
        for prop in MOVED for moved in (tok(utility=[m for m in MOVES if m.lstrip("-").startswith(prop + "-")], variants="any"),
                                        tok(root=moved_roots(prop), variants="any"))]}, 5)),
    "responsive-size-container-for-block-units": ("tailwind-container-size-block-units", rule(jsx(
        classes=[tok(value={"units": {"some": ["cqb", "cqh", "cqmin", "cqmax"]}})],
        ancestor={"classes": [tok(utility=["@container"], variants="none")],
                  "stop": [tok(utility=["@container-size"], variants="none")]}), 5)),
}
TAILWIND4_RULES.update(TAILWIND5_RULES)

TS_DIR = npm_fixture.install("typescript", check, os.path.join(TMP, "ts"))
if TS_DIR:
    ts = os.path.join(TS_DIR, "node_modules", "typescript")
    for item, (script, r) in TAILWIND4_RULES.items():
        check("parity: %s's rule is valid (%d characters)" % (item, len(json.dumps(r))), pc.pattern_ok(r))
        for role in ("bad", "good"):
            with open(os.path.join(BENCH, item, role + ".tsx")) as f:
                top = folder({"src/Case.tsx": f.read(), "package.json": "{}"})
            os.makedirs(os.path.join(top, "node_modules"))
            os.symlink(os.path.realpath(ts), os.path.join(top, "node_modules", "typescript"))
            p = subprocess.run(["node", os.path.join(SCRIPTS, "pack-checks", script + ".mjs"), "--", "src/Case.tsx"],
                               cwd=top, capture_output=True, text=True, env=ENV, timeout=120)
            q = run(top, r, files=("src/Case.tsx",))
            want = sorted(set(lines(p))) if p.returncode in (0, 1) else ("script exit", p.returncode, p.stderr)
            got = sorted(set(lines(q))) if q.returncode in (0, 1) else ("engine exit", q.returncode, q.stderr)
            expected = role == "bad"
            check("parity: %s %s: rule %s = script %s" % (item, role, got, want), got == want and bool(got) == expected, (got, want))

shutil.rmtree(TMP, ignore_errors=True)
print("\n" + ("FAILED: %d\n  " % len(failed) + "\n  ".join(failed) if failed else "all ok"))
sys.exit(1 if failed else 0)
