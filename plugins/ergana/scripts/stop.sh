#!/bin/sh
# Stop: the done gate's local half (DR-0028.D1). The stop goes through when the git checkout holding
# the session's folder has nothing to check (fingerprint.sh --empty: a merge base with origin/HEAD,
# no diff from it and no untracked file git does not ignore, so the rules check would judge nothing,
# whatever the session's start was; DR-0028.D1 amended) and Ergana says no other checkout this
# session changed is due (server#3737), is as it was at the session's start (start/<session>, session-context.sh), or is as the last check the server cleared for this
# checkout left it (cleared/<session>.<checkout>, cleared.sh: a check another agent of the session
# runs in another checkout, such as a worktree nested in this one, never replaces it). Otherwise it
# is refused once per fingerprint (DR-0033.D1): a continued stop passes only while the repository is exactly the one refused (refused/<session>); the
# agent's check_done then gates. Outside a git checkout, or in one with no commit, nothing is gated
# (DR-0032.D1), nor while the check agent runs, nor without a workspace signed in for the repository on this
# machine (0.21.5).
# A fingerprint that cannot be computed is "unknown": changed, fail closed. No jq: the hook input is
# matched as text. The line follows LANG only (DR-0029.D1).
started_at=$(date +%s 2>/dev/null)
input=$(cat)
printf '%s' "$input" | grep -Eq '"agent_type"[[:space:]]*:[[:space:]]*"ergana:check"' && exit 0
session=$(printf '%s' "$input" | sed -n 's/.*[{,]"session_id"[[:space:]]*:[[:space:]]*"\([A-Za-z0-9_-]\{1,128\}\)".*/\1/p' | head -n 1)
cwd=$(printf '%s' "$input" | sed -n 's/.*[{,]"cwd"[[:space:]]*:[[:space:]]*"\([^"\\]*\)".*/\1/p' | head -n 1)
[ -n "$session" ] && [ -n "$cwd" ] || exit 0
cd "$cwd" 2>/dev/null || exit 0
git rev-parse --show-toplevel >/dev/null 2>&1 || exit 0
git rev-parse --verify -q HEAD >/dev/null 2>&1 || exit 0

here=$(cd "$(dirname "$0")" && pwd)
clean=
if "$here/fingerprint.sh" --empty .; then
  # Nothing to check here. A session that committed in another checkout (own-work.py's "+<HEAD> <path>" lines: a
  # subagent's worktree, server#3737) is asked about that one; any other stop ends here, as before.
  top=$(git rev-parse --show-toplevel 2>/dev/null)
  sed -n 's/^+[0-9a-f]* //p' "${CLAUDE_PLUGIN_DATA:-/nonexistent}/own/$session" 2>/dev/null | grep -Fxvq -- "$top" || exit 0
  clean=1
fi
# No workspace signed in for this repository on this machine (none linked, or a .ergana not signed in): no
# check can run, so nothing is gated (0.21.5).
dir=$PWD
top=$(git rev-parse --show-toplevel 2>/dev/null)
. "$here/ergana-repo.sh"
ergana_find
ergana_signed_in || exit 0
# refuse: the refusal itself, one line
refuse() {
  . "$here/texts.sh"
  line=$(say stop_checking)
  # Hook feedback, not decision:block: Claude Code shows a block as "Stop hook reported a problem", while
  # additionalContext continues the turn the same way (stop_hook_active, the continuation cap) as a normal step
  # (0.21.0, John, 1 Dec 2026). Claude Code reads it on Stop from 2.1.163 and ignores it before, which would let
  # the stop through: with no version known from AI_AGENT (claude-code_2-1-333_..., which Claude Code sets for its
  # hooks), the stop is still blocked.
  feedback() {
    v=${AI_AGENT:-}
    case $v in claude-code_[0-9]*-[0-9]*-[0-9]*) ;; *) return 1 ;; esac
    v=${v#claude-code_}
    v=${v%%_*}
    major=${v%%-*} rest=${v#*-}
    minor=${rest%%-*} patch=${rest#*-}
    for n in "$major" "$minor" "$patch"; do case $n in '' | *[!0-9]*) return 1 ;; esac; done
    [ "$major" -gt 2 ] || { [ "$major" -eq 2 ] && { [ "$minor" -gt 1 ] || { [ "$minor" -eq 1 ] && [ "$patch" -ge 163 ]; }; }; }
  }
  if feedback; then
    printf '{"hookSpecificOutput":{"hookEventName":"Stop","additionalContext":"%s"}}\n' "$line"
  else
    printf '{"decision":"block","reason":"%s"}\n' "$line"
  fi
}
if [ -n "$clean" ]; then
  # Refused only on Ergana's own word, once per state of that checkout, within 6 s (ergana-hook.py at_stop=elsewhere): with no
  # answer, no python3 or an older Ergana, the stop goes through, as before.
  verdict=$(printf '%s' "$input" | python3 -I "$here/ergana-hook.py" check_done 7 at_stop=elsewhere 2>/dev/null)
  [ "$verdict" != '{"through":false}' ] || refuse
  exit 0
