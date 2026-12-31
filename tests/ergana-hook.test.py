#!/usr/bin/env python3
"""plugins/ergana/scripts/ergana-hook.py against loopback fake servers, a throwaway HOME (no Keychain), a git
repository with .ergana and a stored secret:

    python3 tests/ergana-hook.test.py
"""
import json
import re
import os
import shlex
import shutil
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
SCRIPT = os.path.join(ROOT, "plugins", "ergana", "scripts", "ergana-hook.py")
VERSION = json.load(open(os.path.join(ROOT, "plugins", "ergana", ".claude-plugin", "plugin.json")))["version"]
TMP = tempfile.mkdtemp()
HOME = os.path.join(TMP, "home")
os.mkdir(HOME)
failed = []


def check(name, cond, detail=""):
    if cond:
        print("ok   " + name)
    else:
        print("FAIL %s: %s" % (name, detail))
        failed.append(name)


def last(srv):
    return srv.calls[-1] if srv.calls else {"body": {"params": {"arguments": {}}}, "headers": {}}


class Fake:
    """An /mcp and /oauth/token server. `mcp` is (status, body bytes, extra headers) or a function of the handler."""

    def __init__(self):
        self.calls = []
        self.token_calls = 0
        self.mcp = None
        self.renew_delay = 0
        self.next_access = "NEW-1"
        outer = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def reply(self, code, body, headers=()):
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                for k, v in headers:
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                n = int(self.headers.get("Content-Length", 0))
                raw = self.rfile.read(n)
                if self.path == "/oauth/token":
                    outer.token_calls += 1
                    time.sleep(outer.renew_delay)
                    return self.reply(200, json.dumps({
                        "access_token": outer.next_access, "refresh_token": "REFRESH-%d" % outer.token_calls,
                        "expires_in": 3600}).encode(), [("Content-Type", "application/json")])
                outer.calls.append({"path": self.path, "headers": dict(self.headers), "body": json.loads(raw)})
                m = outer.mcp
                if callable(m):
                    return m(self)
                self.reply(*m)

        self.httpd = loopback.Server(("127.0.0.1", 0), H)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.origin = "http://127.0.0.1:%d" % self.port
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()


def ok_body(text="{}", is_error=False):
    return json.dumps({"jsonrpc": "2.0", "id": 1, "result": {
        "content": [{"type": "text", "text": text}], "isError": is_error}}).encode()


def json_reply(code, obj):
    return (code, json.dumps(obj).encode(), [("Content-Type", "application/json")])


def store(origin, slug="acme", access="TOKEN-1", expires_in=3600):
    d = os.path.join(HOME, ".config", "ergana", origin.split("//")[1].replace(":", "_"))
    os.makedirs(d, mode=0o700, exist_ok=True)
    with open(os.path.join(d, slug), "w") as f:
        json.dump({"access": access, "refresh": "REFRESH-0", "expires_at": int(time.time()) + expires_in,
                   "origin": origin}, f)


def repo(workspace="acme"):
    p = tempfile.mkdtemp(dir=TMP)
    subprocess.run(["git", "init", "-q", "-b", "main", p], check=True)
    if workspace:
        with open(os.path.join(p, ".ergana"), "w") as f:
            f.write("workspace = %s\n" % workspace)
    return p


def run(origin, cwd, args, lang="en", timeout=10, hook=None, extra_env=None, tool="before_edit"):
    env = {"PATH": os.environ["PATH"], "HOME": HOME, "ERGANA_AUTH_TEST": "1", "ERGANA_AUTH_KEYCHAIN": "0",
           "ERGANA_ORIGIN": origin, "LANG": lang, "GIT_CONFIG_GLOBAL": "/dev/null", "CLAUDE_PROJECT_DIR": cwd}
    env.update(extra_env or {})
    hook = {"session_id": "s1", "cwd": cwd, "tool_input": {"file_path": "/x/y.py"}, "agent_type": "main"} \
        if hook is None else hook
    t0 = time.monotonic()
    p = subprocess.run([sys.executable, "-I", SCRIPT, tool, str(timeout)] + args,
                       input=json.dumps(hook), capture_output=True, text=True, env=env, cwd=cwd,
                       timeout=timeout + 10)
    return p, time.monotonic() - t0


EDIT = ["agent_type=.agent_type", "file_path=.tool_input.file_path"]
srv = Fake()
srv.mcp = (200, ok_body("hello"), [("Content-Type", "application/json")])
store(srv.origin)
r = repo()

# 1 before_edit: arguments, headers, text unchanged
p, _ = run(srv.origin, r, EDIT)
c = srv.calls[-1] if srv.calls else {"body": {}, "headers": {}, "path": ""}
args = c["body"].get("params", {}).get("arguments")
check("call-shape", c["path"] == "/mcp" and c["body"].get("method") == "tools/call"
      and c["body"]["params"]["name"] == "before_edit" and c["body"].get("jsonrpc") == "2.0", c)
check("call-arguments", args == {"session_id": "s1", "agent_type": "main", "file_path": "/x/y.py",
                                 "plugin_version": VERSION}, args)
h = {k.lower(): v for k, v in c["headers"].items()}
check("call-headers", h.get("x-ergana-workspace") == "acme" and h.get("authorization") == "Bearer TOKEN-1", h)
check("call-branch", h.get("x-ergana-branch") == "main", h)
check("call-content-type", h.get("content-type") == "application/json"
      and h.get("accept") == "application/json, text/event-stream"
      and h.get("user-agent") == "ergana-plugin/" + VERSION, h)
check("stdout-text", p.returncode == 0 and p.stdout == "hello" and p.stderr == "", (p.returncode, p.stdout, p.stderr))

# 2 missing agent_type, 3 list passes as a list, literal value
run(srv.origin, r, EDIT, hook={"session_id": "s1", "tool_input": {"file_path": "/a"}})
a = last(srv)["body"]["params"]["arguments"]
check("missing-left-out", a.get("file_path") == "/a" and "agent_type" not in a, a)
run(srv.origin, r, ["background_tasks=.background_tasks", "state=working"],
    hook={"session_id": "s1", "background_tasks": [{"id": "a"}, {"id": "b"}]})
a = last(srv)["body"]["params"]["arguments"]
check("list-and-literal", a.get("background_tasks") == [{"id": "a"}, {"id": "b"}] and a.get("state") == "working", a)
n = len(srv.calls)
p, _ = run(srv.origin, r, EDIT, hook={"agent_type": "x"})
check("no-session", p.returncode == 0 and p.stdout == "" and p.stderr == "" and len(srv.calls) == n)

# 4 expired token renewed, then a rotation between two calls
store(srv.origin, access="OLD", expires_in=-10)
srv.token_calls = 0
p, _ = run(srv.origin, r, EDIT)
check("renewed", p.returncode == 0 and srv.token_calls == 1
      and last(srv)["headers"].get("Authorization") == "Bearer NEW-1", (p.stderr, srv.token_calls))
store(srv.origin, access="ROTATED", expires_in=3600)
run(srv.origin, r, EDIT)
check("second-rotation", last(srv)["headers"].get("Authorization") == "Bearer ROTATED")

# 4b three hooks at once on one expired token: one renewal
store(srv.origin, access="OLD", expires_in=-10)
srv.token_calls = 0
srv.renew_delay = 0.5
n = len(srv.calls)
res = []
ths = [threading.Thread(target=lambda: res.append(run(srv.origin, r, EDIT, timeout=15))) for _ in range(3)]
[x.start() for x in ths]
[x.join() for x in ths]
srv.renew_delay = 0
auths = [x["headers"].get("Authorization") for x in srv.calls[n:]]
check("parallel-renewal", srv.token_calls == 1 and auths == ["Bearer NEW-1"] * 3
      and all(x[0].returncode == 0 for x in res), (srv.token_calls, auths, [x[0].stderr for x in res]))

# 5 errors
store(srv.origin)
srv.mcp = json_reply(401, {"error": "invalid_token", "error_description": "Jeton refusé par Ergana"})
p, _ = run(srv.origin, r, EDIT)
check("401-description", p.returncode == 1 and p.stderr.strip() == "Jeton refusé par Ergana" and p.stdout == "", p.stderr)
srv.mcp = json_reply(401, {"error": "invalid_token"})
p, _ = run(srv.origin, r, EDIT)
check("401-fixed-en", p.returncode == 1 and p.stderr.strip() == "Ergana › sign-in refused: /ergana:login", p.stderr)
p, _ = run(srv.origin, r, EDIT, lang="fr_FR.UTF-8")
check("401-fixed-fr", p.returncode == 1 and p.stderr.strip() == "Ergana › connexion refusée : /ergana:login", p.stderr)
srv.mcp = (401, b"Unauthorized", [])
p, _ = run(srv.origin, r, EDIT)
check("401-bare", p.returncode == 1 and "sign-in refused" in p.stderr, p.stderr)
srv.mcp = json_reply(403, {"error": "workspace_mismatch", "error_description": "Autre espace"})
p, _ = run(srv.origin, r, EDIT)
check("403-description", p.returncode == 1 and p.stderr.strip() == "Autre espace", p.stderr)
srv.mcp = (500, b"boom", [])
p, _ = run(srv.origin, r, EDIT)
check("http-status", p.returncode == 1 and "500" in p.stderr and "boom" not in p.stderr, p.stderr)
# a workspace with no token (a committed .ergana, not signed in on this machine): nothing is sent, nothing
# said, on every hook (0.21.5): session start says it once
srv.mcp = json_reply(401, {"error": "invalid_token", "error_description": "Espace non connecté"})
n = len(srv.calls)
p, _ = run(srv.origin, repo("nobody"), EDIT)
check("not-connected", p.returncode == 0 and p.stdout == "" and p.stderr == "" and len(srv.calls) == n,
      (p.stderr, srv.calls[n:]))
# every hook of hooks.json that calls Ergana, in a repository with a committed .ergana not signed in here
nobody = repo("nobody")
subprocess.run(["git", "-C", nobody, "add", ".ergana"], check=True)
hooks = json.load(open(os.path.join(ROOT, "plugins", "ergana", "hooks", "hooks.json")))["hooks"]
calls = [(event, h["command"].split(None, 3)[3]) for event, groups in hooks.items() for g in groups
         for h in g["hooks"] if "ergana-hook.py" in h["command"]]
check("not-connected-hooks-found", len(calls) >= 10, calls)
for event, words in calls:
    tool, timeout, *fields = shlex.split(words)
    hook = {"session_id": "s1", "cwd": nobody, "hook_event_name": event, "agent_id": "a1", "agent_type": "main",
            "tool_input": {"file_path": os.path.join(nobody, "x.py"), "questions": []}, "background_tasks": [],
            "tool_response": {"task_type": "local_agent", "task_id": "a1", "agentId": "a1"}}
    n = len(srv.calls)
    p, _ = run(srv.origin, nobody, fields, hook=hook, tool=tool, timeout=float(timeout))
    check("not-connected-%s-%s" % (event, tool), p.returncode == 0 and p.stdout == "" and p.stderr == ""
          and len(srv.calls) == n, (p.returncode, p.stderr, srv.calls[n:]))
# no .ergana, no workspace: nothing is sent
shutil.rmtree(os.path.join(HOME, ".config"))
n = len(srv.calls)
p, _ = run(srv.origin, repo(None), EDIT)
check("no-workspace", p.returncode == 0 and p.stdout == "" and p.stderr == "" and len(srv.calls) == n, (p.stderr, len(srv.calls) - n))
store(srv.origin)

# 6 isError
srv.mcp = (200, ok_body("Règle refusée", True), [])
p, _ = run(srv.origin, r, EDIT)
check("is-error", p.returncode == 1 and p.stderr.strip() == "Règle refusée" and p.stdout == "", (p.stdout, p.stderr))
srv.mcp = (200, ok_body("x" * 1000, True), [])
p, _ = run(srv.origin, r, EDIT)
check("cut-300", len(p.stderr.strip()) == 300, len(p.stderr))

# 7 down, stalled, trickling
dead = "http://127.0.0.1:1"  # nothing listens there, nor can a suite beside this one
store(dead)
p, _ = run(dead, r, EDIT)
check("unreachable", p.returncode == 1 and p.stderr.strip() == "Ergana › server unreachable", p.stderr)


def stall(hd):
    time.sleep(8)


