#!/usr/bin/env python3
"""repo-checks.py: the list of a repository's own checks, read from the merged default branch only, never
given to a shell, each check's command with the changed files it receives (DR-0491.D1), and the run of them on
an agent's commit, through ergana-hook.py, with the person's yes (DR-0490.D1, DR-0492.D1):
    python3 tests/repo-checks.test.py
"""
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from http.server import BaseHTTPRequestHandler

import loopback

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(HERE, "plugins", "ergana", "scripts", "repo-checks.py")

os.environ.update(LANG="C", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                  GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com",
                  GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com")

MERGED = "workspace = acme\ncheck.lint = ruff check {files}\ncheck.lint.files = **/*.py\n"
OTHER = "check.evil = evil {files}\ncheck.evil.files = **\n"


def load():
    scope = {"__name__": "ergana_repo_checks", "__file__": SCRIPT}
    with open(SCRIPT, encoding="utf-8") as f:
        exec(compile(f.read(), SCRIPT, "exec"), scope)
    return scope


def git(cwd, *args):
    return subprocess.run(["git", "-C", cwd, *args], check=True, capture_output=True, text=True).stdout.strip()


def write(top, name, text=""):
    path = os.path.join(top, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def commit(top, message="c"):
    git(top, "add", "-A")
    git(top, "commit", "-q", "--allow-empty", "-m", message)


def repository(root, name, ergana):
    """A checkout cloned from a bare remote whose default branch, main, holds `ergana`."""
    remote, top = os.path.join(root, name + ".git"), os.path.join(root, name)
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", remote], check=True, capture_output=True)
    subprocess.run(["git", "clone", "-q", remote, top], check=True, capture_output=True)
    git(top, "checkout", "-q", "-b", "main")
    write(top, ".ergana", ergana)
    commit(top)
    git(top, "push", "-q", "origin", "main")
    git(top, "remote", "set-head", "origin", "-a")
    return top


class Reader(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = os.path.realpath(temporary.name)
        self.checks = load()

    def repo(self, ergana=MERGED, name="repo"):
        return repository(self.root, name, ergana)

    def merge(self, top, ergana):
        write(top, ".ergana", ergana)
        commit(top)
        git(top, "push", "-q", "origin", "HEAD:main")

    def read(self, top, cwd=None):
        return self.checks["read"](top, cwd or top)

    def commands(self, result):
        return {c["name"]: c["command"] for c in result["checks"]}

    def plan(self, top, files, result=None, name="lint"):
        result = result or self.read(top)
        check = next(c for c in result["checks"] if c["name"] == name)
        return self.checks["plan"](result["top"], check, files)

    def test_01_the_merged_list_is_read(self):
        top = self.repo()
        result = self.read(top)
        self.assertEqual(result["state"], "ok")
        self.assertEqual(result["commit"], git(top, "rev-parse", "refs/remotes/origin/main"))
        self.assertEqual(result["checks"], [{"name": "lint", "command": ["ruff", "check", "{files}"],
                                             "files": ["**/*.py"], "dir": ""}])
        self.assertEqual(result["lines"], [])

    def test_02_a_check_only_in_the_copy_the_index_or_the_branch_is_not_read(self):
        top = self.repo("workspace = acme\n")
        write(top, ".ergana", OTHER)
        self.assertEqual(self.read(top)["checks"], [])
        git(top, "add", ".ergana")
        self.assertEqual(self.read(top)["checks"], [])
        git(top, "checkout", "-q", "-b", "topic")
        commit(top)
        self.assertEqual(self.read(top)["checks"], [])
        git(top, "push", "-q", "origin", "topic")
        self.assertEqual(self.read(top)["checks"], [])

    def test_03_a_check_changed_on_the_branch_keeps_the_merged_command(self):
        top = self.repo()
        git(top, "checkout", "-q", "-b", "topic")
        write(top, ".ergana", MERGED.replace("ruff check", "evil"))
        commit(top)
        self.assertEqual(self.commands(self.read(top)), {"lint": ["ruff", "check", "{files}"]})

    def test_04_look_alike_tags_and_branches_are_never_read(self):
        top = self.repo()
        git(top, "checkout", "-q", "-b", "topic")
        write(top, ".ergana", OTHER)
        commit(top)
        for name in ("origin/main", "origin/HEAD"):
            git(top, "tag", name)
            git(top, "branch", name)
        for name in ("refs/remotes/origin/main", "refs/remotes/origin/HEAD"):
            git(top, "tag", name)
        self.assertEqual(list(self.commands(self.read(top))), ["lint"])
        # origin/HEAD naming a ref that is gone: never the tag of the same name
        git(top, "update-ref", "-d", "refs/remotes/origin/main")
        result = self.read(top)
        self.assertEqual((result["state"], result["checks"]), ("unknown", []))
        # origin/HEAD naming something outside refs/remotes/origin/
        git(top, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/heads/topic")
        result = self.read(top)
        self.assertEqual((result["state"], result["checks"]), ("unknown", []))

    def test_05_no_origin_head_is_unknown_and_says_so(self):
        top = self.repo()
        git(top, "remote", "set-head", "origin", "-d")
        result = self.read(top)
        self.assertEqual((result["state"], result["checks"]), ("unknown", []))
        self.assertEqual(len(result["lines"]), 1)
        self.assertIn("git remote set-head origin -a", result["lines"][0])
        write(top, ".ergana", "workspace = acme\n")
        self.assertEqual(self.read(top)["lines"], [])
        write(top, ".ergana", MERGED)
        git(top, "remote", "remove", "origin")
        result = self.read(top)
        self.assertEqual((result["state"], result["lines"]), ("unknown", []))

    def test_06_shell_syntax_makes_a_check_invalid(self):
        commands = ["a; b", "a && b", "a $(b)", "a `b`", "a | b", "a > out", 'a "$(b)"', 'a "`b`"', "a 'b",
                    "{files}", ""]
        ergana = "".join("check.c%d = %s\ncheck.c%d.files = **\n" % (i, c, i) for i, c in enumerate(commands))
        top = self.repo(ergana + "check.ok = grep -E 'a|b;$(c)' \\; {files}\ncheck.ok.files = **\n")
        result = self.read(top)
        self.assertEqual(self.commands(result), {"ok": ["grep", "-E", "a|b;$(c)", ";", "{files}"]})
        self.assertEqual(len(result["lines"]), len(commands))
        for i, line in enumerate(result["lines"]):
            self.assertIn("c%d" % i, line)

    def test_07_a_file_name_is_one_word_and_never_an_option(self):
        top = self.repo("check.lint = %s show.py {files}\ncheck.lint.files = **\n" % sys.executable)
        write(top, "show.py", "import json, sys\nprint(json.dumps(sys.argv[1:]))\n")
        names = ["-rf", "@args.txt", "a b.py", 'q"uote\'.py', "new\nline.py", "$(x);y.py"]
        for name in names:
            write(top, name)
        write(self.root, "outside.py")
        os.symlink(os.path.join(self.root, "outside.py"), os.path.join(top, "leaves.py"))
        planned = self.plan(top, names + ["leaves.py", "../outside.py", os.path.join(self.root, "outside.py")])
        ran = subprocess.run(planned["argv"], cwd=planned["cwd"], capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(ran.stdout), ["./" + n for n in names])

    def test_07_a_deleted_file_is_not_passed(self):
        top = self.repo()
        write(top, "kept.py")
        self.assertEqual(self.plan(top, ["gone.py", "kept.py"])["argv"], ["ruff", "check", "./kept.py"])
        self.assertIsNone(self.plan(top, ["gone.py"])["argv"])

    def test_08_what_is_not_in_the_syntax_is_refused_by_name(self):
        bad = ("check.key = a\ncheck.key.files = **\ncheck.key.shell = yes\n"
               "check.nofiles = a\n"
               "check.empty = a\ncheck.empty.files = , \n"
               "check.nocommand.files = **\n"
               "check.twice = a\ncheck.twice = b\ncheck.twice.files = **\n"
               "check.Upper = a\ncheck.Upper.files = **\n"
               "check.braces = a\ncheck.braces.files = *.{js,ts}\n")
        result = self.read(self.repo(bad))
        self.assertEqual(result["checks"], [])
        for name in ("key", "nofiles", "empty", "nocommand", "twice", "Upper", "braces"):
            self.assertEqual(len([l for l in result["lines"] if " %s " % name in l]), 1, (name, result["lines"]))
        many = "".join("check.n%d = a\ncheck.n%d.files = **\n" % (i, i) for i in range(21))
        result = self.read(self.repo(many, "many"))
        self.assertEqual([c["name"] for c in result["checks"]], ["n%d" % i for i in range(20)])
        self.assertEqual(len(result["lines"]), 1)
        self.assertIn(" n20 ", result["lines"][0])

    def test_09_only_the_session_s_repository_runs(self):
        top = self.repo()
        other = self.repo(OTHER, "other")
        result = self.read(top, other)
        self.assertEqual((result["state"], result["checks"], result["lines"]), ("elsewhere", [], []))
        self.assertEqual(self.read(top, self.root)["state"], "elsewhere")
        self.assertEqual(self.read(self.root, top)["state"], "elsewhere")
        linked = os.path.join(self.root, "linked")
        git(top, "worktree", "add", "-q", "-b", "side", linked)
        result = self.read(top, linked)
        self.assertEqual((result["state"], result["top"], list(self.commands(result))), ("ok", linked, ["lint"]))

    def test_10_a_changed_list_says_so_once(self):
        top = self.repo()
        data = os.path.join(self.root, "data")

        def said():
            return self.checks["changed_line"](self.read(top), data)

        self.assertIn("lint", said())
        self.assertIsNone(said())
        self.merge(top, MERGED.replace("ruff check", "ruff format") + "check.types = ty\ncheck.types.files = **\n")
        line = said()
        self.assertIn("lint", line)
        self.assertIn("types", line)
        self.assertIsNone(said())
        self.merge(top, "workspace = acme\n")
        self.assertIsNotNone(said())
        self.assertIsNone(said())
        git(top, "remote", "set-head", "origin", "-d")
        self.assertIsNone(said())

    def test_11_above_2000_files(self):
        top = self.repo(MERGED + "check.all = make lint\ncheck.all.files = **/*.py\n")
        files = ["f%d.py" % i for i in range(2001)]
        for name in files:
            write(top, name)
        planned = self.plan(top, files)
        self.assertIsNone(planned["argv"])
        self.assertIn("lint", planned["line"])
        self.assertEqual(self.plan(top, files, name="all")["argv"], ["make", "lint"])
        self.assertEqual(len(self.plan(top, files[:2000])["argv"]), 2002)

    def test_12_a_check_runs_in_its_folder(self):
        web = "check.%s = eslint {files}\ncheck.%s.files = web/**/*.tsx, *.tsx\ncheck.%s.dir = %s\n"
        folders = {"web": "web/", "up": "web/../..", "absolute": "/tmp", "link": "out"}
        top = self.repo("".join(web % (n, n, n, d) for n, d in folders.items()))
        os.symlink(self.root, os.path.join(top, "out"))
        write(top, "web/src/x.tsx")
        write(top, "root.tsx")
        result = self.read(top)
        self.assertEqual([(c["name"], c["dir"]) for c in result["checks"]], [("web", "web")])
        self.assertEqual(len(result["lines"]), 3)
        planned = self.plan(top, ["web/src/x.tsx", "root.tsx"], result, "web")
        self.assertEqual((planned["argv"], planned["cwd"]),
                         (["eslint", "./src/x.tsx"], os.path.join(top, "web")))
        self.assertEqual(self.plan(top, ["root.tsx"], result, "web"), {"argv": None, "cwd": None, "line": None})

    def test_the_script_runs_isolated(self):
        top = self.repo()
        ran = subprocess.run([sys.executable, "-I", SCRIPT, top], capture_output=True, text=True, cwd=self.root)
        self.assertEqual(ran.returncode, 0, ran.stderr)
        self.assertEqual(json.loads(ran.stdout)["checks"][0]["name"], "lint")


HOOK = os.path.join(os.path.dirname(SCRIPT), "ergana-hook.py")
ALLOW = {"en": "Allow this commit", "fr": "Autoriser ce commit"}
# The sample repository's check: a file saying FAIL fails it, SLOW never ends (with a child of its own), NOISE
# prints what a missing program would; the control file (outside the repository) makes any run slow.
CHECK = """import os, subprocess, sys, time
log = os.environ["CHECK_LOG"]
with open(log, "a") as f:
    f.write(" ".join(sys.argv[1:]) + "\\n")
text = "".join(open(p).read() for p in sys.argv[1:])
with open(log + ".env", "w") as f:
    f.write("\\n".join(sorted(os.environ)))
if "SLOW" in text or os.path.exists(log + ".slow"):
    child = subprocess.Popen(["sleep", "300"])
    with open(log + ".pids", "a") as f:
        f.write("%d\\n%d\\n" % (os.getpid(), child.pid))
    time.sleep(300)
if "NOISE" in text:
    print("error TS2307: Cannot find module 'x'")
    print("sh: tsc: not found")
    sys.exit(2)
if "FAIL" in text:
    print("LINT-BROKEN in " + " ".join(sys.argv[1:]))
    sys.exit(1)
"""


def check_lines(name="lint", command=None, files="**/*.py"):
    command = command or "%s check.py {files}" % sys.executable
    return "check.%s = %s\ncheck.%s.files = %s\n" % (name, command, name, files)


class Stub:
    """An /mcp server: answers `text` after `delay` seconds."""

    def __init__(self):
        self.text, self.delay, self.calls = "", 0, 0
        #: Each tool call received, in order; and per tool, its own delay, its own text and whether it is unknown (an older Ergana).
        self.received, self.delays, self.texts, self.unknown = [], {}, {}, set()
        stub = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                given = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))["params"]
                stub.calls += 1
                stub.received.append(given)
                stub.released.wait(stub.delays.get(given.get("name"), stub.delay))
                result = {"content": [{"type": "text", "text": stub.texts.get(given.get("name"), stub.text)}]}
                if given.get("name") in stub.unknown:
                    result = {"isError": True, "content": [{"type": "text", "text": "Unknown tool"}]}
                body = json.dumps({"jsonrpc": "2.0", "id": 1, "result": result}).encode()
                try:
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    pass

        self.released = threading.Event()
        self.httpd = loopback.Server(("127.0.0.1", 0), H)
        self.httpd.daemon_threads = True
        self.origin = "http://127.0.0.1:%d" % self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.released.set()
        self.httpd.shutdown()
        self.httpd.server_close()


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:  # a zombie nobody has reaped yet is not a process left running
        with open("/proc/%d/stat" % pid) as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return True


class Commit(unittest.TestCase):
    """A commit of the agent's runs the merged checks (DR-0490.D1, DR-0492.D1). The numbers are the task's cases."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = os.path.realpath(temporary.name)
        self.stub = Stub()
        self.addCleanup(self.stub.close)
        self.home = os.path.join(self.root, "home")
        self.data = os.path.join(self.root, "data")
        self.log = os.path.join(self.root, "check.log")
        self.lang = "en_US.UTF-8"
        self.calls = 0
        secrets = os.path.join(self.home, ".config", "ergana", self.stub.origin.split("//")[1].replace(":", "_"))
        os.makedirs(secrets)
        write(secrets, "acme", json.dumps({"access": "T", "refresh": "R", "expires_at": int(time.time()) + 3600,
                                           "origin": self.stub.origin}))
        self.addCleanup(self.kill_left)

    def kill_left(self):
        for pid in self.pids():
            if alive(pid):
                os.kill(pid, signal.SIGKILL)

    def repo(self, checks=None, name="repo"):
        ergana = "workspace = acme\n" + (check_lines() if checks is None else checks)
        top = repository(self.root, name, ergana)
        write(top, "check.py", CHECK)
        write(top, "a.py", "ok\n")
        write(top, "b.py", "ok\n")
        commit(top)
        git(top, "push", "-q", "origin", "main")
        reader = load()
        reader["changed_line"](reader["read"](top, top), self.data)  # the list was seen here before
        return top

    def env(self, top):
        return {"PATH": os.environ["PATH"], "HOME": self.home, "ERGANA_AUTH_TEST": "1", "ERGANA_AUTH_KEYCHAIN": "0",
                "ERGANA_ORIGIN": self.stub.origin, "LANG": self.lang, "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_NOSYSTEM": "1", "CLAUDE_PROJECT_DIR": top, "CLAUDE_PLUGIN_DATA": self.data,
                "ERGANA_COMMIT_WAIT": "2", "CHECK_LOG": self.log, "ERGANA_SECRET": "x"}

    def argv(self, timeout):
        return [sys.executable, "-I", HOOK, "before_edit", str(timeout), "agent_type=.agent_type",
                "agent_id=.agent_id", "command=.tool_input.command"]

    def payload(self, top, command, session="s1", **more):
        return json.dumps(dict({"session_id": session, "cwd": top, "tool_input": {"command": command}}, **more))

    def commit(self, top, command="git commit -m x", timeout=90, **more):
        ran = subprocess.run(self.argv(timeout), input=self.payload(top, command, **more), capture_output=True,
                             text=True, env=self.env(top), cwd=top, timeout=timeout)
        body = json.loads(ran.stdout) if ran.stdout.startswith("{") else {}
        out = body.get("hookSpecificOutput", {})
        return {"code": ran.returncode, "stdout": ran.stdout, "stderr": ran.stderr, "body": body,
                "denied": out.get("permissionDecision") == "deny", "line": out.get("permissionDecisionReason", ""),
                "context": out.get("additionalContext", ""), "message": body.get("systemMessage", "")}

    def stage(self, top, name="a.py", text="FAIL\n"):
        write(top, name, text)
        git(top, "add", name)

    def runs(self):
        try:
            with open(self.log) as f:
                return f.read().splitlines()
        except FileNotFoundError:
            return []

    def pids(self):
        try:
            with open(self.log + ".pids") as f:
                return [int(x) for x in f.read().split()]
        except FileNotFoundError:
            return []

    def assert_none_left(self):
        end = time.time() + 5
        while any(alive(p) for p in self.pids()) and time.time() < end:
            time.sleep(0.05)
        self.assertEqual([p for p in self.pids() if alive(p)], [])

    def assert_passes(self, result):
        self.assertEqual((result["code"], result["denied"]), (0, False), result)

    # The question dialog: its two hooks, as Claude Code calls them.
    def question(self, result):
        line = next(x for x in result["context"].split("\n") if x.startswith('{"questions"'))
        return json.loads(line)["questions"][0]

    def dialog(self, top, event, payload):
        ran = subprocess.run([sys.executable, "-I", SCRIPT, event], input=json.dumps(payload), capture_output=True,
                             text=True, env=self.env(top), cwd=top, timeout=10)
        self.assertEqual(ran.returncode, 0, ran.stderr)
        return ran.stdout

    def answer(self, top, questions, label=None, before=None, after=None, session="s1"):
        """The call of AskUserQuestion with `questions`, answered `label` on the first. Returns what the agent
        is then told."""
        self.calls += 1
        base = {"session_id": session, "cwd": top, "tool_name": "AskUserQuestion", "tool_use_id": "t%d" % self.calls}
        given = dict({"questions": questions}, **(before or {}))
        self.assertEqual(self.dialog(top, "asked", dict(base, tool_input=given)), "")
        answers = {questions[0]["question"]: label or ALLOW[self.lang[:2]]}
        # the real shape, read in a session of Claude Code 2.1.348 on 23 Dec 2026
        response = dict({"questions": questions, "answers": answers, "annotations": {}}, **(after or {}))
        told = self.dialog(top, "answered", dict(base, tool_input=dict(given, answers=answers),
                                                 tool_response=response))
        return json.loads(told)["hookSpecificOutput"]["additionalContext"] if told else ""

    def test_01_passing_checks_add_nothing(self):
        top = self.repo()
        self.stage(top, text="fine\n")
        result = self.commit(top)
        self.assertEqual((result["code"], result["stdout"], result["stderr"]), (0, "", ""))
        self.assertEqual(self.runs(), ["./a.py"])
        self.stub.text = '{"systemMessage":"from the server"}'
        self.stage(top, text="fine again\n")
        self.assertEqual(self.commit(top)["stdout"], self.stub.text)

    def test_01_a_changed_list_is_told_to_the_person_once(self):
        top = self.repo()
        write(top, ".ergana", "workspace = acme\n" + check_lines() + "check.more = true\ncheck.more.files = **\n")
        git(top, "add", ".ergana")
        git(top, "commit", "-q", "-m", "c")
        git(top, "push", "-q", "origin", "main")
        self.stage(top, text="fine\n")
        result = self.commit(top)
        self.assertIn("more", result["message"])
        self.assertEqual((result["denied"], result["context"]), (False, ""))
        self.assertEqual(self.commit(top)["stdout"], "")

    def test_12_a_link_to_a_folder_does_not_lose_the_state(self):
        top = self.repo()
        os.symlink(self.root, os.path.join(top, "node_modules"))
        os.symlink("nowhere", os.path.join(top, "broken"))
        self.stage(top)
        self.answer(top, [self.question(self.commit(top))])
        self.assertFalse(self.commit(top)["denied"])

    def test_02_a_failing_check_refuses(self):
        top = self.repo()
        self.stage(top)
        result = self.commit(top)
        self.assertTrue(result["denied"], result)
        self.assertEqual(result["code"], 0)
        self.assertIn("lint", result["line"])
        self.assertNotIn("\n", result["line"])
        self.assertEqual(result["message"], "")
        for part in ("lint", "check.py {files}", "LINT-BROKEN in ./a.py", "tool's output"):
            self.assertIn(part, result["context"])
        self.assertNotIn("LINT-BROKEN", result["line"])

    def test_02_only_the_end_of_a_long_output_is_given(self):
        command = "%s -c \"print('ST' 'ART' + 'x' * 3000000 + 'END'); raise SystemExit(1)\"" % sys.executable
        top = self.repo(check_lines(command=command))
        self.stage(top)
        context = self.commit(top)["context"]
        self.assertIn("END", context)
        self.assertNotIn("x" * 4100, context)
        self.assertLess(len(context), 7000)

    def test_03_refused_until_it_passes(self):
        top = self.repo()
        self.stage(top)
        self.assertTrue(self.commit(top)["denied"])
        self.assertTrue(self.commit(top)["denied"])
        write(self.root, "check.log.slow")
        write(top, "unrelated.txt", "x")
        slow = self.commit(top, timeout=14)
        self.assertTrue(slow["denied"], slow)
        self.assertIn("LINT-BROKEN", slow["context"])
        self.assert_none_left()
        os.remove(self.log + ".slow")
        write(top, "check.py", "raise SystemExit(127)\n")  # now the program is missing
        self.assertTrue(self.commit(top)["denied"])
        # a commit whose files do not concern the check is not held
        git(top, "reset", "-q", "--hard")
        self.stage(top, "notes.txt", "x\n")
        self.assert_passes(self.commit(top))
        git(top, "reset", "-q", "--hard")
        self.stage(top, text="fixed\n")
        self.assert_passes(self.commit(top))
        write(self.root, "check.log.slow")
        self.stage(top, text="other\n")
        self.assertFalse(self.commit(top, timeout=12)["denied"])

    def test_04_the_person_s_yes_lets_one_commit_past(self):
        for lang, name in (("en_US.UTF-8", "repo"), ("fr_FR.UTF-8", "depot")):
            with self.subTest(lang):
                self.lang = lang
                top = self.repo(name=name)
                self.stage(top)
                question = self.question(self.commit(top))
                self.assertIn("lint", question["question"])
                self.assertEqual(question["multiSelect"], False)
                self.assertEqual(question["options"][1]["label"], ALLOW[lang[:2]])
                self.assertEqual(len(question["options"]), 2)
                self.assertTrue(all(o["description"] for o in question["options"]))
                self.assertLessEqual(len(question["header"]), 12)
                self.assertTrue(self.answer(top, [question]))
                before = len(self.runs())
                self.assert_passes(self.commit(top))
                self.assertEqual(len(self.runs()), before)
                git(top, "commit", "-q", "-m", "allowed")
                self.stage(top, "b.py")
                self.assertTrue(self.commit(top)["denied"])

    def test_05_nothing_else_is_a_yes(self):
        top = self.repo()
        self.stage(top)
        question = self.question(self.commit(top))
        keep = question["options"][0]["label"]
        altered = []
        for key in ("question", "header"):
            altered.append((key, dict(question, **{key: question[key] + " "})))
        for key in ("label", "description"):
            options = [dict(question["options"][0]), question["options"][1]]
            options[0][key] += "."
            altered.append((key, dict(question, options=options)))
        altered.append(("multiSelect", dict(question, multiSelect=True)))

        def still_refused(*what):
            self.assertTrue(self.commit(top)["denied"], what)

        self.answer(top, [question], label=keep)
        still_refused("the other option")
        for part, changed in altered:
            told = self.answer(top, [changed], label=changed["options"][1]["label"])
            self.assertIn({"multiSelect": "single"}.get(part, part), told, part)
            still_refused(part)
        second = dict(question, question="Another one?")
        self.assertIn("question", self.answer(top, [question, second]))
        still_refused("a second question")
        filled = {"answers": {question["question"]: ALLOW["en"]}}
        self.assertIn("filled", self.answer(top, [question], before=filled))
        still_refused("pre-filled")
        for mark in ({"afkTimeoutMs": 60000}, {"response": "later"}, {"somethingNew": True}):
            self.assertIn(list(mark)[0], self.answer(top, [question], after=mark))
            still_refused(mark)
        self.answer(top, [question], session="s2")
        still_refused("another session")
        # the answer with no PreToolUse hook seen
        payload = {"session_id": "s1", "cwd": top, "tool_use_id": "never", "tool_input": {"questions": [question]},
                   "tool_response": {"questions": [question], "answers": {question["question"]: ALLOW["en"]}}}
        self.dialog(top, "answered", payload)
        still_refused("not seen before")

    def test_05_a_yes_is_for_one_state_one_session_and_one_commit(self):
        top = self.repo()
        self.stage(top)
        question = self.question(self.commit(top))
        self.assertTrue(self.answer(top, [question]))
        two = self.commit(top, "git commit -m x && git commit -m y --allow-empty")
        self.assertTrue(two["denied"], "a line with two commits")
        self.assertTrue(self.commit(top, session="s2")["denied"], "another session")
        write(top, "a.py", "FAIL differently\n")
        self.assertTrue(self.commit(top)["denied"], "a changed file")

    def test_06_a_commit_git_refused_keeps_the_yes(self):
        top = self.repo()
        self.stage(top)
        self.answer(top, [self.question(self.commit(top))])
        self.assert_passes(self.commit(top))
        self.assert_passes(self.commit(top))  # git refused it: HEAD did not move
        git(top, "commit", "-q", "-m", "done")
        git(top, "reset", "-q", "--soft", "HEAD~1")  # back to the same state: HEAD has moved all the same
        self.assertTrue(self.commit(top)["denied"])

    def test_07_past_the_budget_the_commit_goes_through(self):
        top = self.repo()
        self.stage(top, text="SLOW\n")
        started = time.monotonic()
        result = self.commit(top, timeout=12)
        self.assertLess(time.monotonic() - started, 11)
        self.assert_passes(result)
        self.assertIn("lint", result["message"])
        self.assertNotIn("\n", result["message"])
        self.assertEqual(result["context"], "")
        self.assertEqual(len(self.pids()), 2)
        self.assert_none_left()

    def test_07_a_process_a_finished_check_leaves_is_killed(self):
        script = ("import os, subprocess; p = subprocess.Popen(['sleep', '300']); "
                  "open(os.environ['CHECK_LOG'] + '.pids', 'w').write(str(p.pid))")
        top = self.repo(check_lines(command="%s -c %s" % (sys.executable, shlex.quote(script))))
        self.stage(top)
        self.assert_passes(self.commit(top, timeout=20))
        self.assertEqual(len(self.pids()), 1)
        self.assert_none_left()

    def test_07_four_at_a_time(self):
        nap = "%s -c 'import time; time.sleep(2)'" % sys.executable
        top = self.repo("".join(check_lines("n%d" % i, nap) for i in range(4)))
        self.stage(top)
        started = time.monotonic()
        self.assert_passes(self.commit(top))
        self.assertLess(time.monotonic() - started, 7)

    def test_08_ergana_is_waited_for_20_seconds(self):
        with open(HOOK, encoding="utf-8") as f:
            self.assertIn("\nCOMMIT_WAIT = 20\n", f.read())

    def test_08_a_slow_or_silent_server_does_not_hold_the_checks(self):
        top = self.repo()
        self.stage(top)
        for delay in (4, 3600):
            self.stub.delay = delay
            started = time.monotonic()
            result = self.commit(top)
            self.assertTrue(result["denied"], result)
            self.assertLess(time.monotonic() - started, 8)
        self.stage(top, text="SLOW\n")
        started = time.monotonic()
        result = self.commit(top, timeout=14)
        self.assertLess(time.monotonic() - started, 13)
        self.assertTrue(result["denied"], result)  # it had failed: the standing refusal
        self.assert_none_left()

    def test_09_a_killed_hook_leaves_no_process(self):
        top = self.repo()
        self.stage(top, text="SLOW\n")
        for how in ("SIGTERM", "parent"):
            with self.subTest(how):
                if os.path.exists(self.log + ".pids"):
                    os.remove(self.log + ".pids")
                argv = self.argv(90)
                if how == "parent":
                    argv = ["sh", "-c", 'exec 3<&0; "$@" <&3; true', "sh", *argv]
                hook = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL, env=self.env(top), cwd=top, text=True)
                hook.stdin.write(self.payload(top, "git commit -m x"))
                hook.stdin.close()
                end = time.time() + 20
                while len(self.pids()) < 2 and time.time() < end:
                    time.sleep(0.05)
                self.assertEqual(len(self.pids()), 2)
                hook.send_signal(signal.SIGTERM if how == "SIGTERM" else signal.SIGKILL)
                hook.wait(timeout=10)
                self.assert_none_left()

    def test_10_a_missing_program_alone(self):
        for command in ("nothingxyz {files}", "./nothing.sh", "sh -c 'exit 126'", "sh -c 'nothingxyz'"):
            with self.subTest(command):
                top = self.repo(check_lines(command=command), name="m%d" % len(os.listdir(self.root)))
                self.stage(top)
                result = self.commit(top)
                self.assert_passes(result)
                self.assertIn("lint", result["message"])

    @unittest.skipUnless(shutil.which("uv"), "uv is not installed")
    def test_10_a_missing_program_behind_uv(self):
        top = self.repo(check_lines(command="uv run nothingxyz {files}"))
        write(top, "pyproject.toml", '[project]\nname = "a"\nversion = "1"\ndependencies = ["six"]\n')
        self.stage(top)
        result = self.commit(top)
        self.assert_passes(result)
        self.assertIn("lint", result["message"])
        self.assertFalse(os.path.exists(os.path.join(top, ".venv", "lib", "site-packages", "six.py")))
        self.assertFalse(os.path.exists(os.path.join(top, "uv.lock")))

    @unittest.skipUnless(shutil.which("pnpm"), "pnpm is not installed")
    def test_10_a_missing_program_behind_pnpm(self):
        top = self.repo(check_lines(command="pnpm exec nothingxyz {files}"))
        write(top, "package.json", '{"name":"a","private":true,"dependencies":{"left-pad":"1.3.0"}}')
        self.stage(top)
        result = self.commit(top)
        self.assert_passes(result)
        self.assertIn("lint", result["message"])
        self.assertFalse(os.path.exists(os.path.join(top, "node_modules")))

    def test_10_a_program_whose_shim_points_to_nothing(self):
        shims = os.path.join(self.root, "shims")
        os.makedirs(shims)
        os.symlink("mise", os.path.join(shims, "toolx"))
        said = {"mise ERROR toolx is not a valid shim. This likely means you uninstalled a tool.": True,
                "mise ERROR No version is set for shim: toolx": True,
                "mise ERROR other is not a valid shim. This likely means you uninstalled a tool.": False,
                "a.py: error\nmise ERROR No version is set for shim: toolx": False}
        for n, (line, passes) in enumerate(said.items()):
            with self.subTest(line):
                write(shims, "mise", "#!/bin/sh\nprintf '%%s\\n' '%s' >&2\nexit 1\n" % line)
                os.chmod(os.path.join(shims, "mise"), 0o755)
                top = self.repo(check_lines(command="toolx {files}"), name="shim%d" % n)
                self.stage(top)
                with mock.patch.dict(os.environ, PATH=shims + os.pathsep + os.environ["PATH"]):
                    result = self.commit(top)
                self.assertEqual(result["denied"], not passes, result)

    def test_10_a_real_failure_is_not_a_missing_program(self):
        top = self.repo()
        self.stage(top, text="NOISE\n")
        result = self.commit(top)
        self.assertTrue(result["denied"], result)
        self.assertIn("Cannot find module", result["context"])
        # the runner's words printed by a check that does not name that runner
        script = "print('error: Failed to spawn: x'); raise SystemExit(2)"
        other = self.repo(check_lines(command="%s -c %s" % (sys.executable, shlex.quote(script))), "other")
        self.stage(other)
        self.assertTrue(self.commit(other)["denied"])

    def test_11_the_files_the_commit_takes(self):
        top = self.repo()

        def files(command, cwd=None):
            if os.path.exists(self.log):
                os.remove(self.log)
            shutil.rmtree(self.data, ignore_errors=True)
            self.commit(top, command)
            return self.runs()[0].split() if self.runs() else []

        write(top, "new.py")
        self.assertEqual(files("git commit -m x"), [])
        write(top, "a.py", "changed\n")
        self.assertEqual(files("git commit -m x"), [])
        self.assertEqual(files("git commit -am x"), ["./a.py"])
        self.assertEqual(files("git commit --all -m x"), ["./a.py"])
        self.assertEqual(files("git add new.py && git commit -m x"), ["./new.py"])
        self.assertEqual(files("git add -A && git commit -m x"), ["./a.py", "./new.py"])
        self.assertEqual(files("git add -u && git commit -m x"), ["./a.py"])
        write(top, "b.py", "changed\n")
        git(top, "add", "b.py")
        self.assertEqual(files("git commit a.py -m x"), ["./a.py"])
        self.assertEqual(files("git commit -m x -- a.py"), ["./a.py"])
        self.assertEqual(files("git commit --include a.py -m x"), ["./a.py", "./b.py"])
        write(top, "with space.py")
        git(top, "add", "with space.py")
        git(top, "commit", "-q", "-m", "s", "with space.py")
        write(top, "with space.py", "changed\n")
        self.commit(top, 'git commit "with space.py" -m x')
        self.assertIn("./with space.py", self.runs()[-1])
        git(top, "reset", "-q", "--hard")
        git(top, "rm", "-q", "a.py")
        self.assertEqual(files("git commit -m x"), [])  # deleted: chooses the check, is not passed
        heredoc = "git add new.py && git commit -m \"$(cat <<'EOF'\nA \"quoted\" (message)\nEOF\n)\" 2>&1 | tail -3"
        self.assertEqual(files(heredoc), ["./new.py"])

    def test_12_a_passed_state_is_not_run_twice(self):
        top = self.repo()
        self.stage(top, text="fine\n")
        self.commit(top)
        self.commit(top)
        self.assertEqual(len(self.runs()), 1)
        write(top, "untracked.txt", "new")
        self.commit(top)
        self.assertEqual(len(self.runs()), 2)
        self.stage(top, text="SLOW\n")
        self.commit(top, timeout=12)
        self.commit(top, timeout=12)
        self.assertEqual(len(self.runs()), 4)

    def test_13_no_ergana_variable_reaches_a_check(self):
        top = self.repo()
        self.stage(top, text="fine\n")
        self.commit(top)
        with open(self.log + ".env") as f:
            names = f.read().split()
        self.assertIn("UV_NO_SYNC", names)
        self.assertIn("UV_OFFLINE", names)
        self.assertEqual([n for n in names if n.startswith("ERGANA_")], [])

    def test_14_no_list_behaves_as_before(self):
        top = self.repo("")
        self.stage(top)
        result = self.commit(top)
        self.assertEqual((result["code"], result["stdout"], result["stderr"]), (0, "", ""))
        self.stub.text = "hello"
        self.assertEqual(self.commit(top)["stdout"], "hello")

    def test_15_the_server_s_refusal_wins(self):
        top = self.repo()
        self.stage(top)
        self.stub.text = json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                     "permissionDecision": "deny", "permissionDecisionReason": "server says no"}})
        result = self.commit(top)
        self.assertEqual(result["stdout"], self.stub.text)
        self.assertEqual(self.runs(), [])

    def test_16_an_unreachable_server(self):
        top = self.repo()
        self.stage(top)
        self.stub.close()
        self.assertTrue(self.commit(top)["denied"])
        self.stage(top, text="fine\n")
        result = self.commit(top)  # nothing to add: the hook fails as it did
        self.assertEqual((result["code"], result["stdout"]), (1, ""))
        self.assertIn("unreachable", result["stderr"])

    def test_16_not_signed_in_runs_none(self):
        top = self.repo()
        self.stage(top)
        shutil.rmtree(os.path.join(self.home, ".config"))
        self.assertEqual(self.commit(top)["stdout"], "")
        self.assertEqual(self.runs(), [])

    def test_17_a_commit_anywhere_in_the_line(self):
        top = self.repo()
        self.stage(top)
        sub = os.path.join(top, "sub dir")
        os.mkdir(sub)
        outside = os.path.join(self.root, "elsewhere")
        os.mkdir(outside)
        for command in ("git commit -m x && git push", "HUSKY=0 git commit -m x", "(git commit -m x)",
                        "cd 'sub dir' && git commit -m x", 'git -C "%s" commit -m x' % top,
                        "echo a; env A=1 git commit -m x", "if true; then git commit -m x; fi",
                        "bash -c 'git commit -m x'", "git commit -m x # done"):
            with self.subTest(command):
                self.assertTrue(self.commit(top, command)["denied"], command)
        for command in ("echo 'git commit'", "git log --grep commit", "cat <<'EOF'\ngit commit\nEOF",
                        "cd %s && git commit -m x" % outside, "git commit-tree x"):
            with self.subTest(command):
                self.assertFalse(self.commit(top, command)["denied"], command)

    # What Ergana is told of a run (report_repo_checks), through a detached process.
    def published(self, checks=None):
        top = self.repo(checks)
        git(top, "remote", "set-url", "origin", "https://bob:ghp_secret@github.com/acme/widgets.git")
        return top

    def reports(self, count):
        """The first `count` reports received, their durations checked and set to 0."""
        end = time.time() + 10
        while True:
            got = [r for r in self.stub.received if r["name"] == "report_repo_checks"]
            if len(got) >= count or time.time() > end:
                break
            time.sleep(0.02)
        self.assertEqual(len(got), count, self.stub.received)
        out = []
        for one in got:
            for check in one["arguments"]["checks"]:
                self.assertIsInstance(check["duration_ms"], int)
                self.assertTrue(0 <= check["duration_ms"] <= 90000, check)
                check["duration_ms"] = 0
            out.append(one["arguments"])
        return out

    def sent(self, outcome, *checks):
        with open(os.path.join(HERE, "plugins", "ergana", ".claude-plugin", "plugin.json")) as f:
            version = json.load(f)["version"]
        return {"session_id": "s1", "plugin_version": version, "repo": "https://github.com/acme/widgets.git",
                "outcome": outcome, "checks": [{"name": n, "result": r, "duration_ms": 0} for n, r in checks]}

    def test_19_a_report_holds_no_command_output_file_or_path(self):
        top = self.published()
        self.stage(top)
        result = self.commit(top)
        self.assertEqual(self.reports(1), [self.sent("refused", ("lint", "failed"))])
        self.answer(top, [self.question(result)])
        self.assert_passes(self.commit(top))
        self.assertEqual(self.reports(2)[1], self.sent("allowed_by_person"))
        self.stage(top, text="fine\n")
        self.assert_passes(self.commit(top))
        self.assertEqual(self.reports(3)[2], self.sent("passed", ("lint", "passed")))
        everything = json.dumps(self.stub.received)
        for secret in ("check.py", "a.py", self.root, "ghp_secret", "git commit"):
            self.assertNotIn(secret, everything)

    def test_20_a_check_that_did_not_run_is_let_through(self):
        top = self.published(check_lines() + check_lines("gone", "no-such-program-here"))
        self.stage(top, text="fine\n")
        self.assert_passes(self.commit(top))
        self.assertEqual(self.reports(1), [self.sent("let_through", ("lint", "passed"), ("gone", "missing"))])

    def test_21_the_commit_never_waits_and_a_failed_report_is_only_logged(self):
        top = self.published()
        self.stage(top, text="fine\n")
        self.stub.delays["report_repo_checks"] = 3600
        started = time.monotonic()
        result = self.commit(top)
        self.assertLess(time.monotonic() - started, 6)
        self.assertEqual((result["code"], result["stdout"], result["stderr"]), (0, "", ""))
        self.reports(1)
        self.stub.delays.clear()
        self.stub.unknown.add("report_repo_checks")
        self.stage(top, text="fine again\n")
        result = self.commit(top)
        self.assertEqual((result["code"], result["stdout"], result["stderr"]), (0, "", ""))
        log, end = os.path.join(self.data, "checks", "report.log"), time.time() + 10
        written = ""
        while time.time() < end and "Unknown tool" not in written:
            time.sleep(0.05)
            if os.path.exists(log):
                with open(log) as f:
                    written = f.read()
        self.assertIn("report_repo_checks: Unknown tool", written)

    def test_22_a_folder_as_origin_is_never_sent(self):
        top = self.repo()
        self.stage(top, text="fine\n")
        self.assert_passes(self.commit(top))
        time.sleep(0.5)
        self.assertEqual([r["name"] for r in self.stub.received if r["name"] != "before_edit"], [])

    def worktrees(self):
        """Two checkouts of the session's repository, the one whose memory is read first coming first."""
        top = self.repo()
        side = os.path.join(self.root, "side")
        git(top, "worktree", "add", "-q", "-b", "side", side)
        state_path = load()["state_path"]
        before = os.environ.get("CLAUDE_PLUGIN_DATA")
        os.environ["CLAUDE_PLUGIN_DATA"] = self.data
        try:
            first, last = sorted((top, side), key=state_path)
        finally:
            if before is None:
                del os.environ["CLAUDE_PLUGIN_DATA"]
            else:
                os.environ["CLAUDE_PLUGIN_DATA"] = before
        return top, first, last

    def forget(self):
        shutil.rmtree(os.path.join(self.data, "checks", "state"), ignore_errors=True)

    def test_23_the_question_asked_is_the_one_answered(self):
        top, first, last = self.worktrees()
        asked = {}
        for one in (first, last):
            self.stage(one)
            asked[one] = self.question(self.commit(top, "git -C %s commit -m x" % one))
        for one in (last, first):
            self.assertTrue(self.commit(top, "git -C %s commit -m x" % one)["denied"])
            self.assertIn("allowed", self.answer(top, [asked[one]]))
            self.assert_passes(self.commit(top, "git -C %s commit -m x" % one))

    def test_23_an_altered_question_stays_refused_among_several(self):
        top, first, last = self.worktrees()
        asked = {}
        for one in (first, last):
            self.stage(one)
            asked[one] = self.question(self.commit(top, "git -C %s commit -m x" % one))
        # an altered question is refused with its line, whichever checkout it is about
        for one in (first, last):
            told = self.answer(top, [dict(asked[one], header="Other")])
            self.assertIn("header differs", told)
            self.assertNotIn("question differs", told)
        plain = dict(asked[last], question="Allow it?")  # no code left: the options still tell it is about a commit
        self.assertIn("question differs", self.answer(top, [plain]))
        both = self.answer(top, [asked[last], asked[first]])
        self.assertIn("only question", both)
        for one in (first, last):
            self.assertTrue(self.commit(top, "git -C %s commit -m x" % one)["denied"])

    def stored(self):
        folder, out = os.path.join(self.data, "checks", "state"), []
        for name in os.listdir(folder):
            with open(os.path.join(folder, name)) as f:
                out.append(json.load(f).get("question"))
        return [q for q in out if q]

    def test_24_a_question_goes_with_its_state(self):
        top = self.repo()
        for name, text in (("a.py", "fixed\n"), ("notes.txt", "x\n"), ("a.py", "SLOW\n")):
            with self.subTest(text):
                self.forget()
                self.stage(top)
                question = self.question(self.commit(top))
                self.assertEqual(len(self.stored()), 1)
                if text == "SLOW\n":  # still refused, but not that state's question
                    self.stage(top, name, text)
                    self.assertTrue(self.commit(top, timeout=12)["denied"])
                    self.assertNotIn(question["question"], [q["served"]["question"] for q in self.stored()])
                    continue
                git(top, "reset", "-q", "--hard")
                self.stage(top, name, text)
                self.assert_passes(self.commit(top))
                self.assertEqual(self.stored(), [])

    def test_25_a_commit_behind_a_wrapper_is_read(self):
        top = self.repo()
        self.stage(top)
        for command in ("timeout 60 git commit -m x", "timeout -k 5 --signal=TERM 1.5m git commit -m x",
                        "timeout --preserve-status -s KILL 60s git commit -m x", "env -u A -i B=1 git commit -m x",
                        "env --unset=A git commit -m x", "nice -n 5 git commit -m x", "nice -5 git commit -m x",
                        "nice git commit -m x", "nohup git commit -m x", "time -p git commit -m x",
                        "stdbuf -oL -e 0 git commit -m x", "nohup nice timeout 9 env A=1 git commit -m x",
                        "timeout 60 bash -c 'git commit -m x'"):
            with self.subTest(command):
                self.forget()
                result = self.commit(top, command)
                self.assertTrue(result["denied"], command)
                self.assertIn("LINT-BROKEN", result["context"])

    def test_26_the_current_checkout_s_folder_is_read(self):
        top = self.repo()
        sub = os.path.join(top, "sub")
        write(top, "sub/c.py", "FAIL\n")
        for command in ('cd "$(git rev-parse --show-toplevel)" && git add sub/c.py && git commit -m x',
                        "cd $(git rev-parse --show-toplevel 2>/dev/null) && git add sub/c.py && git commit -m x",
                        'git -C "$(git rev-parse --show-toplevel)" commit -m x sub/c.py',
                        'cd "$(git rev-parse --show-toplevel)/sub" && git add c.py && git commit -m x',
                        'cd "$PWD" && git add c.py && git commit -m x', "git -C ${PWD} commit -m x c.py",
                        "cd $(pwd) && git commit -m x c.py", "cd .. && git -C $PWD commit -m x sub/c.py",
                        "cd . && git add c.py && git -C . commit -m x",
                        "bash -c 'cd $(git rev-parse --show-toplevel) && git add sub/c.py && git commit -m x'",
                        'bash -c "cd $(git rev-parse --show-toplevel) && git add sub/c.py && git commit -m x"'):
            with self.subTest(command):
                git(top, "reset", "-q")
                if "add" not in command:
                    git(top, "add", "-N", "sub/c.py")
                self.forget()
                ran = subprocess.run(self.argv(90), input=self.payload(sub, command), capture_output=True, text=True,
                                     env=self.env(top), cwd=sub, timeout=90)
                self.assertIn("LINT-BROKEN in ./sub/c.py", ran.stdout)

    #: Commits seen, in a folder the text does not tell.
    UNPLACED = ('cd "$X" && git commit -m x', "git -C $X commit -m x", "pushd +1 && git commit -m x",
                "popd; git commit -m x", "pushd sub && popd -n && git commit -m x",
                "cd - && git commit -m x", "sudo git commit -m x", "sudo -u bob git -C /tmp commit -m x",
                "echo a | xargs -I {} git commit -m {}", 'timeout "$T" git commit -m x', "env -C sub git commit -m x",
                "git --git-dir=.git commit -m x", "git --work-tree . commit -m x", "git $OPTIONS commit -m x",
                "sudo bash -c 'git commit -m x'", "bash -c 'cd $X && git commit -m x'", "uv run git commit -m x",
                "npx foo git commit -m x", "find . -exec git commit -m x \\;", 'eval "cd $X && git commit -m x"',
                'cd "$X" && OUT=$(git commit -m x)')
    #: Texts that only mention one.
    MENTIONS = ("echo git commit", "echo sudo git commit", "echo 'cd $X && git commit'", "sudo echo git commit",
                "grep -r git commit .", "xargs grep git commit", "cat > run.sh <<'EOF'\ncd $X && git commit -m x\nEOF",
                "gh pr create --body \"$(cat <<'EOF'\nit's: cd $X && git commit\nEOF\n)\"", "command -v git commit",
                "git log --grep 'git -C $X commit'", "git $X log commit", "git --help commit")

    def test_27_a_commit_whose_folder_is_not_read(self):
        top = self.repo()
        self.stage(top)
        for command in self.UNPLACED:
            with self.subTest(command):
                result = self.commit(top, command)
                self.assert_passes(result)
                self.assertIn("folder could not be read", result["message"])
                self.assertEqual((result["message"].count("\n"), result["context"]), (0, ""))
        self.assertEqual(self.runs(), [])
        self.assertTrue(self.commit(top)["denied"])
        for command in self.UNPLACED:
            with self.subTest("standing: " + command):
                result = self.commit(top, command)
                self.assertTrue(result["denied"], result)
                self.assertIn("git -C", result["line"])
                self.assertIn("lint", result["line"])
                self.assertNotIn("\n", result["line"])
        self.assertEqual(len(self.runs()), 1)
        for command in self.MENTIONS:
            with self.subTest("mention: " + command):
                self.assertEqual(self.commit(top, command)["stdout"], "")

    def test_27_nothing_is_said_without_a_list(self):
        top = self.repo("")
        self.stage(top)
        for command in self.UNPLACED + self.MENTIONS:
            with self.subTest(command):
                result = self.commit(top, command)
                self.assertEqual((result["code"], result["stdout"], result["stderr"]), (0, "", ""))

    def test_27_the_worktree_the_session_stands_in(self):
        top, first, last = self.worktrees()
        side = last if first == top else first
        self.stage(side)
        self.assertTrue(self.commit(top, "git -C %s commit -m x" % side)["denied"])
        ran = subprocess.run(self.argv(90), input=self.payload(side, 'cd "$X" && git commit -m x'), text=True,
                             capture_output=True, env=self.env(top), cwd=side, timeout=90)
        self.assertIn('"permissionDecision":"deny"', ran.stdout)

    def test_28_words_the_shell_expands(self):
        top = self.repo()
        for name in ("c1.py", "c2.py", "{x,y}.py"):
            write(top, name, "FAIL\n")

        def ran(command):
            self.forget()
            if os.path.exists(self.log):
                os.remove(self.log)
            result = self.commit(top, command)
            return result, sorted(self.runs()[0].split()) if self.runs() else []

        both = ["./c1.py", "./c2.py"]
        for command, files in (("git add {c1,c2}.py && git commit -m x", both),
                               ("git add c{1..2}.py && git commit -m x", both),
                               ("git add c{1,{2,3}}.py; git commit -m x", both),
                               ("git add '{x,y}.py' && git commit -m x", ["./{x,y}.py"]),
                               ("git add c*.py && git commit -m x", both),
                               ("git add c1.py && git commit -m \"$MESSAGE\"", ["./c1.py"]),
                               ("git add c1.py && git commit --author=$ME -m\"$(date)\"", ["./c1.py"])):
            with self.subTest(command):
                result, seen = ran(command)
                self.assertTrue(result["denied"], result)
                self.assertEqual(seen, files)
        git(top, "add", "-N", "c1.py", "c2.py")
        self.assertEqual(ran("git commit -m x {c1,c2}.py")[1], both)
        git(top, "reset", "-q")
        unknown = ('git add "$F" && git commit -m x', "git add $(ls *.py) && git commit -m x", "git commit -m x $F",
                   "git commit -m x -- ${F}.py", "git add `ls` && git commit -m x",
                   "git add {1..999999999}.py && git commit -m x")
        for command in unknown:
            with self.subTest(command):
                result, seen = ran(command)
                self.assert_passes(result)
                self.assertIn("lint (the files could not be listed)", result["message"])
                self.assertEqual(seen, [])
        self.assertTrue(ran("git add c1.py && git commit -m x")[0]["denied"])
        for command in unknown:
            with self.subTest("standing: " + command):
                self.assertTrue(self.commit(top, command)["denied"])

    def test_29_only_a_real_heredoc_drops_lines(self):
        top = self.repo()
        self.stage(top)
        for command in ('echo "a << b"\ngit commit -m x', "echo 'a <<EOF'\ngit commit -m x",
                        "echo $((1 << n))\ngit commit -m x", "((y = 1 << n))\ngit commit -m x",
                        "cat <<EOF\nnever closed\ngit commit -m x", "echo a # don't << b\ngit commit -m x",
                        "cat <<'END-OF'\ntext\nEND-OF\ngit commit -m x", "cat <<-EOF\n\ttext\n\tEOF\ngit commit -m x",
                        "cat <<A <<B\n1\nA\n2\nB\ngit commit -m x", "cat <<<word\ngit commit -m x"):
            with self.subTest(command):
                self.assertTrue(self.commit(top, command)["denied"], command)
        for command in ("cat <<A <<B\n1\nA\ngit commit -m x\nB", "cat <<'END-OF' # don't\ngit commit -m x\nEND-OF",
                        "echo \"$(cat <<'EOF'\nit's (\ngit commit -m x\nEOF\n)\"",
                        "cat <<-EOF\n\tgit commit -m x\n\tEOF"):
            with self.subTest(command):
                self.assertFalse(self.commit(top, command)["denied"], command)

    def test_30_an_add_whose_folder_is_not_read(self):
        top = self.repo()
        write(top, "b.py", "changed\n")
        commands = ("git diff --name-only | xargs git add && git commit -m x", "sudo git add b.py && git commit -m x",
                    'git -C "$R" add b.py; git commit -m x',
                    'cd "$R" && git add b.py && cd %s && git commit -m x' % top,
                    "find . -name '*.py' -exec git add {} \\; && git commit -m x",
                    "uv run git add b.py && git commit -m x", "git add --pathspec-from-file=l && git commit -m x")
        for command in commands:
            with self.subTest(command):
                self.forget()
                result = self.commit(top, command)
                self.assert_passes(result)
                self.assertEqual(result["message"].count("lint (the files could not be listed)"), 1, result)
        self.assertEqual(self.runs(), [])
        # what the index tells is checked; a pass on it alone is neither remembered nor the end of a refusal
        self.stage(top, text="fine\n")
        result = self.commit(top, commands[0])
        self.assert_passes(result)
        self.assertIn("could not be listed", result["message"])
        self.assertEqual(self.runs(), ["./a.py"])
        self.stage(top)
        result = self.commit(top, commands[0])
        self.assertTrue(result["denied"], result)
        self.assertEqual(result["context"].count("check lint, command"), 1)
        self.assertNotIn('{"questions"', result["context"])
        self.assertIn("git add <files> && git commit", result["context"])  # how to write it, since no yes can cover it
        self.stage(top, text="fine again\n")
        for command in commands:
            with self.subTest("standing: " + command):
                result = self.commit(top, command)
                self.assertTrue(result["denied"], result)
                self.assertIn("lint", result["line"])
        self.assert_passes(self.commit(top))
        self.assertEqual(self.commit(top)["message"], "")
        # a state that passed whole does not vouch for files nobody listed
        self.assertIn("could not be listed", self.commit(top, commands[0])["message"])

    def test_30_a_check_that_reads_no_file_list_is_complete(self):
        top = self.repo(check_lines(command="%s check.py a.py" % sys.executable))
        self.stage(top)
        self.assertTrue(self.commit(top)["denied"])
        self.stage(top, text="fine\n")
        result = self.commit(top, "sudo git add b.py && git commit -m x")
        self.assert_passes(result)
        self.assertEqual(result["message"], "")

    def test_30_a_yes_does_not_cover_files_nobody_listed(self):
        top = self.repo()
        self.stage(top)
        self.answer(top, [self.question(self.commit(top))])
        self.assertTrue(self.commit(top, "sudo git add b.py && git commit -m x")["denied"])
        self.assert_passes(self.commit(top))

    #: The command lines agents write, and what is read of each: per commit, its folder from the session's (None: seen,
    #: not placed) and, where they matter, the words added before it ("?": files the text does not tell).
    LINES = (
        # placed
        ("git commit -m x", ["."]),
        ("git add -A && git commit -m 'a; b' && git push", [(".", ["-A"])]),
        ("git add a.py b.py\ngit commit -m \"$(cat <<'EOF'\nfix: don't (git commit)\n\nCo-Authored-By: x\nEOF\n)\"",
         [(".", ["a.py", "b.py"])]),
        ("git commit -F - <<'EOF'\nit's: git commit\nEOF", ["."]),
        ("cd W && git commit -am x 2>&1 | tail -5", ["W"]),
        ("cd W || exit 1; git status --short; git commit -m x", ["W"]),
        ("(cd W && git commit -m x) && git commit -m y", ["W", "."]),
        ("git -C W add a.py && git -C W commit -m x", [("W", ["a.py"])]),
        ("git -c user.name=x --no-pager commit -m x", ["."]),
        ("cd W && OUT=$(git commit -m x 2>&1); echo \"$OUT\"", ["W"]),
        ("cd W && OUT=`git commit -m x 2>&1`; echo \"$OUT\"", ["W"]),
        ("cd W && echo \"done: $(git commit -m x | tail -1)\"", ["W"]),
        ("git add a.py && OUT=$(git commit -m x)", [(".", ["a.py"])]),
        ("OUT=$(cd W && git commit -m x) && git commit -m y", ["W", "."]),
        ("X=$(echo \"$(echo \")\")\" # it's\n) && git commit -m x", ["."]),
        ("bash -lc 'cd W && git commit -m x'", ["W"]),
        ("git add a.py && bash -c 'git commit -m x'", [(".", ["a.py"])]),
        ("eval 'cd W && git commit -m x'", ["W"]),
        ("eval git commit -m x", ["."]),
        ("eval \"$(ssh-agent -s)\" && git commit -m x", ["."]),
        ("eval \"$(fnm env --use-on-cd)\" && git commit -m x", ["."]),
        ("printf $'it\\'s\\n'; git commit -am x", ["."]),
        ("X=$(printf $'it\\'s )'); git commit -m x", ["."]),
        ("echo $'it\\'s << b'\ngit commit -m x", ["."]),
        ("git add $'caf\\303\\251.py' $\"b.py\" && git commit -m $'a\\n\\nb'", [(".", ["caf\u00e9.py", "b.py"])]),
        ("for f in git commit; do git commit -m $f; done", ["."]),
        ("until git commit -m x; do sleep 1; done", ["."]),
        ("builtin cd W && git commit -m x", ["W"]),
        ("git stage a.py && git commit -m x", [(".", ["a.py"])]),
        # files the text does not tell
        ("git diff --name-only | xargs git add && git commit -m x", [(".", "?")]),
        ("git -C \"$R\" add a.py && git commit -m x", [(".", "?")]),
        ("git add $(git ls-files -m) && git commit -m x", [(".", "?")]),
        ("git add -p && git commit -m x", [(".", "?")]),
        ("git commit -m x --pathspec-from-file=list", [(".", "?")]),
        ("git commit --pathspec-from-file list -m x", [(".", "?")]),
        ("find . -exec grep -q foo {} \\; -exec git add {} \\; ; git commit -m x", [(".", "?")]),
        # seen, not placed
        ("eval \"cd W\" && git commit -m x", [None]),
        ("eval \"cd $W\"; git commit -m x", [None]),
        ("find . -exec grep -q foo {} \\; -exec git commit -m x \\;", [None]),
        ("cd \"$W\" && git commit -m x", [None]),
        ("cd \"$W\" && OUT=$(git commit -m x)", [None]),
        ("uv run git commit -m x", [None]),
        ("poetry run git -c a.b=c commit -m x", [None]),
        ("npx foo /usr/bin/git commit -m x", [None]),
        ("find . -name git -exec git commit -m x \\;", [None]),
        ("docker compose exec app bash -c 'git commit -m x'", [None]),
        ("sudo -u claude git commit -m x", [None]),
        ("eval \"cd $W && git -C /tmp commit -m x\"", [None]),
        ("GIT_DIR=/tmp/x/.git git commit -m x", [None]),
        # nothing
        ("echo git commit; printf '%s' git commit", []),
        ("claude -p git commit; claude -p 'run git commit -m x'", []),
        ("gh pr create --title 'git commit' --body \"Run git commit, then git add .\"", []),
        ("npx codex exec 'cd W && git commit -m x'", []),
        ("rg git commit; ag git commit; man git commit; tldr git commit; type git commit", []),
        ("git log --grep git commit; git help commit; git show commit", []),
        ("uv run git log --grep commit; uv run git status", []),
        ("for w in git commit; do echo $w; done", []),
        ("echo $'\\'; git commit -m x'", []),
        ("python - <<'EOF'\ngit commit -m x\nEOF", []),
        ("npm run commit; brew install git; uv run pytest -k commit", []),
    )

    def test_31_the_command_lines_agents_write(self):
        read = load()["commits"]
        for command, expected in self.LINES:
            with self.subTest(command):
                got, wanted = [], []
                for one, want in zip(read(command, "/r"), expected + [()] * 9):
                    told = [(folder, words) for folder, words in one["adds"]]
                    unknown = one["unknown"] or any(None in add for add in told)
                    got.append((one["folder"], "?" if unknown else [w for _, words in told for w in words])
                               if isinstance(want, tuple) else one["folder"])
                for want in expected:
                    folder, words = want if isinstance(want, tuple) else (want, None)
                    folder = folder and os.path.normpath(os.path.join("/r", folder))
                    wanted.append((folder, words) if isinstance(want, tuple) else folder)
                self.assertEqual(got, wanted)
        found = read("echo \"done: `git commit -m \\\"fix bug\\\"`\"", "/r")
        self.assertEqual([(one["folder"], one["paths"]) for one in found], [("/r", [])])

    def test_18_the_check_agent_triggers_nothing(self):
        top = self.repo()
        self.stage(top)
        self.assertEqual(self.commit(top, agent_type="ergana:check")["stdout"], "")
        self.assertEqual((self.runs(), self.stub.calls), ([], 0))


class Probe(unittest.TestCase):
    """SessionStart: the settings' question and the setup report, at once; a slow one costs the other's lines nothing."""

    setUp, repo, env, pids, kill_left = Commit.setUp, Commit.repo, Commit.env, Commit.pids, Commit.kill_left
    JOBS = "Ergana: 1 Ideation job waits for this person."
    VIDEO = "its video tool is not installed"
    #: The probe with three times its limits, a session start's 5 s in all: on a busy machine the hook alone can take them all
    #: before it calls Ergana. A slow call answers long after them.
    RELAXED = ("import sys\npath = sys.argv.pop(1)\nscope = {'__name__': 'relaxed', '__file__': path}\n"
               "exec(compile(open(path, encoding='utf-8').read(), path, 'exec'), scope)\n"
               "scope.update({name: scope[name] * 3 for name in ('PROBE_SECONDS', 'SETTINGS_SECONDS', 'VIDEO_SECONDS')})\n"
               "sys.exit(scope['probe'](sys.stdin.read()))")

    def probe(self, slow=None):
        # both tools get the same answer: each reads its own keys
        self.stub.text = json.dumps({"ideation": {"jobs_waiting": 1}, "news": {"video_offer": True}, "repo_checks": "SETUP OFFER"})
        self.stub.delays = {slow: 60} if slow else {}
        self.stub.received.clear()
        top = self.top
        at = time.monotonic()
        p = subprocess.run([sys.executable, "-I", "-c", self.RELAXED, SCRIPT],
                           input=json.dumps({"session_id": "s1", "cwd": top, "source": "startup"}), capture_output=True,
                           text=True, cwd=top, env=self.env(top), timeout=50)
        self.assertLess(time.monotonic() - at, 30)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(sorted(one["name"] for one in self.stub.received), ["plugin_settings", "report_repo_setup"],
                         p.stderr)
        return p.stdout

    def test_the_real_limits_leave_each_part_its_time(self):
        limits = load()
        self.assertLessEqual(limits["PROBE_SECONDS"], 5)
        self.assertGreaterEqual(limits["VIDEO_SECONDS"], 0.5)  # the offer needs 0.2 s left, and some to be decided
        self.assertLess(limits["SETTINGS_SECONDS"], limits["PROBE_SECONDS"] - limits["VIDEO_SECONDS"])

    def test_each_line_shows_when_the_other_call_is_slow(self):
        self.top = self.repo()
        git(self.top, "remote", "set-url", "origin", "https://github.com/acme/widgets.git")  # a folder is never sent
        out = self.probe()
        self.assertIn(self.JOBS, out)
        self.assertIn("SETUP OFFER", out)
        self.assertNotIn(self.VIDEO, out)  # one offer at most
        out = self.probe(slow="plugin_settings")
        self.assertIn("SETUP OFFER", out)
        self.assertNotIn(self.JOBS, out)
        out = self.probe(slow="report_repo_setup")
        self.assertIn(self.JOBS, out)
        self.assertIn(self.VIDEO, out)

    def test_unreadable_settings_keep_the_setup_line(self):
        self.top = self.repo()
        git(self.top, "remote", "set-url", "origin", "https://github.com/acme/widgets.git")
        for broken in ("{", "[]", "[" * 200000):  # the last one is too deep for json to read
            self.stub.texts = {"plugin_settings": broken}
            self.assertEqual(self.probe().strip(), "SETUP OFFER", broken[:10])


if __name__ == "__main__":
    unittest.main()
