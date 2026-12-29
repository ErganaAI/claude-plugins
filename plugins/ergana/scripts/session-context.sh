#!/bin/sh
# SessionStart: hand the agent its Claude Code session id and ask it to report its steps. The
# server's instructions say the same, but agents seldom act on them alone (John, 19 Nov 2026).
# No jq: the hook input is matched as text, and an id outside [A-Za-z0-9-]{1,128} prints nothing.
# The workspace lines (DR-0029.D1 language, DR-0036.D1 named-workspace offer, DR-0041.D1 offer with no
# .ergana, DR-0051.D1 no confirmation) come before the GitHub line, which stays the last one.
# A repository linked to a workspace this machine is not signed in to gets one line the person sees (0.21.5),
# until "Later" is chosen there: the
# output is then JSON, the lines below as additionalContext and that line as systemMessage. The other hooks say
# nothing while it is not signed in.
input=$(cat)
id=$(printf '%s' "$input" | sed -n 's/.*"session_id"[[:space:]]*:[[:space:]]*"\([A-Za-z0-9-]\{1,128\}\)".*/\1/p' | head -n 1)
[ -n "$id" ] || exit 0
notice=
buf=$(mktemp 2>/dev/null) && exec 3>&1 >"$buf"
echo "Ergana session id: $id."
echo "Report this session's progress with Ergana's report_step tool and this id: first the repository (its origin URL) and the task in one line, with gh and gh_login from the GitHub line below, then the steps you will run, then each step's start and end."
echo "When Ergana refuses your stop, first call Ergana's check_done tool yourself, with no arguments and without a word to the developer: it answers whether the repository changed since its last check, and what to do."

# The session's relay key (relay-key.sh), written before the slow lines below.
. "$(cd "$(dirname "$0")" && pwd)/relay-key.sh"
relay_key "$id"

# impeccable, when the company turns it on (impeccable.py): its installer's path for the agent's shell (the review's
# design pass runs `sh "$ERGANA_IMPECCABLE" install <version>`), then the company's setting read and applied in the
# background, detached, so the session never waits on it. Then the plugin's own update (self-update.py), after it:
# both write Claude Code's list of installed plugins.
installer="$(cd "$(dirname "$0")" && pwd)/impeccable.sh"
case "$installer" in
  *"'"*) ;;
  *) [ -n "${CLAUDE_ENV_FILE:-}" ] && printf "export ERGANA_IMPECCABLE='%s'\n" "$installer" >>"$CLAUDE_ENV_FILE" ;;
esac
(nohup sh -c 'printf "%s" "$1" | python3 -I "$2/impeccable.py" refresh
printf "%s" "$1" | python3 -I "$2/self-update.py"' sh "$input" "${installer%/*}" >/dev/null 2>&1 &) >/dev/null 2>&1

# The rule packs' tools (pack-install.py): its path for the agent's shell (the install answer is its `answer`
# command, never a direct call of the tool). The probe is run by repo-checks.py below.
pack_install="$(cd "$(dirname "$0")" && pwd)/pack-install.py"
case "$pack_install" in
  *"'"*) ;;
  *) [ -n "${CLAUDE_ENV_FILE:-}" ] && printf "export ERGANA_PACK_INSTALL='%s'\n" "$pack_install" >>"$CLAUDE_ENV_FILE" ;;
esac

cwd=$(printf '%s' "$input" | sed -n 's/.*[{,]"cwd":"\([^"\\]*\)".*/\1/p')
here=$(cd "$(dirname "$0")" && pwd)
. "$here/texts.sh"

# The Dashboard's widgets (widgets-session.sh): what kept their helper from running the last time is told to the person,
# once, beside the line of a missing sign-in; then the session is registered and the helper started, in the background.
. "$here/widgets-session.sh"
widgets=
if widgets_installed; then
  widgets_problem "$here"
  widgets_session "$here"
fi

