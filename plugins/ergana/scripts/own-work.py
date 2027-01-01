#!/usr/bin/env python3
"""The checkouts this session's own tool calls changed, for the done gate's `checkouts` list (L2, DR-0319.D1).

    own-work.py start | pre | post                      (hooks, run as python3 -I, the hook input on stdin)
    own-work.py list <tool> <session id> <cwd> [fingerprint]          prints the list, or nothing
    own-work.py unjudged <session id> <cwd>             prints the one other checkout left to check, or nothing
    own-work.py as-started <session id> <cwd> <fingerprint> <seconds>   prints "yes" when `as_started` says so in time

`start` (SessionStart startup|clear) begins the session's record, data/own/<session id>, with the line "complete": the
record holds every call from the start. A session without it (resumed from before the plugin had it) sends no
`changed`, which Ergana counts as changed. `pre` (PreToolUse Bash) keeps the state of each checkout the command
names (its cwd, a plain or quoted `cd X`, `pushd X` or `-C X`, any word with a slash) and the paths not there yet,
whose checkout the call may make (`made_here`), in data/own/<session id>.calls/<tool use id>; `post` (PostToolUse and
PostToolUseFailure Bash) compares and appends each checkout whose state moved to the record. A Bash in the background
(or a Monitor), a state lost, a git error, a call that left the shell in a checkout pre did not see, or a pre whose
post never came with the checkout changed since: changed (Q256: silence never proves nothing changed), unless it is
the folder the session started in, still as it started, whose HEAD never moved since (`untouched`). A folder no
reading can tell (`cd $W`, or a write whose path the command does not plainly tell, through a variable, a glob,
`xargs` or a `find`: `written`, claude-plugins#368) makes the record claim no checkout unchanged but the cwd's when it
is as the session's start kept it (`as_started`), and one its start did not write begins "partial". A `git commit`
whose folder can be read, and whose commit is seen (`committed`), also keeps "+<its HEAD> <path>": the one proof that
this session made a commit there, whoever else works in it. An edit tool's post (Edit, Write, MultiEdit, NotebookEdit)
appends its file's checkout.
The check agent's own calls (agent_type ergana:check) are never recorded.

A checkout's state is the sha256 of its `git status --porcelain=v2` (untracked files included), each listed path's
size and modification time (each file's marked skip-worktree or assume-unchanged too, whose edits status leaves out),
and the commits of HEAD not on origin/HEAD (HEAD itself without one): a fetch or a pull of
the default branch leaves it as it was, a write, a commit or a merge on the branch does not. Each submodule is read
as its own checkout. No program a checkout's config names runs, since pre runs before the call is approved: no
fsmonitor, and every filter driver emptied (a filtered file whose stat moved, git-lfs's included, then reads as
modified until git refreshes the index: a call that only refreshes it counts as a change). Each half of a Bash call
runs five git commands per checkout, its filters' config first: 91 ms at the 95th percentile on a checkout of 3,722
files (Mac at load 19, 23 Dec 2026; 84 ms before the filters were read).

`list` prints check_done's, begin_check's or record_check's `checkouts` only when the kept answer of Ergana's tool list
(server-fields.py) says the tool takes it: an older Ergana, or none known yet, gets none and judges the session's
checkout by its start, as before (none known: the list is asked in the background, for the next call; `start` asks it
too). The cwd's checkout comes first, then the others the record names.
Each says its branch and origin (never a path), `changed`, and, unless the record says unchanged and no fingerprint
is given for the cwd's, its fingerprint (fingerprint.sh, the given one for the cwd's) and whether it has nothing to
check; once the time given is spent, "unknown" and not empty.

`unjudged` (from a checkout with none of this session's work, `has_work`; and ergana-hook.py, for a stop in a clean one,
server#3737) looks at the other worktrees this session committed in: see `unjudged`'s own words. Python 3.9, standard
library only.
"""
import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.realpath(__file__))
ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
EDITS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
#: A folder a command moves to or names for git (`cd X`, `pushd X` or `-C X`), or any word with a slash (a path it
#: may write), plain or quoted (no variable or glob: post marks the checkout a call left the shell in when pre did
#: not see it).
DIRS = re.compile(r"""(?:^|[\s;&|<>=("'])((?:cd|pushd|-C)\s+)?(?:"([^"$`\\]+)"|'([^']+)'|([^\s;&|<>=()"'`$\\]+))""")
#: A folder a command moves to that no reading can tell (`cd $W`, `-C "$(...)"`): the record then claims no
#: checkout unchanged (its line UNSEEN), as before this list.
UNSEEN_DIR = re.compile(r"""(?:^|[\s;&|("'])(?:cd|pushd|-C)\s+[^\s;&|()]*[$`*?\[{]""")
UNSEEN = "?"
#: What a shell makes something else of: a variable, a substitution, a glob, a brace.
OPEN = "$`*?[{"
#: The programs that write to the paths they are given.
WRITERS = {"cp", "mv", "rm", "ln", "install", "rsync", "touch", "chmod", "chown", "tee", "truncate", "sed", "perl",
           "dd", "curl", "wget", "patch", "tar", "unzip", "find"}
#: A command that may write through one (`> $d/f`; a writer, then somewhere a `$`): only those are read (`written`).
THROUGH = re.compile(r""">[&|]?\s*(?:["'][^"'\n]*|[^\s;&|<>]*)[$`*?[{]""")
WRITER = re.compile(r"\b(?:%s)\s" % "|".join(sorted(WRITERS)))
#: What takes the paths it writes to from elsewhere: a program's input, or a folder's files.
FED = re.compile(r"\bxargs\b|\s-(?:delete|exec|ok|fprint|fls)")
#: xargs's options that take a value, attached or the next word, and those that name `{}` or another string to replace.
VALUED = re.compile(r"-[0oprtx]*([IJnPLsEadRS])(.*)|--(?:max-(?:args|procs|chars)|delimiter|arg-file)")
REPLACES = re.compile(r"-[0oprtx]*i(.*)|--replace=?(.*)")
#: tar and unzip when they only list, test or print.
LISTS = {"tar": re.compile(r"--list|-?[vzjJapP]*t"), "unzip": re.compile(r"-[^dxP]*[lvtpcZ]")}
#: What makes a checkout, and what git's reflog says of a commit made in one (not of a clone, a switch, a reset).
MAKES = re.compile(r"\b(?:git|gh)\s[^\n;|&]*\b(?:clone|init|worktree\s+add)\b")
COMMITS = re.compile(r"(?:commit|merge|pull|cherry-pick|revert|rebase|am)\b(?!.*: Fast-forward$)")
#: A longer one is not read: `without_heredocs` can take 0.25 s here, and four times that at twice the length.
READ_AT_MOST = 16000
#: Programs that run the command among their words; words after which an assignment may not run, or not once.
RUNNERS = {"sudo", "command", "env", "nohup", "nice", "time", "timeout", "exec"}
NESTS = {"if", "for", "while", "until", "case", "select", "function", "{"}
NAMED = re.compile(r"\$(?:([A-Za-z_]\w*)|\{([A-Za-z_]\w*)\})")
MKTEMP = re.compile(r"\$\(\s*mktemp(?:\s+-[dqu]+|\s+-t\s+[\w.-]+|\s+(?:/private)?/tmp/[\w.-]+)*\s*\)")
#: The options that say where curl and wget write.
SAVES = re.compile(r"-\w*[oDcOP]|--(?:output|dump-header|cookie-jar|directory-prefix)")
#: No program a checkout's own config names (fsmonitor; filters: state) runs from these reads, before the call is
#: approved; --no-optional-locks: no index written, so no hook; no partial clone's fetch of a missing object (its
#: remote's sshCommand or helper): GIT_NO_LAZY_FETCH (git 2.44), and GIT_ALLOW_PROTOCOL, over every protocol.* key;
#: no signature program (gpg.program, run by a log when log.showSignature is on): --no-show-signature on each log.
GIT = ["git", "-c", "core.fsmonitor=false", "--no-optional-locks"]
FILTERS = r"^filter\..*\.(clean|process)$"
#: Path fields per porcelain v2 record kind, before its path (--no-renames: no second path).
FIELDS = {"1": 8, "2": 9, "u": 10, "?": 1}
GIT_SECONDS = 3
#: A commit of this session, in its record: the HEAD it made and its checkout.
MADE = re.compile(r"\+([0-9a-f]{40,64}) (/.*)")
#: A commit whose answer does not reach the hook whole: `-q`, a pipe (not `||`) or a file, quoted text taken out.
SILENT = re.compile(r"\bcommit\b(?:[^;&|>\n]|\d?>&\d)*?(?:\s(?:-[a-zA-Z]*q[a-zA-Z]*|--quiet)\b|\|(?!\|)|&?>(?!&))")
#: A stop looks closely at this many other worktrees at most, and leaves one with nothing to ask alone this long.
LOOKED_AT = 3
LATER_SECONDS = 300
KEEP_RECORDS = 30 * 86400
KEEP_CALLS = 86400


