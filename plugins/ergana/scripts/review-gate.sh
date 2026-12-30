#!/bin/sh
# PreToolUse of Read, Edit, Write, Grep, Glob, Bash, Agent and SendMessage: what Ergana's Reviewer (the ergana:reviewer subagent) may
# do, and what the others may say to it (review-gate.py). Python starts only for a call that may concern a Reviewer:
# while one reviews, any path may lead to its folder, through a link too.
input=$(cat)
printf '%s' "$input" | grep -Eqi '"ergana:reviewer"|"tool_name"[[:space:]]*:[[:space:]]*"(SendMessage|Agent)"' ||
  { printf '%s' "$input" | grep -q '"file_path"' && [ -n "$(ls "${CLAUDE_PLUGIN_DATA:-/dev/null}/review" 2>/dev/null)" ]; } || exit 0
if command -v python3 >/dev/null 2>&1; then
  printf '%s' "$input" | python3 -I "$(dirname "$0")/review-gate.py" && exit 0
fi
printf '%s' "$input" | grep -Eqi '"ergana[^a-z0-9"]*reviewer"' || exit 0
echo "Ergana's plugin could not check this call of its Reviewer: python3 is missing or failed." >&2
exit 2
