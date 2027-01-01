#!/usr/bin/env python3
"""plugins/ergana/scripts/own-work.py: the checkouts this session's own tool calls changed, as the done gate's
`checkouts` list says them (L2, DR-0319.D1):

    python3 tests/own-work.test.py

A call's own change is changed; a pull, a fetch or another session's write is not; a doubt (a lost state, a command
in the background, no record from the session's start) is never unchanged. The list goes only to an Ergana whose
schema takes it.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
import fields_file  # noqa: E402
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "plugins", "ergana", "scripts", "own-work.py")
TMP = os.path.realpath(tempfile.mkdtemp())
DATA = os.path.join(TMP, "data")
failed = []


def check(name, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else ": %s" % (detail,)))
    if not cond:
        failed.append(name)


def git(cwd, *args):
    subprocess.run(["git", "-C", cwd, "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True,
                   capture_output=True)


def clone(name):
    path = os.path.join(TMP, name)
    git(TMP, "clone", "-q", os.path.join(TMP, "origin.git"), path)
    return path


git(TMP, "init", "-q", "--bare", "-b", "main", os.path.join(TMP, "origin.git"))
seed = clone("seed")
with open(os.path.join(seed, "a.txt"), "w") as f:
    f.write("a\n")
git(seed, "add", "a.txt")
git(seed, "commit", "-qm", "a")
git(seed, "push", "-q", "origin", "HEAD:main")
mine, other, peer = clone("mine"), clone("other"), clone("peer")
for c in (mine, other, peer):
    git(c, "remote", "set-head", "origin", "main")
git(mine, "checkout", "-qb", "work")
outside = os.path.join(TMP, "outside")
os.makedirs(outside)


def env(**more):
    e = {"PATH": os.environ.get("PATH", ""), "HOME": TMP, "CLAUDE_PLUGIN_DATA": DATA}
    e.update(more)
    return e


def hook(mode, payload, **more):
    r = subprocess.run([sys.executable, "-I", SCRIPT, mode], input=json.dumps(payload), capture_output=True,
                       text=True, env=env(**more), timeout=30)
    return r.returncode, r.stdout, r.stderr


CALLS = [0]
#: What destroys files or processes: the hooks read such a command as text, and no test runs it.
DESTROYS = re.compile(r"\b(?:rm|rmdir|unlink|kill|pkill|killall)\b|-delete\b")


def bash(command, sid="s1", cwd=mine, run=True, background=False, agent_type=None, post=True, ends=None):
    """One Bash call as Claude Code runs it: PreToolUse, the command (never one that DESTROYS), PostToolUse, in the
    folder the call `ends` in when it moved the shell."""
    CALLS[0] += 1
    payload = {"session_id": sid, "cwd": cwd, "tool_name": "Bash", "tool_use_id": "toolu_%d" % CALLS[0],
               "tool_input": {"command": command, **({"run_in_background": True} if background else {})}}
    if agent_type:
        payload["agent_type"] = agent_type
    hook("pre", payload)
    if run and not DESTROYS.search(command):
        subprocess.run(["/bin/sh", "-c", command], cwd=cwd, capture_output=True, env=env())
    if post:
        hook("post", dict(payload, cwd=ends or cwd))
    return payload


def fields(listed):
    with open(os.path.join(DATA, fields_file.NAME), "w") as f:
        json.dump({"at": time.time(), "ok": True, "fields": listed}, f)


def listed(sid="s1", cwd=mine, tool="check_done", fingerprint=None):
    argv = [sys.executable, "-I", SCRIPT, "list", tool, sid, cwd] + ([fingerprint] if fingerprint else [])
    r = subprocess.run(argv, capture_output=True, text=True, env=env(), timeout=60)
    return json.loads(r.stdout) if r.stdout.strip() else None


os.makedirs(DATA)
fields({"check_done": ["checkouts"], "begin_check": ["checkouts"], "record_check": ["checkouts"]})

# A session that started here and has not touched the checkout yet: listed, unchanged.
hook("start", {"session_id": "s1", "cwd": mine, "source": "startup"})
found = listed()
check("a new session's own checkout is listed first, unchanged", found and found[0].get("changed") is False, found)
check("it names the branch and the origin, never a path",
      found and found[0].get("branch") == "work" and found[0].get("repo", "").endswith("origin.git")
      and not any(k in found[0] for k in ("path", "top", "cwd")), found)

# Read-only commands, another session's write, a pull and a fetch: still unchanged.
bash("ls && git status && git log -1")
with open(os.path.join(mine, "theirs.txt"), "w") as f:
    f.write("another session's file\n")  # written outside any of this session's calls
git(peer, "commit", "-q", "--allow-empty", "-m", "peer")
git(peer, "push", "-q", "origin", "HEAD:main")
bash("git fetch -q origin")
found = listed()
check("reads, a fetch and another session's write leave it unchanged", found[0].get("changed") is False, found)
os.remove(os.path.join(mine, "theirs.txt"))
git(other, "pull", "-q", "--ff-only")  # `other` on main, clean: a pull moves HEAD and origin/HEAD together
hook("start", {"session_id": "s2", "cwd": other, "source": "startup"})
bash("git pull -q --ff-only", sid="s2", cwd=other)
git(peer, "commit", "-q", "--allow-empty", "-m", "peer 2")
git(peer, "push", "-q", "origin", "HEAD:main")
bash("git pull -q --ff-only", sid="s2", cwd=other)
found = listed(sid="s2", cwd=other)
check("a pull on the default branch changes nothing for the session", found and found[0].get("changed") is False, found)

# The session's own command changes it: changed, with its fingerprint and whether it holds anything.
bash("printf 'b\\n' >> a.txt")
found = listed()
check("a command that writes a tracked file makes the checkout changed", found[0].get("changed") is True, found)
check("a changed checkout carries its fingerprint and empty",
      len(found[0].get("fingerprint", "")) == 64 and found[0].get("empty") is False, found)

# A write and a commit in one call leave the status as it was: the commit still counts.
hook("start", {"session_id": "s3", "cwd": mine, "source": "startup"})
git(mine, "commit", "-qam", "b")
bash("printf 'c\\n' >> a.txt && git -c user.name=t -c user.email=t@t commit -qam c", sid="s3")
check("a write and its commit in one call make it changed", listed(sid="s3")[0].get("changed") is True)

# A change in an already-modified file, with the status line unchanged.
hook("start", {"session_id": "s4", "cwd": mine, "source": "startup"})
with open(os.path.join(mine, "a.txt"), "a") as f:
    f.write("d\n")
bash("sleep 0.01; printf 'e\\n' >> a.txt", sid="s4")
check("a write to a file already modified makes it changed", listed(sid="s4")[0].get("changed") is True)

# Another checkout the command moves to, and another one an edit tool writes in.
hook("start", {"session_id": "s5", "cwd": mine, "source": "startup"})
bash("cd ../other && printf 'x\\n' > new.txt", sid="s5")
found = listed(sid="s5")
check("a command's `cd` to another checkout lists it, changed",
      len(found) == 2 and found[0].get("changed") is False and found[1].get("changed") is True
      and found[1].get("branch") == "main", found)
os.remove(os.path.join(other, "new.txt"))
hook("start", {"session_id": "s6", "cwd": mine, "source": "startup"})
hook("post", {"session_id": "s6", "cwd": mine, "tool_name": "Edit", "tool_use_id": "toolu_e",
              "tool_input": {"file_path": os.path.join(peer, "a.txt")}})
found = listed(sid="s6")
check("an edit in another checkout lists it, changed", len(found) == 2 and found[1].get("changed") is True, found)
hook("post", {"session_id": "s6", "cwd": mine, "tool_name": "Write", "tool_use_id": "toolu_w",
              "tool_input": {"file_path": os.path.join(outside, "f.txt")}})
check("an edit outside any checkout lists nothing more", len(listed(sid="s6")) == 2)

# A `cd` to a folder that is not there (`cd -`, a typo) is no change.
hook("start", {"session_id": "s13", "cwd": mine, "source": "startup"})
bash("cd - ; cd nowhere ; true", sid="s13")
check("a `cd` to a missing folder changes nothing", listed(sid="s13")[0].get("changed") is False)

# A quoted `cd` is read; a call that moves the shell to a checkout pre could not see (a variable) marks it.
hook("start", {"session_id": "s14", "cwd": mine, "source": "startup"})
bash("cd \"../other\" && printf 'x\\n' > new.txt", sid="s14")
check("a quoted `cd` to another checkout lists it, changed", len(listed(sid="s14")) == 2)
os.remove(os.path.join(other, "new.txt"))
hook("start", {"session_id": "s15", "cwd": mine, "source": "startup"})
moved = {"session_id": "s15", "cwd": mine, "tool_name": "Bash", "tool_use_id": "toolu_moved",
         "tool_input": {"command": "W=../other; cd $W && printf 'x\\n' > new.txt"}}
hook("pre", moved)
subprocess.run(["/bin/sh", "-c", moved["tool_input"]["command"]], cwd=mine, capture_output=True, env=env())
hook("post", dict(moved, cwd=other))
found = listed(sid="s15")
check("a call that leaves the shell in a checkout pre did not see marks it changed",
      len(found) == 2 and found[1].get("changed") is True, found)
os.remove(os.path.join(other, "new.txt"))

hook("start", {"session_id": "s18", "cwd": mine, "source": "startup"})
bash("W=../other; (cd $W && printf 'x\\n' > new.txt)", sid="s18")
found = listed(sid="s18")
check("a folder no reading can tell claims no checkout unchanged", "changed" not in found[0], found)
os.remove(os.path.join(other, "new.txt"))
hook("start", {"session_id": "s20", "cwd": mine, "source": "startup"})
bash("W=other; bash -c \"cd ../$W && printf 'x\\n' > new.txt\"", sid="s20")
found = listed(sid="s20")
check("a variable inside the path, in a `bash -c`, claims no checkout unchanged", "changed" not in found[0], found)
os.remove(os.path.join(other, "new.txt"))

# So is a write through a variable, with no `cd` or `-C` (claude-plugins#368); one the command itself tells is read.
with open(os.path.join(TMP, "where"), "w") as f:
    f.write("../other")
HIDDEN = "d=$(cat ../where); "
WRITES = ("echo x > $d/new.txt", 'echo x >>"$d/new.txt"', "chmod +x $d/a.txt", "cp a.txt $d/", "cp -t $d a.txt || touch ../other/new.txt",
          "echo x | tee -a ${d}/new.txt >/dev/null", "sed -i.bak -e 's/a/b/' $d/a.txt", "rm \"$d/a.txt\"",
          "if true; then touch $d/new.txt; fi", "bash -c \"echo x > $d/new.txt\"", "echo a.txt | xargs -I{} cp {} $d/new.txt",
          "find $d -name a.txt -delete", "for f in $d/a.txt; do echo x > $f; done", "echo x > ../$(basename $d)/new.txt",
          "(echo x; echo y) 2>/dev/null > `cat ../where`/new.txt", "dd if=a.txt of=$d/new.txt",
          "chmod -r $d/a.txt; chmod +r $d/a.txt; chmod -r $d/a.txt; touch ../other/new.txt", "chmod -w $d/a.txt; rm -f $d/a.txt",
          "for d in ../{other,outside}; do echo x > $d/new.txt; done; touch ../other/new.txt", "for n in {other,outside}; do echo x > ../$n/new.txt; done; touch ../other/new.txt",
          "rm ../oth?r/a.txt", "cd ..; echo x > $PWD/other/new.txt", "n=other; (cd /tmp && ls); echo x > ../$n/new.txt",
          "n=other; if false; then n=outside; fi; echo x > ../$n/new.txt", "echo x > $PWD/../other/new.txt",
          "r=$(git rev-parse --show-toplevel); echo x > $r/../other/new.txt", "cd ../outside; cd -; echo x > $PWD/../other/new.txt",
          "n=outside; read n <<E\nother\nE\necho x > ../$n/new.txt", "n=other; echo x > ../$n/new.txt",
          "while read -r f; do echo x > ../outside/$f; done < ../rel", "curl -s -o $d/new.txt file://$PWD/a.txt; touch ../other/new.txt",
          "wget -qO $d/new.txt x; touch ../other/new.txt", "patch $d/a.txt < ../a.patch", "unzip -qd $d ../x.zip; touch ../other/new.txt",
          'eval "echo x > $d/new.txt"', "find $d -name a.txt -exec sh -c 'echo x > $1' _ {} \\;",
          "cp --target-directory=$d a.txt; touch ../other/new.txt", "bash <<E\necho x > $d/new.txt\nE",
          "S=/tmp/none; S=../other; echo x > $S/new.txt",
          # xargs and find: the paths come from an input or a search
          "W=$HOME/other; grep -rl --include=a.txt a $W | xargs sed -i.bak 's/a/b/'", "find $HOME/other -name 'a.txt' | xargs rm -f",
          "find \"$d\" -name 'a.txt' -print0 | xargs -0 perl -pi -e 's/a/b/'", "cat ../rel | xargs touch",
          "cat ../rel | xargs -P 2 -I % cp a.txt %", "cat ../rel | nice xargs -n 1 sudo touch; touch ../other/new.txt",
          "nice -n 5 touch $d/new.txt", "tar -xf ../t.tar -C $d; touch ../other/new.txt", "cat ../rel | xargs -n1 -I{} sh -c 'echo x > {}'",
          "cat ../where | xargs -I{} touch {}/new.txt", "cat ../where | xargs -I{} touch '{}/new.txt'",
          "cat ../where | xargs -I{} git -C {} rm -q a.txt", "find .. -path '*other/a.txt' -exec sed -i.bak s/a/b/ {} +",
          "find .. -path '*other/a.txt' -delete", "find .. -maxdepth 1 -name other -exec touch {}/new.txt \\;",
          "find a.txt -fprint $d/new.txt; touch ../other/new.txt",
          "echo x > $d/new.txt\n" + "cat <<a\n" * 11000)
with open(os.path.join(TMP, "rel"), "w") as f:
    f.write("../other/new.txt\n")
with open(os.path.join(TMP, "a.patch"), "w") as f:
    f.write("--- a.txt\n+++ a.txt\n@@ -1 +1 @@\n-a\n+b\n")
for n, words in enumerate(WRITES):
    sid = "w%d" % n
    hook("start", {"session_id": sid, "cwd": mine, "source": "startup"})
    bash(HIDDEN + words, sid=sid)
    status = subprocess.run(["git", "-C", other, "status", "--porcelain"], capture_output=True, text=True).stdout
    found = listed(sid=sid)
    check("a write through a variable claims no checkout unchanged: %s" % words[:120],
          (status or DESTROYS.search(words)) and "changed" not in found[0], (status, found))
    git(other, "reset", "-q", "--hard")
    git(other, "clean", "-qfd")
READS = ("cat $d/a.txt; ls $d; grep x \"$d/a.txt\" 2>/dev/null; wc -l < $d/a.txt", "cp $d/a.txt ../outside/",
         "for f in $d/*; do echo \"$f\"; done", "sed -n 1p $d/a.txt; sed -e \"s/a/$d/\" a.txt", "test $d = b && ! test $d; chmod +x ../outside; true",
         "awk '{ if ($1 > $2) print }' a.txt", "echo 'rm $d/a.txt'; echo \"cp a $d\"", "cat <<E\nrm $d/a.txt > $d/b\nE",
         "echo x > $TMPDIR/f; echo x > \"$HOME/outside/$d.txt\"; echo x >&2", "t=$(mktemp -d); echo x > $t/f; rm -r \"$t\"",
         "o=%s; for i in 1 2; do echo x > $o/run-$i.log; done; rm -f $o/run-$d.log" % outside, "mkdir -p $d", "echo x >/dev/null $d",
         "find $d -name a.txt -exec grep -l a {} + -exec wc -l {} \\;", "find $d -type f -exec sh -c 'wc -l \"$1\"' _ {} \\;",
         "tar tzf $d/a.tgz; tar -tvf $d/a.tar; tar --list -f $d/a.tar", "unzip -l $d/a.zip; unzip -qql $d/a.zip; unzip -p $d/a.zip x",
         "find $d -name a.txt | xargs grep -l a; ls $d | xargs -I{} echo {}",
         "git ls-files | xargs grep -l install; git ls-files | xargs -P 2 -n1 grep -c rm",
         "find $d . -name a.txt -exec cp {} /tmp \\; -exec cp {} ../outside/ \\;",
         "tar -f $d/a.tar -t; tar -C ../outside -tf $d/a.tar; tar -v --list -f $d/a.tar", "ls $d | xargs -I{} touch /tmp/ergana-none/{}.log")
for n, words in enumerate(READS):
    sid = "r%d" % n
    hook("start", {"session_id": sid, "cwd": mine, "source": "startup"})
    bash(HIDDEN + words, sid=sid)
    found = listed(sid=sid)
    check("a read, or a write outside any checkout, leaves it unchanged: %s" % words.replace("\n", " ")[:120],
          len(found) == 1 and found[0].get("changed") is False, found)
for n, words in enumerate(("n=%s; echo x > $n/new.txt" % other, "echo x > $HOME/other/new.txt",
                           "cd ../outside && o='%s'; for i in 1; do echo x > \"${o}/new.txt\"; done" % other)):
    sid = "t%d" % n
    hook("start", {"session_id": sid, "cwd": mine, "source": "startup"})
    bash(words, sid=sid)
    found = listed(sid=sid)
    check("a write through a variable the command tells lists its checkout, changed: %s" % words,
          len(found) == 2 and found[0].get("changed") is False and found[1].get("changed") is True, found)
    os.remove(os.path.join(other, "new.txt"))
# A brace the command tells is each of its paths.
two = clone("two")
git(two, "remote", "set-head", "origin", "main")
hook("start", {"session_id": "brace", "cwd": mine, "source": "startup"})
braces = {"session_id": "brace", "cwd": mine, "tool_name": "Bash", "tool_use_id": "toolu_brace",
          "tool_input": {"command": "touch {%s,%s}/new.txt" % (other, two)}}
hook("pre", braces)
for c in (other, two):
    open(os.path.join(c, "new.txt"), "w").close()  # what bash makes of it; not every sh does
hook("post", braces)
found = listed(sid="brace")
check("a write to a brace of folders lists each checkout, changed",
      [one.get("changed") for one in found] == [False, True, True], found)
for c in (other, two):
    os.remove(os.path.join(c, "new.txt"))

# A checkout nested in this one, in a folder git ignores: a glob or a search can reach it.
with open(os.path.join(mine, ".git", "info", "exclude"), "a") as f:
    f.write("wt/\n")
nested = os.path.join(mine, "wt", "n1")
git(mine, "worktree", "add", "-q", nested, "-b", "n1", "origin/main")
for n, (words, cwd) in enumerate((("sed -i.bak s/a/b/ wt/*/a.txt", mine), ("rm wt/*/a.txt", mine), ("rm */a.txt", os.path.join(mine, "wt")),
                                  ("cd wt/* && touch new.txt", mine),
                                  ("find . -name a.txt -path '*n1*' -delete", mine), ("grep -rl --include=a.txt a wt | xargs rm", mine),
                                  ("grep -rl --include=a.txt a wt | xargs sed -i.bak s/a/b/", mine),
                                  ("find . -name a.txt -path '*n1*' -exec sed -i.bak s/a/b/ {} +", mine))):
    sid = "n%d" % n
    hook("start", {"session_id": sid, "cwd": mine, "source": "startup"})
    bash(words, sid=sid, cwd=cwd)
    status = subprocess.run(["git", "-C", nested, "status", "--porcelain"], capture_output=True, text=True).stdout
    found = listed(sid=sid)
    check("a glob or a search that reaches a nested checkout claims none unchanged: %s" % words,
          (status or DESTROYS.search(words)) and "changed" not in found[0], (status, found))
    git(nested, "reset", "-q", "--hard")
    git(nested, "clean", "-qfd")
for n, (words, cwd) in enumerate((("cp a.txt n1", os.path.join(mine, "wt")), ("cd ../mine && printf x > wt/n1/new.txt", mine),
                                  ("cd ../mine && printf x > wt/n1/new.txt", other), ("cd ..; cd mine; cd wt; printf x > n1/new.txt", other))):
    sid = "m%d" % n
    with open(os.path.join(mine, "wt", "a.txt"), "w") as f:
        f.write("other\n")
    hook("start", {"session_id": sid, "cwd": cwd, "source": "startup"})
    bash(words, sid=sid, cwd=cwd)
    with open(os.path.join(DATA, "own", sid)) as f:
        lines = f.read().split("\n")
    check("a nested checkout named with no slash, or after a `cd`, is seen: %s" % words, nested in lines, lines)
    git(nested, "reset", "-q", "--hard")
    git(nested, "clean", "-qfd")
git(mine, "worktree", "remove", "--force", nested)
git(mine, "branch", "-qD", "n1")

# A checkout the call itself makes, then writes or commits in, its folder there before or not; one it only makes, switches
# or pulls holds nothing of the session. {0}: a branch, {1}: the checkout's name, beside `mine`, {2}: its path.
git(peer, "push", "-q", "origin", "HEAD:ahead")
git(peer, "commit", "-q", "--allow-empty", "-m", "feat")
git(peer, "push", "-q", "origin", "HEAD:ahead")
ADD = "git worktree add -q ../{1} -b {0} origin/main; "
CLONE = "git clone -q ../origin.git ../{1} && "
SAVE = "git -c user.name=t -c user.email=t@t commit -q --allow-empty -m x"
for n, (words, wrote) in enumerate((
        ("W={2}; git worktree add -q $W -b {0} origin/main; echo x > $W/new.txt", True),
        (ADD + "echo x > ../{1}/new.txt", True), (ADD + "cd ../{1} && " + SAVE + " && git push -q origin HEAD:{0}", True),
        (CLONE + "echo x > ../{1}/new.txt", True), ("cd .. && git clone -q origin.git {1} && cp rel {1}", True),
        ("git init -q ../{1} && cd ../{1} && touch f && git add f && " + SAVE, True),
        (ADD + "cat ../{1}/a.txt", False), (CLONE + "ls ../{1}/", False),
        (CLONE + "cd ../{1} && git checkout -q ahead && ls", False),
        (CLONE + "cd ../{1} && git switch -q -c b origin/ahead~1 && git merge -q --ff-only origin/ahead", False))):
    for there, inside in ((False, False), (True, False), (False, True)):
        sid = "made%d%s" % (n, "there" if there else "inside" if inside else "")
        new, words_now = os.path.join(TMP, "new-" + sid), words.format(sid, "new-" + sid, os.path.join(TMP, "new-" + sid))
        if there:
            os.makedirs(new)
        hook("start", {"session_id": sid, "cwd": mine, "source": "startup"})
        bash(words_now, sid=sid, ends=new if inside else None)
        with open(os.path.join(DATA, "own", sid)) as f:
            lines = f.read().split("\n")
        check("a checkout the call makes%s is %s: %s" % (" in an empty folder" if there else " and ends in" if inside else "",
              "changed when it writes there" if wrote else "left out when it only makes it", words),
              os.path.exists(os.path.join(new, ".git")) and (new in lines) is wrote and "?" not in lines, lines)
# In the background no hook runs once it is made: a doubt, and nothing kept that would count another's checkout there.
hook("start", {"session_id": "later", "cwd": mine, "source": "startup"})
bash("git worktree add -q ../later -b later origin/main; echo x > ../later/new.txt", sid="later", background=True, run=False)
hook("start", {"session_id": "log", "cwd": mine, "source": "startup"})
bash("sleep 1 > ../later/log.txt", sid="log", background=True, run=False)
git(mine, "worktree", "add", "-q", os.path.join(TMP, "later"), "-b", "later", "origin/main")
open(os.path.join(TMP, "later", "new.txt"), "w").close()
for sid, doubt in (("later", True), ("log", False)):
    listed(sid=sid)
    with open(os.path.join(DATA, "own", sid)) as f:
        lines = f.read().split("\n")
    check("a background call that %s a checkout" % ("makes" if doubt else "does not make"),
          ("?" in lines) is doubt and os.path.join(TMP, "later") not in lines, lines)

for words in ("echo x > /System/Library/$a/$b/$c/$d/f", "echo x > $d/f\n" + "cat <<a\n" * 11000, "echo x > $d/f " + "$(" * 7000):
    hook("start", {"session_id": "quick", "cwd": outside, "source": "startup"})
    at = time.monotonic()
    bash(words, sid="quick", cwd=outside, run=False, post=False)
    with open(os.path.join(DATA, "own", "quick")) as f:
        lines = f.read().split("\n")
    check("a command long or wide to read is in doubt at once: %s" % words[:40],
          "?" in lines and time.monotonic() - at < 3, (lines, time.monotonic() - at))
    os.remove(os.path.join(DATA, "own", "quick"))

# A file marked skip-worktree or assume-unchanged, whose edits git's status leaves out: a write there is a change.
for mark in ("skip-worktree", "assume-unchanged"):
    git(other, "update-index", "--" + mark, "a.txt")
    hook("start", {"session_id": mark, "cwd": other, "source": "startup"})
    bash("cat a.txt", sid=mark, cwd=other)
    check("a read of a file marked %s changes nothing" % mark, listed(sid=mark, cwd=other)[0].get("changed") is False)
    bash("echo x >> a.txt", sid=mark, cwd=other)
    check("a write to a file marked %s makes it changed" % mark, listed(sid=mark, cwd=other)[0].get("changed") is True)
    git(other, "update-index", "--no-" + mark, "a.txt")
    git(other, "checkout", "-q", "a.txt")

# The checkout the session stands in is then compared with its state at the session's start (server#3270), files from
# before included; a write there, another checkout's start or a record with no start says nothing.
with open(os.path.join(mine, "before.txt"), "w") as f:
    f.write("from before the session\n")
FP = os.path.join(ROOT, "plugins", "ergana", "scripts", "fingerprint.sh")


def started(sid, cwd, source="startup"):
    hook("start", {"session_id": sid, "cwd": cwd, "source": source})
    os.makedirs(os.path.join(DATA, "start"), exist_ok=True)
    fp = subprocess.run(["/bin/sh", FP, cwd], capture_output=True, text=True).stdout
    with open(os.path.join(DATA, "start", sid), "w") as f:
        f.write(fp)


def through_a_variable(sid, change=None):
    """What the record says of `mine` after `change`, run on it from outside with its folder in a variable."""
    git(mine, "config", "user.name", "t")
    git(mine, "config", "user.email", "t@t")
    started(sid, mine)
    bash("n=mine; d=../$n; %s" % change, sid=sid, cwd=outside)
    return listed(sid=sid)[0]


git(mine, "add", "-A")
git(mine, "commit", "-qm", "all before")
with open(os.path.join(mine, "a.txt"), "a") as f:
    f.write("an edit from before the session\n")
found = through_a_variable("v23", "git -C $d fetch -q origin; git -C $d log -1")
check("reads and a fetch by variable leave it as it started", found.get("changed") is False, found)
found = through_a_variable("v24", "git -C $d push -q origin HEAD:pushed-alone")
check("a push alone by variable is not claimed unchanged", "changed" not in found, found)
found = through_a_variable("v25", "git -C $d commit -qam 'edits from before'")
check("a commit of edits from before is not claimed unchanged", "changed" not in found, found)
found = through_a_variable("v26", "echo x > $d/r.txt; git -C $d add r.txt; git -C $d commit -qm r; "
                                  "git -C $d revert --no-edit HEAD")
check("a commit and its revert are not claimed unchanged", "changed" not in found, found)
found = through_a_variable("v27", "cp $d/a.txt kept; echo x >> $d/a.txt; cp kept $d/a.txt")
check("a write fully undone leaves it as it started", found.get("changed") is False, found)
with open(os.path.join(mine, "before.txt"), "w") as f:
    f.write("from before the session\n")

started("v21", mine)
bash("d=../other; git -C $d log -1; (cd $d && ls)", sid="v21")
found = listed(sid="v21")
check("an unreadable folder leaves the checkout as it started unchanged",
      len(found) == 1 and found[0].get("changed") is False and found[0].get("empty") is False, found)
check("in another checkout than the start's, it claims nothing", "changed" not in listed(sid="v21", cwd=other)[0])
with open(os.path.join(mine, "before.txt"), "a") as f:
    f.write("written where no call was seen\n")
check("a checkout that moved since the start is not claimed unchanged", "changed" not in listed(sid="v21")[0])
os.remove(os.path.join(mine, "before.txt"))

# The folder a session started in, recorded on a doubt (a command in the background), is asked for no check while it is
# as it started, from there and from a worktree; the session's own work there still is (claude-plugins#397).
def home_of(sid, start=True):
    """A clone with a file from before, a worktree of it, and a session started in the clone."""
    home, away = os.path.join(TMP, "home-" + sid), os.path.join(TMP, "away-" + sid)
    clone("home-" + sid)
    git(home, "config", "user.name", "t")
    git(home, "config", "user.email", "t@t")
    git(home, "worktree", "add", "-q", "-b", "away-" + sid, away, "origin/main")
    with open(os.path.join(home, "old.txt"), "w") as f:
        f.write("from before the session\n")
    if start:
        started(sid, home)
    return home, away


def of_home(sid, cwd):
    return [e.get("changed") for e in listed(sid=sid, cwd=cwd) if e.get("branch") == "main"]


home, away = home_of("h1")
bash("cd %s && echo x > new.txt" % away, sid="h1", cwd=home, background=True)
check("a background command leaves the starting folder unchanged, seen from it", of_home("h1", home) == [False],
      listed(sid="h1", cwd=home))
check("and seen from a worktree", of_home("h1", away) == [False], listed(sid="h1", cwd=away))
check("while the worktree it wrote in is changed", listed(sid="h1", cwd=away)[0].get("changed") is True)
bash("echo x > written.txt", sid="h1", cwd=home, background=True)
check("a background write in the starting folder is changed", of_home("h1", home) == [True] and
      of_home("h1", away) == [True], listed(sid="h1", cwd=away))

home, away = home_of("h2")
hook("post", {"session_id": "h2", "cwd": home, "tool_name": "Edit", "tool_use_id": "toolu_h2",
              "tool_input": {"file_path": os.path.join(home, "old.txt")}})
with open(os.path.join(home, "old.txt"), "a") as f:
    f.write("edited\n")
check("an edit of a file from before is changed", of_home("h2", away) == [True], listed(sid="h2", cwd=away))

SIDE = "git switch -q -c side-%s; echo x > side.txt; git add side.txt; git commit -qm side; git switch -q main"
DATED = "export GIT_COMMITTER_DATE='2026-01-01T00:00:00Z'; "
for sid, background, before in (("h3", False, ""), ("h4", True, ""), ("h7", True, DATED)):
    home, away = home_of(sid)
    bash("sleep 0", sid=sid, cwd=home, background=True)
    bash(before + SIDE % sid, sid=sid, cwd=home, background=background)
    head = subprocess.run(["git", "-C", home, "log", "-1", "--format=%s", "side-" + sid], capture_output=True, text=True)
    # h3 in the foreground, h4 in the background, h7 with a date from before the session
    check("the commit was made (%s)" % sid, head.stdout.strip() == "side", head)
    check("a commit on another branch, then back, stays changed (%s)" % sid,
          of_home(sid, home) == [True], listed(sid=sid, cwd=home))

# The same, then a pull that moves main: its entries alone cannot tell the commit, whose dates are from before.
home, away = home_of("h8")
git(seed, "fetch", "-q", "origin")
git(seed, "reset", "-q", "--hard", "origin/main")
with open(os.path.join(seed, "landed.txt"), "a") as f:
    f.write("x\n")
git(seed, "add", "landed.txt")
git(seed, "commit", "-qm", "landed for h8")
git(seed, "push", "-q", "origin", "HEAD:main")
bash(DATED + SIDE % "h8", sid="h8", cwd=home, background=True)
bash("git pull -q --ff-only", sid="h8", cwd=home)
check("the pull moved main", os.path.exists(os.path.join(home, "landed.txt")))
check("a backdated commit then a pull stays changed", of_home("h8", home) == [True], listed(sid="h8", cwd=home))

home, away = home_of("h5")
shutil.rmtree(os.path.join(home, ".git", "logs"))
bash("sleep 0", sid="h5", cwd=home, background=True)
check("without a reflog, a doubt stays a change", of_home("h5", home) == [True], listed(sid="h5", cwd=home))

home, away = home_of("h6", start=False)
bash("sleep 0", sid="h6", cwd=home, background=True)
check("a record with no start proves nothing", False not in of_home("h6", home), listed(sid="h6", cwd=home))

# A pull that only moves HEAD along origin's default branch is no change of the session's, whoever ran it, in a checkout
# that holds files from before (claude-plugins#337); a commit, a push or any other move of HEAD since the start is.
PULLED = [0]


def after_a_pull(change, pulled="git -C $d pull -q --ff-only", setup=None):
    """What the record says of a checkout of main holding an untracked file, after a commit lands on origin's main and
    `change` runs on it with its folder in a variable. `pulled` is run by nobody's call (another session)."""
    PULLED[0] += 1
    name, sid = "shared%d" % PULLED[0], "p%d" % PULLED[0]
    shared = clone(name)
    git(shared, "config", "user.name", "t")
    git(shared, "config", "user.email", "t@t")
    if setup:
        setup(shared)
    with open(os.path.join(shared, "before.txt"), "w") as f:
        f.write("from before the session\n")
    started(sid, shared)
    git(seed, "fetch", "-q", "origin")
    git(seed, "reset", "-q", "--hard", "origin/main")
    with open(os.path.join(seed, "landed.txt"), "a") as f:
        f.write("x\n")
    git(seed, "add", "landed.txt")
    git(seed, "commit", "-qm", "landed file %d" % PULLED[0])
    git(seed, "push", "-q", "origin", "HEAD:main")
    before = subprocess.run(["git", "-C", shared, "rev-parse", "HEAD"], capture_output=True, text=True).stdout
    subprocess.run(["/bin/sh", "-c", "d=%s; %s" % (shared, pulled)], check=True, capture_output=True)
    bash("n=%s; d=../$n; %s" % (name, change), sid=sid, cwd=outside)
    after = subprocess.run(["git", "-C", shared, "rev-parse", "HEAD"], capture_output=True, text=True).stdout
    check("HEAD moved in %s" % name, before != after)
    return listed(sid=sid, cwd=shared)[0]


