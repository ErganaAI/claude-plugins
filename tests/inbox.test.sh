#!/bin/sh
# plugins/ergana/scripts/inbox.sh, with a stub curl on PATH that records its arguments and answers
# the next status of a script (a line "<status> <body>" each call, the last one repeated):
#   sh tests/inbox.test.sh
set -u
here=$(cd "$(dirname "$0")/.." && pwd)
script="$here/plugins/ergana/scripts/inbox.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
failed=0
# A home of its own: the hook looks there for the widgets' scripts, and must never start the developer's own helper.
export HOME="$tmp/home" CLAUDE_PLUGIN_DATA="$tmp/data" ERGANA_INBOX_PAUSE=0 ERGANA_INBOX_BACKOFF=0
dir="$tmp/data/inbox"
mkdir -p "$dir" "$tmp/bin"
KEY=abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQ
printf '%s\n' "$KEY" >"$dir/s1.key"

# The stub: argv to $STUB/argv (one call per line), the n-th line of $STUB/script answers call n.
cat >"$tmp/bin/curl" <<'STUB'
#!/bin/sh
printf '%s\n' "$*" >>"$STUB/argv"
n=$(wc -l <"$STUB/argv" | tr -d ' ')
line=$(sed -n "${n}p" "$STUB/script")
[ -n "$line" ] || line=$(tail -n 1 "$STUB/script")
code=${line%% *}
body=
case $line in *' '*) body=${line#* } ;; esac
out= head=
while [ $# -gt 0 ]; do case $1 in -o) out=$2; shift ;; -D) head=$2; shift ;; esac; shift; done
# A listen answered 200 gives the words of $STUB/words and the headers of $STUB/head, when there are some.
if [ "$code" = 200 ] && [ -n "$head" ]; then
  [ ! -f "$STUB/head" ] || cp "$STUB/head" "$head"
  [ ! -f "$STUB/words" ] || { cp "$STUB/words" "$out"; out=; }
fi
[ -z "$out" ] || printf '%s' "$body" >"$out"
[ "$code" = fail ] && exit 7
printf '%s' "$code"
STUB
chmod +x "$tmp/bin/curl"
export PATH="$tmp/bin:$PATH"

expect() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: got '$2', want '$3'"; failed=1; fi; }
# run <session> <script lines...>: runs the listener, sets $rc, $out (stdout), $err (stderr), $STUB
run() {
  s=$1; shift
  runs=$((${runs:-0} + 1)); STUB="$tmp/stub.$runs"; export STUB
  mkdir -p "$STUB"; : >"$STUB/argv"
  printf '%s\n' "$@" >"$STUB/script"
  [ -z "${HEAD:-}" ] || printf "$HEAD" >"$STUB/head"
  [ -z "${WORDS:-}" ] || cp "$WORDS" "$STUB/words"
  out=$(printf '{"session_id":"%s"}' "$s" | sh "$script" 2>"$STUB/err"); rc=$?
  err=$(cat "$STUB/err")
}

run s1 '200 Ergana: a message is waiting. Call get_messages.'
expect 200-exit-2 "$rc" 2
expect 200-body-on-stderr "$err" 'Ergana: a message is waiting. Call get_messages.'
expect 200-stdout-empty "$out" ''
expect 200-pid-removed "$(ls "$dir" | grep -c pid)" 0
expect 200-header-removed "$(ls "$dir" | grep -c hdr)" 0
expect 200-one-call "$(wc -l <"$STUB/argv" | tr -d ' ')" 1
case $(cat "$STUB/argv") in *"https://app.ergana.ai/v1/relay/listen"*) echo "ok   url" ;; *) echo "FAIL url"; failed=1 ;; esac
case $(cat "$STUB/argv") in *"--max-time 260"*) echo "ok   max-time" ;; *) echo "FAIL max-time"; failed=1 ;; esac
case $(cat "$STUB/argv") in *"$KEY"*) echo "FAIL key-in-argv"; failed=1 ;; *) echo "ok   key-not-in-argv" ;; esac
case $(cat "$STUB/argv") in *" -H @"*"/s1.hdr "*) echo "ok   header-file" ;; *) echo "FAIL header-file: $(cat "$STUB/argv")"; failed=1 ;; esac
case $err$out in *"$KEY"*) echo "FAIL key-printed"; failed=1 ;; *) echo "ok   key-not-printed" ;; esac

case $(cat "$STUB/argv") in *"-H Ergana-Messages: text "*) echo "ok   asks-for-the-words" ;; *) echo "FAIL asks-for-the-words"; failed=1 ;; esac

