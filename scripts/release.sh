#!/bin/sh
# One plugin version per rule pack, made at the pack's landing (Q230): run on the branch holding the
# pack's coded checks, from the repository's root:
#
#   sh scripts/release.sh <x.y.z> "<what this version brings>"
#
# CHANGELOG.md holds <x.y.z>'s entry already, committed (scripts/changelog.py says its format).
# Sets plugins/ergana/.claude-plugin/plugin.json to <x.y.z> (higher than main's; .claude-plugin/
# marketplace.json carries no version), commits "ergana <x.y.z>: <summary>", pushes, opens the pull
# request (or reuses the branch's), waits for its required checks, squash-merges it, tags the merge
# commit v<x.y.z> ("ergana <x.y.z>", as the release tags ruleset expects) and prints the block of the
# server's bench/plugin.toml. RELEASE_DRY_RUN=1 stops after the local commit.
set -eu
version=${1:-}
summary=${2:-}
manifest=plugins/ergana/.claude-plugin/plugin.json
die() { echo "release: $*" >&2; exit 1; }

echo "$version" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+$' || die "usage: release.sh <x.y.z> \"<summary>\""
[ -n "$summary" ] || die "a summary says what the version brings"
[ -f "$manifest" ] || die "run it from the plugin repository's root"
branch=$(git rev-parse --abbrev-ref HEAD)
[ "$branch" != main ] && [ "$branch" != HEAD ] || die "run it on the pack's branch, not $branch"
[ -z "$(git status --porcelain)" ] || die "commit or drop your changes first"

git fetch -q origin main
current=$(git show origin/main:"$manifest" | sed -n 's/^ *"version": "\(.*\)",*$/\1/p')
highest=$(printf '%s\n%s\n' "$current" "$version" | sort -t. -k1,1n -k2,2n -k3,3n | tail -n 1)
[ "$version" != "$current" ] && [ "$highest" = "$version" ] || die "$version is not above main's $current"
python3 "$(dirname "$0")/changelog.py" "$version" || die "CHANGELOG.md: write what $version brings first"

sed "s/^\( *\"version\": \"\)[^\"]*\"/\1$version\"/" "$manifest" >"$manifest.tmp" && mv "$manifest.tmp" "$manifest"
grep -q "\"version\": \"$version\"" "$manifest" || die "could not set the version in $manifest"
title="ergana $version: $summary"
git add "$manifest"
git diff --cached --quiet || git commit -qm "$title"
if [ "${RELEASE_DRY_RUN:-}" = 1 ]; then echo "dry run: committed $title"; exit 0; fi

git push -q -u origin HEAD
pr=$(gh pr view --json number -q .number 2>/dev/null || true)
if [ -z "$pr" ]; then
  gh pr create --title "$title" --body "$summary" >/dev/null
  pr=$(gh pr view --json number -q .number)
else
  gh pr edit "$pr" --title "$title" >/dev/null
fi
sleep 10  # the checks register after the push
gh pr checks "$pr" --watch --required --interval 30 >/dev/null || die "pull request #$pr: a required check failed"
gh pr merge "$pr" --squash --delete-branch >/dev/null
sha=$(gh pr view "$pr" --json mergeCommit -q .mergeCommit.oid)
[ -n "$sha" ] || die "pull request #$pr: no merge commit"
git fetch -q origin main
git tag -a "v$version" -m "ergana $version" "$sha"
git push -q origin "v$version"
cat <<TOML
Merged #$pr as $sha, tagged v$version. The server's bench/plugin.toml:
repo = "ErganaAI/claude-plugins"
version = "$version"
tag = "v$version"
tag_exists = true
sha = "$sha"
path = "plugins/ergana"
TOML
