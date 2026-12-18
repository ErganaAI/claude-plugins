# Ergana's Claude Code plugin (claude-plugins)

## Who merges

Claude sessions merge their own pull requests here (Fabien, 18 Dec 2026), as the earlier ones were: `gh pr merge <n> --squash --delete-branch`, once every required check is green (`test`, which waits for the `preflight` status) and the end-of-task check has passed. Never `--admin`, a bypass or a skipped check.

## The Mac preflight

Run it by asking the session "Mac preflight test runner" with SendMessage and the pull request's number, as soon as the branch is pushed: it runs `scripts/preflight.sh <n>` on Fabien's Mac and posts the `preflight` status. The dev container is Linux and must never post it. The session goes on meanwhile and uses the answer when it comes, red included (fix, push, ask again).

## A release

A plugin version is one pull request: `plugins/ergana/.claude-plugin/plugin.json`, CHANGELOG.md (`scripts/changelog.py <x.y.z>` checks its format), the title `ergana <x.y.z>: <what it brings>`. After the merge, tag the merge commit `v<x.y.z>` (annotated, message `ergana <x.y.z>`; `scripts/release.sh` does all of it), then ErganaAI/server pins the version in `ci/claude-plugins.ref`.

Everything else follows Ergana's flow. Rules agents must follow are Ergana decisions, never written here (DR-0338.D1): this file only says who merges and how.