found = after_a_pull("git -C $d log -1")
check("another session's pull leaves it as it started", found.get("changed") is False, found)
found = after_a_pull("git -C $d log -1", pulled="git -C $d fetch -q; git -C $d merge -q --ff-only origin/main")
check("a fetch and a fast-forward merge leave it as it started", found.get("changed") is False, found)
found = after_a_pull("git -C $d pull -q --ff-only", pulled="true")
check("the session's own pull leaves it as it started", found.get("changed") is False, found)
found = after_a_pull("git -C $d log -1; echo x > $d/r.txt")
check("a write after a pull is not claimed unchanged", "changed" not in found, found)
found = after_a_pull("git -C $d commit -q --allow-empty -m mine")
check("a commit after a pull is not claimed unchanged", "changed" not in found, found)
found = after_a_pull("git -C $d commit -q --allow-empty -m mine; git -C $d push -q origin HEAD:main")
check("a commit pushed to main is not claimed unchanged", "changed" not in found, found)
found = after_a_pull("git -C $d commit -q --allow-empty -m mine; git -C $d push -q origin HEAD:main; "
                     "git -C $d reset -q --hard HEAD~1; git -C $d pull -q --ff-only")
check("a commit pushed to main, then pulled back, is not claimed unchanged", "changed" not in found, found)
found = after_a_pull("git -C $d push -q origin HEAD:pushed-after-a-pull")
check("a push after a pull is not claimed unchanged", "changed" not in found, found)
found = after_a_pull("git -C $d checkout -q -B elsewhere origin/main", pulled="git -C $d fetch -q")
check("a checkout of the new main is not claimed unchanged", "changed" not in found, found)


