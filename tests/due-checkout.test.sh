#!/bin/sh
# plugins/ergana/scripts/due-checkout.sh, with ergana-tools.sh, check-work.py and cleared.sh (server#4150): the rules
# check judges the checkout Ergana named, from where the agent stands and with no `cd`, only when the session's own
# record lists it as changed; any other path is refused, never read:
#   sh tests/due-checkout.test.sh
set -u
here=$(cd "$(dirname "$0")/.." && pwd)
scripts="$here/plugins/ergana/scripts"
fp="$scripts/fingerprint.sh"
tmp=$(cd "$(mktemp -d)" && pwd -P)
fields_file=$(python3 "$here/tests/fields_file.py")
trap 'rm -rf "$tmp"' EXIT
failed=0
export GIT_CONFIG_GLOBAL=/dev/null GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@t GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@t
# A home folder of its own and an Ergana nobody answers for: never the developer's sign-in, nor the live Ergana (#290).
export HOME="$tmp/home" ERGANA_AUTH_TEST=1 ERGANA_AUTH_KEYCHAIN=0 ERGANA_ORIGIN=http://127.0.0.1:9
mkdir "$HOME"
export CLAUDE_PLUGIN_DATA="$tmp/data"
expect() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: got '$2', want '$3'"; failed=1; fi; }
has() { case $2 in *"$3"*) echo "ok   $1" ;; *) echo "FAIL $1: '$2' lacks '$3'"; failed=1 ;; esac; }
hasnt() { case $2 in *"$3"*) echo "FAIL $1: '$2' has '$3'"; failed=1 ;; *) echo "ok   $1" ;; esac; }
absent() { if [ -e "$2" ]; then echo "FAIL $1"; failed=1; else echo "ok   $1"; fi; }
stands="$tmp/stands" named="$tmp/the other" secret="$tmp/secret"
for r in "$stands" "$named" "$secret"; do
  git init -q "$r" && git -C "$r" commit -q --allow-empty -m init
  echo 'x = 1' >"$r/$(basename "$r" | tr ' ' -).py"
done
key=$("$fp" --key "$stands")
named_key=$("$fp" --key "$named")
due="$tmp/data/due/s1.$key"
own() { mkdir -p "$tmp/data/own"; { echo complete; printf '%s\n' "$@"; } >"$tmp/data/own/s1"; }
# pre <tool> <tool_input JSON>: the check's call, from where the agent stands
pre() {
  printf '{"session_id":"s1","cwd":"%s","agent_id":"ag1","agent_type":"ergana:check","tool_name":"mcp__plugin_ergana_ergana__%s","tool_input":%s}' \
    "${from:-$stands}" "$1" "$2" | sh "$scripts/ergana-tools.sh"
}
# post <tool> <tool_response JSON>: what Ergana answered, from where the agent stands
post() {
  printf '{"session_id":"s1","cwd":"%s","agent_id":"ag1","tool_name":"mcp__plugin_ergana_ergana__%s","tool_response":%s}' \
    "${from:-$stands}" "$1" "$2" | sh "$scripts/cleared.sh"
}
refuse() { post check_done "{\"structuredContent\":{\"through\":false,\"due_fingerprint\":\"$1\"}}"; }

own "$stands" "$named"
has no-name-judges-the-agents-folder "$(pre begin_check '{"x":1}')" '"path":"stands.py"'
post record_check '{"structuredContent":{"outcome":"fail","through":false}}'
sum=$("$fp" "$named")
refuse "$sum"
out=$(pre begin_check '{"x":1}')
has named-checkout-is-prepared "$out" '"path":"the-other.py"'
hasnt named-checkout-only "$out" 'stands.py'
hasnt no-local-path-is-sent "$out" "$tmp"
expect begin-keeps-the-named-fingerprint "$(cat "$tmp/data/sent/s1.$named_key.begin_check")" "$sum"
# begin_check's answer: the check's id is kept in the named checkout's folder
id=0b7f1f3e-7a43-4c63-8a39-5b2c7f6f0a11
printf '{"session_id":"s1","cwd":"%s","agent_id":"ag1","agent_type":"ergana:check","tool_name":"mcp__plugin_ergana_ergana__begin_check","tool_input":{},"tool_response":{"structuredContent":{"check_id":"%s","batches":[]}}}' \
  "$stands" "$id" | python3 -I "$scripts/check-work.py" >/dev/null
