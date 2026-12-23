#!/bin/sh
# Stop (async, asyncRewake): the session's listener. While the session is idle, it holds Ergana's
# GET /v1/relay/listen with the session's relay key (inbox/<session>.key, made by relay-key.sh at
# session start or on the session's next Ergana tool call, and registered after report_step or
# get_messages, by relay-register.sh). Without a key it exits 0 at once: it cannot register one itself.
# When something waits for the session, Ergana answers 200 with the messages themselves (asked for with
# Ergana-Messages: text) and their ids in the response header Ergana-Messages. They are printed on stderr, then
# confirmed with POST /v1/relay/given, and the script exits 2, which wakes Claude with them. Only a confirmed message
# counts as given: when the confirmation fails, or Claude is gone, Ergana gives it again. A 200 without that header
# is Ergana's fixed signal (an older server, or a text too long): Claude then calls get_messages.
# Any other end exits 0, which wakes nothing.
#   204  nothing in 240 s: call again after a pause     401/410/400  stop (unknown key, ended, bad call)
#   503, a network error: back off 5 s, doubling to 5 min
# hooks.json gives this hook a timeout of 2,000,000 s (23 days): Claude Code ends an asyncRewake hook at its
# timeout, 600 s when none is set, and an idle session could not be woken after that (0.30.0). Claude Code's
# timer holds at most 2^31 ms (24.8 days). So the listener looks itself, before each call, whether its Claude
# still runs, and exits when it does not: a crashed one would stay reachable, its messages read by nobody.
# One listener per session: inbox/<session>.pid; a live one makes a new start exit 0 at once. The
# key goes to curl in a 0600 header file (-H @file), never on its command line, and is never
# printed. No jq: the hook input is matched as text.
# The base URL is fixed (the MCP server's origin); ERGANA_ORIGIN overrides it only with
# ERGANA_AUTH_TEST=1, as in ergana-auth.py, and a test never reaches production: with ERGANA_AUTH_TEST=1
# and no ERGANA_ORIGIN, or one on app.ergana.ai, the listener exits at once. ERGANA_INBOX_PAUSE and ERGANA_INBOX_BACKOFF (seconds)
# are for the tests.
input=$(cat)
# First, whatever comes of the listener: a session open since before the first widget's script was installed is
# registered for the widgets' helper, in the background (widgets-session.sh).
here=$(cd "$(dirname "$0")" && pwd)
. "$here/widgets-session.sh"
! widgets_installed || widgets_session "$here" missing
# This session's process, re-sent until Ergana stored it (session-proof.py), in the background and silent.
(printf '%s' "$input" | python3 -I "$here/session-proof.py" resend >/dev/null 2>&1 &) >/dev/null 2>&1
session=$(printf '%s' "$input" | sed -n 's/.*[{,]"session_id"[[:space:]]*:[[:space:]]*"\([A-Za-z0-9_-]\{1,128\}\)".*/\1/p' | head -n 1)
[ -n "$session" ] && [ -n "${CLAUDE_PLUGIN_DATA:-}" ] || exit 0
dir=$CLAUDE_PLUGIN_DATA/inbox
key=$(cat "$dir/$session.key" 2>/dev/null)
printf '%s' "$key" | LC_ALL=C grep -Eq '^[A-Za-z0-9_-]{43}$' || exit 0
base=https://app.ergana.ai
. "$(cd "$(dirname "$0")" && pwd)/ergana-repo.sh"
if test_off_prod; then
  echo "Ergana › test mode: never production, ERGANA_ORIGIN must name a test server" >&2
  exit 0
fi
[ "${ERGANA_AUTH_TEST:-}" = 1 ] && base=${ERGANA_ORIGIN%/}
pause=${ERGANA_INBOX_PAUSE:-2}
backoff=${ERGANA_INBOX_BACKOFF:-5}
cap=300

# runs, and the Claude this listener works for ($owner): empty when it cannot be known, and then never checked.
. "$(cd "$(dirname "$0")" && pwd)/claude-process.sh"
claude_process

pidfile=$dir/$session.pid
old=$(cat "$pidfile" 2>/dev/null)
case $old in
  '' | *[!0-9]*) ;;
  *)
    if runs "$old"; then
      # A listener whose Claude died, still in its last call: this session, resumed, takes over.
      was=$(cat "$dir/$session.owner" 2>/dev/null)
      case $was in '' | *[!0-9]*) exit 0 ;; esac
      runs "$was" && exit 0
      kill "$old" 2>/dev/null
      i=0
      while runs "$old" && [ "$i" -lt 5 ]; do sleep 1; i=$((i + 1)); done
    fi ;;