def trickle(hd):
    hd.send_response(200)
    hd.send_header("Content-Length", "100000")
    hd.end_headers()
    for _ in range(40):
        try:
            hd.wfile.write(b"x")
            hd.wfile.flush()
        except OSError:
            return
        time.sleep(0.3)


for name, fn in (("stalled", stall), ("trickling", trickle)):
    srv.mcp = fn
    p, dt = run(srv.origin, r, EDIT, timeout=5)
    check("too-slow-" + name, p.returncode == 1 and p.stderr.strip() == "Ergana › server too slow" and dt < 5.5,
          (p.stderr, dt))
p, _ = run(srv.origin, r, EDIT, lang="fr", timeout=5)
check("too-slow-fr", "trop lent" in p.stderr, p.stderr)

# the alarm and the socket's timeout come at the same moment: an alarm during the failure's line is no crash
race = """
import importlib.util, sys, time, urllib.request
spec = importlib.util.spec_from_file_location("hook", sys.argv.pop(1))
hook = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hook)
class Late:
    def open(self, req, timeout):
        raise TimeoutError("timed out")
urllib.request.build_opener = lambda *a: Late()
say = hook.say
hook.say = lambda key: (time.sleep(1.5), say(key))[1]
hook.ask("before_edit", "http://127.0.0.1:9/mcp", {}, {}, "", "", time.monotonic() + 1.2)
"""
p = subprocess.run([sys.executable, "-I", "-c", race, SCRIPT], capture_output=True, text=True, timeout=30,
                   env={"PATH": os.environ["PATH"], "HOME": HOME, "LANG": "en"})
check("too-slow-both-timeouts", p.returncode == 1 and p.stderr.strip() == "Ergana › server too slow", p.stderr)

# 8 unreadable
srv.mcp = (200, b"<html>SECRET-BODY</html>", [])
p, _ = run(srv.origin, r, EDIT)
check("non-json", p.returncode == 1 and p.stderr.strip() == "Ergana › unreadable answer", p.stderr)
srv.mcp = (200, ok_body("y" * (1024 * 1024 + 10)), [])
p, _ = run(srv.origin, r, EDIT)
check("over-1mb", p.returncode == 1 and p.stderr.strip() == "Ergana › unreadable answer" and p.stdout == "", (p.stderr[:80], len(p.stdout)))

# review L1-L4: isError is optional (MCP: false by default); a JSON-RPC error says its message; a lone
# surrogate or a non-string cwd gives no traceback; control characters never reach the line shown
srv.mcp = (200, json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": "{}"}]}}).encode(), [])
p, _ = run(srv.origin, r, EDIT)
check("is-error-optional", p.returncode == 0 and p.stdout == "{}", (p.stdout, p.stderr))
srv.mcp = json_reply(200, {"jsonrpc": "2.0", "id": 1, "error": {"code": -32602, "message": "Invalid params: file_path"}})
p, _ = run(srv.origin, r, EDIT)
check("rpc-error", p.returncode == 1 and p.stderr.strip() == "Ergana › Invalid params: file_path", p.stderr)
srv.mcp = (200, b'{"jsonrpc":"2.0","id":1,"result":{"content":[{"type":"text","text":"a\\ud800b"}],"isError":false}}', [])
p, _ = run(srv.origin, r, EDIT)
check("lone-surrogate", p.returncode == 0 and "Traceback" not in p.stderr, p.stderr[-200:])
srv.mcp = (200, ok_body("{}"), [])
p, _ = run(srv.origin, r, EDIT, hook={"session_id": "s1", "cwd": 7}, extra_env={"CLAUDE_PROJECT_DIR": ""})
check("cwd-not-a-string", "Traceback" not in p.stderr, p.stderr[-200:])
srv.mcp = (200, ok_body("bad\x1b[31m red\x07", True), [])
p, _ = run(srv.origin, r, EDIT)
check("no-control-chars", p.returncode == 1 and p.stderr.strip() == "bad[31m red", repr(p.stderr))

# 9 the token never leaks; a redirect is not followed
other = Fake()
other.mcp = (200, ok_body(), [])
srv.mcp = (302, b"", [("Location", other.origin + "/mcp")])
p, _ = run(srv.origin, r, EDIT)
check("redirect-not-followed", p.returncode == 1 and p.stderr.strip() == "Ergana › redirected, request not followed"
      and not other.calls and p.stdout == "", (p.stderr, other.calls))
srv.mcp = (200, ok_body("fine"), [])
store(srv.origin, access="SECRET-TOKEN-XYZ")
# the script's children are watched from outside: sample the process table while a slow call runs
srv.mcp = lambda hd: (time.sleep(1.5), hd.reply(200, ok_body("fine")))
seen = []
done = threading.Event()


def sample():
    while not done.is_set():
        seen.append(subprocess.run(["ps", "-axww", "-o", "args="], capture_output=True, text=True).stdout)
        time.sleep(0.1)


th = threading.Thread(target=sample)
th.start()
p, _ = run(srv.origin, r, EDIT)
done.set()
th.join()
check("token-not-in-argv", p.stdout == "fine" and "SECRET-TOKEN-XYZ" not in "".join(seen) and bool(seen))
check("token-not-in-output", "SECRET-TOKEN-XYZ" not in p.stdout + p.stderr and p.stdout == "fine", (p.stdout, p.stderr))
check("token-sent", last(srv)["headers"].get("Authorization") == "Bearer SECRET-TOKEN-XYZ")

# H2: a test never reaches production: no ERGANA_ORIGIN, or one on app.ergana.ai, fails before the helper
for o in ("", "https://app.ergana.ai", "https://App.Ergana.ai:443", "https://app.ergana.ai.", "http://evil.example"):
    n = len(srv.calls)
    p, _ = run(o, r, EDIT)
    check("test-mode-never-production %r" % o, p.returncode == 1 and "never production" in p.stderr
          and p.stdout == "" and len(srv.calls) == n, (p.returncode, p.stderr))

# U: session_state says whether the session is unattended (a boolean, never an environment value); no other tool does
for name, env, want in (("sdk-cli", {"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"}, True),
                        ("cli-flag", {"CLAUDE_CODE_ENTRYPOINT": "cli", "ERGANA_UNATTENDED": "1"}, True),
                        ("sdk-ts", {"CLAUDE_CODE_ENTRYPOINT": "sdk-ts"}, False),
                        ("cli", {"CLAUDE_CODE_ENTRYPOINT": "cli"}, False),
                        ("flag-not-1", {"ERGANA_UNATTENDED": "0"}, False)):
    run(srv.origin, r, ["state=working"], tool="session_state", extra_env=env)
    a = last(srv)["body"]["params"]["arguments"]
    check("unattended-" + name, a.get("unattended") is want and a.get("state") == "working", a)
run(srv.origin, r, EDIT, extra_env={"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"})
check("unattended-before_edit-none", "unattended" not in last(srv)["body"]["params"]["arguments"])

# W: session_state says where the session runs: app and place from fixed sets, the host's first label only on the
# person's own machine or over SSH; never an environment value; no other tool sends them
docker = os.path.exists("/.dockerenv")  # a container running the tests is a dev container to the script
bare = "devcontainer" if docker else "local"
for name, env, app, place in (
        ("vscode-devcontainer", {"CLAUDE_CODE_ENTRYPOINT": "claude-vscode", "REMOTE_CONTAINERS": "true"},
         "vscode", "devcontainer"),
        ("cursor", {"CLAUDE_CODE_ENTRYPOINT": "claude-vscode", "CURSOR_TRACE_ID": "x"}, "cursor", bare),
        ("iterm", {"CLAUDE_CODE_ENTRYPOINT": "cli", "TERM_PROGRAM": "iTerm.app"}, "iterm", bare),
        ("ssh", {"CLAUDE_CODE_ENTRYPOINT": "cli", "TERM_PROGRAM": "tmux", "SSH_CONNECTION": "1 2 3 4"},
         "terminal", "devcontainer" if docker else "ssh"),
        ("codespace", {"CLAUDE_CODE_ENTRYPOINT": "cli", "CODESPACES": "true"}, "terminal", "codespace"),
        # Claude Code on the web, and a CI runner, before a codespace (Q59 faces, 2 Dec 2026)
        ("remote", {"CLAUDE_CODE_ENTRYPOINT": "cli", "CLAUDE_CODE_REMOTE": "true", "CODESPACES": "true"},
         "terminal", "remote"),
        ("ci", {"CLAUDE_CODE_ENTRYPOINT": "sdk-cli", "CI": "true", "CODESPACES": "true"}, "headless", "ci"),
        ("jetbrains", {"TERMINAL_EMULATOR": "JetBrains-JediTerm"}, "jetbrains", bare),
        ("headless", {"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"}, "headless", bare)):
    run(srv.origin, r, ["state=working"], tool="session_state", extra_env=env)
    a = last(srv)["body"]["params"]["arguments"]
    named = place in ("local", "ssh")
    check("where-" + name, (a.get("app"), a.get("place")) == (app, place)
          and ("host" in a) == named and (not named or re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", a["host"])), a)
run(srv.origin, r, EDIT, extra_env={"CLAUDE_CODE_ENTRYPOINT": "claude-vscode"})
check("where-before_edit-none", not {"app", "place", "host"} & set(last(srv)["body"]["params"]["arguments"]))

# S: session_agent sends the subagent's id, type, description and background flag as the hook input gives them, and
# never says a word, even when Ergana does not serve the tool yet (an older server) or cannot be reached
AGENT = ["event=described", "agent_id=.tool_response.agentId", "agent_type=.tool_input.subagent_type",
         "description=.tool_input.description", "background=.tool_input.run_in_background"]
described = {"session_id": "s1", "tool_name": "Agent", "tool_input": {
    "description": "Map Aha! fields", "prompt": "secret prompt", "subagent_type": "general-purpose",
    "run_in_background": True}, "tool_response": {"status": "async_launched", "agentId": "ac25c675b76b584a3"}}
srv.mcp = (200, ok_body("{}"), [("Content-Type", "application/json")])
p, _ = run(srv.origin, r, AGENT, tool="session_agent", hook=described)
a = last(srv)["body"]["params"]["arguments"]
check("agent-arguments", a == {"session_id": "s1", "event": "described", "agent_id": "ac25c675b76b584a3",
                               "agent_type": "general-purpose", "description": "Map Aha! fields",
                               "background": True, "plugin_version": VERSION}, a)
check("agent-no-prompt", "secret prompt" not in json.dumps(last(srv)["body"]))
# S1: agent-seen.sh, the whole way: the session's own agent sends the session's id and the version alone, once a minute;
# a subagent its id and type; never the tool, its input or a path; never a word
SEEN = os.path.join(os.path.dirname(SCRIPT), "agent-seen.sh")
seen_data = os.path.join(TMP, "seen-data")


def seen(**more):
    n = len(srv.calls)
    hook = {"session_id": "s1", "cwd": r, "permission_mode": "default", **more, "hook_event_name": "PostToolUse",
            "tool_name": "Bash", "tool_input": {"command": "secret command"}, "tool_response": {"stdout": "secret"}}
    env = {"PATH": os.environ["PATH"], "HOME": HOME, "ERGANA_AUTH_TEST": "1", "ERGANA_AUTH_KEYCHAIN": "0",
           "ERGANA_ORIGIN": srv.origin, "LANG": "en", "GIT_CONFIG_GLOBAL": "/dev/null", "CLAUDE_PROJECT_DIR": r,
           "CLAUDE_PLUGIN_DATA": seen_data}
    p = subprocess.run(["sh", SEEN], input=json.dumps(hook, separators=(",", ":")), capture_output=True, text=True,
                       env=env, cwd=r, timeout=20)
    check("seen-quiet", (p.returncode, p.stdout, p.stderr) == (0, "", ""), p)
    return [c["body"]["params"] for c in srv.calls[n:]]


sent = seen(agent_type="reviewer")  # a session started with --agent names its type, and no id
check("seen-failed-tool-too", "agent-seen.sh" in json.dumps(json.load(open(os.path.join(
    ROOT, "plugins", "ergana", "hooks", "hooks.json")))["hooks"]["PostToolUseFailure"]))
check("seen-own-agent", [c["name"] for c in sent] == ["session_agent"] and sent[0]["arguments"] == {
    "session_id": "s1", "event": "seen", "plugin_version": VERSION}, sent)
check("seen-once-a-minute", seen() == [])
os.utime(os.path.join(seen_data, "agents", "s1"), (1, 1))
check("seen-again-after-a-minute", len(seen()) == 1)
sent = seen(agent_id="a6fef1ed3ba23feb1", agent_type="Explore")
check("seen-subagent", len(sent) == 1 and sent[0]["arguments"] == {
    "session_id": "s1", "event": "seen", "agent_id": "a6fef1ed3ba23feb1", "agent_type": "Explore",
    "plugin_version": VERSION}, sent)
os.utime(os.path.join(seen_data, "agents", "s1"), (1, 1))
check("seen-invalid-agent-nothing", seen(agent_id="../evil") == [])
# S2: what the agent said of a subagent it starts (agent-said.py, PreToolUse) goes with that subagent's start, the
# oldest of its type first, once, and never the prompt; a description nobody took in a minute is dropped (#2461)
SAID = os.path.join(os.path.dirname(SCRIPT), "agent-said.py")
said_data = os.path.join(TMP, "said-data")
START = ["event=start", "agent_id=.agent_id", "agent_type=.agent_type"]


def say_agent(sid="s1", **asked):
    p = subprocess.run([sys.executable, "-I", SAID], text=True, capture_output=True,
                       input=json.dumps({"session_id": sid, "tool_name": "Agent", "tool_input": asked}),
                       env={"CLAUDE_PLUGIN_DATA": said_data, "PATH": os.environ["PATH"]})
    check("agent-said-silent", p.returncode == 0 and p.stdout == "" and p.stderr == "", (p.returncode, p.stdout, p.stderr))


def start_agent(agent, kind, sid="s1"):
    run(srv.origin, r, START, tool="session_agent", extra_env={"CLAUDE_PLUGIN_DATA": said_data},
        hook={"session_id": sid, "agent_id": agent, "agent_type": kind})
    return last(srv)["body"]["params"]["arguments"]


say_agent(description="Map Aha! fields", prompt="secret prompt", run_in_background=False)
say_agent(description="Find the routes", prompt="secret prompt", subagent_type="Explore")
say_agent(description="Read the tests", prompt="secret prompt", subagent_type="general-purpose")
a = start_agent("a1", "Explore")
check("start-described-by-type", a.get("description") == "Find the routes" and "background" not in a, a)
check("said-other-session", "description" not in start_agent("a9", "general-purpose", sid="s2"))
a = start_agent("a2", "general-purpose")
check("start-described-oldest-first", a.get("description") == "Map Aha! fields" and a.get("background") is False, a)
check("start-described-next", start_agent("a3", "general-purpose").get("description") == "Read the tests")
check("start-described-once", "description" not in start_agent("a4", "general-purpose"))
kept = os.path.join(said_data, "said", "s1.json")
check("said-nothing-left-on-disk", not os.path.exists(kept))
stale = os.path.join(said_data, "said", "ended.json")
open(stale, "w").write("[]")
os.utime(stale, (1, 1))
say_agent(description="Never started", prompt="secret prompt")
check("said-old-sessions-swept", not os.path.exists(stale))
check("said-no-prompt", "secret prompt" not in open(kept).read())
old = json.load(open(kept))
old[0]["at"] -= 61
json.dump(old, open(kept, "w"))
check("said-forgotten-after-a-minute", "description" not in start_agent("a5", "general-purpose"))
open(kept, "w").write("not json")
check("said-unreadable-file", "description" not in start_agent("a6", "general-purpose"))
# U: after a compaction Ergana is told once, so its next instructions come in full (#1789)
run(srv.origin, r, ["state=working", "compacted=true"], tool="session_state", hook={"session_id": "s1", "source": "compact"})
a = last(srv)["body"]["params"]["arguments"]
srv.mcp = json_reply(200, {"jsonrpc": "2.0", "id": 1, "error": {"code": -32602, "message": "invalid_arguments"}})
p, _ = run(srv.origin, r, ["state=working", "compacted=true"], tool="session_state", hook={"session_id": "s1"})
check("compacted-quiet-on-an-older-server", p.returncode == 0 and p.stderr == "", (p.returncode, p.stderr))
srv.mcp = (200, ok_body("{}"), [("Content-Type", "application/json")])
check("compacted-sent", (a.get("state"), a.get("compacted")) == ("working", True), a)
# T: a subagent stopped with TaskStop ends (SubagentStop does not fire then, Claude Code 2.1.334): its task_id is
# the agentId; a stopped shell (local_bash) sends nothing
STOP = ["?tool_response.task_type=local_agent", "event=stop", "agent_id=.tool_response.task_id"]
stopped = {"session_id": "s1", "tool_name": "TaskStop", "tool_input": {"task_id": "ac25c675b76b584a3"},
           "tool_response": {"task_id": "ac25c675b76b584a3", "task_type": "local_agent", "command": "Map Aha! fields"}}
n = len(srv.calls)
p, _ = run(srv.origin, r, STOP, tool="session_agent", hook=stopped)
a = last(srv)["body"]["params"]["arguments"]
check("taskstop-agent-ends", len(srv.calls) == n + 1 and a == {
    "session_id": "s1", "event": "stop", "agent_id": "ac25c675b76b584a3", "plugin_version": VERSION}, a)
shell = {**stopped, "tool_response": {"task_id": "bdjn7bsrd", "task_type": "local_bash", "command": "sleep 9"}}
n = len(srv.calls)
p, _ = run(srv.origin, r, STOP, tool="session_agent", hook=shell)
check("taskstop-shell-nothing", p.returncode == 0 and p.stderr == "" and len(srv.calls) == n, (p.stderr, srv.calls[n:]))
# S4: a stopped rules check or simulation agent sends what it used to its last reply, to an Ergana that takes it
ENDED = ["event=stop", "agent_id=.agent_id", "agent_type=.agent_type"]
end_data = os.path.join(TMP, "end-data")
projects = os.path.join(TMP, "end-projects")
os.makedirs(os.path.join(projects, "s1", "subagents"))
os.makedirs(end_data)


def reply(mid, output, *content):
    return {"type": "assistant", "message": {"id": mid, "content": list(content), "usage": {
        "input_tokens": 1, "cache_creation_input_tokens": 10, "cache_read_input_tokens": 100, "output_tokens": output}}}


def answered(text, call="t1", error=None):
    return {"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": call, "content": text, "is_error": error}]}}


