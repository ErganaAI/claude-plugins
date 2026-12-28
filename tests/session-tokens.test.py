#!/usr/bin/env python3
"""plugins/ergana/scripts/session-tokens.py: the tokens of a session by agent and minute, on generated transcripts only,
sent to a loopback fake server only:

    python3 tests/session-tokens.test.py

A line's text is always SECRET, so that any of it in the store is seen.
"""
import atexit
import json
import os
import shutil
import signal
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler

sys.dont_write_bytecode = True
import loopback  # noqa: E402
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "plugins", "ergana", "scripts", "session-tokens.py")
TMP = os.path.realpath(tempfile.mkdtemp())
atexit.register(shutil.rmtree, TMP, ignore_errors=True)
SECRET = "the-persons-words"
failed = []


def check(name, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else ": %s" % (str(detail)[:600],)))
    if not cond:
        failed.append(name)


YESTERDAY = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 86400))


def at(minute, second=0):
    return "%sT10:%02d:%02d.000Z" % (YESTERDAY, minute, second)


def ago(days, minute=0):
    return time.strftime("%Y-%m-%d", time.gmtime(time.time() - days * 86400)) + "T10:%02d:00.000Z" % minute


def said(msg, when, numbers=(1, 10, 100, 5), session="s1", **more):
    usage = dict(zip(("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens"), numbers))
    message = {"id": msg, "usage": usage, "content": [{"type": "text", "text": SECRET}]}
    return json.dumps({"type": "assistant", "timestamp": when, "sessionId": session, "message": message, **more})


def other(when=None, kind="user", session="s1"):
    line = {"type": kind, "sessionId": session, "message": {"content": SECRET}}
    return json.dumps({**line, "timestamp": when} if when else line)


class Machine:
    """A home folder with its Claude Code projects, a repository linked to a workspace, and the plugin's data."""

    def __init__(self, workspace="acme"):
        self.top = tempfile.mkdtemp(dir=TMP)
        self.projects = os.path.join(self.top, "claude", "projects")
        self.data = os.path.join(self.top, "data")
        self.home = os.path.join(self.top, "home")
        self.repo = os.path.join(self.top, "repo")
        for folder in (self.projects, self.data, self.home, self.repo):
            os.makedirs(folder)
        subprocess.run(["git", "init", "-q", self.repo], check=True)
        self.link(workspace)
        self.env = {"PATH": os.environ["PATH"], "HOME": self.home, "ERGANA_AUTH_TEST": "1", "ERGANA_AUTH_KEYCHAIN": "0",
                    "ERGANA_ORIGIN": "http://127.0.0.1:9", "CLAUDE_PLUGIN_DATA": self.data, "CLAUDE_PROJECT_DIR": self.repo}

    def link(self, workspace):
        path = os.path.join(self.repo, ".ergana")
        if workspace:
            with open(path, "w") as f:
                f.write("workspace = %s\n" % workspace)
        elif os.path.exists(path):
            os.remove(path)

    def path(self, session="s1", agent=None, folder="-a"):
        base = os.path.join(self.projects, folder, session)
        return os.path.join(base, "subagents", "agent-%s.jsonl" % agent) if agent else base + ".jsonl"

    def write(self, lines, session="s1", agent=None, folder="-a", mode="w", end="\n"):
        path = self.path(session, agent, folder)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, mode) as f:
            f.write("\n".join(lines) + end)
        return path

    def start(self, session="s1", folder="-a", mode="count", **hook):
        given = {"session_id": session, "transcript_path": self.path(session, folder=folder), "cwd": self.repo, **hook}
        p = subprocess.Popen([sys.executable, "-I", SCRIPT, mode], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True, env=self.env)
        p.stdin.write(json.dumps(given))
        p.stdin.close()
        p.stdin = None
        return p

    def count(self, session="s1", folder="-a", **hook):
        p = self.start(session, folder, **hook)
        out, err = p.communicate(timeout=60)
        if p.returncode or out or err:
            raise AssertionError("count: exit %s, %s %s" % (p.returncode, out, err))

    def sign_in(self, srv, *workspaces):
        self.env["ERGANA_ORIGIN"] = srv.origin
        folder = os.path.join(self.home, ".config", "ergana", srv.origin.split("//")[1].replace(":", "_"))
        os.makedirs(folder, mode=0o700)
        for slug in workspaces:
            with open(os.path.join(folder, slug), "w") as f:
                json.dump({"access": "TOKEN-" + slug, "refresh": "R", "expires_at": int(time.time()) + 3600,
                           "origin": srv.origin}, f)
        return self

    def log(self):
        try:
            with open(os.path.join(self.home, ".local", "state", "ergana", "session-proof.log")) as f:
                return f.read()
        except OSError:
            return ""

    def store(self, call):
        """`call(names of the script, its open store)`."""
        names = load()
        db = names["open_store"](self.data)
        try:
            return call(names, db)
        finally:
            db.close()

    def minutes(self, session="s1", workspace="acme"):
        """{(agent, minute of the hour): the four numbers} still to send."""
        rows = self.store(lambda t, db: t["pending"](db, session, workspace))
        return {(row[0], int(row[1][14:16])): tuple(row[2:]) for row in rows}

    def period(self, session="s1", workspace="acme"):
        return self.store(lambda t, db: t["period"](db, session, workspace))


def load():
    scope = {"__name__": "session_tokens", "__file__": SCRIPT}
    with open(SCRIPT, encoding="utf-8") as f:
        exec(compile(f.read(), SCRIPT, "exec"), scope)
    return scope


def one_message_three_lines():
    m = Machine()
    m.write([other(at(0)), said("m1", at(1)), said("m1", at(1, 1)), said("m1", at(2)), said("m2", at(2))])
    m.count()
    got = m.minutes()
    check("1-one-message-on-three-lines-counts-once", got == {("", 1): (1, 10, 100, 5), ("", 2): (1, 10, 100, 5)}, got)


