#!/bin/sh
# PreToolUse of Read: Ergana's check agent (ergana:check) reads only the code the plugin prepared for
# it, in this session's check folders ($CLAUDE_PLUGIN_DATA/check/<session>.<checkout>/): work.md and
# existing.md are allowed without a prompt, any other path is denied (V9, C5), the nonce's file too. The
# path is resolved first (.., symlinks), so no path outside the folders passes. Other agents' reads
# pass untouched: this hook gives them no opinion.
input=$(cat)
printf '%s' "$input" | grep -Eq '"agent_type"[[:space:]]*:[[:space:]]*"ergana:check"' || exit 0
if ! command -v python3 >/dev/null 2>&1; then
  printf '%s\n' '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"Ergana check agent: python3 is missing, so no file can be read."}}'
  exit 0
fi
printf '%s' "$input" | python3 -I -c '
import json, os, re, sys

try:
    hook = json.load(sys.stdin)
except ValueError:
    sys.exit(0)
if hook.get("agent_type") != "ergana:check":
    sys.exit(0)


def answer(decision, reason):
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse",
          "permissionDecision": decision, "permissionDecisionReason": reason}},
          separators=(",", ":")))
    sys.exit(0)


deny = lambda: answer("deny", "Ergana check agent: read only the prepared code Ergana names, in this "
                      "session check folder; no other file.")
tool_input = hook.get("tool_input")
path = tool_input.get("file_path") if isinstance(tool_input, dict) else None
session = hook.get("session_id")
data = os.environ.get("CLAUDE_PLUGIN_DATA", "")
if not (isinstance(path, str) and path and isinstance(session, str)
        and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", session) and data):
    deny()
cwd = hook.get("cwd") if isinstance(hook.get("cwd"), str) else "/"
real = os.path.realpath(os.path.join(cwd, path))
root = os.path.realpath(os.path.join(data, "check"))
parts = os.path.relpath(real, root).split(os.sep) if real.startswith(root + os.sep) else []
if (len(parts) == 2 and parts[0].startswith(session + ".") and parts[1] in ("work.md", "existing.md")
        and os.path.isfile(real)):
    answer("allow", "Ergana check agent: its prepared code.")
deny()
'
