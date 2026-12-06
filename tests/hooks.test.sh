#!/bin/sh
# plugins/ergana/hooks/hooks.json: no mcp_tool hook; every call to Ergana is a command hook running
# ergana-hook.py with today's tool, fields, values and timeout; no hook sends the working folder, the only
# path any hook sends is before_edit's file_path (DR-0038.D1, DR-0059.D1):
#   sh tests/hooks.test.sh
here=$(cd "$(dirname "$0")/.." && pwd)
python3 - "$here/plugins/ergana/hooks/hooks.json" <<'PY'
import json, shlex, sys
allowed = {"agent_type", "file_path", "state", "name", "background_tasks", "questions", "event", "agent_id",
           "description", "background", "reason", "command"}
tools = {"before_edit", "session_state", "check_done", "session_agent", "subagent_stop"}
# today's calls: (event, matcher, tool) -> (tool, timeout, {field: literal, or a dotted path into the hook input})
expected = {
    ("PreToolUse", "Edit|Write|MultiEdit|NotebookEdit", "before_edit"): ("before_edit", 30, {"agent_type": ".agent_type", "agent_id": ".agent_id", "file_path": ".tool_input.file_path"}),
    ("PreToolUse", "AskUserQuestion", "session_state"): ("session_state", 10, {"state": "waiting", "questions": ".tool_input.questions"}),
    ("Stop", None, "check_done"): ("check_done", 30, {"background_tasks": ".background_tasks"}),
    ("PostToolUse", "AskUserQuestion", "session_state"): ("session_state", 10, {"state": "working"}),
    ("Notification", "permission_prompt", "session_state"): ("session_state", 10, {"state": "waiting", "agent_id": ".agent_id", "agent_type": ".agent_type"}),
    ("UserPromptSubmit", None, "session_state"): ("session_state", 10, {"state": "working", "name": ".session_title"}),
    # Every end, with Claude Code's reason (0.21.7): an exit or a logout with an empty checkout closes a change with no PR.
    ("SessionEnd", None, "session_state"): ("session_state", 10, {"state": "stopped", "reason": ".reason"}),
    # A session's subagents (0.19.17): never a prompt or a subagent's message, only its id, type and description.
    ("SubagentStart", None, "session_agent"): ("session_agent", 10, {"event": "start", "agent_id": ".agent_id", "agent_type": ".agent_type"}),
    # A subagent's finish is refused once while a branch it changed holds no change (0.20.0).
    ("SubagentStop", None, "subagent_stop"): ("subagent_stop", 30, {"agent_id": ".agent_id", "agent_type": ".agent_type"}),
    ("SubagentStop", None, "session_agent"): ("session_agent", 10, {"event": "stop", "agent_id": ".agent_id", "agent_type": ".agent_type"}),
    ("PostToolUse", "Agent", "session_agent"): ("session_agent", 10, {
        "event": "described", "agent_id": ".tool_response.agentId", "agent_type": ".tool_input.subagent_type",
        "description": ".tool_input.description", "background": ".tool_input.run_in_background"}),
    # A subagent stopped with TaskStop ends too (SubagentStop does not fire then); a stopped shell sends nothing.
    ("PostToolUse", "TaskStop", "session_agent"): ("session_agent", 10, {
        "?tool_response.task_type": "local_agent", "event": "stop", "agent_id": ".tool_response.task_id"}),
}
bad = []
found = {}
# A subagent's background processes, remembered as it starts them and named at its finish (0.21.3): local, synchronous.
gate = False
shells = {("PostToolUse", "Bash|Monitor", "started"), ("SubagentStop", None, "stop")}
for event, groups in json.load(open(sys.argv[1]))["hooks"].items():
    for g in groups:
        for h in g["hooks"]:
            if h["type"] == "command" and "shells.py" in h["command"]:
                key = (event, g.get("matcher"), h["command"].split()[-1])
                if key in shells and h.get("timeout") == 5 and not h.get("async"):
                    shells.discard(key)
                else:
                    bad.append(f"{event}: unexpected shells.py hook {h}")
                continue
            if h["type"] == "mcp_tool":
                bad.append(f"{event}: mcp_tool hook {h.get('tool')}")
                continue
            if "shell-gate.sh" in h["command"]:
                # a commit, a push or a pull request from the shell (0.22.0): a command hook beside check-readonly.sh
                if (event, g.get("matcher"), h.get("timeout"), h.get("async")) == ("PreToolUse", "Bash", 30, None) \
                        and h["command"] == '"${CLAUDE_PLUGIN_ROOT}"/scripts/shell-gate.sh':
                    gate = True
                else:
                    bad.append(f"{event}: unexpected shell-gate hook {h}")
                continue
            if "ergana-hook.py" not in h["command"]:
                continue
            argv = shlex.split(h["command"])
            if "cwd" in h["command"]:
                bad.append(f"{event}: cwd in {h['command']}")
            tool, timeout, pairs = argv[3], argv[4], argv[5:]
            if tool not in tools:
                bad.append(f"{event}: unknown tool {tool}")
            if str(h.get("timeout")) != timeout:
                bad.append(f"{event}/{tool}: argv timeout {timeout} != hook timeout {h.get('timeout')}")
            fields = dict(p.split("=", 1) for p in pairs)
            for k in fields:
                if k.lstrip("?").split(".")[0] not in allowed | {"tool_response"}:
                    bad.append(f"{event}/{tool}: field {k} not allowed")
            found[(event, g.get("matcher"), tool)] = (tool, h.get("timeout"), fields)
