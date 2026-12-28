#!/usr/bin/env python3
"""The tokens a session used, by agent and minute, counted on this machine from its transcripts (server#4606).

    session-tokens.py count     the hook's input on stdin: reads what the session's transcripts gained

Nothing is sent here. A transcript is read from where the last read stopped up to its last complete line. Of a line, only
type, timestamp, sessionId, message.id and message.usage are used, and only lines holding a usage are parsed, with the
first and last ones for their time. The session's last reply is waited for as a stopped judge's is (transcripts.py).

The store, $CLAUDE_PLUGIN_DATA/tokens.db (SQLite, its owner's only, no text and no full path), times in milliseconds:

  sessions  one row per session and workspace. `current`: the workspace of what is read now. "" is no workspace: it stays
            so, and nothing of the session is kept to send. read_from, read_to: nothing is missing between the two, once
            past not_before, the end of the last minute left out. confirmed_to: the end of the last period Ergana took.
            answer, ask_again: Ergana's last answer, and when to ask again. gone_at: its transcripts were not found.
  files     where each transcript was read to, and the time of its last line.
  seen      each message, for the first session that held it. A fork copies its history with the messages' ids and times
            (Claude Code 2.1.358), so a message counts once on the machine, not once per session.
  minutes   everything an agent used in a minute, and the numbers Ergana last confirmed (sent_*).

A file's place, its messages and its minutes are written in one transaction: a run that is killed loses and repeats
nothing. Nothing is printed: a failure goes to session-proof.log. Python 3.9, standard library only.
"""
import collections
import contextlib
import datetime
import hashlib
import json
import os
import sqlite3
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
MINUTE = 60_000
MONTH = 30 * 86_400_000
FIRST = 1_577_836_800_000  # 2020: Ergana refuses a period that starts before
BUSY = 10  # seconds to wait for another read of the store
TAIL = 1 << 20  # where the last reply is looked for
WRITING = 60  # seconds after which a line that is still cut was left so by a crash
SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (session TEXT, workspace TEXT, current INTEGER NOT NULL, transcript TEXT NOT NULL,
  read_from INTEGER, not_before INTEGER NOT NULL DEFAULT 0, read_to INTEGER, confirmed_to INTEGER, answer TEXT,
  ask_again INTEGER, gone_at INTEGER, PRIMARY KEY (session, workspace)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS files (session TEXT, path TEXT, inode INTEGER NOT NULL, offset INTEGER NOT NULL, last INTEGER,
  PRIMARY KEY (session, path)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS seen (message_id TEXT PRIMARY KEY, session TEXT NOT NULL) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS seen_session ON seen (session);
CREATE TABLE IF NOT EXISTS minutes (session TEXT, workspace TEXT, agent TEXT, minute INTEGER, input INTEGER NOT NULL,
  cache_write INTEGER NOT NULL, cache_read INTEGER NOT NULL, output INTEGER NOT NULL, sent_input INTEGER,
  sent_cache_write INTEGER, sent_cache_read INTEGER, sent_output INTEGER,
  PRIMARY KEY (session, workspace, agent, minute)) WITHOUT ROWID;
"""
WAITS = ("(input, cache_write, cache_read, output)"
         " IS NOT (sent_input, sent_cache_write, sent_cache_read, sent_output)")


def load(name):
    """The names of the script `name` beside this one, loaded by its path (`python3 -I` keeps this folder off sys.path)."""
    path = os.path.join(HERE, name)
    scope = {"__name__": "ergana_" + name.partition(".")[0].replace("-", "_"), "__file__": path}
    with open(path, encoding="utf-8") as handle:
        exec(compile(handle.read(), path, "exec"), scope)  # no __pycache__ in the plugin's folder
    return scope


TRANSCRIPTS = load("transcripts.py")


# ---- times

def millis(text):
    """A line's time, or None when it has none that can be used."""
    try:
        when = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
        ms = int(when.timestamp() * 1000) if when.tzinfo else 0
    except (AttributeError, ValueError, OverflowError):
        return None
    return ms if ms >= FIRST else None


def written(ms):
    """A time as Ergana takes it: ISO 8601, in UTC."""
    when = datetime.datetime.fromtimestamp(ms // 1000, datetime.timezone.utc)
    return when.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (ms % 1000)


# ---- the store

def open_store(data):
    """The store in the plugin's data folder, made when it is not there. Its journal files take its mode."""
    old = os.umask(0o077)
    try:
        os.makedirs(data, exist_ok=True)
        path = os.path.join(data, "tokens.db")
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        os.fchmod(fd, 0o600)
        os.close(fd)
        db = sqlite3.connect(path, timeout=BUSY, isolation_level=None)
    finally:
        os.umask(old)
    try:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name = 'minutes'").fetchone():
            db.executescript("BEGIN IMMEDIATE;" + SCHEMA + "COMMIT;")
    except sqlite3.Error:
        db.close()
        raise
    return db


@contextlib.contextmanager
def writing(db):
    """A transaction that holds the write lock from its start. Never kept during a network call."""
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        db.execute("ROLLBACK")
        raise
    db.execute("COMMIT")


def pending(db, session, workspace, most=-1):
    """[agent, minute, input, cache write, cache read, output] of the minutes Ergana has not confirmed as they are, oldest
    first, `most` at most."""
    rows = db.execute("SELECT agent, minute, input, cache_write, cache_read, output FROM minutes WHERE session = ? AND"
                      " workspace = ? AND " + WAITS + " ORDER BY minute, agent LIMIT ?", (session, workspace, most))
    return [[agent, written(minute), *numbers] for agent, minute, *numbers in rows]


def period(db, session, workspace):
    """(read_from, read_to): no minute is missing between the two. None when nothing can be said."""
    row = db.execute("SELECT max(read_from, not_before), read_to FROM sessions WHERE session = ? AND workspace = ?",
                     (session, workspace)).fetchone()
    if not workspace or row is None or None in row or row[0] >= row[1]:
        return None
    return written(row[0]), written(row[1])


def confirm(db, session, workspace, rows, sent):
    """In a transaction: Ergana took these rows of pending() and this period(), or None."""
    db.executemany("UPDATE minutes SET sent_input = ?, sent_cache_write = ?, sent_cache_read = ?, sent_output = ?"
                   " WHERE session = ? AND workspace = ? AND agent = ? AND minute = ?",
                   [(*numbers, session, workspace, agent, millis(minute)) for agent, minute, *numbers in rows])
    if sent:
        db.execute("UPDATE sessions SET confirmed_to = max(ifnull(confirmed_to, 0), ?) WHERE session = ? AND workspace = ?",
                   (millis(sent[1]), session, workspace))


def leave_out(db, session, workspace, rows):
    """In a transaction: these rows of pending() are not to be sent (too old, or refused). The period starts after them."""
    confirm(db, session, workspace, rows, None)
    if rows:
        start_after(db, session, workspace, max(millis(row[1]) for row in rows))


def start_after(db, session, workspace, ms):
    """In a transaction: the minute of `ms` is missing, so the period starts after it. It also starts a minute after the
    last one Ergana took: it joins two periods that touch, once each is corrected by its own reading of the clock."""
    db.execute("UPDATE sessions SET not_before = max(not_before, ?, ifnull(confirmed_to + ?, 0))"
               " WHERE session = ? AND workspace = ?", (ms - ms % MINUTE + MINUTE, MINUTE, session, workspace))


def forget(db, projects, now):
    """Deletes the sessions with no transcript left, once Ergana confirmed all of them, else after 30 days. `now`: seconds."""
    now = int(now * 1000)
    with writing(db):
        for (session,) in db.execute("SELECT DISTINCT session FROM sessions").fetchall():
            names = db.execute("SELECT path FROM files WHERE session = ? UNION SELECT transcript FROM sessions WHERE session = ?",
                               (session, session))
            if any(os.path.lexists(os.path.join(projects, name)) for name, in names if name.endswith("/%s.jsonl" % session)):
                db.execute("UPDATE sessions SET gone_at = NULL WHERE session = ? AND gone_at IS NOT NULL", (session,))
                continue
            db.execute("UPDATE sessions SET gone_at = ? WHERE session = ? AND gone_at IS NULL", (now, session))
            waits, gone = db.execute(
                "SELECT EXISTS (SELECT 1 FROM minutes WHERE session = ?1 AND " + WAITS + ") OR max(workspace != ''"
                " AND read_from IS NOT NULL AND max(read_from, not_before) < read_to"
                " AND read_to > ifnull(confirmed_to, 0)), min(gone_at) FROM sessions WHERE session = ?1", (session,)).fetchone()
            if not waits or now - gone > MONTH:
                for table in ("sessions", "files", "seen", "minutes"):
                    db.execute("DELETE FROM %s WHERE session = ?" % table, (session,))


# ---- reading

def join_workspace(db, session, workspace, own):
    """The workspace that what is read now goes to: `workspace`, or "" once the session was in none. Another one than
    before starts its own period, and one the session comes back to starts it again: what lies between is not its."""
    with writing(db):
        rows = dict(db.execute("SELECT workspace, current FROM sessions WHERE session = ?", (session,)))
        workspace = "" if "" in rows else workspace or ""
        if not rows.get(workspace):
            db.execute("UPDATE sessions SET current = 0 WHERE session = ?", (session,))
            db.execute("INSERT INTO sessions (session, workspace, current, transcript) VALUES (?, ?, 1, ?)"
                       " ON CONFLICT (session, workspace) DO UPDATE SET current = 1, read_from = NULL, read_to = NULL,"
                       " not_before = max(not_before, ifnull(confirmed_to + ?, 0))", (session, workspace, own, MINUTE))
        db.execute("UPDATE sessions SET transcript = ?, gone_at = NULL WHERE session = ?", (own, session))
    return workspace


def parsed(line):
    try:
        entry = json.loads(line)
    except (ValueError, RecursionError):
        return None
    return entry if isinstance(entry, dict) else None


def time_of(line):
    return millis((parsed(line) or {}).get("timestamp"))


def add_minutes(db, session, workspace, agent, used):
    """In a transaction: `used`, {minute: four numbers}, added to what the agent had."""
    db.executemany("INSERT INTO minutes (session, workspace, agent, minute, input, cache_write, cache_read, output)"
                   " VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (session, workspace, agent, minute)"
                   " DO UPDATE SET input = input + excluded.input,"
                   " cache_write = cache_write + excluded.cache_write, cache_read = cache_read + excluded.cache_read,"
                   " output = output + excluded.output",
                   [(session, workspace, agent, minute, *numbers) for minute, numbers in used.items()])


def read_file(db, projects, name, session, own, workspace):
    """Reads one transcript from where the last read stopped: (whether nothing of it is missing, its last line's time).
    `own`: the session's own transcript, whose first line starts the period. `workspace()` is asked only when the file
    has something new."""
    fd, why = TRANSCRIPTS["open_transcript"](projects, name)
    if fd is None:
        return why == "missing", None  # deleted: what was read of it stays true
    place = "SELECT inode, offset, last FROM files WHERE session = ? AND path = ?"
    with os.fdopen(fd, "rb", buffering=1 << 20) as handle:
        info = os.fstat(fd)
        inode, offset, last = db.execute(place, (session, name)).fetchone() or (None, 0, None)
        if (inode, offset) == (info.st_ino, info.st_size):
            return True, last
        slug = workspace()
        with writing(db):
            inode, offset, last = db.execute(place, (session, name)).fetchone() or (None, 0, None)
            info = os.fstat(fd)
            if inode != info.st_ino or offset > info.st_size or (offset and os.pread(fd, 1, offset - 1) != b"\n"):
                offset, last = 0, None  # replaced or shrunk: from its start, `seen` leaving out what was counted
            handle.seek(offset)
            offset, last, cut = read_lines(db, handle, offset, last, session, TRANSCRIPTS["whose"](name)[1], own, slug)
            db.execute("INSERT INTO files VALUES (?, ?, ?, ?, ?) ON CONFLICT (session, path) DO UPDATE"
                       " SET inode = excluded.inode, offset = excluded.offset, last = excluded.last", (session, name, info.st_ino, offset, last))
        return own or not cut or time.time() - os.fstat(fd).st_mtime > WRITING, last


def read_lines(db, handle, offset, last, session, agent, own, workspace):
    """In a transaction: counts the lines that follow; (the end of the last complete one, its time, whether one is cut)."""
    started = not own or db.execute("SELECT read_from IS NOT NULL FROM sessions WHERE session = ? AND workspace = ?",
                                    (session, workspace)).fetchone()[0]
    used, ids, missing, untimed, cut = {}, set(), [], False, False
    timed = collections.deque(maxlen=64)  # the last lines that may have a time: some hold one that is not theirs
    for line in handle:
        if not line.endswith(b"\n"):
            cut = True
            break
        offset += len(line)
        if b'"timestamp"' in line:
            timed.append(line)
            if not started and time_of(line) is not None:
                db.execute("UPDATE sessions SET read_from = ? WHERE session = ? AND workspace = ?",
                           (time_of(line), session, workspace))
                started = True
        entry = parsed(line) if b'"usage"' in line else None
        usage = TRANSCRIPTS["usage_of"](entry)
        if usage is None or entry.get("sessionId", session) != session:
            continue
        key, at, numbers = usage
        ms = millis(at)
        if key is None:  # no id: the same time and numbers are the same message
            key = "no-id-" + hashlib.sha256(repr((at, numbers)).encode()).hexdigest()
        if key in ids:
            continue
        if ms is None or numbers is None:  # it was used, nobody can say when or how much
            missing.append(ms)
            untimed = untimed or ms is None
            continue
        ids.add(key)
        if db.execute("INSERT OR IGNORE INTO seen VALUES (?, ?)", (key, session)).rowcount != 1:
            if db.execute("SELECT session FROM seen WHERE message_id = ?", (key,)).fetchone()[0] != session:
                missing.append(ms)  # a fork's history: another session's tokens, not in this one's minutes
            continue
        minute = ms - ms % MINUTE
        used[minute] = [a + b for a, b in zip(used.get(minute, (0, 0, 0, 0)), numbers)]
    last = next(filter(None, map(time_of, reversed(timed))), last)
    if workspace:
        add_minutes(db, session, workspace, agent, used)
        if missing:
            known = [ms for ms in missing if ms is not None]
            start_after(db, session, workspace, max(known + [last or int(time.time() * 1000)] if untimed else known))
    return offset, last, cut


def count(db, projects, own, workspace):
    """Reads all that the session's transcripts gained, `own` first: an agent's line written before the last line read
    there is then in its file. `workspace()`: the session's workspace now, "" for none, asked once and only when
    something is new. When a file could not be read, or is being written, no period is given."""
    session = TRANSCRIPTS["whose"](own)[0]
    joined = []

    def slug():
        if not joined:
            joined.append(join_workspace(db, session, workspace(), own))
        return joined[0]

    whole, last = read_file(db, projects, own, session, True, slug)
    known = [path for path, in db.execute("SELECT path FROM files WHERE session = ? AND path != ?", (session, own))]
    names = set(known)
    for main in [own] + [name for name in known if name.endswith("/%s.jsonl" % session)]:  # a session resumed elsewhere
        found, listed = TRANSCRIPTS["agents_of"](projects, main)
        names.update(found)
        whole = whole and listed
    for name in sorted(names):
        whole = read_file(db, projects, name, session, False, slug)[0] and whole
    row = db.execute("SELECT workspace, read_to FROM sessions WHERE session = ? AND current", (session,)).fetchone()
    if row and row[0]:
        read_to = max(last or 0, row[1] or 0) or None if whole else None
        if read_to != row[1]:
            with writing(db):
                db.execute("UPDATE sessions SET read_to = ? WHERE session = ? AND workspace = ?", (read_to, session, row[0]))


def last_entries(projects, own):
    """The entries at the end of the session's transcript, or None when it cannot be read."""
    fd, _ = TRANSCRIPTS["open_transcript"](projects, own)
    if fd is None:
        return None
    with os.fdopen(fd, "rb") as handle:
        handle.seek(max(os.fstat(fd).st_size - TAIL, 0))
        return [entry for entry in map(parsed, handle.read().split(b"\n")) if entry]


def log(line):
    try:
        load("session-proof.py")["log"]("session-tokens: " + line)
    except Exception:  # noqa: BLE001  a log that cannot be written never stops a session
        pass


def main(argv):
    if argv != ["count"]:
        sys.stderr.write("usage: session-tokens.py count\n")
        return 2
    try:
        hook = json.loads(sys.stdin.buffer.read())
        found = TRANSCRIPTS["place"](hook.get("transcript_path"), hook.get("session_id"))
        data = os.environ.get("CLAUDE_PLUGIN_DATA", "")
        if not data or found is None or TRANSCRIPTS["whose"](found[1])[1]:
            log("no data folder, or a transcript with another name")
            return 0
        projects, own = found
        folder = os.environ.get("CLAUDE_PROJECT_DIR") or hook.get("cwd") or os.getcwd()
        TRANSCRIPTS["at_last_reply"](lambda: last_entries(projects, own), hook.get("last_assistant_message"))
        db = open_store(data)
        try:
            known = db.execute("SELECT 1 FROM sessions WHERE session = ?", (hook["session_id"],)).fetchone()
            count(db, projects, own, lambda: load("ergana-auth.py")["workspace_of"](folder))
            if not known:
                forget(db, projects, time.time())
        finally:
            db.close()
    except Exception as e:  # noqa: BLE001  a count that fails is made at the next read, and never stops a session
        # an OSError's text holds a path, git's too: only SQLite's is written
        log(type(e).__name__ + (": %s" % e if isinstance(e, sqlite3.Error) else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
