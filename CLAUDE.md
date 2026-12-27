# Ergana's Claude Code plugin (claude-plugins)

## Who merges

Claude sessions merge their own pull requests here (Fabien, 18 Dec 2026), as the earlier ones were: `gh pr merge <n> --squash --delete-branch`, once every required check is green (`test`, which waits for the `preflight` status) and the end-of-task check has passed. Never `--admin`, a bypass or a skipped check.

## The Mac preflight

It runs on the Mac of the developer you work for, as soon as the pull request is open. On that Mac: run `sh scripts/preflight.sh <n>` yourself, in the background; it posts the `preflight` status (README, Tests). In the dev container (Linux): never run it; ask a session that runs on that developer's Mac (Fabien's is named "Mac preflight test runner") with SendMessage and the pull request's number. The session goes on meanwhile and uses the answer when it comes, red included (fix, push, then run it, or ask for it, again).

## A release

A plugin version is one pull request: `plugins/ergana/.claude-plugin/plugin.json`, CHANGELOG.md (`scripts/changelog.py <x.y.z>` checks its format), the title `ergana <x.y.z>: <what it brings>`. After the merge, tag the merge commit `v<x.y.z>` (annotated, message `ergana <x.y.z>`; `scripts/release.sh` does all of it), then ErganaAI/server pins the version in `ci/claude-plugins.ref`.

Everything else follows Ergana's flow. Rules agents must follow are Ergana decisions, never written here (DR-0338.D1): this file only says who merges and how.
