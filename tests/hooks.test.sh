#!/bin/sh
# plugins/ergana/hooks/hooks.json: no mcp_tool hook; every call to Ergana is a command hook running
# ergana-hook.py with today's tool, fields, values and timeout; no hook sends the working folder, the only
# path any hook sends is before_edit's file_path (DR-0038.D1, DR-0059.D1):
#   sh tests/hooks.test.sh
here=$(cd "$(dirname "$0")/.." && pwd)
python3 - "$here/plugins/ergana/hooks/hooks.json" <<'PY'
import json, shlex, sys
allowed = {"agent_type", "file_path", "state", "name", "background_tasks", "questions", "event", "agent_id",
           "description", "background", "reason", "command", "compacted", "quota_resets_at"}
tools = {"before_edit", "session_state", "check_done", "session_agent", "subagent_stop"}
# today's calls: (event, matcher, tool) -> (tool, timeout, {field: literal, or a dotted path into the hook input})
expected = {
    ("PreToolUse", "Edit|Write|MultiEdit|NotebookEdit", "before_edit"): ("before_edit", 30, {"agent_type": ".agent_type", "agent_id": ".agent_id", "file_path": ".tool_input.file_path"}),
    ("SessionStart", "compact", "session_state"): ("session_state", 10, {"state": "working", "compacted": "true"}),
    ("PreToolUse", "AskUserQuestion", "session_state"): ("session_state", 10, {"state": "waiting", "questions": ".tool_input.questions"}),
    ("Stop", None, "check_done"): ("check_done", 30, {"background_tasks": ".background_tasks"}),
    ("PostToolUse", "AskUserQuestion", "session_state"): ("session_state", 10, {"state": "working"}),
    ("Notification", "permission_prompt", "session_state"): ("session_state", 10, {"state": "waiting", "agent_id": ".agent_id", "agent_type": ".agent_type"}),
    ("UserPromptSubmit", None, "session_state"): ("session_state", 10, {"state": "working", "name": ".session_title"}),
    # Every end, with Claude Code's reason (0.21.7): an exit or a logout with an empty checkout closes a change with no PR.
    ("StopFailure", "rate_limit", "session_state"): ("session_state", 10, {"state": "stopped", "quota_resets_at": "@transcript"}),
    ("SessionEnd", None, "session_state"): ("session_state", 10, {"state": "stopped", "reason": ".reason"}),
    # A session's subagents (0.19.17): never a prompt or a subagent's message, only its id, type and description.
    ("SubagentStart", None, "session_agent"): ("session_agent", 10, {"event": "start", "agent_id": ".agent_id", "agent_type": ".agent_type"}),
    # A subagent's finish is refused once while a branch it changed holds no change (0.20.0).
    ("SubagentStop", None, "subagent_stop"): ("subagent_stop", 30, {"agent_id": ".agent_id", "agent_type": ".agent_type"}),
    ("SubagentStop", None, "session_agent"): ("session_agent", 30, {"event": "stop", "agent_id": ".agent_id", "agent_type": ".agent_type"}),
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
                # a commit, a push or a pull request from the shell (0.23.0): a command hook beside check-readonly.sh
                if (event, g.get("matcher"), h.get("timeout"), h.get("async")) == ("PreToolUse", "Bash", 90, None) \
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
want = "before_edit 90 agent_type=.agent_type agent_id=.agent_id command=.tool_input.command"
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
# The check tools (0.22.0, N6): the general Ergana entry leaves begin_check and record_check to their own
# entry, which waits 60 seconds for the plugin to prepare the change and blocks on a failure (with the two
# simulation tools, whose caller must never be the one an agent typed); each Ergana tool
# is matched by exactly one ergana-tools.sh entry; the code the check agent reads is the plugin's.
python3 - "$here/plugins/ergana/hooks/hooks.json" "$here/plugins/ergana/agents/check.md" "$here/plugins/ergana/agents/simulate.md" <<'PY'
import json, re, sys
hooks = json.load(open(sys.argv[1]))["hooks"]
tools = ["begin_check", "record_check", "check_done", "before_edit", "session_state", "session_agent", "subagent_stop",
         "report_step", "next_step", "record_step", "report", "open_change", "report_change", "abandon_change", "get_messages",
         "find_decisions", "get_rules_in_scope", "record_decision", "list_sessions", "begin_check_x", "record_checks",
         "begin_simulation", "record_simulation", "begin_simulation_x",
         "begin_review", "record_review", "review_guide",
         "session_process", "report_session_tokens"]
entries = [g for g in hooks["PreToolUse"] if any("ergana-tools.sh" in h["command"] for h in g["hooks"])]
bad = []
for tool in tools:
    name = "mcp__plugin_ergana_ergana__" + tool
    # Claude Code's matcher: a regular expression, tried on the whole name or searched in it
    for how in (re.search, re.fullmatch):
        hit = [g["matcher"] for g in entries if how(g["matcher"], name)]
        want = 1
        if len(hit) != want:
            bad.append(f"{tool} ({how.__name__}): {len(hit)} ergana-tools.sh entries match: {hit}")
# A Claude.ai connector's copy of the tools ergana-tools.sh prepares has one entry of its own, which refuses it
# (0.25.7), when the connector's name holds Ergana; its other tools, another service's connector (whose tools may
# share a name), another server's and a longer name reach none.
copies = [g for g in entries if re.search(g["matcher"], "mcp__claude_ai_Ergana__report_step")]
prepared = ["begin_check", "record_check", "check_done", "before_edit", "session_state", "session_agent",
            "subagent_stop", "report_pack_checks", "report_pack_tools", "answer_pack_install", "report_step", "next_step",
            "record_step", "report", "open_change", "report_change", "abandon_change", "get_messages", "session_process",
            "report_repo_checks", "report_repo_setup", "answer_repo_checks", "begin_simulation", "record_simulation",
            "begin_review", "record_review",
            "report_session_tokens"]
if len(copies) != 1:
    bad.append(f"the connector's copies: {len(copies)} entries")
elif not copies[0]["hooks"][0]["command"].endswith("/scripts/ergana-tools.sh connector"):
    bad.append("the connector's entry does not tell ergana-tools.sh so")
else:
    for server in ["claude_ai_Ergana", "claude_ai_Ergana_AI", "claude_ai_My_ergana", "claude_ai_ERGANA-prod"]:
        for tool in prepared:
            if [g for g in entries if re.search(g["matcher"], f"mcp__{server}__{tool}")] != copies:
                bad.append(f"mcp__{server}__{tool} does not reach the connector's entry alone")
    # every tool of such a connector, not a list: what it records would be tied to no session
    for tool in ["record_idea", "record_decision", "find_decisions", "a_tool_of_tomorrow"]:
        if [g for g in entries if re.search(g["matcher"], f"mcp__claude_ai_Ergana__{tool}")] != copies:
            bad.append(f"mcp__claude_ai_Ergana__{tool} does not reach the connector's entry alone")
        if copies[0] in [g for g in entries if re.search(g["matcher"], f"mcp__plugin_ergana_ergana__{tool}")]:
            bad.append(f"the plugin's own {tool} reaches the connector's entry")
    for name in ["mcp__claude_ai_Gmail__send_message", "mcp__plugin_other_ergana__report_step",
                 "mcp__claude_ai_Intercom__get_messages", "mcp__claude_ai_Linear__next_step",
                 "mcp__claude_ai_x-1__check_done"]:
        hit = [g["matcher"] for g in entries if re.search(g["matcher"], name)]
        if hit:
            bad.append(f"{name} reaches ergana-tools.sh: {hit}")
    entries = [g for g in entries if g is not copies[0]]
checks = [g for g in entries if re.search(g["matcher"], "mcp__plugin_ergana_ergana__begin_check")]
if len(checks) != 1 or not all(re.search(checks[0]["matcher"], "mcp__plugin_ergana_ergana__" + t)
                               for t in ("record_check", "begin_simulation", "record_simulation",
                                         "begin_review", "record_review")):
    bad.append("the check tools and the simulation tools do not share one entry")
else:
    hook = checks[0]["hooks"][0]
    if hook.get("timeout") != 60 or hook.get("onFailure") != "block" or hook.get("type") != "command":
        bad.append(f"the check tools' entry is not a 60-second blocking command hook: {hook}")
general = [g for g in entries if g is not checks[0]]
if len(general) != 1 or general[0]["hooks"][0].get("timeout") != 10:
    bad.append(f"the general entry changed: {general}")
post = [g for g in hooks["PostToolUse"] if "check-work.py" in json.dumps(g)]
if len(post) != 1 or post[0]["matcher"] != "mcp__plugin_ergana_ergana__begin_check" or any(
        re.search(g.get("matcher", "^$"), "mcp__plugin_ergana_ergana__begin_check") and "cleared.sh" in json.dumps(g)
        for g in hooks["PostToolUse"]):
    bad.append(f"check-work.py is not begin_check's own PostToolUse hook: {post}")
reads = [g for g in hooks["PreToolUse"] if g.get("matcher") == "Read"]
if len(reads) != 1 or "check-read.sh" not in reads[0]["hooks"][0]["command"]:
    bad.append(f"no Read hook for the check agent: {reads}")
gates = [g for g in hooks["PreToolUse"] if "review-gate.sh" in json.dumps(g)]
reached = {t for t in ("Read", "Grep", "Glob", "Bash", "Agent", "SendMessage", "Edit", "Write", "BashOutput") for g in gates
           if re.search(g["matcher"], t)}
if len(gates) != 1 or reached != {"Read", "Edit", "Write", "Grep", "Glob", "Bash", "Agent", "SendMessage"}:
    bad.append(f"the Reviewer's limits are not on its tools, its start and its messages: {gates}")
handed = [g for g in hooks["PostToolUse"] if "review-input.py answered" in json.dumps(g)]
if len(handed) != 1 or not all(re.search(handed[0]["matcher"], "mcp__plugin_ergana_ergana__" + t)
                               for t in ("begin_review", "record_review")):
    bad.append(f"the Reviewer is not handed the code: {handed}")
agent = open(sys.argv[2]).read()
tools_line = re.search(r"^tools: (.*)$", agent, re.M).group(1)
if tools_line != "Read, mcp__plugin_ergana_ergana__begin_check, mcp__plugin_ergana_ergana__record_check":
    bad.append(f"the check agent's tools are not Read and the two check tools: {tools_line}")
simulate = re.search(r"^tools: (.*)$", open(sys.argv[3]).read(), re.M).group(1)
if simulate != "mcp__plugin_ergana_ergana__begin_simulation, mcp__plugin_ergana_ergana__record_simulation":
    bad.append(f"the simulation agent has more than its two tools: {simulate}")
if bad:
    print("FAIL check hooks:", *bad, sep="\n  ")
    sys.exit(1)
print("ok   one ergana-tools.sh entry per tool; the check tools' own is a 60-second blocking hook; check-work.py on begin_check; the check agent has Read and the two check tools only, the simulation agent its two tools only; a connector's copy of a prepared tool has its own entry")
PY
[ $? -eq 0 ] || exit 1
# check-read.sh: the check agent reads only the prepared code of this session's check folders
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
data="$tmp/data"
mkdir -p "$data/check/s1.111" "$data/check/s2.222" "$tmp/elsewhere"
printf 'code\n' >"$data/check/s1.111/work.md"
printf 'code\n' >"$data/check/s1.111/abc.diff"
printf 'code\n' >"$data/check/s1.111/existing.md"
printf 'code\n' >"$data/check/s1.111/nonce"
printf 'code\n' >"$data/check/s2.222/work.md"
printf 'secret\n' >"$tmp/elsewhere/secret.txt"
ln -s "$tmp/elsewhere/secret.txt" "$data/check/s1.111/link.md"
ln -s "$tmp/elsewhere" "$data/check/s1.111/linkdir"
read_hook() { # <agent_type> <file_path> [session]
  printf '{"session_id":"%s","cwd":"%s","agent_type":"%s","tool_name":"Read","tool_input":{"file_path":"%s"}}' \
    "${3:-s1}" "$tmp" "$1" "$2" | CLAUDE_PLUGIN_DATA="$data" sh "$here/plugins/ergana/scripts/check-read.sh"
}
failed=0
want() { # <name> <output> <allow|deny|silent>
  case $3 in
    allow) case $2 in *'"permissionDecision":"allow"'*) echo "ok   $1"; return ;; esac ;;
    deny) case $2 in *'"permissionDecision":"deny"'*) echo "ok   $1"; return ;; esac ;;
    silent) [ -z "$2" ] && { echo "ok   $1"; return; } ;;
  esac
  echo "FAIL $1: got '$2', want $3"; failed=1
}
want read-work-md-allowed "$(read_hook ergana:check "$data/check/s1.111/work.md")" allow
want read-existing-md-allowed "$(read_hook ergana:check "$data/check/s1.111/existing.md")" allow
want read-nonce-denied "$(read_hook ergana:check "$data/check/s1.111/nonce")" deny
want read-prepared-diff-denied "$(read_hook ergana:check "$data/check/s1.111/abc.diff")" deny
want read-other-session-denied "$(read_hook ergana:check "$data/check/s2.222/work.md")" deny
want read-elsewhere-denied "$(read_hook ergana:check "$tmp/elsewhere/secret.txt")" deny
want read-etc-passwd-denied "$(read_hook ergana:check /etc/passwd)" deny
want read-dotdot-denied "$(read_hook ergana:check "$data/check/s1.111/../../../elsewhere/secret.txt")" deny
want read-dotdot-into-other-session-denied "$(read_hook ergana:check "$data/check/s1.111/../s2.222/work.md")" deny
want read-symlink-out-denied "$(read_hook ergana:check "$data/check/s1.111/link.md")" deny
want read-symlinked-folder-denied "$(read_hook ergana:check "$data/check/s1.111/linkdir/secret.txt")" deny
want read-folder-itself-denied "$(read_hook ergana:check "$data/check/s1.111")" deny
want read-missing-denied "$(read_hook ergana:check "$data/check/s1.111/nope.md")" deny
want read-the-check-root-denied "$(read_hook ergana:check "$data/check")" deny
want read-relative-denied "$(read_hook ergana:check "work.md")" deny
want read-session-prefix-not-enough "$(read_hook ergana:check "$data/check/s1.111/work.md" s)" deny
want read-no-path-denied "$(printf '{"session_id":"s1","agent_type":"ergana:check","tool_input":{}}' | CLAUDE_PLUGIN_DATA="$data" sh "$here/plugins/ergana/scripts/check-read.sh")" deny
want read-other-agents-untouched "$(read_hook general-purpose /etc/passwd)" silent
want read-main-conversation-untouched "$(read_hook "" /etc/passwd)" silent
want read-garbage-input-silent "$(printf 'nope' | CLAUDE_PLUGIN_DATA="$data" sh "$here/plugins/ergana/scripts/check-read.sh")" silent
# The listener's hook lasts: Claude Code ends an asyncRewake hook after 600 s when it names no timeout, and an
# idle session could then not be woken; its timer holds at most 2^31 ms.
python3 - "$here/plugins/ergana/hooks/hooks.json" <<'PY'
import json, sys
found = [h for g in json.load(open(sys.argv[1]))["hooks"]["Stop"] for h in g["hooks"] if h["command"].endswith("/inbox.sh")]
if len(found) != 1 or not found[0].get("asyncRewake") or not 7 * 86400 <= found[0].get("timeout", 0) < 2**31 / 1000:
    sys.exit("FAIL the listener's Stop hook needs asyncRewake and a timeout of a week to 24 days")
