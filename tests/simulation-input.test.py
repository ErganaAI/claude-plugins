#!/usr/bin/env python3
"""plugins/ergana/scripts/simulation-input.py through ergana-tools.sh, and plugins/ergana/agents/simulate.md: only the
ergana:simulate subagent calls the two simulation tools, under its own identity and with what it really used.

    python3 tests/simulation-input.test.py
"""
import json
import os
import re
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN = os.path.join(ROOT, "plugins", "ergana")
SCRIPT = os.path.join(PLUGIN, "scripts", "ergana-tools.sh")
failed = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f": {detail}"))
    if not ok:
        failed.append(name)


tmp = tempfile.TemporaryDirectory()
env = {**os.environ, "HOME": tmp.name, "CLAUDE_PLUGIN_DATA": os.path.join(tmp.name, "data")}
transcript = os.path.join(tmp.name, "s1.jsonl")
agents = os.path.join(tmp.name, "s1", "subagents")
os.makedirs(agents)
with open(os.path.join(agents, "agent-A1.jsonl"), "w", encoding="utf-8") as handle:
    usage = {"input_tokens": 3, "cache_creation_input_tokens": 40, "cache_read_input_tokens": 500, "output_tokens": 60}
    line = json.dumps({"type": "assistant", "message": {"id": "m1", "usage": usage}})
    handle.write(line + "\n" + line + "\n")  # one message, written once per content block


def call(tool, typed, agent_type="ergana:simulate", agent_id="A1", **more):
    """The hook's decision and the input it sends, as Claude Code writes the hook's input (compact, in this order)."""
    hook = {"session_id": "s1", "transcript_path": transcript, "cwd": tmp.name, "agent_id": agent_id,
            "agent_type": agent_type, "hook_event_name": "PreToolUse",
            "tool_name": "mcp__plugin_ergana_ergana__" + tool, "tool_input": typed}
    hook = {name: value for name, value in hook.items() if value is not None}
    done = subprocess.run(["sh", SCRIPT], input=json.dumps(hook, separators=(",", ":"), ensure_ascii=False),
                          capture_output=True, encoding="utf-8", env={**env, **more})
    out = json.loads(done.stdout)["hookSpecificOutput"]
    return out.get("permissionDecision"), out.get("updatedInput"), out.get("permissionDecisionReason", "")


own = {"session_id": "s1", "agent_id": "A1", "agent_type": "ergana:simulate"}
tokens = {"input": 3, "cache_write": 40, "cache_read": 500, "output": 60}
for tool in ("begin_simulation", "record_simulation"):
    for who, kind, agent in (("main", None, None), ("another-agent", "general-purpose", "A1"),
                             ("the-check", "ergana:check", "A1"), ("no-id", "ergana:simulate", None),
                             ("a-longer-name", "ergana:simulated", "A1")):
        # what an agent types never makes it another one
        got = call(tool, {**own, "session_id": "s1"}, kind, agent)
        check(f"{tool}-{who}-refused", got[0] == "deny" and got[1] is None, got)

forged = {"session_id": "other", "agent_id": "B2", "agent_type": "x", "cwd": "/private", "tokens": {"input": 1}}
got = call("begin_simulation", {**forged, "part": 2})
check("begin-is-rebuilt", got[:2] == ("allow", {**own, "part": 2}), got)
got = call("begin_simulation", {"session_id": "s1", "agent_id": {"nested": 1}, "agent_type": ["x"]})
check("typed-of-any-type-dropped", got[:2] == ("allow", own), got)

diff = '--- a/x.py\n+++ b/x.py\n+call({"agent_id": "B2", "agent_type": "x"})  # é, "tool_input":{\n'
sent = {"points": [{"number": 1, "kind": "requirement", "text": "t", "decisions": ["DR-0001.D1"]}],
        "cases": [{"case": 1, "point": 1, "violates": True, "sentence": "s", "diff": diff}], "last": True}
got = call("record_simulation", {**forged, **sent})
check("cases-arrive-as-written", got[:2] == ("allow", {**own, **sent, "tokens": tokens}), got)
got = call("record_simulation", sent, LC_ALL="en_US.ISO8859-1", PYTHONUTF8="0")
check("cases-arrive-as-written-in-any-locale", got[1] == {**own, **sent, "tokens": tokens}, got)
got = call("record_simulation", {"answers": [{"case": 1, "violated": []}], "tokens": {"input": 9}})
check("tokens-are-the-agents-own", got[1]["tokens"] == tokens, got)
got = call("record_simulation", {"cannot_judge": "why", "tokens": tokens}, agent_id="A2")
check("no-transcript-no-tokens", got[:2] == ("allow", {**own, "agent_id": "A2", "cannot_judge": "why"}), got)
got = call("record_simulation", {"cases": [{"diff": "é" * 50_000}]})
check("too-large-refused", got[0] == "deny" and "fewer cases" in got[2], got[2])

with open(os.path.join(PLUGIN, "agents", "simulate.md"), encoding="utf-8") as handle:
    front = re.match(r"---\n(.*?)\n---\n", handle.read(), re.S).group(1)
keys = dict(line.split(": ", 1) for line in front.split("\n"))
with open(os.path.join(PLUGIN, "agents", "check.md"), encoding="utf-8") as handle:
    judge = re.search(r"^model: (.*)$", handle.read(), re.M).group(1)
check("no-claude-md", keys.get("omitClaudeMd") == "true", keys)
check("the-check-s-model", keys.get("model") == judge, keys)
check("two-tools", keys.get("tools") == ", ".join(
    f"mcp__plugin_ergana_ergana__{tool}" for tool in ("begin_simulation", "record_simulation")), keys)
sys.exit(1 if failed else 0)
