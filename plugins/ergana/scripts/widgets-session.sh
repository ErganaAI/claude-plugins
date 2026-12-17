#!/bin/sh
# Sourced by session-context.sh (a session's start) and inbox.sh (the end of a turn): a session's side of the
# Dashboard's widgets (widgets-helper.py). Without a widget's script on this computer, nothing below runs.

# Whether one widget's script at least is installed.
widgets_installed() {
  for w_script in "${HOME:-/nonexistent}"/.ergana/widgets/*/read.py; do
    [ ! -e "$w_script" ] || return 0
  done
  return 1
}

# widgets_session <this folder> [missing]: registers the session under its Claude's process id, and starts the helper
# that answers Ergana's page when none runs, in the background, detached (3>&-: session-context.sh keeps its own
# standard output there). With "missing", only a session that has no file yet.
widgets_session() {
  . "$1/claude-process.sh"
  claude_process
  [ -n "$owner" ] || return 0
  [ -z "${2:-}" ] || [ ! -e "$HOME/.ergana/helper/$(uname -n | tr / _).$owner.session" ] || return 0
  (nohup python3 -I "$1/widgets-helper.py" session "$owner" </dev/null >/dev/null 2>&1 3>&- &) >/dev/null 2>&1
}

# widgets_problem <this folder>: sets $widgets to what kept the helper from running, a line for the person, and forgets
# it. The file is there only after that, beside the helper's own or in the plugin's data folder.
widgets_problem() {
  w_name=$(uname -n | tr / _).problem
  for w_file in "$HOME/.ergana/helper/$w_name" "${CLAUDE_PLUGIN_DATA:-/nonexistent}/widgets-$w_name"; do
    [ -e "$w_file" ] || continue
    widgets=$(python3 -I "$1/widgets-helper.py" problem 2>/dev/null)
    return 0
  done
}
