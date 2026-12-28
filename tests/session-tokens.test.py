#!/usr/bin/env python3
"""plugins/ergana/scripts/session-tokens.py: the tokens of a session by agent and minute, on generated transcripts only:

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
import time

sys.dont_write_bytecode = True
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


def at(minute, second=0):
    return "2026-12-20T10:%02d:%02d.000Z" % (minute, second)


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

    def start(self, session="s1", folder="-a", **hook):
        given = {"session_id": session, "transcript_path": self.path(session, folder=folder), "cwd": self.repo, **hook}
        p = subprocess.Popen([sys.executable, "-I", SCRIPT, "count"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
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
    check("15-kept-while-minutes-wait", tidy(0) == [1, 1, 1, 1] and tidy(29 * day) == [1, 1, 1, 1], "")
    check("15-gone-after-30-days", tidy(31 * day) == [0, 0, 0, 0], "")
    m.write([other(at(0)), said("m1", at(1))])
    m.count()

    def sent(t, db):
        with t["writing"](db):
            t["confirm"](db, "s1", "acme", t["pending"](db, "s1", "acme"), t["period"](db, "s1", "acme"))
    m.store(sent)
    os.remove(m.path())
    check("15-gone-once-confirmed", tidy(0) == [0, 0, 0, 0], "")


def locked_store():
    m = Machine()
    m.write([other(at(0)), said("m1", at(1))])
    m.count()
    with open(os.path.join(m.data, "tokens.db"), "wb") as f:
        f.write(b"not a store" * 100)
    m.count()  # exit 0, nothing printed
    log = os.path.join(m.home, ".local", "state", "ergana", "session-proof.log")
    with open(log) as f:
        line = f.read()
    check("16-a-failure-is-logged-without-a-path", "session-tokens" in line and m.top not in line, line)


for case in (one_message_three_lines, two_folders_and_a_fork, cut_between_two_reads, killed_before_its_commit, deleted_store,
             replaced_file, agents, skipped_lines_and_unreadable_files, private_store, links_and_pipes, two_at_once,
             no_workspace, the_period, refused_minutes, forgotten, locked_store):
    try:
        case()
    except (AssertionError, OSError, KeyError, sqlite3.Error, subprocess.SubprocessError) as e:
        check(case.__name__, False, "%s: %s" % (type(e).__name__, e))
if failed:
    print("FAILED: " + ", ".join(failed))
    sys.exit(1)