print("ok   the listener's hook lasts more than a week")
PY
[ $? -eq 0 ] || failed=1
# The proof that a session ended (session-proof.py): its start is async (it may wait 130 s for a recent answer) and
# never runs on compact (the same Claude), the end deletes the session's record, the listener re-sends it.
python3 - "$here/plugins/ergana/hooks/hooks.json" "$here/plugins/ergana/scripts/inbox.sh" <<'PY'
import json, re, sys
hooks = json.load(open(sys.argv[1]))["hooks"]
start = [(g, h) for g in hooks["SessionStart"] for h in g["hooks"] if h["command"].endswith("/session-proof.sh")]
bad = []
if len(start) != 1:
    bad.append(f"{len(start)} session-proof.sh hooks")
else:
    g, h = start[0]
    m = g.get("matcher", "")
    if not h.get("async") or h.get("timeout") != 200 or [s for s in ("startup", "resume", "clear", "compact")
                                                          if re.fullmatch(m, s)] != ["startup", "resume", "clear"]:
        bad.append(f"session-proof.sh: async, 200 s, startup|resume|clear only: {g}")
    # its worst case (lookups, two calls and the wait after a `recent` answer) and 15 s for the shell part fit (#258)
    import os, runpy
    worst = runpy.run_path(os.path.join(os.path.dirname(sys.argv[2]), "session-proof.py"))["WORST"]
    if worst + 15 >= h["timeout"]:
        bad.append(f"session-proof.py's worst case {worst} s and 15 s for the shell reach the hook's {h['timeout']} s")
