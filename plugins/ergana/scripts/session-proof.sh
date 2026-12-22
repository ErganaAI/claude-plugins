#!/bin/sh
# SessionStart (startup, resume, clear; async): this session's record and the proof that others ended
# (session-proof.py). The Claude process from claude-process.sh, the workspace from the repository's .ergana
# (ergana-repo.sh, the lookup the connection's headers use). Neither known: nothing is written or sent. Silent.
input=$(cat)
here=$(cd "$(dirname "$0")" && pwd)
. "$here/claude-process.sh"
. "$here/ergana-repo.sh"
claude_process
# Recorded only when it is recognisably Claude Code: its native binary (claude, or its version's name), node or bun.
process "${owner:-0}"
case ${p_command##*/} in claude | node | bun | [0-9]*.[0-9]*.[0-9]*) ;; *) owner= ;; esac
dir=${CLAUDE_PROJECT_DIR:-$PWD}
top=
ergana_find
slug=
[ -z "$ergana" ] || slug=$(ergana_slug "$ergana")
[ -n "$owner" ] && [ -n "$slug" ] || exit 0
printf '%s' "$input" | python3 -I "$here/session-proof.py" start "$owner" "$slug" >/dev/null 2>&1
exit 0
