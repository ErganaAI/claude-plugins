# The stop hook's line when a session changed the repository
# A scenario for scripts/screens.sh, sourced once per side: it sets HOW and defines scenario().
HOW='in a git repository with the plugin installed, ask Claude to change a file (here: run `echo hi > hello.txt`) and let it finish its turn: the stop hook speaks once the file has changed since the session started.'
scenario() {
  send 'Run exactly this shell command and nothing else: echo hi > hello.txt'
  wait_for 'Do you want to proceed' 60
  key Enter
  wait_for 'Stop hook' 120
  sleep 2
}
