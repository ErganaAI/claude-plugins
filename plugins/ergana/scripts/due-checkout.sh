#!/bin/sh
# The checkout the rules check is due for when it is not the one the agent stands in (server#4150): the refusal of the
# agent's check_done names it by its fingerprint (due_fingerprint), so the check judges it from where the agent stands,
# outside the session's working directories included, with no `cd`.
#   due-checkout.sh name <session> <folder> [<fingerprint>]   after a check_done answered in <folder>: keeps the path
#       of the checkout of that fingerprint in due/<session>.<folder's checkout>; with none, or none found, nothing is kept
#   due-checkout.sh begin <session> <folder> [<agent>]        prints the checkout to judge, as of;
#       and keeps it for that agent's check (due/<session>@<agent>), which stays on it whatever check_done answers since;
#       with no path kept and nothing to check in <folder>, the one other checkout this session's work still has to
#       check (own-work.py unjudged, server#3737: a check asked by a merge or a landing, which names none)
#   due-checkout.sh of <session> <folder> [<agent>]           prints the checkout that agent's check began on, else the
#       path kept, else <folder>
#   due-checkout.sh forget <session> <folder> [<agent>]       that agent's check of <folder>'s checkout is recorded: every
#       name of it is forgotten
# Only a checkout this session's own record lists as changed (own/<session>, own-work.py) is ever fingerprinted or
# printed: the server sends no path, and a kept path the record does not list is refused, never read. An Ergana that
# names none, or a checkout that moved since, leaves the folder the agent stands in, as before.
mode=${1:-} session=${2:-} folder=${3:-} named=${4:-} agent=${4:-}
data=${CLAUDE_PLUGIN_DATA:-/nonexistent}
here=$(cd "$(dirname "$0")" && pwd)
case $session in '' | *[!A-Za-z0-9_-]*) session= ;; esac
file=
[ -n "$session" ] && key=$("$here/fingerprint.sh" --key "$folder") && [ -n "$key" ] && file=$data/due/$session.$key
# kept <file>: the path it holds, when it is the agent's folder or one this session's record lists
kept() {
  path=$(cat "$1" 2>/dev/null) && case $path in /*) ;; *) false ;; esac &&
    { [ "$path" = "$folder" ] || grep -Fxq -- "$path" "$data/own/$session" 2>/dev/null; } && [ -d "$path" ]
}
case $agent in '' | *[!A-Za-z0-9_-]*) began= ;; *) began=${session:+$data/due/$session@$agent} ;; esac
if [ "$mode" = of ] || [ "$mode" = begin ]; then
  if [ -z "$began" ] || ! kept "$began"; then
    if ! { [ -n "$file" ] && kept "$file"; }; then
      path=
      [ "$mode" = begin ] && [ -n "$file" ] && grep -q '^+[0-9a-f]' "$data/own/$session" 2>/dev/null &&
        "$here/fingerprint.sh" --empty "$folder" &&
        path=$(python3 -I "$here/own-work.py" unjudged "$session" "$folder" 2>/dev/null)
      [ -n "$path" ] || path=$folder
    fi
  fi
  if [ "$mode" = begin ] && [ -n "$began" ]; then
    (umask 077 && mkdir -p "$data/due" && printf '%s\n' "$path" >"$began") 2>/dev/null
  fi
  printf '%s\n' "$path"
  exit 0
fi
if [ "$mode" = forget ] && [ -n "$session" ]; then
  [ -z "$began" ] || rm -f "$began"
  top=$(git -C "$folder" rev-parse --show-toplevel 2>/dev/null) || exit 0
  for each in "$data/due/$session."*; do
    [ "$(cat "$each" 2>/dev/null)" = "$top" ] && rm -f "$each"
  done
  exit 0
fi
[ "$mode" = name ] && [ -n "$file" ] || exit 0
rm -f "$file"
printf '%s' "$named" | LC_ALL=C grep -Eq '^[0-9a-f]{64}$' || exit 0
until=$(($(date +%s) + 4)) # with fingerprint.sh's own 5 s, inside the hook's time
grep '^/' "$data/own/$session" 2>/dev/null | sort -u | while IFS= read -r path; do
  [ "$(date +%s)" -lt "$until" ] || break
  [ "$("$here/fingerprint.sh" "$path")" = "$named" ] || continue
  (umask 077 && mkdir -p "$data/due" && printf '%s\n' "$path" >"$file") 2>/dev/null
  break
done
exit 0