def load(name):
    """The names of the script `name` beside this one, loaded by its path (as ergana-hook.py's load)."""
    path = os.path.join(HERE, name)
    scope = {"__name__": "ergana_" + name.partition(".")[0].replace("-", "_"), "__file__": path}
    with open(path, encoding="utf-8") as f:
        exec(compile(f.read(), path, "exec"), scope)
    return scope


def data():
    return os.environ.get("CLAUDE_PLUGIN_DATA") or None


def record_path(sid):
    return os.path.join(data(), "own", sid)


def git_env():
    return dict(os.environ, GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="none")


def state(folder):
    """(top level, state, whether its status is empty) of the checkout holding `folder`, or None: outside one, or a git
    error."""
    base = GIT + ["-C", folder]
    run = [base + ["config", "--name-only", "--get-regexp", FILTERS], base + ["rev-parse", "--show-toplevel", "HEAD"],
           base + ["rev-list", "HEAD", "--not", "origin/HEAD"], base + ["ls-files", "-v", "--stage", "-z"]]
    procs = []
    try:
        until = time.monotonic() + GIT_SECONDS
        for c in run:
            procs.append(subprocess.Popen(c, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=git_env()))
        drivers = {k[len("filter."):].rpartition(".")[0] for k in
                   procs[0].communicate(timeout=max(until - time.monotonic(), 0.1))[0].decode("utf-8", "replace")
                   .split("\n") if k}
        if procs[0].returncode not in (0, 1) or any(not re.fullmatch(r"[^=\s]+", d) for d in drivers):
            raise OSError  # a driver name `-c` cannot empty: not read
        # every filter driver emptied: git hashes the file as it is (a submodule's own config: read on its own)
        off = [o for d in sorted(drivers) for o in ("-c", "filter.%s.clean=" % d, "-c", "filter.%s.process=" % d,
                                                     "-c", "filter.%s.required=false" % d)]
        status = ["status", "--porcelain=v2", "-z", "--untracked-files=all", "--no-renames",
                  "--ignore-submodules=dirty"]
        procs.append(subprocess.Popen(GIT + off + ["-C", folder] + status, stdout=subprocess.PIPE,
                                      stderr=subprocess.DEVNULL, env=git_env()))
        outs = [None] + [p.communicate(timeout=max(until - time.monotonic(), 0.1))[0] for p in procs[1:]]
    except (OSError, subprocess.SubprocessError):
        for p in procs:
            p.kill()
        return None
    if procs[1].returncode not in (0, 128) or procs[3].returncode != 0 or procs[4].returncode != 0:
        return None
    lines = outs[1].decode("utf-8", "surrogateescape").split("\n")
    if not lines[0] or not os.path.isabs(lines[0]):
        return None
    top = lines[0]
    ahead = outs[2] if procs[2].returncode == 0 else ("\n".join(lines[1:])).encode()  # no origin/HEAD: HEAD
    digest, clean = hashlib.sha256(outs[4] + b"\0\0" + ahead), not outs[4]
    index = outs[3].split(b"\0")
    paths = [entry.split(b" ", FIELDS.get(entry[:1].decode("latin-1"), 0))[-1]
             for entry in outs[4].split(b"\0") if entry[:1] != b"#"]
    # and the files marked skip-worktree (S) or assume-unchanged (lower case), which status never lists
    marked = {e.partition(b"\t")[2]: None for e in index if e[:1] == b"S" or e[:1].islower()}
    for path in [*paths, *marked]:
        if not path:
            continue
        try:
            st = os.lstat(os.path.join(top.encode("utf-8", "surrogateescape"), path))
            digest.update(b"%d %d\0" % (st.st_size, st.st_mtime_ns))
            if path in marked:
                digest.update(b"%o\0" % st.st_mode)
        except OSError:
            digest.update(b"-\0")
    # each submodule (a gitlink of the index, in .gitmodules or not) checked out here, read as its own: its dirty files
    subs = [e.partition(b"\t")[2] for e in index if e.startswith(b"160000 ", 2)]
    for sub in subs:
        folder = os.path.realpath(os.path.join(top, sub.decode("utf-8", "surrogateescape")))
        if folder.startswith(top + os.sep) and checkout_top(folder) == folder:
            found = state(folder)
            if found is None:
                return None
            digest.update(found[1].encode() + b"\0")
    return top, digest.hexdigest(), clean


def checkout_top(path):
    """The nearest folder up from `path` (a file or folder that may not exist) holding a `.git`, or None: no git
    runs, so a path a command names costs a few stats."""
    folder = os.path.realpath(path)
    while not os.path.lexists(os.path.join(folder, ".git")):
        if os.path.dirname(folder) == folder:
            return None
        folder = os.path.dirname(folder)
    return folder


def top_of(path):
    """The top level of the checkout holding `path` (a file that may not exist), or None."""
    folder = os.path.realpath(path)
    while not os.path.isdir(folder):
        if os.path.dirname(folder) == folder:
            return None
        folder = os.path.dirname(folder)
    try:
        r = subprocess.run(GIT + ["-C", folder, "rev-parse", "--show-toplevel"], capture_output=True, text=True,
                           timeout=GIT_SECONDS, env=git_env())
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None