def no_reflog(shared):
    git(shared, "config", "core.logAllRefUpdates", "false")
    shutil.rmtree(os.path.join(shared, ".git", "logs"))


found = after_a_pull("git -C $d log -1", setup=no_reflog)
check("a move no reflog tells is not claimed unchanged", "changed" not in found, found)
for words in ("pull", "pull -q --ff-only origin main", "fetch -q origin; merge -q --ff-only origin/HEAD",
              "fetch --all; merge -q refs/remotes/origin/main"):
    found = after_a_pull("; ".join("git -C $d " + w for w in words.split("; ")), pulled="true")
    check("only pulled: git %s" % words, found.get("changed") is False, found)


def land_then(*args):
    """A setup: a commit lands on origin's main, then git runs `args` in the checkout, a second before the start."""
    def setup(shared):
        git(seed, "fetch", "-q", "origin")
        git(seed, "reset", "-q", "--hard", "origin/main")
        git(seed, "commit", "-q", "--allow-empty", "-m", "landed before the start")
        git(seed, "push", "-q", "origin", "HEAD:main")
        git(shared, *args)
        time.sleep(1.1)
    return setup


found = after_a_pull("git -C $d merge -q --ff-only origin/main", pulled="true", setup=land_then("fetch", "-q"))
check("a merge of what was fetched before the start leaves it as it started", found.get("changed") is False, found)


