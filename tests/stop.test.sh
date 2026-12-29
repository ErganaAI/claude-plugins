#!/bin/sh
# plugins/ergana/scripts/stop.sh against real git repositories:
#   sh tests/stop.test.sh
set -u
here=$(cd "$(dirname "$0")/.." && pwd)
script="$here/plugins/ergana/scripts/stop.sh"
fp="$here/plugins/ergana/scripts/fingerprint.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
failed=0
export GIT_CONFIG_GLOBAL=/dev/null GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@t GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@t
export CLAUDE_PLUGIN_DATA="$tmp/data"
# The machine's one workspace signed in (DR-0055.D1): the gate is on in a repository with no .ergana.
unset ERGANA_AUTH_TEST ERGANA_ORIGIN
export HOME="$tmp/home"
mkdir -p "$HOME/.config/ergana" && printf 'app.ergana.ai acme\n' >"$HOME/.config/ergana/workspaces"
repo="$tmp/repo"
git init -q "$repo" && git -C "$repo" commit -q --allow-empty -m init && echo a >"$repo/f"
mkdir "$tmp/plain" "$tmp/empty" && git init -q "$tmp/empty"

# run <cwd> <stop_hook_active> [background task JSON]: prints the hook's output
run() {
  printf '{"session_id":"s1","cwd":"%s","stop_hook_active":%s,"background_tasks":[%s]}' "$1" "$2" "${3:-}" |
    LANG="${LANG_FOR_TEST:-en_US.UTF-8}" sh "$script"
}
# expect <name> <got> <want>
expect() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: got '$2', want '$3'"; failed=1; fi; }
# Hook feedback, never decision:block, which Claude Code shows as "Stop hook reported a problem" (0.21.0).
en='{"hookSpecificOutput":{"hookEventName":"Stop","additionalContext":"Ergana › Run Ergana'"'"'s rules check before finishing."}}'
fr='{"hookSpecificOutput":{"hookEventName":"Stop","additionalContext":"Ergana › Lancer la vérification des règles d'"'"'Ergana avant de terminer."}}'
reset() { rm -rf "$tmp/data"; mkdir -p "$tmp/data/start" "$tmp/data/cleared" "$tmp/data/refused"; }
export AI_AGENT=claude-code_2-1-333_agent
# A Claude Code too old for Stop feedback (before 2.1.163), or of unknown version, still gets the block: it would
# ignore additionalContext and let the stop through.
block='{"decision":"block","reason":"Ergana › Run Ergana'"'"'s rules check before finishing."}'
for agent in claude-code_2-1-162_agent "" cursor_1-0-0 claude-code_x-1-200 claude-code_2-1; do
  reset
  got=$(AI_AGENT=$agent run "$repo" false)
  expect "claude-code-old-or-unknown:$agent" "$got" "$block"
done
for agent in claude-code_2-1-163_agent claude-code_2-2-0_harness claude-code_3-0-0; do
  reset
  expect "claude-code-new:$agent" "$(AI_AGENT=$agent run "$repo" false)" "$en"
done