def mark(sid, tops):
    """Appends each checkout to the session's record (one write, O_APPEND: concurrent hooks never mix lines);
    a record its start did not write begins "partial"."""
    tops = [t for t in tops if t and "\n" not in t]
    if not tops:
        return
    lines = "".join(t + "\n" for t in tops)
    try:
        os.makedirs(os.path.dirname(record_path(sid)), mode=0o700, exist_ok=True)
        try:
            fd = os.open(record_path(sid), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            lines = "partial\n" + lines
        except FileExistsError:
            fd = os.open(record_path(sid), os.O_WRONLY | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8", errors="surrogateescape") as f:
            f.write(lines)
    except OSError:
        pass


def kept(*names):
    """The text of a file of the plugin's data, stripped; "" when it cannot be read."""
    try:
        with open(os.path.join(data(), *names), encoding="utf-8", errors="surrogateescape") as f:
            return f.read().strip()
    except OSError:
        return ""


def write(folder, name, line):
    """Writes a one-value file of the plugin's data; whether it could."""
    try:
        os.makedirs(os.path.join(data(), folder), mode=0o700, exist_ok=True)
        fd = os.open(os.path.join(data(), folder, name), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape") as f:
            f.write(line + "\n")
    except OSError:
        return False
    return True


def recorded(sid):
    """(whether the record began at the session's start and read every folder, the checkouts it names)."""
    lines = kept("own", sid).split("\n")
    return lines[0] == "complete" and UNSEEN not in lines, {t for t in lines[1:] if t.startswith("/")}


def made(sid):
    """{checkout: the HEAD this session's last commit there made}, the latest commit first."""
    found = {}
    for sha, top in reversed([m.groups() for m in map(MADE.fullmatch, kept("own", sid).split("\n")) if m]):
        found.setdefault(top, sha)
    return found


def git_time(until):
    """The seconds one git read may take: GIT_SECONDS, or what is left before the caller's `until` when that is less."""
    return GIT_SECONDS if until is None else max(min(GIT_SECONDS, until - time.monotonic()), 0.01)


def head_of(top, until=None):
    """(HEAD, origin's branches that are at it) of a checkout, or None."""
    try:
        run = [subprocess.run(GIT + ["-C", top] + args, capture_output=True, text=True, timeout=git_time(until),
                              env=git_env())
               for args in (["rev-parse", "--verify", "-q", "HEAD"],
                            ["for-each-ref", "--points-at", "HEAD", "--format=%(refname)", "refs/remotes"])]
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if any(r.returncode for r in run):
        return None
    return run[0].stdout.strip(), set(run[1].stdout.split())


def moves_of(top, ref, until):
    """[(time, commit, message)] of the reflog of `ref`, the latest move first, or None when it cannot be read. Asked
    without signatures: their program would run, and its words would mix with the lines."""
    r = subprocess.run(GIT + ["-C", top, "log", "-g", "--no-show-signature", "--date=unix", "--format=%gd %H %gs", ref,
                              "--"], capture_output=True, text=True, errors="surrogateescape", timeout=git_time(until),
                       env=git_env())
    moves = [re.fullmatch(r"\S+@\{(\d+)\} ([0-9a-f]{40,64}) (.*)", line) for line in r.stdout.split("\n")[:-1]]
    return None if r.returncode or None in moves else [(int(m[1]), m[2], m[3]) for m in moves]


def only_fetched(top, default, moves, tip, started, first, until):
    """Whether origin's default branch (`default`, its reflog `moves`, now at `tip`) moved by fetches and pulls
    alone since the session's start: its reflog, shared by every worktree, says "update by push" for a push. A move of
    the start's own second counts as since. A clone writes no entry there: a reflog that holds none from before the
    start must begin at `first`, the start's HEAD, or a move is missing from it."""
    if not moves or moves[0][1] != tip:
        return False
    for at, _, message in moves:
        if at < started:
            return True
        if not re.fullmatch(r"(?:fetch|pull)\b.*: fast-forward", message):
            return False
    oldest = subprocess.run(GIT + ["-C", top, "rev-parse", "--verify", "-q", "%s@{%d}" % (default, len(moves))],
                            capture_output=True, text=True, timeout=git_time(until), env=git_env())
    return oldest.returncode == 0 and oldest.stdout.strip() == first


def only_pulled(sid, top, was, now, until):
    """Whether the checkout's HEAD went from the session's start (`was`) to `now` by fast-forwards alone (a `git pull`,
    whoever ran it), and holds nothing beyond origin's default branch. Git's reflog names each move of HEAD: a commit, a
    reset, a checkout or a rebase since the start is no pull, nor is the pull or merge of anything but origin's default
    branch by its name (a pull may name nothing: the branch's upstream may be another, so the commit it brought must
    have been origin's default branch by then), nor a move it does not tell (no reflog kept). A `git stash` around the
    pull writes "reset: moving to HEAD": no move, when the entry before it names the same commit. A branch of origin at
    the new HEAD, other than its default one, may be a push: no pull either; nor is anything once the default branch
    itself was pushed (`only_fetched`): a branch of the session's own, merged into main then pushed, is fast-forwards
    too. The reflog's times are whole seconds: when HEAD left the start's commit and came back to it within the start's
    own second, no telling whether the session did."""
    try:
        started = int(os.lstat(os.path.join(data(), "own", sid + ".head")).st_mtime)
        origin, within = [
            subprocess.run(GIT + ["-C", top] + args, capture_output=True, text=True, errors="surrogateescape",
                           timeout=git_time(until), env=git_env())
            for args in (["rev-parse", "origin/HEAD", "--symbolic-full-name", "origin/HEAD"],
                         ["merge-base", "--is-ancestor", now[0], "origin/HEAD"])]
        if origin.returncode or within.returncode or len(origin.stdout.split()) != 2:
            return False
        tip, default = origin.stdout.split()
        if not now[1] <= {*was[1:], "refs/remotes/origin/HEAD", default}:
            return False
        names = {ref[len(cut):] for ref in (default, "refs/remotes/origin/HEAD")
                 for cut in ("", "refs/", "refs/remotes/")}
        pulled = re.compile(r"(?:pull(?: -\S+)*(?: origin(?: %s)?)?(?: -\S+)*|merge (?:%s)): Fast-forward" % (
            re.escape(default[len("refs/remotes/origin/"):]), "|".join(map(re.escape, sorted(names)))))
        landed = moves_of(top, default, until) or []
        moves = moves_of(top, "HEAD", until) or []
        for n, (at, sha, message) in enumerate(moves):  # the latest first
            if at <= started and sha == was[0]:
                # where HEAD stood in the start's second, down to the move from before it
                stood = [c for i, (_, c, _) in enumerate(moves[n:], n) if i == n or moves[i - 1][0] == started]
                if was[0] in stood[next((i for i, c in enumerate(stood) if c != was[0]), len(stood)):]:
                    return False
                return only_fetched(top, default, landed, tip, started, was[0], until)
            if at >= started and message == "reset: moving to HEAD" and [m[1] for m in moves[n + 1:n + 2]] == [sha]:
                continue
            if at < started or not pulled.fullmatch(message) or not any(t <= at and c == sha for t, c, _ in landed):
                return False
    except (OSError, ValueError, subprocess.SubprocessError):
        return False
    return False


def fingerprint_from(top, base, until):
    """The checkout's fingerprint as its edits gave it when its base was `base` (fingerprint.sh --from), or None: not
    asked with too little time left before `until`, and stopped then with every process it started."""
    if until - time.monotonic() < 0.2:
        return None
    try:
        # a group of its own from its start, so the whole of it can be killed
        p = subprocess.Popen(["/bin/sh", os.path.join(HERE, "fingerprint.sh"), "--from", base, top], text=True,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
    except (OSError, ValueError):
        return None
    with p:
        try:
            out = p.communicate(timeout=git_time(until))[0]
        except (ValueError, subprocess.SubprocessError):
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                p.kill()
            return None
    return out.strip() if p.returncode == 0 else None


def as_started(sid, top, fingerprint, until):
    """Whether this checkout is as the session's start left it, for a record that began there but could not read a
    command's folder (server#3270) or holds it (`untouched`). Its fingerprint, which hashes the checkout's path, is the
    start's; so is its HEAD (a commit of edits from before, or a commit and its revert, leaves the fingerprint as it
    was), and no branch of origin came to it since (a push); or its HEAD only followed origin's default branch
    (`only_pulled`): a tracked file edited before the start then gives another fingerprint, since the pull moved the
    base it hashes, so the same edits on the start's HEAD are compared too (claude-plugins#338). An edit fully undone,
    with no commit, leaves nothing of this session to check: it counts as unchanged. Once `until` is past, nothing
    is."""
    begun = kept("start", sid)
    if kept("own", sid).split("\n")[0] != "complete" \
            or not all(re.fullmatch(r"[0-9a-f]{64}", f or "") for f in (fingerprint, begun)):
        return False
    was, now = kept("own", sid + ".head").split("\n"), head_of(top, until)
    if now is None:
        return False
    if now[0] == was[0]:
        return fingerprint == begun and now[1] <= set(was[1:])
    return only_pulled(sid, top, was, now, until) and (
        fingerprint == begun or fingerprint_from(top, was[0], until) == begun)


def untouched(sid, top, fingerprint, until):
    """Whether a checkout the record holds, on a doubt perhaps (a command in the background), is the folder the session
    started in with none of its work (claude-plugins#397): as it started, and its HEAD never moved since. A commit made
    on another branch, then a switch back, leaves the folder as it was, and the record may not have seen it: git wrote
    each move in its reflog, whose file is then newer than the start. The file's time, not the entries': those take the
    date a command sets (GIT_COMMITTER_DATE), so a pull, told by its entries alone, counts as a change here. No reflog
    proves nothing."""
    if not as_started(sid, top, fingerprint, until):
        return False
    try:
        began = os.lstat(os.path.join(data(), "own", sid + ".head")).st_mtime_ns
        log = subprocess.run(GIT + ["-C", top, "rev-parse", "--git-path", "logs/HEAD"], capture_output=True, text=True,
                             errors="surrogateescape", timeout=git_time(until), env=git_env())
        return log.returncode == 0 and \
            os.stat(os.path.join(top, log.stdout.rstrip("\n"))).st_mtime_ns < began
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def suspect(text):
    """Whether this text may write through a variable, a glob or a brace, or to paths given by an input or a search."""
    return bool(THROUGH.search(text) or FED.search(text) or WRITER.search(text, 0, max(map(text.rfind, OPEN)) + 1))


def fed(line):
    """The command xargs runs, from the words after `xargs`: its input, which no reading tells, stands as `$`."""
    text, n = None, 0
    while n < len(line) and line[n][0][:1] == "-":
        valued, replaces = VALUED.fullmatch(line[n][0]), REPLACES.fullmatch(line[n][0])
        n += 2 if valued and not valued[2] else 1
        if valued and valued[1] in ("I", "J"):
            text = valued[2] or "".join(value for value, _ in line[n - 1:n])
        elif replaces:
            text = replaces[1] or replaces[2] or "{}"
    if text:
        return [(value.replace(text, "$"), literal and text not in value) for value, literal in line[n:]]
    return [*line[n:], ("$", False)]


def found_by(line, shell):
    """The words a `find` writes to: what `-fprint` or the command it runs names and, when it deletes or gives that
    command a path to write (`{}`), anything below the folders it starts from (`<folder>/*`: a checkout may be nested
    there)."""
    values = [value for value, _ in line]
    first = next((n for n, value in enumerate(values) if not re.fullmatch("-[HLPEXdsx]+", value)), len(line))
    last = next((n for n in range(first, len(line)) if values[n][:1] in ("-", "(", "!")), len(line))
    words = [w for n, w in enumerate(line) if n and re.match("-(?:fprint|fls)", values[n - 1])]
    below = "-delete" in values
    for n, value in enumerate(values):
        if re.fullmatch("-(?:exec|ok)(?:dir)?", value):
            end = next((m for m in range(n, len(line)) if values[m] == ";" or values[m - 1:m + 1] == ["{}", "+"]),
                       len(line))
            run = targets(line[n + 1:end], shell, False)
            words += run
            below = below or any("{}" in word or value.endswith("dir") for word, _ in run)
    return words + [(value + "/*", False) for value, _ in line[first:last] or [(".", True)] if below]


def targets(line, shell, heredoc):
    """The words, each (value, whether it is literal), a simple command writes to; ValueError for a script in them,
    or in the command's `heredoc`."""
    names = [os.path.basename(value) for value, _ in line]
    if names[:1] and names[0] in RUNNERS:
        first = next((i for i, n in enumerate(names) if n in WRITERS or n in (*shell["SHELLS"], "xargs")), len(names))
        line, names = line[first:], names[first:]
    name, line = names[0] if names else "", line[1:]
    if name == "xargs":
        return targets(fed(line), shell, False)
    if name == "find":
        return found_by(line, shell)
    if (name == "eval" or set(names) & set(shell["SHELLS"])) and suspect(" ".join(value for value, _ in line)) \
            or name in shell["SHELLS"] and heredoc and all(value[:1] == "-" for value, _ in line):
        raise ValueError
    options = [value for value, _ in line if value[:1] == "-"]
    if name not in WRITERS \
            or name in ("sed", "perl") and not any(re.match(r"-\w*i|--in-place", o) for o in options) \
            or name in LISTS and any(LISTS[name].match(value) for value in [w[0] for w in line[:1]] + options):
        return []
    if name in ("curl", "wget"):
        return [w for before, w in zip([("", True)] + line, line) if SAVES.match(w[0]) or SAVES.fullmatch(before[0])]
    if name in ("cp", "ln", "install", "rsync") and not any(re.match(r"-\w*t|--t", o) for o in options) \
            and all(value[:1] != "-" for value, _ in line[-2:]):
        return line[-1:]
    return line


def told(word, known):
    """The path of this word by the variables `known`, or the temporary folder that holds it (`/tmp/run-$n.log`): one
    of nobody's checkouts but those made for a moment. ValueError otherwise, for a glob too: what it matches may be in
    a checkout nested there."""
    word = os.path.expanduser(word) if word[:2] == "~/" else word
    word = NAMED.sub(lambda m: known.get(m[1] or m[2], m[0]), MKTEMP.sub("/tmp/mktemp", word))
    path = re.split(r"[$`*?\[{]", word, maxsplit=1)[0]
    if path == word and os.path.isabs(path):
        return path
    if ".." not in word and path != word:
        roots = ("/tmp", "/var/folders", os.environ.get("TMPDIR") or "/tmp", os.path.expanduser("~/.cache"))
        folder = os.path.realpath(path.rpartition("/")[0]) if path[:1] == "/" else ""
        if any((folder + "/").startswith(os.path.realpath(root) + "/") for root in roots):
            return folder
    raise ValueError


def written(command):
    """The paths a command writes to, when it may write through a variable, a glob, a brace, an input or a search, or
    None when its text does not plainly tell one: the record is then in doubt. No shell is evaluated
    (claude-plugins#368): a variable is told only when the whole command gives it once, in a plain assignment outside
    any `if`, loop, function or subshell, a literal or `mktemp`'s answer, or when it is HOME or TMPDIR and is never
    given. A variable that is only read is no matter; what a program not in WRITERS writes is not seen."""
    found = written_plainly(command) if isinstance(command, str) and suspect(command) else []
    return found and [path for path, _ in found]


def copied(line):
    """The names that `cp`, `mv`, `ln` or `install` gives what it writes in the folder it ends with, or None when a
    source is no literal name. An option's value may be among them: who reads them looks for each in the folder."""
    if not line or os.path.basename(line[0][0]) not in ("cp", "mv", "ln", "install"):
        return None
    sources = [(value, literal) for value, literal in line[1:-1] if value[:1] != "-"]
    told = sources and all(literal for _, literal in sources)
    return frozenset(os.path.basename(value) for value, _ in sources) if told else None


def written_plainly(command):
    """`written` of any command, whether or not something in it hides a path: each path with the names of what is
    written there when it is a folder (`copied`), or None."""
    if len(command) > READ_AT_MOST:
        return None
    try:
        shell, known, paths = load("repo-checks.py"), {}, []
        text = shell["without_heredocs"](command)

        def given(name):  # how often the text says its name but to read it: an assignment, `read`, `for`, `unset`
            return len(re.findall(r"(?<![\w$-])(?<!\$\{)%s(?!\w)" % name, text))

        for name, value in (("HOME", os.path.expanduser("~")), ("TMPDIR", os.environ.get("TMPDIR") or "/tmp")):
            if not given(name):
                known[name] = value

        def read(text, nested, depth=0):
            if depth > 5:
                raise ValueError
            line, files, before = [], [], ""
            tokens = shell["tokens"](text) + [("op", ";"), ("op", ";")]
            for n, (kind, *token) in enumerate(tokens[:-1]):
                if kind == "inner":
                    read(token[0], True, depth + 1)
                elif kind != "op":
                    word, literal, *words = token
                    # a brace the text tells is each of its words
                    words = not literal and words and words[0] or ()
                    words = [(w, not set("$`*?[") & set(w)) for w in words]
                    (line if kind == "word" else files).extend(words or [(word, literal)])
                else:
                    nested = nested or token[0] in "()" or bool(line) and line[0][0] in NESTS
                    found = [] if line[:1] == [("[[", False)] else files
                    gives = []
                    while line and (line[0][0] in shell["LEADING"] or shell["ASSIGNMENT"].match(line[0][0])):
                        gives.append(line.pop(0)[0])
                    found = found + targets(line, shell, text != command)
                    for word, literal in found:
                        names = copied(line) if line and (word, literal) == found[-1] == line[-1] else None
                        paths.append((word if literal else told(word, known), names))
                    after = token[0] + (tokens[n + 1][1] if tokens[n + 1][0] == "op" else "")
                    plain = before[-1:] != "|" and (after[0] not in "|&" or after in ("||", "&&"))
                    if plain and not line and not nested:
                        for name, _, value in (one.partition("=") for one in gives):
                            value = "/tmp/mktemp" if MKTEMP.fullmatch(value) else \
                                os.path.expanduser(value) if name + "=~/" in text else value
                            if given(name) == 1 and not set(OPEN) & set(value):
                                known[name] = value
                    before = token[0] if line or gives or files else before + token[0]
                    line, files = [], []

        read(text, False)
        return [each for each in dict.fromkeys(paths) if each[0] and "\0" not in each[0]]
    except Exception:  # a path not told, or a command this reading fails on
        return None


def paths_named(cwd, command, more=()):
    """The cwd, each folder or path the command names and each of `more`, a relative one from the cwd and from each
    folder the command moves to; a word with no slash only when it is a checkout (`cp a.txt nested`), or may be the one
    the command makes."""
    makes = MAKES.search(command)
    bases, found, seen = [cwd], {cwd}, set()
    for moved, *word in [*DIRS.findall(command), *(("", w) for w in more)]:
        d = os.path.expanduser("".join(word))
        if (moved, d, len(bases)) in seen:
            continue
        seen.add((moved, d, len(bases)))
        for path in [os.path.join(base, d) for base in bases]:
            if moved or makes or "/" in d or os.path.lexists(os.path.join(path, ".git")):
                found.add(path)
            if moved[:1] in ("c", "p") and os.path.normpath(path) not in bases and os.path.isdir(path):
                bases.append(os.path.normpath(path))
    return sorted(found)


def made_here(paths, known):
    """The checkouts, none of `known`, that hold one of `paths` after the call but did not before: it made them. One
    whose status is empty and whose reflog tells no commit made there holds nothing of the session: left out."""
    found = []
    for top in {checkout_top(path) for path in paths} - {None, *known}:
        now = state(top)
        try:
            moves = moves_of(top, "HEAD", None) if now and now[2] else None
        except (OSError, ValueError, subprocess.SubprocessError):
            moves = None
        # in `known`: the same one, by another spelling
        if not (now and now[0] in known) and (not moves or any(COMMITS.match(message) for _, _, message in moves)):
            found.append(now[0] if now else top)
    return found


def judged(states, top):
    """Whether the call made the checkout `top` at a path it named: `made_here` has told whether it wrote in it."""
    return top is not None and os.path.realpath(top) in {checkout_top(path) for path, was in states.items() if not was}


def settle_pending(sid, until):
    """The calls whose post has not come (yet), settled: what moved since is changed, all of it once `until` is past."""
    try:
        pending = os.listdir(calls(sid))
    except OSError:
        pending = []
    for name in filter(ID.fullmatch, pending):
        path = os.path.join(calls(sid), name)
        # never written back (its post may remove it meanwhile): what moved is recorded, so not compared again
        if settle(sid, path, until)[1] == {}:
            try:
                os.remove(path)
            except OSError:
                pass


def calls(sid):
    return os.path.join(data(), "own", sid + ".calls")


def pre(hook, sid):
    tool_use = hook.get("tool_use_id")
    cwd = hook.get("cwd")
    tool_input = hook.get("tool_input") if isinstance(hook.get("tool_input"), dict) else {}
    if not (isinstance(cwd, str) and os.path.isabs(cwd)):
        return
    command = tool_input.get("command") if isinstance(tool_input.get("command"), str) else ""
    goes_on = tool_input.get("run_in_background") is True or hook.get("tool_name") == "Monitor"
    # no hook runs when a background call ends: a checkout it makes would not be seen
    paths = None if UNSEEN_DIR.search(command) or goes_on and MAKES.search(command) else written(command)
    if paths is None:
        mark(sid, [UNSEEN])  # first: whatever stops the rest leaves the doubt
    committing(hook, sid)
    _, done = recorded(sid)
    states, named = {}, paths_named(cwd, command, paths or ())
    for top in dict.fromkeys(filter(None, map(checkout_top, named))):
        if top in done:
            continue
        found = state(top)
        if found is None:
            mark(sid, [top])  # a git error in a checkout: changed
            continue
        if found[0] not in done:
            states[found[0]] = found[1]
    if goes_on:
        # it goes on after the call: whatever it touches is changed
        mark(sid, list(states))
        states = {}
    if not (isinstance(tool_use, str) and ID.fullmatch(tool_use)):
        mark(sid, list(states))
        return
    # with no state: the paths whose checkout the call may make (`made_here`)
    made = {} if goes_on else {path: None for path in named if MAKES.search(command) or not os.path.lexists(path)}
    if not write(os.path.join("own", sid + ".calls"), tool_use, json.dumps({**made, **states})):
        mark(sid, list(states))


def settle(sid, path, until=None):
    """Compares a call's kept states with now, but for checkouts recorded already, and appends what moved (all of it
    once `until` is past), and the checkouts it made and wrote in; (the kept states, those that did not move), or
    (None, None) when lost."""
    try:
        with open(path, encoding="utf-8", errors="surrogateescape") as f:
            states = json.load(f)
    except (OSError, ValueError):
        return None, None
    if not isinstance(states, dict):
        states = {}
    done = recorded(sid)[1]
    made = made_here([path for path, was in states.items() if not was], done | {top for top in states if states[top]})
    still = {top: was for top, was in states.items() if not was or top not in done
             and not (until is not None and time.monotonic() >= until) and (state(top) or (None, None))[1] == was}
    mark(sid, [*made, *(top for top in states if top not in still and top not in done)])
    return states, still


def commit_file(sid, tool_use):
    """Where a commit's HEAD from before it is kept until its post: no name of a call's states (ID)."""
    return os.path.join(calls(sid), tool_use + ".commit")


def note(tool_use, outcome):
    """One line of checks/report.log on the branch of a call's commit: nobody sees what an async hook prints."""
    load("repo-checks.py")["log"]("the branch of the commit of %s: %s" % (tool_use, outcome))


def committing(hook, sid):
    """Before a `git commit` whose folder can be read (repo-checks.py's reading of a command line): "<HEAD> <path>" of
    each checkout it commits in, for `committed`. "not told yet" is logged first, and only Ergana's answer logs "told":
    whatever ends the hooks in between leaves that line. A commit in the background is left out on purpose: no hook
    runs when it ends."""
    tool_use, tool_input = hook.get("tool_use_id"), hook.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not (hook.get("tool_name") == "Bash" and isinstance(command, str) and "commit" in command
            and isinstance(tool_use, str) and ID.fullmatch(tool_use)) or tool_input.get("run_in_background") is True:
        return
    folders = {one["folder"] for one in load("repo-checks.py")["commits"](command, hook.get("cwd"))}
    if folders:
        note(tool_use, "not told yet, in %s" % sorted(map(str, folders)))
    tops = {top_of(folder) for folder in folders if folder and os.path.isdir(folder)}
    heads = [(head_of(top), top) for top in sorted(filter(None, tops)) if "\n" not in top]
    if any(head for head, _ in heads):
        write(os.path.join("own", sid + ".calls"), tool_use + ".commit",
              "\n".join("%s %s" % (head[0], top) for head, top in heads if head))


def committed(hook, sid):
    """After it: the HEAD it made, when HEAD moved and git's answer names that commit ("[branch 1a2b3c4] ..."), or when
    the call succeeded and the commit was quiet, piped or redirected, so that nothing names it: another session's
    commit meanwhile is not this one's. Any doubt keeps nothing. The (checkout, HEAD) of each it kept."""
    tool_use, made_now = hook.get("tool_use_id"), []
    if not (isinstance(tool_use, str) and ID.fullmatch(tool_use)):
        return made_now
    before = kept("own", sid + ".calls", tool_use + ".commit")
    if not before:
        return made_now
    try:
        os.remove(commit_file(sid, tool_use))
    except OSError:
        return made_now
    command = (hook.get("tool_input") or {}).get("command")
    silent = hook.get("hook_event_name") != "PostToolUseFailure" and isinstance(command, str) \
        and SILENT.search(load("review-gate.py")["QUOTED"].sub(
            "Q", load("repo-checks.py")["without_heredocs"](command))) is not None
    said = json.dumps([hook.get("tool_response"), hook.get("error")])  # `error`: a failed call's output
    for was, _, top in (line.partition(" ") for line in before.split("\n")):
        now = head_of(top)
        if now is not None and now[0] != was and (silent or re.search(r"\[[^\]]* %s[0-9a-f]*\]" % now[0][:7], said)):
            mark(sid, [top, "+%s %s" % (now[0], top)])
            made_now.append((top, now[0]))
        elif now is not None:  # on purpose, no failure
            note(tool_use, "nothing to tell, no new commit known to be this call's in %r" % top)
    return made_now


def tell_branch(hook, top, sha):
    """Tells Ergana the branch the commit `sha` was made on (before_edit, `shell` "committed"), as git says it once the
    command ended. HEAD's reflog, read after the branch, must have that commit as its last move. The outcome, for the
    log: "told" only when Ergana answered; "nothing to tell" is on purpose, no failure (the line left the branch since,
    a detached HEAD, no reflog, or a checkout of another workspace than the session's folder, whose token the call
    has)."""
    scope, auth, until = load("ergana-hook.py"), load("ergana-auth.py"), time.monotonic() + GIT_SECONDS
    try:
        found, moves = scope["checkout_of"](top, until), moves_of(top, "HEAD", until)
        if found is None or moves is None:
            return "not told, git did not say"
        if not (found[1] and found[2] and moves and moves[0][1] == sha and moves[0][2].startswith("commit")):
            return "nothing to tell, git names no branch or no origin for it"
        workspace = auth["workspace_of"](top)
        if workspace is None or workspace != auth["workspace_of"](os.environ.get("CLAUDE_PROJECT_DIR") or hook["cwd"]):
            return "nothing to tell, no workspace or not the session's"
        said = {key: hook.get(key) for key in ("session_id", "cwd", "agent_type", "agent_id")}
        r = subprocess.run([sys.executable, "-I", os.path.join(HERE, "ergana-hook.py"), "before_edit", "5",
                            "shell=committed", *("%s=.%s" % (k, k) for k in ("agent_type", "agent_id", "branch", "repo"))],
                           input=json.dumps(dict(said, branch=found[1], repo=found[2])), capture_output=True, text=True,
                           timeout=6)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError, auth["Fail"]) as error:
        return "not told, %s" % type(error).__name__
    if r.returncode == 0 and r.stdout.strip():  # Ergana's answer: a hook that sent nothing prints nothing
        return "told, " + found[1]
    return "not told, " + (r.stderr.strip() or "nothing was sent: no sign-in, or it could not be renewed in time")


def post(hook, sid):
    tool = hook.get("tool_name")
    tool_input = hook.get("tool_input") if isinstance(hook.get("tool_input"), dict) else {}
    cwd = hook.get("cwd")
    if tool in EDITS:
        path = tool_input.get("file_path") or tool_input.get("notebook_path")
        if isinstance(path, str) and path:
            base = cwd if isinstance(cwd, str) and os.path.isabs(cwd) else "/"
            mark(sid, [top_of(os.path.join(base, path))])
        return
    commits = committed(hook, sid)
    tool_use = hook.get("tool_use_id")
    path = os.path.join(calls(sid), tool_use) if isinstance(tool_use, str) and ID.fullmatch(tool_use) else None
    states = settle(sid, path)[0] if path else None
    if isinstance(cwd, str) and os.path.isabs(cwd):
        # its state from before is lost, or the call moved the shell to a checkout pre did not see: changed
        top = top_of(cwd)
        if states is None or (not states.get(top) and top not in recorded(sid)[1] and not judged(states, top)):
            mark(sid, [top])
    if path is None:
        return
    try:
        os.remove(path)
    except OSError:
        pass
    for top, sha in commits:  # last: a slow answer costs the record nothing
        note(tool_use, "%s (%s in %r)" % (tell_branch(hook, top, sha), sha[:12], top))


def start(hook, sid):
    if hook.get("source") not in ("startup", "clear"):
        return  # a resumed session keeps its record, or has none from its start
    own = os.path.join(data(), "own")
    try:
        os.makedirs(own, mode=0o700, exist_ok=True)
        now = time.time()
        for name in os.listdir(own):
            full = os.path.join(own, name)
            if name.endswith(".calls"):
                for call in os.listdir(full):
                    if now - os.lstat(os.path.join(full, call)).st_mtime > KEEP_CALLS:
                        os.remove(os.path.join(full, call))
                if now - os.lstat(full).st_mtime > KEEP_CALLS and not os.listdir(full):
                    os.rmdir(full)
            elif now - os.lstat(full).st_mtime > KEEP_RECORDS:
                os.remove(full)
        fd = os.open(record_path(sid), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write("complete\n")
    except OSError:
        pass
    cwd = hook.get("cwd")
    if isinstance(cwd, str) and os.path.isabs(cwd):
        head = head_of(cwd)
        if head is not None:
            write("own", sid + ".head", "\n".join([head[0], *sorted(head[1])]))
        ask_later(sid, cwd)


def ask_later(sid, cwd):
    """Asks Ergana's tool list in the background (server-fields.py keeps its answer), the hook never waiting."""
    try:
        subprocess.Popen([sys.executable, "-I", os.path.join(HERE, "server-fields.py"), sid, cwd],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    except OSError:
        pass


def takes(tool, sid, cwd):
    """Whether the kept answer of Ergana's tool list says `tool` takes `checkouts`; none kept: ask it in the
    background for the next call, and send none now."""
    if not (data() and isinstance(sid, str) and ID.fullmatch(sid) and isinstance(cwd, str)):
        return False
    answers = load("server-fields.py")
    kept = answers["read_cache"](answers["cache_path"](data()), time.time())
    if kept is None:
        ask_later(sid, cwd)
    return "checkouts" in ((kept or {}).get(tool) or [])


def checkouts(sid, cwd, until, checkout_of, fingerprints, fingerprint=None):
    """The list for Ergana (`checkout_of` and `fingerprints` are ergana-hook.py's), or None outside a checkout."""
    own = checkout_of(cwd, max(until, time.monotonic() + 1))
    if own is None:
        return None
    settle_pending(sid, until - 1)
    complete, done = recorded(sid)
    # the one the last stop was refused for comes first of the others: it is the one Ergana then names
    asked = kept("due", sid + ".stop")
    tops = [own[0]] + sorted((t for t in done if t != own[0]), key=lambda t: (t != asked, t))
    listed = []
    for top in tops:
        found = own if top == own[0] else checkout_of(top, max(until, time.monotonic() + 1))
        if found is None or found[0] != top:
            continue
        _, branch, origin, _ = found
        entry = {}
        if branch and re.fullmatch(r"[A-Za-z0-9._/+@-]{1,255}", branch):
            entry["branch"] = branch
        if origin and len(origin) <= 500 and re.fullmatch(r"[A-Za-z0-9._/:@+~%-]+", origin):
            entry["repo"] = origin
        given = fingerprint if top == own[0] else None
        if top in done or not complete or given:
            entry["fingerprint"], entry["empty"] = fingerprints(top, until, given)
        if top in done:
            entry["changed"] = not untouched(sid, top, entry.get("fingerprint"), until)
        elif complete or (top == own[0] and as_started(sid, top, entry.get("fingerprint"), until)):
            entry["changed"] = False
        listed.append(entry)
    return listed


def key_of(top):
    """The name of the checkout's files in the plugin's data (fingerprint.sh --key), or None."""
    try:
        r = subprocess.run(["/bin/sh", os.path.join(HERE, "fingerprint.sh"), "--key", top], capture_output=True,
                           text=True, timeout=GIT_SECONDS)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip().isdigit() else None


def unjudged(sid, own, until, hook, landing=False):
    """The other worktrees of the repository of `own` (checkout_of's answer) whose work may still need its check
    (server#3737), this session's latest commit first: {top, key, sha, pushed, state, entry}, `entry` as `checkouts`
    lists it. Any doubt leaves one out. Each: this session committed in it and its HEAD holds that commit, whoever
    else works there; it is on a branch of its own; it holds something to check. Another repository, or another clone of
    this one, is never read: neither its work nor its git config (fsmonitor, filters) is this session's folder's.
    `state`: "checked" (a check of this very state was sent or cleared), "asked" (a stop was refused for it, or a check
    begun) or "". `landing`, for a stop: only those pushed, without which nothing lands, LOOKED_AT at most, those
    never asked about then the least recently asked first, and none left alone since less than LATER_SECONDS (`leave`).
    `hook` is ergana-hook.py's names."""
    from concurrent.futures import ThreadPoolExecutor  # here only: 13 ms, and `pre` runs before every command

    commits = {top: sha for top, sha in made(sid).items()
               if top != own[0] and not (landing and kept_lately(sid, top, sha))}
    common = common_dir(own[0], until, hook)
    if not commits or common is None:
        return []

    def each(look, items):
        def safe(item):
            try:
                return look(item)
            except ValueError:  # a name git gives that is not text
                return None
        return [found for found in pool.map(safe, items) if found]

    with ThreadPoolExecutor(8) as pool:
        near = each(lambda item: worktree_of(item, common, until, hook, landing), commits.items())
        if landing:
            near = sorted(near, key=lambda found: left_at(sid, found["top"]))[:LOOKED_AT]
        return each(lambda found: with_state(sid, found, until, hook), near)


def common_dir(top, until, hook):
    """The folder a repository's worktrees share, their config in it; None when unknown, or for a worktree with a config
    of its own."""
    out = hook["git"](top, ["rev-parse", "--git-common-dir", "--git-path", "config.worktree"], until)
    lines = (out or "").split("\n")
    if len(lines) != 2 or os.path.lexists(os.path.join(top, lines[1])):
        return None
    return os.path.realpath(os.path.join(top, lines[0]))


def worktree_of(item, common, until, hook, landing):
    """`unjudged`'s cheap half: a few git reads, none of a file."""
    top, sha = item
    git = hook["git"]
    if not os.path.isdir(top) or common_dir(top, until, hook) != common:
        return None
    found = hook["checkout_of"](top, until)
    if found is None or found[0] != top:
        return None
    _, branch, origin, _ = found
    if not (branch and re.fullmatch(r"[A-Za-z0-9._/+@-]{1,255}", branch)
            and origin and len(origin) <= 500 and re.fullmatch(r"[A-Za-z0-9._/:@+~%-]+", origin)):
        return None
    pushed = git(top, ["rev-parse", "--verify", "-q", "refs/remotes/origin/" + branch], until) is not None
    if landing and not pushed:
        return None
    if git(top, ["rev-parse", "--abbrev-ref", "origin/HEAD"], until) in (None, "origin/" + branch):
        return None
    if git(top, ["merge-base", "--is-ancestor", sha, "HEAD"], until) is None:
        return None
    return {"top": top, "sha": sha, "pushed": pushed, "entry": {"branch": branch, "repo": origin}}


def with_state(sid, found, until, hook):
    """`unjudged`'s other half: what the worktree holds, and whether it was checked or asked about."""
    fingerprint, empty = hook["fingerprints"](found["top"], until)
    key = key_of(found["top"])
    if fingerprint == "unknown" or key is None:
        return None
    if empty:
        leave(sid, found)
        return None
    name = "%s.%s" % (sid, key)
    state = "checked" if fingerprint in (kept("cleared", name), kept("sent", name + ".record_check")) else \
        "asked" if fingerprint in (kept("refused", name), kept("sent", name + ".begin_check")) else ""
    entry = dict(found["entry"], fingerprint=fingerprint, empty=False, changed=True)
    return dict(found, key=key, state=state, entry=entry)


def later_name(sid, top):
    return "%s.%s.later" % (sid, hashlib.sha256(top.encode("utf-8", "surrogateescape")).hexdigest()[:16])


def leave(sid, found, alone=True):
    """Nothing to check in this worktree, or checked or refused already: the next stops look at others, until
    LATER_SECONDS pass or this session commits there again. Not `alone`: Ergana said it is not due, which a pull request
    marked ready changes with no commit, so it is asked about again, after those asked about longer ago."""
    write("due", later_name(sid, found["top"]), found["sha"] if alone else "asked")


def left_at(sid, top):
    """When `leave` was last said of this worktree; 0 for never."""
    try:
        return os.stat(os.path.join(data(), "due", later_name(sid, top))).st_mtime
    except OSError:
        return 0


def kept_lately(sid, top, sha):
    return 0 <= time.time() - left_at(sid, top) < LATER_SECONDS and kept("due", later_name(sid, top)) == sha


def refuse(sid, found):
    """Keeps that a stop is refused for this checkout at this state, so it never is again (DR-0319.D1); False when it
    cannot be kept: the stop then goes through."""
    return write("due", sid + ".stop", found["top"]) and \
        write("refused", "%s.%s" % (sid, found["key"]), found["entry"]["fingerprint"])


def has_work(sid, top, hook):
    """Whether a check of this checkout could show work of this session: it holds something to check, and this session
    committed there what origin's default branch does not have yet, or changed it since its start. Files left there from
    before are not its work (server#3737: a main folder's old untracked files were judged in place of the worktree that
    landed). Any doubt says yes. Each reading has its own time: a slow one never hides what another said."""
    def until():
        return time.monotonic() + 5
    if hook["fingerprints"](top, until(), "unread")[1]:
        return False
    sha = made(sid).get(top)
    if sha:
        ahead = hook["git"](top, ["rev-list", "HEAD", "--not", "origin/HEAD"], until())
        if ahead is None or sha in ahead.split("\n"):
            return True
    settle_pending(sid, until())
    complete, done = recorded(sid)
    if complete and top not in done:
        return False
    if kept("own", sid).split("\n")[0] != "complete":
        return True  # resumed with no record: its start may have been kept after its first work
    fingerprint = hook["fingerprints"](top, until())[0]
    return fingerprint != kept("start", sid) and not as_started(sid, top, fingerprint, until())


def one_unjudged(sid, cwd):
    """The checkout a check started from one with none of this session's work is for: the one the last stop was refused
    for, else the only one left to check, those pushed first. None when there is none, or no telling which."""
    hook = load("ergana-hook.py")
    own = hook["checkout_of"](cwd, time.monotonic() + 5)
    if own is None or not takes("begin_check", sid, cwd) or has_work(sid, own[0], hook):
        return None
    until = time.monotonic() + 5
    left = [found for found in unjudged(sid, own, until, hook) if found["state"] != "checked"]
    if time.monotonic() >= until:
        return None  # some were not read
    asked = kept("due", sid + ".stop")
    for some in ([f for f in left if f["top"] == asked], [f for f in left if f["pushed"]], left):
        if some:
            return some[0]["top"] if len(some) == 1 else None
    return None


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if not data():
        return 0
    if mode == "list":
        tool, sid, cwd = (sys.argv[2:5] + ["", "", ""])[:3]
        given = sys.argv[5] if len(sys.argv) > 5 and re.fullmatch(r"[0-9a-f]{64}", sys.argv[5]) else None
        if not (ID.fullmatch(sid) and os.path.isabs(cwd) and takes(tool, sid, cwd)):
            return 0
        scope = load("ergana-hook.py")
        found = checkouts(sid, cwd, time.monotonic() + 4, scope["checkout_of"], scope["fingerprints"], given)
        if found is not None:
            sys.stdout.write(json.dumps(found, separators=(",", ":")))
        return 0
    if mode == "unjudged":
        sid, cwd = (sys.argv[2:4] + ["", ""])[:2]
        top = one_unjudged(sid, cwd) if ID.fullmatch(sid) and os.path.isabs(cwd) else None
        if top:
            sys.stdout.buffer.write(top.encode("utf-8", "surrogateescape") + b"\n")
        return 0
    if mode == "as-started":
        sid, cwd, fingerprint, seconds = (sys.argv[2:6] + [""] * 4)[:4]
        if ID.fullmatch(sid) and os.path.isabs(cwd) and re.fullmatch(r"[0-9]{1,2}", seconds) \
                and as_started(sid, cwd, fingerprint, time.monotonic() + int(seconds)):
            print("yes")
        return 0
    try:
        hook = json.load(sys.stdin)
    except ValueError:
        return 0
    sid = hook.get("session_id") if isinstance(hook, dict) else None
    if not (isinstance(sid, str) and ID.fullmatch(sid)) or hook.get("agent_type") == "ergana:check":
        return 0
    {"start": start, "pre": pre, "post": post}.get(mode, lambda *_: None)(hook, sid)
    return 0


if __name__ == "__main__":
    sys.exit(main())
