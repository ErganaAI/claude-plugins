#!/bin/sh
# The repository's fingerprint: the sha256 of its working state as Ergana's rules check judges it,
# so the done gate lets a stop through when nothing changed since the last passing check (server
# docs/done-gate.md, F1). Usage: fingerprint.sh [folder]. It hashes, from the checkout's top level:
# the top level's path and the base's sha (base: `git merge-base HEAD origin/HEAD`, else HEAD; "-"
# in place of a merge base with no diff from it, so a pull that only moves the base changes nothing),
# one per line, then `git diff --binary <base>` (committed on the branch and not committed yet),
# then the untracked files git does not ignore: their names, then their blob hashes, then what that diff
# leaves out, nothing in an ordinary checkout (`hidden`, claude-plugins#368). A write
# outside the checkout, or to an ignored file, leaves it as it was, and so does any work in another
# checkout nested in it (DR-0032.D1): a worktree under .claude/worktrees or a repository that no
# exclude lists is an untracked folder, "dir/", which is left out (git hash-object cannot read it).
# It prints the 64 hex digits, or nothing and exits 1: outside a git repository, before the first
# commit, or after 5 s (when perl is there to time it). Nothing of the repository leaves the
# machine but the hash.
# With --from <sha> first, that sha is hashed in place of the merge base when there is a diff from it: the fingerprint
# these very edits had when the base was <sha>, so own-work.py can tell a pull from a change (claude-plugins#338).
# With --key first, it prints the checkout's key instead: the cksum of its top level's path, which
# names the files the done gate keeps per checkout (sent/, cleared/), since one session's agents can
# work in several checkouts, worktrees nested in its own included (2 Dec 2026).
# With --empty first, it prints nothing and exits 0 only when the checkout has nothing to check:
# no diff from `git merge-base HEAD origin/HEAD` and no untracked file git does not ignore
# (DR-0028.D1, amended); a difference, a git error or the 5 s exits 1, so a stop.sh that cannot
# tell refuses. It has no HEAD fallback: with no origin/HEAD (a remote never fetched since it was
# added, or no remote), or when git finds no merge base (a shallow clone, unrelated histories), HEAD
# as the base would hide committed work, so it exits 1 (review R1, R2). The fingerprint keeps its
# HEAD fallback, and on it the base's sha even with no diff (a commit shows only as HEAD that moved):
# it is compared byte for byte with the session's start and the server's
# check hash.
set -u
if [ "${1:-}" = --timed ]; then
  shift
elif command -v perl >/dev/null 2>&1; then
  # Its own process group, killed whole at the deadline, so no git is left writing to the pipe.
  exec perl -e 'setpgrp(0, 0); $SIG{ALRM} = sub { kill "KILL", -$$ }; alarm shift;
    exit(system(@ARGV) >> 8)' 5 /bin/sh "$0" --timed "$@"
fi
empty= key= from=
case ${1:-} in
  --empty) empty=1 && shift ;;
  --key) key=1 && shift ;;
  --from) from=${2:?} && shift 2 ;;