def ended(kind, *entries, takes=("tokens",), late=(), said=None, transcript=True):
    path = os.path.join(projects, "s1", "subagents", "agent-J1.jsonl")
    fields = os.path.join(end_data, fields_file.NAME)
    for old in (path, fields):
        if os.path.exists(old):
            os.remove(old)
    if transcript:
        with open(path, "w") as f:
            f.write("".join(json.dumps(e) + "\n" for e in entries))
    if takes is not None:
        with open(fields, "w") as f:
            json.dump({"at": time.time(), "ok": True, "fields": {"session_agent": list(takes)}}, f)

    def write_late():
        with open(path, "a") as f:
            f.write("".join(json.dumps(e) + "\n" for e in late))

    hook = {"session_id": "s1", "cwd": r, "agent_id": "J1", "agent_type": kind,
            "transcript_path": os.path.join(projects, "s1.jsonl")}
    if said is not None:
        hook["last_assistant_message"] = said
    n, timer = len(srv.calls), threading.Timer(1.0, write_late)
    if late:
        timer.start()
    p, _ = run(srv.origin, r, ENDED, tool="session_agent", extra_env={"CLAUDE_PLUGIN_DATA": end_data}, hook=hook)
    if late:
        timer.join()
    check("ended-quiet", (p.returncode, p.stderr) == (0, ""), (p.returncode, p.stderr))
    sent = [c["body"]["params"] for c in srv.calls[n:] if c["body"]["method"] == "tools/call"]
    check("ended-one-stop", len(sent) == 1 and sent[0]["arguments"].get("event") == "stop", sent)
    check("ended-reply-never-sent", said is None or said not in json.dumps(sent), sent)
    return sent[0]["arguments"].get("tokens") if sent else "nothing sent"


RECORDS = {"type": "tool_use", "id": "t1", "name": "mcp__plugin_ergana_ergana__record_check", "input": {}}
PASSED = json.dumps({"outcome": "pass", "through": True})
WHOLE = {"input": 2, "cache_write": 20, "cache_read": 200, "output": 12}
closing = reply("m2", 7, {"type": "text", "text": "Recorded."})
got = ended("ergana:check", reply("m1", 5, RECORDS), answered(PASSED), closing)
check("ended-check-counted-to-the-end", got == WHOLE, got)
got = ended("ergana:check", reply("m1", 5, RECORDS), answered([{"type": "text", "text": PASSED}]), closing)
check("ended-check-answer-in-blocks", got == WHOLE, got)
check("ended-check-nothing-recorded", ended("ergana:check", reply("m1", 5), closing) is None)
check("ended-check-refused", ended("ergana:check", reply("m1", 5, RECORDS), answered(PASSED, error=True), closing) is None)
check("ended-check-pairs-left", ended("ergana:check", reply("m1", 5, RECORDS),
                                      answered(json.dumps({"check_id": "c", "pairs_left": 4})), closing) is None)
got = ended("ergana:simulate", reply("m1", 5), closing)
check("ended-simulation-counted-to-the-end", got == WHOLE, got)
check("ended-other-agent-never-counted", ended("general-purpose", reply("m1", 5), closing) is None)
check("ended-old-server-no-tokens", ended("ergana:simulate", reply("m1", 5), closing, takes=()) is None)
check("ended-empty-transcript", ended("ergana:simulate") is None)
check("ended-no-transcript", ended("ergana:simulate", transcript=False) is None)
check("ended-field-list-unknown", ended("ergana:simulate", reply("m1", 5), closing, takes=None) is None)
got = ended("ergana:check", reply("m1", 5, RECORDS), late=[answered(PASSED), closing], said="Recorded.")
check("ended-waits-for-the-last-reply", got == WHOLE, got)
got = ended("ergana:simulate", reply("m1", 5), closing, said="A reply never written.")
check("ended-last-reply-never-written", got == WHOLE, got)
again = {"type": "user", "message": {"content": "One more question"}}
check("ended-check-asked-again", ended("ergana:check", reply("m1", 5, RECORDS), answered(PASSED), closing, again,
                                       reply("m3", 1)) is None)
srv.mcp = json_reply(200, {"jsonrpc": "2.0", "id": 1, "error": {"code": -32601, "message": "Unknown tool"}})
p, _ = run(srv.origin, r, AGENT, tool="session_agent", hook=described)
check("agent-quiet-unknown-tool", p.returncode == 0 and p.stderr == "", (p.returncode, p.stderr))
p, _ = run("http://127.0.0.1:9", r, AGENT, tool="session_agent", hook=described)
check("agent-quiet-unreachable", p.returncode == 0 and p.stderr == "", (p.returncode, p.stderr))
p, _ = run(srv.origin, r, ["state=working"], tool="session_state")
check("state-still-speaks", p.returncode == 1 and p.stderr != "", (p.returncode, p.stderr))
srv.mcp = (200, ok_body("hello"), [("Content-Type", "application/json")])

# B: a change belongs to a branch (John, 1 Dec 2026). before_edit sends the edited file's own checkout: its
# branch, its origin without credentials and its root's hash (never the root); a subagent's checkout is
# remembered, and its finish (subagent_stop) sends each one's branch, origin and fingerprint.
import hashlib  # noqa: E402

wt = repo()
git_env = dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null", GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
for cmd in (["commit", "-q", "--allow-empty", "-m", "init"], ["checkout", "-q", "-b", "fix/login"],
            ["remote", "add", "origin", "https://bob:ghp_secret@github.com/acme/server.git"]):
    subprocess.run(["git", "-C", wt] + cmd, check=True, env=git_env)
top = subprocess.run(["git", "-C", wt, "rev-parse", "--show-toplevel"], capture_output=True, text=True).stdout.strip()
data = os.path.join(TMP, "plugin-data")
SUB = ["agent_type=.agent_type", "agent_id=.agent_id", "file_path=.tool_input.file_path"]
sub_edit = {"session_id": "s1", "agent_id": "a1", "agent_type": "general-purpose",
            "tool_input": {"file_path": os.path.join(wt, "app", "new.py")}}  # a new file in a new folder