fi
sum=$("$here/fingerprint.sh" .) &&
  printf '%s' "$sum" | LC_ALL=C grep -Eq '^[0-9a-f]{64}$' || sum=unknown
# Without a data folder it can write, the stop cannot be refused once per fingerprint: it goes
# through rather than refuse forever (review R5).
data=${CLAUDE_PLUGIN_DATA:-}
[ -n "$data" ] && mkdir -p "$data/refused" 2>/dev/null || exit 0
checkout=$("$here/fingerprint.sh" --key .) &&
  [ "$(cat "$data/cleared/$session.$checkout" 2>/dev/null)" = "$sum" ] && exit 0
if printf '%s' "$input" | grep -Eq '"stop_hook_active"[[:space:]]*:[[:space:]]*true' &&
  [ "$(cat "$data/refused/$session" 2>/dev/null)" = "$sum" ]; then
  exit 0
fi
# Ergana decides whether the stop is refused (0.37.0): its check is due only when the session's change lands (a
# pull request open and not a draft, the change finished, a stop on the default branch), and at any other stop it
# answers through, so a stop during work costs the agent no turn. Only an exact {"through":true} lets the stop go and
# writes nothing (never `cleared`: a stop that was not due must be asked again once the change lands); an exact
# {"through":false} refuses; anything else (no network, a timeout, an older Ergana that refuses the field, an
# answer that is not that) is today's local rule: the stop passes when the checkout is as the session started it
# (the same fingerprint, or only a pull since then: own-work.py as-started, in what is left of the 15 seconds),
# else it is refused once per fingerprint. The call gets what is left of this hook's 15 seconds minus a margin;
# under 4 seconds left it is not made (a hook that is killed lets the stop through).
verdict=
now=$(date +%s 2>/dev/null)
left=
case "$started_at$now" in '' | *[!0-9]*) ;; *) left=$((14 - (now - started_at))) ;; esac
if [ -n "$left" ] && [ "$left" -ge 4 ] && command -v python3 >/dev/null 2>&1; then
  [ "$left" -le 10 ] || left=10
  started=$(cat "$data/start/$session" 2>/dev/null)
  printf '%s' "$started" | LC_ALL=C grep -Eq '^[0-9a-f]{64}$' && started=start_fingerprint=$started || started=
  # shellcheck disable=SC2086
  verdict=$(printf '%s' "$input" | python3 -I "$here/ergana-hook.py" check_done "$left" at_stop=true "fingerprint=$sum" $started 2>/dev/null)
fi
[ "$verdict" = '{"through":true}' ] && exit 0
as_started() {
  [ "$(cat "$data/start/$session" 2>/dev/null)" != "$sum" ] || return 0
  now=$(date +%s 2>/dev/null)
  case "$started_at$now" in '' | *[!0-9]*) return 1 ;; esac
  left=$((13 - (now - started_at)))
  [ "$left" -ge 1 ] || return 1
  [ "$left" -le 5 ] || left=5
  [ "$(python3 -I "$here/own-work.py" as-started "$session" "$PWD" "$sum" "$left" 2>/dev/null)" = yes ]
}
[ "$verdict" = '{"through":false}' ] || ! as_started || exit 0
find "$data/refused" -type f -mtime +30 -exec rm -f {} + 2>/dev/null
printf '%s\n' "$sum" >"$data/refused/$session" 2>/dev/null || exit 0
refuse
exit 0
