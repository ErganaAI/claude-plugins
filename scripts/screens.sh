#!/bin/sh
# Before and after screenshots of what a person sees of the plugin in Claude Code (DR-0140.D1).
usage() {
  cat >&2 <<'EOF'
usage: scripts/screens.sh <scenario> [base-ref]
       scripts/screens.sh publish <out-dir> <pr-number>

Runs Claude Code twice in a detached tmux session, once with the base's plugin (default origin/main)
and once with this working tree's (uncommitted changes included), drives the scenario
(scripts/screens/<name>.sh), and renders each terminal to a PNG. Prints a Markdown block with before
and after side by side, the Claude Code version, and the three lines to fill under it: What changes:,
Why:, How to see it:.

It makes a model call (haiku, with your own Claude Code sign-in), so it runs locally, not in CI.
Each session runs signed out of Ergana (ERGANA_AUTH_TEST=1 and a refused loopback origin): no call
reaches Ergana's server; a plugin older than 0.19.9 is refused. The home folder, temp folders, git name and email and gh login are replaced
in the capture. Needs tmux, git, python3 and a headless Chromium (Playwright's, or Google Chrome; set
CHROME to choose). SCREENS_OUT sets the output folder.

publish: look at the images first. claude-plugins is public: publish commits the folder's PNGs to the
screenshots branch (docs/screenshots/pr-<n>/) and prints the Markdown with their links.
EOF
  exit 2
}
set -eu
repo=$(cd "$(dirname "$0")/.." && pwd)
here="$repo/scripts/screens"

publish() {
  out=$1 pr=$2
  case $pr in '' | *[!0-9]*) usage ;; esac
  [ -f "$out/screens.md" ] || { echo "screens: no $out/screens.md" >&2; exit 1; }
  slug=$(gh repo view --json nameWithOwner -q .nameWithOwner)
  name=$(cat "$out/name")
  dir="docs/screenshots/pr-$pr"
  parent=$(git -C "$repo" fetch -q origin screenshots 2>/dev/null && git -C "$repo" rev-parse FETCH_HEAD || true)
  GIT_INDEX_FILE=$(mktemp)
  export GIT_INDEX_FILE
  rm -f "$GIT_INDEX_FILE"
  trap 'rm -f "$GIT_INDEX_FILE"' EXIT
  if [ -n "$parent" ]; then git -C "$repo" read-tree "$parent"; else git -C "$repo" read-tree --empty; fi
  for side in before after; do
    blob=$(git -C "$repo" hash-object -w "$out/$side.png")
    git -C "$repo" update-index --add --cacheinfo "100644,$blob,$dir/$name-$side.png"
  done
  tree=$(git -C "$repo" write-tree)
  rm -f "$GIT_INDEX_FILE"
  commit=$(git -C "$repo" commit-tree "$tree" ${parent:+-p "$parent"} -m "Screenshots: $name for #$pr")
  git -C "$repo" push -q origin "$commit:refs/heads/screenshots"
  url="https://raw.githubusercontent.com/$slug/$commit/$dir/$name"
  sed -e "s#($out/before\\.png)#($url-before.png)#" -e "s#($out/after\\.png)#($url-after.png)#" "$out/screens.md"
}

