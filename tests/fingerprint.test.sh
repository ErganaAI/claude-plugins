#!/bin/sh
# plugins/ergana/scripts/fingerprint.sh on throwaway repositories:
#   sh tests/fingerprint.test.sh
set -u
here=$(cd "$(dirname "$0")/.." && pwd)
fp="$here/plugins/ergana/scripts/fingerprint.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
failed=0
export GIT_CONFIG_GLOBAL=/dev/null GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@t GIT_COMMITTER_NAME=t \
  GIT_COMMITTER_EMAIL=t@t HOME="$tmp/home"
mkdir "$HOME"

# same|differs <name> <before> <after>
same() {
  if [ -n "$2" ] && [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: $2 != $3"; failed=1; fi
}
differs() {
  if [ -n "$3" ] && [ "$2" != "$3" ]; then echo "ok   $1"; else echo "FAIL $1: $2 = $3"; failed=1; fi
}

repo="$tmp/repo"
git init -q -b main "$repo"
printf 'print(1)\n' >"$repo/app.py"
printf 'build/\n' >"$repo/.gitignore"
git -C "$repo" add . && git -C "$repo" commit -qm one
start=$("$fp" "$repo")

same unchanged "$start" "$("$fp" "$repo")"
mkdir -p "$repo/sub"
same "same from a subfolder" "$start" "$("$fp" "$repo/sub")"

printf 'print(2)\n' >"$repo/app.py"
edited=$("$fp" "$repo")
differs edited "$start" "$edited"
printf 'print(1)\n' >"$repo/app.py"
same "edit then revert" "$start" "$("$fp" "$repo")"

mkdir -p "$repo/build" && printf 'x' >"$repo/build/out.bin"
same "ignored file added" "$start" "$("$fp" "$repo")"

mkdir -p "$tmp/scratchpad/audio" && printf 'RIFF' >"$tmp/scratchpad/audio/a.wav"
same "write outside the repository" "$start" "$("$fp" "$repo")"

printf 'new\n' >"$repo/notes.md"
untracked=$("$fp" "$repo")
differs "untracked file added" "$start" "$untracked"
printf 'other\n' >"$repo/notes.md"
differs "untracked file's content changed" "$untracked" "$("$fp" "$repo")"
rm "$repo/notes.md"

printf '\001\002' >"$repo/logo.bin" && git -C "$repo" add logo.bin && git -C "$repo" commit -qm bin
binary=$("$fp" "$repo")
printf '\001\003' >"$repo/logo.bin"
first=$("$fp" "$repo")
printf '\001\004' >"$repo/logo.bin"
differs "a binary rewritten again" "$first" "$("$fp" "$repo")"
git -C "$repo" checkout -q logo.bin
same "binary restored" "$binary" "$("$fp" "$repo")"

printf 'print(3)\n' >"$repo/app.py" && git -C "$repo" commit -qam three
differs "commit, no origin/HEAD" "$binary" "$("$fp" "$repo")"

clone="$tmp/clone"
git clone -q "$repo" "$clone"
differs "another checkout of the same commit" "$("$fp" "$repo")" "$("$fp" "$clone")"
before=$("$fp" "$clone")
printf 'print(4)\n' >"$clone/app.py"
pending=$("$fp" "$clone")
differs "edit in a clone of origin" "$before" "$pending"
git -C "$clone" commit -qam four
same "the same change committed (the base is origin's)" "$pending" "$("$fp" "$clone")"
git -C "$clone" update-ref refs/remotes/origin/HEAD HEAD
differs "origin/HEAD moved onto the commit" "$pending" "$("$fp" "$clone")"

# A worktree nested in the checkout (Claude Code's .claude/worktrees/agent-*, ignored), where another
# agent of the session commits, pushes its branch and fetches: the session checkout's fingerprint
# stays, since it hashes only that checkout's base, diff and untracked files (DR-0032.D1).
git clone -q "$clone" "$tmp/session"
session="$tmp/session"
git -C "$session" switch -q -c feature
printf 'print(7)\n' >"$session/app.py" && git -C "$session" commit -qam seven
printf 'pending\n' >"$session/pending.md"
printf '.claude/worktrees/\n' >>"$session/.git/info/exclude"
git -C "$session" worktree add -q -b agent-x "$session/.claude/worktrees/agent-x"
outer=$("$fp" "$session")
nested="$session/.claude/worktrees/agent-x"
printf 'print(8)\n' >"$nested/app.py" && git -C "$nested" commit -qam eight
git -C "$nested" push -q origin agent-x 2>/dev/null
git -C "$nested" fetch -q origin
printf 'dirty\n' >"$nested/wip.md"
same "a nested worktree commits, pushes and fetches" "$outer" "$("$fp" "$session")"
differs "the nested worktree has its own fingerprint" "$outer" "$("$fp" "$nested")"
printf 'more\n' >>"$session/pending.md"
differs "the session checkout itself changed" "$outer" "$("$fp" "$session")"
# With no exclude listing it, a nested worktree or repository is an untracked "dir/": left out, so the
# fingerprint neither changes nor fails, and an otherwise empty checkout stays empty.
bare="$tmp/bare"
git clone -q "$clone" "$bare"
alone=$("$fp" "$bare")
git -C "$bare" worktree add -q -b agent-y "$bare/.claude/worktrees/agent-y"
git init -q "$bare/vendor/lib" && printf 'x\n' >"$bare/vendor/lib/f"
same "a nested worktree and repository no exclude lists" "$alone" "$("$fp" "$bare")"
if "$fp" --empty "$bare"; then echo "ok   --empty: only nested checkouts"; else echo "FAIL --empty: only nested checkouts"; failed=1; fi
printf 'x\n' >"$bare/notes.md"
differs "an untracked file beside them" "$alone" "$("$fp" "$bare")"

# What the diff leaves out (claude-plugins#368): a submodule's own edits, the edits of files marked skip-worktree or
# assume-unchanged. With none of them, the value is the one it always was.
part="$tmp/part"
git clone -q "$repo" "$part"
printf 'print(20)\n' >"$part/app.py"
plain=$("$fp" "$part")
{
  git -C "$part" rev-parse --show-toplevel && git -C "$part" merge-base HEAD origin/HEAD &&
    git -C "$part" diff --binary HEAD
} >"$tmp/value"
same "an ordinary edit hashes the diff alone" "$plain" \
  "$({ shasum -a 256 2>/dev/null || sha256sum; } <"$tmp/value" | cut -c1-64)"
git -C "$part" add app.py
same "the edit staged as it is" "$plain" "$("$fp" "$part")"
printf 'print(21)\n' >"$part/app.py" && git -C "$part" add app.py && printf 'print(20)\n' >"$part/app.py"
same "a partly staged file: the check judged the one on disk" "$plain" "$("$fp" "$part")"
git -C "$part" add app.py
same "its rest staged" "$plain" "$("$fp" "$part")"
git -C "$part" commit -qm part
same "then committed: not asked again" "$plain" "$("$fp" "$part")"
git -C "$part" reset -q --hard HEAD~1

git -c protocol.file.allow=always -C "$part" submodule --quiet add "$repo" "my lib"
git -C "$part" commit -qm lib
clean=$("$fp" "$part")
git -C "$part/my lib" fetch -q
same "a submodule that only fetched" "$clean" "$("$fp" "$part")"
printf 'print(23)\n' >"$part/my lib/app.py"
dirty=$("$fp" "$part")
differs "a submodule edited" "$clean" "$dirty"
same "a submodule left as it was, by a relative path" "$dirty" \
  "$(cd "$here/plugins/ergana/scripts" && ./fingerprint.sh "$part")"
printf 'print(24)\n' >"$part/my lib/app.py"
differs "a submodule already edited, edited further" "$dirty" "$("$fp" "$part")"
git -C "$part/my lib" checkout -q app.py
printf 'new\n' >"$part/my lib/new.md"
added=$("$fp" "$part")
differs "a submodule's untracked file" "$clean" "$added"
printf 'newer\n' >"$part/my lib/new.md"
differs "a submodule's untracked file, edited" "$added" "$("$fp" "$part")"
rm "$part/my lib/new.md"
same "a submodule restored" "$clean" "$("$fp" "$part")"

for mark in skip-worktree assume-unchanged; do
  git -C "$part" update-index "--$mark" app.py
  same "a file marked $mark, not edited" "$clean" "$("$fp" "$part")"
  printf 'print(25)\n' >"$part/app.py"
  first=$("$fp" "$part")
  differs "a file marked $mark, edited" "$clean" "$first"
  printf 'print(26)\n' >"$part/app.py"
  differs "a file marked $mark, edited further" "$first" "$("$fp" "$part")"
  git -C "$part" config filter.evil.clean "touch $tmp/ran-filter; cat" && printf 'app.py filter=evil\n' >"$part/.git/info/attributes"
  same "a file marked $mark, with a filter" "$("$fp" "$part")" "$("$fp" "$part")"
  rm "$part/.git/info/attributes" "$part/app.py"
  git -C "$part" update-index "--no-$mark" app.py && git -C "$part" checkout -q app.py
done
# A marked symbolic link is its own text, whatever it leads to: a file, a folder, nothing.
mkdir "$part/dir"
for to in app.py dir nowhere; do
  ln -s "$to" "$part/link-$to" && git -C "$part" add "link-$to" && git -C "$part" commit -qm "link $to"
  unmarked=$("$fp" "$part")
  git -C "$part" update-index --skip-worktree "link-$to"
  same "a marked link to $to, not edited" "$unmarked" "$("$fp" "$part")"
  ln -sfn elsewhere "$part/link-$to"
  first=$("$fp" "$part")
  differs "a marked link to $to, led elsewhere" "$unmarked" "$first"
  ln -sfn "else where" "$part/link-$to"
  differs "a marked link to $to, led further" "$first" "$("$fp" "$part")"
  rm "$part/link-$to" && printf '%s' "$to" >"$part/link-$to"
  differs "a marked link to $to, now a file that holds its text" "$unmarked" "$("$fp" "$part")"
  rm "$part/link-$to" && git -C "$part" update-index --no-skip-worktree "link-$to" && git -C "$part" checkout -q "link-$to"
done
unmarked=$("$fp" "$part")
git -C "$part" update-index --assume-unchanged app.py && rm "$part/app.py" && ln -s nowhere "$part/app.py"
differs "a marked file, now a link to nothing" "$unmarked" "$("$fp" "$part")"
rm "$part/app.py" && mkdir "$part/app.py" && printf 'x\n' >"$part/app.py/x"
differs "a marked file, now a folder" "$unmarked" "$("$fp" "$part")"
mv "$part/app.py" "$tmp/gone" && git -C "$part" update-index --no-assume-unchanged app.py && git -C "$part" checkout -q app.py

mkdir "$part/far" "$part/near" && printf 'far\n' | tee "$part/far/f" >"$part/near/n" && git -C "$part" add far near && git -C "$part" commit -qm far
whole=$("$fp" "$part")
git -C "$part" sparse-checkout set near 2>/dev/null
[ ! -e "$part/far/f" ] || { echo "FAIL setup: the checkout is not sparse"; failed=1; }
same "a sparse checkout's absent files" "$whole" "$("$fp" "$part")"

# Many marked files and links are read within the 5 s.
many="$tmp/many"
git init -q "$many"
blob=$(printf 'nowhere' | git -C "$many" hash-object -w --stdin)
awk -v blob="$blob" 'BEGIN { for (n = 0; n < 6000; n++) print (n % 2 ? 100644 : 120000) " " blob "\tf" n }' </dev/null >"$tmp/list"
git -C "$many" update-index --index-info <"$tmp/list" && git -C "$many" checkout-index -a &&
  git -C "$many" commit -qm many && cut -f2 "$tmp/list" | git -C "$many" update-index --skip-worktree --stdin
whole=$("$fp" "$many")
rm "$many/f4000" && ln -s elsewhere "$many/f4000"
differs "3000 marked files and 3000 marked links, one led elsewhere" "$whole" "$("$fp" "$many")"

# In a partial clone, no missing blob is fetched, nor its remote's program run, and the value still comes.
git -C "$part" config uploadpack.allowFilter true
partial="$tmp/partial"
git -c protocol.file.allow=always clone -q --filter=blob:none --sparse "file://$part" "$partial" 2>/dev/null
missing() { GIT_NO_LAZY_FETCH=1 git -C "$partial" rev-list --objects --all --missing=print | grep -c '^?'; }
absent=$(missing)
[ "$absent" -gt 0 ] || { echo "FAIL setup: no blob is missing"; failed=1; }
lazy=$("$fp" "$partial")
same "a partial clone's missing blobs stay missing" "$absent" "$(missing)"
git -C "$partial" config core.sshCommand "touch $tmp/ran-ssh; false" && git -C "$partial" remote set-url origin ssh://x/y
same "a partial clone with its remote out of reach" "$lazy" "$("$fp" "$partial")"
git -C "$partial" update-index --assume-unchanged app.py && printf 'print(27)\n' >"$partial/app.py"
differs "its marked file, edited" "$lazy" "$("$fp" "$partial")"
for ran in filter ssh; do
  if [ -e "$tmp/ran-$ran" ]; then echo "FAIL the repository's $ran program ran"; failed=1; else echo "ok   no $ran program ran"; fi
done

mkdir "$tmp/plain"
if "$fp" "$tmp/plain" >/dev/null; then echo "FAIL outside git: printed"; failed=1; else echo "ok   outside git"; fi
git init -q "$tmp/empty"
if "$fp" "$tmp/empty" >/dev/null; then echo "FAIL no commit: printed"; failed=1; else echo "ok   no commit"; fi

# --empty: exit 0 only when the checkout has nothing to check (no diff from the base, no untracked
# file git does not ignore), 1 otherwise, outside git and before the first commit included.
# empty|changed <name> <folder>
empty() { if "$fp" --empty "$2"; then echo "ok   $1"; else echo "FAIL $1: changed"; failed=1; fi; }
changed() { if "$fp" --empty "$2"; then echo "FAIL $1: empty"; failed=1; else echo "ok   $1"; fi; }
git -C "$clone" reset -q --hard origin/HEAD
empty "--empty: at the base" "$clone"
mkdir -p "$clone/build" && printf 'x' >"$clone/build/out.bin"
empty "--empty: an ignored file" "$clone"
printf 'print(5)\n' >"$clone/app.py"
changed "--empty: edited" "$clone"
git -C "$clone" commit -qam five
changed "--empty: committed on the branch" "$clone"
git -C "$clone" reset -q --hard origin/HEAD
printf 'x\n' >"$clone/notes.md"
mkdir -p "$clone/sub"
changed "--empty: untracked, from a subfolder" "$clone/sub"
rm "$clone/notes.md"
changed "--empty: outside git" "$tmp/plain"
changed "--empty: no commit" "$tmp/empty"
# Without a real merge base with origin/HEAD, --empty cannot tell committed work from none: a change
# (review R1, R2). The fingerprint itself keeps its HEAD fallback. From 0.21.8 a clean checkout hashes "-"
# for a real merge base but HEAD's sha on the fallback, where a commit shows only as HEAD that moved: losing
# origin/HEAD mid-session changes the fingerprint, one refusal, never committed work let through.
changed "--empty: no remote, clean" "$repo"
nohead="$tmp/nohead"
git clone -q "$repo" "$nohead"
withhead=$("$fp" "$nohead")
git -C "$nohead" remote set-head origin -d
if git -C "$nohead" rev-parse -q --verify refs/remotes/origin/HEAD >/dev/null; then
  echo "FAIL setup: origin/HEAD still there"; failed=1
fi
differs "no origin/HEAD: the base falls back on HEAD" "$withhead" "$("$fp" "$nohead")"
changed "--empty: no origin/HEAD, clean at origin's commit" "$nohead"
git -C "$nohead" switch -q -c feature
printf 'print(6)\n' >"$nohead/app.py" && git -C "$nohead" commit -qam six
changed "--empty: no origin/HEAD, committed on a branch" "$nohead"
related=$("$fp" "$clone")
unrelated=$(git -C "$clone" commit-tree "$(git -C "$clone" mktree </dev/null)" -m unrelated)
git -C "$clone" update-ref refs/remotes/origin/HEAD "$unrelated"
differs "no merge base: the base falls back on HEAD" "$related" "$("$fp" "$clone")"
changed "--empty: no merge base with origin/HEAD" "$clone"

# Another session pulls into a shared checkout (0.21.8): the base moves, nothing of this session's
# changed, and an untracked folder that was there from the start keeps --empty from passing. With no
# diff from the merge base, the fingerprint is the start's; with a diff, a moved base still counts.
origin="$tmp/origin"
git clone -q --bare "$repo" "$origin"
shared="$tmp/shared"
git clone -q "$origin" "$shared"
mkdir -p "$shared/web/screenshots" && printf 'png' >"$shared/web/screenshots/a.png"
begin=$("$fp" "$shared")
other="$tmp/other"
git clone -q "$origin" "$other"
printf 'print(9)\n' >"$other/app.py" && git -C "$other" commit -qam nine && git -C "$other" push -q origin HEAD
git -C "$shared" pull -q --ff-only
same "a pull with no diff and the same untracked files" "$begin" "$("$fp" "$shared")"
changed "--empty: the untracked folder still counts" "$shared"
printf 'x' >"$shared/web/screenshots/b.png"
differs "a new untracked file after the pull" "$begin" "$("$fp" "$shared")"
rm "$shared/web/screenshots/b.png"
printf 'print(10)\n' >"$shared/app.py"
was=$(git -C "$shared" rev-parse HEAD)
edited=$("$fp" "$shared")
differs "an edit after the pull" "$begin" "$edited"
printf 'print(11)\n' >"$other/README" && git -C "$other" add README && git -C "$other" commit -qm eleven &&
  git -C "$other" push -q origin HEAD
git -C "$shared" stash -q && git -C "$shared" pull -q --ff-only && git -C "$shared" stash pop -q
differs "the same edit on a moved base" "$edited" "$("$fp" "$shared")"
# --from <the earlier base>: the earlier fingerprint for the same edit only, and nothing changes with no diff
same "--from: the same edit on a moved base" "$edited" "$("$fp" --from "$was" "$shared")"
printf 'print(12)\n' >"$shared/app.py"
differs "--from: another edit on a moved base" "$edited" "$("$fp" --from "$was" "$shared")"
git -C "$shared" checkout -q app.py
same "--from: no diff" "$("$fp" "$shared")" "$("$fp" --from "$was" "$shared")"
exit $failed
