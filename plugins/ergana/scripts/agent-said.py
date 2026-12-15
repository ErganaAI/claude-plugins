#!/usr/bin/env python3
"""What the agent said of a subagent it is about to start (PreToolUse of Agent), kept on this machine until the
subagent starts (ErganaAI/server#2461).

    agent-said.py     (run as python3 -I, the hook input on stdin)

Claude Code's SubagentStart names a subagent by its id and type alone, and the Agent tool's PostToolUse, which has
its id and description together, comes only once a foreground subagent has ended: until then Ergana could say nothing
of it. So the description waits here, and ergana-hook.py sends it with the start of the next subagent of that type
(`take`). Nothing links the two events, so of several subagents of one type started at once two descriptions can be
swapped; each one's PostToolUse gives its own, which Ergana keeps over the one sent here whichever comes first. Never a word, never a failure: a subagent always starts.
"""
import fcntl
import json
import os
import re
import sys
import time

ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
#: A description nobody took by then is of a subagent that never started (refused, or an error).
KEPT_SECONDS = 60
#: A session's file older than this is of a session that ended: removed.
SWEPT_SECONDS = 24 * 3600
DEFAULT_TYPE = "general-purpose"


def said_file(sid):
    """Where a session's descriptions wait, or None."""
    data = os.environ.get("CLAUDE_PLUGIN_DATA")
    return os.path.join(data, "said", sid + ".json") if data and isinstance(sid, str) and ID.fullmatch(sid) else None


def change(sid, now, act):
    """The waiting descriptions, oldest first, given to `act`, which may change them; its answer. One process at a time."""
    path = said_file(sid)
    if path is None:
        return None
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        with open(os.open(path, os.O_RDWR | os.O_CREAT, 0o600), "r+", encoding="utf-8") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            try:
                waiting = [w for w in json.load(f) if now - w["at"] < KEPT_SECONDS]
            except (ValueError, TypeError, KeyError):
                waiting = []
            answer = act(waiting)
            f.seek(0)
            f.truncate()
            json.dump(waiting, f)
            if not waiting:  # nothing the agent said stays on disk once it was sent
                os.unlink(path)
        return answer
    except OSError:
        return None


def sweep(now):
    """Remove the files of sessions that ended before their last description was taken."""
    folder = os.path.join(os.environ.get("CLAUDE_PLUGIN_DATA") or "", "said")
    try:
        for name in os.listdir(folder):
            path = os.path.join(folder, name)
            if now - os.path.getmtime(path) > SWEPT_SECONDS:
                os.unlink(path)
    except OSError:
        pass


def keep(hook, now):
    """Keep the description of the Agent call in `hook`, its type and whether it runs in the background."""
    sweep(now)
    asked = hook.get("tool_input")
    if not isinstance(asked, dict) or not isinstance(asked.get("description"), str) or not asked["description"].strip():
        return
    kind = asked.get("subagent_type")
    one = {"type": kind if isinstance(kind, str) and kind else DEFAULT_TYPE, "description": asked["description"], "at": now}
    if isinstance(asked.get("run_in_background"), bool):
        one["background"] = asked["run_in_background"]
    change(hook.get("session_id"), now, lambda waiting: waiting.append(one))


def take(sid, kind, now):
    """The oldest description waiting for a subagent of type `kind`, taken, or None."""
    def first(waiting):
        for i, one in enumerate(waiting):
            if one.get("type") == (kind or DEFAULT_TYPE):
                return waiting.pop(i)
        return None
    return change(sid, now, first)


if __name__ == "__main__":
    try:
        read = json.loads(sys.stdin.read())
    except ValueError:
        read = None
    if isinstance(read, dict):
        keep(read, time.time())
    sys.exit(0)