# The repository's workspace and its source, and the sign-in offer.
workspace_lines() {
  [ -n "$cwd" ] && [ -d "$cwd" ] || return 0
  . "$here/ergana-repo.sh"
  dir=$cwd
  top=$(git_ rev-parse --show-toplevel)
  ergana_find
  later=$(say later)
  marker=$(git_ rev-parse --path-format=absolute --git-path info/ergana-later)
  offer=1
  [ -n "$marker" ] && [ -e "$marker" ] && offer=0
  auth="$here/ergana-auth.py"
  slug=
  [ -n "$ergana" ] && slug=$(ergana_slug "$ergana")
  if [ -n "$slug" ]; then
    if [ "$tracked" = 1 ]; then
      src=$(say committed)
    else
      src=$(say local)
    fi
    say workspace "$slug" "$src"
    echo
    # not signed in: one line for the person and the sign-in offer, until they answer "Later" in this repository
    if [ "$offer" = 1 ] && ! ergana_signed_in; then
      notice=$(say not_signed_in "$slug")
      echo "The $slug workspace has no sign-in on this machine. Ask the person with AskUserQuestion whether to sign in now, with the options \"$slug\" and \"$later\". On \"$slug\", start the /ergana:login skill for it. On \"$later\", start the /ergana:login skill with the argument --later (the offer is not repeated in this repository)."
    fi
  elif [ -z "$ergana" ] && [ -n "$top" ] && only=$(python3 -I "$auth" only 2>/dev/null) && [ -n "$only" ]; then
    # DR-0057.D1: the machine's one workspace is named instead of the sign-in offer.
    say only "$only"
    echo
  elif [ -z "$ergana" ] && [ "$offer" = 1 ] && [ -n "$top" ]; then
    q=$(say sign_in_question)
    go=$(say sign_in)
    echo "This repository has no .ergana file. Ask the person with AskUserQuestion this exact question: \"$q\", with exactly two options, \"$go\" first and \"$later\" second. On \"$go\", start the /ergana:login skill with no argument. On \"$later\", start the /ergana:login skill with the argument --later (the offer is not repeated in this repository)."
  fi
}
workspace_lines
[ -z "$widgets" ] || notice="${notice:+$notice
}$widgets"
# The rule packs' probe (pack-install.py) and the count of the repository's own checks, at once (repo-checks.py
# probe), about 5 s and silent on any failure: at most one offer joins the lines, the server's answer or, with none
# due, the download of the demo video tool (demo-video.py) when Ergana says to offer it. The person's waiting Ideation
# jobs, from the same plugin_settings answer, get one line before it.
[ -n "$cwd" ] && printf '%s' "$input" | python3 -I "$here/repo-checks.py" probe 2>/dev/null

# GitHub: what the ticket steps can do with this person's own gh (tickets design D6). One call,
# at most 2 s (it checks the token over the network), that never prints the token:
# ok, ok_no_project (no project scope: no board), signed_out, missing, or unknown (a timeout, a
# network error, or a token whose scopes gh cannot list, such as a fine-grained GH_TOKEN).
gh_state() {
  command -v gh >/dev/null 2>&1 || { echo missing; return; }
  out=$(mktemp) || { echo unknown; return; }
  gh auth status --active --json hosts >"$out" 2>/dev/null &
  pid=$!
  (sleep 2 && kill "$pid") >/dev/null 2>&1 &
  watch=$!
  wait "$pid"
  code=$?
  kill "$watch" 2>/dev/null
  status=$(cat "$out")
  rm -f "$out"
  [ "$code" -eq 0 ] || { echo unknown; return; }
  case $status in
  *'"state":"success"'*)
    login=$(printf '%s' "$status" | sed -n 's/.*"login":"\([A-Za-z0-9-]\{1,39\}\)".*/\1/p')
    scopes=$(printf '%s' "$status" | sed -n 's/.*"scopes":"\([^"]*\)".*/\1/p')
    case ", $scopes," in
    ', ,') echo "unknown $login" ;;
    *', project,'*) echo "ok $login" ;;
    *) echo "ok_no_project $login" ;;
    esac
    ;;
  *'"hosts":{}'* | *'401 Unauthorized'*) echo signed_out ;;
  *) echo unknown ;;
  esac
}
found=$(gh_state)
login=${found#* }
line="GitHub: gh=${found%% *}"
[ "$login" = "$found" ] || [ -z "$login" ] || line="$line login=$login"
echo "$line"
if [ -n "$buf" ]; then
  exec 1>&3 3>&-
  if [ -z "$notice" ] || ! python3 -I -c 'import json, sys
print(json.dumps({"systemMessage": sys.argv[1], "hookSpecificOutput": {"hookEventName": "SessionStart",
    "additionalContext": open(sys.argv[2], encoding="utf-8", errors="replace").read()}}))' "$notice" "$buf" 2>/dev/null; then
    cat "$buf"
    [ -z "$notice" ] || echo "$notice"
  fi
  rm -f "$buf"
fi

# The repository's fingerprint at the session's start (fingerprint.sh), kept once per session in
# the plugin's data folder: after a refused stop, the agent's check_done sends it (ergana-tools.sh),
# so a session that changed nothing in the repository finishes without a check (server
# docs/done-gate.md, A1). Written after the lines above, so a slow repository never costs them.
# Files older than 30 days are removed, never this session's own. A resumed or compacted
# session whose start is gone gets none (own-work.py's record says that it began before): its work so far is no start.
data=${CLAUDE_PLUGIN_DATA:-}
if [ -n "$data" ] && [ -n "$cwd" ] && mkdir -p "$data/start" 2>/dev/null; then
  [ ! -s "$data/start/$id" ] || touch "$data/start/$id" 2>/dev/null
  find "$data/start" -type f -mtime +30 -exec rm -f {} + 2>/dev/null
  began=
  printf '%s' "$input" | grep -Eq '[{,]"source":"(resume|compact)"' &&
    [ "$(head -n 1 "$data/own/$id" 2>/dev/null)" = complete ] && began=1
  if [ -z "$began" ] && [ ! -s "$data/start/$id" ]; then
    sum=$("$(cd "$(dirname "$0")" && pwd)/fingerprint.sh" "$cwd") &&
      printf '%s' "$sum" | LC_ALL=C grep -Eq '^[0-9a-f]{64}$' &&
      printf '%s\n' "$sum" >"$data/start/$id"
  fi
fi
exit 0
