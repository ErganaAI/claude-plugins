#!/bin/sh
# The checkout the rules check is due for when it is not the one the agent stands in (server#4150): the refusal of the
# agent's check_done names it by its fingerprint (due_fingerprint), so the check judges it from where the agent stands,
# outside the session's working directories included, with no `cd`.
#   due-checkout.sh name <session> <folder> [<fingerprint>]   after a check_done answered in <folder>: keeps the path
#       of the checkout of that fingerprint in due/<session>.<folder's checkout>; with none, or none found, nothing is kept
#   due-checkout.sh of <session> <folder>                     prints the checkout to judge: the path kept, else <folder>
# Only a checkout this session's own record lists as changed (own/<session>, own-work.py) is ever fingerprinted or
# printed: the server sends no path, and a kept path the record does not list is refused, never read. An Ergana that
# names none, or a checkout that moved since, leaves the folder the agent stands in, as before.
mode=${1:-} session=${2:-} folder=${3:-} named=${4:-}
data=${CLAUDE_PLUGIN_DATA:-/nonexistent}
here=$(cd "$(dirname "$0")" && pwd)
case $session in '' | *[!A-Za-z0-9_-]*) session= ;; esac
file=
[ -n "$session" ] && key=$("$here/fingerprint.sh" --key "$folder") && [ -n "$key" ] && file=$data/due/$session.$key
if [ "$mode" = of ]; then
  [ -n "$file" ] && path=$(cat "$file" 2>/dev/null) && case $path in /*) ;; *) false ;; esac &&
    grep -Fxq -- "$path" "$data/own/$session" 2>/dev/null && [ -d "$path" ] || path=$folder
  printf '%s\n' "$path"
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