# The wake-up carries the messages: printed whole, then confirmed, the header's name in any case.
A=01a285a5-c79e-715b-8bfc-d1bb4ae68775 B=01a285a6-4b52-76e3-830b-5b296b9fe967
WORDS="$tmp/words"; { printf 'SECRET-WORDS one\ntwo %%s "quoted"\n'; head -c 60000 /dev/zero | tr '\0' x; printf ' LAST'; } >"$WORDS"
# HEAD is set apart from a run, never as `HEAD=… run`: a Mac's sh (bash 3.2) keeps an assignment made for a function.
LISTED="HTTP/1.1 200 Connection established\r\nergana-messages: proxy\r\n\r\nHTTP/2 200 \r\nergana-messages: $A,$B\r\n\r\n"
HEAD=$LISTED
run s1 '200' '204'
expect words-exit-2 "$rc" 2
expect words-whole "$err" "$(cat "$WORDS")"
expect words-two-calls "$(wc -l <"$STUB/argv" | tr -d ' ')" 2
case $(sed -n 2p "$STUB/argv") in
  *"-H @"*"/s1.hdr "*"--data-raw $A,$B https://app.ergana.ai/v1/relay/given"*) echo "ok   words-confirmed" ;;
  *) echo "FAIL words-confirmed: $(sed -n 2p "$STUB/argv")"; failed=1 ;;
esac
case $(cat "$STUB/argv") in *SECRET-WORDS* | *"$KEY"*) echo "FAIL words-or-key-in-argv"; failed=1 ;; *) echo "ok   words-and-key-not-in-argv" ;; esac
expect words-no-file-left "$(ls "$dir" | grep -cE 'body|head|hdr|pid|owner')" 0

# A confirmation that fails is tried once more; Claude is woken either way, and Ergana gives the messages again.
run s1 '200' 'fail' '204'
expect confirm-retried "$rc:$(wc -l <"$STUB/argv" | tr -d ' ')" 2:3
run s1 '200' '503'
expect confirm-failed-still-wakes "$rc:$(wc -l <"$STUB/argv" | tr -d ' ')" 2:3
expect confirm-failed-words "$err" "$(cat "$WORDS")"
run s1 '200' '410'
expect confirm-refused-once "$rc:$(wc -l <"$STUB/argv" | tr -d ' ')" 2:2

# Ids that are no ids are never sent (a value that starts with @ would name a file), and the words are not cut.
for h in @/etc/passwd "$A,@/etc/passwd" '$(id)' "$A $B"; do
  HEAD="HTTP/2 200\r\nErgana-Messages: $h\r\n\r\n"
  run s1 '200' '204'
  expect "bad-ids-not-sent $h" "$rc:$(wc -l <"$STUB/argv" | tr -d ' '):${#err}" "2:1:$(wc -c <"$WORDS" | tr -d ' ')"
done

# A server that sends no words: its fixed signal, nothing to confirm.
HEAD='HTTP/2 200\r\ncontent-type: text/plain\r\n\r\n'
run s1 '200' '204'
expect old-server "$rc:$(wc -l <"$STUB/argv" | tr -d ' '):${#err}" 2:1:2000
HEAD=$LISTED

# Claude dies while the request is held: the messages are neither confirmed nor left on the disk.
cp "$tmp/bin/curl" "$tmp/bin/curl.real"
cat >"$tmp/bin/curl" <<'STUB'
#!/bin/sh
case "$*" in *listen*) : >"$STUB/held"; while [ ! -e "$STUB/go" ]; do sleep 0.1; done ;; esac
exec "$(dirname "$0")/curl.real" "$@"
STUB
chmod +x "$tmp/bin/curl"
STUB="$tmp/stub.gone"; export STUB; mkdir -p "$STUB"; : >"$STUB/argv"; printf '200\n204\n' >"$STUB/script"
printf "$HEAD" >"$STUB/head"; cp "$WORDS" "$STUB/words"
python3 - "$script" <<'PY' &
import subprocess, sys, time
p = subprocess.Popen(["/bin/sh", "-c", '"$0"; :', sys.argv[1]], stdin=subprocess.PIPE, start_new_session=True)
p.stdin.write(b'{"session_id":"s1"}'); p.stdin.close()
time.sleep(60)
PY
claude=$!
i=0; while [ ! -e "$STUB/held" ] && [ $i -lt 50 ]; do sleep 0.1; i=$((i + 1)); done
kill -9 "$claude"; wait "$claude" 2>/dev/null
: >"$STUB/go"
i=0; while [ -e "$dir/s1.pid" ] && [ $i -lt 50 ]; do sleep 0.1; i=$((i + 1)); done
expect claude-gone-not-confirmed "$(wc -l <"$STUB/argv" | tr -d ' ')" 1
expect claude-gone-no-file-left "$(ls "$dir" | grep -cE 'body|head|hdr|pid')" 0

