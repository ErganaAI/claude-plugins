#!/bin/sh
# plugins/ergana/scripts/agent-seen.sh: a tool call of the session's own agent or of a subagent is heard at most once a
# minute (a stamp per agent), an agent_id inside the tool's input never poses as the hook's own; never a word:
#   sh tests/agent-seen.test.sh
set -u
here=$(cd "$(dirname "$0")/.." && pwd)
script="$here/plugins/ergana/scripts/agent-seen.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
failed=0
# No test reaches production: the hook's call goes to a closed local port.
export CLAUDE_PLUGIN_DATA="$tmp/data" ERGANA_AUTH_TEST=1 ERGANA_ORIGIN=http://127.0.0.1:9 HOME="$tmp"
expect() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: got '$2', want '$3'"; failed=1; fi; }
seen() { printf '%s' "$1" | sh "$script" 2>&1; }

out=$(seen '{"session_id":"s1","hook_event_name":"PostToolUse","tool_name":"Bash","tool_input":{"command":"x","agent_id":"posing"}}')
expect posing-quiet "$out" ""
expect posing-no-stamp "$(ls "$tmp/data/agents" 2>/dev/null)" ""

main='{"session_id":"s0","hook_event_name":"PostToolUse","tool_name":"Read","tool_input":{"file_path":"x"}}'
out=$(seen "$main")
expect main-quiet "$out" ""
expect main-stamp "$(ls "$tmp/data/agents")" "s0"
rm -rf "$tmp/data/agents"
seen '{"session_id":"s0","hook_event_name":"PostToolUse","tool_name":"Agent","tool_input":{"prompt":"x"}}' >/dev/null
expect waited-subagent-no-signal "$(ls "$tmp/data/agents" 2>/dev/null)" ""

out=$(seen '{"session_id":"s1","agent_id":"a6fef1ed3ba23feb1","agent_type":"general-purpose","hook_event_name":"PostToolUse","tool_name":"Bash","tool_input":{"command":"x"}}')
expect agent-quiet "$out" ""
expect agent-stamp "$(ls "$tmp/data/agents")" "s1.a6fef1ed3ba23feb1"

touch -t 200001010000 "$tmp/data/agents/s1.a6fef1ed3ba23feb1"
seen '{"session_id":"s1","agent_id":"a6fef1ed3ba23feb1","tool_input":{}}' >/dev/null
old=$(find "$tmp/data/agents/s1.a6fef1ed3ba23feb1" -mmin -1)
expect agent-stamp-renewed-after-a-minute "$old" "$tmp/data/agents/s1.a6fef1ed3ba23feb1"

out=$(seen '{"session_id":"s1","agent_id":"../../evil","tool_input":{}}')
expect bad-id-ignored "$(ls "$tmp/data/agents")" "s1.a6fef1ed3ba23feb1"
exit $failed