expect check-id-is-the-named-checkouts "$(cat "$tmp/data/check/s1.$named_key/check_id" 2>/dev/null)" "$id"
# the agent's own folder moving does not make the named checkout's check stale; the named one moving does
echo 'y = 2' >"$stands/more.py"
has record-carries-the-named-fingerprint "$(pre record_check '{"edit_seq":1,"verdicts":[]}')" "\"diff_sha256\":\"$sum\""
echo 'y = 2' >"$named/more.py"
has record-refused-when-the-named-one-moved "$(pre record_check '{"edit_seq":1,"verdicts":[]}')" 'The repository changed while the check ran'
rm "$named/more.py"
pre record_check '{"edit_seq":1,"verdicts":[]}' >/dev/null
post record_check "{\"structuredContent\":{\"outcome\":\"pass\",\"through\":true,\"cleared\":\"$sum\"}}"
expect the-pass-clears-the-named-checkout "$(cat "$tmp/data/cleared/s1.$named_key" 2>/dev/null)" "$sum"
absent the-named-check-folder-is-deleted "$tmp/data/check/s1.$named_key"
absent a-recorded-outcome-forgets-the-name "$due"

# a JSON-escaped answer names it too
post check_done "\"{\\\"through\\\": false, \\\"due_fingerprint\\\": \\\"$sum\\\"}\""
expect escaped-name-kept "$(cat "$due")" "$named"
# an answer that names none forgets it
post check_done '{"structuredContent":{"through":false}}'
absent no-name-forgets-it "$due"

# a check stays on the checkout it began on, when a check_done answered meanwhile names none, or another
for named_since in '' "$("$fp" "$stands")"; do
  refuse "$sum"
  pre begin_check '{"x":1}' >/dev/null
  refuse "$named_since"
  has "running-check-keeps-its-checkout:$named_since" "$(pre record_check '{"edit_seq":1,"verdicts":[]}')" "\"diff_sha256\":\"$sum\""
  has "its-next-batch-too:$named_since" "$(pre begin_check '{"x":1}')" '"path":"the-other.py"'
  post record_check '{"structuredContent":{"outcome":"fail","through":false}}'
done
post check_done '{"structuredContent":{"through":false}}'
pre begin_check '{"x":1}' >/dev/null
refuse "$sum"
has running-check-of-the-agents-folder-stays "$(pre record_check '{"edit_seq":1,"verdicts":[]}')" "\"diff_sha256\":\"$("$fp" "$stands")\""
post record_check '{"structuredContent":{"outcome":"fail","through":false}}'
# the check passes from a folder of the named checkout: no later check from the first folder is sent there
refuse "$sum"
mkdir "$named/sub"
from="$named/sub"
pre begin_check '{"x":1}' >/dev/null
pre record_check '{"edit_seq":1,"verdicts":[]}' >/dev/null
post record_check "{\"structuredContent\":{\"outcome\":\"pass\",\"through\":true,\"cleared\":\"$sum\"}}"
from=
absent a-pass-in-the-named-folder-forgets-the-name "$due"
has a-later-check-judges-the-agents-folder "$(pre begin_check '{"x":1}')" '"path":"stands.py"'

# a checkout the record does not list is never found, nor read from a kept path
refuse "$("$fp" "$secret")"
absent unlisted-checkout-not-kept "$due"
mkdir -p "$tmp/data/due"
for path in "$secret" "$named/../secret" "the other" ""; do
  printf '%s\n' "$path" >"$due"
  out=$(pre begin_check '{"x":1}')
  has "unlisted-path-refused:$path" "$out" '"path":"stands.py"'
  hasnt "unlisted-path-never-read:$path" "$out" 'secret.py'
