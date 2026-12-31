#!/usr/bin/env python3
"""A commit and a push on one command line: the repository's own checks still run (ergana-hook.py, repo-checks.py),
against a loopback fake Ergana that still lists rule packs on, which nothing asks about:

    python3 tests/commit-push.test.py
"""
import json
import os
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOK = os.path.join(ROOT, "plugins", "ergana", "scripts", "ergana-hook.py")
TMP = os.path.realpath(tempfile.mkdtemp())
HOME = os.path.join(TMP, "home")
failed = []


def check(name, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else ": %s" % (detail,)))
    if not cond:
        failed.append(name)


COMMIT_ANSWER = {"systemMessage": "Ergana › a colleague works on this branch"}


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self):  # http.server's own looks up this address's name, slow on some machines
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class Fake:
    def __init__(self):
        self.calls = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                params = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["params"]
                name, given = params["name"], params["arguments"]
                outer.calls.append((name, given))
                answer = {}
                if name == "plugin_settings":
                    answer = {"rule_packs": [{"pack": "clean"}]}
                elif name == "before_edit":
                    answer = dict(COMMIT_ANSWER, **({"pack_checks": [{"id": "c1"}]} if "pack_folders" in given else {}))
                body = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {
                    "content": [{"type": "text", "text": json.dumps(answer)}]}}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        httpd = Server(("127.0.0.1", 0), H)
        self.origin = "http://127.0.0.1:%d" % httpd.server_address[1]
        threading.Thread(target=httpd.serve_forever, daemon=True).start()

srv = Fake()
stored = os.path.join(HOME, ".config", "ergana", srv.origin.split("//")[1].replace(":", "_"))
os.makedirs(stored, mode=0o700)
with open(os.path.join(stored, "acme"), "w") as f:
    json.dump({"access": "T", "refresh": "R", "expires_at": int(time.time()) + 3600, "origin": srv.origin}, f)
ENV = {"PATH": os.environ["PATH"], "HOME": HOME, "ERGANA_AUTH_TEST": "1", "ERGANA_AUTH_KEYCHAIN": "0",
       "ERGANA_ORIGIN": srv.origin, "LANG": "en_US.UTF-8", "GIT_CONFIG_GLOBAL": "/dev/null",
       "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def git(top, *args):
    subprocess.run(["git", "-C", top, *args], check=True, env=ENV, capture_output=True)


def write(top, files):
    for name, text in files.items():
        path = os.path.join(top, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)


def repo():
    """A checkout on a branch of its own, with one check of its own that refuses a staged file saying FAIL."""
    top = tempfile.mkdtemp(dir=TMP)
    git(top, "init", "-q", "-b", "main")
    write(top, {".ergana": "workspace = acme\ncheck.own = sh check.sh {files}\ncheck.own.files = **/*.py\n",
                "check.sh": '! grep -l FAIL "$@"\n'})
    git(top, "add", "-A")
    git(top, "commit", "-q", "-m", "first")
    git(top, "init", "-q", "--bare", top + ".git")
    git(top, "remote", "add", "origin", "file://" + top + ".git")
    git(top, "push", "-q", "-u", "origin", "main")
    git(top, "remote", "set-head", "origin", "main")
    git(top, "checkout", "-q", "-b", "feat/x")
    return top


def run(top, command):
    """The hook's answer for one Bash call."""
    srv.calls = []
    p = subprocess.run([sys.executable, "-I", HOOK, "before_edit", "90", "agent_type=.agent_type", "agent_id=.agent_id",
                        "command=.tool_input.command"], capture_output=True, text=True, timeout=100, cwd=top,
                       input=json.dumps({"session_id": "s1", "cwd": top, "agent_type": "main", "agent_id": "a1",
                                         "tool_input": {"command": command}}),
                       env=dict(ENV, CLAUDE_PROJECT_DIR=top, CLAUDE_PLUGIN_DATA=os.path.join(TMP, "data")))
    out = json.loads(p.stdout) if p.stdout.strip() else {}
    said = out.get("hookSpecificOutput", {})
    return {"deny": said.get("permissionDecisionReason") if said.get("permissionDecision") == "deny" else None,
            "lines": out.get("systemMessage", "").split("\n"), "stdout": p.stdout, "stderr": p.stderr, "code": p.returncode,
            "sent": [(name, given.get("shell"), "pack_folders" in given) for name, given in srv.calls
                     if name != "report_repo_checks"]}


# -- an older Ergana's packs: asked about by nothing, said by nothing -------------------------------------------------
top = repo()
write(top, {"a.py": "y = 1\n"})
git(top, "add", "-A")
for command, kind in (("git commit -m x && git push", "commit"), ("git push", "push")):
    r = run(top, command)
    check("no pack check and no pack line: " + command, r["code"] == 0 and not r["deny"] and r["sent"] == [("before_edit", kind, False)]
          and COMMIT_ANSWER["systemMessage"] in r["lines"] and "pack" not in r["stdout"] + r["stderr"], r)

# -- the repository's own checks still refuse the commit of the line --------------------------------------------------
write(top, {"a.py": "FAIL\n"})
git(top, "add", "-A")
for command in ("git commit -m x && git push", "git add -A && git commit -m x; git push origin HEAD"):
    r = run(top, command)
    check("the repository's own failing check refuses: " + command, (r["deny"] or "").startswith("Ergana \u203a commit refused"), r)
for crooked in ("timeout - git commit -m x", "timeout", "nice -", "env - git commit -m x && git push", "git commit -m"):
    r = run(top, crooked)
    check("no crash: " + crooked, r["code"] == 0 and "Traceback" not in r["stderr"], r)

shutil.rmtree(TMP, ignore_errors=True)
if failed:
    print("FAILED: " + ", ".join(failed))
    sys.exit(1)