# Told to stop during the confirmation: it finishes it, and still wakes Claude.
cat >"$tmp/bin/curl" <<'STUB'
#!/bin/sh
case "$*" in *given*) kill -TERM "$PPID"; kill -TERM "$(cat "$CLAUDE_PLUGIN_DATA/inbox/s1.pid")"; sleep 0.2 ;; esac
exec "$(dirname "$0")/curl.real" "$@"
STUB
run s1 '200' '204'
expect term-while-confirming "$rc:$(wc -l <"$STUB/argv" | tr -d ' ')" 2:2
mv "$tmp/bin/curl.real" "$tmp/bin/curl"
HEAD= WORDS=

# The words a listener killed at once left go at this session's next start, and another session's after a day.
for e in body head; do printf 'SECRET-WORDS' >"$dir/s1.$e"; printf 'SECRET-WORDS' >"$dir/old.$e"; touch -t 202601010000 "$dir/old.$e"; done
# Another session's recent files stay, though its pid is not seen here (the host's, or another container's), and so
# does its header file, whatever its age.
(exit 0) & unseen=$!; wait "$unseen"; echo "$unseen" >"$dir/far.pid"
for e in body head hdr; do printf 'kept' >"$dir/far.$e"; done; touch -t 202601010000 "$dir/far.hdr"
run s1 '200 x'
expect leftovers-removed "$(grep -l SECRET-WORDS "$dir"/* | wc -l | tr -d ' ')" 0
expect other-listener-files-kept "$(cat "$dir/far.body" "$dir/far.head" "$dir/far.hdr")" keptkeptkept
rm -f "$dir"/far.*

# H2: a test never reaches production: ERGANA_AUTH_TEST=1 with no ERGANA_ORIGIN, or one on app.ergana.ai,
# exits at once without calling curl; a test origin is the one called.
for o in '' https://app.ergana.ai https://APP.ergana.ai:443/; do
  ERGANA_AUTH_TEST=1 ERGANA_ORIGIN=$o run s1 '200 x'
  expect "test-mode-no-prod-$o" "$rc:$(wc -l <"$STUB/argv" | tr -d ' ')" 0:0
done
ERGANA_AUTH_TEST=1 ERGANA_ORIGIN=https://ergana.test/ run s1 '200 x'
case $(cat "$STUB/argv") in *"https://ergana.test/v1/relay/listen"*) echo "ok   test-origin-url" ;; *) echo "FAIL test-origin-url"; failed=1 ;; esac