done
# the kept path is refused once the record no longer lists it, or its folder is gone
printf '%s\n' "$named" >"$due"
own "$stands"
has path-off-the-record-refused "$(pre begin_check '{"x":1}')" '"path":"stands.py"'
own "$stands" "$tmp/gone"
printf '%s\n' "$tmp/gone" >"$due"
has deleted-checkout-leaves-the-agents-folder "$(pre begin_check '{"x":1}')" '"path":"stands.py"'
# another session's name never applies
own "$stands" "$named"
rm -f "$due"
printf '%s\n' "$named" >"$tmp/data/due/s2.$key"
has another-sessions-name-ignored "$(pre begin_check '{"x":1}')" '"path":"stands.py"'
# a check started from a clean checkout with none named (a merge, a landing): the only other checkout this session was
# seen changing that is left to check, else the folder itself (server#3737)
origin="$tmp/origin" hub="$tmp/hub"
git init -q -b main "$origin" && git -C "$origin" commit -q --allow-empty -m init && git clone -q "$origin" "$hub"
printf '{"at":%s,"ok":true,"fields":{"check_done":["checkouts"],"begin_check":["checkouts"]}}' "$(date +%s)" >"$tmp/data/$fields_file"
work() {
  git -C "$hub" worktree add -q -b "$1" "$tmp/$1" HEAD && echo 'x = 1' >"$tmp/$1/$1.py" &&
    git -C "$tmp/$1" add . && git -C "$tmp/$1" commit -q -m "$1"
}
from=$hub
again() { rm -rf "$tmp/data/due" "$tmp/data/sent" "$tmp/data/check"; }
work one && work two
again && own "$tmp/one"
hasnt one-only-counted-as-changed-is-not-taken "$(pre begin_check '{"x":1}')" 'one.py'
made() { printf '+%s %s' "$(git -C "$1" rev-parse HEAD)" "$1"; }
again && own "$tmp/one" "$(made "$tmp/one")"
out=$(pre begin_check '{"x":1}')
has the-only-worktree-left-is-judged "$out" '"path":"one.py"'
hasnt the-worktrees-path-is-not-sent "$out" "$tmp/one"
has its-verdicts-are-recorded-there "$(pre record_check '{"edit_seq":1,"verdicts":[]}')" "\"diff_sha256\":\"$("$fp" "$tmp/one")\""
again && own "$tmp/one" "$(made "$tmp/one")" "$tmp/two" "$(made "$tmp/two")"
out=$(pre begin_check '{"x":1}')
hasnt several-left-judges-the-folder "$out" '.py"'
git -C "$tmp/two" push -q origin two
again
has the-pushed-one-comes-first "$(pre begin_check '{"x":1}')" '"path":"two.py"'
again && mkdir -p "$tmp/data/due" && printf '%s\n' "$tmp/one" >"$tmp/data/due/s1.stop"
has the-one-the-stop-was-refused-for-comes-first "$(pre begin_check '{"x":1}')" '"path":"one.py"'
pre record_check '{"edit_seq":1,"verdicts":[]}' >/dev/null
post record_check '{"structuredContent":{"outcome":"fail","through":false}}'
absent its-recorded-check-forgets-it "$tmp/data/due/s1.stop"
# another repository's checkout this session committed in is never prepared nor sent
git clone -q "$origin" "$tmp/apart" && git -C "$tmp/apart" remote set-url origin "$tmp/elsewhere"
git -C "$tmp/apart" checkout -q -b apart && echo 'x = 1' >"$tmp/apart/apart.py" && git -C "$tmp/apart" add . &&
  git -C "$tmp/apart" commit -q -m apart
