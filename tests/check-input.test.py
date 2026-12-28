#!/usr/bin/env python3
"""plugins/ergana/scripts/check-input.py: what the plugin adds to the check's calls (tokens, existing_code), against a
loopback fake server (its tool list) and real files:

    python3 tests/check-input.test.py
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
SCRIPTS = os.path.join(ROOT, "plugins", "ergana", "scripts")
SCRIPT = os.path.join(SCRIPTS, "check-input.py")
FP = os.path.join(SCRIPTS, "fingerprint.sh")
TMP = tempfile.mkdtemp()
HOME = os.path.join(TMP, "home")
DATA = os.path.join(TMP, "data")
failed = []


def check(name, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else ": %s" % (detail,)))
    if not cond:
        failed.append(name)


class Fake:
    def __init__(self):
        self.lists = {"begin_check": ["session_id", "existing_code"], "record_check": ["session_id", "tokens"]}
        self.calls = 0
        outer = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length", 0)))
                outer.calls += 1
                tools = [{"name": n, "inputSchema": {"properties": {f: {} for f in fs}}} for n, fs in outer.lists.items()]
                data = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"tools": tools}}).encode()
                self.send_response(200)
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
key = subprocess.run(["sh", FP, "--key", repo], capture_output=True, text=True).stdout.strip()
folder = os.path.join(DATA, "check", "s1." + key)
os.makedirs(folder)
SHA = "a" * 64
with open(os.path.join(folder, "files.json"), "w") as f:
    json.dump({"files": [{"path": "a.py", "sha256": SHA, "chars": 10}]}, f)

projects = os.path.join(TMP, "projects")
os.makedirs(os.path.join(projects, "s1", "subagents"))
main_transcript = os.path.join(projects, "s1.jsonl")
open(main_transcript, "w").write("{}\n")
judge = os.path.join(projects, "s1", "subagents", "agent-J1.jsonl")


def line(msg_id, usage, kind="assistant"):
    return json.dumps({"type": kind, "message": {"id": msg_id, "usage": usage}})


def write_judge(lines):
    open(judge, "w").write("\n".join(lines) + "\n")


def usage(i, w, r, o):
    return {"input_tokens": i, "cache_creation_input_tokens": w, "cache_read_input_tokens": r, "output_tokens": o,
            "iterations": [{"input_tokens": 5}]}


def record(typed=None, transcript=main_transcript, agent="J1"):
    given = {"session_id": "s1", "edit_seq": 1, "diff_sha256": "b" * 64, "verdicts": []}
    given.update(typed or {})
    env = {"PATH": os.environ["PATH"], "HOME": HOME, "ERGANA_AUTH_TEST": "1", "ERGANA_AUTH_KEYCHAIN": "0",
           "ERGANA_ORIGIN": srv.origin, "CLAUDE_PLUGIN_DATA": DATA, "CLAUDE_PROJECT_DIR": repo}
    p = subprocess.run([sys.executable, "-I", SCRIPT, "record_check", "--session", "s1", "--cwd", repo, "--agent-id", agent,
                        "--transcript", transcript], input=json.dumps(given), capture_output=True, text=True, env=env,
                       timeout=60)
    out = json.loads(p.stdout)
    return out["hookSpecificOutput"].get("updatedInput", out)


def forget_fields():
    try:
        os.remove(os.path.join(DATA, fields_file.NAME))
    except OSError:
        pass


# tokens: summed over the judge's messages, one usage per message id (a message is written once per content block)
write_judge([line("m1", usage(2, 1000, 0, 10)), line("m1", usage(2, 1000, 0, 212)), line("m2", usage(1, 50, 1000, 30)),
             line("m3", usage(1, 0, 1050, 7)), line("u1", usage(9, 9, 9, 9), kind="user"), "not json"])
got = record(typed={"tokens": {"input": 1, "cache_write": 1, "cache_read": 1, "output": 1}, "existing_code": True})
check("tokens-summed", got.get("tokens") == {"input": 4, "cache_write": 1050, "cache_read": 2050, "output": 249}, got)
check("agent-typed-existing-code-dropped", "existing_code" not in got, got)
check("only-four-whole-numbers", sorted(got["tokens"]) == ["cache_read", "cache_write", "input", "output"])

# tokens-missing: nothing readable, nothing sent; and what the judge typed never stands in
os.remove(judge)
got = record(typed={"tokens": {"input": 1, "cache_write": 1, "cache_read": 1, "output": 1}})
check("tokens-missing-transcript", "tokens" not in got, got)
os.symlink(os.path.join(TMP, "elsewhere.jsonl"), judge)
open(os.path.join(TMP, "elsewhere.jsonl"), "w").write(line("m1", usage(1, 1, 1, 1)) + "\n")
check("tokens-symlink-refused", "tokens" not in record(), "")
os.remove(judge)
os.mkfifo(judge)
check("tokens-fifo-refused", "tokens" not in record(), "")
os.remove(judge)
write_judge([line("m1", usage(-1, 0, 0, 0))])
check("tokens-negative-refused", "tokens" not in record(), "")
write_judge([line("m1", usage(1, 0, 0, True))])
check("tokens-bool-refused", "tokens" not in record(), "")
write_judge([line("m1", usage(1, 0, 0, 1))])
check("tokens-other-agent-refused", "tokens" not in record(agent="J2"), "")
check("tokens-bad-agent-id-refused", "tokens" not in record(agent="../J1"), "")
check("tokens-from-the-judges-own-transcript", record(transcript=judge).get("tokens") == {"input": 1, "cache_write": 0, "cache_read": 0, "output": 1}, "")

# an Ergana that does not list the field gets none
forget_fields()
srv.lists = {"begin_check": ["session_id"], "record_check": ["session_id"]}
check("old-server-no-tokens", "tokens" not in record(), "")
forget_fields()
srv.lists = {}
check("unknown-server-no-tokens", "tokens" not in record(), "")
check("unknown-server-no-checkouts", "checkouts" not in record(), "")

# an Ergana that takes `checkouts`: the check's own checkout first, counted as changed (its diff is the one judged),
# even when this session's record says it did not change it
forget_fields()
srv.lists = {"record_check": ["session_id", "checkouts"]}
subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty",
                "-m", "one"], check=True)
os.makedirs(os.path.join(DATA, "own"), exist_ok=True)
with open(os.path.join(DATA, "own", "s1"), "w") as f:
    f.write("complete\n")
got = record().get("checkouts")
check("checkouts-own-first-changed-left-out", isinstance(got, list) and len(got) == 1 and "changed" not in got[0]
      and len(got[0].get("fingerprint", "")) == 64 and "branch" in got[0], got)
check("checkouts-no-path", repo not in json.dumps(got), got)

shutil_ok = __import__("shutil").rmtree(TMP, ignore_errors=True)
if failed:
    print("FAILED: " + ", ".join(failed))
    sys.exit(1)
