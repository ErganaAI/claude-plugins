#!/usr/bin/env python3
"""plugins/ergana/scripts/stop.sh asking the server (check_done with at_stop) against a loopback fake server and real git
repositories:

    python3 tests/stop-at-stop.test.py

The server decides whether a stop is refused: a stop during work asks nothing and costs no turn, a landing change is
refused, and a server that cannot answer leaves today's local refusal, once per fingerprint.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler

sys.dont_write_bytecode = True
import loopback  # noqa: E402
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "plugins", "ergana", "scripts")
STOP = os.path.join(SCRIPTS, "stop.sh")
FP = os.path.join(SCRIPTS, "fingerprint.sh")
TMP = tempfile.mkdtemp()
HOME = os.path.join(TMP, "home")
DATA = os.path.join(TMP, "data")
failed = []
GIT_ENV = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
os.environ.update(GIT_ENV)

EN = {"hookSpecificOutput": {"hookEventName": "Stop",
                             "additionalContext": "Ergana › Run Ergana's rules check before finishing."}}
BLOCK = {"decision": "block", "reason": "Ergana › Run Ergana's rules check before finishing."}


def check(name, cond, detail=""):
    if cond:
        print("ok   " + name)
    else:
        print("FAIL %s: %s" % (name, detail))
        failed.append(name)


class Fake:
    """/mcp: `answer` is a function of the call's JSON body returning (status, JSON-able body)."""

    def __init__(self):
        self.calls = []
        self.answer = None
        outer = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                body = json.loads(raw)
                outer.calls.append(body)
                status, obj = outer.answer(body)
                data = json.dumps(obj).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.httpd = loopback.Server(("127.0.0.1", 0), H)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.origin = "http://127.0.0.1:%d" % self.port
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def tool_answer(structured, error=False):
    return {"jsonrpc": "2.0", "id": 1, "result": {
        "content": [{"type": "text", "text": json.dumps(structured)}], "structuredContent": structured,
        "isError": error}}


def asked(srv):
    return [c for c in srv.calls if c.get("params", {}).get("name") == "check_done"]


def git(cwd, *args):
    subprocess.run(["git", "-C", cwd] + list(args), check=True, capture_output=True)


def make_clone(name):
    """A clone of a one-commit origin, on its default branch `main`."""
    origin = os.path.join(TMP, name + "-origin")
    subprocess.run(["git", "init", "-q", "-b", "main", origin], check=True)
    with open(os.path.join(origin, "app.py"), "w") as f:
        f.write("a = 1\n")
    with open(os.path.join(origin, ".ergana"), "w") as f:
        f.write("workspace = acme\n")
    git(origin, "add", ".")
    git(origin, "commit", "-qm", "one")
    clone = os.path.join(TMP, name)
    subprocess.run(["git", "clone", "-q", origin, clone], check=True)
    return clone


def reset():
    shutil.rmtree(DATA, ignore_errors=True)
    for d in ("start", "cleared", "refused"):
        os.makedirs(os.path.join(DATA, d))


def run(srv_origin, cwd, active=False, agent="claude-code_2-1-333_agent", lang="en_US.UTF-8"):
    env = {"PATH": os.environ["PATH"], "HOME": HOME, "ERGANA_AUTH_TEST": "1", "ERGANA_AUTH_KEYCHAIN": "0",
           "ERGANA_ORIGIN": srv_origin, "CLAUDE_PLUGIN_DATA": DATA, "AI_AGENT": agent, "LANG": lang,
           "GIT_CONFIG_GLOBAL": "/dev/null"}
    hook = {"session_id": "s1", "cwd": cwd, "stop_hook_active": active, "background_tasks": []}
    p = subprocess.run(["sh"] + (["-x"] if os.environ.get("DEBUG") else []) + [STOP], input=json.dumps(hook, separators=(",", ":")), capture_output=True, text=True, env=env, cwd=cwd,
                       timeout=60)
    if os.environ.get("DEBUG"): print("STDERR", p.stderr[-1200:], "RC", p.returncode)
    return p.stdout.strip()


def refused_file():
    try:
        return open(os.path.join(DATA, "refused", "s1")).read().strip()
    except OSError:
        return None


def cleared_files():
    return os.listdir(os.path.join(DATA, "cleared"))


