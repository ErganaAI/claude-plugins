#!/usr/bin/env python3
"""plugins/ergana/scripts/relay-register.sh: the session's relay key given to Ergana by the plugin itself, against a
loopback server: sent once per key, in the request's body only, never printed, again after a failure.

    python3 tests/relay-register.test.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler

sys.dont_write_bytecode = True
import loopback  # noqa: E402
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "plugins", "ergana", "scripts", "relay-register.sh")
TMP = tempfile.mkdtemp()
HOME, DATA = os.path.join(TMP, "home"), os.path.join(TMP, "data")
INBOX = os.path.join(DATA, "inbox")
os.makedirs(HOME)
os.makedirs(INBOX)
KEY = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQ"
failed, calls, procs = [], [], []
answer = {"status": 200, "text": '{"ok":true}', "error": False}


def check(name, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else ": %s" % (detail,)))
    if not cond:
        failed.append(name)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        calls.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        # while the hook waits for this answer, its command lines (Linux only)
        for p in os.listdir("/proc") if os.path.isdir("/proc") else []:
            try:
                with open("/proc/%s/cmdline" % p, "rb") as f:
                    procs.append(f.read())
            except OSError:
                pass
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {
            "content": [{"type": "text", "text": answer["text"]}], "isError": answer["error"]}}).encode()
        self.send_response(answer["status"])
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


httpd = loopback.Server(("127.0.0.1", 0), H)
threading.Thread(target=httpd.serve_forever, daemon=True).start()
origin = "http://127.0.0.1:%d" % httpd.server_address[1]
where = os.path.join(HOME, ".config", "ergana", origin.split("//")[1].replace(":", "_"))
os.makedirs(where, mode=0o700)
with open(os.path.join(where, "acme"), "w") as f:
    json.dump({"access": "T", "refresh": "R", "expires_at": int(time.time()) + 3600, "origin": origin}, f)
repo = os.path.join(TMP, "repo")
subprocess.run(["git", "init", "-q", "-b", "main", repo], check=True)
with open(os.path.join(repo, ".ergana"), "w") as f:
    f.write("workspace = acme\n")


def key(value=KEY, sid="s1"):
    with open(os.path.join(INBOX, sid + ".key"), "w") as f:
        f.write(value + "\n")


def run(sid="s1", data=True):
    env = {"PATH": os.environ["PATH"], "HOME": HOME, "ERGANA_AUTH_TEST": "1", "ERGANA_AUTH_KEYCHAIN": "0",
           "ERGANA_ORIGIN": origin, "LANG": "en", "GIT_CONFIG_GLOBAL": "/dev/null", "CLAUDE_PROJECT_DIR": repo}
    if data:
        env["CLAUDE_PLUGIN_DATA"] = DATA
    hook = {"session_id": sid, "cwd": repo, "tool_name": "mcp__plugin_ergana_ergana__report_step",
            "tool_input": {"session_id": "other", "relay_key": "evil"}}
    n = len(calls)
    p = subprocess.run(["sh", SCRIPT], input=json.dumps(hook, separators=(",", ":")), capture_output=True, text=True,
                       env=env, cwd=repo, timeout=30)
    return p, calls[n:]


def quiet(p):
    return p.returncode == 0 and p.stdout == "" and p.stderr == ""


p, c = run()
check("no-key-no-call", quiet(p) and not c, (p, c))
key("short")
p, c = run()
check("malformed-no-call", quiet(p) and not c, (p, c))
key()
p, c = run(data=False)
check("no-data-folder-no-call", quiet(p) and not c, (p, c))

answer["status"] = 500
p, c = run()
check("failure-is-silent", quiet(p) and len(c) == 1, (p, c))
answer.update(status=200, error=True, text="no " + KEY)
p, c = run()
check("refusal-is-silent-and-tried-again", quiet(p) and len(c) == 1, (p, c))
answer.update(error=False, text='{"ok":true}')
p, c = run()
args = c[0]["params"]["arguments"] if c else {}
check("registers", quiet(p) and len(c) == 1 and c[0]["params"]["name"] == "report_step", (p, c))
check("sends-this-sessions-key-only", {k: v for k, v in args.items() if k != "plugin_version"}
      == {"session_id": "s1", "relay_key": KEY}, args)
check("key-on-no-command-line", not any(KEY.encode() in x for x in procs))
p, c = run()
check("once-per-key", quiet(p) and not c, (p, c))
key("B" * 43)
p, c = run()
check("a-new-key-is-registered", quiet(p) and len(c) == 1 and c[0]["params"]["arguments"]["relay_key"] == "B" * 43, c)

shutil.rmtree(TMP, ignore_errors=True)
sys.exit(1 if failed else 0)