def two_folders_and_a_fork():
    m = Machine()
    lines = [other(at(0)), said("m1", at(1)), said("m2", at(3))]
    m.write(lines)
    m.count()
    m.write(lines + [said("m3", at(4))], folder="-b")
    m.count(folder="-b")
    want = {("", 1): (1, 10, 100, 5), ("", 3): (1, 10, 100, 5), ("", 4): (1, 10, 100, 5)}
    got = m.minutes()
    check("2-the-same-session-in-two-folders-counts-once", got == want, got)
    m.write([said("m4", at(5))], mode="a")
    m.count(folder="-b")
    check("2-what-the-first-folder-still-gets-is-read", ("", 5) in m.minutes(), m.minutes())
    # A fork (Claude Code 2.1.358): the history copied with its message ids and times, under the new session's id.
    m.write([other(at(6), session="s2"), other(at(0), session="s2"), said("m1", at(1), session="s2"),
             said("m2", at(3), session="s2"), said("f1", at(7), session="s2"), other(at(8), session="s2")], session="s2")
    m.count(session="s2")
    got = m.minutes("s2")
    check("2-a-forks-copied-history-counts-once", got == {("", 7): (1, 10, 100, 5)}, got)
    check("2-a-forks-own-period", m.period("s2") == (at(6), at(8)), m.period("s2"))
    # The fork read first holds the copied messages: the first session is short of them, and its period says so.
    m = Machine()
    m.write([said("m1", at(1), session="s2"), said("f1", at(7), session="s2")], session="s2")
    m.count(session="s2")
    m.write([other(at(0)), said("m1", at(1)), said("m2", at(3)), other(at(4))])
    m.count()
    check("2-counted-by-another-session-is-not-in-the-period", m.period() == (at(2), at(4)), m.period())


def cut_between_two_reads():
    m = Machine()
    line = said("m2", at(2))
    m.write([other(at(0)), said("m1", at(1)), line[:90]], end="")
    m.count()
    check("3-a-cut-line-waits", m.minutes() == {("", 1): (1, 10, 100, 5)}, m.minutes())
    check("3-the-period-ends-before-it", m.period() == (at(0), at(1)), m.period())
    m.write([line[90:]], mode="a")
    m.count()
    m.count()
    check("3-then-counts-once", m.minutes() == {("", 1): (1, 10, 100, 5), ("", 2): (1, 10, 100, 5)}, m.minutes())
    m.write([said("a1", at(1))[:90]], agent="A", end="")
    m.write([other(at(3))], mode="a")
    m.count()
    check("3-an-agents-line-being-written-holds-the-period", m.period() is None, m.period())


KILLED = """
import os, signal, sys
scope = {"__name__": "session_tokens", "__file__": sys.argv[1]}
exec(compile(open(sys.argv[1], encoding="utf-8").read(), sys.argv[1], "exec"), scope)
add = scope["add_minutes"]
def killed(*args):
    add(*args)
    os.kill(os.getpid(), signal.SIGKILL)
scope["add_minutes"] = killed
sys.exit(scope["main"](["count"]))
"""


def killed_before_its_commit():
    m = Machine()
    path = m.write([other(at(0)), said("m1", at(1)), said("m2", at(1)), said("m3", at(4))])
    given = json.dumps({"session_id": "s1", "transcript_path": path, "cwd": m.repo})
    p = subprocess.run([sys.executable, "-I", "-c", KILLED, SCRIPT], input=given, capture_output=True, text=True, env=m.env)
    check("4-the-run-was-killed", p.returncode == -signal.SIGKILL, (p.returncode, p.stderr))
    check("4-nothing-half-written", m.minutes() == {} and m.period() is None, (m.minutes(), m.period()))
    m.count()
    got = m.minutes()
    check("4-the-next-gives-the-totals", got == {("", 1): (2, 20, 200, 10), ("", 4): (1, 10, 100, 5)}, got)


def deleted_store():
    m = Machine()
    m.write([other(at(0)), said("m1", at(1)), said("m2", at(2))])
    m.write([said("a1", at(1))], agent="A")
    m.count()
    before = m.minutes(), m.period()
    for name in os.listdir(m.data):
        os.remove(os.path.join(m.data, name))
    m.count()
    check("5-a-deleted-store-gives-the-same", len(before[0]) == 3 and (m.minutes(), m.period()) == before, before)


def replaced_file():
    m = Machine()
    m.write([other(at(0)), said("m1", at(1)), said("m2", at(2)), said("m3", at(3))])
    m.count()
    os.remove(m.path())
    m.write([said("n1", at(5))])
    m.count()
    check("6-a-shorter-file-is-read-from-its-start", m.minutes().get(("", 5)) == (1, 10, 100, 5) and len(m.minutes()) == 4,
          m.minutes())


def agents():
    m = Machine()
    m.write([other(at(0)), said("m1", at(1)), other(at(3))])
    m.write([said("a1", at(1)), said("a2", at(2), (2, 0, 0, 2))], agent="A")
    m.write([said("b1", at(1))], agent="deep/b")  # subagents/agent-deep/b.jsonl: not a transcript's name
    nested = os.path.join(os.path.dirname(m.path(agent="A")), "workflows", "w1")
    os.makedirs(nested)
    with open(os.path.join(nested, "agent-C.jsonl"), "w") as f:
        f.write(said("c1", at(2)) + "\n")
    m.count()
    one = (1, 10, 100, 5)
    check("7-messages-go-to-their-agent", m.minutes() == {("", 1): one, ("A", 1): one, ("A", 2): (2, 0, 0, 2),
                                                          ("C", 2): one}, m.minutes())


