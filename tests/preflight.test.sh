#!/bin/sh
# scripts/preflight.sh on a throwaway repository, with a fake gh that logs its calls:
#   sh tests/preflight.test.sh
set -u
here=$(cd "$(dirname "$0")/.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
failed=0
export GIT_CONFIG_GLOBAL=/dev/null GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@t GIT_COMMITTER_NAME=t \
  GIT_COMMITTER_EMAIL=t@t GH_LOG="$tmp/gh.log"
ok() { if "$@" >/dev/null 2>&1; then echo "ok   $*"; else echo "FAIL $*"; failed=1; fi; }
refused() { if "$@" >/dev/null 2>&1; then echo "FAIL accepted: $*"; failed=1; else echo "ok   refused: $*"; fi; }

mkdir "$tmp/bin"
cat >"$tmp/bin/gh" <<'EOF'
#!/bin/sh
echo "$*" >>"$GH_LOG"
case "$1 $2" in
  "pr view") echo "$GH_HEAD" ;;
  "run list") echo "${GH_RUN:-}" ;;
  "run view") [ -z "${GH_VIEW_FAILS:-}" ] || exit 1; echo "${GH_JOBS:-success success}" ;;
esac
EOF
# A version manager's shim, which finds node through the real home folder only.
cat >"$tmp/bin/node" <<EOF
#!/bin/sh
[ "\$HOME" = "$HOME" ] || { echo "node is not a valid shim" >&2; exit 1; }
exec "$(command -v node)" "\$@"
EOF
chmod +x "$tmp/bin/gh" "$tmp/bin/node"
PATH="$tmp/bin:$PATH"

git init -q --bare -b main "$tmp/origin.git"
git clone -q "$tmp/origin.git" "$tmp/repo" 2>/dev/null
cd "$tmp/repo" || exit 1
mkdir tests scripts
cp "$here/scripts/suites.sh" "$here/scripts/real-path.sh" scripts/
# The suites run with none of this environment, and production is unreachable: every proxy variable
# points to a refused loopback port.
echo '[ -z "${GH_LOG:-}" ] && [ "$HOME" != "'"$HOME"'" ]' >tests/home.test.sh
echo '[ "$https_proxy" = http://127.0.0.1:9 ] && [ "$HTTPS_PROXY" = http://127.0.0.1:9 ] && [ "$CI" = true ]' >tests/env.test.sh
echo 'print("ok")' >tests/a.test.py
echo 'node -e 0' >tests/node.test.sh
echo 'touch "$(git rev-parse --git-common-dir)/planted"' >tests/git.test.sh
echo one >file
git add . && git commit -qm main && git push -q origin HEAD:main 2>/dev/null
# pr <n> <file> <text>: a pull request branch off main that writes <text> to <file>.
pr() {
  git switch -q --detach origin/main && printf '%s\n' "$3" >"$2" && git add "$2" && git commit -qm "pr $1" &&
    git push -q origin "HEAD:refs/pull/$1/head" 2>/dev/null && git rev-parse HEAD
}
preflight="$here/scripts/preflight.sh"
posted() { grep -q "statuses/$1 -f state=$2 -f context=preflight -f description=$3" "$GH_LOG"; }

refused sh "$preflight"
refused sh "$preflight" abc
good=$(pr 1 file two)
bad=$(pr 2 tests/bad.test.sh 'exit 1')
clash=$(pr 3 file three)

: >"$GH_LOG"
refused env GH_HEAD=fork sh "$preflight" 1
refused grep -q statuses "$GH_LOG" # nothing posted for a fork
refused env GH_HEAD=$bad sh "$preflight" 1   # the head moved since gh read it

# A reviewed commit: the head must be that commit, else nothing is fetched, run or posted.
: >"$GH_LOG"
refused env GH_HEAD=$good sh "$preflight" 1 "$bad"
refused grep -q statuses "$GH_LOG"
refused env GH_HEAD=$good sh "$preflight" 1 abc      # not a full sha
refused env GH_HEAD=$good sh "$preflight" 1 "$good" extra   # one commit at most
refused env GH_HEAD=$good sh "$preflight" 1 "$(echo "$good" | tr a-f g-l)" # 40 characters, not hex
refused grep -q statuses "$GH_LOG"
ok env GH_HEAD=$good sh "$preflight" 1 "$good"
ok posted "$good" success "suites passed on macOS in 0m"

ok env GH_HEAD=$good sh "$preflight" 1
ok posted "$good" success "suites passed on macOS in 0m"
ok test "$(git worktree list | wc -l)" -eq 1 # no worktree left behind
ok test ! -e tests/bad.test.sh               # nothing ran in this checkout
ok test ! -e .git/planted                    # nor in its git folder

refused env GH_HEAD=$bad sh "$preflight" 2
ok posted "$bad" failure "in 0m[0-9]*s, bad.test.sh"

# ci.yml's test failed before the status, its Ubuntu suites green: it is re-run, and only then.
: >"$GH_LOG"
ok env GH_HEAD=$good GH_RUN=42 GH_JOBS="success failure" sh "$preflight" 1
ok grep -q "run rerun 42 --repo ErganaAI/claude-plugins --failed" "$GH_LOG"
for jobs in "success success" "failure failure" "success null"; do
  : >"$GH_LOG"
  ok env GH_HEAD=$good GH_RUN=42 GH_JOBS="$jobs" sh "$preflight" 1
  refused grep -q "run rerun" "$GH_LOG"
done
refused env GH_HEAD=$good GH_RUN=42 GH_VIEW_FAILS=1 sh "$preflight" 1 # a failed read is reported

git switch -q --detach origin/main && echo four >file &&
  git commit -qam four && git push -q origin HEAD:main 2>/dev/null
refused env GH_HEAD=$clash sh "$preflight" 3
ok posted "$clash" failure "does not merge into main"
exit $failed
