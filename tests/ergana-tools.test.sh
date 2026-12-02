#!/bin/sh
# plugins/ergana/scripts/ergana-tools.sh: the fingerprints kept for cleared.sh, record_check denied
# when the repository moved since begin_check, and check_done's origin flag:
#   sh tests/ergana-tools.test.sh
set -u
here=$(cd "$(dirname "$0")/.." && pwd)
script="$here/plugins/ergana/scripts/ergana-tools.sh"
fp="$here/plugins/ergana/scripts/fingerprint.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
failed=0
export GIT_CONFIG_GLOBAL=/dev/null GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@t GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@t
export CLAUDE_PLUGIN_DATA="$tmp/data"
repo="$tmp/repo"
git init -q "$repo" && git -C "$repo" commit -q --allow-empty -m init
mkdir -p "$tmp/data"

# call <tool> [agent_type] [cwd]
call() {
  printf '{"session_id":"s1","cwd":"%s","agent_type":"%s","tool_name":"mcp__plugin_ergana_ergana__%s","tool_input":{"x":"y"}}' \
    "${3:-$repo}" "${2-ergana:check}" "$1" | sh "$script"
}
expect() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: got '$2', want '$3'"; failed=1; fi; }
has() { case $2 in *"$3"*) echo "ok   $1" ;; *) echo "FAIL $1: '$2' lacks '$3'"; failed=1 ;; esac; }

sum=$("$fp" "$repo")
key=$("$fp" --key "$repo")
call begin_check >/dev/null
expect begin-writes-sent "$(cat "$tmp/data/sent/s1.$key.begin_check")" "$sum"
has record-same "$(call record_check)" '"updatedInput"'
expect record-writes-sent "$(cat "$tmp/data/sent/s1.$key.record_check")" "$sum"
echo changed >"$repo/new"
has record-moved "$(call record_check)" 'The repository changed while the check ran: call begin_check again and judge the new diff.'
has record-moved-denied "$(call record_check)" '"permissionDecision":"deny"'
call begin_check >/dev/null
has record-after-new-begin "$(call record_check)" '"updatedInput"'
# A check another agent of the session runs meanwhile in another checkout (a worktree nested in
# this one, 2 Dec 2026) keeps its own fingerprints: this checkout's check is not denied.
printf '.claude/worktrees/\n' >>"$repo/.git/info/exclude"
nested="$repo/.claude/worktrees/agent-x"
git -C "$repo" worktree add -q -b agent-x "$nested" && echo n >"$nested/n"
call begin_check >/dev/null
call begin_check ergana:check "$nested" >/dev/null
expect nested-begin-writes-its-own "$(cat "$tmp/data/sent/s1.$("$fp" --key "$nested").begin_check")" "$("$fp" "$nested")"
has record-while-a-nested-check-runs "$(call record_check)" '"updatedInput"'
rm -f "$repo/new"

has origin-false "$(call check_done "")" '"origin":false'
git -C "$repo" remote add origin https://example.com/r.git
has origin-true "$(call check_done "")" '"origin":true'
expect check-done-writes-sent "$(cat "$tmp/data/sent/s1.$key.check_done")" "$("$fp" "$repo")"