run(srv.origin, r, SUB, hook=sub_edit, extra_env={"CLAUDE_PLUGIN_DATA": data})
a = last(srv)["body"]["params"]["arguments"]
check("branch-sent", a.get("branch") == "fix/login" and a.get("agent_id") == "a1", a)
check("origin-without-credentials", a.get("repo") == "https://github.com/acme/server.git", a)
check("root-hash-not-root", a.get("root_hash") == hashlib.sha256(top.encode()).hexdigest()
      and top not in json.dumps(last(srv)["body"]).replace(a["file_path"], ""), a)
check("checkout-remembered", open(os.path.join(data, "checkouts", "s1", "a1")).read() == top + "\n")
run(srv.origin, r, SUB, hook=sub_edit, extra_env={"CLAUDE_PLUGIN_DATA": data})
check("remembered-once", open(os.path.join(data, "checkouts", "s1", "a1")).read() == top + "\n")
subprocess.run(["git", "-C", wt, "checkout", "-q", "--detach"], check=True, env=git_env)
run(srv.origin, r, SUB, hook=sub_edit, extra_env={"CLAUDE_PLUGIN_DATA": data})
check("detached-no-branch", "branch" not in last(srv)["body"]["params"]["arguments"])
subprocess.run(["git", "-C", wt, "checkout", "-q", "fix/login"], check=True, env=git_env)

# The edit gate places a file under the root's own spelling: a symlink to the checkout, another letter case and a
# `..` are all resolved, so the file is sent as git's top level plus its prefix, with that root's hash.
def edit_path(path):
    run(srv.origin, r, SUB, hook=dict(sub_edit, agent_id="spelling", tool_input={"file_path": path}),
        extra_env={"CLAUDE_PLUGIN_DATA": data})
    return last(srv)["body"]["params"]["arguments"]


def root_of(path):
    return subprocess.run(["git", "-C", path, "rev-parse", "--show-toplevel"], capture_output=True,
                          text=True).stdout.strip()


def hash_of(path):
    return hashlib.sha256(path.encode()).hexdigest()


link = os.path.join(TMP, "link-to-checkout")
os.symlink(wt, link)
a = edit_path(os.path.join(link, "app", "new.py"))
check("root-spelling-symlink", a.get("file_path") == os.path.join(top, "app", "new.py")
      and a.get("root_hash") == hash_of(top), a)
upper = wt.upper()
if os.path.isdir(upper) and os.path.samefile(upper, wt):  # a case-insensitive disk (macOS)
    a = edit_path(os.path.join(upper, "app", "new.py"))
    check("root-spelling-case", a.get("file_path") == os.path.join(top, "app", "new.py")
          and a.get("root_hash") == hash_of(top), a)
a = edit_path(os.path.join(top, "new", "..", "app", "x.py"))
check("root-spelling-dotdot-new-folder", a.get("file_path") == os.path.join(top, "app", "x.py")
      and a.get("root_hash") == hash_of(top), a)
a = edit_path(os.path.join(top, "README.md"))
check("root-spelling-top-level-file", a.get("file_path") == os.path.join(top, "README.md")
      and a.get("root_hash") == hash_of(top) and a.get("branch") == "fix/login", a)
other = repo()
os.makedirs(os.path.join(other, "sub"))
subprocess.run(["git", "-C", other, "commit", "-q", "--allow-empty", "-m", "init"], check=True, env=git_env)
other_top = root_of(other)
os.symlink(os.path.join(other, "sub"), os.path.join(wt, "link"))
a = edit_path(os.path.join(top, "link", "..", "x.py"))
check("root-spelling-symlink-before-dotdot", a.get("file_path") == os.path.join(other_top, "x.py")
      and a.get("root_hash") == hash_of(other_top), a)
os.remove(os.path.join(wt, "link"))

STOP = ["agent_id=.agent_id", "agent_type=.agent_type"]
block = json.dumps({"decision": "block", "reason": "record the change"})
srv.mcp = (200, ok_body(block), [("Content-Type", "application/json")])
p, _ = run(srv.origin, r, STOP, tool="subagent_stop", hook={"session_id": "s1", "agent_id": "a1"},
           extra_env={"CLAUDE_PLUGIN_DATA": data})
a = last(srv)["body"]["params"]["arguments"]
(co,) = a.get("checkouts") or [{}]
check("stop-checkout", co.get("branch") == "fix/login" and co.get("repo") == "https://github.com/acme/server.git"
      and re.fullmatch(r"[0-9a-f]{64}", co.get("fingerprint", "")) is not None and co.get("empty") is False, a)
check("stop-block-printed", p.returncode == 0 and p.stdout == block, (p.returncode, p.stdout, p.stderr))
check("stop-no-claude-code-version-unknown", "claude_code" not in a, a)
# Claude Code's version from AI_AGENT, so the server answers hook feedback only where Claude Code reads it.
for agent, sent in (("claude-code_2-1-333_agent", "2.1.333"), ("claude-code_2-1-163", "2.1.163"),
                    ("cursor_1-0-0", None), ("claude-code_2-1-x_agent", None),
                    ("claude-code_2-1-12345_agent", None)):
    run(srv.origin, r, STOP, tool="subagent_stop", hook={"session_id": "s1", "agent_id": "a1"},
        extra_env={"CLAUDE_PLUGIN_DATA": data, "AI_AGENT": agent})
    a = last(srv)["body"]["params"]["arguments"]
    check("stop-claude-code-" + agent, a.get("claude_code") == sent, a)
n = len(srv.calls)
p, _ = run(srv.origin, r, STOP, tool="subagent_stop", hook={"session_id": "s1", "agent_id": "a2"},
           extra_env={"CLAUDE_PLUGIN_DATA": data})
check("stop-no-edit-no-call", len(srv.calls) == n and p.returncode == 0 and p.stdout == "", p)
srv.mcp = json_reply(200, {"jsonrpc": "2.0", "id": 1, "error": {"code": -32601, "message": "Unknown tool"}})
p, _ = run(srv.origin, r, STOP, tool="subagent_stop", hook={"session_id": "s1", "agent_id": "a1"},
           extra_env={"CLAUDE_PLUGIN_DATA": data})
check("stop-quiet-older-server", p.returncode == 0 and p.stderr == "", (p.returncode, p.stderr))
srv.mcp = (200, ok_body("hello"), [("Content-Type", "application/json")])

# E: SessionEnd fires for every reason and sends it, with empty: true only when the session's checkout holds
# nothing beyond the default branch (fingerprint.sh --empty); a doubt is not empty. The server closes a change with
# no pull request only on an exit or a logout with an empty checkout (server #1594, John's Q105).
END = ["state=stopped", "reason=.reason"]
home = repo()
for cmd in (["add", ".ergana"], ["commit", "-q", "-m", "init"], ["update-ref", "refs/remotes/origin/main", "HEAD"],
            ["symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main"]):
    subprocess.run(["git", "-C", home] + cmd, check=True, env=git_env)


def ended(reason="prompt_input_exit", cwd=home):
    run(srv.origin, cwd, END, tool="session_state", hook={"session_id": "s1", "cwd": cwd, "reason": reason})
    return last(srv)["body"]["params"]["arguments"]


for reason in ("prompt_input_exit", "logout", "clear", "resume", "other"):
    a = ended(reason)
    check("end-" + reason, a.get("state") == "stopped" and a.get("reason") == reason and a.get("empty") is True, a)
a = ended(None)
check("end-no-reason", a.get("state") == "stopped" and "reason" not in a and "empty" not in a, a)
run(srv.origin, home, ["state=working"], tool="session_state")
check("end-only-sessionend-empty", "empty" not in last(srv)["body"]["params"]["arguments"])
with open(os.path.join(home, "notes.txt"), "w") as f:
    f.write("draft\n")
check("end-untracked-not-empty", ended().get("empty") is False)
os.remove(os.path.join(home, ".ergana"))
check("end-uncommitted-not-empty", ended().get("empty") is False)
for cmd in (["checkout", "-q", ".ergana"], ["checkout", "-q", "-b", "fix/x"], ["add", "notes.txt"],
            ["commit", "-q", "-m", "work"]):
    subprocess.run(["git", "-C", home] + cmd, check=True, env=git_env)
check("end-committed-not-empty", ended().get("empty") is False)
subprocess.run(["git", "-C", home, "reset", "-q", "--hard", "origin/main"], check=True, env=git_env)
check("end-back-to-empty", ended().get("empty") is True)
subprocess.run(["git", "-C", home, "symbolic-ref", "--delete", "refs/remotes/origin/HEAD"], check=True)
check("end-no-origin-head-not-empty", ended().get("empty") is False)