# The header file holds the key, mode 0600, while the listener runs: a stub that looks at it.
cp "$tmp/bin/curl" "$tmp/bin/curl.real"
cat >"$tmp/bin/curl" <<'STUB'
#!/bin/sh
for a in "$@"; do case $a in @*) f=${a#@} ;; esac; done
printf '%s %s\n' "$(cat "$f")" "$(ls -l "$f" | cut -c1-10)" >"$STUB/hdr"
exec "$(dirname "$0")/curl.real" "$@"
STUB
run s1 '410'
expect header-content "$(cut -d' ' -f1-3 "$STUB/hdr")" "Authorization: Bearer $KEY"
expect header-mode "$(cut -d' ' -f4 "$STUB/hdr")" '-rw-------'
mv "$tmp/bin/curl.real" "$tmp/bin/curl"

# The Claude it works for died (here a process that starts it through a shell, as a hook, and is killed): the
# listener stops by itself, though Ergana still answers it.
STUB="$tmp/stub.orphan"; export STUB; mkdir -p "$STUB"; : >"$STUB/argv"; echo 204 >"$STUB/script"
ERGANA_INBOX_PAUSE=1 python3 - "$script" <<'PY' &
import subprocess, sys, time
p = subprocess.Popen(["/bin/sh", "-c", '"$0"; :', sys.argv[1]], stdin=subprocess.PIPE, start_new_session=True)
p.stdin.write(b'{"session_id":"s1"}'); p.stdin.close()
time.sleep(60)
PY
claude=$!
i=0; while [ ! -s "$dir/s1.pid" ] && [ $i -lt 50 ]; do sleep 0.1; i=$((i + 1)); done
listener=$(cat "$dir/s1.pid" 2>/dev/null)
sleep 2
expect owner-alive-listens "$(cat "$dir/s1.pid" 2>/dev/null)" "${listener:-none}"
kill -9 "$claude"; wait "$claude" 2>/dev/null
i=0; while [ -e "$dir/s1.pid" ] && [ $i -lt 50 ]; do sleep 0.1; i=$((i + 1)); done
expect owner-dead-stops "$(ls "$dir" | grep -c pid)" 0

# A resumed session takes over from the listener its dead Claude left in a call.
sleep 60 & orphan=$!
(exit 0) & dead=$!; wait "$dead"
echo "$orphan" >"$dir/s1.pid"; echo "$dead" >"$dir/s1.owner"
run s1 '200 x'
expect orphan-taken-over "$rc" 2
wait "$orphan" 2>/dev/null
expect orphan-stopped "$(kill -0 "$orphan" 2>/dev/null && echo runs)" ''

# A ps that does not know these options (busybox, Git Bash) never stops the listener.
printf '#!/bin/sh\necho "ps: unrecognized option" >&2\nexit 1\n' >"$tmp/bin/ps"; chmod +x "$tmp/bin/ps"
run s1 204 '200 x'
expect limited-ps-still-listens "$rc:$(wc -l <"$STUB/argv" | tr -d ' ')" 2:2
rm -f "$tmp/bin/ps"

run s1 '410'
expect 410-exit-0 "$rc" 0
expect 410-silent "$err" ''
expect 410-pid-removed "$(ls "$dir" | grep -c pid)" 0
run s1 '401'
expect 401-exit-0 "$rc" 0
run s1 '400'
expect 400-exit-0 "$rc" 0
# A key Ergana does not know any more is given to it again on the next report_step (relay-register.sh).
for c in 401 410; do : >"$dir/s1.registered"; run s1 "$c"; expect "$c-registers-again" "$(ls "$dir" | grep -c registered)" 0; done
: >"$dir/s1.registered"; run s1 '200 x'; expect 200-stays-registered "$(ls "$dir" | grep -c registered)" 1
rm -f "$dir/s1.registered"

run s1 '204' '204' '204' '200 wake'
expect 204-reconnects "$(wc -l <"$STUB/argv" | tr -d ' ')" 4
expect 204-then-200-exit-2 "$rc" 2
expect 204-then-200-body "$err" wake

run s1 '503' 'fail' '204' '200 later'
expect backoff-keeps-trying "$(wc -l <"$STUB/argv" | tr -d ' ')" 4
expect backoff-then-200 "$rc" 2

# No key file, a malformed one, no session: exits 0 at once without calling curl.
run nokey '200 x'
expect no-key-exit "$rc" 0
expect no-key-no-call "$(wc -l <"$STUB/argv" | tr -d ' ')" 0
printf 'short\n' >"$dir/bad.key"
run bad '200 x'
expect bad-key-no-call "$(wc -l <"$STUB/argv" | tr -d ' ')" 0
STUB="$tmp/none"; mkdir -p "$STUB"; : >"$STUB/argv"; : >"$STUB/script"; export STUB
printf '{}' | sh "$script" 2>/dev/null; expect no-session-exit "$?" 0

# The lock: a live listener makes a second start exit 0 at once, and its pid file stays.
sleep 30 & live=$!
printf '%s\n' "$live" >"$dir/s1.pid"
run s1 '200 x'
expect lock-second-exits-0 "$rc" 0
expect lock-no-call "$(wc -l <"$STUB/argv" | tr -d ' ')" 0
expect lock-pid-kept "$(cat "$dir/s1.pid")" "$live"
kill "$live" 2>/dev/null; wait "$live" 2>/dev/null
# A stale pid file (no such process) is replaced.
printf '%s\n' "$live" >"$dir/s1.pid"
run s1 '200 x'
expect stale-pid-listens "$rc" 2

# A real second start while the first holds a request: the first is stuck in a slow curl.
cat >"$tmp/bin/curl" <<'STUB'
#!/bin/sh
printf 'x\n' >>"$STUB/argv"
sleep 30
STUB
STUB="$tmp/stub.lock"; export STUB; mkdir -p "$STUB"; : >"$STUB/argv"
printf '{"session_id":"s1"}' | sh "$script" 2>/dev/null & first=$!
i=0; while [ ! -s "$STUB/argv" ] && [ $i -lt 50 ]; do sleep 0.1; i=$((i + 1)); done
printf '{"session_id":"s1"}' | sh "$script" 2>/dev/null; expect lock-live-second-exits-0 "$?" 0
expect lock-live-one-curl "$(wc -l <"$STUB/argv" | tr -d ' ')" 1
kill "$first" 2>/dev/null; wait "$first" 2>/dev/null
sleep 0.3
expect killed-pid-removed "$(ls "$dir" | grep -c 's1.pid')" 0
expect killed-header-removed "$(ls "$dir" | grep -c 's1.hdr')" 0
exit $failed
