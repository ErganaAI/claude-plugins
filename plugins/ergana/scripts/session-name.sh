#!/bin/sh
# UserPromptSubmit: give the session Claude's own title as its name, so the prompt hook's
# session_state sends it to Ergana as ${session_title} (the only title a hook can pass on; Claude
# Code hands hooks a custom name, never its ai-title). The name is what the Claude app and Orca
# show. A name the person set (/rename, -n, Remote Control) keeps its words and is never replaced:
# this script only renames a session it named itself, when the ai-title changes.
# Other tools declare parts of the title in ${CLAUDE_CONFIG_DIR:-$HOME/.claude}/session-title/<session id>/
# as <tool>.prefix and <tool>.suffix (file-name order); the title is prefixes + name + suffixes.
# The state file session-names/<session id> keeps nine lines: the owner of the name (ergana or
# person), the name alone, the full title last set, the full title before that, the transcript's size when the
# last one was set, then the prefixes and the suffixes the last title carries, and those the one before carries.
# The titles are JSON-escaped as the transcript has them. Four lines (an earlier version) stop at the title before;
# a one-line state file (0.23.0) is the plugin's name and title. plain_name (ergana-hook.py) reads it by the same rules.
# No jq: the transcript is matched as text. Without the plugin's data folder, nothing is done.
[ -n "${CLAUDE_PLUGIN_DATA:-}" ] || exit 0
LC_ALL=C
export LC_ALL
input=$(cat)
id=$(printf '%s' "$input" | sed -n 's/.*"session_id"[[:space:]]*:[[:space:]]*"\([A-Za-z0-9-]\{1,128\}\)".*/\1/p' | head -n 1)
transcript=$(printf '%s' "$input" | sed -n 's/.*"transcript_path"[[:space:]]*:[[:space:]]*"\([^"\\]*\)".*/\1/p' | head -n 1)
[ -n "$id" ] && [ -f "$transcript" ] || exit 0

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

now=$(wc -c <"$transcript" | tr -d ' ')
# The latest generated title, then the latest title set (JSON-escaped), one per line, empty when none. Searched from the
# end of the file: a long session's transcript is hundreds of MB, and grep on all of it takes longer than the hook's
# timeout. The hook's own session_title is only the title set, never the generated one. A failed search names nothing:
# read as "no title set", it would write over the person's name.
titles=$(python3 -I -c '
import mmap, re, sys
def latest(m, field):
    key = b"\"" + field + b"\":\""
    end = len(m)
    while (at := m.rfind(key, 0, end)) >= 0:
        if value := re.compile(rb"((?:[^\"\\\n]|\\.)*)\"").match(m, at + len(key)):
            return value[1]
        end = at
    return b""
with open(sys.argv[1], "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as m:
    sys.stdout.buffer.write(latest(m, b"aiTitle") + b"\n" + latest(m, b"customTitle") + b"\n")
' "$transcript" 2>/dev/null) || exit 0
ai=$(printf '%s\n' "$titles" | sed -n 1p)
cur=$(printf '%s\n' "$titles" | sed -n 2p)

dir="$CLAUDE_PLUGIN_DATA/session-names"
file="$dir/$id"
owner=ergana name= last= before= size= lastpre= lastsuf= beforepre= beforesuf=
if [ -f "$file" ]; then
  if [ "$(wc -l <"$file" | tr -d ' ')" -ge 4 ]; then
    owner=$(sed -n 1p "$file"); name=$(sed -n 2p "$file")
    last=$(sed -n 3p "$file"); before=$(sed -n 4p "$file"); size=$(sed -n 5p "$file")
    lastpre=$(sed -n 6p "$file"); lastsuf=$(sed -n 7p "$file")
    beforepre=$(sed -n 8p "$file"); beforesuf=$(sed -n 9p "$file")
  else
    name=$(cat "$file"); last=$name
  fi
fi

# Whether the title before the last is there because the person came back to it: the last title was written since it was
# set. Else it only is not written yet.
came_back() {
  case $size in '' | *[!0-9]*) return 1 ;; esac
  tail -c "+$((size + 1))" "$transcript" 2>/dev/null | grep -F -e "\"customTitle\":\"$last\"" >/dev/null
}

if [ -z "$cur" ] || [ "$cur" = "$last" ] || { [ -n "$before" ] && [ "$cur" = "$before" ] && ! came_back; }; then
  # Still the title this script set: the plugin's name follows Claude's, the person's is kept.
  if [ "$owner" = ergana ] && [ -n "$ai" ]; then name=$ai; fi
  seen=$last seenpre=$lastpre seensuf=$lastsuf
else
  # A title the plugin did not set is the person's new name, without the parts it already carries: those of the title
  # they edited, which may no longer be the ones declared now.
  owner=person name=$cur seen=$cur seenpre= seensuf=
  for part in "$lastpre" "$pre" "$beforepre"; do
    if [ -n "$part" ] && [ "${name#"$part"}" != "$name" ]; then name=${name#"$part"}; seenpre=$part; break; fi
  done
  for part in "$lastsuf" "$suf" "$beforesuf"; do
    if [ -n "$part" ] && [ "${name%"$part"}" != "$name" ]; then name=${name%"$part"}; seensuf=$part; break; fi
  done
fi
[ -n "$name" ] || exit 0

title="$pre$name$suf"
if [ "$title" != "$last" ]; then before=$seen beforepre=$seenpre beforesuf=$seensuf size=$now; fi
mkdir -p "$dir" 2>/dev/null || exit 0
tmp=$(mktemp "$dir/.$id.XXXXXX" 2>/dev/null) || exit 0
if printf '%s\n' "$owner" "$name" "$title" "$before" "$size" "$pre" "$suf" "$beforepre" "$beforesuf" >"$tmp" && mv -f "$tmp" "$file"; then :; else
  rm -f "$tmp"; exit 0
fi
[ "$title" != "$cur" ] || exit 0
printf '{"hookSpecificOutput":{"hookEventName":"UserPromptSubmit","sessionTitle":"%s"}}\n' "$title"