case ${1:-} in
'' | -h | --help) usage ;;
publish) [ $# -eq 3 ] || usage; publish "$2" "$3"; exit 0 ;;
esac
scenario=$(cd "$(dirname "$1")" && pwd)/$(basename "$1")
[ -f "$scenario" ] || usage
base=${2:-origin/main}
name=$(basename "$scenario" .sh)
chrome=${CHROME:-$(ls -d "$HOME"/Library/Caches/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-*/chrome-headless-shell \
  "$HOME"/.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-*/chrome-headless-shell 2>/dev/null | tail -n 1)}
[ -n "$chrome" ] || chrome="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
[ -x "$chrome" ] || { echo "screens: no headless Chromium; set CHROME" >&2; exit 1; }

work=$(mktemp -d)
out=${SCREENS_OUT:-$(mktemp -d)}
mkdir -p "$out"
sock="ergana-screens-$$"
echo 'set -g focus-events on' >"$work/tmux.conf"  # else Claude Code shows a tip about it
cleanup() {
  tmux -L "$sock" kill-server 2>/dev/null || true
  git -C "$repo" worktree remove --force "$work/base" 2>/dev/null || true
  rm -rf "$work"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

git -C "$repo" fetch -q --tags origin
git -C "$repo" worktree add -q --detach "$work/base" "$base"
version=$(claude --version | sed 's/ .*//')

# The scenario: HOW (the steps a person follows to see it) and scenario(), which drives the session
# with the helpers below. Every tool asks first (default permission mode): the scenario approves each.
HOW=
. "$scenario"

# send <text>: types the text and presses Enter. key <tmux key>...: presses keys.
send() { tmux -L "$sock" send-keys -t s -l "$1" && sleep 0.5 && tmux -L "$sock" send-keys -t s Enter; }
key() { tmux -L "$sock" send-keys -t s "$@"; }
# wait_for <extended regex> [seconds, default 60]: until the screen shows it.
wait_for() {
  n=$((${2:-60} * 2))
  until tmux -L "$sock" capture-pane -p -t s | grep -Eq "$1"; do
    n=$((n - 1))
    [ "$n" -gt 0 ] || {
      echo "screens: no /$1/ on the $side side after ${2:-60}s; the screen:" >&2
      tmux -L "$sock" capture-pane -p -t s >&2
      exit 1
    }
    sleep 0.5
  done
}

gitname=$(git config user.name || true)
gitemail=$(git config user.email || true)
ghlogin=$(gh api user -q .login 2>/dev/null || true)
real_work=$(cd "$work" && pwd -P)
tmp=${TMPDIR:-/tmp}
real_tmp=$(cd "$tmp" && pwd -P)

for side in before after; do
  if [ "$side" = before ]; then plugin="$work/base/plugins/ergana"; else plugin="$repo/plugins/ergana"; fi
  # Before 0.19.9, ERGANA_AUTH_TEST=1 did not keep the plugin off production.
  v=$(sed -n 's/.*"version": *"\([^"]*\)".*/\1/p' "$plugin/.claude-plugin/plugin.json")
  [ "$(printf '0.19.9\n%s\n' "$v" | sort -V | head -n 1)" = 0.19.9 ] ||
    { echo "screens: the $side side is plugin $v; 0.19.9 or later only" >&2; exit 1; }
  # A throwaway project: one commit, an origin, and Ergana's sign-in offer already declined.
  proj="$work/$side/project"
  mkdir -p "$proj"
  git -C "$proj" init -q
  git -C "$proj" -c user.name=screens -c user.email=screens@example.com -c commit.gpgsign=false \
    commit -q --no-verify --allow-empty -m init
  git -C "$proj" remote add origin https://github.com/example/project.git
  : >"$proj/.git/info/ergana-later"
  # A scenario's scenario_setup <project> (optional): the project as it needs it before Claude Code starts.
  if command -v scenario_setup >/dev/null 2>&1; then scenario_setup "$proj"; fi
  tmux -L "$sock" kill-server 2>/dev/null || true
  tmux -L "$sock" -f "$work/tmux.conf" new-session -d -s s -x 120 -y 40 -c "$proj" \
    env ERGANA_AUTH_TEST=1 ERGANA_ORIGIN=http://127.0.0.1:9 COLORTERM=truecolor \
    claude --plugin-dir "$plugin" --setting-sources project --strict-mcp-config --model haiku \
    --permission-mode default
  wait_for 'trust this folder' 30
  key Down Enter
  wait_for '^❯' 30
  scenario
  tmux -L "$sock" capture-pane -p -e -t s |
    python3 -I "$here/ansi2html.py" --text "$out/$side.txt" \
      --replace "$real_work/$side/project" "~/project" --replace "$work/$side/project" "~/project" \
      --replace "$real_work" "<tmp>" --replace "$work" "<tmp>" \
      --replace "$real_tmp" "<tmp>" --replace "$tmp" "<tmp>" --replace "$HOME" "~" \
      --replace "$gitemail" "<email>" --replace "$gitname" "<name>" --replace "$ghlogin" "<login>" \
      >"$work/$side.html"
  # What the replacements missed (a path cut by a line wrap or a colour change) stops the run.
  for s in "$HOME" "$gitemail" "$gitname" "$ghlogin" "$real_tmp"; do
    [ -z "$s" ] || ! grep -qF "$s" "$out/$side.txt" ||
      { echo "screens: the $side capture still shows '$s'; $out/$side.txt" >&2; exit 1; }
  done
  "$chrome" --headless --disable-gpu --hide-scrollbars --user-data-dir="$work/chrome" \
    --force-device-scale-factor=2 --window-size=1000,$(($(wc -l <"$out/$side.txt") * 17 + 32)) --screenshot="$out/$side.png" \
    "file://$work/$side.html" >/dev/null 2>&1
done

title=$(sed -n 's/^# //p' "$scenario" | head -n 1)
printf '%s\n' "$name" >"$out/name"
cat >"$out/screens.md" <<EOF
**$title** (Claude Code $version, scenario \`scripts/screens/$name.sh\`)

| Before (\`$base\`) | After (this branch) |
| --- | --- |
| ![before]($out/before.png) | ![after]($out/after.png) |

What changes:
Why:
How to see it: $HOW
EOF
cat "$out/screens.md"
echo "screens: $out (before.png, after.png, and their text). Look at them before publish." >&2