end = [h for g in hooks["SessionEnd"] for h in g["hooks"] if "session-proof.py" in h["command"]]
if len(end) != 1 or not end[0]["command"].endswith("/session-proof.py end"):
    bad.append(f"SessionEnd: session-proof.py end: {end}")
if not re.search(r'session-proof\.py" resend >/dev/null 2>&1 &', open(sys.argv[2]).read()):
    bad.append("inbox.sh does not re-send the session's process in the background")
if bad:
    sys.exit("FAIL " + "; ".join(bad))
print("ok   the proof's hooks: async start, end, re-send at the end of a turn")
PY
[ $? -eq 0 ] || failed=1
# The tokens' count (session-tokens.py): each of the three hooks, run as Claude Code runs it, returns while the process it
# started still waits for Ergana's answer, and that process ends its work once the hook's own processes are killed.
(cd "$here/tests" && python3 - "$here/plugins/ergana") <<'PY'
import json, os, re, shutil, signal, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler
sys.dont_write_bytecode = True
sys.path.insert(0, os.getcwd())
import loopback
hooks = json.load(open(os.path.join(sys.argv[1], "hooks", "hooks.json")))["hooks"]
found = {(event, g.get("matcher")): h for event, groups in hooks.items() for g in groups for h in g["hooks"]
         if "session-tokens.py" in h["command"]}
