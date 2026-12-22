#!/bin/sh
# Sourced by inbox.sh (the session's listener) and widgets-session.sh (the widgets' helper): the Claude a hook works
# for, never found by a process name, and whether a process runs.

# process <pid>: sets $p_state, $p_parent and $p_command, all empty when there is no such process or it cannot be
# looked at. From /proc where there is one: ps reads every process there to show one, which takes a third of a second
# in a container that keeps its dead ones.
process() {
  p_state= p_parent= p_command=
  if [ -r "/proc/$$/stat" ]; then
    { read -r p_line <"/proc/$1/stat"; } 2>/dev/null || return 0
    p_command=${p_line#*\(}
    p_command=${p_command%\)*}
    set -- ${p_line##*\) }
  else
    set -- $(ps -o stat= -o ppid= -o comm= -p "$1" 2>/dev/null)
    p_command=${3:-}
  fi
  p_state=${1:-}
  p_parent=${2:-}
}
# Whether a process runs: a zombie does not (kill -0 says it does, and a container's first process may never
# reap it). Where ps is missing or does not take these options (busybox, Git Bash), kill -0 alone.
process "$$"
[ -n "$p_state" ] && looks=1 || looks=
runs() {
  kill -0 "$1" 2>/dev/null || return 1
  [ -n "$looks" ] || return 0
  process "$1"
  case $p_state in '' | Z*) return 1 ;; esac
}
# claude_process: sets $owner, the Claude this hook works for: its parent, or the parent of the shell that runs the
# hook's command; empty when it cannot be known.
claude_process() {
  owner=$PPID
  process "$owner"
  p_command=${p_command##*/}
  case ${p_command#-} in
    sh | bash | dash | zsh | ksh | fish | csh | tcsh)
      [ "${p_parent:-0}" -le 1 ] || owner=$p_parent ;;
  esac
  { [ -n "$looks" ] && [ "$owner" -gt 1 ] && runs "$owner"; } || owner=
}
