#!/bin/sh
# Every tests/*.test.py and tests/*.test.sh, from the repository's root: ci.yml, macos-nightly.yml and
# scripts/preflight.sh run the suites through it. Exits 1 when one failed; its last line then names them.
#
# Several run side by side: half the machine's cores, four at most (the suites time what they test, and each starts
# processes of its own), or SUITES_AT_ONCE of them. A suite's output is shown whole, when it ends. Each one has an
# empty home folder of its own, so that none finds the developer's sign-in (#290). A suite shares nothing with the
# others: no fixed port, folder or lock.
#
# Interrupted, or with nobody left to read its output, it stops the suites that run as Ctrl-C would, then by force after
# five seconds, and shows what they had written. Only SIGKILL gives it no time to: the suites that run then finish on
# their own. POSIX sh, bash 3.2 included: no `wait -n`, so a finished suite is one whose `rc` file is there.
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
trap '' PIPE # a line nobody can read makes `say` stop the suites: a trap would run inside that very write
failed='' running='' stopping='' gone='' count=0 last=0

# A suite leads a process group of its own, so that all it started can be stopped. The signals a shell ignores for its
# background commands, and Python for itself, are the suite's again.
lead='import os, signal, sys
os.setsid()
for name in ("SIGINT", "SIGQUIT", "SIGPIPE", "SIGXFSZ"):
    signal.signal(getattr(signal, name), signal.SIG_DFL)
with open(sys.argv[1], "w") as f:
    f.write(str(os.getpid()) + "\n")
os.execvp(sys.argv[2], sys.argv[2:])'

# say <line>: with nobody left to read it, the suites are stopped and nothing more is written
say() {
  if [ -z "$gone" ] && ! echo "$1" 2>/dev/null; then
    gone=1
    [ -n "$stopping" ] || stop 141
  fi
}

# start <suite>: it runs in the background, everything about it in $dir/<its number>
start() {
  last=$((last + 1))
  at="$dir/$last"
  mkdir -p "$at/home"
  echo "$1" >"$at/name"
  date +%s >"$at/began"
  : >"$at/out"
  case $1 in *.py) with=python3 ;; *) with=sh ;; esac
  say "-- $1 starts"
  running="$running $last" # before it runs: an interruption in between must find it
  count=$((count + 1))
  {
    HOME="$at/home" python3 -I -c "$lead" "$at/pid" "$with" "$1" >"$at/out" 2>&1 </dev/null
    echo $? >"$at/rc.new"
    mv "$at/rc.new" "$at/rc"
  } &
  eval "waits_$last=\$!" # not in a file, which a full disk would lose too
}

# value <number> <file>: into $value. No `$(cat ...)`: in bash 3.2 the text of a failed `echo` ends up in the next one.
value() { value='' && [ -s "$dir/$1/$2" ] && read -r value <"$dir/$1/$2"; }

# ended <number>: its `rc` is there, or never will be: the shell that waits for it is gone (killed, a full disk)
ended() {
  [ -e "$dir/$1/rc" ] && return 0
  eval "value=\${waits_$1:-}"
  [ -n "$value" ] && ! kill -0 "$value" 2>/dev/null
}

# show <number> <how it ended>
show() {
  [ -z "$gone" ] || return 0
  title="$(cat "$dir/$1/name") ($2 $(($(date +%s) - $(cat "$dir/$1/began"))) s)"
  if [ -n "${GITHUB_ACTIONS:-}" ]; then say "::group::$title"; else say "== $title"; fi
  cat "$dir/$1/out" 2>/dev/null
  [ -z "$(tail -c 1 "$dir/$1/out")" ] || say "" # its last line had no end
  [ -z "${GITHUB_ACTIONS:-}" ] || say "::endgroup::"
}

# signal <number> <signal>: to the suite and all it started; whether anything was there to receive it
signal() { value "$1" pid && kill -s "$2" -- "-$value" 2>/dev/null; }

stop() {
  trap '' INT TERM HUP
  stopping=1
  tries=0
  while [ $tries -lt 25 ]; do
    alive=
    for n in $running; do
      if ! ended "$n" || signal "$n" 0; then alive=1; fi
      if [ ! -e "$dir/$n/told" ] && signal "$n" INT; then : >"$dir/$n/told"; fi
    done
    [ -n "$alive" ] || break
    sleep 0.2
    tries=$((tries + 1))
  done
  for n in $running; do signal "$n" KILL; done # all of them before the first line, which may have no reader
  for n in $running; do show "$n" "stopped after"; done
  say "suites interrupted"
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
    if ! ended "$n"; then
      still="$still $n"
      continue
    fi
    count=$((count - 1))
    how="in"
    if [ ! -e "$dir/$n/rc" ]; then # not a success below either: no `rc` is not 0
      signal "$n" KILL
      how="lost, nobody knows how it ended, after"
    fi
    show "$n" "$how"
    value "$n" rc
    if [ "$value" != 0 ]; then
      value "$n" name
      failed="$failed ${value#tests/}"
    fi
  done
  running=$still
  [ $count -lt $before ] || sleep 0.2
done
[ -z "$failed" ] || { echo "suites failed:$failed"; exit 1; }
