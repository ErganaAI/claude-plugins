#!/bin/sh
# Prints PATH with the real python3 and node first: a version manager's shim (mise, pyenv, nvm) needs the home folder
# that scripts/preflight.sh and scripts/suites.sh keep from the suites. Exits 1 when one is missing.
py=$(python3 -c 'import os, sys; print(os.path.dirname(sys.executable))') || { echo "python3 is missing" >&2; exit 1; }
node=$(node -p 'require("path").dirname(process.execPath)') || { echo "node is missing" >&2; exit 1; }
printf '%s\n' "$py:$node:$PATH"
