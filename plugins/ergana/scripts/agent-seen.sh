#!/bin/sh
# An agent is still working (PostToolUse and PostToolUseFailure, any tool, in the background): Ergana hears it at most once a minute per
# agent, the session's own or a subagent, so agent hours keep a long stretch without an edit and the Sessions page can
# flag a subagent with no news. A stamp per agent in the plugin's data folder says when it was last heard:
# agents/<session> for the session's own, agents/<session>.<agent> for a subagent. The call holds the session's id,
# the subagent's id and type when there is one, and the plugin's version, beside the headers of every call (the
# repository and its branch): never the tool, its input or a command. Only the hook's own fields are read: the input is cut at "tool_input", so the tool's input cannot pose as
# them; an agent_id that is there but not the hook's own, or invalid, sends nothing. Never a word, never a failure.
input=$(cat)
own=${input%%\"tool_input\":*}
agent=$(printf '%s' "$own" | sed -n 's/.*[{,]"agent_id":"\([A-Za-z0-9_-]\{1,128\}\)".*/\1/p')
session=$(printf '%s' "$own" | sed -n 's/^{"session_id":"\([A-Za-z0-9_-]\{1,128\}\)".*/\1/p')
[ -n "$session" ] && [ -n "${CLAUDE_PLUGIN_DATA:-}" ] || exit 0
if [ -n "$agent" ]; then
  set -- agent_id=.agent_id agent_type=.agent_type
else
  # The session's own agent names none. An agent_id anywhere else in the input (invalid, moved after the tool's input
  # by a later Claude Code, or a tool's own field) leaves a doubt: nothing is sent, never a subagent taken for it.
  case $input in *\"agent_id\":*) exit 0 ;; esac
  # A subagent it waited for has ended: no work of its own. Beside a question or a permission still open, which run at
  # the same time, it would end that wait while the person is away.
  case $own in *\"tool_name\":\"Agent\"*) exit 0 ;; esac
  set --
fi
stamp="$CLAUDE_PLUGIN_DATA/agents/$session${agent:+.$agent}"
[ -n "$(find "$stamp" -mmin -1 2>/dev/null)" ] && exit 0
mkdir -p "$CLAUDE_PLUGIN_DATA/agents" 2>/dev/null && : >"$stamp" 2>/dev/null || exit 0
find "$CLAUDE_PLUGIN_DATA/agents" -type f -mmin +1440 -exec rm -f {} + 2>/dev/null # a day-old stamp is no use
here=$(cd "$(dirname "$0")" && pwd)
printf '%s' "$input" | python3 -I "$here/ergana-hook.py" session_agent 10 event=seen "$@" >/dev/null 2>&1
exit 0