def skipped_lines_and_unreadable_files():
    m = Machine()
    m.write([other(at(0)), '{"usage" not json', "[" * 100000 + '"usage"', '["usage"]', other(at(1), kind="assistant"),
             said("u1", at(1), type="user"), said("x1", at(1), session="s9"), said("m1", at(2)), other(at(3))])
    m.count()
    check("8-only-messages-with-usage-count", m.minutes() == {("", 2): (1, 10, 100, 5)}, m.minutes())
    check("8-they-hold-no-period", m.period() == (at(0), at(3)), m.period())
    m.write([said("m2", at(4), (-1, 0, 0, 0)), said("m3", at(5), (True, 0, 0, 0)), other(at(9))], mode="a")
    m.count()
    check("8-numbers-that-cannot-be-true-are-left-out", len(m.minutes()) == 1, m.minutes())
    check("8-and-the-period-starts-after-them", m.period() == (at(6), at(9)), m.period())
    path = m.write([said("a1", at(1))], agent="A")
    os.chmod(path, 0)
    m.count()
    check("8-an-unreadable-file-gives-no-period", m.period() is None and len(m.minutes()) == 1, m.period())
    os.chmod(path, 0o600)
    m.count()
    check("8-read-again-it-gives-one", m.period() == (at(6), at(9)) and ("A", 1) in m.minutes(), m.period())


def private_store():
    m = Machine()
    shutil.rmtree(m.data)
    m.write([other(at(0)), said("m1", at(1))])
    m.write([said("a1", at(1))], agent="A")
    old = os.umask(0)
    try:
        m.count()

        def writing(t, db):
            with t["writing"](db):
                db.execute("DELETE FROM minutes")
                return {n: stat.S_IMODE(os.stat(os.path.join(m.data, n)).st_mode) for n in os.listdir(m.data)}
        modes = m.store(writing)
    finally:
        os.umask(old)
    check("9-every-file-of-the-store-is-its-owners", "tokens.db" in modes and len(modes) > 1
          and set(modes.values()) == {0o600}, modes)
    check("9-its-folder-too", stat.S_IMODE(os.stat(m.data).st_mode) == 0o700, "")
    with open(os.path.join(m.data, "tokens.db"), "rb") as f:
        held = f.read()
    check("9-no-text-and-no-full-path", b"-a/s1.jsonl" in held and SECRET.encode() not in held
          and m.top.encode() not in held, "")
    os.chmod(os.path.join(m.data, "tokens.db"), 0o644)
    m.count()
    check("9-made-private-again", stat.S_IMODE(os.stat(os.path.join(m.data, "tokens.db")).st_mode) == 0o600, "")


def links_and_pipes():
    outside = tempfile.mkdtemp(dir=TMP)
    with open(os.path.join(outside, "agent-A.jsonl"), "w") as f:
        f.write(said("out", at(1)) + "\n")
    with open(os.path.join(outside, "s1.jsonl"), "w") as f:
        f.write(said("out", at(1)) + "\n")

    def linked_file(m):
        os.makedirs(os.path.dirname(m.path(agent="A")))
        os.symlink(os.path.join(outside, "agent-A.jsonl"), m.path(agent="A"))

    def linked_folder(m):
        os.makedirs(m.path()[:-6])
        os.symlink(outside, os.path.dirname(m.path(agent="A")))

    def linked_session(m):
        os.makedirs(os.path.join(outside, "session", "subagents"), exist_ok=True)
        shutil.copy(os.path.join(outside, "agent-A.jsonl"), os.path.join(outside, "session", "subagents"))
        os.symlink(os.path.join(outside, "session"), m.path()[:-6])

    def pipe(m):
        os.makedirs(os.path.dirname(m.path(agent="A")))
        os.mkfifo(m.path(agent="A"))

    for put in (linked_file, linked_folder, linked_session, pipe):
        m = Machine()
        m.write([other(at(0)), said("m1", at(1)), other(at(2))])
        put(m)
        start = time.monotonic()
        m.count()
        check("10-%s-refused" % put.__name__, list(m.minutes()) == [("", 1)] and m.period() is None
              and time.monotonic() - start < 20, (m.minutes(), m.period()))
    for name, put in (("link", lambda p: os.symlink(os.path.join(outside, "s1.jsonl"), p)), ("pipe", os.mkfifo)):
        m = Machine()
        os.makedirs(os.path.dirname(m.path()))
        put(m.path())
        m.count()
        check("10-a-%s-as-the-sessions-own-refused" % name, m.minutes() == {} and m.period() is None, m.minutes())
        m = Machine()
        m.write([said("m1", at(1))])
        m.count()
        os.remove(m.path())
        put(m.path())
        m.count()
        check("10-a-%s-put-at-a-stored-path-refused" % name, len(m.minutes()) == 1 and m.period() is None, m.minutes())
    m = Machine()
    m.write([said("m1", at(1))])
    m.count()

    def bent(t, db):
        with t["writing"](db):
            db.execute("INSERT INTO files VALUES ('s1', '-a/../../secret.jsonl', 0, 0, NULL)")
    m.store(bent)
    m.write([said("m2", at(2))], mode="a")
    m.count()
    check("10-a-stored-path-outside-the-names-refused", len(m.minutes()) == 2 and m.period() is None, m.period())


