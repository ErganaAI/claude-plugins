#!/bin/sh
# The pull request's suites on this Mac, before it merges (Q94): from the repository's root,
#
#   sh scripts/preflight.sh <pr-number> [<reviewed-commit>]
#
# Checks out the pull request's head merged into origin/main in a throwaway clone, runs its
# scripts/suites.sh as ci.yml does, and posts the commit status `preflight` on the head: ci.yml's
# required `test` check waits for it, and is re-run when it already failed for want of it.
#
# Production stays unreachable without /etc/hosts: every HTTP(S) proxy variable points to a refused
# loopback port and only loopback and the npm and PyPI registries (the pack checks' real tools) skip
# it, so a call to app.ergana.ai fails as it does in CI (for the clients that honour them: Python's
# urllib and curl, the ones the plugin uses). CI=true, as on GitHub, makes a failed install fail
# instead of skipping. The suites set ERGANA_AUTH_TEST=1 themselves, where they test it.
#
# It runs the pull request's code as you, on your Mac: run it only on a pull request whose code you
# would run yourself. Given the reviewed commit (a full sha), it runs only when the pull request's
# head is that commit, and otherwise stops before fetching or posting anything (#188). A fork's pull
# request is refused: a maintainer
# pushes its reviewed head to a branch of this repository and opens the pull request from there.
set -u
repo=ErganaAI/claude-plugins
pr=${1:-}
die() { echo "preflight: $*" >&2; exit 1; }

reviewed=${2:-}
usage="usage: preflight.sh <pr-number> [<reviewed-commit>]"
[ $# -le 2 ] || die "$usage"
case $pr in '' | *[!0-9]*) die "$usage" ;; esac
case $reviewed in '') ;; *[!0-9a-f]*) die "$usage" ;; *) [ ${#reviewed} -eq 40 ] || die "$usage" ;; esac
git rev-parse --git-dir >/dev/null 2>&1 || die "run it inside the repository"
head=$(gh pr view "$pr" --repo "$repo" --json headRefOid,isCrossRepository \
  -q 'if .isCrossRepository then "fork" else .headRefOid end') || die "cannot read pull request #$pr"
[ "$head" != fork ] || die "#$pr comes from a fork: preflight runs only this repository's branches"
[ -z "$reviewed" ] || [ "$head" = "$reviewed" ] || die "#$pr's head is $head, not the reviewed commit $reviewed"
git fetch -q origin "refs/pull/$pr/head" main || die "cannot fetch #$pr"
[ "$(git rev-parse FETCH_HEAD)" = "$head" ] || die "#$pr moved while it was fetched: run it again"

main=$(git rev-parse origin/main) || die "cannot read origin/main"

# A clone of its own, not a worktree: the pull request's code cannot reach this repository's hooks or config.
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
trap 'exit 130' INT TERM
git clone -q --shared --no-checkout "$(git rev-parse --show-toplevel)" "$tmp/tree" &&
  git -C "$tmp/tree" checkout -q --detach "$main" || die "cannot make the throwaway clone"

post() {
  gh api -X POST "repos/$repo/statuses/$head" -f state="$1" -f context=preflight \
    -f description="$2" >/dev/null || die "cannot post the status on $head"
  echo "preflight: $1 on $head, $2"
}

refused=http://127.0.0.1:9
direct=localhost,127.0.0.1,::1,registry.npmjs.org,pypi.org,files.pythonhosted.org
start=$(date +%s)
if ! git -C "$tmp/tree" -c user.name=preflight -c user.email=preflight@localhost -c commit.gpgsign=false \
  merge -q --no-edit --no-verify "$head" >"$tmp/merge" 2>&1; then
  cat "$tmp/merge" >&2
  post failure "does not merge into main"
  exit 1
fi
# The suites get none of this Mac's variables and a throwaway home folder, so no token or setting of
# yours steers them. Not a sandbox: the code still runs as you. The real python3 and node go first on
# PATH: a version manager's shim (mise, pyenv, nvm) needs the home folder it is denied.
mkdir "$tmp/home"
py=$(python3 -c 'import os, sys; print(os.path.dirname(sys.executable))') || die "python3 is missing"
node=$(node -p 'require("path").dirname(process.execPath)') || die "node is missing"
{ (cd "$tmp/tree" && env -i PATH="$py:$node:$PATH" HOME="$tmp/home" LANG=en_US.UTF-8 \
    https_proxy=$refused HTTPS_PROXY=$refused http_proxy=$refused HTTP_PROXY=$refused \
    all_proxy=$refused ALL_PROXY=$refused no_proxy=$direct NO_PROXY=$direct CI=true sh scripts/suites.sh) 2>&1
  echo $? >"$tmp/rc"; } | tee "$tmp/log"
s=$(( $(date +%s) - start ))
took="$((s / 60))m$((s % 60))s"
if [ "$(cat "$tmp/rc")" != 0 ]; then
  post failure "$(echo "in $took, $(sed -n 's/^suites failed: *//p' "$tmp/log" | tail -n 1)" | cut -c1-140)"
  exit 1
fi
post success "suites passed on macOS in $took"

# ci.yml's `test` may have failed before this status, its Ubuntu suites green: re-run it once its run ends.
again="re-run ci.yml's failed jobs on $head by hand"
run=$(gh run list --repo "$repo" --workflow ci.yml --commit "$head" --event pull_request --limit 1 \
  --json databaseId -q '.[0].databaseId // empty') || die "cannot list ci.yml's runs: $again"
[ -n "$run" ] || { echo "preflight: no ci.yml run on $head yet; its test reads this status"; exit 0; }
gh run watch "$run" --repo "$repo" >/dev/null || die "cannot follow run $run: $again"
jobs=$(gh run view "$run" --repo "$repo" --json jobs \
  -q '.jobs | map({(.name): .conclusion}) | add | "\(.suites) \(.test)"') || die "cannot read run $run: $again"
case $jobs in
  "success success") ;;
  "success failure") gh run rerun "$run" --repo "$repo" --failed || die "cannot re-run run $run: $again"
    echo "preflight: re-ran ci.yml's test (run $run)" ;;
  *) echo "preflight: ci.yml's run $run is \"$jobs\" (suites, test): its Ubuntu suites need a look" ;;
esac
