#!/bin/sh
# PostToolUse of report_step and get_messages: the session's relay key (relay-key.sh) given to Ergana by the plugin
# itself, once per key (0.25.5). Before, the PreToolUse hook added it to the agent's call: Claude Code's auto mode
# refuses a call a hook changed, and its refusal quoted the key into the conversation. ergana-hook.py reads the key
# from its file and sends it in the request's body, never on a command line. inbox/<session>.registered says which
# key Ergana has (its cksum); inbox.sh removes it when Ergana does not know the key any more.
# Silent, and never a failure: a key not given now is given after the next report_step or get_messages.
input=$(cat)
own=${input%%\"tool_input\":*}
session=$(printf '%s' "$own" | sed -n 's/^{"session_id":"\([A-Za-z0-9_-]\{1,128\}\)".*/\1/p')
[ -n "$session" ] && [ -n "${CLAUDE_PLUGIN_DATA:-}" ] || exit 0
file=$CLAUDE_PLUGIN_DATA/inbox/$session.key
mark=$CLAUDE_PLUGIN_DATA/inbox/$session.registered
LC_ALL=C grep -Eq '^[A-Za-z0-9_-]{43}$' "$file" 2>/dev/null || exit 0
sum=$(cksum <"$file")
[ "$(cat "$mark" 2>/dev/null)" != "$sum" ] || exit 0
here=$(cd "$(dirname "$0")" && pwd)
# The server's own answer, as an exit 0 also means that nothing was sent (no workspace, not signed in).
answer=$(printf '%s' "$input" | python3 -I "$here/ergana-hook.py" report_step 10 2>/dev/null)
[ "$answer" = '{"ok":true}' ] && (umask 077 && printf '%s\n' "$sum" >"$mark") 2>/dev/null
exit 0
