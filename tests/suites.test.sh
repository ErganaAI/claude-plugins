#!/bin/sh
# scripts/suites.sh on throwaway suites: how many run at once, each one's output whole, the exit status and the last
# line, a home folder of its own, and nothing left when it is interrupted:
#   sh tests/suites.test.sh
set -u
here=$(cd "$(dirname "$0")/.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
failed=0
unset GITHUB_ACTIONS SUITES_AT_ONCE
export MARKS="$tmp/marks"
expect() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: got '$2', want '$3'"; failed=1; fi; }
# fresh: an empty repository with the two scripts; suite <file>: a suite of it, from the standard input
fresh() {
  rm -rf "$tmp/repo" "$MARKS"
  mkdir -p "$tmp/repo/scripts" "$tmp/repo/tests" "$MARKS"
  cp "$here/scripts/suites.sh" "$here/scripts/real-path.sh" "$tmp/repo/scripts/"
  cd "$tmp/repo" || exit 1
}
suite() { cat >"tests/$1"; }
# How many suites run while this one does, itself included, kept as one line of $MARKS/most.
COUNTS='mkdir "$MARKS/in.$$"; sleep 0.6; ls "$MARKS" | grep -c "^in" >>"$MARKS/most"; sleep 0.6; rmdir "$MARKS/in.$$"'
most() { sort -n "$MARKS/most" | tail -n 1; }

fresh
for n in 1 2 3 4 5; do echo "$COUNTS" | suite "$n.test.sh"; done
SUITES_AT_ONCE=1 sh scripts/suites.sh >"$tmp/out"
expect one-at-once "$? $(most) $(wc -l <"$MARKS/most" | tr -d ' ')" "0 1 5"
rm "$MARKS/most"
SUITES_AT_ONCE=3 sh scripts/suites.sh >"$tmp/out"
expect three-at-once "$? $(most) $(wc -l <"$MARKS/most" | tr -d ' ')" "0 3 5"
expect says-each-start "$(grep -c '^-- tests/[1-5].test.sh starts$' "$tmp/out")" 5
for bad in 0 x -1 03; do
  SUITES_AT_ONCE=$bad sh scripts/suites.sh >/dev/null 2>&1
  expect "refused-$bad" $? 2
done

# Two suites that wait for each other write in turns; each one's lines stay together, the failed ones are named.
fresh
turns='[ "$HOME" != "'"$HOME"'" ] && [ -z "$(ls -A "$HOME")" ] && echo "home $HOME"
echo "$0 one"; : >"$MARKS/$(basename "$0")"
i=0; until [ "$(ls "$MARKS" | wc -l)" -eq 2 ] || [ $i -gt 100 ]; do sleep 0.1; i=$((i + 1)); done
echo "$0 two" >&2; exit 3'
echo "$turns" | suite a.test.sh
echo "$turns" | suite b.test.sh
echo 'print("python", end="")' | suite c.test.py
SUITES_AT_ONCE=2 sh scripts/suites.sh >"$tmp/out" 2>"$tmp/err"
expect failed-status $? 1
expect nothing-aside "$(cat "$tmp/err")" ""
case $(tail -n 1 "$tmp/out") in
  "suites failed: a.test.sh b.test.sh" | "suites failed: b.test.sh a.test.sh") echo "ok   last-line-names-them" ;;
  *) echo "FAIL last-line-names-them: $(tail -n 1 "$tmp/out")"; failed=1 ;;
esac
for s in a b; do
  expect "whole-output-$s" "$(grep -A 3 "^== tests/$s.test.sh (in [0-9]* s)$" "$tmp/out" | sed '1d;s/^home .*/home/')" \
    "home
tests/$s.test.sh one
tests/$s.test.sh two"
done
expect homes-of-their-own "$(grep '^home ' "$tmp/out" | sort -u | wc -l | tr -d ' ')" 2
GITHUB_ACTIONS=true SUITES_AT_ONCE=2 sh scripts/suites.sh >"$tmp/out"
expect groups "$(grep -c '^::group::tests/' "$tmp/out") $(grep -c '^::endgroup::$' "$tmp/out")" "3 3"

# A suite has the signals of one started by hand, and an empty standard input.
fresh
suite s.test.py <<'PY'
import signal, sys
assert signal.getsignal(signal.SIGINT) is signal.default_int_handler and sys.stdin.read() == ""
PY
echo 'yes | head -n 1 >/dev/null; sh -c "kill -PIPE \$\$"; [ $? -gt 128 ]' | suite p.test.sh
sh scripts/suites.sh >"$tmp/out"
expect signals-and-input $? 0