# report_step and get_messages carry the session's relay key from inbox/s1.key, and only they do; the agent's
# own relay_key is dropped; a malformed key file is replaced by a good one.
KEY=abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQ
mkdir -p "$tmp/data/inbox"
step() { printf '{"session_id":"s1","cwd":"%s","tool_name":"mcp__plugin_ergana_ergana__%s","tool_input":%s}' "$repo" "$1" "$2" | sh "$script"; }
hasnt() { case $2 in *"$3"*) echo "FAIL $1: '$2' holds '$3'"; failed=1 ;; *) echo "ok   $1" ;; esac; }
printf '%s\n' "$KEY" >"$tmp/data/inbox/s1.key"
has relay-added "$(step report_step '{"session_id":"x","task":"t"}')" '{"session_id":"s1","relay_key":"'"$KEY"'","task":"t"}'
has relay-agent-key-replaced "$(step report_step '{"session_id":"x","relay_key":"evil","task":"t"}')" '{"session_id":"s1","relay_key":"'"$KEY"'","task":"t"}'
hasnt relay-agent-key-gone "$(step report_step '{"session_id":"x","task":"t","relay_key":"evil"}')" evil
has relay-get-messages "$(step get_messages '{"session_id":"x","wait_seconds":0}')" '{"session_id":"s1","relay_key":"'"$KEY"'","wait_seconds":0}'
has relay-get-messages-agent-key-replaced "$(step get_messages '{"relay_key":"evil","session_id":"x"}')" '{"session_id":"s1","relay_key":"'"$KEY"'"}'
hasnt relay-get-messages-agent-key-gone "$(step get_messages '{"session_id":"x","relay_key":"evil"}')" evil
hasnt relay-other-tool "$(step list_sessions '{"session_id":"x"}')" relay_key
hasnt relay-no-session-tool "$(step find_decisions '{"repository":"r","cwd":"/a"}')" relay_key
hasnt relay-not-check-done "$(call check_done "")" relay_key
printf 'short\n' >"$tmp/data/inbox/s1.key"
has relay-malformed-replaced "$(step report_step '{"session_id":"x","task":"t"}')" '"relay_key":"'
printf '%s' "$(cat "$tmp/data/inbox/s1.key")" | LC_ALL=C grep -Eq '^[A-Za-z0-9_-]{43}$' && echo "ok   relay-malformed-file-fixed" || { echo "FAIL relay-malformed-file-fixed"; failed=1; }
# A report_step with no key file makes it: 43 base64url characters, mode 0600, in the call, never on stderr; an
# existing key is kept.
rm -f "$tmp/data/inbox/s1.key"
out=$(step report_step '{"session_id":"x","task":"t"}' 2>"$tmp/err")
made=$(cat "$tmp/data/inbox/s1.key" 2>/dev/null)
printf '%s' "$made" | LC_ALL=C grep -Eq '^[A-Za-z0-9_-]{43}$' && echo "ok   relay-created" || { echo "FAIL relay-created: '$made'"; failed=1; }
has relay-created-in-call "$out" '{"session_id":"s1","relay_key":"'"$made"'","task":"t"}'
case $(ls -l "$tmp/data/inbox/s1.key" 2>/dev/null) in -rw-------*) echo "ok   relay-created-0600" ;; *) echo "FAIL relay-created-0600"; failed=1 ;; esac
hasnt relay-created-quiet "$(cat "$tmp/err")" "$made"
out=$(step report_step '{"session_id":"x","task":"t"}')
expect relay-kept "$(cat "$tmp/data/inbox/s1.key")" "$made"
has relay-kept-in-call "$out" '"relay_key":"'"$made"'"'
# Any Ergana tool call makes a missing key (a session that started before the key existed): a tool that
# does not carry it, one with no session_id, then get_messages, which sends the key the file keeps.
for t in list_sessions find_decisions; do
  rm -f "$tmp/data/inbox/s1.key"
  case $t in
    list_sessions) out=$(step "$t" '{"session_id":"x","cwd":"/a"}' 2>"$tmp/err") ;;
    *) out=$(step "$t" '{"repository":"r","cwd":"/a"}' 2>"$tmp/err") ;;
  esac
  made=$(cat "$tmp/data/inbox/s1.key" 2>/dev/null)
  printf '%s' "$made" | LC_ALL=C grep -Eq '^[A-Za-z0-9_-]{43}$' && echo "ok   relay-created-on-$t" || { echo "FAIL relay-created-on-$t: '$made'"; failed=1; }
  case $(ls -l "$tmp/data/inbox/s1.key" 2>/dev/null) in -rw-------*) echo "ok   relay-created-on-$t-0600" ;; *) echo "FAIL relay-created-on-$t-0600"; failed=1 ;; esac
  hasnt relay-created-on-$t-not-sent "$out" "$made"
  hasnt relay-created-on-$t-quiet "$(cat "$tmp/err")" "$made"
done
rm -f "$tmp/data/inbox/s1.key"
out=$(step get_messages '{"session_id":"x"}')
made=$(cat "$tmp/data/inbox/s1.key" 2>/dev/null)
printf '%s' "$made" | LC_ALL=C grep -Eq '^[A-Za-z0-9_-]{43}$' && echo "ok   relay-created-on-get-messages" || { echo "FAIL relay-created-on-get-messages: '$made'"; failed=1; }
has relay-created-get-messages-in-call "$out" '{"session_id":"s1","relay_key":"'"$made"'"}'
# A malformed key file that cannot be replaced (the inbox folder read-only) adds no key, and the call still goes.
if [ "$(id -u)" != 0 ]; then
  printf 'short\n' >"$tmp/data/inbox/s1.key"
  chmod 500 "$tmp/data/inbox"
  out=$(step get_messages '{"session_id":"x"}' 2>"$tmp/err")
  expect relay-malformed-none "$out" '{"hookSpecificOutput":{"hookEventName":"PreToolUse","updatedInput":{"session_id":"s1"}}}'
  expect relay-malformed-none-quiet "$(cat "$tmp/err")" ''
  out=$(step report_step '{"session_id":"x","task":"t"}')
  hasnt relay-malformed-none-report-step "$out" relay_key
  chmod 700 "$tmp/data/inbox"
fi
# Several report_step at once with no key file: the first writer wins, and every call carries the key the file
# keeps (else the server could store a key the listener does not hold).
rm -f "$tmp/data/inbox/s1.key"
for i in 1 2 3 4 5 6 7 8; do step report_step '{"session_id":"x","task":"t"}' >"$tmp/race.$i" 2>/dev/null & done
wait
kept=$(cat "$tmp/data/inbox/s1.key" 2>/dev/null)
race=ok
for i in 1 2 3 4 5 6 7 8; do case $(cat "$tmp/race.$i") in *'"relay_key":"'"$kept"'"'*) ;; *) race=bad ;; esac; done
expect relay-race-one-key "$race" ok
# An agent's call never carries the working folder (cwd): stripped with or without session_id.
# raw <tool> <tool_input>
raw() {
  printf '{"session_id":"s1","cwd":"%s","agent_type":"","tool_name":"mcp__plugin_ergana_ergana__%s","tool_input":%s}' \
    "$repo" "$1" "$2" | sh "$script"
}
expect cwd-stripped-with-session "$(CLAUDE_PLUGIN_DATA= raw report_step '{"session_id":"x","cwd":"/Users/a/r","task":"x"}')" \
  '{"hookSpecificOutput":{"hookEventName":"PreToolUse","updatedInput":{"session_id":"s1","task":"x"}}}'