# 9 a commit, a push or a pull request from the shell (0.23.0): its kind and its checkout's branch, origin and root
# hash, found through -C or a leading cd; the command line never leaves the machine
srv.mcp = (200, ok_body("{}"), [("Content-Type", "application/json")])
store(srv.origin)
SHELL = ["agent_type=.agent_type", "agent_id=.agent_id", "command=.tool_input.command"]
work = repo()
other = os.path.join(work, "other")
os.mkdir(other)
subprocess.run(["git", "init", "-q", "-b", "feat/other", other], check=True)
for d in (work, other):  # a checkout with a commit: HEAD names its branch
    subprocess.run(["git", "-C", d, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "i"],
                   check=True, env={**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null"})
subprocess.run(["git", "-C", other, "remote", "add", "origin", "https://user:pw@github.com/acme/other.git"], check=True)
subprocess.run(["git", "-C", work, "checkout", "-q", "-b", "feat/work"], check=True)
subprocess.run(["git", "-C", work, "remote", "add", "origin", "git@github.com:acme/work.git"], check=True)


def shell(command, cwd=None, agent_type="main", extra=None):
    n = len(srv.calls)
    hook = {"session_id": "s1", "cwd": cwd or work, "tool_name": "Bash", "tool_input": {"command": command},
            "agent_type": agent_type, "agent_id": "a1"}
    p, _ = run(srv.origin, work, SHELL, hook=hook, extra_env=extra)
    return p, (srv.calls[n:] or [None])[-1], len(srv.calls) - n


import hashlib
for name, command, cwd, kind, top, branch, origin in [
    ("shell-commit", "git commit -m 'Add it'", work, "commit", work, "feat/work", "git@github.com:acme/work.git"),
    ("shell-push-C", "git -C other push origin HEAD", work, "push", other, "feat/other", "https://github.com/acme/other.git"),
    ("shell-pr-cd", "cd other && gh pr create --head fix/named --fill", work, "pr", other, "fix/named",
     "https://github.com/acme/other.git"),
    ("shell-commit-chain", "git add -A && git commit -m x && git push", work, "commit", work, "feat/work",
     "git@github.com:acme/work.git"),
    ("shell-commit-options", "git -c user.name=x --no-pager commit -m x", work, "commit", work, "feat/work",
     "git@github.com:acme/work.git"),
]:
    p, c, n = shell(command, cwd)
    a = c["body"]["params"]["arguments"] if c else {}
    # git's own top (on macOS a temporary folder is /private/var, not /var): what the hook hashes
    top = subprocess.run(["git", "-C", top, "rev-parse", "--show-toplevel"], capture_output=True, text=True).stdout.strip()
    root = hashlib.sha256(top.encode()).hexdigest()
    names = [x["body"]["params"]["name"] for x in srv.calls[len(srv.calls) - n:]]
    check(name, names == ["before_edit"] and a.get("shell") == kind and a.get("branch") == branch and a.get("repo") == origin
          and a.get("root_hash") == root and a.get("session_id") == "s1" and "command" not in a
          and "file_path" not in a and command not in json.dumps(c["body"]), a)
    check(name + "-no-path", all(top not in str(v) for v in a.values()), a)
p, c, n = shell("echo a && git commit -m 'quoted secret-word'")
check("shell-no-command-anywhere", "secret-word" not in json.dumps(c["body"]) and "echo" not in json.dumps(c["body"]))
# a line that switches branch first: the hook runs before it, and tells the branch the commit lands on
subprocess.run(["git", "-C", work, "branch", "feat/there"], check=True)
subprocess.run(["git", "-C", work, "update-ref", "refs/remotes/origin/feat/remote", "HEAD"], check=True)
subprocess.run(["git", "-C", work, "update-ref", "refs/remotes/origin/HEAD", "HEAD"], check=True)
subprocess.run(["git", "-C", work, "worktree", "add", "-q", "-b", "feat/tree", os.path.join(repo(), "tree")], check=True)
loose = repo()  # a detached HEAD
subprocess.run(["git", "-C", loose, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "i"],
               check=True, env={**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null"})
subprocess.run(["git", "-C", loose, "checkout", "-q", "--detach"], check=True)
os.mkdir(os.path.join(work, "sub"))
open(os.path.join(work, "app.py"), "w").close()
subprocess.run(["git", "-C", work, "add", "app.py"], check=True)
subprocess.run(["git", "-C", work, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "app"], check=True,
               env={**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null"})
for name, command, cwd, branch in [
    ("new", "git switch -c feat/new origin/main && git add -A && git commit -m x", work, "feat/new"),
    ("new-options", "git switch -q -c feat/new --no-track origin/main 2>&1 && git commit -m x", work, "feat/new"),
    ("checkout-b", "git checkout -b feat/new\ngit commit -m x", work, "feat/new"),
    ("quoted", "git switch -c 'feat/new' && git commit -m \"git switch 'x'; y\"", work, "feat/new"),
    ("there", "git switch feat/there && git commit -m x", work, "feat/there"),
    ("checkout-there", "git checkout feat/there && git commit -m x", work, "feat/there"),
    ("remote", "git switch feat/remote && git commit -m x", work, "feat/remote"),
    ("push", "git switch feat/there && git push", work, "feat/there"),
    ("pr", "git switch feat/there && gh pr create --fill", work, "feat/there"),
    # several switches: the last one that lands somewhere
    ("several", "git switch feat/there && git pull; git switch -c feat/new && git commit -m x", work, "feat/new"),
    ("several-back", "git switch -c feat/new; git checkout feat/there; git commit -m x", work, "feat/there"),
    ("several-file", "git switch -c feat/new && git checkout app.py && git checkout feat/there -- a && git commit -m x", work,
     "feat/new"),
    ("several-unread", "git switch -c feat/new; git switch $B; git commit -m x", work, "feat/work"),
    # a switch in another folder says nothing of this one
    ("elsewhere", "git switch -c feat/new; git -C other commit -m x", work, "feat/other"),
    ("elsewhere-C", "git -C other switch -c feat/new; git commit -m x", work, "feat/work"),
    ("elsewhere-cd", "cd other && git switch -c feat/new && cd .. && git commit -m x", work, "feat/work"),
    ("same-C", "git -C other switch -c feat/new && git -C other commit -m x", work, "feat/new"),
    # a switch that fails leaves the checkout where it was
    ("fails-new", "git switch -c feat/there; git commit -m x", work, "feat/work"),
    ("fails-missing", "git switch feat/typo; git commit -m x", work, "feat/work"),
    ("fails-folder", "git switch feat; git commit -m x", work, "feat/work"),
    ("fails-then-lands", "git switch -c feat/there 2>/dev/null || git switch feat/there; git commit -m x", work, "feat/there"),
    ("lands-or-creates", "git switch feat/there || git switch -c feat/there; git commit -m x", work, "feat/there"),
    ("fails-start", "git switch -c feat/new origin/typo; git commit -m x", work, "feat/work"),
    ("fails-start-after-and", "git fetch && git switch -c feat/new origin/later && git commit -m x", work, "feat/new"),
    ("fetched", "git fetch && git switch feat/later && git commit -m x", work, "feat/later"),
    # `||`: what follows runs only when the one before failed
    ("or-not-run", "git switch feat/there || git switch feat/remote; git commit -m x", work, "feat/there"),
    ("or-after-test", '[ "$(git branch --show-current)" != main ] || git switch -c feat/new; git commit -m x', work, "feat/work"),
    ("or-after-true", "true || git switch -C feat/there; git commit -m x", work, "feat/work"),
    ("false-and", "false && git switch -c feat/new; git commit -m x", work, "feat/work"),
    ("condition", '[ "$(git branch --show-current)" = main ] && git switch -c feat/new; git commit -m x', work, "feat/work"),
    ("condition-and", '[ -n "$X" ] && git switch -c feat/new && git commit -m x', work, "feat/new"),
    ("condition-elsewhere", "git switch -c feat/new && git diff --quiet || echo changed; git commit -m x", work, "feat/new"),
    # a line goes on after a backslash, `&&` and `||`
    ("continued", "git switch feat/there \\\n  && git commit -m x", work, "feat/there"),
    ("unsure", "ls missing && git switch -C feat/passed; git commit -m x", work, "feat/work"),
    ("unsure-and", "make test && git switch -c feat/new && git commit -m x", work, "feat/new"),
    ("exists", "git rev-parse --verify feat/there 2>/dev/null && git switch feat/there || git switch -c feat/there && git commit -m x", work,
     "feat/there"),
    ("exists-unsure", "git rev-parse --verify \"refs/heads/$B\" || git switch -c feat/new; git commit -m x", work, "feat/work"),
    ("exists-not", "git show-ref --verify --quiet refs/heads/feat/new && git switch feat/new || git switch -c feat/new && git commit -m x", work,
     "feat/new"),
    ("either-made", "git branch feat/new || git switch -c feat/new && git commit -m x", work, "feat/work"),
    ("either-lands", "git checkout feat/new 2>/dev/null || git checkout -b feat/new\ngit commit -m x", work, "feat/new"),
    ("exists-not-then", 'git show-ref --verify --quiet "refs/heads/feat/new" && git switch feat/new || git switch -c feat/new; git commit -m x',
     work, "feat/new"),
    ("switch-in-a-path", "git switch -c feat/new && git add ui/switch.tsx checkout.py && git commit -m x", work, "feat/new"),
    ("block-tied", 'if [ "$X" = main ]; then\n  echo a && git switch -c feat/new\nfi\ngit commit -m x', work, "feat/work"),
    ("exists-then", "git rev-parse --verify feat/there 2>/dev/null && git switch feat/there || git switch -c feat/there; git commit -m x",
     work, "feat/there"),
    ("exists-quoted", 'git show-ref --verify --quiet "refs/heads/feat/there" && git switch feat/there || git switch -c feat/there; git commit -m x',
     work, "feat/there"),
    ("exists-after-unread", "make clean; git rev-parse --verify feat/there && git switch -C feat/passed; git commit -m x", work, "feat/work"),
    ("exists-elsewhere", "cd other; git rev-parse --verify feat/there && git -C ../ switch -C feat/passed; git -C .. commit -m x", work,
     "feat/work"),
    ("refused-or", "git switch feat/tree || git switch -c feat/new; git commit -m x", work, "feat/new"),
    ("refused-and-or", "git switch feat/tree && git pull || git switch -c feat/new; git commit -m x", work, "feat/new"),
    ("refused-unread", "git worktree remove feat/tree; git switch feat/tree || git switch -c feat/new; git commit -m x", work, "feat/work"),
    ("refused-ignored", "git switch --ignore-other-worktrees feat/tree || git switch -c feat/new; git commit -m x", work, "feat/work"),
    ("made-by-worktree", "git worktree add -b feat/new ../w; git switch -c feat/new; git commit -m x", work, "feat/work"),
    ("comment-switch", '# run "make"; git switch -C feat/passed\ngit commit -m x', work, "feat/work"),
    ("dollar-quote", "echo $'it\\'s done\n# notes'; git commit -m x", work, "feat/work"),
    ("pipe-skipped", "false && echo a | git switch -C feat/passed; git commit -m x", work, "feat/work"),
    ("pipe-skipped-or", "true || echo a | git switch -C feat/passed && git commit -m x", work, "feat/work"),
    ("pipe", "git switch -c feat/new 2>&1 | tail -1\ngit commit -m x", work, "feat/new"),
    ("block-either", 'if [ "$X" ]; then\n  git switch feat/there || git switch feat/there\nfi\ngit commit -m x', work, "feat/work"),
    ("printf-fails", "printf %d x && git switch -C feat/passed; git commit -m x", work, "feat/work"),
    ("bad-name", "git switch -c a..b; git commit -m x", work, "feat/work"),
    ("wrong-option", "git switch -B feat/passed; git commit -m x", work, "feat/work"),
    ("either-guarded", '[ "$X" ] || git switch feat/new || git switch -c feat/new; git commit -m x', work, "feat/work"),
    ("either-guarded-tied", '[ "$X" ] || git switch feat/new || git switch -c feat/new && git commit -m x', work, "feat/work"),
    ("pushd", "pushd other && git switch -c feat/x && popd && git commit -m x", work, "feat/work"),
    ("parenthesis-cd", "(cd other && git switch -c feat/x && git pull) && git commit -m x", work, "feat/work"),
    ("value", "N=$(date +%s) R=${N}\ngit switch -c feat/new\ngit commit -m x", work, "feat/new"),
    ("value-open", "X=$(false && true; git switch -C feat/passed; true)\ngit commit -m x", work, "feat/work"),
    ("comment-parenthesis", '# Create the "new" branch (from main)\ngit switch -c feat/new\ngit commit -m x', work, "feat/new"),
    ("comment-end", "git switch -c feat/new # let's start\ngit commit -m 'x'", work, "feat/new"),
    ("rebase-moves", "git switch feat/there && git rebase feat/there feat/work && git push", work, "feat/work"),
    ("rebase-stays", "git switch feat/there && git rebase main && git push", work, "feat/there"),
    ("quoted-switch", "git switch -C feat/passed && git 'switch' feat/work && git commit -m x", work, "feat/work"),
    ("alias", "git switch -c feat/new && git co feat/work && git commit -m x", work, "feat/work"),
    ("word-only", "git switch -c feat/new && git add checkout && git commit -m x", work, "feat/new"),
    ("value-git", "git switch -c feat/new && X=$(git rev-parse HEAD) && git commit -m x", work, "feat/new"),
    ("merge-then", "git merge origin/main; git switch -c feat/new; git commit -am x", work, "feat/work"),
    ("background", "true & false && git switch -C feat/passed; git commit -m x", work, "feat/work"),
    ("redirect-switch", "git switch -C feat/passed > missing/log; git commit -m x", work, "feat/work"),
    ("redirect-tied", "git switch -C feat/passed > log && git commit -m x", work, "feat/passed"),
    ("redirect-null", "git switch -c feat/new >/dev/null 2>&1; git commit -m x", work, "feat/new"),
    ("block-bare", "if\nfalse\nthen\ngit switch -C feat/passed\nfi\ngit commit -m x", work, "feat/work"),
    ("block-pipe", "if false; then\n true\nfi; true || echo | git switch feat/there && git commit -m x", work, "feat/work"),
    ("background-races", "git switch -c feat/new || true & false || git commit -m x", work, "feat/work"),
    ("nested-quotes", 'echo "$(echo "a; git switch -C feat/passed; b")"; git commit -m x', work, "feat/work"),
    ("nested-closed", 'X="$(date)"; git switch -c feat/new; git commit -m x', work, "feat/new"),
    ("escaped-quote", 'echo \\"; git switch -c feat/new; echo \\"; git commit -m x', work, "feat/new"),
    ("escaped-single", "echo $'a\\'; git switch -C feat/passed; b'; git commit -m x", work, "feat/work"),
    ("backquotes", "false && echo `true; git switch -C feat/passed; true`; git commit -m x", work, "feat/work"),
    ("block-not", "! if false; then true; git switch -C feat/passed; fi; git commit -m x", work, "feat/work"),
    ("block-time", "time if false; then true; git switch -C feat/passed; fi; git commit -m x", work, "feat/work"),
    ("folder-quoted", 'git switch feat/there && git -C "%s" switch feat/work && git push' % work, work, "feat/work"),
    ("quoted-part", 'git switch -c feat/"$NAME" && git commit -m x', work, "feat/work"),
    ("quoted-part-plain", 'git switch -c feat/"new" && git commit -m x', work, "feat/new"),
    ("value-cd", "SHA=$(cd ../other && git switch -q main && git rev-parse HEAD) && git commit -m x", work, "feat/work"),
    ("then-cd", "if true; then cd ../other; git switch main && git commit -m x", work, "feat/work"),
    ("printed", 'gh pr comment 3 --body "$(printf "%s" "Run a && git switch feat/there && b")" && git commit -m x', work, "feat/work"),
    ("either-made", "git branch -D feat/old || git branch feat/new; git switch feat/new; git commit -m x", work, "feat/work"),
    ("checkout-dashes", "git checkout feat/there -- && git commit -m x", work, "feat/there"),
    ("checkout-dashes-then", "git switch -c feat/new; git checkout main --; git commit -m x", work, "main"),
    ("orphan", "git switch --orphan feat/new; git commit -m x", work, "feat/work"),
    ("orphan-tied", "git switch --orphan feat/new && git commit -m x", work, "feat/new"),
    ("shell-given", 'git switch feat/there && bash -c "git switch feat/work" && git push', work, "feat/work"),
    ("eval", 'git switch feat/there && eval "git switch feat/work" && git push', work, "feat/work"),
    ("files-beside", "git switch feat/there && git checkout -- a & git switch feat/work && git push", work, "feat/work"),
    ("comment-in-backquotes", "npm ci `# needed for #12` && git commit -m x", work, "feat/work"),
    ("track-forced", "git switch -f --track origin/feat/remote && git commit -m x", work, "feat/remote"),
    ("no-track", "git switch -c feat/new --no-track origin/feat/remote\ngit commit -m x", work, "feat/new"),
    ("am-waits", "git am fix.patch; git switch -c feat/new; git add -A; git commit -m x", work, "feat/work"),
    # what repo-checks.py's reader tells: a quote inside a quoted `$(...)`, a `#` inside a `${...}`, a no-break space
    ("nested-quotes", 'V="$(jq -r ".version" package.json)" && git switch -c feat/new && git commit -m x', work, "feat/new"),
    ("nested-switch", 'V="$(git switch ".x")"; git switch -c feat/new; git commit -m x', work, "feat/work"),
    ("nested-merge", 'V="$(git merge "x")"; git switch feat/there; git commit -m x', work, "feat/work"),
    ("nested-deep", 'V=$(echo $(echo $(echo $(echo $(git switch x))))); git switch -c feat/new; git commit -m x', work, "feat/work"),
    ("brace-hash", "echo ${T% #*} && git switch -c feat/new && git commit -m x", work, "feat/new"),
    ("no-break-space", "echo a\u00a0# && git switch -c feat/new && git commit -m x", work, "feat/new"),
    ("brace-quotes", 'echo "${MSG:-"Fix #12"}" && git switch -c feat/new && git commit -m x', work, "feat/new"),
    ("device-fails", "git switch -C feat/there > /dev/missing/log; git commit -m x", work, "feat/work"),
    ("shell-option-value", 'git switch -C feat/there && bash -euo pipefail -c "git switch feat/work" && git commit -m x', work, "feat/work"),
    ("setting-refused", "git -c core.abbrev=1 switch -C feat/there; git commit -m x", work, "feat/work"),
    ("setting", "git -c core.abbrev=9 switch -c feat/new && git commit -m x", work, "feat/new"),
    ("repeat", "repeat 0\ndo\ngit switch -C feat/there\ndone\ngit commit -m x", work, "feat/work"),
    ("start-first", "git checkout HEAD -b feat/new && git commit -m x", work, "feat/new"),
    ("start-first-typo", "git checkout origin/typo -b feat/new; git commit -m x", work, "feat/work"),
    ("track-remotes", "git checkout -t remotes/origin/feat/remote && git commit -m x", work, "feat/remote"),
    ("stays-more", "git switch -c feat/new && git ls-tree HEAD && git commit -m x", work, "feat/new"),
    ("after-status", "git status\ngit switch feat/there\ngit commit -m x", work, "feat/there"),
    ("after-status-output", "git diff --output=app.py\ngit switch feat/there\ngit commit -m x", work, "feat/work"),
    ("stash", "git stash\ngit switch -c feat/new\ngit stash pop\ngit commit -am x", work, "feat/new"),
    ("stash-pop-first", "git stash pop\ngit switch -C feat/there\ngit commit -am x", work, "feat/work"),
    ("symbolic-ref-prints", "git switch -c feat/new && git symbolic-ref --short HEAD && git commit -m x", work, "feat/new"),
    ("symbolic-ref-sets", "git switch -c feat/new && git symbolic-ref HEAD refs/heads/feat/work && git commit -m x", work, "feat/work"),
    ("program-variable", "G=git; git switch -C feat/there && $G switch feat/work && git commit -m x", work, "feat/work"),
    ("shell-heredoc", "git switch -C feat/there && bash <<'EOF' && git commit -m x\ngit switch feat/work\nEOF", work, "feat/work"),
    ("descriptor", "git switch -C feat/there >&9; git commit -m x", work, "feat/work"),
    ("quiet-value", "git switch -C feat/there --quiet=HEAD; git commit -m x", work, "feat/work"),
    ("empty-value", "git switch -c feat/new --track=; git commit -m x", work, "feat/work"),
    ("empty-name", "git switch --create=; git commit -m x", work, "feat/work"),
    ("option-value", "git switch -C feat/there --no-track=HEAD; git commit -m x", work, "feat/work"),
    ("brace-single-quotes", "echo ${X:-'a' #b} && git switch -c feat/new && git commit -m x", work, "feat/new"),
    ("read-device-fails", "git switch -C feat/there < /dev/missing; git commit -m x", work, "feat/work"),
    ("nul", "echo ~\0; git switch -c feat/new; git commit -m x", work, "feat/new"),
    ("inner-writes", 'echo "$(touch app.py)"\ngit switch feat/there\ngit commit -m x', work, "feat/work"),
    ("inner-reads", 'echo "$(date)"\ngit switch feat/there\ngit commit -m x', work, "feat/there"),
    ("inner-prints-ref", "git switch -c feat/new && B=$(git symbolic-ref --short HEAD) && git commit -m x", work, "feat/new"),
    ("pull-checkout", "git pull\ngit checkout -b feat/new\ngit add -A\ngit commit -m x", work, "feat/new"),
    ("pull-switch", "git pull\ngit switch -c feat/new\ngit commit -m x", work, "feat/work"),
    ("pull-ff-only", "git switch main\ngit pull --ff-only\ngit switch -c feat/new\ngit commit -m x", work, "feat/new"),
    ("stash-pop-new", "git stash apply stash@{0}; git switch -c feat/new; git commit -m x", work, "feat/new"),
    ("set-e", "set -e\nN=1\ngit switch feat/there\ngit commit -m x", work, "feat/there"),
    ("exists-not", "git show-ref --verify --quiet refs/heads/feat/new || git switch -c feat/new; git commit -m x", work, "feat/new"),
    ("exists-not-tag", "git rev-parse --verify feat/new || git switch -c feat/new; git commit -m x", work, "feat/work"),
    ("worktree-list", "git worktree list\ngit switch -c feat/new\ngit commit -m x", work, "feat/new"),
    ("checkout-orphan", "git checkout --orphan gh-pages\ngit rm -rfq .\ngit commit -m x", work, "gh-pages"),
    ("read-fails", "git switch -C feat/there < missing; git commit -m x", work, "feat/work"),
    ("submodule", "git switch -c feat/new && git submodule update --init && git add -A && git commit -m x", work, "feat/new"),
    ("submodule-moves", "git switch -c feat/new && git submodule foreach git checkout main && git commit -m x", work, "feat/work"),
    ("lfs", "git switch -c feat/new && git lfs track a && git commit -m x", work, "feat/new"),
    ("options-apart", "git switch -f -m -C feat/passed; git commit -m x", work, "feat/work"),
    ("options-tied", "git switch -f -C feat/passed && git commit -m x", work, "feat/passed"),
    ("creates-twice", "git switch -C feat/passed -c main; git commit -m x", work, "feat/work"),
    ("nested-parenthesis", 'T="$(echo "a #(")"; git commit -m x', work, "feat/work"),
    ("comment-numbered", "git switch -c feat/new\n# 2) commit, let's go\ngit commit -m 'x'", work, "feat/new"),
    ("show-ref-quiet", "git show-ref --quiet refs/heads/feat/there && git switch feat/there || git switch -c feat/there; "
     "git commit -m x", work, "feat/there"),
    ("track-new", "git switch -c feat/new --track origin/main && git commit -m x", work, "feat/new"),
    ("either-unsure", "ls missing && git switch feat/there || git switch -c feat/there; git commit -m x", work, "feat/work"),
    ("deleted", "git branch -D feat/there; git switch -c feat/there && git commit -m x", work, "feat/there"),
    ("deleted-itself", "git branch -D feat/work && git switch feat/there; git commit -m x", work, "feat/work"),
    ("grouped", "git checkout -qb feat/new && git commit -m x", work, "feat/new"),
    ("attached", "git checkout -bfeat/new && git commit -m x", work, "feat/new"),
    ("equals", "git switch --create=feat/new && git commit -m x", work, "feat/new"),
    ("block", 'if [ "$X" = main ]; then\n  git switch -c feat/new\nfi\ngit commit -m x', work, "feat/work"),
    ("block-and", 'if [ "$X" = main ]; then\n  git switch -c feat/new && git add -A\nfi\ngit commit -m x', work, "feat/work"),
    ("block-inside", 'if [ "$X" = main ]; then\n  git switch -c feat/new && git commit -m x\nfi', work, "feat/new"),
    ("block-over", "for f in a b; do\n  echo $f\ndone\ngit switch -c feat/new && git commit -m x", work, "feat/new"),
    ("block-nested", 'if [ "$X" ]; then\nif [ "$Y" ]; then\necho\nfi\ngit switch -c feat/new\nfi\ngit commit -m x', work, "feat/work"),
    ("block-parenthesis", "false && (true; git switch -C feat/passed; true); git commit -m x", work, "feat/work"),
    ("redirect-fails", "echo x > missing/f && git switch -C feat/passed; git commit -m x", work, "feat/work"),
    ("folder-missing", "cd missing && git -C %s switch -C feat/passed; cd %s; git commit -m x" % (work, work), work, "feat/work"),
    ("folder-there", "cd sub && git switch -c feat/new; git commit -m x", work, "feat/new"),
    ("bad-option", "git switch -C feat/passed --bogus; git commit -m x", work, "feat/work"),
    ("too-many", "git switch -C feat/passed HEAD HEAD; git commit -m x", work, "feat/work"),
    ("nested-quote", 'T="$(gh issue list --search "Issue #12")" && git commit -m x', work, "feat/work"),
    ("nested-brace", "echo ${T% #*}; git commit -m x", work, "feat/work"),
    ("git-fails", "git add missing && git switch -C feat/passed; git commit -m x", work, "feat/work"),
    ("block-one-line", 'git switch feat/there; if [ "$X" ]; then git switch -c feat/new; fi; git commit -m x', work, "feat/work"),
    ("comment-apostrophe", "# Let's start\ngit switch -c feat/new\n# it's ready\ngit commit -m x", work, "feat/new"),
    ("renamed-two", "git branch -m feat/work feat/new && git push -u origin feat/new", work, "feat/new"),
    ("renamed-other", "git branch -m feat/there feat/new && git push", work, "feat/work"),
    ("renamed-freed", "git branch -m feat/old && git switch -c feat/work && git commit -m x", work, "feat/work"),
    ("made-taken", "git branch feat/there && git switch -c feat/new; git commit -m x", work, "feat/work"),
    ("made-missing", "git branch feat/new origin/typo; git switch feat/new; git commit -m x", work, "feat/work"),
    ("open-elsewhere", "git switch feat/tree; git commit -m x", work, "feat/work"),
    ("checkout-head", "git checkout HEAD && git commit -m x", work, "feat/work"),
    ("parent-name", "git switch -c feat/there/more; git commit -m x", work, "feat/work"),
    ("not-a-comment", "echo a\\ #b; git commit -m x", work, "feat/work"),
    ("not-a-comment-continued", "echo a\\\n#b; git commit -m x", work, "feat/work"),
    ("comment-continued", "echo a \\\n# b \\\ngit commit -m x", work, "feat/work"),
    ("comment-backslash", "# save the work \\\ngit commit -m x", work, "feat/work"),
    ("comment-between", "git switch feat/there && # then \\\n  git commit -m x", work, "feat/there"),
    ("escaped-backslash", "echo a\\\\\ngit commit -m x", work, "feat/work"),
    ("continued-or", "true ||\ngit switch -c feat/new\ngit commit -m x", work, "feat/work"),
    ("continued-and", "git switch feat/typo &&\n  git switch feat/there\ngit commit -m x", work, "feat/work"),
    ("or-exit", "git switch -c feat/new || exit 1; git commit -m x", work, "feat/new"),
    ("and-not-run", "git switch feat/typo && git switch feat/there; git commit -m x", work, "feat/work"),
    # another folder of the same checkout
    ("same-checkout-cd", "git switch -c feat/new && cd sub && git commit -m x", work, "feat/new"),
    ("same-checkout-C", "git -C sub switch -c feat/new; git commit -m x", work, "feat/new"),
    ("checkout-fetched", "git fetch && git checkout feat/later && git commit -m x", work, "feat/later"),
    ("checkout-missing", "git checkout feat/typo; git commit -m x", work, "feat/work"),
    ("checkout-commit", "git checkout origin/feat/remote && git commit -m x", work, None),
    ("track", "git checkout -t origin/feat/remote && git commit -m x", work, "feat/remote"),
    ("renamed", "git branch -m feat/new && git push -u origin feat/new", work, "feat/new"),
    ("renamed-taken", "git branch -m feat/there; git push", work, "feat/work"),
    # restoring files is no switch
    ("theirs", "git switch feat/there; git merge main; git checkout --theirs a.json && git commit -m x", work, "feat/there"),
    ("patch", "git switch feat/there; git checkout -p feat/remote; git commit -m x", work, "feat/there"),
    # a branch the line itself created
    ("made-by-branch", "git branch feat/new; git switch feat/new; git commit -m x", work, "feat/new"),
    ("made-then-back", "git switch -c feat/new; git switch feat/there; git switch feat/new; git commit -m x", work, "feat/new"),
    ("branch-list", "git branch; git branch -d feat/there; git commit -m x", work, "feat/work"),
    ("forced", "git switch -C feat/there && git commit -m x", work, "feat/there"),
    ("file", "git checkout app.py && git commit -m x", work, "feat/work"),
    ("back", "git switch - && git commit -m x", work, "feat/work"),
    # a detached HEAD has no branch to tell
    ("detached", "git commit -m x", loose, None),
    ("detached-new", "git switch -c feat/new && git commit -m x", loose, "feat/new"),
    ("detached-fails", "git switch feat/typo; git commit -m x", loose, None),
    ("head-wins", "git switch feat/there; gh pr create --head fix/named --fill", work, "fix/named"),
    ("detached-renamed", "git branch -m feat/new; git commit -m x", loose, None),
    ("detaches", "git switch --detach && git commit -m x", work, None),
]:
    p, c, n = shell(command, cwd)
    a = c["body"]["params"]["arguments"] if c else {}
    check("shell-switch-" + name, n == 1 and "shell" in a and a.get("branch") == branch and command not in json.dumps(c["body"]), a)
# git refuses to change a file that is not committed, and any switch while a merge waits
open(os.path.join(work, "other.txt"), "w").close()
subprocess.run(["git", "-C", work, "branch", "feat/same"], check=True)
waits = os.path.join(work, ".git", "MERGE_HEAD")
for name, path, command, branch in [
    ("dirty", "app.py", "git switch feat/there; git commit -am x", "feat/work"),
    ("dirty-elsewhere", "app.py", "git switch feat/same; git commit -am x", "feat/same"),
    ("dirty-start", "app.py", "git switch -c feat/new feat/there; git commit -am x", "feat/work"),
    ("dirty-new", "app.py", "git switch -c feat/new; git commit -am x", "feat/new"),
    ("dirty-tied", "app.py", "git switch feat/there && git commit -am x", "feat/there"),
    ("merging", waits, "git switch -c feat/new; git commit -m x", "feat/work"),
]:
    with open(os.path.join(work, path), "w") as f:
        f.write("x")
    p, c, n = shell(command)
    check("shell-switch-" + name, n == 1 and c["body"]["params"]["arguments"].get("branch") == branch, c)
    open(os.path.join(work, path), "w").close() if path == "app.py" else os.remove(waits)
subprocess.run(["git", "-C", work, "update-ref", "-d", "refs/remotes/origin/HEAD"], check=True)  # the checks' own switch
# a staged name that is no UTF-8 (macOS cannot hold such a file, the index can)
blob = subprocess.run(["git", "-C", work, "hash-object", "-w", "--stdin"], input=b"", capture_output=True).stdout.strip()
subprocess.run(["git", "-C", work, "update-index", "--index-info"], input=b"100644 " + blob + b"\tcaf\xe9.txt\n", check=True)
p, c, n = shell("git switch feat/there; git commit -m x")
check("shell-switch-latin-name", n == 1 and c["body"]["params"]["arguments"].get("branch") == "feat/work", c)
subprocess.run(["git", "-C", work, "update-index", "--index-info"], input=b"0 " + b"0" * 40 + b"\tcaf\xe9.txt\n", check=True)
# a pipe in a file's place is never opened: nothing would write to it
os.remove(os.path.join(work, "app.py"))
os.mkfifo(os.path.join(work, "app.py"))
p, c, n = shell("git switch feat/there; git commit -m x")
check("shell-switch-pipe-file", n == 1 and c["body"]["params"]["arguments"].get("branch") == "feat/work", c)
os.remove(os.path.join(work, "app.py"))
open(os.path.join(work, "app.py"), "w").close()
# the hook runs before the person allows the line: no filter that the checkout itself names is started
started = os.path.join(TMP, "started")
attributes = os.path.join(work, ".git", "info", "attributes")
os.makedirs(os.path.dirname(attributes), exist_ok=True)
with open(attributes, "w") as f:
    f.write("* filter=own diff=own\n")
own = {"filter.own.clean": "touch %s; cat" % started, "diff.own.textconv": "touch %s; cat" % started,
       "diff.own.command": "touch %s" % started}
for key, value in own.items():
    subprocess.run(["git", "-C", work, "config", key, value], check=True)
os.utime(os.path.join(work, "app.py"), (1, 1))
p, c, n = shell("git switch feat/there; git commit -m x")
check("shell-switch-starts-nothing", n == 1 and c["body"]["params"]["arguments"].get("branch") == "feat/there"
      and not os.path.exists(started), c)
def plumb(*args, given=""):
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    return subprocess.run(["git", "-C", work, *args], input=given, capture_output=True, text=True, check=True, env=env).stdout.strip()


# nor is an object that is not there fetched, by a program that the checkout names
tree = plumb("mktree", given="100644 blob %s\tfar.txt\n" % plumb("hash-object", "-w", "--stdin", given="far"))
plumb("branch", "feat/far", plumb("commit-tree", tree, "-m", "far"))
p, c, n = shell("git switch feat/far; git commit -m x")
check("shell-switch-other-tree", n == 1 and c["body"]["params"]["arguments"].get("branch") == "feat/far", c)
# a conflict with no merge waiting (`git stash pop`), in a file that both branches hold alike: git refuses the switch
stages = "".join("100644 %s %d\tclash.txt\n" % (plumb("hash-object", "-w", "--stdin", given=str(n)), n) for n in (1, 2, 3))
plumb("update-index", "--index-info", given=stages)
for name, command, branch in (("clash", "git switch feat/far; git commit -am x", "feat/work"),
                              ("clash-forced", "git switch -C feat/new; git commit -am x", "feat/work"),
                              ("clash-new", "git switch -c feat/new; git commit -am x", "feat/new")):
    p, c, n = shell(command)
    check("shell-switch-" + name, n == 1 and c["body"]["params"]["arguments"].get("branch") == branch, c)
plumb("update-index", "--force-remove", "clash.txt")
sequencer = os.path.join(work, ".git", "sequencer")  # a cherry-pick of several commits, between two of them
os.mkdir(sequencer)
p, c, n = shell("git switch -c feat/new; git commit -m x")
check("shell-switch-sequencer", n == 1 and c["body"]["params"]["arguments"].get("branch") == "feat/work", c)
os.rmdir(sequencer)
os.chmod(os.path.join(work, "app.py"), 0o755)
p, c, n = shell("git switch feat/far; git commit -m x")
check("shell-switch-mode", n == 1 and c["body"]["params"]["arguments"].get("branch") == "feat/work", c)
os.chmod(os.path.join(work, "app.py"), 0o644)
lacks = {"extensions.partialclone": "origin", "remote.origin.promisor": "true", "core.sshCommand": "touch %s; false" % started}
for key, value in lacks.items():
    subprocess.run(["git", "-C", work, "config", key, value], check=True)
missing = os.path.join(work, ".git", "objects", tree[:2], tree[2:])
os.rename(missing, missing + "-away")
p, c, n = shell("git switch feat/far; git commit -m x")
check("shell-switch-fetches-nothing", n == 1 and c["body"]["params"]["arguments"].get("branch") == "feat/work"
      and not os.path.exists(started), c)
os.rename(missing + "-away", missing)
for key in lacks:
    subprocess.run(["git", "-C", work, "config", "--unset", key], check=True)
for key in own:
    subprocess.run(["git", "-C", work, "config", "--unset", key], check=True)
os.remove(attributes)
# a long line is read at once: no pattern goes over it again and again
for name, command in (("switches", "git switch " * 4000), ("digits", "git switch " + "1" * 40000), ("quotes", "git switch 'a' " * 4000),
                      ("shells", "git switch x; " + "sh " * 15000), ("dash-shells", "echo sh " + "-sh " * 40000),
                      ("option-shells", "echo sh " + "-o sh " * 20000), ("gits", "echo " + "git " * 50000)):
    began = time.monotonic()
    p, c, n = shell(command + "\ngit commit -m x")
    check("shell-long-" + name, n == 1 and time.monotonic() - began < 10, time.monotonic() - began)
# a PR body's text is data: an -H inside it is never read as the branch, and nothing of it is sent
p, c, n = shell('gh pr create --title t --body "run it with -H secret-123"')
a = c["body"]["params"]["arguments"] if c else {}
check("shell-pr-body-is-data", n == 1 and a.get("branch") == "feat/work" and "secret-123" not in json.dumps(c["body"]), a)
# a --head in a variable falls back to the checkout's branch; a fork's owner:branch sends the branch alone
for name, command, branch in (("shell-pr-head-quoted", "gh pr create --head 'fix/x' --fill", "fix/x"),
                              ("shell-pr-head-variable", 'gh pr create --head "$BRANCH" --fill', "feat/work"),
                              ("shell-pr-head-fork", "gh pr create --head acme:fix/x --fill", "fix/x")):
    p, c, n = shell(command)
    a = c["body"]["params"]["arguments"] if c else {}
    check(name, n == 1 and a.get("branch") == branch and "'" not in json.dumps(a), a)

# 10 anything else sends nothing and starts no git or headers subprocess
shim = os.path.join(TMP, "shim")
os.mkdir(shim)
log = os.path.join(TMP, "git-ran")
with open(os.path.join(shim, "git"), "w") as f:
    f.write("#!/bin/sh\necho git >>%s\nexec %s \"$@\"\n" % (shlex.quote(log), shlex.quote(shutil.which("git"))))
os.chmod(os.path.join(shim, "git"), 0o755)
store(srv.origin, access="EXPIRED", expires_in=-10)  # a headers subprocess would renew it
srv.token_calls = 0
for command in ["ls -la", "git status", "echo commit-message", "git log --oneline | head", "cd other && git diff",
                "gh pr view 3", "cd $HOME && git commit -m x", "git --git-dir=x commit",
                "git -C $X push", "git commit-tree abc", "gitx push", "echo \"git commit\" > notes.txt",
                "cat > deploy.sh <<'EOF'\ngit push origin main\nEOF", "echo \"done; git commit -m y\""]:
    p, c, n = shell(command, extra={"PATH": shim + os.pathsep + os.environ["PATH"]})
    check("shell-plain-" + command, p.returncode == 0 and p.stdout == "" and p.stderr == "" and n == 0
          and srv.token_calls == 0 and not os.path.exists(log), (p.stdout, p.stderr, n, srv.token_calls))
store(srv.origin)
# a commit behind a variable is not told to Ergana either; it only starts the repository's own checks (repo-checks.py)
p, c, n = shell("FOO=1 git commit -m x")
check("shell-commit-only-checks", p.returncode == 0 and n == 0 and p.stderr == "" and p.stdout == "",
      (p.stdout, p.stderr, n))
# `<<` in quotes or arithmetic is no heredoc: the push after it is still sent
for command in ('echo "a << b"\ngit push origin HEAD', "echo $((1 << n))\ngit push origin HEAD"):
    p, c, n = shell(command)
    a = c["body"]["params"]["arguments"] if c else {}
    check("shell-no-heredoc-" + command, a.get("shell") == "push", (p.stdout, p.stderr, n))
nogit = tempfile.mkdtemp(dir=TMP)
p, c, n = shell("git commit -m x", cwd=nogit)
check("shell-not-a-checkout", p.returncode == 0 and n == 0 and p.stdout == "", (p.stdout, n))
p, c, n = shell("cd missing && git commit -m x")
check("shell-missing-dir", p.returncode == 0 and n == 0, n)
p, c, n = shell("git commit -m x", agent_type="ergana:check")
check("shell-check-agent", p.returncode == 0 and n == 0 and p.stdout == "", n)

# 11 the server's refusal reaches the developer as the hook output, in both languages
line = {"en": "Recording the change before the first edit.", "fr": "Enregistrement du changement avant la première modification."}
for lang, code in (("en", "en_US.UTF-8"), ("fr", "fr_FR.UTF-8")):
    deny = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": line[lang], "additionalContext": "Ergana paused this change."}}
    srv.mcp = (200, ok_body(json.dumps(deny)), [("Content-Type", "application/json")])
    p, _ = run(srv.origin, work, SHELL, lang=code, hook={"session_id": "s1", "cwd": work, "tool_input": {"command": "git commit -m x"}})
    out = json.loads(p.stdout) if p.stdout else {}
    check("shell-refused-" + lang, p.returncode == 0
          and out.get("hookSpecificOutput", {}).get("permissionDecisionReason") == line[lang], (p.stdout, p.stderr))

# N: session_state's name loses the parts other tools added to the title (session-name.sh's state file and parts)
srv.mcp = (200, ok_body("hello"), [("Content-Type", "application/json")])
cfg = os.path.join(TMP, "cfg")
pdata = os.path.join(TMP, "pdata")


def jesc(t):
    return json.dumps(t, ensure_ascii=False)[1:-1]


def named(title, sid="n1", parts=(), state=None, data=True, raw=(), titles=()):
    """The name session_state sends for the hook's session_title, with parts [(file, bytes)] declared and
    state (name, last, before, and what follows) written as session-name.sh does; `titles`: the transcript's."""
    shutil.rmtree(cfg, ignore_errors=True)
    shutil.rmtree(pdata, ignore_errors=True)
    folder = os.path.join(cfg, "session-title", sid.replace("/", "_"))
    os.makedirs(folder)
    for f, b in parts:
        with open(os.path.join(folder, f), "wb") as fh:
            fh.write(b)
    if state:
        os.makedirs(os.path.join(pdata, "session-names"))
        with open(os.path.join(pdata, "session-names", sid.replace("/", "_")), "wb") as fh:
            fh.write(("ergana\n" + "".join(jesc(x) + "\n" for x in state)).encode())
    for f, b in raw:
        os.makedirs(os.path.join(pdata, "session-names"), exist_ok=True)
        with open(os.path.join(pdata, "session-names", f), "wb") as fh:
            fh.write(b)
    env = {"CLAUDE_CONFIG_DIR": cfg}
    if data:
        env["CLAUDE_PLUGIN_DATA"] = pdata
    transcript = os.path.join(cfg, "t.jsonl")
    with open(transcript, "w") as fh:
        fh.write("".join('{"type":"custom-title","customTitle":"%s"}\n' % jesc(t) for t in titles))
    n = len(srv.calls)
    run(srv.origin, r, ["state=working", "name=.session_title"], tool="session_state", extra_env=env,
        hook={"session_id": sid, "cwd": r, "session_title": title, "transcript_path": transcript})
    return srv.calls[-1]["body"]["params"]["arguments"].get("name") if len(srv.calls) > n else None


P = [("a.prefix", b"F3 \xc2\xb7 ")]
check("name-prefix-stripped", named("F3 \xb7 Fix billing", parts=P, state=("Fix billing", "F3 \xb7 Fix billing", "")) == "Fix billing")
check("name-suffix-stripped", named("Fix billing [x]", parts=[("a.suffix", b" [x]\n")],
                                    state=("Fix", "q", "r")) == "Fix billing")
check("name-no-part-as-given", named("Fix billing", state=("Fix billing", "Fix billing", "")) == "Fix billing")
check("name-old-title-before", named("F3 \xb7 Old", parts=P, state=("New", "F3 \xb7 New", "F3 \xb7 Old")) == "New")
check("name-last-title-part-changed", named("Old \xb7 New", state=("New", "Old \xb7 New", "")) == "New")
# the person back to the title before (#87): the last title was written since it was set; and a title edited after a declared
# part changed (#88) loses the part it carries. The state's lines after `before`: size, the parts of last, those of before
BACK = ("New", "F4 \xb7 New", "F3 \xb7 Old", "0", "F4 \xb7 ", "", "F3 \xb7 ", "")
check("name-renamed-back", named("F3 \xb7 Old", state=BACK, titles=("F4 \xb7 New", "F3 \xb7 Old")) == "Old")
check("name-last-title-not-written-yet", named("F3 \xb7 Old", state=BACK, titles=("F3 \xb7 Old",)) == "New")
check("name-edited-after-a-part-changed", named("F3 \xb7 Mine [a]", parts=[("a.prefix", b"F4 \xc2\xb7 ")],
      state=("Fix", "F3 \xb7 Fix [a]", "", "0", "F3 \xb7 ", " [a]", "", "")) == "Mine")
check("name-bad-id-as-given", named("F3 \xb7 X", sid="a.b", parts=P, state=("X", "F3 \xb7 X", "")) == "F3 \xb7 X"
      and named("F3 \xb7 X", sid="a/b", parts=P, state=("X", "F3 \xb7 X", "")) == "F3 \xb7 X")
check("name-no-data-as-given", named("F3 \xb7 X", parts=P, state=("X", "F3 \xb7 X", ""), data=False) == "F3 \xb7 X")
check("name-no-state-parts-stripped", named("F3 \xb7 Fix billing", parts=P) == "Fix billing")
check("name-no-state-no-part-as-given", named("F3 \xb7 Fix billing") == "F3 \xb7 Fix billing")
check("name-bad-state-parts-stripped",
      named("F3 \xb7 X", parts=P, raw=[("n1", b"ergana\nY\n\\q\nF3 \xc2\xb7 X\n")]) == "X"
      and named("F3 \xb7 X", parts=P, raw=[("n1", b"Y\n")]) == "X"
      and named("F3 \xb7 X", parts=P, raw=[("n1", b"ergana\nY\n\xff\n\n")]) == "X")
cyr = "ж".encode() * 17
check("name-long-part-kept", named(cyr.decode() + "X", parts=[("a.prefix", cyr)], state=("X", "q", "r")) == cyr.decode() + "X")
check("name-invalid-utf8-part-kept", named("\u00e9X", parts=[("a.prefix", b"\xe9")], state=("X", "q", "r")) == "\u00e9X")
check("name-quote-backslash", named('say "hi" \\ now', state=('say "hi" \\ now', 'say "hi" \\ now', "")) == 'say "hi" \\ now')
check("name-escaped-once", named('P say "hi" \\', parts=[("a.prefix", b"P ")], state=('say "hi" \\', "q", "r")) == 'say "hi" \\')

# Q: StopFailure rate_limit: quota_resets_at=@transcript sends only the future reset time of the transcript's last rate_limit line
FUT = int(time.time()) + 7200
LINE = {"type": "assistant", "error": "rate_limit", "isApiErrorMessage": True, "apiError": "usage_limit_reached",
        "apiErrorParams": {"rate_limit_info": {"status": "rejected", "resetsAt": 1796788800, "rateLimitType": "seven_day"},
                           "plan_limit_line": "You've hit your weekly limit \u00b7 resets 5am (Europe/Paris)"},
        "quotaLimits": {"status": "rejected", "resetsAt": 1796788800, "rateLimitType": "seven_day"},
        "message": {"content": [{"type": "text", "text": "SECRET-TEXT"}]}}


def quota(lines, raw=None):
    tp = os.path.join(TMP, "transcript.jsonl")
    if raw is not False:
        with open(tp, "wb") as f:
            f.write(raw if raw is not None else ("\n".join(json.dumps(x) for x in lines) + "\n").encode())
    n = len(srv.calls)
    run(srv.origin, r, ["state=stopped", "quota_resets_at=@transcript"], tool="session_state",
        hook={"session_id": "s1", "cwd": r, "transcript_path": tp})
    return srv.calls[-1]["body"]["params"]["arguments"] if len(srv.calls) > n else None


def line(**kw):
    o = json.loads(json.dumps(LINE))
    for k, v in kw.items():
        o[k] = v
    return o


def future(t):
    return {"status": "rejected", "resetsAt": t}


a = quota([{"type": "user"}, line(apiErrorParams={"rate_limit_info": future(FUT)}), {"type": "system"}])
check("quota-sends-reset", a is not None and a.get("quota_resets_at") == FUT and a.get("state") == "stopped", a)
check("quota-sends-only-the-number", "SECRET-TEXT" not in json.dumps(srv.calls[-1]["body"])
      and "transcript" not in json.dumps(srv.calls[-1]["body"]) and set(a) <= {"session_id", "state", "quota_resets_at", "unattended",
      "plugin_version", "claude_code", "app", "place", "host"} | set(a), a)
a = quota([line(apiErrorParams={"plan_limit_line": "x"}, quotaLimits=future(FUT))])
check("quota-falls-back-to-quotaLimits", a is not None and a.get("quota_resets_at") == FUT, a)
a = quota([line(apiErrorParams={"rate_limit_info": future(FUT)}), line(apiErrorParams={"rate_limit_info": future(FUT + 60)})])
check("quota-takes-the-last-line", a is not None and a.get("quota_resets_at") == FUT + 60, a)
for name, lines in (("real-line-in-the-past", [LINE]), ("no-rate-limit-line", [{"type": "assistant", "error": "other"}]),
                    ("string-time", [line(apiErrorParams={"rate_limit_info": {"resetsAt": str(FUT)}}, quotaLimits={})]),
                    ("float-time", [line(apiErrorParams={"rate_limit_info": {"resetsAt": FUT + 0.5}}, quotaLimits={})])):
    a = quota(lines)
    check("quota-none-" + name, a is None, a)  # nothing sent: the session is not ended
a = quota(None, raw=b"not json\n\xff\xfe\n")
check("quota-none-garbage", a is None, a)
a = quota(None, raw=False)
check("quota-none-missing-file", a is None, a)

# An older Ergana that still lists rule packs on, and serves their checks to a push that names folders: the push and a
# commit then a push go through, its packs are never asked about, and nothing of them is printed.
def old_server(h):
    params = srv.calls[-1]["body"]["params"]
    answer = {}
    if params["name"] == "plugin_settings":
        answer = {"rule_packs": [{"pack": "clean", "applies_to": {"file": "package.json", "max_depth": 3}}]}
    elif "pack_folders" in params["arguments"]:
        answer = {"pack_checks": [{"id": "c1", "kind": "tool"}], "pack_lines": True}
    return h.reply(200, ok_body(json.dumps(answer)), [("Content-Type", "application/json")])


srv.mcp = old_server
for name, command in (("push", "git push"), ("commit-then-push", "git commit -m x && git push")):
    p, c, n = shell(command)
    check("old-server-packs-" + name, p.returncode == 0 and p.stdout == "{}" and p.stderr == "" and n == 1
          and c["body"]["params"]["name"] == "before_edit" and "pack_folders" not in c["body"]["params"]["arguments"],
          (p.stdout, p.stderr, n, c))

# The tokens of a session (session-tokens.py): only to the workspace they are of, and a refusal's code comes back.
where = repo()
store(srv.origin)
TOKENS = ["minutes=.minutes", "read_from=.read_from", "read_to=.read_to"]
given = {"session_id": "s7", "cwd": where, "workspace": "acme", "minutes": []}
srv.mcp = json_reply(200, {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": "No."}], "isError": True,
                                                                "structuredContent": {"error": {"code": "not_found", "message": "No."}}}})
srv.calls = []
p, _ = run(srv.origin, where, TOKENS, hook=given, tool="report_session_tokens")
sent = last(srv)["body"]["params"]["arguments"]
check("tokens-refusal-has-its-code", p.returncode == 0 and json.loads(p.stdout) == {"error": {"code": "not_found", "message": "No."}},
      (p.stdout, p.stderr))
check("tokens-body", sorted(sent) == ["minutes", "sent_at", "session_id"] and sent["minutes"] == [], sent)
srv.calls = []
p, _ = run(srv.origin, where, TOKENS, hook={**given, "workspace": "other"}, tool="report_session_tokens")
check("tokens-never-to-another-workspace", p.returncode == 1 and srv.calls == [] and p.stdout == "", (p.stderr, srv.calls))

shutil.rmtree(TMP, ignore_errors=True)
sys.exit(1 if failed else 0)