run = 'python3 -I "${CLAUDE_PLUGIN_ROOT}"/scripts/session-tokens.py %s --detached'
START = "^(startup|resume|clear|fork)$"
bad = []
if {k: (h["command"], h.get("timeout"), h.get("async")) for k, h in found.items()} != {
        ("SessionStart", START): (run % "start", 5, None), ("Stop", None): (run % "count", 5, None),
        ("SessionEnd", None): (run % "count", 5, None)}:
    bad.append(f"the three hooks: {found}")
if [s for s in ("startup", "resume", "clear", "fork", "compact") if re.search(START, s)] != ["startup", "resume", "clear", "fork"]:
    bad.append("SessionStart: every start but a compaction")
tmp = os.path.realpath(tempfile.mkdtemp())
root = os.path.join(tmp, "plugin")  # a name of its own in the process list
os.symlink(sys.argv[1], root)
asked, answer, sent = threading.Event(), threading.Event(), []


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if body["method"] == "tools/list":
            result = {"tools": [{"name": "report_session_tokens", "inputSchema": {"properties": {"minutes": {}}}}]}
        else:
            asked.set()
            answer.wait(12)
            sent.append(body["params"]["arguments"]["minutes"])
            result = {"content": [], "structuredContent": {"ok": True, "stored": True}}
        data = json.dumps({"jsonrpc": "2.0", "id": 1, "result": result}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


httpd = loopback.Server(("127.0.0.1", 0), H)
httpd.daemon_threads = True
threading.Thread(target=httpd.serve_forever, daemon=True).start()
origin = "http://127.0.0.1:%d" % httpd.server_address[1]


def processes():
    out = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True).stdout
    return [line for line in out.splitlines() if root + "/scripts/session-tokens.py" in line]


