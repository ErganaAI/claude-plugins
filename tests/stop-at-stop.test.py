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
import fields_file  # noqa: E402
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
with open(os.path.join(DATA, fields_file.NAME), "w") as f:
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

# 6b. a stop in a clean checkout (server#3737): asked about the worktrees this session's own calls changed, as a stop
# there, refused once per state of each, and only on the server's own word
OWN = os.path.join(SCRIPTS, "own-work.py")
hub = make_clone("hub")
ORIGIN = os.path.join(TMP, "hub-origin")
CALLS = [0]


def own(mode, **more):
    subprocess.run([sys.executable, "-I", OWN, mode], input=json.dumps(dict({"session_id": "s1", "cwd": hub}, **more)),
                   capture_output=True, text=True, env=dict(os.environ, HOME=HOME, CLAUDE_PLUGIN_DATA=DATA))


def bash(command, background=False, meanwhile=None):
    """One Bash call of the session or of its subagent (same session id), its hooks before and after."""
    CALLS[0] += 1
    call = {"tool_name": "Bash", "tool_use_id": "toolu_%d" % CALLS[0],
            "tool_input": dict({"command": command}, **({"run_in_background": True} if background else {}))}
    own("pre", **call)
    if meanwhile:
        meanwhile()
    said = subprocess.run(["sh", "-c", command], cwd=hub, check=True, capture_output=True, text=True).stdout
    own("post", tool_response={"stdout": said}, **call)


def session():
    reset()
    srv.calls.clear()
    with open(os.path.join(DATA, fields_file.NAME), "w") as f:
        json.dump({"at": time.time(), "ok": True, "fields": {"check_done": ["checkouts"]}}, f)
    own("start", source="startup")


def worktree(name):
    """A worktree another agent made: a branch with one commit of its own, pushed."""
    path = os.path.join(TMP, "wt-" + name)
    git(hub, "worktree", "add", "-q", "-b", name, path)
    with open(os.path.join(path, name + ".py"), "w") as f:
        f.write("a = 1\n")
    git(path, "add", ".")
    git(path, "commit", "-qm", name)
    git(path, "push", "-q", "origin", name)
    return path


def fp_of(path):
    return subprocess.run(["sh", FP, path], capture_output=True, text=True).stdout.strip()


def later(minutes=6):
    """The stops since are `minutes` old."""
    for folder, _, names in os.walk(os.path.join(DATA, "due")):
        for n in names:
            os.utime(os.path.join(folder, n), (time.time() - minutes * 60,) * 2)


def quiet(name, answer=None, calls=0):
    srv.answer = answer or refuse
    said = run(srv.origin, hub)
    check("clean: %s: the stop passes" % name, said == "", said)
    check("clean: %s: %d question(s)" % (name, calls), len(asked(srv)) == calls, srv.calls)


theirs = worktree("theirs")
session()
quiet("a session that changed nothing")
bash("cd %s && git log -1 && ls" % theirs)
quiet("another session's worktree, only read")
bash("d=%s; cd $d && ls" % theirs)
quiet("another session's worktree, read through a variable")
bash("cd %s && ls" % theirs, background=True)
quiet("another session's worktree, a read in the background")



def their_commit(path=theirs):
    git(path, "commit", "-q", "--allow-empty", "-m", "their work")
    git(path, "push", "-q", "origin", "HEAD")


bash("cd %s && ls && echo git commit" % theirs, meanwhile=their_commit)
quiet("another session commits in its worktree while this one reads it")
bash("cd %s && touch report.xml" % theirs)
quiet("a file a test left in another session's worktree")
os.remove(os.path.join(theirs, "report.xml"))
bash("cd %s && git commit -m none; true" % theirs, meanwhile=their_commit)
quiet("another session's commit while this one's found nothing to commit")

# another repository, and another clone of this one with a git config of its own: never read nor asked about
for name, url in (("personal", None), ("again", ORIGIN)):
    if url is None:
        path = make_clone(name)
    else:
        path = os.path.join(TMP, name)
        subprocess.run(["git", "clone", "-q", url, path], check=True)
    git(path, "checkout", "-q", "-b", "mine-" + name)
    ran = os.path.join(TMP, name + "-ran")
    with open(os.path.join(TMP, name + ".sh"), "w") as f:
        f.write("#!/bin/sh\ntouch %s\n" % ran)
    os.chmod(os.path.join(TMP, name + ".sh"), 0o755)
    bash("cd %s && echo 'a = 1' > p.py && git add . && git commit -qm p && git push -q origin HEAD" % path)
    git(path, "config", "core.fsmonitor", os.path.join(TMP, name + ".sh"))
    quiet("a pushed branch in %s" % ("another repository" if url is None else "another clone"))
    check("clean: %s: no program of its git config runs" % name, not os.path.exists(ran))

work = os.path.join(TMP, "wt-sub")
session()
bash("git worktree add -q -b sub %s" % work)
bash("cd %s && echo 'a = 1' > sub.py && git add . && git commit -qm sub" % work)
quiet("a worktree never pushed")
bash("git -C %s push -q origin sub" % work)
bash("cd %s && ls" % theirs, background=True)
quiet("the worktree is not due, and another session's, only read, is not asked about", through, 1)
quiet("not due a moment ago, same state: asked again, it may have become due", through, 2)
srv.calls.clear()
check("clean: not due: nothing kept", os.listdir(os.path.join(DATA, "refused")) == [] and cleared_files() == [])
for name, answer in (("the server fails", lambda body: (500, {"error": "boom"})),
                     ("an unreadable answer", lambda body: (200, tool_answer({"through": "no"})))):
    quiet(name, answer, 1)
    srv.calls.clear()
