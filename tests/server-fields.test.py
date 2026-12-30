#!/usr/bin/env python3
"""plugins/ergana/scripts/server-fields.py (and ergana-hook.py tools_list) against a loopback fake server:

    python3 tests/server-fields.test.py

A new field goes only to a server whose tool list shows it; the answer is kept, and a server that cannot answer means
no new field.
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler

sys.dont_write_bytecode = True
import fields_file  # noqa: E402
import loopback  # noqa: E402
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "plugins", "ergana", "scripts", "server-fields.py")
TMP = tempfile.mkdtemp()
HOME = os.path.join(TMP, "home")
DATA = os.path.join(TMP, "data")
failed = []


def check(name, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else ": %s" % (detail,)))
    if not cond:
        failed.append(name)


NEW = {"begin_check": ["session_id", "existing_code", "files"], "record_check": ["session_id", "tokens", "verdicts"],
       "report_session_tokens": ["session_id", "total", "minutes"], "begin_review": ["files", "unread"]}
OLD = {"begin_check": ["session_id", "files"], "record_check": ["session_id", "verdicts"],
       "report_session_tokens": ["session_id", "total"], "begin_review": ["files"]}


class Fake:
    def __init__(self):
        self.calls = []
        self.props = NEW
        self.status = 200
        self.more = []
        outer = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
                outer.calls.append(body)
                tools = [{"name": n, "inputSchema": {"properties": {f: {} for f in fs}}} for n, fs in outer.props.items()]
                tools += outer.more
                tools.append({"name": "other", "inputSchema": {"properties": {"existing_code": {}}}})
                data = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"tools": tools}}).encode()
                self.send_response(outer.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.httpd = loopback.Server(("127.0.0.1", 0), H)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.origin = "http://127.0.0.1:%d" % self.port
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()


srv = Fake()
cfg = os.path.join(HOME, ".config", "ergana", "127.0.0.1_%d" % srv.port)
os.makedirs(cfg, mode=0o700)
with open(os.path.join(cfg, "acme"), "w") as f:
    json.dump({"access": "T", "refresh": "R", "expires_at": int(time.time()) + 3600, "origin": srv.origin}, f)
repo = os.path.join(TMP, "repo")
subprocess.run(["git", "init", "-q", repo], check=True)
with open(os.path.join(repo, ".ergana"), "w") as f:
    f.write("workspace = acme\n")


def fields():
    env = {"PATH": os.environ["PATH"], "HOME": HOME, "ERGANA_AUTH_TEST": "1", "ERGANA_AUTH_KEYCHAIN": "0",
           "ERGANA_ORIGIN": srv.origin, "CLAUDE_PLUGIN_DATA": DATA, "CLAUDE_PROJECT_DIR": repo}
    p = subprocess.run([sys.executable, "-I", SCRIPT, "s1", repo], capture_output=True, text=True, env=env, timeout=40)
    return json.loads(p.stdout or "null")


def forget():
    try:
        os.remove(os.path.join(DATA, fields_file.NAME))
    except OSError:
        pass


got = fields()
check("new-server: the fields it lists", got == {"begin_check": ["existing_code"], "record_check": ["tokens"],
                                              "report_session_tokens": ["minutes"], "begin_review": ["unread"]}, got)
check("new-server: one tools/list call, no tool called", [c["method"] for c in srv.calls] == ["tools/list"], srv.calls)
fields()
check("new-server: the answer is kept", len(srv.calls) == 1, len(srv.calls))
mode = os.stat(os.path.join(DATA, fields_file.NAME)).st_mode & 0o777
check("cache file is private", mode == 0o600, oct(mode))

# A session still on an older plugin asks for fewer fields, and writes its answer in the file of its own version.
forget()
srv.calls.clear()
for name, days in (("server-fields.json", 0), ("server-fields-0.1.0.json", 0), ("server-fields-0.0.9.json", 8)):
    with open(os.path.join(DATA, name), "w") as f:
        json.dump({"at": time.time(), "ok": True, "fields": {"record_check": ["tokens"]}}, f)
    os.utime(os.path.join(DATA, name), (time.time() - days * 86400,) * 2)
got = fields()
check("another version's answer is not this one's", got.get("report_session_tokens") == ["minutes"] and len(srv.calls) == 1, got)
check("another version's answer stays, an old one goes", sorted(n for n in os.listdir(DATA) if n.startswith("server-fields"))
      == sorted(["server-fields.json", "server-fields-0.1.0.json", fields_file.NAME]), os.listdir(DATA))
srv.calls.clear()
srv.calls.append(None)

forget()
srv.props = OLD
got = fields()
check("old-server: no new field", got == {"begin_check": [], "record_check": [], "report_session_tokens": [], "begin_review": []}, got)

# Which files each Reviewer reads (review-input.py): Ergana's to say, in begin_review's `_meta`.
forget()
srv.more = [{"name": "begin_review", "inputSchema": {"properties": {}}, "_meta": {"ergana/reviewerFiles": {
    "wcag": [".tsx", "web/"], "empty": [], "bad": "x", "worse": [".a", 1], "../up": [".b"]}}}]
got = fields()
check("reviewers-files: the well-formed ones", {k: v for k, v in got.items() if k.startswith("begin_review:")}
      == {"begin_review:wcag": [".tsx", "web/"]}, got)
srv.more = [{"name": "begin_review", "_meta": {"ergana/reviewerFiles": [1]}}]
forget()
check("reviewers-files: another shape says nothing", not any(k.startswith("begin_review:") for k in fields()))
srv.more = []
del srv.calls[-2:]

forget()
srv.status = 500
got = fields()
check("server-error: no new field", got == {}, got)
srv.status, srv.props = 200, NEW
got = fields()
check("server-error: not asked again at once", got == {} and len(srv.calls) == 3, (got, len(srv.calls)))

if failed:
    print("FAILED: " + ", ".join(failed))
    sys.exit(1)
