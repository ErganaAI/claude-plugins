#!/usr/bin/env python3
"""shells.py: a background subagent finishing with its own processes still running hears about them, once, as
feedback; never its parent's, never a block, never a failure:
    python3 tests/shells.test.py
The inputs are Claude Code 2.1.334's, as a live session logged them."""
import json
import os
import subprocess
import sys
import tempfile

here = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(here, "..", "plugins", "ergana", "scripts", "shells.py")
fails = 0


def check(name, ok, detail=""):
    global fails
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else "  " + str(detail)))
    fails += not ok


def run(mode, hook, data, lang="C"):
    env = {"PATH": os.environ.get("PATH", ""), "LANG": lang}
    if data is not None:
        env["CLAUDE_PLUGIN_DATA"] = data
    r = subprocess.run([sys.executable, "-I", SCRIPT, mode], input=json.dumps(hook), capture_output=True,
                       text=True, env=env)
    return r.returncode, r.stdout, r.stderr


def bash(agent, task, sid="s1"):
    hook = {"session_id": sid, "hook_event_name": "PostToolUse", "tool_name": "Bash",
            "tool_input": {"command": "sleep 1", "run_in_background": True},
            "tool_response": {"stdout": "", "backgroundTaskId": task}}
    if agent:
        hook["agent_id"] = agent
    return hook


def shell(i, command="sleep 300", status="running"):
    return {"id": i, "type": "shell", "status": status, "description": "Sleep in background", "command": command}


ME = {"id": "a1", "type": "subagent", "status": "running", "description": "Mock-ups", "agent_type": "general-purpose"}


def finish(tasks, agent="a1", active=False):
    return {"session_id": "s1", "hook_event_name": "SubagentStop", "agent_id": agent, "agent_type": "general-purpose",
            "stop_hook_active": active, "background_tasks": tasks}


def context(out):
    try:
        return json.loads(out)["hookSpecificOutput"]
    except (ValueError, KeyError, TypeError):
        return None


with tempfile.TemporaryDirectory() as data:
    run("started", bash(None, "bmain"), data)              # the main conversation's: never remembered
    run("started", bash("a1", "bown"), data)
    run("started", bash("a1", "bdone"), data)
    run("started", bash("a2", "bother"), data)             # another subagent's
    run("started", {"session_id": "s1", "agent_id": "a1", "tool_name": "Monitor",
                    "tool_input": {"command": "npm run poll"}, "tool_response": {"taskId": "bmon"}}, data)
    tasks = [shell("bmain"), ME, shell("bown", "npx storybook dev -p 6012\n  --no-open"),
             shell("bdone", status="completed"), shell("bother"),
             {"id": "bmon", "type": "monitor", "status": "running", "description": "Poll", "command": "npm run poll"}]
    code, out, err = run("stop", finish(tasks), data)
    got = context(out)
    text = got.get("additionalContext", "") if got else ""
    check("own-listed", code == 0 and got and got.get("hookEventName") == "SubagentStop"
          and "`npx storybook dev -p 6012 --no-open` (bown)" in text, out + err)
    check("parent-and-others-not-listed", "bmain" not in text and "bother" not in text and "bdone" not in text, text)
    check("monitor-listed", "`npm run poll` (bmon)" in text, text)
    check("asks-stop-or-why", "TaskStop" in text and "final report" in text and "Storybook on :6012" in text, text)
    check("never-a-block", "decision" not in json.loads(out), out)

    code, out, _ = run("stop", finish(tasks, active=True), data)
    check("named-once", code == 0 and out == "", out)

    run("started", bash("a2", "bfg"), data)
    code, out, _ = run("stop", finish([shell("bmain"), shell("bfg")], agent="a2"), data)
    check("foreground-subagent-nothing", code == 0 and out == "", out)

    run("started", bash("a1", "bnext"), data)
    run("started", bash("a1", "btick"), data)
    code, out, _ = run("stop", finish([ME, shell("bnext", "x" * 200), shell("btick", "echo `date` \x1b[2J")],
                                      active=True), data, lang="fr_FR.UTF-8")
    text = (context(out) or {}).get("additionalContext", "")
    check("new-process-after-notice-named", "(bnext)" in text and "x" * 79 + "…" in text and "x" * 80 not in text, out)
    check("french", "Arrêter" in text, text)
    check("backticks-and-controls-neutralised", "`echo 'date' [2J` (btick)" in text, text)

    run("started", bash("a1", "bad\nid"), data)
    run("started", bash("a1", "b1", sid="../x"), data)
    check("bad-ids-not-written", sorted(os.listdir(os.path.join(data, "shells"))) == [], os.listdir(os.path.join(data, "shells")))

for name, hook, data in (("no-data-folder", finish([ME, shell("b1")]), None), ("garbage-input", "nope", "/nonexistent")):
    code, out, err = run("stop", hook, data)
    check(name, code == 0 and out == "" and err == "", (code, out, err))

sys.exit(1 if fails else 0)