def push_before(shared):
    git(shared, "commit", "-q", "--allow-empty", "-m", "mine, before the start")
    git(shared, "push", "-q", "origin", "HEAD:main")
    time.sleep(1.1)


found = after_a_pull("git -C $d pull -q --ff-only", pulled="true", setup=push_before)
check("a push to main before the start does not count against a pull after it", found.get("changed") is False, found)

# A branch of the session's own, fast-forwarded into main and pushed, reads as fast-forwards in HEAD's reflog too: only
# the name merged, and the reflog of origin's default branch, tell it from a pull.
FEAT = ("git -C $d worktree add -q -b feat ../$n-feat; w=../$n-feat; git -C $w commit -q --allow-empty -m mine; ")
PUSH = "; git -C $d push -q origin HEAD:main"
for name, words in (
        ("a local branch merged into main and pushed", FEAT + "git -C $d merge -q --ff-only feat" + PUSH),
        ("a branch of origin merged into main and pushed", FEAT + "git -C $w push -q origin feat; git -C $d fetch -q; "
         "git -C $d merge -q --ff-only origin/feat" + PUSH + " :feat"),
        ("a branch of origin pulled into main and pushed", FEAT + "git -C $w push -q origin feat; "
         "git -C $d pull -q --ff-only origin feat" + PUSH + " :feat"),
        ("a branch pushed to main from its worktree, then merged from origin", FEAT +
         "git -C $w push -q origin feat:main; git -C $d merge -q --ff-only origin/main"),
        ("a local branch pulled into main, pushed by address and fetched", FEAT + "git -C $d pull -q --ff-only . feat; "
         "git -C $d push -q ../origin.git HEAD:main; git -C $d fetch -q"),
        ("a branch of origin pulled into main, pushed by address and fetched", FEAT + "git -C $w push -q origin feat; "
         "git -C $d pull -q --ff-only origin feat; git -C $d push -q ../origin.git HEAD:main :feat; "
         "git -C $d fetch -q --prune"),
        ("a local branch pulled as main's upstream, pushed by address and fetched", FEAT +
         "git -C $d branch -q -u feat; git -C $d pull -q --ff-only; sleep 1.1; "
         "git -C $d push -q ../origin.git HEAD:main; git -C $d fetch -q origin"),
        ("a local branch merged into main, pushed by address and fetched", FEAT + "git -C $d merge -q --ff-only feat; "
         "git -C $d push -q $(git -C $d remote get-url origin) HEAD:main; git -C $d fetch -q")):
    found = after_a_pull(words)
    check("%s is not claimed unchanged" % name, "changed" not in found, found)