srv.answer = refuse
out = run(srv.origin, hub)
check("clean: a due worktree: refused", out and json.loads(out) == EN, out)
args = asked(srv)[0]["params"]["arguments"] if asked(srv) else {}
check("clean: asked as a stop in that worktree", args.get("at_stop") is True and args.get("branch") == "sub"
      and args.get("fingerprint") == fp_of(work) and args.get("origin") is True and args.get("checkouts") == [
          {"branch": "sub", "repo": args.get("repo"), "fingerprint": fp_of(work), "empty": False, "changed": True}], args)
check("clean: the worktree's path is never sent", work not in json.dumps(srv.calls), srv.calls)
listed = subprocess.run([sys.executable, "-I", OWN, "list", "check_done", "s1", hub], capture_output=True, text=True,
                        env=dict(os.environ, HOME=HOME, CLAUDE_PLUGIN_DATA=DATA)).stdout
check("clean: the agent's own check_done lists it too", '"branch":"sub"' in listed, listed)
srv.calls.clear()
quiet("the same state again, on a new turn")
bash("cd %s && echo 'b = 2' >> sub.py && git commit -qam more && git push -q origin sub" % work)
out = run(srv.origin, hub)
check("clean: a new state of the worktree: refused again", out and json.loads(out) == EN, out)


bash("cd %s && echo 'c = 3' >> sub.py && git add . && git commit -m \"$(cat <<'EOF'\nLonger; words && more\nEOF\n)\" | cat && git push -q origin sub" % work)
out = run(srv.origin, hub)
check("clean: a commit whose message comes in a heredoc is seen", out and json.loads(out) == EN, out)
session()
bash("cd %s && echo 'd = 4' >> sub.py && git commit -qam d && git push -q origin sub" % work)
tip = subprocess.run(["git", "-C", work, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
git(work, "reset", "-q", "--hard", "HEAD~1")
quiet("the worktree no longer holds this session's commit")
git(work, "reset", "-q", "--hard", tip)


def sent(tool):
    session()
    bash("cd %s && echo '# x' >> sub.py && git commit -qam x && git push -q origin sub" % work)
    if tool:
        key = subprocess.run(["sh", FP, "--key", work], capture_output=True, text=True).stdout.strip()
        os.makedirs(os.path.join(DATA, "sent"))
        with open(os.path.join(DATA, "sent", "s1.%s.%s" % (key, tool)), "w") as f:
            f.write(fp_of(work) + "\n")


sent("begin_check")
quiet("a check of it is running")
sent("record_check")
quiet("this state was checked")
sent(None)
with open(os.path.join(DATA, fields_file.NAME), "w") as f:
    json.dump({"at": time.time(), "ok": True, "fields": {"check_done": []}}, f)
quiet("an Ergana that takes no list")
sent(None)
os.chmod(os.path.join(DATA, "refused"), 0o500)
quiet("a refusal that cannot be kept", refuse, 1)
os.chmod(os.path.join(DATA, "refused"), 0o700)
session()
bash("cd %s && git checkout -q --detach origin/theirs" % work)
quiet("someone's commit only checked out, detached")
bash("git -C %s checkout -q sub" % work)
srv.calls.clear()
git(ORIGIN, "merge", "-q", "sub")
git(hub, "pull", "-q", "--ff-only")
quiet("a worktree merged since")
bash("cd %s && echo '# y' >> sub.py && git commit -qam y && git push -q origin sub" % work)
git(hub, "worktree", "remove", "--force", work)
quiet("a worktree deleted since")
many = []
for n in range(5):
    many.append(os.path.join(TMP, "wt-many%d" % n))
    git(hub, "worktree", "add", "-q", "-b", "many%d" % n, many[-1])
session()
for path in many:
    bash("cd %s && echo 'a = 1' > m.py && git add . && git commit -qm m && git push -q origin HEAD" % path)
branches = lambda: [c["params"]["arguments"]["branch"] for c in asked(srv)]  # noqa: E731
quiet("five worktrees: three at one stop", through, 3)
check("clean: the latest commits first", branches() == ["many4", "many3", "many2"], branches())
quiet("the others first at the next stop", through, 6)
check("clean: then the one asked about longest ago", branches()[3:] == ["many1", "many0", "many4"], branches())
os.makedirs(os.path.join(DATA, "sent"), exist_ok=True)
for path in many[:4]:
    key = subprocess.run(["sh", FP, "--key", path], capture_output=True, text=True).stdout.strip()
    with open(os.path.join(DATA, "sent", "s1.%s.record_check" % key), "w") as f:
        f.write(fp_of(path) + "\n")
srv.calls.clear()
quiet("three already checked", through, 0)
quiet("they are left alone: the next stop asks about the last one", through, 1)
later()
srv.calls.clear()
srv.answer = lambda body: (time.sleep(20), (200, tool_answer({"through": False})))[1]
t0 = time.monotonic()
out = run(srv.origin, hub)
check("clean: a slow server: the stop passes within 8 s", out == "" and time.monotonic() - t0 < 8,
      (out, time.monotonic() - t0))
srv.calls.clear()
review = os.path.join(TMP, "wt-review")
git(hub, "worktree", "add", "-q", "--detach", review)
session()
bash("cd %s && git checkout -q -b look origin/theirs" % review)
git(review, "push", "-q", "origin", "look")
quiet("a branch only checked out to read it")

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