for (event, _), h in sorted(found.items(), key=str):
    top = tempfile.mkdtemp(dir=tmp)
    repo, home, projects = (os.path.join(top, n) for n in ("repo", "home", "projects/-a"))
    cfg = os.path.join(home, ".config", "ergana", origin.split("//")[1].replace(":", "_"))
    for folder in (repo, cfg, projects):
        os.makedirs(folder, mode=0o700)
    subprocess.run(["git", "init", "-q", repo], check=True)
    open(os.path.join(repo, ".ergana"), "w").write("workspace = acme\n")
    json.dump({"access": "T", "refresh": "R", "expires_at": int(time.time()) + 3600, "origin": origin},
              open(os.path.join(cfg, "acme"), "w"))
    when = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(time.time() - 600))
    transcript = os.path.join(projects, "s1.jsonl")
    open(transcript, "w").write(json.dumps({"type": "assistant", "sessionId": "s1", "timestamp": when,
                                            "message": {"id": "m1", "usage": {"output_tokens": 5}}}) + "\n")
    env = {"PATH": os.environ["PATH"], "HOME": home, "ERGANA_AUTH_TEST": "1", "ERGANA_AUTH_KEYCHAIN": "0", "ERGANA_ORIGIN": origin,
           "CLAUDE_PLUGIN_ROOT": root, "CLAUDE_PLUGIN_DATA": os.path.join(top, "data"), "CLAUDE_PROJECT_DIR": repo}
    asked.clear(), answer.clear(), sent.clear()
    given = json.dumps({"session_id": "s1", "transcript_path": transcript, "cwd": repo, "hook_event_name": event})
    began = time.monotonic()
    p = subprocess.Popen(["sh", "-c", h["command"]], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, env=env, start_new_session=True)
    out = p.communicate(given, timeout=60)  # returns once its output is closed too, as Claude Code waits
    took = time.monotonic() - began
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    if p.returncode or out != ("", ""):
        bad.append(f"{event}: exit {p.returncode}, {out}")
    if not asked.wait(30) or not processes():
        bad.append(f"{event}: the process does not outlive its hook")
    if sent:
        bad.append(f"{event}: the hook waited for the answer")
    answer.set()
    until = time.monotonic() + 60
    while processes() and time.monotonic() < until:
        time.sleep(0.1)
    if processes() or [len(m) for m in sent] != [0, 1]:
        bad.append(f"{event}: not sent to the end: {sent}, {processes()}")
    print(f"     {event}: the hook returned after {took * 1000:.0f} ms")
