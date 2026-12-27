#!/bin/sh
# plugins/ergana/scripts/session-name.sh: the UserPromptSubmit hook names the session Claude's own
# title, wrapped in the prefixes and suffixes other tools declare in
# $CLAUDE_CONFIG_DIR/session-title/<session id>/<tool>.prefix|suffix; a name the person chose keeps its
# words; invalid parts are ignored; no CLAUDE_PLUGIN_DATA, nothing named and nothing written:
#   sh tests/session-name.test.sh
set -u
here=$(cd "$(dirname "$0")/.." && pwd)
script="$here/plugins/ergana/scripts/session-name.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
failed=0
export HOME="$tmp/home" CLAUDE_CONFIG_DIR="$tmp/home/.claude" CLAUDE_PLUGIN_DATA="$tmp/data" TMPDIR="$tmp/tmp"
mkdir -p "$HOME" "$TMPDIR"
parts="$CLAUDE_CONFIG_DIR/session-title/s1"
state="$CLAUDE_PLUGIN_DATA/session-names/s1"
tr="$tmp/transcript.jsonl"

reset() { rm -rf "$CLAUDE_PLUGIN_DATA" "$CLAUDE_CONFIG_DIR" "$tr"; mkdir -p "$parts"; : >"$tr"; }
# ai <escaped title> / custom <escaped title>: append to the transcript
ai() { printf '{"type":"ai-title","aiTitle":"%s","sessionId":"s1"}\n' "$1" >>"$tr"; }
custom() { printf '{"type":"custom-title","customTitle":"%s","sessionId":"s1"}\n' "$1" >>"$tr"; }
# prompt: the hook's answer for one prompt
prompt() { printf '{"session_id":"s1","transcript_path":"%s","hook_event_name":"UserPromptSubmit"}' "$tr" | sh "$script"; }
# title <answer>: the sessionTitle parsed, empty when none
title() { printf '%s' "$1" | python3 -c 'import json,sys
t=sys.stdin.read()
print(json.loads(t)["hookSpecificOutput"]["sessionTitle"] if t.strip() else "",end="")'; }
# check <name> <got> <want>
check() {
  if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: got [$2], want [$3]"; failed=1; fi
}

# (a) no part, no title: Claude's title, as today
reset; ai 'Fix billing'
out=$(prompt); check a "$(title "$out")" 'Fix billing'
case "$out" in '{"hookSpecificOutput":{"hookEventName":"UserPromptSubmit","sessionTitle":"Fix billing"}}') ;; *) echo "FAIL a: answer shape: $out"; failed=1 ;; esac

# (b) a prefix
reset; printf 'F3 · ' >"$parts/a.prefix"; ai 'Fix billing'
check b "$(title "$(prompt)")" 'F3 · Fix billing'

# (c) two prefixes in file-name order, then the suffix
reset; printf 'Z' >"$parts/z.prefix"; printf 'A' >"$parts/a.prefix"; printf ' (s)' >"$parts/m.suffix"; ai 'Fix billing'
check c "$(title "$(prompt)")" 'AZFix billing (s)'

# (d) Claude's title changes: parts stay around the new one, the fourth line holds the previous title
reset; printf 'F3 · ' >"$parts/a.prefix"; ai 'Fix billing'; prompt >/dev/null
custom 'F3 · Fix billing'; ai 'Fix invoices'
check d "$(title "$(prompt)")" 'F3 · Fix invoices'
check d-state "$(sed -n '1p;2p;3p;4p' "$state" | tr '\n' '|')" 'ergana|Fix invoices|F3 · Fix invoices|F3 · Fix billing|'

# (e) the person renames: words kept, parts added, later aiTitles never replace it
reset; printf 'F3 · ' >"$parts/a.prefix"; ai 'Fix billing'; prompt >/dev/null
custom 'F3 · Fix billing'; custom 'My work'
check e1 "$(title "$(prompt)")" 'F3 · My work'
check e-owner "$(sed -n 1p "$state")" person
custom 'F3 · My work'; ai 'Something else'
check e2 "$(prompt)" ''

# (f) the declared prefix changes
printf 'F4 · ' >"$parts/a.prefix"
check f "$(title "$(prompt)")" 'F4 · My work'

# (g) invalid parts are ignored, the answer stays JSON
for case in quote backslash control long cyr bad nl2; do
  reset; ai 'Fix billing'
  case $case in
    quote) printf 'a"b' ;;
    backslash) printf 'a\\b' ;;
    control) printf 'a\001b' ;;
    long) printf '123456789012345678901234567890123' ;;
    cyr) printf 'жжжжжжжжжжжжжжжжж' ;;
    bad) printf 'a\311b' ;;
    nl2) printf 'F3 \n\n' ;;
  esac >"$parts/a.prefix"
  check "g-$case" "$(title "$(prompt)")" 'Fix billing'
done
reset; ai 'Fix billing'; printf 'F3 · \n' >"$parts/a.prefix"
check g-newline "$(title "$(prompt)")" 'F3 · Fix billing'
reset; ai 'Fix billing'; printf '12345678901234567890123456789012' >"$parts/a.prefix"
check g-32 "$(title "$(prompt)")" '12345678901234567890123456789012Fix billing'

