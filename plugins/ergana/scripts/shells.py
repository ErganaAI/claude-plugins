#!/usr/bin/env python3
"""A subagent's background processes still running when it finishes (John, Q55 bis, 2 Dec 2026).

    shells.py started    PostToolUse Bash, Monitor: a subagent's process started in the background is remembered
    shells.py stop       SubagentStop: the ones still running are named to it, once, as feedback

Claude Code's SubagentStop input lists, in `background_tasks`, the main conversation's processes, the
subagent itself and the subagent's own, with no owner (2.1.334). So each Bash a subagent runs in the background
and each Monitor it arms is remembered under its own agent_id, from the PostToolUse input
(`tool_response.backgroundTaskId`, a Monitor's `tool_response.taskId`), in the
plugin's data folder (shells/<session>.<agent>), and only those are named. Only a subagent that runs in the
background is told: a foreground one's processes end with it. The file goes once read, so a process is named
once and a kept one never loops. Never blocks, never a word to the person, never a failure: exit 0 always.
Local only: nothing is sent anywhere. Python 3.9, standard library only.
"""
import json
import os
import sys
import time

ID = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-"
#: A command as the notice quotes it, at most this long.
COMMAND_CHARS = 80
#: A month-old file is no use (as the plugin's other sweeps).
STALE_SECONDS = 30 * 86400


def load_texts():
    """`say` from texts.py beside this script, loaded by its path (`python3 -I` keeps this folder off sys.path)."""
    path = os.path.join(os.path.dirname(os.path.realpath(__file__)), "texts.py")
    scope = {"__name__": "ergana_texts"}
    with open(path, encoding="utf-8") as f:
        exec(compile(f.read(), path, "exec"), scope)  # no __pycache__ in the plugin's folder
    return scope["say"]


def valid(value):
    return isinstance(value, str) and 0 < len(value) <= 128 and all(c in ID for c in value)


def where(hook):
    """The subagent's file, or None: a call from the main conversation, an invalid id, or no data folder."""
    data = os.environ.get("CLAUDE_PLUGIN_DATA")
    sid, agent = hook.get("session_id"), hook.get("agent_id")
    if not data or not valid(sid) or not valid(agent):
        return None
    return os.path.join(data, "shells", sid + "." + agent)


def started(hook, path):
    response = hook.get("tool_response")
    if not isinstance(response, dict):
        return
    task = response.get("taskId" if hook.get("tool_name") == "Monitor" else "backgroundTaskId")
    if not valid(task):
        return
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(task + "\n")
    now = time.time()
    for name in os.listdir(os.path.dirname(path)):
        old = os.path.join(os.path.dirname(path), name)
        if now - os.path.getmtime(old) > STALE_SECONDS:
            os.remove(old)


def summary(task):
    """One line of printable characters: the command, cut, else the description."""
    for key in ("command", "description"):
        text = task.get(key)
        if isinstance(text, str):
            text = "".join(c for c in " ".join(text.split()) if c.isprintable())
            if text:
                return text if len(text) <= COMMAND_CHARS else text[:COMMAND_CHARS - 1] + "…"
    return "?"


def stop(hook, path):
    try:
        with open(path, encoding="utf-8") as f:
            mine = set(f.read().split())
    except OSError:
        return
    os.remove(path)  # named once: a kept process is never named again
    tasks = [t for t in hook.get("background_tasks") or [] if isinstance(t, dict)]
    if not any(t.get("id") == hook["agent_id"] and t.get("type") == "subagent" for t in tasks):
        return  # a foreground subagent: Claude Code ends its processes with it
    running = [t for t in tasks if t.get("status") == "running" and valid(t.get("id")) and t["id"] in mine]
    if not running:
        return
    say = load_texts()
    lines = [say("shells.still_running")]
    lines += ["- `%s` (%s)" % (summary(t).replace("`", "'"), t["id"]) for t in running]
    lines.append(say("shells.stop_or_say_why"))
    out = {"hookSpecificOutput": {"hookEventName": "SubagentStop", "additionalContext": "\n".join(lines)}}
    sys.stdout.write(json.dumps(out, ensure_ascii=False))


def main():
    try:
        hook = json.loads(sys.stdin.read())
        path = where(hook) if isinstance(hook, dict) else None
        if path is None:
            return 0
        {"started": started, "stop": stop}[sys.argv[1]](hook, path)
    except Exception:  # never a failure: the subagent's finish goes on
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