shutil.rmtree(tmp, ignore_errors=True)
if bad:
    sys.exit("FAIL " + "; ".join(bad))
print("ok   the tokens' three hooks return while the count goes on, and it outlives them")
PY
[ $? -eq 0 ] || failed=1
# ergana-tools.sh fills a session_id the agent left out, for the tools that require one only: the server refuses
# a field a tool does not take, and auto mode a call a hook changed for nothing.
tmp=$(mktemp -d)
filled() {
  printf '{"session_id":"s1","cwd":"/x","tool_name":"mcp__plugin_ergana_ergana__%s","tool_input":%s}' "$1" "$2" |
    HOME="$tmp" CLAUDE_PLUGIN_DATA="$tmp/data" sh "$here/plugins/ergana/scripts/ergana-tools.sh"
}
sent() { printf '{"hookSpecificOutput":{"hookEventName":"PreToolUse","updatedInput":%s}}' "$1"; }
fill() {
  got=$(filled "$2" "$3")
  if [ "$got" = "$4" ]; then echo "ok   $1"; else echo "FAIL $1: got '$got', want '$4'"; failed=1; fi
}
fill session-id-filled record_idea '{"title":"t"}' "$(sent '{"session_id":"s1","title":"t"}')"
fill session-id-filled-repo-checks answer_repo_checks '{"answer":"yes"}' "$(sent '{"session_id":"s1","answer":"yes"}')"
fill session-id-filled-empty-input list_people '{}' "$(sent '{"session_id":"s1"}')"
fill session-id-filled-cwd-dropped record_decision '{"cwd":"/a","title":"t"}' "$(sent '{"session_id":"s1","title":"t"}')"
# A session_id inside the agent's own data is not the call's: it is kept, and the call gets its own.
fill session-id-nested-kept send_widget_figures '{"name":"w","figures":{"session_id":"s1","rows":[{"session_id":"z"}]}}' \
  "$(sent '{"session_id":"s1","name":"w","figures":{"session_id":"s1","rows":[{"session_id":"z"}]}}')"
fill session-id-nested-not-added find_decisions '{"q":{"session_id":"z"}}' ''
for t in add_decision_guide set_enforced find_decisions get_decision get_rules_in_scope trace_decision; do
  fill "session-id-not-added-$t" "$t" '{"ref":"DR-1"}' ''
done
rm -rf "$tmp"
[ $failed -eq 0 ]
