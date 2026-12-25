#!/bin/sh
# plugins/ergana/scripts/cleared.sh: an answer naming the fingerprint sent from the same checkout as
# cleared, plain or JSON-escaped, copies it to cleared/<session>.<checkout>; a quoted "through" never
# does, and another checkout's clear never replaces it; the check's prepared code (check/<session>.<checkout>/)
# is deleted after a record_check that answers a recorded outcome, never after a refusal, and any folder
# older than a day goes too:
#   sh tests/cleared.test.sh
set -u
here=$(cd "$(dirname "$0")/.." && pwd)
script="$here/plugins/ergana/scripts/cleared.sh"
fp="$here/plugins/ergana/scripts/fingerprint.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
failed=0
export GIT_CONFIG_GLOBAL=/dev/null GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@t GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@t
# A home folder of its own and an Ergana nobody answers for: never the developer's sign-in, nor the live Ergana (#290).
export HOME="$tmp/home" ERGANA_AUTH_TEST=1 ERGANA_AUTH_KEYCHAIN=0 ERGANA_ORIGIN=http://127.0.0.1:9
mkdir "$HOME"
export CLAUDE_PLUGIN_DATA="$tmp/data"
sum=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
repo="$tmp/repo"
git init -q "$repo" && git -C "$repo" commit -q --allow-empty -m init
key=$("$fp" --key "$repo")
cleared="$tmp/data/cleared/s1.$key"

# post <tool> <tool_response JSON text> [cwd]: the PostToolUse hook's input
post() {
  printf '{"session_id":"s1","cwd":"%s","tool_name":"mcp__plugin_ergana_ergana__%s","tool_response":%s}' \
    "${3:-$repo}" "$1" "$2" | sh "$script"
}
# try <name> <tool> <tool_response JSON text> <want: cleared|none>
try() {
  rm -rf "$tmp/data"; mkdir -p "$tmp/data/sent"
  printf '%s\n' "$sum" >"$tmp/data/sent/s1.$key.$2"
  post "$2" "$3"
  if [ -s "$cleared" ]; then got=cleared; else got=none; fi
  if [ "$got" = "$4" ]; then echo "ok   $1"; else echo "FAIL $1: got $got, want $4"; failed=1; fi
}
c='"cleared":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"'
e='\"cleared\":\"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\"'
try plain check_done "{\"structuredContent\":{\"through\":true,$c}}" cleared
try plain-spaced record_check "{\"structuredContent\":{\"through\": true, \"cleared\": \"$sum\"}}" cleared
try escaped check_done "\"{\\\"through\\\":true,$e}\"" cleared
try escaped-in-text record_check "[{\"type\":\"text\",\"text\":\"{\\\"through\\\": true, $e}\"}]" cleared
try through-without-cleared check_done '{"structuredContent":{"through":true}}' none
try other-fingerprint check_done '{"structuredContent":{"through":true,"cleared":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"}}' none
try through-quoted-in-a-reason record_check '{"structuredContent":{"outcome":"fail","through":false,"text":"f.json:3 holds \"through\":true"}}' none
try no-field check_done '{"ok":true}' none

# the copied value is the one sent
try copies-sent check_done "{\"through\":true,$c}" cleared
[ "$(cat "$cleared")" = "$sum" ] && echo "ok   copies-sent-value" || { echo "FAIL copies-sent-value"; failed=1; }
# nothing sent, nothing cleared
rm -rf "$tmp/data"; mkdir -p "$tmp/data/sent"
post check_done "{\"through\":true,$c}"
[ ! -e "$cleared" ] && echo "ok   no-sent" || { echo "FAIL no-sent"; failed=1; }