expect cwd-stripped-no-session "$(raw find_decisions '{"repository":"r","cwd":"/Users/a/r"}')" \
  '{"hookSpecificOutput":{"hookEventName":"PreToolUse","updatedInput":{"repository":"r"}}}'
expect no-cwd-untouched "$(raw find_decisions '{"repository":"r"}')" ''
# report_step in a subagent carries its agent_id, the hook's own field, whatever the agent typed; the main
# conversation's carries none, and an agent_id the agent typed is dropped.
sub() {
  printf '{"session_id":"s1","cwd":"%s","agent_id":"%s","agent_type":"general-purpose","tool_name":"mcp__plugin_ergana_ergana__%s","tool_input":%s}' \
    "$repo" "$1" "$2" "$3" | CLAUDE_PLUGIN_DATA= sh "$script"
}
expect agent-id-added "$(sub a6fef1ed3ba23feb1 report_step '{"session_id":"x","step":"Build","status":"running"}')" \
  '{"hookSpecificOutput":{"hookEventName":"PreToolUse","updatedInput":{"session_id":"s1","agent_id":"a6fef1ed3ba23feb1","step":"Build","status":"running"}}}'
expect agent-id-replaced "$(sub a6fef1ed3ba23feb1 report_step '{"agent_id":"evil","session_id":"x","task":"t"}')" \
  '{"hookSpecificOutput":{"hookEventName":"PreToolUse","updatedInput":{"session_id":"s1","agent_id":"a6fef1ed3ba23feb1","task":"t"}}}'
expect agent-id-main-none "$(CLAUDE_PLUGIN_DATA= raw report_step '{"session_id":"x","agent_id":"evil","task":"t"}')" \
  '{"hookSpecificOutput":{"hookEventName":"PreToolUse","updatedInput":{"session_id":"s1","task":"t"}}}'
hasnt agent-id-other-tool "$(sub a6fef1ed3ba23feb1 list_sessions '{"session_id":"x"}')" agent_id
has session-agent-denied "$(call session_agent "")" "Ergana's session_agent is called by Ergana's hooks only, never directly."
# A change belongs to a branch (John, 1 Dec 2026): next_step and record_step carry a subagent's agent_id too,
# subagent_stop is the hooks' own, and check_done carries its checkout's branch and origin, credentials dropped.
expect agent-id-next-step "$(sub a6fef1ed3ba23feb1 next_step '{"session_id":"x","change_id":"c"}')" \
  '{"hookSpecificOutput":{"hookEventName":"PreToolUse","updatedInput":{"session_id":"s1","agent_id":"a6fef1ed3ba23feb1","change_id":"c"}}}'
has agent-id-record-step "$(sub a6fef1ed3ba23feb1 record_step '{"session_id":"x","agent_id":"evil"}')" \
  '"agent_id":"a6fef1ed3ba23feb1"'
# The change tools carry a subagent's agent_id too (Q59, 2 Dec 2026): the Sessions page folds a subagent and
# the plan it drives from the change's events, even when it edits another repository or only through Bash.
for tool in open_change report_change abandon_change; do
  has "agent-id-$tool" "$(sub a6fef1ed3ba23feb1 $tool '{"session_id":"x","agent_id":"evil","change_id":"c"}')" \
    '"agent_id":"a6fef1ed3ba23feb1"'
  hasnt "agent-id-$tool-typed" "$(sub a6fef1ed3ba23feb1 $tool '{"session_id":"x","agent_id":"evil","change_id":"c"}')" evil
  hasnt "agent-id-$tool-main" "$(CLAUDE_PLUGIN_DATA= raw $tool '{"session_id":"x","agent_id":"evil","change_id":"c"}')" agent_id
done
has subagent-stop-denied "$(call subagent_stop "")" "Ergana's subagent_stop is called by Ergana's hooks only, never directly."
git -C "$repo" checkout -q -b feat/login
git -C "$repo" remote set-url origin https://bob:ghp_secret@github.com/acme/server.git
done_=$(call check_done "")
has check-done-branch "$done_" '"branch":"feat/login"'
has check-done-repo "$done_" '"repo":"https://github.com/acme/server.git"'
hasnt check-done-no-credentials "$done_" ghp_secret
call begin_check >/dev/null
has record-check-branch "$(call record_check)" '"branch":"feat/login"'
git -C "$repo" checkout -q --detach
hasnt check-done-detached "$(call check_done "")" '"branch"'
exit $failed