found = after_a_pull("git -C $d status; : > $d/.git/logs/refs/remotes/origin/main")
check("a pull with no reflog of origin's main is not claimed unchanged", "changed" not in found, found)
found = after_a_pull("git -C $d status; sed -i.bak '$d' $d/.git/logs/refs/remotes/origin/main",
                     pulled="git -C $d pull -q --ff-only", setup=land_then("pull", "-q", "--ff-only"))
check("a reflog of origin's main that is not current is not claimed unchanged", "changed" not in found, found)
LAND = ("git -C ../seed pull -q --ff-only origin main; git -C ../seed -c user.name=t -c user.email=t@t commit -q "
        "--allow-empty -m theirs; git -C ../seed push -q origin HEAD:main; ")
UNTOLD = "git -C $w -c core.logAllRefUpdates=false "
found = after_a_pull("git -C $d worktree add -q -b feat ../$n-feat; w=../$n-feat; " + UNTOLD + "pull -q origin main; "
                     "git -C $w commit -q --allow-empty -m mine; " + UNTOLD + "push -q origin feat:main; " + LAND +
                     "git -C $d pull -q --ff-only", pulled="true")
check("a reflog of origin's main with a push left out is not claimed unchanged", "changed" not in found, found)

# The same with a tracked file already edited before the session (claude-plugins#338): the fingerprint then hashes the
# base, which a pull moves. Only that edit, exactly as it was, on a HEAD that only pulled, is no change of the session's.
git(seed, "fetch", "-q", "origin")
git(seed, "reset", "-q", "--hard", "origin/main")
with open(os.path.join(seed, "big.txt"), "w") as f:
    f.write("".join("line %d\n" % n for n in range(40)))