srv = Fake()
# A signed-in workspace on this machine for the test server.
os.makedirs(os.path.join(HOME, ".config", "ergana"))
with open(os.path.join(HOME, ".config", "ergana", "workspaces"), "w") as f:
    f.write("127.0.0.1:%d acme\n" % srv.port)
cfg = os.path.join(HOME, ".config", "ergana", "127.0.0.1_%d" % srv.port)
os.makedirs(cfg, mode=0o700)
import time  # noqa: E402

with open(os.path.join(cfg, "acme"), "w") as f:
    json.dump({"access": "TOKEN-1", "refresh": "R", "expires_at": int(time.time()) + 3600,
               "origin": srv.origin}, f)

through = lambda body: (200, tool_answer({"through": True, "not_due": True, "text": "x"}))  # noqa: E731
refuse = lambda body: (200, tool_answer({"through": False, "text": "run the check"}))  # noqa: E731

clone = make_clone("work")
git(clone, "checkout", "-q", "-b", "feature/x")
with open(os.path.join(clone, "app.py"), "a") as f:
    f.write("b = 2\n")
sum_ = subprocess.run(["sh", FP, clone], capture_output=True, text=True).stdout.strip()

# 1. a stop during work on a feature branch: the server says not due; nothing is printed, nothing written
reset()
srv.calls.clear()
srv.answer = through
out = run(srv.origin, clone)
check("feature-branch-through: prints nothing", out == "", out)
check("feature-branch-through: no refused file", refused_file() is None)
check("feature-branch-through: no cleared file", cleared_files() == [])
a = asked(srv)
args = a[0]["params"]["arguments"] if a else {}
check("feature-branch-through: one at_stop call", len(a) == 1 and args.get("at_stop") is True, srv.calls)
check("feature-branch-through: fingerprint, origin and branch sent",
      args.get("fingerprint") == sum_ and args.get("origin") is True and args.get("branch") == "feature/x"
      and isinstance(args.get("repo"), str) and args.get("session_id") == "s1"
      and re.fullmatch(r"\d+\.\d+\.\d+", args.get("plugin_version", "")) is not None, args)
check("feature-branch-through: no start fingerprint when the session has none", "start_fingerprint" not in args, args)
check("feature-branch-through: no cwd nor checkout path sent", "cwd" not in args and (clone + os.sep) not in json.dumps(a) and ("\"" + clone + "\"") not in json.dumps(a), args)
check("feature-branch-through: no checkouts to an Ergana not known to take them", "checkouts" not in args, args)

def settled(cwd):
    """Waits for the tool list a hook asked in the background (own-work.py, none kept) to be done."""
    for _ in range(100):
        ps = subprocess.run(["ps", "-eo", "args"], capture_output=True, text=True).stdout
        if not any("server-fields.py" in line and cwd in line for line in ps.split("\n")):
            return
        time.sleep(0.1)


# 1b. an Ergana whose tool list takes `checkouts`, and a session recorded from its start (own-work.py): the
# checkout goes with its branch, origin, the stop's fingerprint and the record's word, never a path
settled(clone)
reset()
srv.calls.clear()
with open(os.path.join(DATA, "server-fields.json"), "w") as f:
    json.dump({"at": time.time(), "ok": True, "fields": {"check_done": ["checkouts"]}}, f)
os.makedirs(os.path.join(DATA, "own"))
with open(os.path.join(DATA, "own", "s1"), "w") as f:
    f.write("complete\n")
out = run(srv.origin, clone)
a = asked(srv)
args = a[0]["params"]["arguments"] if a else {}
check("checkouts: the stop lists the session's checkout, unchanged",
      args.get("checkouts") == [{"branch": "feature/x", "repo": args.get("repo"), "fingerprint": sum_, "empty": False,
                                 "changed": False}], args)
check("checkouts: no path of the checkout in them", ('"' + clone + '"') not in json.dumps(args.get("checkouts"))
      and (clone + os.sep) not in json.dumps(args.get("checkouts")), args)

# 2. a stop with a ready pull request: refused once, then the loop guard lets the continued stop through
reset()
srv.calls.clear()
srv.answer = refuse
out = run(srv.origin, clone)
check("ready-pr: refused with today's line", out == json.dumps(EN, ensure_ascii=False, separators=(",", ":"))
      or json.loads(out or "{}") == EN, out)