# Interrupted: a suite that cleans up after itself does, one that ignores it is stopped, and so is what they started.
fresh
suite clean.test.py <<'PY'
import os, subprocess, time
marks = os.environ["MARKS"]
child = subprocess.Popen(["sleep", "300"], start_new_session=True)
try:
    print("half-way", flush=True)
    with open(marks + "/clean", "w") as f:
        f.write("%d %d" % (os.getpid(), child.pid))
    time.sleep(300)
finally:
    child.kill()
    open(marks + "/cleaned", "w").close()
PY
suite deaf.test.sh <<'SH'
trap '' INT TERM
sleep 300 &
echo "$$ $!" >"$MARKS/deaf"
wait
SH
SUITES_AT_ONCE=2 sh scripts/suites.sh >"$tmp/out" 2>&1 &
pid=$!
i=0
until { [ -s "$MARKS/clean" ] && [ -s "$MARKS/deaf" ]; } || [ $i -gt 300 ]; do sleep 0.1; i=$((i + 1)); done
kill -s TERM "$pid"
wait "$pid"
expect interrupted-status $? 143
expect interrupted-cleans-up "$(ls "$MARKS" | grep -c '^cleaned$')" 1
expect interrupted-shows-output "$(grep -c '^half-way$' "$tmp/out") $(tail -n 1 "$tmp/out")" "1 suites interrupted"
sleep 0.5
left=
for p in $(cat "$MARKS/clean" "$MARKS/deaf"); do kill -0 "$p" 2>/dev/null && left="$left $p"; done
expect interrupted-nothing-left "$left" ""

# Interrupted as Ctrl-C does it under scripts/preflight.sh: what reads the output (tee) dies first. Two suites that
# ignore the interruption are stopped all the same, and the temporary folder goes. Then the reader alone dies: the
# next line written has nobody to read it, which stops the suites too.
round=0
deaf() {
  fresh
  round=$((round + 1)) # a pipe of its own each time
  for n in 1 2; do
    suite "deaf$n.test.sh" <<'SH'
trap '' INT TERM
echo "$HOME" >"$MARKS/home"
echo $$ >"$MARKS/$(basename "$0")"
i=0; while [ $i -lt 300 ]; do sleep 0.1; i=$((i + 1)); done
SH
  done
  echo 'until [ -e "$MARKS/end" ]; do sleep 0.1; done' | suite short.test.sh
  mkfifo "$tmp/pipe$round"
  cat "$tmp/pipe$round" >/dev/null &
  reader=$!
  SUITES_AT_ONCE=3 sh scripts/suites.sh >"$tmp/pipe$round" 2>/dev/null &
  pid=$!
  i=0
  until [ "$(ls "$MARKS" | grep -c "^deaf")" -eq 2 ] || [ $i -gt 300 ]; do sleep 0.1; i=$((i + 1)); done
  kill -s KILL "$reader"
  wait "$reader" 2>/dev/null
}
# nothing_left <name>: no deaf suite, no temporary folder
nothing_left() {
  sleep 0.5
  left=
  for p in $(cat "$MARKS"/deaf*); do kill -0 "$p" 2>/dev/null && left="$left $p" && kill -s KILL "$p"; done
  [ ! -e "$(cat "$MARKS/home")" ] || left="$left $(cat "$MARKS/home")"
  expect "$1" "$(ls "$MARKS" | grep -c '^deaf')$left" 2
}
deaf
kill -s TERM "$pid"
wait "$pid"
expect no-reader-status $? 143
nothing_left no-reader-nothing-left
deaf
: >"$MARKS/end"
i=0
while kill -0 "$pid" 2>/dev/null && [ $i -lt 150 ]; do sleep 0.1; i=$((i + 1)); done
nothing_left reader-gone-nothing-left

# The shell that waits for a suite is killed, so nobody writes how the suite ended: it counts as failed, and is stopped.
fresh
suite lost.test.py <<'PY'
import os, signal, time
with open(os.environ["MARKS"] + "/lost", "w") as f:
    f.write(str(os.getpid()))
os.kill(os.getppid(), signal.SIGKILL)
time.sleep(30)
PY
echo : | suite other.test.sh
sh scripts/suites.sh >"$tmp/out" 2>&1 &
pid=$!
i=0
while kill -0 "$pid" 2>/dev/null && [ $i -lt 100 ]; do sleep 0.1; i=$((i + 1)); done
kill -s TERM "$pid" 2>/dev/null
wait "$pid"
expect lost-status $? 1
expect lost-named "$(tail -n 1 "$tmp/out")" "suites failed: lost.test.py"
expect lost-nothing-left "$(kill -0 "$(cat "$MARKS/lost")" 2>/dev/null && echo alive)" ""
exit $failed