esac
umask 077
rm -f "$pidfile"
# noclobber: of two starts racing, one creates the file and the other exits.
(set -C; printf '%s\n' "$$" >"$pidfile") 2>/dev/null || exit 0

printf '%s\n' "$owner" >"$dir/$session.owner"

# The words a killed listener left: this session's go before each call (below), another's after a day. Its pid says
# nothing here: the folder may be shared with the host or another container, whose processes cannot be seen. A live
# listener writes these files anew every few minutes. Never a .hdr, which a listener writes once.
find "$dir" -type f \( -name '*.body' -o -name '*.head' \) -mtime +0 -exec rm -f {} + 2>/dev/null

hdr=$dir/$session.hdr
body=$dir/$session.body
head=$dir/$session.head
cpid=
cleanup() {
  [ -z "$cpid" ] || kill "$cpid" 2>/dev/null
  # Another listener may have taken over: the files are then its own.
  [ "$(cat "$pidfile" 2>/dev/null)" = "$$" ] && rm -f "$hdr" "$body" "$body.code" "$head" "$dir/$session.owner" "$pidfile"
}
trap cleanup EXIT
trap 'exit 0' HUP INT TERM
printf 'Authorization: Bearer %s\n' "$key" >"$hdr" || exit 0
chmod 600 "$hdr" 2>/dev/null
key=

# A sleep that a signal can interrupt.
nap() { sleep "$1" & cpid=$!; wait "$cpid"; cpid=; }

# Whether the Claude this listener works for still runs, or cannot be known.
claude_runs() { [ -z "$owner" ] || runs "$owner"; }

# The value of the Ergana-Messages header of the last response (a proxy's own comes first), in any case.
listed() {
  awk '{ sub(/\r$/, "") }
    /^HTTP\// { found = ""; next }
    tolower($0) ~ /^ergana-messages:/ { found = $0; sub(/^[^:]*:[ \t]*/, "", found); sub(/[ \t]+$/, "", found) }
    END { print found }' "$head" 2>/dev/null
}

# Tells Ergana the messages $1 were handed over. Only ids ever go on the command line (--data-raw: a value that
# starts with @ is never read as a file), never a message's words.
confirm() {
  printf '%s' "$1" | LC_ALL=C grep -Eq '^[0-9a-fA-F-]{36}(,[0-9a-fA-F-]{36})*$' || return 0
  for _ in 1 2; do
    claude_runs || exit 0
    case $(curl -sS -o /dev/null -w '%{http_code}' --max-time 5 -H @"$hdr" -H 'Content-Type: text/plain' \
      --data-raw "$1" "$base/v1/relay/given" 2>/dev/null) in
      204 | 400 | 401 | 410) return 0 ;;
    esac
  done
}

while :; do
  claude_runs || exit 0
  rm -f "$body" "$head"
  # A little over the server's 240 s hold.
  curl -sS -o "$body" -w '%{http_code}' --max-time 260 -H @"$hdr" -H 'Ergana-Messages: text' -D "$head" "$base/v1/relay/listen" >"$body.code" 2>/dev/null &
  cpid=$!
  wait "$cpid"
  rc=$?
  cpid=
  code=$(cat "$body.code" 2>/dev/null)
  rm -f "$body.code"
  [ "$rc" -eq 0 ] || code=000
  case $code in
    200)
      # Nobody left to read it: not confirmed, so Ergana gives it to another session, or to this one resumed.
      claude_runs || exit 0
      ids=$(listed)
      if [ -z "$ids" ]; then
        # Ergana's fixed signal, capped.
        head -c 2000 "$body" >&2
        printf '\n' >&2
        exit 2
      fi
      # Handed over, then confirmed, with nothing between the two to stop it.
      trap '' HUP INT TERM PIPE
      { cat "$body" && printf '\n'; } >&2 2>/dev/null || exit 0
      confirm "$ids"
      exit 2 ;;
    204) backoff=${ERGANA_INBOX_BACKOFF:-5}; nap "$pause" ;;
    # Ergana does not know this key any more: relay-register.sh gives it again after the next report_step.
    401 | 410 | 400) rm -f "$dir/$session.registered"; exit 0 ;;
    *)
      nap "$backoff"
      backoff=$((backoff * 2))
      [ "$backoff" -le "$cap" ] || backoff=$cap ;;
  esac
done