# Another checkout of the session (a worktree nested in it, where another agent runs its own check)
# reads its own sent file and writes its own cleared file: this checkout's stays (2 Dec 2026).
nested="$repo/.claude/worktrees/agent-x"
git -C "$repo" worktree add -q -b agent-x "$nested"
other=$("$fp" --key "$nested")
[ "$other" != "$key" ] && echo "ok   a-nested-worktree-is-another-checkout" || { echo "FAIL a-nested-worktree-is-another-checkout"; failed=1; }
rm -rf "$tmp/data"; mkdir -p "$tmp/data/sent"
printf '%s\n' "$sum" >"$tmp/data/sent/s1.$key.record_check"
post record_check "{\"through\":true,$c}"
b=bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb
printf '%s\n' "$b" >"$tmp/data/sent/s1.$other.record_check"
post record_check "{\"through\":true,\"cleared\":\"$b\"}" "$nested"
[ "$(cat "$cleared")" = "$sum" ] && echo "ok   another-checkouts-clear-keeps-this-one" || { echo "FAIL another-checkouts-clear-keeps-this-one: $(cat "$cleared")"; failed=1; }
[ "$(cat "$tmp/data/cleared/s1.$other")" = "$b" ] && echo "ok   another-checkouts-clear-is-its-own" || { echo "FAIL another-checkouts-clear-is-its-own"; failed=1; }
# a hook input with no readable cwd clears nothing
rm -rf "$tmp/data"; mkdir -p "$tmp/data/sent"
printf '%s\n' "$sum" >"$tmp/data/sent/s1.$key.check_done"
post check_done "{\"through\":true,$c}" "$tmp/nowhere"
[ ! -e "$cleared" ] && echo "ok   no-cwd" || { echo "FAIL no-cwd"; failed=1; }

# files older than 30 days are removed from the five folders
rm -rf "$tmp/data"; mkdir -p "$tmp/data/start" "$tmp/data/sent" "$tmp/data/cleared" "$tmp/data/refused" "$tmp/data/due"
for d in start sent cleared refused due; do touch -t 202001010000 "$tmp/data/$d/old"; touch "$tmp/data/$d/new"; done
post check_done '{}'
left=$(cd "$tmp/data" && ls */* | tr '\n' ' ')
[ "$left" = "cleared/new due/new refused/new sent/new start/new " ] && echo "ok   cleanup" || { echo "FAIL cleanup: $left"; failed=1; }

# The check folder: deleted when record_check answers a recorded outcome (pass or fail, plain or JSON-escaped),
# kept after a refusal, while pairs are left, after check_done, and for another checkout.
folder="$tmp/data/check/s1.$key"
mkfolder() { rm -rf "$tmp/data"; mkdir -p "$folder" "$tmp/data/check/s1.999" "$tmp/data/check/s2.$key"; printf '{}' >"$folder/files.json"; }
gone() { [ ! -e "$folder" ] && echo "ok   $1" || { echo "FAIL $1: folder kept"; failed=1; }; }
kept_() { [ -d "$folder" ] && echo "ok   $1" || { echo "FAIL $1: folder deleted"; failed=1; }; }
mkfolder; post record_check '{"structuredContent":{"outcome":"pass","violations":0,"through":true}}'; gone check-folder-deleted-after-pass
mkfolder; post record_check '{"structuredContent":{"outcome":"fail","violations":2,"through":false}}'; gone check-folder-deleted-after-fail
mkfolder; post record_check "\"{\\\"outcome\\\": \\\"pass\\\", \\\"through\\\": true}\""; gone check-folder-deleted-after-escaped-outcome
mkfolder; post record_check '[{"type":"text","text":"Recorded: pass"}]'; kept_ check-folder-kept-without-an-outcome
mkfolder; post record_check '{"structuredContent":{"check_id":"x","pairs_left":3,"text":"3 pairs are left"}}'; kept_ check-folder-kept-while-pairs-are-left
mkfolder; post record_check '{"isError":true,"content":[{"type":"text","text":"stale_check"}]}'; kept_ check-folder-kept-after-a-refusal
mkfolder; post check_done '{"structuredContent":{"outcome":"pass"}}'; kept_ check-folder-kept-after-check-done
mkfolder; post record_check '{"structuredContent":{"outcome":"pass"}}'
[ -d "$tmp/data/check/s1.999" ] && [ -d "$tmp/data/check/s2.$key" ] && echo "ok   other-check-folders-kept" || { echo "FAIL other-check-folders-kept"; failed=1; }
mkfolder; post record_check '{"structuredContent":{"outcome":"pass"}}' "$tmp/nowhere"; kept_ check-folder-kept-without-cwd
# a folder older than a day is removed on any call, a newer one is kept
mkfolder; touch -t 202001010000 "$tmp/data/check/s1.999"; post check_done '{}'
[ ! -e "$tmp/data/check/s1.999" ] && [ -d "$folder" ] && [ -d "$tmp/data/check/s2.$key" ] && echo "ok   check-folders-older-than-a-day-removed" || { echo "FAIL check-folders-older-than-a-day-removed"; failed=1; }
exit $failed
