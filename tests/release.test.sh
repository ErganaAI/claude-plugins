#!/bin/sh
# scripts/release.sh up to its local commit (RELEASE_DRY_RUN=1), on a throwaway repository:
#   sh tests/release.test.sh
set -u
here=$(cd "$(dirname "$0")/.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
failed=0
export GIT_CONFIG_GLOBAL=/dev/null GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@t GIT_COMMITTER_NAME=t \
  GIT_COMMITTER_EMAIL=t@t RELEASE_DRY_RUN=1
ok() { if "$@" >/dev/null 2>&1; then echo "ok   $*"; else echo "FAIL $*"; failed=1; fi; }
refused() { if "$@" >/dev/null 2>&1; then echo "FAIL accepted: $*"; failed=1; else echo "ok   refused: $*"; fi; }

repo="$tmp/repo"
git init -q --bare -b main "$tmp/origin.git"
git clone -q "$tmp/origin.git" "$repo" 2>/dev/null
mkdir -p "$repo/plugins/ergana/.claude-plugin"
printf '{\n  "name": "ergana",\n  "version": "0.25.9",\n  "description": "x"\n}\n' \
  >"$repo/plugins/ergana/.claude-plugin/plugin.json"
git -C "$repo" add . && git -C "$repo" commit -qm one && git -C "$repo" push -q origin HEAD:main 2>/dev/null
release="$here/scripts/release.sh"
cd "$repo" || exit 1

refused sh "$release" 0.25.10 "on main"
git -C "$repo" switch -qc pack-x
refused sh "$release" 0.25.9 "not above main"
refused sh "$release" 0.25.8 "below main"
refused sh "$release" 0.26 "not x.y.z"
refused sh "$release" 0.25.10 ""
echo dirty >"$repo/file"
refused sh "$release" 0.25.10 "dirty tree"
rm "$repo/file"
refused sh "$release" 0.25.10 "no changelog entry"
printf '# Changelog\n\n## 0.25.10 (2026-12-01)\n\n- The X pack.\n' >"$repo/CHANGELOG.md"
git -C "$repo" add CHANGELOG.md && git -C "$repo" commit -qm "changelog"
ok sh "$release" 0.25.10 "the X pack's coded checks"
ok grep -q '"version": "0.25.10",' "$repo/plugins/ergana/.claude-plugin/plugin.json"
ok test "$(git -C "$repo" log -1 --format=%s)" = "ergana 0.25.10: the X pack's coded checks"
ok test -z "$(git -C "$repo" status --porcelain)"
exit $failed