reset
"$fp" "$repo" >"$tmp/data/start/s1"
expect unchanged "$(run "$repo" false)" ""
echo b >"$repo/g"
expect changed-en "$(run "$repo" false)" "$en"
expect changed-fr "$(LANG_FOR_TEST=fr_FR.UTF-8 run "$repo" false)" "$fr"
if run "$repo" false | python3 -c 'import json,sys; json.load(sys.stdin)'; then echo "ok   valid-json"; else echo "FAIL valid-json"; failed=1; fi
# a continued stop on the refused fingerprint passes; a newer one is refused again
expect continued-same "$(run "$repo" true)" ""
echo c >"$repo/h"
expect continued-newer "$(run "$repo" true)" "$en"
expect continued-newer-then-same "$(run "$repo" true)" ""
# a stop that is not a continuation is refused again, even on the refused fingerprint
expect not-continued "$(run "$repo" false)" "$en"
# a fingerprint cleared for another checkout (a worktree nested in this one, where another agent of
# the session ran its check) does not pass; one cleared for this checkout does, whatever another's is
printf '.claude/worktrees/\n' >>"$repo/.git/info/exclude"
git -C "$repo" worktree add -q -b agent-x "$repo/.claude/worktrees/agent-x"
nested="$repo/.claude/worktrees/agent-x"
echo n >"$nested/n"
"$fp" "$nested" >"$tmp/data/cleared/s1.$("$fp" --key "$nested")"
expect cleared-for-another-checkout "$(run "$repo" false)" "$en"
"$fp" "$repo" >"$tmp/data/cleared/s1.$("$fp" --key "$repo")"
expect cleared "$(run "$repo" false)" ""
"$fp" "$nested" >"$tmp/data/cleared/s1.$("$fp" --key "$nested")"
expect cleared-then-another-checkout-cleared "$(run "$repo" false)" ""
# the file of earlier plugins, one per session, is no longer read
reset
"$fp" "$repo" >"$tmp/data/cleared/s1"
expect cleared-file-per-session "$(run "$repo" false)" "$en"
# a running check agent
reset
expect check-agent "$(run "$repo" false '{"agent_type":"ergana:check"}')" ""
# outside a checkout, and a checkout with no commit
expect no-checkout "$(run "$tmp/plain" false)" ""
echo x >"$tmp/empty/f"
expect no-commit "$(run "$tmp/empty" false)" ""
# a fingerprint that fails inside a checkout: block (fail closed)
fake="$tmp/fake/plugins/ergana/scripts"
mkdir -p "$fake"
cp "$script" "$fake/stop.sh"
for f in texts.sh ergana-repo.sh ergana-auth.py texts.py; do cp "$here/plugins/ergana/scripts/$f" "$fake/$f"; done
printf '#!/bin/sh\nexit 1\n' >"$fake/fingerprint.sh"
chmod +x "$fake"/*.sh
got=$(printf '{"session_id":"s1","cwd":"%s","stop_hook_active":false}' "$repo" | LANG=en_US.UTF-8 sh "$fake/stop.sh")
expect fingerprint-fails "$got" "$en"
# no data folder it can write: never refused, so never refused forever (review R5)
got=$(printf '{"session_id":"s1","cwd":"%s","stop_hook_active":true}' "$repo" | CLAUDE_PLUGIN_DATA= LANG=en_US.UTF-8 sh "$script")
expect no-data-folder "$got" ""
touch "$tmp/notadir"
got=$(printf '{"session_id":"s1","cwd":"%s","stop_hook_active":false}' "$repo" | CLAUDE_PLUGIN_DATA="$tmp/notadir" LANG=en_US.UTF-8 sh "$script")
expect unwritable-data-folder "$got" ""
# Nothing to check (DR-0028.D1, amended): no diff from the base and no untracked file git does not
# ignore lets the stop through with no start file, even after the checkout moved (a pull); any real
# change, from any folder of the checkout, is refused, and so is a git error.
origin="$tmp/origin"
git init -q -b main "$origin" && printf 'a\n' >"$origin/app.py" && printf 'build/\n' >"$origin/.gitignore" &&
  git -C "$origin" add . && git -C "$origin" commit -qm one
clone="$tmp/clone"
git clone -q "$origin" "$clone" && mkdir -p "$clone/sub"
reset
expect nothing-to-check "$(run "$clone" false)" ""
expect nothing-to-check-from-a-subfolder "$(run "$clone/sub" false)" ""
mkdir -p "$clone/build" && echo x >"$clone/build/out"
expect nothing-to-check-but-an-ignored-file "$(run "$clone" false)" ""
printf 'b\n' >>"$origin/app.py" && git -C "$origin" commit -qam two && git -C "$clone" pull -q
expect nothing-to-check-after-a-pull "$(run "$clone" false)" ""
printf 'c\n' >>"$clone/app.py"
expect edited "$(run "$clone" false)" "$en"
git -C "$clone" add app.py
reset
expect staged "$(run "$clone" false)" "$en"
git -C "$clone" commit -qm three
reset
expect committed-on-the-branch "$(run "$clone" false)" "$en"
git -C "$clone" reset -q --hard origin/HEAD
reset
expect reset-to-the-base "$(run "$clone" false)" ""
echo n >"$clone/notes.md"
expect untracked-seen-from-a-subfolder "$(run "$clone/sub" false)" "$en"
rm "$clone/notes.md"
git -C "$clone" rm -q app.py
reset
expect deleted "$(run "$clone" false)" "$en"
git -C "$clone" reset -q --hard origin/HEAD
# git failing on the empty test's own calls: a change (fail closed)
real=$(command -v git)
mkdir -p "$tmp/bin"
for call in --quiet ls-files; do
  printf '#!/bin/sh\ncase " $* " in *" %s "*) exit 128 ;; esac\nexec "%s" "$@"\n' "$call" "$real" >"$tmp/bin/git"
  chmod +x "$tmp/bin/git"
  reset
  got=$(printf '{"session_id":"s1","cwd":"%s","stop_hook_active":false}' "$clone" | PATH="$tmp/bin:$PATH" LANG=en_US.UTF-8 sh "$script")
  expect "git-fails-on-$call" "$got" "$en"
done
# No real merge base with origin/HEAD: the empty test cannot tell committed work from none, so the stop
# is refused as before, fail closed (review R1, R2).
alone="$tmp/alone"
git init -q -b main "$alone" && printf 'a\n' >"$alone/app.py" && git -C "$alone" add . &&
  git -C "$alone" commit -qm one
reset
expect no-remote-clean "$(run "$alone" false)" "$en"
nohead="$tmp/nohead"
git clone -q "$origin" "$nohead" && git -C "$nohead" remote set-head origin -d
reset
expect no-origin-head-clean-at-origins-commit "$(run "$nohead" false)" "$en"
git -C "$nohead" switch -q -c feature
printf 'b\n' >>"$nohead/app.py" && git -C "$nohead" commit -qam agent
reset
expect no-origin-head-committed-on-a-branch "$(run "$nohead" false)" "$en"
# An edit from before the session, then a pull that touches other files (claude-plugins#338): with no answer of Ergana,
# the stop goes through. The session's own edit or commit there is refused, and so is a checkout whose start is unknown.
begin() {
  reset
  git -C "$clone" fetch -q && git -C "$clone" reset -q --hard origin/HEAD && printf 'before\n' >>"$clone/app.py" && sleep 1.1
  mkdir -p "$tmp/data/own" && echo complete >"$tmp/data/own/s1" && "$fp" "$clone" >"$tmp/data/start/s1"
  git -C "$clone" rev-parse HEAD >"$tmp/data/own/s1.head"
  echo l >>"$origin/landed" && git -C "$origin" add landed && git -C "$origin" commit -qm landed
}
begin && git -C "$clone" pull -q --ff-only
expect an-edit-from-before-then-a-pull "$(run "$clone" false)" ""
expect an-edit-from-before-then-a-pull-from-a-subfolder "$(run "$clone/sub" false)" ""
printf 'mine\n' >>"$clone/app.py"
expect an-edit-of-the-same-file-after-a-pull "$(run "$clone" false)" "$en"
begin && git -C "$clone" pull -q --ff-only && echo n >"$clone/notes.md"
expect a-new-file-after-a-pull "$(run "$clone" false)" "$en"
rm "$clone/notes.md"
begin && git -C "$clone" pull -q --ff-only && git -C "$clone" commit -q --allow-empty -m mine
expect a-commit-after-a-pull "$(run "$clone" false)" "$en"
begin && git -C "$clone" commit -qam mine && git -C "$clone" pull -q --rebase
expect a-commit-then-a-pull "$(run "$clone" false)" "$en"
begin && git -C "$clone" pull -q --ff-only && echo partial >"$tmp/data/own/s1"
expect a-pull-with-no-record-from-the-start "$(run "$clone" false)" "$en"
git -C "$clone" reset -q --hard origin/HEAD
# No workspace signed in for the repository on this machine (0.21.5): no check can run, nothing is gated.
reset
echo d >"$repo/i"
expect gated-signed-in "$(run "$repo" false)" "$en"
reset
expect no-workspace "$(HOME="$tmp/nobody" run "$repo" false)" ""
printf 'app.ergana.ai acme\napp.ergana.ai other\n' >"$HOME/.config/ergana/workspaces"
expect two-workspaces-no-ergana "$(run "$repo" false)" ""
printf 'workspace = nobody\n' >"$repo/.ergana" && git -C "$repo" add .ergana && git -C "$repo" commit -qm ergana
echo e >"$repo/j"
expect ergana-not-signed-in "$(run "$repo" false)" ""
printf 'app.ergana.ai nobody\n' >"$HOME/.config/ergana/workspaces"
expect ergana-signed-in "$(run "$repo" false)" "$en"
exit $failed