esac
# files [-z]: the untracked paths read, without the folders of nested checkouts ("dir/", or "dir/"
# quoted for a name git quotes); no line left is no error.
files() {
  if [ "${1:-}" = -z ]; then grep -zv '/$'; else grep -v '/"\{0,1\}$'; fi
  [ $? -le 1 ]
}
# hidden: what git diff does not show of the checkout's own state, and nothing when there is none: the staged content
# that is neither HEAD's nor the file's on disk, the fingerprint of each submodule with changes of its own (the diff
# only says "-dirty"), and the edits of the files marked skip-worktree or assume-unchanged. --empty leaves it out: the
# rules check reads the same diff, so it would have nothing to judge.
hidden() {
  git -c core.quotePath=false status --porcelain=v2 --untracked-files=no --no-renames --ignore-submodules=none \
    >"$names" || return 1
  sed -n 's/^1 [^.][^.] N\.\.\. [0-7]* \([0-7]* \)[0-7]* [0-9a-f]* /\1/p' "$names" || return 1
  # a name git quotes is no folder: an error, so never unchanged
  sed -n -e 's/^1 .. S.M. [0-7]* [0-7]* [0-7]* [0-9a-f]* [0-9a-f]* //p' \
    -e 's/^1 .. S..U [0-7]* [0-7]* [0-7]* [0-9a-f]* [0-9a-f]* //p' "$names" >"$paths" || return 1
  while IFS= read -r sub; do /bin/sh "$self" --timed "$top/$sub" </dev/null || return 1; done <"$paths"
  git ls-files -v --stage >"$names" && LC_ALL=C sed -n 's/^[Sa-z] //p' "$names" >"$paths" || return 1
  [ -s "$paths" ] || return 0
  # an index of the marked files alone, with no mark; a sparse checkout's files that are not on disk are no deletion
  absent=
  [ "$(git config --type=bool core.sparseCheckout)" != true ] || absent=--diff-filter=d
  GIT_INDEX_FILE=$state.index
  export GIT_INDEX_FILE
  git -c core.splitIndex=false -c core.hooksPath=/dev/null update-index --index-info <"$paths" &&
    git -c core.fsmonitor=false diff --binary --no-ext-diff --no-textconv $absent
}
case $0 in /*) self=$0 ;; *) self=$PWD/$0 ;; esac
cd "${1:-.}" 2>/dev/null || exit 1
top=$(git rev-parse --show-toplevel 2>/dev/null) && cd "$top" || exit 1
if [ -n "$key" ]; then
  printf '%s' "$top" | cksum | cut -d' ' -f1
  exit 0
fi
if [ -n "$empty" ]; then
  base=$(git merge-base HEAD origin/HEAD 2>/dev/null) && [ -n "$base" ] || exit 1
  # git diff --quiet exits 1 on a difference and above 1 on an error: both count as a change.
  git diff --quiet --no-ext-diff --no-textconv "$base" 2>/dev/null || exit 1
  untracked=$(git ls-files --others --exclude-standard 2>/dev/null) || exit 1
  # A grep error is a change too, never an empty list.
  left=$(printf '%s\n' "$untracked" | files) && [ -z "$left" ] || exit 1
  exit 0
fi
if base=$(git merge-base HEAD origin/HEAD 2>/dev/null) && [ -n "$base" ]; then
  # With no diff from a real merge base, the checkout holds nothing beyond origin's default branch,
  # whatever that base is (as --empty judges it): a pull or a fetch that only moves the base is no
  # change, so the base is hashed as "-" (0.21.8). A diff keeps its base, since a rebase changes it.
  # A git error here is not "no diff": the base stays, and the diff below fails on its own.
  shown=${from:-$base}
  git diff --quiet --no-ext-diff --no-textconv "$base" 2>/dev/null && shown=-
else
  # The HEAD fallback keeps its base: there, a commit shows only as a base that moved.
  base=$(git rev-parse --verify -q HEAD) || exit 1
  shown=$base
fi
state=$(mktemp) && names=$(mktemp) && paths=$(mktemp) || exit 1
trap 'rm -f "$state" "$names" "$paths" "$state.index"' EXIT
{
  printf '%s\n%s\n' "$top" "$shown" &&
    git diff --binary --no-ext-diff --no-textconv "$base" &&
    git ls-files --others --exclude-standard >"$names" && files <"$names" &&
    git ls-files --others --exclude-standard -z >"$names" && files -z <"$names" >"$paths" &&
    xargs -0 git hash-object -- <"$paths" && hidden
} >"$state" 2>/dev/null || exit 1
sum=$({ shasum -a 256 2>/dev/null || sha256sum; } <"$state" | cut -c1-64)
case $sum in *[!0-9a-f]* | "") exit 1 ;; esac
[ ${#sum} -eq 64 ] || exit 1
printf '%s\n' "$sum"
