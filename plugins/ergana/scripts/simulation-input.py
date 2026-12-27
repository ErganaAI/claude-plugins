#!/usr/bin/env python3
"""PreToolUse (through ergana-tools.sh) of begin_simulation and record_simulation: builds the call's input.

Usage: python3 -I simulation-input.py <begin_simulation|record_simulation>
with the hook's input on stdin. It prints the hook's answer: updatedInput with the call approved, or a deny with its
reason. The input is rebuilt from the fields an agent may fill in, so what it typed under any other name never reaches
Ergana: `session_id`, `agent_id` and `agent_type` are the hook's own, `tokens` (record_simulation) the four sums of the
subagent's own transcript, as for the rules check (check-input.py). Only the ergana:simulate subagent gets through.
Denied when the input would pass 240,000 bytes: Ergana's /mcp takes 262,144.
"""

import json
import os
import re
import sys

LIMIT_BYTES = 240_000
AGENT = "ergana:simulate"
IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,128}")
FIELDS = {
    "begin_simulation": ("part",),
    "record_simulation": ("points", "cases", "last", "cannot_judge", "answers"),
}


def answer(**fields):
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", **fields}}, separators=(",", ":")))
    return 0


def deny(reason):
    return answer(permissionDecision="deny", permissionDecisionReason=reason)


def judge_tokens(path, session, agent):
    """check-input.py's count, loaded by its path (`python3 -I` keeps this folder off sys.path); None when it fails."""
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "check-input.py")
    scope = {"__name__": "ergana_check_input", "__file__": script}
    try:
        with open(script, encoding="utf-8") as handle:
            exec(compile(handle.read(), script, "exec"), scope)  # no __pycache__ in the plugin's folder
        return scope["judge_tokens"](path, session, agent)
    except Exception:  # noqa: BLE001  a figure never blocks a simulation
        return None


def main(tool):
    try:
        hook = json.loads(sys.stdin.buffer.read())  # UTF-8, whatever the machine's locale
    except ValueError:
        hook = None
    typed = hook.get("tool_input") if isinstance(hook, dict) else None
    if not isinstance(typed, dict):
        return deny("Ergana could not read this call: its input is not an object. Try again.")
    own = {name: hook.get(name) for name in ("session_id", "agent_id")}
    if hook.get("agent_type") != AGENT or not all(
        isinstance(value, str) and IDENTIFIER.fullmatch(value) for value in own.values()
    ):
        return deny(f"Ergana's {tool} is for a running {AGENT} subagent only.")
    new = {**own, "agent_type": AGENT, **{name: typed[name] for name in FIELDS[tool] if name in typed}}
    if tool == "record_simulation":
        tokens = judge_tokens(hook.get("transcript_path"), own["session_id"], own["agent_id"])
        if tokens is not None:
            new["tokens"] = tokens
    size = len(json.dumps(new, separators=(",", ":")).encode("utf-8"))
    if size > LIMIT_BYTES:
        return deny(f"This call would be {size} bytes, past the {LIMIT_BYTES} Ergana takes: send fewer cases in each call.")
    return answer(permissionDecision="allow", updatedInput=new)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