again && own "$tmp/apart" "+$tmp/apart" "$(made "$tmp/apart")"
hasnt another-repository-is-never-judged "$(pre begin_check '{"x":1}')" 'apart.py'
again && own "$hub" "$tmp/one" "$(made "$tmp/one")" && echo 'y = 1' >"$hub/here.py"
has a-folder-with-work-is-judged-itself "$(pre begin_check '{"x":1}')" '"path":"here.py"'
# files left in the folder since before the session are not its work: its worktree is judged. Its own work there is
found_so() { mkdir -p "$tmp/data/start" && "$fp" "$hub" >"$tmp/data/start/s1"; }
one_only() { again && own "$@" "$tmp/one" "$(made "$tmp/one")"; }
found_so && one_only "$hub"
out=$(pre begin_check '{"x":1}')
has files-from-before-the-session-give-way-to-its-worktree "$out" '"path":"one.py"'
hasnt files-from-before-the-session-are-not-judged "$out" 'here.py'
again && own "$hub"
has files-from-before-are-judged-with-no-worktree-left "$(pre begin_check '{"x":1}')" '"path":"here.py"'
one_only "$hub" && echo 'z = 1' >"$hub/new.py"
has a-folder-changed-since-the-start-is-judged-itself "$(pre begin_check '{"x":1}')" '"path":"new.py"'
one_only
has a-folder-the-session-never-changed-gives-way "$(pre begin_check '{"x":1}')" '"path":"one.py"'
one_only '?'
has a-folder-the-record-cannot-tell-is-judged-itself "$(pre begin_check '{"x":1}')" '"path":"new.py"'
rm "$hub/new.py"
one_only "$hub" && sed -i.bak 1s/complete/partial/ "$tmp/data/own/s1" && rm "$tmp/data/own/s1.bak"
has a-start-kept-by-a-resumed-session-is-not-trusted "$(pre begin_check '{"x":1}')" '"path":"here.py"'
# a command of the session there that did not end yet, or was interrupted, counts
one_only && (cd "$hub" && printf '{"session_id":"s1","cwd":"%s","tool_name":"Bash","tool_use_id":"t1","tool_input":{"command":"python3 gen.py"}}' "$hub" |
  python3 -I "$scripts/own-work.py" pre) && echo 'g = 1' >"$hub/gen.py"
has a-command-with-no-end-counts "$(pre begin_check '{"x":1}')" '"path":"gen.py"'
rm -rf "$hub/gen.py" "$tmp/data/own/s1.calls"
# its commit there counts until origin's default branch has it, or the folder left it
git -C "$hub" checkout -q -b mine && echo 'm = 1' >"$hub/mine.py" && git -C "$hub" add mine.py && git -C "$hub" commit -q -m mine
found_so && one_only "$hub" "$(made "$hub")"
has a-folder-the-session-committed-in-is-judged-itself "$(pre begin_check '{"x":1}')" '"path":"mine.py"'
line=$(made "$hub") && git -C "$hub" checkout -q main && found_so && one_only "$hub" "$line"
has a-folder-that-left-its-commit-gives-way "$(pre begin_check '{"x":1}')" '"path":"one.py"'
# a tracked file edited there before the session is not its work either, once a pull moved the base (claude-plugins#338)
echo 't = 1' >"$origin/tracked.py" && git -C "$origin" add tracked.py && git -C "$origin" commit -q -m tracked
git -C "$hub" pull -q --ff-only && echo 't = 2' >"$hub/tracked.py" && sleep 1.1
one_only '?' && found_so && git -C "$hub" rev-parse HEAD >"$tmp/data/own/s1.head"
git -C "$origin" commit -q --allow-empty -m landed && git -C "$hub" pull -q --ff-only
has an-edit-from-before-gives-way-after-a-pull "$(pre begin_check '{"x":1}')" '"path":"one.py"'
again && echo 't = 3' >"$hub/tracked.py"
has an-edit-of-the-same-file-is-judged-itself "$(pre begin_check '{"x":1}')" '"path":"tracked.py"'
git -C "$hub" checkout -q tracked.py && rm "$tmp/data/own/s1.head"
# a clean folder gives way even when its fingerprint takes too long
rm "$hub/here.py" && mkdir "$tmp/slow" && git=$(command -v git)
printf '#!/bin/sh\ncase "$PWD $*" in "%s diff"*) sleep 1.8 ;; esac\nexec "%s" "$@"\n' "$hub" "$git" >"$tmp/slow/git" && chmod +x "$tmp/slow/git"
one_only "$hub"
has a-slow-clean-folder-gives-way "$(PATH="$tmp/slow:$PATH" "$scripts/due-checkout.sh" begin s1 "$hub" ag1)" "$tmp/one"
exit $failed
