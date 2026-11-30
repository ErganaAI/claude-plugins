#!/bin/sh
# A subagent is still working (PostToolUse, any tool, in the background): Ergana hears it at most once a minute
# per subagent, so its Sessions page can flag one with no news for 10 minutes. The main conversation's own tool
# calls, which carry no agent_id, end here at once; so does a subagent heard less than a minute ago (a stamp per
# subagent in the plugin's data folder, agents/<session>.<agent>). Only the hook's own fields are read: the
# input is cut at "tool_input", so the tool's input cannot pose as them. Never a word, never a failure.
input=$(cat)
own=${input%%\"tool_input\":*}
agent=$(printf '%s' "$own" | sed -n 's/.*[{,]"agent_id":"\([A-Za-z0-9_-]\{1,128\}\)".*/\1/p')
session=$(printf '%s' "$own" | sed -n 's/^{"session_id":"\([A-Za-z0-9_-]\{1,128\}\)".*/\1/p')
[ -n "$agent" ] && [ -n "$session" ] && [ -n "${CLAUDE_PLUGIN_DATA:-}" ] || exit 0
stamp="$CLAUDE_PLUGIN_DATA/agents/$session.$agent"
[ -n "$(find "$stamp" -mmin -1 2>/dev/null)" ] && exit 0
mkdir -p "$CLAUDE_PLUGIN_DATA/agents" 2>/dev/null && : >"$stamp" 2>/dev/null || exit 0
find "$CLAUDE_PLUGIN_DATA/agents" -type f -mmin +1440 -exec rm -f {} + 2>/dev/null # a day-old stamp is no use
here=$(cd "$(dirname "$0")" && pwd)
printf '%s' "$input" | python3 -I "$here/ergana-hook.py" session_agent 10 event=seen agent_id=.agent_id \
  agent_type=.agent_type >/dev/null 2>&1
exit 0