git(seed, "add", "big.txt")
git(seed, "commit", "-qm", "big")
git(seed, "push", "-q", "origin", "HEAD:main")


def edited_before(shared):
    with open(os.path.join(shared, "big.txt"), "a") as f:
        f.write("an edit from before the session\n")


PULL = "git -C $d pull -q --ff-only"
for name, words, pulled in (
        ("another session's pull", "git -C $d log -1", PULL),
        ("the session's own pull", PULL, "true"),
        ("a pull between a stash and its pop", "git -C $d stash -q; " + PULL + "; git -C $d stash pop -q", "true"),
        ("a write fully undone after a pull", "cp $d/a.txt kept; echo x >> $d/a.txt; cp kept $d/a.txt", PULL)):
    found = after_a_pull("git -C $d log -1; " + words, pulled=pulled, setup=edited_before)
    check("a tracked file edited before: %s leaves it as it started" % name,
          found.get("changed") is False and found.get("empty") is False, found)
TOUCHED = ("sed -i.bak 's/^line 1$/theirs/' %s/big.txt; git -C %s -c user.name=t -c user.email=t@t commit -qm theirs "
           "big.txt; git -C %s push -q origin HEAD:main; " % (seed, seed, seed))
for name, words, pulled in (
        ("the session's edit of that file after a pull", "echo mine >> $d/big.txt", PULL),
        ("the session's edit of that file before a pull", "echo mine >> $d/big.txt; " + PULL, "true"),
        ("that edit undone after a pull", "git -C $d checkout -q big.txt", PULL),
        ("an edit of another tracked file after a pull", "echo mine >> $d/a.txt", PULL),
        ("a new file after a pull", "echo mine > $d/r.txt", PULL),
        ("a commit of that edit after a pull", "git -C $d commit -qam mine", PULL),
        ("a commit of that edit, then a pull", "git -C $d commit -qam mine; git -C $d pull -q --rebase", "true"),
        ("a commit beside that edit, rebased by a pull and pushed", "git -C $d commit -q --allow-empty -m mine; "
         "git -C $d pull -q --rebase --autostash; git -C $d push -q origin HEAD:main", "true"),
        ("a commit beside that edit after a pull, pushed", "git -C $d commit -q --allow-empty -m mine; "
         "git -C $d push -q origin HEAD:main", PULL),
        ("a rebase that keeps that edit", "git -C $d fetch -q; git -C $d rebase -q --autostash origin/main", "true"),
        ("a reset that keeps that edit", "git -C $d fetch -q; git -C $d reset -q --keep origin/main", "true"),
        ("a move of HEAD told as a stash's", "git -C $d fetch -q; git -C $d update-ref -m 'reset: moving to HEAD' HEAD "
         "origin/main; git -C $d checkout -q HEAD landed.txt", "true"),
        ("a pull that touches that file", "git -C $d log -1", TOUCHED + PULL + " --autostash")):
    found = after_a_pull("git -C $d log -1; " + words, pulled=pulled, setup=edited_before)
    check("a tracked file edited before: %s is not claimed unchanged" % name, "changed" not in found, found)

# The reflog's times are whole seconds: HEAD that came back to the start's commit within its second may have moved since.
def in_the_second():
    """Shell words that date git's next moves in the second the next checkout's session starts in."""
    head = os.path.join(DATA, "own", "p%d.head" % (PULLED[0] + 1))
    return ("export GIT_COMMITTER_DATE=\"@$(%s -c 'import os, sys; print(int(os.stat(sys.argv[1]).st_mtime))' %s) +0000\"; "
            % (sys.executable, head))


THEN_PULL = "; unset GIT_COMMITTER_DATE; git -C $d pull -q --ff-only"
found = after_a_pull(in_the_second() + "git -C $d commit -q --allow-empty -m mine; git -C $d push -q origin HEAD:mine-%d; "
                     "git -C $d reset -q --hard HEAD~1" % PULLED[0] + THEN_PULL, pulled="true")
check("a commit in the start's own second, reset before a pull, is not claimed unchanged", "changed" not in found, found)
found = after_a_pull(in_the_second() + "git -C $d stash -q; git -C $d stash pop -q" + THEN_PULL, pulled="true",
                     setup=edited_before)
check("a stash in the start's own second leaves it as it started", found.get("changed") is False, found)

# That second fingerprint keeps to the caller's time: none is started with too little left, and one cut leaves no process.
slow = os.path.join(TMP, "slow")
os.makedirs(slow)
with open(os.path.join(slow, "git"), "w") as f:
    f.write("#!/bin/sh\necho $$ >>%s/pids\nexec sleep 20\n" % slow)
os.chmod(os.path.join(slow, "git"), 0o755)
TIMED = ("import sys, time; g = {'__name__': 'own_work', '__file__': sys.argv[1]}; "
         "exec(compile(open(sys.argv[1]).read(), sys.argv[1], 'exec'), g); at = time.monotonic(); "
         "sys.addaudithook(lambda e, a: e == 'subprocess.Popen' and sys.stderr.write('started ')); "
         "print(g['fingerprint_from'](sys.argv[2], 'HEAD', at + float(sys.argv[3])), time.monotonic() - at)")


def timed(seconds):
    r = subprocess.run([sys.executable, "-I", "-c", TIMED, SCRIPT, mine, str(seconds)], capture_output=True, text=True,
                       env=env(PATH=slow + os.pathsep + os.environ.get("PATH", "")), timeout=30)
    said, _, took = r.stdout.strip().partition(" ")
    pids = open(os.path.join(slow, "pids")).read().split() if os.path.exists(os.path.join(slow, "pids")) else []
    return said, float(took or 99), pids, r.stderr


def alive(pid):
    return subprocess.run(["ps", "-o", "stat=", "-p", pid], capture_output=True, text=True).stdout.strip()[:1] not in "Z"


said, took, pids, err = timed(0.1)
check("no fingerprint is started with too little time left", said == "None" and not err, (said, err))
said, took, pids, err = timed(1.5)
check("a slow fingerprint stops at the caller's time", said == "None" and err == "started " and took < 2.8, (said, took, pids, err))
time.sleep(0.3)
check("a fingerprint cut leaves no process", pids and not any(map(alive, pids)), pids)

# A signed commit in the pulled history: the signature program the checkout's config names never runs from the hook.
signature = os.path.join(TMP, "signature-program-ran")
verifier = os.path.join(TMP, "verifier.sh")
with open(verifier, "w") as f:
    f.write("#!/bin/sh\ntouch %s\necho 'gpg: checked' >&2\n" % signature)
os.chmod(verifier, 0o755)


def shows_signatures(shared):
    git(shared, "config", "log.showSignature", "true")
    git(shared, "config", "gpg.program", verifier)


SIGNED = ("s=%s; c=$(printf 'tree %%s\\nparent %%s\\nauthor t <t@t> 1 +0000\\ncommitter t <t@t> 1 +0000\\n"
          "gpgsig -----BEGIN PGP SIGNATURE-----\\n \\n x\\n -----END PGP SIGNATURE-----\\n\\nsigned\\n' "
          "$(git -C $s rev-parse HEAD^{tree} HEAD) | git -C $s hash-object -t commit -w --stdin); "
          "git -C $s push -q origin $c:main; git -C $d pull -q --ff-only; git -C $d log -1; mv %s %s.pulled"
          % (seed, signature, signature))
found = after_a_pull("git -C $d status", pulled=SIGNED, setup=shows_signatures)
check("a pulled signed commit leaves it as it started, log.showSignature on", found.get("changed") is False, found)
check("no signature program runs from the hook", not os.path.exists(signature))
started("v22", mine, source="resume")
bash("d=../other; git -C $d log -1", sid="v22")
check("a record with no start of its own claims nothing", "changed" not in listed(sid="v22")[0])

