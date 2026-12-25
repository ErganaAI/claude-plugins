#!/usr/bin/env python3
"""A push on the same command line as a commit gets the rule packs' checks (#276): ergana-hook.py, repo-checks.py's
reading of the line and pack-checks.py's real Python engine, against a loopback fake server that serves a pack for the
folders it is told and refuses a failed check of an Enforced one, as Ergana does:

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


CHECK = {"pack": "clean", "check_id": "no-eval", "kind": "pattern", "engine": 1, "result": "exit_code",
         "rule": {"engine": 1, "language": "python", "files": {"extensions": [".py"]},
                  "report": {"node": {"call": {"callee": {"equals": "eval"}}}}}}
PACK = {"pack": "clean", "applies_to": {"file": "package.json", "json_has_any": ["name"], "max_depth": 3, "ignore": []}}
REFUSED = "Ergana › push refused by a rule pack"
COMMIT_ANSWER = {"systemMessage": "Ergana › a colleague works on this branch"}


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self):  # http.server's own looks up this address's name, slow on some machines
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class Fake:
    """`modes`: the pack's active settings, the first one applying here; none: no pack on. `slow`: seconds per tool."""

    def __init__(self):
        self.modes, self.calls, self.slow, self.broken, self.raw = [], [], {}, (), []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                raw = self.rfile.read(int(self.headers["Content-Length"])).decode()
                params = json.loads(raw)["params"]
                name, given = params["name"], params["arguments"]
                outer.calls.append((name, given))
                outer.raw.append(raw)
                time.sleep(outer.slow.get(name, 0) or outer.slow.get("%s:%s" % (name, given.get("shell")), 0))
                structured = outer.answer(name, given)
                body = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {
                    "content": [{"type": "text", "text": json.dumps(structured)}], "structuredContent": structured}}).encode()
                self.send_response(500 if name in outer.broken else 200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        httpd = Server(("127.0.0.1", 0), H)
        self.origin = "http://127.0.0.1:%d" % httpd.server_address[1]
        threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def answer(self, name, given):
        if name == "plugin_settings":
            return {"rule_packs": [PACK] if self.modes else []}
        if name == "before_edit":
            if given["shell"] != "push":
                return COMMIT_ANSWER
            folders = given.get("pack_folders")
            return {"pack_checks": [dict(CHECK, folders=folders)], "pack_lines": True} if self.modes and folders else {}
        if name == "report_pack_checks":
            bad = [f for r in given["results"] if r["outcome"] == "failed" for f in r["findings"]]
            if not bad:
                return {"decision": "allow"}
            found = "\n".join("- %s:%s" % (f["file"], f["line"]) for f in bad)
            if self.modes[0] == "enforced":
                return {"decision": "refuse", "message": REFUSED, "additionalContext": found}
            return {"decision": "allow", "message": "Ergana › advice", "additionalContext": found}
        return {}

    def named(self, tool):
        return [given for name, given in self.calls if name == tool]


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


def repo(files=None):
    """A checkout on a branch with nothing of its own yet, one project in web/, and `files` left uncommitted."""
    top = tempfile.mkdtemp(dir=TMP)
    git(top, "init", "-q", "-b", "main")
    write(top, {".ergana": "workspace = acme\n", "web/package.json": '{"name": "web"}', "web/old.py": "x = 1\neval('0')\n",
                "docs/a.md": "a\n"})
    git(top, "add", "-A")
    git(top, "commit", "-q", "-m", "first")
    git(top, "init", "-q", "--bare", top + ".git")
    git(top, "remote", "add", "origin", "file://" + top + ".git")
    git(top, "push", "-q", "-u", "origin", "main")
    git(top, "remote", "set-head", "origin", "main")
    git(top, "checkout", "-q", "-b", "feat/x")
    write(top, files or {})
    return top


def run(top, command, modes=("enforced",), slow=None, broken=(), cwd=None, timeout=90):
    """The hook's answer for one Bash call: {"deny", "context", "lines", "stdout", "seconds"}."""
    srv.calls, srv.raw, srv.modes, srv.slow, srv.broken = [], [], list(modes), slow or {}, broken
    at = time.monotonic()
    p = subprocess.run([sys.executable, "-I", HOOK, "before_edit", str(timeout), "agent_type=.agent_type", "agent_id=.agent_id",
                        "command=.tool_input.command"], capture_output=True, text=True, timeout=timeout + 10, cwd=top,
                       input=json.dumps({"session_id": "s1", "cwd": cwd or top, "agent_type": "main", "agent_id": "a1",
                                         "tool_input": {"command": command}}),
                       env=dict(ENV, CLAUDE_PROJECT_DIR=top, CLAUDE_PLUGIN_DATA=os.path.join(TMP, "data")))
    took = time.monotonic() - at
    out = json.loads(p.stdout) if p.stdout.strip() else {}
    said = out.get("hookSpecificOutput", {})
    return {"deny": said.get("permissionDecisionReason") if said.get("permissionDecision") == "deny" else None,
            "context": said.get("additionalContext", ""), "lines": out.get("systemMessage", "").split("\n"),
            "stdout": p.stdout, "stderr": p.stderr, "code": p.returncode, "seconds": took}


BAD = {"web/a.py": "y = 1\nz = eval('1')\n"}
GOOD = {"web/a.py": "y = 1\n"}
PARTLY = "Ergana › the rule packs could not fully check this push: commit and push in two separate commands to get the full check"
NOT_RUN = "Ergana › a rule pack check could not run"

# -- the violation of an Enforced pack, only about to be committed, is refused ---------------------------------------
top = repo(BAD)
git(top, "add", "-A")
r = run(top, "git commit -m x && git push")
check("a violation of an Enforced pack is refused on `git commit -m x && git push`",
      r["deny"] == REFUSED and r["context"].endswith("- web/a.py:2"), r)
check("the answer of the commit still reaches the person, and pack_checks nobody", COMMIT_ANSWER["systemMessage"] in r["lines"]
      and "pack_checks" not in r["stdout"], r)
result = (srv.named("report_pack_checks") or [{"results": [{}]}])[0]["results"][0]
check("a file only about to be committed is never reported as proven", "checked_files" not in result, result)
r = run(top, "git commit -m 'private words' && git push origin HEAD")
check("nothing of the command, of the message or of a local path is sent",
      r["deny"] and not any(w in text for text in srv.raw for w in ("private words", "&&", "git commit", TMP + "/home", '"%s' % top)),
      srv.raw)

top = repo(BAD)
HEREDOC = "git add -A && git commit -m \"$(cat <<'EOF'\nIt's done; a > b\nEOF\n)\" && git push 2>&1 | tail -3"
for name, command in {
        "git add on the line": "git add web/a.py && git commit -m x && git push",
        "git add -A, a message in a heredoc, output cut": HEREDOC,
        "semicolons": "git add -A; git commit -m x; git push",
        "newlines": "git add -A\ngit commit -m x\ngit push -u origin feat/x\n",
        "two commits, the violation in the first": "git add web && git commit -m x && git commit --allow-empty -m y && git push",
        "two commits, the violation in the second": "git commit --allow-empty -m y && git add web && git commit -m x && git push",
        "a new branch": "git checkout -b feat/y && git add -A && git commit -m x && git push -u origin feat/y",
        "sh -c": "sh -c 'git add -A && git commit -m x && git push'",
        "a push before too": "git push; git add -A && git commit -m x && git push",
        "a variable before git": "FOO=1 git add -A && FOO=1 git commit -m x && FOO=1 git push",
        "status and log on the line": "git status --short && git add -A && git commit -q -m x && git log -1 && git push",
        "assignments": "M=x; git add -A && git commit -m \"$M\" && git push",
        "the branch's name from git": "git add -A && git commit -m x && git push origin $(git branch --show-current)",
        "a program after the commit": "git add -A && git commit -m x && sleep 0 && git push"}.items():
    r = run(top, command)
    check("refused: " + name, r["deny"] == REFUSED and "- web/a.py:2" in r["context"], r)
r = run(top, "git -C %s add -A && git -C %s commit -m x && git -C %s push" % (top, top, top), cwd=TMP)
check("refused: git -C from another folder", r["deny"] == REFUSED, r)
r = run(top, "cd web && git add . && git commit -m x && git push")
check("refused: from a folder of the checkout", r["deny"] == REFUSED, r)
r = run(top, "git add -A && git commit -m x && git push", modes=("advisory",))
check("Advisory: the push goes through, the finding reaches the agent", not r["deny"] and "- web/a.py:2" in r["context"], r)

top = repo()
write(top, {"web/old.py": "x = 1\neval('0')\neval('2')\n"})
r = run(top, "git commit -am x && git push")
check("refused: commit -a, on the changed line only", r["deny"] == REFUSED and r["context"].endswith("- web/old.py:3")
      and "old.py:2" not in r["context"], r)

# -- what the line does not push is not judged -----------------------------------------------------------------------
top = repo(dict(BAD, **{"docs/b.md": "b\n", "web/ok.py": "k = 1\n"}))
for name, command in {"another file left out of the commit": "git add web/ok.py && git commit -m x && git push",
                      "no project's file": "git add docs && git commit -m x && git push"}.items():
    r = run(top, command)
    check("goes through: " + name, not r["deny"] and r["lines"] == [COMMIT_ANSWER["systemMessage"]], r)
git(top, "branch", "other")
r = run(top, "git add -A && git commit -m x && git push origin other")
check("goes through: the push of another branch, which does not hold the commit", not r["deny"], r)
r = run(top, "git add -A && git commit -m x && git push origin feat/x:refs/heads/other")
check("refused: this branch pushed under another name", r["deny"] == REFUSED, r)
elsewhere = repo(BAD)
r = run(top, "git add -A && git commit -m x && git -C %s push" % elsewhere)
check("a commit and a push in two checkouts: the push is judged in its own", not r["deny"]
      and [c.get("repo") for c in srv.named("plugin_settings")] == ["file://" + elsewhere + ".git"], (r, srv.calls))

# -- a line that cannot be judged beforehand goes through with one line, Enforced or not (DR-0405.D1) ------------------
top = repo(BAD)
UNSURE = {"a file the line writes": "echo 'eval(1)' > web/n.py && git add -A && git commit -m x && git push",
          "a program before the commit": "node gen.js && git add -A && git commit -m x && git push",
          "a formatter, commit -a": "ruff format && git commit -am x && git push",
          "a test before the add": "if [ -f web/a.py ]; then git add -A; fi; git commit -m x && git push",
          "another branch moved to the commit": "git add -A && git commit -m x && git branch -f other && git push origin other",
          "two pushes": "node gen.js && git add -A && git commit -m x && git push && git push origin HEAD:copy",
          "git add of a variable": 'git add "$F" && git commit -m x && git push',
          "git merge before the commit": "git merge other && git commit --allow-empty -m x && git push"}
for name, command in UNSURE.items():
    for modes in (("enforced",), ("advisory",), ("enforced", "advisory")):
        r = run(top, command, modes=modes)
        check("%s: goes through with one line: %s" % ("+".join(modes), name), not r["deny"]
              and r["lines"] == [COMMIT_ANSWER["systemMessage"], PARTLY], r)
check("no other tool is asked for it", {name for name, _ in srv.calls} == {"plugin_settings", "before_edit"}, srv.calls)
r = run(top, UNSURE["a program before the commit"], modes=())
check("no pack on: nothing is said", json.loads(r["stdout"]) == COMMIT_ANSWER, r)
r = run(top, 'cd "$D" && git commit -m x && git push')
check("a folder in a variable: goes through with the line", not r["deny"] and r["lines"] == [PARTLY], r)
r = run(top, 'cd "$D" && git commit -m x && git push', modes=())
check("a folder in a variable, no pack on: nothing is said", r["stdout"] == "" and r["code"] == 0, r)
r = run(top, "git add -A && git commit -m x && git push")
check("the same violation on a line that can be judged is refused", r["deny"] == REFUSED and PARTLY not in r["lines"], r)
# a push first on the line was judged before the whole line was read: what is already committed still is
FIRST = "git push; node gen.js && git add -A && git commit -m y && git push"
git(top, "add", "-A")
git(top, "commit", "-q", "-m", "x")
r = run(top, FIRST)
check("a push first on the line keeps its check, and its refusal", r["deny"] == REFUSED, r)
r = run(repo(GOOD), FIRST)
check("a push first on the line, nothing found: one line for the later push", not r["deny"] and r["lines"].count(PARTLY) == 1, r)

# -- everything else is as it was ------------------------------------------------------------------------------------
top = repo(BAD)
command = "git add -A && git commit -m x && git push"
r = run(top, command, modes=(), slow={"plugin_settings": 1.5, "before_edit": 1.5})
check("no pack on: the commit's answer, unchanged", json.loads(r["stdout"]) == COMMIT_ANSWER
      and [c["shell"] for c in srv.named("before_edit")] == ["commit"], (r, srv.calls))
check("no pack on: the two questions are asked at once", r["seconds"] < 2.8, r["seconds"])
r = run(top, command, broken=("plugin_settings",))
check("packs that cannot be read: the commit's answer, and the log says it", json.loads(r["stdout"]) == COMMIT_ANSWER
      and "not learned" in r["stderr"], r)
r = run(top, command, modes=(), slow={"plugin_settings": 6})
check("packs asked for a slow Ergana: no more than a second after the commit's answer, and no line",
      r["seconds"] < 3.5 and json.loads(r["stdout"]) == COMMIT_ANSWER, r)
ENV["ERGANA_COMMIT_WAIT"] = "3"
r = run(top, command, slow={"before_edit": 8})
check("a slow Ergana: waited for once, one line", not r["deny"] and len(r["lines"]) == 1 and r["seconds"] < 5.5
      and len(srv.named("before_edit")) == 1, r)
r = run(top, command, slow={"before_edit:push": 8})
check("the push's own question slow: both in the wait of one", not r["deny"] and r["seconds"] < 5.5, r)
del ENV["ERGANA_COMMIT_WAIT"]
r = run(top, "git push; " + command, broken=("plugin_settings",))
check("a push first on the line, packs that cannot be read: the not-run line, as before", NOT_RUN in r["lines"], r)
r = run(top, command, broken=("report_pack_checks",))
check("a report that fails: goes through and says so", not r["deny"] and "Ergana › HTTP 500" in r["lines"], r)
r = run(top, "node gen.js && git push")
check("a program before a push with no commit: as today", not r["deny"] and PARTLY not in r["stdout"]
      and [c["shell"] for c in srv.named("before_edit")] == ["push"], (r, srv.calls))
r = run(top, "git add -A && git commit -m x")
check("a commit alone asks for no pack", not srv.named("plugin_settings") and json.loads(r["stdout"]) == COMMIT_ANSWER, srv.calls)

# -- never a refusal that a commit, then a push alone, would not give --------------------------------------------------
# (what is on disk, the line up to its push, the push, whether the line is judged beforehand): the line's verdict, then the
# commit really made and the push asked for alone. A line judged beforehand gives the same verdict and the same findings.
NEW, EVAL = "printf 'z = eval(1)\\n' > ", "printf 'z = 1\\ny = eval(2)\\n' > "
TABLE = {
    "a new file": (NEW + "web/a.py", "git add -A && git commit -m x", "git push", True),
    "a changed file": ("echo 'eval(3)' >> web/old.py", "git commit -am x", "git push", True),
    "a line above the old eval": ("printf 'a = 0\\nx = 1\\neval(0)\\n' | sed \"s/(0)/('0')/\" > web/old.py", "git commit -am x",
                                  "git push", True),
    "git mv, staged": ("git mv web/old.py web/new.py", "git commit -m x", "git push", False),
    "git mv and a change, staged": ("git mv web/old.py web/new.py; echo 'eval(3)' >> web/new.py", "git commit -am x", "git push",
                                    False),
    "mv, then git add -A": ("mv web/old.py web/new.py", "git add -A && git commit -m x", "git push", False),
    "mv on the line": ("true", "git mv web/old.py web/new.py && git commit -m x", "git push", False),
    "the old file deleted by an earlier commit": ("cp web/old.py k; git rm -q web/old.py; git commit -qm d; mv k web/new.py",
                                                  "git add -A && git commit -m x", "git push", False),
    "git rm of a file already pushed": (NEW + "web/a.py; git add -A; git commit -qm a", "git rm -q web/a.py && git commit -m x",
                                        "git push", False),
    "taken out of git, kept on disk": ("git rm -q --cached web/old.py", "git commit -m x", "git push", False),
    "taken out of git and ignored": ("git rm -q --cached web/old.py; echo old.py > .gitignore", "git add -A && git commit -m x",
                                     "git push", False),
    "taken out of git, another folder added": ("git rm -q --cached web/old.py; echo k > docs/k.md",
                                               "git add docs && git commit -m x", "git push", False),
    "taken out of git, nothing to compare with": ("git remote remove origin; git branch -qD main; git rm -q --cached web/old.py",
                                                  "git commit -m x", "git push", False),
    "a look at the diff": (NEW + "web/a.py", "git add -A && git diff --cached --stat && git commit -m x", "git push", True),
    "an add only when a diff is empty": (NEW + "web/a.py; echo k > docs/a.md",
                                         "git diff --quiet && git add web/a.py; git commit -m x docs/a.md", "git push", False),
    "a file of an earlier commit deleted": (NEW + "web/a.py; git add -A; git commit -qm a; rm web/a.py",
                                            "git add -A && git commit -m x", "git push", True),
    "an earlier commit's line taken back": ("echo 'eval(3)' >> web/old.py; git commit -qam a; git checkout -q HEAD~ web/old.py",
                                            "git commit -am x", "git push", True),
    "an earlier commit's violation": (NEW + "web/a.py; git add -A; git commit -qm a; echo k > docs/k.md",
                                      "git add docs && git commit -m x", "git push", True),
    "an unquoted glob": ("mkdir web/sub; echo k > web/ok.py; " + NEW + "web/sub/bad.py", "git add web/*.py && git commit -m x",
                         "git push", False),
    "a quoted glob": ("mkdir web/sub; echo k = 1 > web/ok.py; " + NEW + "web/sub/bad.py",
                      "git add 'web/*.py' && git commit -m x", "git push", True),
    "a commit of some paths": (NEW + "web/a.py; echo k = 1 > web/ok.py; git add -A", "git commit -m x web/ok.py", "git push", True),
    "a commit of a glob": (EVAL + "web/old.py; mkdir web/sub; " + NEW + "web/sub/b.py; git add web/sub",
                           "git commit -m x web/*.py", "git push", False),
    "git add -n": (NEW + "web/a.py; echo k > docs/a.md", "git add -n web; git commit -am x", "git push", False),
    "git add -N": (NEW + "web/a.py; echo k > docs/a.md", "git add -N web/a.py; git commit -m x docs/a.md", "git push", False),
    "git add -u": (NEW + "web/a.py; echo k > docs/a.md", "git add -u && git commit -m x", "git push", True),
    "a dry run": (NEW + "web/a.py; git add -A", "git commit --dry-run", "git push", False),
    "a dry run, shortened": (NEW + "web/a.py; git add -A", "git commit --dry -m x", "git push", False),
    "commit --short": (NEW + "web/a.py; git add -A", "git commit --short -m x", "git push", False),
    "an add that does not run": (NEW + "web/a.py; echo k > docs/a.md",
                                 "test -f none && git add web/a.py; git commit -m x docs/a.md", "git push", False),
    "an add behind ||": (NEW + "web/a.py; echo k > docs/a.md", "true || git add web/a.py; git commit -m x docs/a.md", "git push",
                         False),
    "an if that does not hold": (NEW + "web/a.py; echo k > docs/a.md",
                                 "if [ -f none ]; then git add web; fi; git commit -am x", "git push", False),
    "a commit undone": (NEW + "web/a.py; git add -A", "git commit -m x && git reset -q --hard HEAD~1", "git push", False),
    "unstaged on the line": (NEW + "web/a.py; git add -A; echo k > docs/a.md",
                             "git reset -q && git add docs && git commit -m x", "git push", False),
    "a formatter": (NEW + "web/a.py", "sed -i.bak s/eval/print/ web/a.py && rm web/a.py.bak && git add -A && git commit -m x",
                    "git push", False),
    "an ignore file given on the line": ("echo a.py > ig; " + NEW + "web/a.py; echo k > docs/a.md",
                                         "git -c core.excludesFile=\"$PWD/ig\" add -A && git commit -m x", "git push", False),
    "a name and a hook setting": (NEW + "web/a.py", "git add -A && git -c user.name=n commit -m x", "git push", True),
    "another index": (NEW + "web/a.py; echo k > docs/a.md",
                      "export GIT_INDEX_FILE=$PWD/ix; git add -A; unset GIT_INDEX_FILE; git commit -am x", "git push", False),
    "a function never called": (NEW + "web/a.py; echo k > docs/a.md", "f() { git add web; }; git commit -am x", "git push", False),
    "a merge being concluded": ("git checkout -q main; %s; git add -A; git commit -qm m; git push -q; git checkout -q feat/x;"
                                " echo k > docs/k.md; git add -A; git commit -qm k; git merge -q --no-commit main" % (NEW + "web/m.py"),
                                "git commit -m merge", "git push", False),
    "an amend": (NEW + "web/a.py; git add -A; git commit -qm a; echo 'z = 1' > web/a.py", "git commit -a --amend --no-edit",
                 "git push --force-with-lease", True),
    "an amend that adds one": ("echo 'z = 1' > web/a.py; git add -A; git commit -qm a; " + NEW + "web/a.py",
                               "git commit -qa --amend -m b", "git push -f", True),
    "in a subshell, output cut": (NEW + "web/a.py", "(cd web && git add .) && git commit -m x 2>&1 | tail -3 && git log -1",
                                  "git push 2>&1 | tail -1", True),
    "a new branch": (NEW + "web/a.py", "git checkout -b feat/y; git add -A; git commit -m x", "git push -u origin feat/y", True),
    "an empty commit": (NEW + "web/a.py", "git commit --allow-empty -m x", "git push", True),
    "a file under no project": (NEW + "docs/a.py", "git add -A && git commit -m x", "git push", True),
    "a branch already pushed": (NEW + "web/a.py; git add -A; git commit -qm a; git push -qu origin feat/x; echo k = 1 >> web/a.py",
                                "git commit -am x", "git push", True),
    "main merged in before": ("git checkout -q main; %s; git add -A; git commit -qm m; git push -q; git checkout -q feat/x;"
                              " echo k > docs/k.md; git add -A; git commit -qm k; git push -qu origin feat/x; git merge -q --no-edit main;"
                              " echo k = 1 >> web/m.py" % (NEW + "web/m.py"), "git commit -am x", "git push", True),
    "a merge squashed": ("git checkout -q main; %s; git add -A; git commit -qm m; git push -q; git checkout -q feat/x;"
                         " git merge -q --squash main" % (NEW + "web/m.py"), "git commit -m x", "git push", True),
    "a pre-commit hook that fixes the file": (
        NEW + "web/a.py; printf '#!/bin/sh\\nsed s/eval/print/ web/a.py > k && mv k web/a.py && git add web/a.py\\n'"
        " > .git/hooks/pre-commit; chmod +x .git/hooks/pre-commit", "git add web && git commit -m x", "git push", False),
    "a hooks folder of its own": (
        NEW + "web/a.py; mkdir hk; printf '#!/bin/sh\\n' > hk/pre-commit; chmod +x hk/pre-commit; git config core.hooksPath hk",
        "git add web && git commit -m x", "git push", False),
    "a file name with a space and an accent": (NEW + "'web/\u00e9 a.py'", "git add -A && git commit -m x", "git push", True),
    "a file ignored": ("echo a.py > .gitignore; " + NEW + "web/a.py", "git add -A && git commit -m x", "git push", True),
    "a file ignored, forced in": ("echo a.py > .gitignore; " + NEW + "web/a.py", "git add -Af && git commit -m x", "git push", True),
    "a deletion only": ("rm web/old.py", "git commit -am x", "git push", True),
    "main with no remote of its own": ("git checkout -q main; git remote remove origin; " + NEW + "web/a.py",
                                       "git add -A && git commit -m x", "git push origin main", True),
}
for name, (before, commit, push, judged) in TABLE.items():
    top = repo()
    subprocess.run(["sh", "-c", before], cwd=top, check=True, env=ENV, capture_output=True)
    whole = run(top, commit + (" && " if ";" not in commit else "; ") + push)
    if judged:
        subprocess.run(["sh", "-c", commit], cwd=top, env=ENV, capture_output=True)
        alone = run(top, push)
        check("as in two steps: " + name, whole["deny"] == alone["deny"] and PARTLY not in whole["lines"]
              and whole["context"] == alone["context"], (whole, alone))
    else:
        check("not judged, never refused: " + name, not whole["deny"] and whole["lines"].count(PARTLY) == 1, whole)
top = repo(BAD)
git(top, "add", "-A")
for name, other in {"||": "git commit -m x || git push", "&": "git commit -m x & git push",
                      "a commit before the one pushed": "git commit -m x && git push origin HEAD~1:main",
                      "a push option not known": "git commit -m x && git push --all"}.items():
    r = run(top, other)
    check("not judged, never refused: " + name, not r["deny"] and r["lines"].count(PARTLY) == 1, r)
for crooked in ("timeout - git commit -m x", "timeout", "nice -", "env - git commit -m x && git push", "git commit -m"):
    r = run(top, crooked)
    check("no crash: " + crooked, r["code"] == 0 and "Traceback" not in r["stderr"], r)

# -- the repository's own checks keep their part of the time ----------------------------------------------------------
top = repo()
write(top, {".ergana": "workspace = acme\ncheck.own = false {files}\ncheck.own.files = **/*.py\n"})
git(top, "commit", "-q", "-am", "own")
git(top, "push", "-q", "origin", "HEAD:main")
write(top, GOOD)
r = run(top, command)
check("the repository's own failing check still refuses the commit", (r["deny"] or "").startswith("Ergana › commit refused"), r)
write(top, BAD)
r = run(top, command)
check("the pack's refusal comes first, with no other check run", r["deny"] == REFUSED, r)

shutil.rmtree(TMP, ignore_errors=True)
if failed:
    print("FAILED: " + ", ".join(failed))
    sys.exit(1)
