# A repository linked to Ergana, on a machine not signed in to it
# A scenario for scripts/screens.sh, sourced once per side: it sets HOW and defines scenario_setup() and scenario().
HOW='in a repository with a committed .ergana naming a workspace this machine is not signed in to, open Claude Code and send any prompt: the session start says once that the workspace is not signed in here, and no hook shows an error.'
scenario_setup() {
  printf 'workspace = notsignedin\n' >"$1/.ergana"
  git -C "$1" add .ergana
  git -C "$1" -c user.name=screens -c user.email=screens@example.com -c commit.gpgsign=false \
    commit -q --no-verify -m ergana
  rm -f "$1/.git/info/ergana-later"
}
scenario() {
  send 'Reply with only the word ok, and use no tool.'
  wait_for '(⏺ ok|hook error|notsignedin|Later)' 120
  sleep 5
}