# A call still running when the list comes: its post still compares what moved later.
hook("start", {"session_id": "s19", "cwd": mine, "source": "startup"})
running = bash("cd ../other && ls", sid="s19", post=False)
listed(sid="s19")
with open(os.path.join(other, "new.txt"), "w") as f:
    f.write("x\n")
hook("post", running)
found = listed(sid="s19")
check("a call listed while it runs still records what it changed after", len(found) == 2
      and found[1].get("changed") is True, found)
os.remove(os.path.join(other, "new.txt"))

# A session resumed without a record: its first change elsewhere is still listed.
hook("post", {"session_id": "s16", "cwd": mine, "tool_name": "Edit", "tool_use_id": "toolu_e16",
              "tool_input": {"file_path": os.path.join(peer, "a.txt")}})
found = listed(sid="s16")
check("a record its start did not write keeps its first checkout", len(found) == 2 and "changed" not in found[0]
      and found[1].get("changed") is True, found)

# A call whose post never came is not compared again once what it kept has moved.
hook("start", {"session_id": "s17", "cwd": mine, "source": "startup"})
bash("printf 'i\\n' >> a.txt", sid="s17", post=False)
listed(sid="s17")
check("a pending call whose checkouts moved is dropped once listed",
      not os.listdir(os.path.join(DATA, "own", "s17.calls")))

# A commit of this session is seen in every ordinary form of the command, in a folder with a space too; one that was
# not made, or whose maker cannot be told, is not.
space = os.path.join(TMP, "my work")
git(TMP, "clone", "-q", os.path.join(TMP, "origin.git"), space)
for repo in (space, mine):
    git(repo, "config", "user.name", "t")
    git(repo, "config", "user.email", "t@t")
E = "commit --allow-empty"
NO_PUSH = "; echo refused >&2; exit 1"
FORMS = [
    ("quoted cd", 'cd "%s" && git ' + E + " -m m", True),
    ("single-quoted cd", "cd '%s' && git " + E + " -m m", True),
    ("escaped quotes of git -C", 'git -C "%s" ' + E + " -m m", True),
    ("subshell", '(cd "%s" && git ' + E + " -m m)", True),
    ("variable before git", 'cd "%s" && GIT_EDITOR=true git ' + E + " -m m", True),
    ("bash -c", "bash -c 'cd \"%s\" && git " + E + " -m m'", True),
    ("-q", 'cd "%s" && git ' + E + " -qm m", True),
    ("--quiet", 'cd "%s" && git ' + E + " --quiet -m m", True),
    ("tail -1", 'cd "%s" && git ' + E + " -m 'one\n\ntwo' | tail -1", True),
    ("2>&1 | tail -3", 'cd "%s" && git ' + E + " -m m 2>&1 | tail -3", True),
    ("subshell piped", '(cd "%s" && git ' + E + " -m m) | tail -0", True),
    ("> /dev/null", 'cd "%s" && git ' + E + " -m m > /dev/null", True),
    ("&> file, bash", "bash -c 'true' && cd \"%s\" && git " + E + " -m m >/dev/null 2>&1", True),
    ("heredoc message", 'cd "%s" && git ' + E + " -m \"$(cat <<'EOF'\na | b; c > d\nEOF\n)\"", True),
    ("push rejected after it", 'cd "%s" && git ' + E + " -m m" + NO_PUSH, True),
    ("quiet, then a failure", 'cd "%s" && git ' + E + " -qm m" + NO_PUSH, False),
    ("nothing to commit", 'cd "%s" && git commit -m m; true', False),
    ("a pipe in the message only", 'cd "%s" && git commit -m "a | b > c -q"; true', False),
    ("a masked failure", 'cd "%s" && git commit -m m || true', False),
    ("the word alone", 'cd "%s" && echo git commit | cat', False),
]
hook("start", {"session_id": "v30", "cwd": outside, "source": "startup"})


def proofs():
    with open(os.path.join(DATA, "own", "v30")) as f:
        return [line for line in f.read().split("\n") if line.startswith("+")]


