#!/bin/sh
# UserPromptSubmit: give the session Claude's own title as its name, so the prompt hook's
# session_state sends it to Ergana as ${session_title} (the only title a hook can pass on; Claude
# Code hands hooks a custom name, never its ai-title). The name is what the Claude app and Orca
# show. A name the person set (/rename, -n, Remote Control) keeps its words and is never replaced:
# this script only renames a session it named itself, when the ai-title changes.
# Other tools declare parts of the title in ${CLAUDE_CONFIG_DIR:-$HOME/.claude}/session-title/<session id>/
# as <tool>.prefix and <tool>.suffix (file-name order); the title is prefixes + name + suffixes.
# The state file session-names/<session id> keeps four lines: the owner of the name (ergana or
# person), the name alone, the full title last set, the full title set before that; the titles are
# JSON-escaped as the transcript has them. A one-line state file (0.23.0) is the plugin's name and title.
# No jq: the transcript is matched as text. Without the plugin's data folder, nothing is done.
[ -n "${CLAUDE_PLUGIN_DATA:-}" ] || exit 0
LC_ALL=C
export LC_ALL
input=$(cat)
id=$(printf '%s' "$input" | sed -n 's/.*"session_id"[[:space:]]*:[[:space:]]*"\([A-Za-z0-9-]\{1,128\}\)".*/\1/p' | head -n 1)
transcript=$(printf '%s' "$input" | sed -n 's/.*"transcript_path"[[:space:]]*:[[:space:]]*"\([^"\\]*\)".*/\1/p' | head -n 1)
[ -n "$id" ] && [ -f "$transcript" ] || exit 0

# The latest value of a transcript entry's string field (JSON-escaped), empty when none.
latest() {
  grep -o "\"$1\":\"\\([^\"\\\\]\\|\\\\.\\)*\"" "$transcript" 2>/dev/null | tail -n 1 |
    sed "s/^\"$1\":\"//; s/\"\$//"
}

# The declared parts of one kind (prefix or suffix), concatenated in file-name order. A part is the
# file's bytes minus one trailing newline, used only when valid UTF-8, at most 32 bytes, with no
# double quote, backslash or control character.
parts() {
  dir="${CLAUDE_CONFIG_DIR:-$HOME/.claude}/session-title/$id"
  out=
  for f in "$dir"/*."$1"; do
    [ -f "$f" ] || continue
    size=$(wc -c <"$f" | tr -d ' ')
    if [ "$size" -gt 0 ] && [ "$(tail -c 1 "$f" | od -An -tx1 | tr -d ' ')" = 0a ]; then size=$((size - 1)); fi
    [ "$size" -gt 0 ] && [ "$size" -le 32 ] || continue
    [ "$(head -c "$size" "$f" | tr -d '\000-\037\177"\\' | wc -c | tr -d ' ')" = "$size" ] || continue
    head -c "$size" "$f" | iconv -f UTF-8 -t UTF-8 >/dev/null 2>&1 || continue
    text=$(head -c "$size" "$f"; printf x)
    out="$out${text%x}"
  done
  printf '%s' "$out"
}
pre=$(parts prefix; printf x); pre=${pre%x}
suf=$(parts suffix; printf x); suf=${suf%x}

ai=$(latest aiTitle)
cur=$(latest customTitle)

dir="$CLAUDE_PLUGIN_DATA/session-names"
file="$dir/$id"
owner=ergana name= last= before=
if [ -f "$file" ]; then
  if [ "$(wc -l <"$file" | tr -d ' ')" -ge 4 ]; then
    owner=$(sed -n 1p "$file"); name=$(sed -n 2p "$file")
    last=$(sed -n 3p "$file"); before=$(sed -n 4p "$file")
  else
    name=$(cat "$file"); last=$name
  fi
fi

if [ -z "$cur" ] || [ "$cur" = "$last" ] || { [ -n "$before" ] && [ "$cur" = "$before" ]; }; then
  # Still the title this script set: the plugin's name follows Claude's, the person's is kept.
  if [ "$owner" = ergana ] && [ -n "$ai" ]; then name=$ai; fi
else
  # A title the plugin did not set is the person's new name, without the parts it already carries.
  owner=person
  name=$cur
  if [ -n "$pre" ]; then name=${name#"$pre"}; fi
  if [ -n "$suf" ]; then name=${name%"$suf"}; fi
fi
[ -n "$name" ] || exit 0

title="$pre$name$suf"
if [ "$title" != "$last" ]; then before=$last; fi
mkdir -p "$dir" 2>/dev/null || exit 0
tmp=$(mktemp "$dir/.$id.XXXXXX" 2>/dev/null) || exit 0
if printf '%s\n%s\n%s\n%s\n' "$owner" "$name" "$title" "$before" >"$tmp" && mv -f "$tmp" "$file"; then :; else
  rm -f "$tmp"; exit 0
fi
[ "$title" != "$cur" ] || exit 0
printf '{"hookSpecificOutput":{"hookEventName":"UserPromptSubmit","sessionTitle":"%s"}}\n' "$title"