check("ready-pr: refused file holds the fingerprint", refused_file() == sum_, refused_file())
check("ready-pr: nothing cleared", cleared_files() == [])
n = len(asked(srv))
out = run(srv.origin, clone, active=True)
check("ready-pr: the continued stop passes", out == "", out)
check("ready-pr: and asks nothing", len(asked(srv)) == n, srv.calls)

# 3. a stop on main with unchecked commits: refused (the server says so)
main_clone = make_clone("onmain")
with open(os.path.join(main_clone, "app.py"), "a") as f:
    f.write("c = 3\n")
git(main_clone, "commit", "-qam", "straight to main")
reset()
srv.calls.clear()
out = run(srv.origin, main_clone)
check("main-unchecked: refused", out and json.loads(out) == EN, out)
check("main-unchecked: the branch sent is main",
      asked(srv) and asked(srv)[0]["params"]["arguments"].get("branch") == "main", srv.calls)

# 4. the start fingerprint is no local exit when the server answers: it decides
reset()
open(os.path.join(DATA, "start", "s1"), "w").write(sum_ + "\n")
srv.calls.clear()
out = run(srv.origin, clone)
check("start-equal: the server is asked and refuses", out and json.loads(out) == EN, out)
args = asked(srv)[0]["params"]["arguments"] if asked(srv) else {}
check("start-equal: start_fingerprint sent", args.get("start_fingerprint") == sum_, args)

# 5. a fingerprint the server cleared is a local exit: no call
reset()
checkout = subprocess.run(["sh", FP, "--key", clone], capture_output=True, text=True).stdout.strip()
open(os.path.join(DATA, "cleared", "s1." + checkout), "w").write(sum_ + "\n")
srv.calls.clear()
out = run(srv.origin, clone)
check("cleared: passes locally", out == "" and srv.calls == [], (out, srv.calls))

# 6. Claude Code older than 2.1.163 gets the block, as before
reset()
srv.answer = refuse
for agent in ("claude-code_2-1-162_agent", ""):
    out = run(srv.origin, clone, agent=agent)
    check("old-claude-code-block:%s" % agent, out and json.loads(out) == BLOCK, out)
    reset()

# 7. the server cannot answer: today's local refusal, once per fingerprint; unchanged since the start passes
bad = {
    "http-500": lambda body: (500, {"error": "boom"}),
    "unknown-field": lambda body: (200, {"jsonrpc": "2.0", "id": 1, "error": {"code": -32602,
                                         "message": "Extra inputs are not permitted: at_stop"}}),
    "tool-error": lambda body: (200, tool_answer({"through": True}, error=True)),
    "no-structured-content": lambda body: (200, {"jsonrpc": "2.0", "id": 1, "result": {
        "content": [{"type": "text", "text": "through"}], "isError": False}}),
    "through-not-a-boolean": lambda body: (200, tool_answer({"through": "yes"})),
}
for name, fn in bad.items():
    reset()
    srv.answer = fn
    out = run(srv.origin, clone)
    check("fallback:%s: refused locally" % name, out and json.loads(out) == EN, out)
    check("fallback:%s: refused file written" % name, refused_file() == sum_, refused_file())
    check("fallback:%s: continued stop passes" % name, run(srv.origin, clone, active=True) == "", "")
reset()
open(os.path.join(DATA, "start", "s1"), "w").write(sum_ + "\n")
srv.answer = bad["http-500"]
check("fallback: unchanged since the start passes", run(srv.origin, clone) == "", "")
# a server slower than the hook's budget: the call is cut off and the local refusal comes within the 15 s
reset()
srv.answer = lambda body: (time.sleep(13), (200, tool_answer({"through": True})))[1]
t0 = time.monotonic()
out = run(srv.origin, clone)
check("fallback:slow-server: refused locally in time", out and json.loads(out) == EN and time.monotonic() - t0 < 14.5,
      (out, time.monotonic() - t0))
srv.stop()
reset()
out = run(srv.origin, clone)
check("fallback:server-down: refused locally", out and json.loads(out) == EN, out)

print("TMP", TMP) if os.environ.get("KEEP") else shutil.rmtree(TMP, ignore_errors=True)
if failed:
    print("FAILED: " + ", ".join(failed))
    sys.exit(1)