def two_at_once():
    m = Machine()
    lines = [said("m%d" % (n // 2), at(n // 400)) for n in range(20000)]
    m.write([other(at(0))] + lines)
    for agent in range(6):
        m.write([said("a%d-%d" % (agent, n), at(n // 100)) for n in range(2000)], agent="A%d" % agent)
    running = [m.start() for _ in range(3)]
    ended = [p.communicate(timeout=60) + (p.returncode,) for p in running]
    got = m.minutes()
    total = sum(v[0] for k, v in got.items() if not k[0]), sum(v[0] for k, v in got.items() if k[0])
    check("11-several-at-once-give-the-right-totals", total == (10000, 12000), (total, ended))
    check("11-and-the-period", m.period() == (at(0), at(49)), m.period())


def no_workspace():
    m = Machine(workspace=None)
    m.write([other(at(0)), said("m1", at(1))])
    m.count()
    m.link("acme")
    m.write([said("m2", at(2)), other(at(3))], mode="a")
    m.count()
    check("12-linked-later-is-never-sent", m.minutes() == {} and m.minutes(workspace="") == {} and m.period() is None
          and m.period(workspace="") is None, (m.minutes(), m.period()))
    m.write([said("m1", at(1), session="s2"), said("f1", at(4), session="s2")], session="s2")
    m.count(session="s2")
    check("12-nor-by-its-fork", list(m.minutes("s2")) == [("", 4)], m.minutes("s2"))
    # Another workspace: what was counted stays the first one's, and what follows is the second's, whose period starts there.
    m = Machine()
    m.write([other(at(0)), said("m1", at(1))])
    m.count()
    m.link("other")
    m.write([other(at(2)), said("m2", at(3))], mode="a")
    m.count()
    check("12-a-new-workspace-gets-what-follows", (list(m.minutes()), list(m.minutes(workspace="other")))
          == ([("", 1)], [("", 3)]), (m.minutes(), m.minutes(workspace="other")))
    check("12-from-there-on", m.period(workspace="other") == (at(2), at(3)), m.period(workspace="other"))
    m.link("acme")
    m.write([other(at(4)), said("m3", at(5))], mode="a")
    m.count()
    check("12-back-in-the-first-the-hole-is-not-in-its-period", m.period() == (at(4), at(5)), m.period())
    # git cannot say: nothing is decided, and the next read takes it all.
    m = Machine()
    m.write([other(at(0)), said("m1", at(1))])
    path = m.env["PATH"]
    slow = tempfile.mkdtemp(dir=TMP)
    with open(os.path.join(slow, "git"), "w") as f:
        f.write("#!/bin/sh\necho 'fatal: broken' >&2\nexit 1\n")
    os.chmod(os.path.join(slow, "git"), 0o755)
    m.env["PATH"] = slow + ":" + path
    m.count()
    check("12-no-answer-from-git-counts-nothing", m.minutes() == {}, m.minutes())
    m.env["PATH"] = path
    m.count()
    check("12-and-is-not-no-workspace", list(m.minutes()) == [("", 1)], m.minutes())


def the_period():
    m = Machine()
    m.write([other(kind="mode"), other(at(0, 7), kind="queue-operation"), other(at(0)), said("m1", at(4)),
             other(at(6, 30), kind="system"), other(kind="last-prompt")])
    m.count()
    check("13-from-the-first-lines-time-to-the-lasts", m.period() == (at(0, 7), at(6, 30)), m.period())
    m.write([other(at(8))], mode="a")
    m.count()
    check("13-it-grows-from-the-same-start", m.period() == (at(0, 7), at(8)), m.period())
    m.count()
    check("13-and-stays-when-nothing-is-new", m.period() == (at(0, 7), at(8)), m.period())
    os.remove(m.path())
    m.count()
    check("13-and-once-the-transcript-is-deleted", m.period() == (at(0, 7), at(8)), m.period())
    m = Machine()
    m.write([other(at(1)), other(at(2))])
    m.count()
    check("13-before-the-first-message", m.period() == (at(1), at(2)) and m.minutes() == {}, m.period())
    # The last reply reaches the transcript a little after the stop.
    m = Machine()
    m.write([other(at(1))])
    p = m.start(last_assistant_message="Done: " + SECRET)
    time.sleep(0.5)
    m.write([said("m1", at(3))], mode="a")
    p.communicate(timeout=60)
    check("13-the-last-reply-is-waited-for", m.period() == (at(1), at(3)), m.period())


def refused_minutes():
    m = Machine()
    m.write([other(at(0)), said("m1", at(1)), said("m2", at(3)), other(at(6))])
    m.count()

    def refuse(t, db):
        rows = t["pending"](db, "s1", "acme")
        with t["writing"](db):
            t["leave_out"](db, "s1", "acme", rows[1:])
    m.store(refuse)
    check("14-left-out-is-no-longer-to-send", list(m.minutes()) == [("", 1)], m.minutes())
    check("14-the-period-starts-after", m.period() == (at(4), at(6)), m.period())
    m.write([said("m3", at(8))], mode="a")
    m.count()
    check("14-and-stays-there", m.period() == (at(4), at(8)), m.period())

    # What Ergana confirmed is what was sent, not what came since; and it cannot join a later start to that period.
    def sent(t, db):
        rows, period = t["pending"](db, "s1", "acme"), t["period"](db, "s1", "acme")
        with t["writing"](db):
            t["confirm"](db, "s1", "acme", rows, period)
    rows = m.store(lambda t, db: t["pending"](db, "s1", "acme"))
    m.write([said("m4", at(8, 30)), other(at(8, 50))], mode="a")
    m.count()

    def late(t, db):
        with t["writing"](db):
            t["confirm"](db, "s1", "acme", rows, None)
    m.store(late)
    check("14-a-minute-that-grew-is-sent-again", m.minutes() == {("", 8): (2, 20, 200, 10)}, m.minutes())
    m.store(sent)
    check("14-all-confirmed", m.minutes() == {}, m.minutes())
    m.write([said("m5", at(8, 55)), other(at(12))], mode="a")
    m.count()
    m.store(lambda t, db: refuse_all(t, db))
    check("14-a-later-start-never-touches-what-was-confirmed", m.period() == (at(9, 50), at(12)), m.period())


def refuse_all(t, db):
    with t["writing"](db):
        t["leave_out"](db, "s1", "acme", t["pending"](db, "s1", "acme"))


def forgotten():
    m = Machine()
    m.write([other(at(0)), said("m1", at(1))])
    m.count()
    day = 86400

    def tidy(after):
        def call(t, db):
            t["forget"](db, m.projects, time.time() + after)
            return [db.execute("SELECT count(*) FROM " + n).fetchone()[0] for n in ("sessions", "files", "seen", "minutes")]
        return m.store(call)
    check("15-kept-while-its-transcript-is-there", tidy(90 * day) == [1, 1, 1, 1], "")
    os.remove(m.path())
    check("15-kept-89-days-after", tidy(0) == [1, 1, 1, 1] and tidy(88 * day) == [1, 1, 1, 1], "")
    check("15-gone-after-them", tidy(90 * day) == [0, 0, 0, 0], "")
    # A fork of a fork, once the first session's transcript is gone and all of it was taken.
    m.write([other(at(0)), said("m1", at(1))])
    m.count()

    def sent(t, db):
        with t["writing"](db):
            t["confirm"](db, "s1", "acme", t["pending"](db, "s1", "acme"), t["period"](db, "s1", "acme"))
    m.store(sent)
    os.remove(m.path())
    tidy(0)
    m.write([said("m1", at(1), session="s3"), said("m2", at(5), session="s3")], session="s3")
    m.count("s3")
    check("15-a-later-fork-does-not-count-it-again", list(m.minutes("s3")) == [("", 5)], m.minutes("s3"))


def damaged_and_locked_store():
    m = Machine()
    m.write([other(at(0)), said("m1", at(1))])
    m.count()
    with open(os.path.join(m.data, "tokens.db"), "wb") as f:
        f.write(b"not a store" * 100)
    m.link("other")
    m.count()  # exit 0, nothing printed
    check("16-a-corrupt-store-gives-no-old-count-to-the-workspace-of-now", (m.minutes(), m.minutes(workspace="other"),
          m.period(workspace="other")) == ({}, {}, None), (m.minutes(workspace="other"), m.period(workspace="other")))
    soon = time.time() + 120
    m.write([said("m9%d" % i, time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(soon + i * 60))) for i in (0, 1)], mode="a")
    m.count()
    check("16-what-is-used-after-it-counts", (sorted(m.minutes(workspace="other").values()), bool(m.period(workspace="other")))
          == ([(1, 10, 100, 5)] * 2, True), (m.minutes(workspace="other"), m.period(workspace="other")))
    lines = [line for line in m.log().split("\n") if "corrupt" in line]
    check("16-one-line-is-logged-without-a-path", len(lines) == 1 and "session-tokens" in lines[0] and m.top not in lines[0], m.log())
    # Damaged inside, with a journal left beside it: the header is right, a page is not.
    path = os.path.join(m.data, "tokens.db")
    with open(path, "r+b") as f:
        f.seek(100)
        f.write(b"\xff" * (os.path.getsize(path) - 100))
    with open(path + "-journal", "wb") as f:
        f.write(b"left")
    m.count()
    check("16-nor-does-a-damaged-page-stop-it", len(m.minutes(workspace="other")) == 2 and m.log().count("corrupt") == 2,
          (m.minutes(workspace="other"), m.log()))
    corrupt = load()["corrupt"]
    check("16-a-lock-or-a-full-disk-is-not-corruption", not any(corrupt(sqlite3.OperationalError(text)) for text in (
        "database is locked", "database or disk is full", "disk I/O error", "unable to open database file")), "")
    # Really locked: the store stays, and the next read takes all.
    m = Machine()
    path = os.path.join(m.data, "tokens.db")
    m.write([other(at(0)), said("m1", at(1)), said("m2", at(2))])
    m.count()
    m.write([said("m3", at(3))], mode="a")
    was = os.stat(path).st_ino
    db = sqlite3.connect(path, isolation_level=None)
    db.execute("BEGIN EXCLUSIVE")
    m.count()
    db.execute("ROLLBACK")
    db.close()
    check("16-a-locked-store-stays", os.stat(path).st_ino == was and "locked" in m.log() and len(m.minutes()) == 2, m.log())
    m.count()
    check("16-and-is-read-the-next-time", len(m.minutes()) == 3, m.minutes())


# ---- what is sent

class Fake:
    """Ergana, with the server's own limits (server app/work/tokens.py). `calls`: each report's (workspace, body, its text)."""

    def __init__(self):
        self.calls, self.listed, self.status = [], 0, 200
        self.fields = ["session_id", "total", "ergana", "minutes", "sent_at", "read_from", "read_to"]
        self.answer = lambda body: {"ok": True, "stored": True}
        outer = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
                body = json.loads(raw)
                if body["method"] == "tools/list":
                    outer.listed += 1
                    result = {"tools": [{"name": "report_session_tokens", "inputSchema": {"properties": {f: {} for f in outer.fields}}}]}
                else:
                    body = body["params"]
                    outer.calls.append((self.headers.get("X-Ergana-Workspace"), body, raw))
                    said = outer.problem(body["arguments"]) or outer.answer(body["arguments"])
                    result = {"content": [{"type": "text", "text": "words"}], "structuredContent": said, "isError": "error" in said}
                data = json.dumps({"jsonrpc": "2.0", "id": 1, "result": result}).encode()
                self.send_response(outer.status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.httpd = loopback.Server(("127.0.0.1", 0), H)
        self.httpd.daemon_threads = True
        self.origin = "http://127.0.0.1:%d" % self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    @staticmethod
    def problem(body):
        ms, now = load()["millis"], time.time() * 1000
        rows, start, end = body["minutes"], body.get("read_from"), body.get("read_to")
        true = abs(now - ms(body["sent_at"])) < 60_000 and len(rows) <= 500 and (start is None) == (end is None) \
            and all(now - 90 * 86_400_000 < ms(r[1]) < now + 300_000 and max(r[2:]) <= 10**9 for r in rows) \
            and len({(r[0], r[1]) for r in rows}) == len(rows) and (not start or ms(start) < ms(end) < now + 60_000)
        return None if true else refusal("invalid_arguments", "It cannot be true.")

    def take(self):
        """The bodies of the calls since the last take(), without their session and time."""
        calls, self.calls = self.calls, []
        return [{k: v for k, v in body["arguments"].items() if k not in ("session_id", "sent_at")} for _, body, _ in calls]


def refusal(code, message):
    return {"error": {"code": code, "message": message}}


EMPTY = {"minutes": []}


def row(agent, minute, numbers=(1, 10, 100, 5)):
    return [agent, minute, *numbers]


def signed_in(lines=None):
    srv = Fake()
    m = Machine().sign_in(srv, "acme", "other")
    m.write(lines or [other(at(0)), said("m1", at(1, 20)), other(at(3))])
    return srv, m


def the_exact_body():
    srv, m = signed_in()
    m.write([said("a1", at(1, 40), (7, 0, 0, 9), model="a-model")], agent="A1")
    m.count()
    times = [body["arguments"].pop("sent_at", "") for _, body, _ in srv.calls]
    want = [{"session_id": "s1", "minutes": []},
            {"session_id": "s1", "minutes": [row("", at(1)), row("A1", at(1), (7, 0, 0, 9))],
             "read_from": at(0), "read_to": at(3)}]
    check("17-the-exact-body", [body for _, body, _ in srv.calls] == [{"name": "report_session_tokens", "arguments": a} for a in want],
          srv.calls)
    check("17-with-the-time", all(abs(load()["millis"](t) / 1000 - time.time()) < 60 for t in times) and len(times) == 2, times)
    raw = "".join(raw for _, _, raw in srv.calls)
    check("17-no-text-path-model-or-message", not any(word in raw for word in (SECRET, m.top, "-a/", ".jsonl", "a-model", '"m1"', "a1\"")), raw)
    srv.take()
    m.count()
    check("17-nothing-new-nothing-sent", srv.calls == [], srv.calls)
    m.write([other(at(4))], mode="a")
    m.count()
    check("17-time-without-tokens-moves-the-period", srv.take() == [{"minutes": [], "read_from": at(0), "read_to": at(4)}], "")
    os.chmod(m.path(agent="A1"), 0)
    m.write([said("m2", at(5))], mode="a")
    m.count()
    os.chmod(m.path(agent="A1"), 0o600)
    check("17-an-unreadable-file-no-period", srv.take() == [{"minutes": [row("", at(5))]}], "")


def batches():
    srv, m = signed_in()
    for agent in range(24):
        m.write([said("a%d-%d" % (agent, n), at(n)) for n in range(50)], agent="A%02d" % agent)
    m.write([other(at(55))], mode="a")
    m.count()
    got = srv.take()
    sizes = [len(b["minutes"]) for b in got]
    rows = [r for b in got for r in b["minutes"]]
    check("18-five-hundred-a-call-oldest-first", sizes == [0, 500, 500, 201] and rows == sorted(rows, key=lambda r: (r[1], r[0])), sizes)
    check("18-the-period-with-the-last-only", ["read_from" in b for b in got] == [False, False, False, True], "")
    # The second batch is not answered: no period is said, and the next run sends what is left.
    srv, m = signed_in()
    for agent in range(24):
        m.write([said("a%d-%d" % (agent, n), at(n)) for n in range(50)], agent="A%02d" % agent)

    def half(body):
        srv.status = 503 if len(srv.calls) == 3 else 200
        return {"ok": True, "stored": True}
    srv.answer = half
    m.count()
    sizes = [len(b["minutes"]) for b in srv.take()]
    srv.status, srv.answer = 200, lambda body: {"ok": True, "stored": True}
    m.count()
    got = srv.take()
    check("18-a-failed-call-is-sent-again", (sizes, [len(b["minutes"]) for b in got]) == ([0, 500, 500], [500, 201])
          and "read_from" in got[1], (sizes, got[-1].keys() if got else ""))


def refused_batches():
    srv, m = signed_in()
    m.count()
    srv.take()
    for agent in range(30):
        m.write([said("a%d-%d" % (agent, n), at(n)) for n in range(4, 34)], agent="A%02d" % agent)
    m.write([said("m2", at(40)), other(at(41))], mode="a")
    srv.answer = lambda body: refusal("invalid_arguments", "No.") if ["A00", at(4), 1, 10, 100, 5] in body["minutes"] else {"stored": True}
    m.count()
    got = srv.take()
    last = got[0]["minutes"][-1][1]
    check("19-a-refused-batch-does-not-block-the-later", [len(b["minutes"]) for b in got] == [500, 401], [len(b["minutes"]) for b in got])
    check("19-the-period-starts-after-it", last < got[1]["read_from"] < got[1]["read_to"] == at(41), got[1].get("read_from"))
    check("19-one-line-is-logged", m.log().count("session-tokens: refused, 500 minutes: invalid_arguments: No.") == 1, m.log())
    m.write([said("m3", at(45))], mode="a")
    m.count()
    check("19-and-is-never-sent-again", [b["minutes"] for b in srv.take()] == [[row("", at(45))]], "")
    # A session Ergana does not know: refused too, and it ends.
    srv.answer = lambda body: refusal("not_found", "No such session.")
    m.write([said("m4", at(50)), other(at(52))], mode="a")
    m.count()
    check("19-an-unknown-session-ends", [len(b["minutes"]) for b in srv.take()] == [1, 0], "")
    m.count()
    check("19-and-is-left", srv.take() == [], "")
    srv.answer = lambda body: {"stored": True}
    m.write([said("m5", at(54)), other(at(56))], mode="a")
    m.count()
    got = srv.take()
    check("19-its-later-work-is-sent", [b["minutes"] for b in got] == [[row("", at(54))]] and got[0]["read_from"] > at(52), got)


def old_and_untrue_minutes():
    srv, m = signed_in([other(ago(95)), said("o1", ago(95, 1)), said("o2", ago(90, 1)), said("k1", ago(80, 5)), other(at(3))])
    m.count()
    got = srv.take()
    check("20-over-89-days-is-left-out", got == [EMPTY, {"minutes": [row("", ago(80, 5))], "read_from": ago(90, 2), "read_to": at(3)}], got)
    m.write([said("h%d" % n, at(5), (10**9, 0, 0, 0)) for n in range(2)] + [said("m2", at(8)), other(at(9))], mode="a")
    m.count()
    got = srv.take()
    check("20-a-number-ergana-refuses-too", got == [{"minutes": [row("", at(8))], "read_from": at(6), "read_to": at(9)}], got)
    ahead = time.strftime("%Y-%m-%dT%H:%M:00.000Z", time.gmtime(time.time() + 3 * 3600))
    m.write([said("m3", at(10)), said("f1", ahead)], mode="a")
    m.count()
    got = srv.take()
    check("20-a-clock-set-back-refuses-nothing", got == [{"minutes": [row("", at(10))]}], got)


def grown_during_the_call():
    srv, m = signed_in()
    m.count()
    srv.take()

    def grow(body):
        srv.answer = lambda body: {"stored": True}
        m.write([said("m3", at(5, 30)), other(at(6))], mode="a")
        m.env["ERGANA_ORIGIN"] = "http://127.0.0.1:9"  # another run reads it, and reaches nobody
        m.count()
        m.env["ERGANA_ORIGIN"] = srv.origin
        return {"stored": True}
    srv.answer = grow
    m.write([said("m2", at(5))], mode="a")
    m.count()
    got = srv.take()
    check("21-what-was-read-before-the-call", got == [{"minutes": [row("", at(5))], "read_from": at(0), "read_to": at(5)}], got)
    m.count()
    got = srv.take()
    check("21-what-grew-goes-with-the-next", got == [{"minutes": [row("", at(5), (2, 20, 200, 10))], "read_from": at(0), "read_to": at(6)}], got)


def a_later(m, hours):
    """The store as if Ergana had last answered `hours` before."""
    def call(t, db):
        with t["writing"](db):
            db.execute("UPDATE workspaces SET ask_again = ask_again - ?", (hours * 3_600_000,))
    m.store(call)


def servers_and_workspaces_that_do_not_take_them():
    srv, m = signed_in()
    srv.fields = ["session_id", "total", "ergana"]
    m.count()
    check("22-an-older-ergana-receives-nothing", srv.calls == [] and srv.listed == 1 and len(m.minutes()) == 1, srv.calls)
    check("22-and-the-log-says-so", m.log().count("nothing sent: Ergana did not say") == 1, m.log())
    for name, answer in (("not-kept", {"ok": True, "stored": False}), ("clock", refusal("invalid_arguments", "clock: 2 hours.")),
                         ("viewer", refusal("missing_capability", "Ask for it."))):
        srv, m = signed_in()
        srv.answer = lambda body, answer=answer: answer
        m.count()
        check("22-%s-one-empty-call" % name, srv.take() == [EMPTY], srv.calls)
        m.write([said("m2", at(5))], mode="a")
        m.count()
        a_later(m, 23)
        m.count()
        check("22-%s-not-asked-again-that-day" % name, srv.take() == [], "")
        a_later(m, 2)
        m.count()
        m.count()
        check("22-%s-once-the-next-with-an-empty-call" % name, srv.take() == [EMPTY], "")
        a_later(m, 25)
        srv.answer = lambda body: {"stored": True}
        m.count()
        got = srv.take()
        check("22-%s-then-everything" % name, got == [EMPTY, {"minutes": [row("", at(1)), row("", at(5))], "read_from": at(0),
                                                             "read_to": at(5)}], got)
    # Switched off later: the counts stay to send, and nothing but empty calls leaves.
    srv.answer = lambda body: {"stored": False}
    m.write([said("m3", at(6))], mode="a")
    m.count()
    m.count()
    a_later(m, 25)
    m.count()
    got = srv.take()
    check("22-switched-off-later", [len(b["minutes"]) for b in got] == [1, 0] and list(m.minutes()) == [("", 6)], got)
    # The session is not known yet: nothing is lost, and the next turn asks again.
    srv, m = signed_in()
    srv.answer = lambda body: refusal("not_found", "No such session.")
    m.count()
    check("22-not-known-yet-keeps-the-counts", srv.take() == [EMPTY] and len(m.minutes()) == 1, "")
    srv.answer = lambda body: {"stored": True}
    m.count()
    check("22-and-asks-at-the-next-turn", len(srv.take()) == 2 and m.minutes() == {}, "")


def never_another_workspace():
    def sent(srv):
        got = [(slug, body["arguments"]["session_id"], [r[1] for r in body["arguments"]["minutes"]])
               for slug, body, _ in srv.calls if body["arguments"]["minutes"]]
        srv.calls = []
        return got
    srv, m = signed_in()
    srv.answer = lambda body: refusal("temporarily_unavailable", "Later.")
    m.count(mode="start")
    srv.calls, srv.answer = [], lambda body: {"stored": True}
    m.link("other")
    m.write([said("m2", at(5))], mode="a")
    m.count()
    check("23-relinked-the-new-one-gets-what-follows", sent(srv) == [("other", "s1", [at(5)])], srv.calls)
    m.write([other(at(6), session="s2")], session="s2")
    m.count(session="s2", mode="start")
    check("23-nor-by-a-later-start-there", sent(srv) == [], "")
    m.link("acme")
    m.count(session="s2", mode="start")
    check("23-the-first-gets-its-own-when-linked-again", sent(srv) == [("acme", "s1", [at(1)])], srv.calls)
    # Killed in one, its folder linked elsewhere, then resumed: what was not read is the first one's.
    srv, m = signed_in([other(at(0))])
    m.count(mode="start")
    m.write([said("m1", at(1))], mode="a")
    m.link("other")
    m.count(mode="start")
    m.write([said("m2", at(5))], mode="a")
    m.count()
    check("23-resumed-elsewhere", sent(srv) == [("other", "s1", [at(5)])] and list(m.minutes()) == [("", 1)], m.minutes())
    # In no workspace, then linked: never sent; and unlinked, nothing leaves.
    srv = Fake()
    m = Machine(workspace=None).sign_in(srv, "acme", "other")
    m.write([other(at(0))])
    m.count(mode="start")
    m.write([said("m1", at(1))], mode="a")
    m.count()
    m.link("acme")
    m.write([said("m2", at(2))], mode="a")
    m.count()
    m.count(mode="start")
    check("23-unlinked-is-never-sent", srv.calls == [] and srv.listed == 0, srv.calls)


def killed_sessions():
    srv, m = signed_in([other(at(0))])
    os.remove(m.path())
    m.count(mode="start")  # its transcript is not written yet
    m.write([other(at(0)), said("m1", at(1)), other(at(2))])  # killed before any stop
    m.write([said("a1", at(1))], agent="A")
    m.write([other(at(6), session="s2")], session="s2")
    m.link("other")
    m.count(session="s2", mode="start")
    check("24-not-by-a-start-elsewhere", srv.calls == [], srv.calls)
    m.link("acme")
    m.write([other(at(7), session="s3")], session="s3")
    m.count(session="s3", mode="start")
    got = [(slug, b["arguments"]["session_id"], b["arguments"]["minutes"], b["arguments"].get("read_to")) for slug, b, _ in srv.calls]
    check("24-sent-at-the-next-start", ("acme", "s1", [row("", at(1)), row("A", at(1))], at(2)) in got
          and all(slug == "acme" and session in ("s1", "s3") for slug, session, _, _ in got), got)
    # One whose Claude still runs sends its own; an unreadable one does not stop the others.
    proof_env = {**m.env, "ERGANA_PROOF_WAIT": "0"}
    record = "import json, os, runpy, sys, time\np = runpy.run_path(sys.argv[1], run_name='p')\nh, b, n, look = p['facts']()\n" \
        "pid = int(sys.argv[2])\nr = {'workspace': 'acme', 'pid': pid, 'start': look([pid])[pid][1], 'boot': b, 'ns': n, 'host': h}\n" \
        "r.update(process=p['digest'](r), sent=True, at=time.time())\np['save'](os.path.join(p['SESSIONS'], 's1'), json.dumps(r))"
    subprocess.run([sys.executable, "-c", record, os.path.join(os.path.dirname(SCRIPT), "session-proof.py"), str(os.getpid())],
                   env=proof_env, check=True)
    m.write([said("m2", at(8))], mode="a")
    m.write([said("n1", at(8), session="s3")], session="s3", mode="a")
    srv.calls = []
    m.write([other(at(9), session="s4")], session="s4")
    m.count(session="s4", mode="start")
    got = [b["arguments"]["session_id"] for _, b, _ in srv.calls if b["arguments"]["minutes"]]
    check("24-one-that-still-runs-sends-its-own", got == ["s3"], got)


def its_own_time_limit():
    srv, m = signed_in()
    srv.answer = lambda body: time.sleep(4) or {"stored": True}
    code = "import sys\nscope = {'__name__': 't', '__file__': sys.argv[1]}\n" \
        "exec(compile(open(sys.argv[1], encoding='utf-8').read(), sys.argv[1], 'exec'), scope)\nscope['LIMIT'] = 2\nsys.exit(scope['main'](['count']))"
    given = json.dumps({"session_id": "s1", "transcript_path": m.path(), "cwd": m.repo})
    p = subprocess.run([sys.executable, "-I", "-c", code, SCRIPT], input=given, capture_output=True, text=True, env=m.env, timeout=60)
    check("25-stopped-and-logged", (p.returncode, p.stdout, p.stderr) == (0, "", "") and "stopped after 2 seconds" in m.log()
          and len(m.minutes()) == 1, (p.returncode, p.stderr, m.log()))


for case in (one_message_three_lines, two_folders_and_a_fork, cut_between_two_reads, killed_before_its_commit, deleted_store,
             replaced_file, agents, skipped_lines_and_unreadable_files, private_store, links_and_pipes, two_at_once,
             no_workspace, the_period, refused_minutes, forgotten, damaged_and_locked_store, the_exact_body, batches, refused_batches,
             old_and_untrue_minutes, grown_during_the_call, servers_and_workspaces_that_do_not_take_them,
             never_another_workspace, killed_sessions, its_own_time_limit):
    try:
        case()
    except (AssertionError, OSError, KeyError, sqlite3.Error, subprocess.SubprocessError) as e:
        check(case.__name__, False, "%s: %s" % (type(e).__name__, e))
if failed:
    print("FAILED: " + ", ".join(failed))
    sys.exit(1)