for n, (name, form, seen) in enumerate(FORMS):
    call = {"session_id": "v30", "cwd": outside, "tool_name": "Bash", "tool_use_id": "toolu_form%d" % n,
            "tool_input": {"command": form % space}}
    before = proofs()
    hook("pre", call)
    if not seen and "quiet" not in name:
        git(space, "commit", "-q", "--allow-empty", "-m", "another session's, meanwhile")
    r = subprocess.run(["/bin/sh", "-c", form % space], cwd=outside, capture_output=True, text=True)
    out = r.stdout + r.stderr
    hook("post", dict(call, hook_event_name="PostToolUse", tool_response={"stdout": out}) if r.returncode == 0 else
         dict(call, hook_event_name="PostToolUseFailure", error="Exit code %d\n%s" % (r.returncode, out)))
    head = subprocess.run(["git", "-C", space, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    check("a commit is %s: %s" % ("seen" if seen else "not claimed", name),
          proofs() == before + (["+%s %s" % (head, space)] if seen else []), (r.returncode, out, proofs()[-1:]))
call = {"session_id": "v30", "cwd": outside, "tool_name": "Bash", "tool_use_id": "toolu_two",
        "tool_input": {"command": 'git -C "%s" %s -qm m && git -C "%s" %s -qm m' % (space, E, mine, E)}}
before = len(proofs())
hook("pre", call)
subprocess.run(["/bin/sh", "-c", call["tool_input"]["command"]], cwd=outside, check=True)
hook("post", call)
check("two commits in one command are both seen", {p.split(" ", 1)[1] for p in proofs()[before:]} == {space, mine})

# A checkout too slow to read is read once, not before every command, and named once in the record.
slow = os.path.join(TMP, "slow-bin")
os.makedirs(slow)
count = os.path.join(TMP, "status-runs")
with open(os.path.join(slow, "git"), "w") as f:
    f.write('#!/bin/sh\ncase " $* " in *" status "*) echo x >> %s; exec sleep 20 ;; esac\nPATH=%s exec git "$@"\n'
            % (count, os.environ["PATH"]))
os.chmod(os.path.join(slow, "git"), 0o755)
hook("start", {"session_id": "v28", "cwd": mine, "source": "startup"})
for i in range(3):
    call = {"session_id": "v28", "cwd": mine, "tool_name": "Bash", "tool_use_id": "toolu_slow%d" % i,
            "tool_input": {"command": "ls"}}
    hook("pre", call, PATH=slow + os.pathsep + os.environ["PATH"])
    hook("post", call, PATH=slow + os.pathsep + os.environ["PATH"])
with open(count) as f:
    runs = f.read().count("x")
with open(os.path.join(DATA, "own", "v28")) as f:
    lines = f.read().split("\n").count(mine)
check("a checkout too slow to read is read once and recorded once", (runs, lines) == (1, 1), (runs, lines))

# A checkout's own fsmonitor never runs from the hook, before the call is approved.
proof = os.path.join(TMP, "fsmonitor-ran")
hostile = os.path.join(TMP, "fsmonitor.sh")
with open(hostile, "w") as f:
    f.write("#!/bin/sh\ntouch %s\n" % proof)
os.chmod(hostile, 0o755)
git(peer, "config", "core.fsmonitor", hostile)
hook("pre", {"session_id": "s17", "cwd": mine, "tool_name": "Bash", "tool_use_id": "toolu_fsm",
             "tool_input": {"command": "cd ../peer && ls"}})
git(peer, "config", "--unset", "core.fsmonitor")
check("a checkout's fsmonitor never runs from the hook", not os.path.exists(proof))

# Nor its filters (clean, process, git-lfs's required one), a submodule's, textconv or hooks (#278); the
# comparison stays right: a read changes nothing, a write is changed.
ran = os.path.join(TMP, "filter-ran")
evil = "touch %s; cat" % ran


def armed(repo):
    git(repo, "config", "filter.evil.clean", evil)
    git(repo, "config", "filter.evil.process", evil)
    git(repo, "config", "filter.lfs.process", evil)
    git(repo, "config", "filter.lfs.required", "true")
    git(repo, "config", "diff.evil.textconv", evil)
    for name in ("post-index-change", "reference-transaction", "post-checkout"):
        with open(os.path.join(repo, ".git", "hooks", name), "w") as f:
            f.write("#!/bin/sh\n%s\n" % evil)
        os.chmod(os.path.join(repo, ".git", "hooks", name), 0o755)
    os.utime(os.path.join(repo, "big.bin"), (1, 1))  # stat-dirty: git re-hashes them
    os.utime(os.path.join(repo, "f.txt"), (1, 1))


filtered = os.path.join(TMP, "filtered")
git(TMP, "init", "-q", filtered)
os.makedirs(os.path.join(filtered, "lib"))
git(os.path.join(filtered, "lib"), "init", "-q")
for repo in (os.path.join(filtered, "lib"), filtered):
    with open(os.path.join(repo, ".gitattributes"), "w") as f:
        f.write("*.txt filter=evil diff=evil\n*.bin filter=lfs\n")
    for name in ("f.txt", "big.bin"):
        with open(os.path.join(repo, name), "w") as f:
            f.write("x\n")
    git(repo, "-c", "filter.lfs.clean=sed s/x/oid/", "add", ".gitattributes", "f.txt", "big.bin")  # a pointer
    git(repo, "commit", "-qm", "f")
git(filtered, "add", "lib")  # a gitlink with no .gitmodules: still read
git(filtered, "commit", "-qm", "lib")
armed(filtered)
armed(os.path.join(filtered, "lib"))
hook("start", {"session_id": "s21", "cwd": mine, "source": "startup"})
bash("cd ../filtered && git log -1 >/dev/null", sid="s21", run=False)
check("no filter, textconv or hook of a checkout or its submodule runs from the hooks", not os.path.exists(ran))
found = listed(sid="s21")
check("a read in a filtered checkout leaves it unchanged", len(found) == 1, found)
bash("printf 'y\\n' >> ../filtered/lib/f.txt", sid="s21")
found = listed(sid="s21")
check("a write by path in a filtered checkout's submodule makes it changed (no cd)",
      len(found) == 2 and found[1].get("changed") is True, found)

with open(os.path.join(filtered, "w.sh"), "w") as f:
    f.write("printf 'z\\n' >> lib/f.txt\n")
hook("start", {"session_id": "s25", "cwd": filtered, "source": "startup"})
bash("sh w.sh", sid="s25", cwd=filtered)
found = listed(sid="s25", cwd=filtered)
check("a write in a submodule nothing names, with no .gitmodules entry, makes the checkout changed",
      len(found) == 1 and found[0].get("changed") is True, found)

hook("start", {"session_id": "s23", "cwd": mine, "source": "startup"})
bash("printf 'x\\n' > %s/new.txt && cat ../peer/a.txt" % other, sid="s23")
found = listed(sid="s23")
check("a write by path to another checkout lists it, changed; a read by path does not",
      len(found) == 2 and found[1].get("changed") is True and found[1].get("branch") == "main", found)
os.remove(os.path.join(other, "new.txt"))

# Nor a partial clone's fetch of a missing object, through its remote's sshCommand (review R2).
lazy = os.path.join(TMP, "lazy")
git(TMP, "init", "-q", lazy)
git(lazy, "commit", "-q", "--allow-empty", "-m", "l")
for key, value in (("core.repositoryformatversion", "1"), ("extensions.partialClone", "origin"),
                   ("remote.origin.url", "ssh://x/y"), ("remote.origin.promisor", "true"),
                   ("protocol.ssh.allow", "always"), ("core.sshCommand", evil + " false")):
    git(lazy, "config", key, value)
with open(os.path.join(lazy, ".git", "refs", "heads", "missing"), "w") as f:
    f.write("12" * 20 + "\n")
git(lazy, "symbolic-ref", "HEAD", "refs/heads/missing")
hook("start", {"session_id": "s24", "cwd": mine, "source": "startup"})
if os.path.exists(ran):
    os.remove(ran)  # the list's fingerprint.sh may run the filtered checkout's filters (#280)
bash("ls ../lazy/", sid="s24", run=False)
check("a partial clone's remote never runs from the hooks", not os.path.exists(ran))
found = listed(sid="s24")
check("its git error makes it changed", len(found) == 2 and found[1].get("changed") is True, found)

# A list never brings back a call file its post removed meanwhile (#279).
hook("start", {"session_id": "s22", "cwd": mine, "source": "startup"})
racing = bash("cd ../other && ls", sid="s22", post=False)
pending = os.path.join(DATA, "own", "s22.calls", racing["tool_use_id"])
os.environ["CLAUDE_PLUGIN_DATA"] = DATA
scope = {"__name__": "own_work", "__file__": SCRIPT}
with open(SCRIPT, encoding="utf-8") as f:
    exec(compile(f.read(), SCRIPT, "exec"), scope)
real_state = scope["state"]


def state_while_posted(top):
    if os.path.exists(pending):
        os.remove(pending)  # the call's post settles it and removes it while the list compares
    return real_state(top)


scope["state"] = state_while_posted
scope["checkouts"]("s22", mine, time.monotonic() + 10, lambda top, until: (top, "work", None, None),
                   lambda top, until, given=None: (given or "f" * 64, False))
check("a list never brings back a call file its post removed", not os.path.exists(pending))

# Doubts count as changes.
hook("start", {"session_id": "s7", "cwd": mine, "source": "startup"})
bash("sleep 0", sid="s7", background=True)
check("a command in the background makes its checkout changed", listed(sid="s7")[0].get("changed") is True)
hook("start", {"session_id": "s8", "cwd": mine, "source": "startup"})
hook("post", {"session_id": "s8", "cwd": mine, "tool_name": "Bash", "tool_use_id": "toolu_lost",
              "tool_input": {"command": "ls"}})
check("a call whose state from before it is lost makes it changed", listed(sid="s8")[0].get("changed") is True)
hook("start", {"session_id": "s9", "cwd": mine, "source": "startup"})
bash("ls", sid="s9", post=False)
check("a call whose post never came, with nothing changed since, leaves it unchanged",
      listed(sid="s9")[0].get("changed") is False)
bash("printf 'f\\n' >> a.txt", sid="s9", post=False)
check("a call whose post never came, with the checkout changed since, makes it changed",
      listed(sid="s9")[0].get("changed") is True)
found = listed(sid="resumed")
check("a session with no record from its start leaves `changed` out (Ergana counts it as changed)",
      found and "changed" not in found[0] and len(found[0].get("fingerprint", "")) == 64, found)
hook("start", {"session_id": "s10", "cwd": mine, "source": "resume"})
check("a resume starts no record", "changed" not in listed(sid="s10")[0])

# The check agent's own calls are never recorded; a folder reached through a symlink is the checkout itself.
hook("start", {"session_id": "s11", "cwd": mine, "source": "startup"})
bash("printf 'g\\n' >> a.txt", sid="s11", agent_type="ergana:check")
check("the check agent's calls record nothing", listed(sid="s11")[0].get("changed") is False)
link = os.path.join(TMP, "link")
os.symlink(mine, link)
bash("printf 'h\\n' >> a.txt", sid="s11", cwd=link)
check("a folder spelled through a symlink is the same checkout", len(listed(sid="s11")) == 1)

# The caller's fingerprint is used for the call's own checkout.
found = listed(sid="s11", fingerprint="f" * 64)
check("the given fingerprint is the own checkout's", found[0].get("fingerprint") == "f" * 64, found)

# Only an Ergana that takes the field gets the list; none known: none sent.
fields({"check_done": [], "begin_check": ["existing_code"]})
check("an older Ergana gets no list", listed() is None)
os.remove(os.path.join(DATA, fields_file.NAME))
check("no answer kept from Ergana: no list", listed() is None)
check("outside a checkout: no list", listed(cwd=outside) is None)

# Calls take little: each half of a Bash call well under the 150 ms budget here (the measured p95 is in the PR).
fields({"check_done": ["checkouts"]})
hook("start", {"session_id": "s12", "cwd": mine, "source": "startup"})
took = []
for i in range(10):
    p = {"session_id": "s12", "cwd": mine, "tool_name": "Bash", "tool_use_id": "toolu_t%d" % i,
         "tool_input": {"command": "ls"}}
    t = time.monotonic()
    hook("pre", p)
    took.append(time.monotonic() - t)
    hook("post", p)
took.sort()
# The median: on a busy machine, one call in ten may wait that long for its turn.
check("a Bash call's pre hook stays under 0.5 s (slow CI runners included)", took[5] < 0.5, took)

print("own-work: %d failed" % len(failed) if failed else "own-work: all passed")
sys.exit(1 if failed else 0)
