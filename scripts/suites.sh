#!/bin/sh
# Every tests/*.test.py and tests/*.test.sh, from the repository's root: ci.yml, macos-nightly.yml and
# scripts/preflight.sh run the suites through it. Exits 1 when one failed; its last line then names them.
#
# Several run side by side: half the machine's cores, four at most (the suites time what they test, and each starts
# processes of its own), or SUITES_AT_ONCE of them. A suite's output is shown whole, when it ends. Each one has an
# empty home folder of its own, so that none finds the developer's sign-in (#290). A suite shares nothing with the
# others: no fixed port, folder or lock.
#
# Interrupted, it stops the suites that run as Ctrl-C would, then by force after five seconds, and shows what they had
# written. POSIX sh, bash 3.2 included: no `wait -n`, so a finished suite is one whose `rc` file is there.
set -u
cores=$(getconf _NPROCESSORS_ONLN 2>/dev/null) || cores=1
half=$(((cores + 1) / 2))
at_once=${SUITES_AT_ONCE:-$((half < 4 ? half : 4))}
case $at_once in '' | *[!0-9]* | 0*) echo "SUITES_AT_ONCE: a number from 1, not \"$at_once\"" >&2; exit 2 ;; esac
PATH=$(sh "$(dirname "$0")/real-path.sh") || exit 1
export PATH

dir=$(mktemp -d) || exit 1
trap 'rm -rf "$dir"' EXIT
trap 'stop 130' INT
trap 'stop 143' TERM
trap 'stop 129' HUP
failed='' running='' count=0 last=0

# A suite leads a process group of its own, so that all it started can be stopped. The signals a shell ignores for its
# background commands, and Python for itself, are the suite's again.
lead='import os, signal, sys
os.setsid()
for name in ("SIGINT", "SIGQUIT", "SIGPIPE", "SIGXFSZ"):
    signal.signal(getattr(signal, name), signal.SIG_DFL)
with open(sys.argv[1], "w") as f:
    f.write(str(os.getpid()))
os.execvp(sys.argv[2], sys.argv[2:])'

# start <suite>: it runs in the background, everything about it in $dir/<its number>
start() {
  last=$((last + 1))
  at="$dir/$last"
  mkdir -p "$at/home"
  echo "$1" >"$at/name"
  date +%s >"$at/began"
  case $1 in *.py) with=python3 ;; *) with=sh ;; esac
  {
    HOME="$at/home" python3 -I -c "$lead" "$at/pid" "$with" "$1" >"$at/out" 2>&1 </dev/null
    echo $? >"$at/rc.new"
    mv "$at/rc.new" "$at/rc"
  } &
  running="$running $last"
  count=$((count + 1))
}

# show <number> <how it ended>
show() {
  title="$(cat "$dir/$1/name") ($2 $(($(date +%s) - $(cat "$dir/$1/began"))) s)"
  if [ -n "${GITHUB_ACTIONS:-}" ]; then echo "::group::$title"; else echo "== $title"; fi
  cat "$dir/$1/out"
  [ -z "$(tail -c 1 "$dir/$1/out")" ] || echo # its last line had no end
  [ -z "${GITHUB_ACTIONS:-}" ] || echo "::endgroup::"
}

# signal <number> <signal>: to the suite and all it started; whether anything was there to receive it
signal() { [ -s "$dir/$1/pid" ] && kill -s "$2" -- "-$(cat "$dir/$1/pid")" 2>/dev/null; }

stop() {
  trap '' INT TERM HUP
  tries=0
  while [ $tries -lt 25 ]; do
    alive=
    for n in $running; do
      [ ! -e "$dir/$n/rc" ] || ! signal "$n" 0 || alive=1
      [ -e "$dir/$n/rc" ] || alive=1
      if [ ! -e "$dir/$n/told" ] && signal "$n" INT; then : >"$dir/$n/told"; fi
    done
    [ -n "$alive" ] || break
    sleep 0.2
    tries=$((tries + 1))
  done
  for n in $running; do
    signal "$n" KILL
    show "$n" "stopped after"
  done
  echo "suites interrupted"
  exit "$1"
}

for t in tests/*.test.py tests/*.test.sh; do
  [ -f "$t" ] && set -- "$@" "$t"
done
while [ $# -gt 0 ] || [ $count -gt 0 ]; do
  while [ $# -gt 0 ] && [ $count -lt "$at_once" ]; do
    start "$1"
    shift
  done
  before=$count still=''
  for n in $running; do
    if [ ! -e "$dir/$n/rc" ]; then
      still="$still $n"
      continue
    fi
    count=$((count - 1))
    show "$n" "in"
    name=$(cat "$dir/$n/name")
    [ "$(cat "$dir/$n/rc")" = 0 ] || failed="$failed ${name#tests/}"
  done
  running=$still
  [ $count -lt $before ] || sleep 0.2
done
[ -z "$failed" ] || { echo "suites failed:$failed"; exit 1; }