if shells:
    bad.append(f"shells.py hooks missing: {shells}")
if not gate:
    bad.append("the PreToolUse Bash shell-gate.sh hook (timeout 30) is missing")
# what shell-gate.sh sends on: today's tool, timeout and fields, the command among them (ergana-hook.py never sends it)
script = open(sys.argv[1].replace("hooks/hooks.json", "scripts/shell-gate.sh")).read()
lines = [l for l in script.split("\n") if "ergana-hook.py" in l and not l.startswith("#")]
want = "before_edit 30 agent_type=.agent_type agent_id=.agent_id command=.tool_input.command"
if len(lines) != 1 or not lines[0].endswith(want) or "python3 -I" not in lines[0]:
    bad.append(f"shell-gate.sh does not run ergana-hook.py {want}: {lines}")
if found != expected:
    bad.append(f"calls differ from today's:\n    found    {found}\n    expected {expected}")
if bad:
    print("FAIL hooks:", *bad, sep="\n  ")
    sys.exit(1)
print(f"ok   {len(found)} Ergana calls are command hooks with today's tool, fields, values and timeout, no cwd")
PY
[ $? -eq 0 ] || exit 1
# skills/login/SKILL.md: no question before the browser, login runs with no --workspace (DR-0040.D1)
skill="$here/plugins/ergana/skills/login/SKILL.md"
if grep -q AskUserQuestion "$skill" || ! grep -qF 'ergana-auth.py" login' "$skill"; then
  echo "FAIL login skill: AskUserQuestion present or bare login command missing"
  exit 1
fi
echo "ok   login skill asks nothing and runs login at once"
# I8: the connection is checked before the browser line, so a connected workspace hears only « déjà connecté »
c=$(grep -nF 'ergana-auth.py" connected' "$skill" | head -n 1 | cut -d: -f1)
b=$(grep -n 'browser opens' "$skill" | head -n 1 | cut -d: -f1)
if [ -z "$c" ] || [ -z "$b" ] || [ "$c" -ge "$b" ]; then
  echo "FAIL login skill: the connected check does not come before the browser sentence"
  exit 1
fi
echo "ok   login skill checks the connection before the browser sentence"
# shell-gate.sh: a command with no commit, push or pr create exits 0 at once, starting no subprocess (no python3, no git)
tmp=$(mktemp -d)
mkdir "$tmp/bin"
for tool in python3 git; do
  printf '#!/bin/sh\necho %s >>"%s/ran"\nexit 0\n' "$tool" "$tmp" >"$tmp/bin/$tool"
  chmod +x "$tmp/bin/$tool"
done
gate="$here/plugins/ergana/scripts/shell-gate.sh"
for cmd in 'ls -la' 'git status' 'echo hello' 'git diff --stat'; do
  printf '{"session_id":"s","cwd":"/x","tool_name":"Bash","tool_input":{"command":"%s"}}' "$cmd" | PATH="$tmp/bin:$PATH" sh "$gate"
  if [ $? -ne 0 ] || [ -e "$tmp/ran" ]; then
    echo "FAIL shell-gate: '$cmd' did not exit 0 at once with no subprocess"
    cat "$tmp/ran" 2>/dev/null
    rm -rf "$tmp"
    exit 1
  fi
done
# the words in the folder or the transcript's path, not in the command (a checkout named push-service): no python3
printf '{"session_id":"s","cwd":"/work/push-service","transcript_path":"/h/.claude/projects/-work-push-service/t.jsonl","tool_name":"Bash","tool_input":{"command":"ls"}}' | PATH="$tmp/bin:$PATH" sh "$gate"
if [ $? -ne 0 ] || [ "$(grep -c python3 "$tmp/ran" 2>/dev/null)" != 0 ] && [ -e "$tmp/ran" ]; then
  echo "FAIL shell-gate: a folder named push-service sent 'ls' to ergana-hook.py"
  rm -rf "$tmp"
  exit 1
fi
echo "ok   shell-gate.sh exits 0 at once, with no python3 or git, for a command with no commit, push or pr create"
for cmd in 'git commit -m x' 'git -C d push' 'cd d && gh pr create --head b'; do
  rm -f "$tmp/ran"
  printf '{"session_id":"s","cwd":"/x","tool_name":"Bash","tool_input":{"command":"%s"}}' "$cmd" | PATH="$tmp/bin:$PATH" sh "$gate"
  if [ "$(cat "$tmp/ran" 2>/dev/null)" != python3 ]; then
    echo "FAIL shell-gate: '$cmd' did not reach ergana-hook.py"
    rm -rf "$tmp"
    exit 1
  fi
done
rm -rf "$tmp"
echo "ok   shell-gate.sh hands a commit, a push and a pull request to ergana-hook.py"
