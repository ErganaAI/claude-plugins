#!/bin/sh
# PostToolUse of check_done and record_check: when the server answers through, it names the
# fingerprint it cleared ("cleared": <64 hex>), and when that is the fingerprint this plugin sent
# with the call from the same checkout (sent/<session>.<checkout>.<tool>, ergana-tools.sh) it
# becomes that checkout's cleared one (cleared/<session>.<checkout>); stop.sh lets the stop through
# while the checkout is still exactly that. Per checkout (fingerprint.sh --key, from the hook's
# cwd): a check one of the session's agents runs in another checkout (a worktree nested in the
# session's, 2 Dec 2026) never replaces it, and a fingerprint names its checkout's path, so a
# checkout's file only ever holds one of its own fingerprints. Only the server's
# own field counts, never a "through" quoted in a verdict's free text (review R1). Claude Code's
# tool_response shape for an MCP tool is undocumented: the field is matched plain and
# JSON-escaped, with optional spaces after the colon. No jq.
# Files of start/, sent/, cleared/ and refused/ older than 30 days are removed.
# The check folders (check/<session>.<checkout>/, the code check-prepare.py prepared for the rules
# check) are deleted after a record_check that answers a recorded outcome ("outcome": pass or fail),
# never after a refusal or while pairs are left, and any older than a day is removed here too.
input=$(cat)
data=${CLAUDE_PLUGIN_DATA:-}
[ -n "$data" ] || exit 0
for d in start sent cleared refused; do
  find "$data/$d" -type f -mtime +30 -exec rm -f {} + 2>/dev/null
done
find "$data/check" -mindepth 1 -maxdepth 1 -type d -mmin +1440 -exec rm -rf {} + 2>/dev/null
session=$(printf '%s' "$input" | sed -n 's/.*[{,]"session_id"[[:space:]]*:[[:space:]]*"\([A-Za-z0-9_-]\{1,128\}\)".*/\1/p' | head -n 1)
tool=$(printf '%s' "$input" | sed -nE 's/.*[{,]"tool_name"[[:space:]]*:[[:space:]]*"mcp__plugin_ergana_ergana__(check_done|record_check)".*/\1/p' | head -n 1)
cwd=$(printf '%s' "$input" | sed -n 's/.*[{,]"cwd"[[:space:]]*:[[:space:]]*"\([^"\\]*\)".*/\1/p' | head -n 1)
[ -n "$session" ] && [ -n "$tool" ] && [ -n "$cwd" ] && cd "$cwd" 2>/dev/null || exit 0
checkout=$("$(cd "$(dirname "$0")" && pwd)/fingerprint.sh" --key .) && [ -n "$checkout" ] || exit 0
if [ "$tool" = record_check ] &&
  printf '%s' "$input" | grep -Eq '\\*"outcome\\*"[[:space:]]*:[[:space:]]*\\*"(pass|fail)\\*"'; then
  rm -rf "$data/check/$session.$checkout"
fi
sent=$(cat "$data/sent/$session.$checkout.$tool" 2>/dev/null)
printf '%s' "$sent" | LC_ALL=C grep -Eq '^[0-9a-f]{64}$' || exit 0
printf '%s' "$input" | grep -Eq '\\*"cleared\\*"[[:space:]]*:[[:space:]]*\\*"'"$sent"'\\*"' || exit 0
mkdir -p "$data/cleared" 2>/dev/null && printf '%s\n' "$sent" >"$data/cleared/$session.$checkout"
exit 0