# (h) a one-line state of 0.23.0 equal to the current title: still the plugin's, renamed
reset; mkdir -p "$CLAUDE_PLUGIN_DATA/session-names"; printf '%s' 'Old name' >"$state"
ai 'New name'; custom 'Old name'
check h "$(title "$(prompt)")" 'New name'

# (i) the title already is the composed one
reset; printf 'F3 · ' >"$parts/a.prefix"; ai 'Fix billing'; custom 'F3 · Fix billing'
check i "$(prompt)" ''

# (j) no plugin data folder: nothing named, nothing written under TMPDIR
reset; ai 'Fix billing'
out=$(unset CLAUDE_PLUGIN_DATA; printf '{"session_id":"s1","transcript_path":"%s"}' "$tr" | sh "$script")
check j "$out" ''
check j-tmp "$(find "$TMPDIR" -mindepth 1 | wc -l | tr -d ' ')" 0

# (k) a title with a double quote and a backslash
reset; ai 'Fix \"x\" in a\\b'
check k "$(title "$(prompt)")" 'Fix "x" in a\b'


# (l) the person renames back to the title before (#87): Claude Code wrote the last title, then theirs. Theirs is kept
reset; printf 'F3 · ' >"$parts/a.prefix"; ai 'Fix billing'; prompt >/dev/null
custom 'F3 · Fix billing'; ai 'Fix invoices'; prompt >/dev/null
custom 'F3 · Fix invoices'; custom 'F3 · Fix billing'
check l1 "$(prompt)" ''
check l1-state "$(sed -n '1p;2p' "$state" | tr '\n' '|')" 'person|Fix billing|'
ai 'Something else'
check l2 "$(prompt)" ''
printf 'F4 · ' >"$parts/a.prefix"
check l3 "$(title "$(prompt)")" 'F4 · Fix billing'

# (m) the title before is still there because the last one is not written yet: the plugin's name goes on
reset; ai 'Fix billing'; prompt >/dev/null
custom 'Fix billing'; ai 'Fix invoices'; prompt >/dev/null
custom 'Fix billing'
check m "$(title "$(prompt)")" 'Fix invoices'
check m-owner "$(sed -n 1p "$state")" ergana

# (n) a declared part changed, then the person edits the title they see (#88): the part it carries is not a word of theirs
reset; printf 'F3 · ' >"$parts/a.prefix"; printf ' [a]' >"$parts/a.suffix"; ai 'Fix billing'; prompt >/dev/null
custom 'F3 · Fix billing [a]'
printf 'F4 · ' >"$parts/a.prefix"; printf ' [b]' >"$parts/a.suffix"; custom 'F3 · My work [a]'
check n1 "$(title "$(prompt)")" 'F4 · My work [b]'
check n1-again "$(title "$(prompt)")" 'F4 · My work [b]'
custom 'F4 · My work [b]'; rm "$parts/a.prefix" "$parts/a.suffix"; custom 'F4 · My other work [b]'
check n2 "$(title "$(prompt)")" 'My other work'

# (o) the four lines of an earlier version: read as before
reset; mkdir -p "$CLAUDE_PLUGIN_DATA/session-names"; printf 'ergana\nNew\nNew\nOld\n' >"$state"
ai 'New'; custom 'New'; custom 'Old'
check o "$(title "$(prompt)")" 'New'

# (p) a long session: 2 GB (a hole, no disk used) between two titles, answered well within the hook's 10 s
far() { python3 -c 'import os,sys; os.truncate(sys.argv[1], os.path.getsize(sys.argv[1]) + 2_000_000_000)' "$tr"; echo >>"$tr"; }
reset; printf 'F3 · ' >"$parts/a.prefix"; ai 'Old name'; prompt >/dev/null; far; custom 'F3 · Old name'; ai 'New name'
from=$(date +%s)
check p-end "$(title "$(prompt)")" 'F3 · New name'
check p-time "$([ $(($(date +%s) - from)) -lt 5 ] && echo fast)" fast
# the person's name is far from the end, a later generated title is not: the name stays
reset; ai 'Auto'; prompt >/dev/null; custom 'Auto'; custom 'My work'; far; ai 'Auto 2'
check p-person "$(prompt)$(sed -n '1p;2p' "$state" | tr '\n' '|')" 'person|My work|'
# the generated title is far from the end, the title set is not
reset; printf 'F3 · ' >"$parts/a.prefix"; ai 'Auto'; prompt >/dev/null; ai 'Auto 2'; far; custom 'F3 · Auto'
check p-generated "$(title "$(prompt)")" 'F3 · Auto 2'
# a title still being written is not read
reset; ai 'Whole'; printf '{"type":"ai-title","aiTitle":"Cut' >>"$tr"
check p-cut "$(title "$(prompt)")" 'Whole'

# (q) the search fails: nothing is named, the person's name is not written over
reset; ai 'Auto'; prompt >/dev/null; custom 'Auto'; custom 'My work'
mkdir -p "$tmp/bin"; printf '#!/bin/sh\nexit 1\n' >"$tmp/bin/python3"; chmod +x "$tmp/bin/python3"
check q "$(PATH="$tmp/bin:$PATH" prompt)" ''
check q-after "$(prompt)$(sed -n '1p;2p' "$state" | tr '\n' '|')" 'person|My work|'

exit $failed
