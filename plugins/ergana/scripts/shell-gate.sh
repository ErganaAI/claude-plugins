#!/bin/sh
# A commit, a push or a pull request run from the shell reaches Ergana (DR-0223.D1): a PreToolUse Bash command
# hook beside check-readonly.sh. A command with none of these words exits 0 at once, with no subprocess (a shell
# `case` on the hook input's text); the others go to ergana-hook.py, which sorts them with fixed patterns, sends
# only the kind and the checkout's branch, origin and root hash (never the command line) and prints Ergana's answer.
# On a push it also runs the checks of the rule packs on (pack-checks.py), and on a commit the repository's own
# checks (repo-checks.py, DR-0490.D1): the 90 s here and in hooks.json are the whole step's time limit; past it the
# push or the commit goes through with a warning (DR-0405.D1), a check that already failed still refusing. A commit
# waits for Ergana 20 s at most, and its checks run 60 s at most.
# A push after a commit on the same line gets its rule packs' checks too, on the files about to be committed (#276).
input=$(cat)
case $input in
  *commit* | *push* | *"pr create"*) ;;
  *) exit 0 ;;
esac
# The words must be in the command itself, not in the folder or the transcript's path (a checkout named push-service).
printf '%s' "$input" | grep -Eq '"command"[[:space:]]*:[[:space:]]*"([^"\\]|\\.)*(commit|push|pr create)' || exit 0
here=$(cd "$(dirname "$0")" && pwd)
printf '%s' "$input" | python3 -I "$here"/ergana-hook.py before_edit 90 agent_type=.agent_type agent_id=.agent_id command=.tool_input.command
