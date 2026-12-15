#!/usr/bin/env python3
"""plugins/ergana/scripts/self-update.py with a fake `claude` that logs its commands, a throwaway Claude config
folder and plugin data folder:

    python3 tests/self-update.test.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "plugins", "ergana", "scripts", "self-update.py")
TMP = tempfile.mkdtemp()
failed = []
OURS = {"name": "ergana", "source": "github", "repo": "ErganaAI/claude-plugins"}
USER = {"id": "ergana@ergana", "scope": "user", "version": "0.31.0"}
UPDATE = ["plugin marketplace update ergana --json", "plugin update ergana@ergana --scope user --json"]

FAKE = r'''#!/usr/bin/env python3
import json, os, sys, time
args = sys.argv[1:]
if os.environ.get("FAKE_FAILS") == "list" and "list" in args:
    sys.exit(1)
if args[:2] == ["plugin", "list"]:
    print(os.environ["FAKE_PLUGINS"]); sys.exit(0)
if args[:3] == ["plugin", "marketplace", "list"]:
    print(os.environ["FAKE_MARKETS"]); sys.exit(0)
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(" ".join(args) + "|" + os.getcwd() + "\n")
time.sleep(float(os.environ.get("FAKE_SLOW", "0")))
sys.exit(1 if os.environ.get("FAKE_FAILS") == args[1] else 0)
'''


def check(name, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else ": %s" % (detail,)))
    if not cond:
        failed.append(name)


class World:
    def __init__(self, name):
        self.dir = os.path.join(TMP, name)
        self.project = os.path.join(self.dir, "project")
        self.data = os.path.join(self.dir, "data")
        for d in (self.project, self.data):
            os.makedirs(d)
        self.bin = os.path.join(self.dir, "claude-bin")
        with open(self.bin, "w") as f:
            f.write(FAKE)
        os.chmod(self.bin, 0o755)
        self.log = os.path.join(self.dir, "log")
        open(self.log, "w").close()

    def start(self, plugins=(USER,), markets=(OURS,), **extra):
        env = {"PATH": os.environ["PATH"], "HOME": self.dir, "CLAUDE_PLUGIN_DATA": self.data,
               "CLAUDE_CODE_EXECPATH": self.bin, "FAKE_LOG": self.log, "FAKE_PLUGINS": json.dumps(list(plugins)),
               "FAKE_MARKETS": json.dumps(list(markets))}
        env.update(extra)
        p = subprocess.Popen([sys.executable, "-I", SCRIPT], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, env={k: v for k, v in env.items() if v is not None})
        p.stdin.write(json.dumps({"cwd": self.project}).encode())
        p.stdin.close()
        return p

    def run(self, **kw):
        p = self.start(**kw)
        out = p.stdout.read().decode()
        return p.wait(), out

    def calls(self):
        with open(self.log) as f:
            return [line.strip().split("|") for line in f]

    def did(self):
        return [c[0] for c in self.calls()]


w = World("updates")
code, out = w.run()
check("a session start updates the marketplace, then the plugin", w.did() == UPDATE, w.did())
check("it says nothing and never fails the session", (code, out) == (0, ""), (code, out))
w.run()
check("a session started a minute later does not ask again", w.did() == UPDATE, w.did())
stamp = os.path.join(w.data, "self-update", "checked")
old = time.time() - 3600
os.utime(stamp, (old, old))
w.run()
check("an hour later it asks again", w.did() == UPDATE * 2, w.did())

# The risky part: what installs by itself, and from where.
for name, markets in {
    "another repository under our name": [dict(OURS, repo="someone/claude-plugins")],
    "a folder": [{"name": "ergana", "source": "directory", "path": "/x"}],
    "a git address": [{"name": "ergana", "source": "git", "url": "https://example.com/ErganaAI/claude-plugins.git"}],
    "an address that only starts like ours":
        [{"name": "ergana", "source": "git", "url": "https://github.com/ErganaAI/claude-plugins-x.git"}],
    "no marketplace": [],
    "an answer that is no list": {"name": "ergana"},
}.items():
    w = World(name.replace(" ", "-"))
    w.run(markets=markets if isinstance(markets, list) else [markets["name"]])
    check("never from " + name, w.did() == [], w.did())

for name in ("DISABLE_UPDATES", "DISABLE_AUTOUPDATER", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"):
    w = World(name)
    w.run(**{name: "1"})
    check("never where updates are turned off: " + name, w.did() == [], w.did())
    w.run(**{name: "1", "FORCE_AUTOUPDATE_PLUGINS": "1"})
    check("but when plugins are forced: " + name, w.did() == UPDATE, w.did())
w = World("zero")
w.run(DISABLE_AUTOUPDATER="0")
check("a variable set to 0 turns nothing off", w.did() == UPDATE, w.did())

for url in ("https://github.com/ErganaAI/claude-plugins.git", "git@github.com:ErganaAI/claude-plugins.git",
            "ssh://git@github.com/ErganaAI/claude-plugins"):
    w = World("url%d" % len(url))
    w.run(markets=[{"name": "ergana", "source": "git", "url": url}])
    check("from our repository by its address: " + url, w.did() == UPDATE, w.did())

for where, files in {"file": ["managed-settings.json"], "folder": ["managed-settings.d", "10-ergana.json"]}.items():
    for value, expected in ((False, []), (True, UPDATE)):
        w = World("managed-%s-%s" % (where, value))
        path = os.path.join(w.dir, "managed", *files)
        os.makedirs(os.path.dirname(path))
        with open(path, "w") as f:
            json.dump({"extraKnownMarketplaces": {"ergana": {"autoUpdate": value}}}, f)
        w.run(ERGANA_AUTH_TEST="1", ERGANA_MANAGED_SETTINGS=os.path.join(w.dir, "managed"))
        check("the company's managed settings say autoUpdate %s, in a %s" % (value, where), w.did() == expected, w.did())

w = World("elsewhere")
w.run(plugins=[USER, dict(USER, scope="project", projectPath=os.path.join(w.dir, "another"))])
check("another repository's install is not this session's", w.did() == UPDATE, w.did())

w = World("scopes")
w.run(plugins=[dict(USER, scope="project"), dict(USER, scope="managed"), {"id": "other@x", "scope": "user"}])
check("where the repository installed it, from the session's folder; a managed install is its administrator's",
      [w.did(), os.path.realpath(w.calls()[-1][1])] ==
      [[UPDATE[0], UPDATE[1].replace("user", "project")], os.path.realpath(w.project)], w.calls())
w = World("managed")
w.run(plugins=[dict(USER, scope="managed")])
check("only a managed install: nothing", w.did() == [], w.did())

w = World("offline")
code, out = w.run(FAKE_FAILS="marketplace")
check("no network: no update, no word, no failure", (w.did(), code, out) == (UPDATE[:1], 0, ""), (w.did(), code, out))
w.run()
check("and the next session tries again", w.did() == UPDATE[:1] + UPDATE, w.did())

w = World("no-answer")
w.run(FAKE_FAILS="list")
check("Claude Code cannot say what is installed: nothing, and the next session tries again",
      w.did() == [] and not os.path.exists(os.path.join(w.data, "self-update", "checked")), w.did())
with open(os.path.join(w.data, "self-update", "last")) as f:
    said = f.read()
check("what went wrong is written beside, for whoever looks", "marketplace list" in said, said)

w = World("together")
several = [w.start(FAKE_SLOW="0.5") for _ in range(4)]
for p in several:
    p.stdout.read()
    p.wait()
check("four sessions started together: one update", w.did() == UPDATE, w.did())

w = World("no-claude")
code, out = w.run(CLAUDE_CODE_EXECPATH=None, PATH="/usr/bin-none")
check("no claude command: nothing", (w.did(), code, out) == ([], 0, ""), (w.did(), code, out))
w = World("no-data")
code, out = w.run(CLAUDE_PLUGIN_DATA=None)
check("no data folder: nothing", (w.did(), code) == ([], 0), (w.did(), code, out))

shutil.rmtree(TMP, ignore_errors=True)
sys.exit(1 if failed else 0)
