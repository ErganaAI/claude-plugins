#!/usr/bin/env python3
"""The checkouts this session's own tool calls changed, for the done gate's `checkouts` list (L2, DR-0319.D1).

    own-work.py start | pre | post                      (hooks, run as python3 -I, the hook input on stdin)
    own-work.py list <tool> <session id> <cwd> [fingerprint]          prints the list, or nothing
    own-work.py unjudged <session id> <cwd>             prints the one other checkout left to check, or nothing

`start` (SessionStart startup|clear) begins the session's record, data/own/<session id>, with the line "complete": the
record holds every call from the start. A session without it (resumed from before the plugin had it) sends no
`changed`, which Ergana counts as changed. `pre` (PreToolUse Bash) keeps the state of each checkout the command
names (its cwd, a plain or quoted `cd X`, `pushd X` or `-C X`, any word with a slash) in
data/own/<session id>.calls/<tool use id>; `post` (PostToolUse and PostToolUseFailure Bash) compares and appends each
checkout whose state moved to the record. A Bash in the background (or a Monitor), a state lost, a git error, a call
that left the shell in a checkout pre did not see, or a pre whose post never came with the checkout changed since:
changed (Q256: silence never proves nothing
changed). A folder no reading can tell (`cd $W`) makes the record claim no checkout unchanged but the cwd's when its
fingerprint is the one kept at the session's start (start/<session id>), and one its start did
not write begins "partial". A checkout a call was seen changing (its state moved across the call, or an edit) is also
kept as "+<path>": the others are only counted as changed for want of proof. An edit tool's post (Edit, Write, MultiEdit, NotebookEdit) appends its file's checkout.
The check agent's own calls (agent_type ergana:check) are never recorded.

A checkout's state is the sha256 of its `git status --porcelain=v2` (untracked files included), each listed path's
size and modification time, and the commits of HEAD not on origin/HEAD (HEAD itself without one): a fetch or a pull of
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

`unjudged` (and ergana-hook.py, for a stop in a clean checkout, server#3737) looks at the other checkouts a call was
seen changing: see `unjudged`'s own words. Python 3.9, standard library only.
"""
import hashlib
import json
import os
import re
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
UNSEEN_DIR = re.compile(r"""(?:^|[\s;&|("'])(?:cd|pushd|-C)\s+[^\s;&|()]*[$`]""")
UNSEEN = "?"
#: No program a checkout's own config names (fsmonitor; filters: state) runs from these reads, before the call is
#: approved; --no-optional-locks: no index written, so no hook; no partial clone's fetch of a missing object (its
#: remote's sshCommand or helper): GIT_NO_LAZY_FETCH (git 2.44), and GIT_ALLOW_PROTOCOL, over every protocol.* key.
GIT = ["git", "-c", "core.fsmonitor=false", "--no-optional-locks"]
FILTERS = r"^filter\..*\.(clean|process)$"
#: Path fields per porcelain v2 record kind, before its path (--no-renames: no second path).
FIELDS = {"1": 8, "2": 9, "u": 10, "?": 1}
GIT_SECONDS = 3
#: What git's reflog of a checkout's HEAD says of a commit made there, never of one only checked out or pulled.
MADE_HERE = "^(commit|cherry-pick|revert|rebase|am)[ :(]"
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
    """(top level, state) of the checkout holding `folder`, or None: outside one, or a git error."""
    base = GIT + ["-C", folder]
    run = [base + ["config", "--name-only", "--get-regexp", FILTERS], base + ["rev-parse", "--show-toplevel", "HEAD"],
           base + ["rev-list", "HEAD", "--not", "origin/HEAD"], base + ["ls-files", "--stage", "-z"]]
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
    digest = hashlib.sha256(outs[4] + b"\0\0" + ahead)
    for entry in outs[4].split(b"\0"):
        path = entry.split(b" ", FIELDS.get(entry[:1].decode("latin-1"), 0))[-1] if entry[:1] != b"#" else b""
        if not path:
            continue
        try:
            st = os.lstat(os.path.join(top.encode("utf-8", "surrogateescape"), path))
            digest.update(b"%d %d\0" % (st.st_size, st.st_mtime_ns))
        except OSError:
            digest.update(b"-\0")
    # each submodule (a gitlink of the index, in .gitmodules or not) checked out here, read as its own: its dirty files
    subs = [e.partition(b"\t")[2] for e in outs[3].split(b"\0") if e.startswith(b"160000 ")]
    for sub in subs:
        folder = os.path.realpath(os.path.join(top, sub.decode("utf-8", "surrogateescape")))
        if folder.startswith(top + os.sep) and checkout_top(folder) == folder:
            found = state(folder)
            if found is None:
                return None
            digest.update(found[1].encode() + b"\0")
    return top, digest.hexdigest()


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


def mark(sid, tops, seen=False):
    """Appends each checkout to the session's record (one write, O_APPEND: concurrent hooks never mix lines);
    a record its start did not write begins "partial". `seen`: a call was seen changing them."""
    tops = [t for t in tops if t and "\n" not in t]
    if not tops:
        return
    lines = "".join(t + "\n" + ("+" + t + "\n" if seen else "") for t in tops)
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


def recorded(sid):
    """(whether the record began at the session's start and read every folder, the checkouts it names)."""
    lines = kept("own", sid).split("\n")
    return lines[0] == "complete" and UNSEEN not in lines, {t for t in lines[1:] if t.startswith("/")}


def seen_changed(sid):
    """The checkouts a call of this session was seen changing."""
    return {t[1:] for t in kept("own", sid).split("\n") if t.startswith("+/")}


def as_started(sid, fingerprint):
    """Whether the cwd's checkout is as the session's start left it, for a record that began there but could not read
    a command's folder (server#3270): the fingerprint hashes the checkout's path, so another checkout's never matches."""
    return kept("own", sid).split("\n")[0] == "complete" and re.fullmatch(r"[0-9a-f]{64}", fingerprint or "") is not None \
        and kept("start", sid) == fingerprint


def checkouts_named(cwd, command):
    """The checkout of the cwd and of each folder or path the command names; a path that does not exist (`cd -`, a
    file the command makes) is its nearest folder's."""
    found = {cwd}
    for moved, *word in DIRS.findall(command if isinstance(command, str) else ""):
        d = os.path.expanduser("".join(word))
        if moved or "/" in d:
            found.add(d if os.path.isabs(d) else os.path.join(cwd, d))
    return list(dict.fromkeys(filter(None, map(checkout_top, sorted(found)))))


def calls(sid):
    return os.path.join(data(), "own", sid + ".calls")


def pre(hook, sid):
    tool_use = hook.get("tool_use_id")
    cwd = hook.get("cwd")
    tool_input = hook.get("tool_input") if isinstance(hook.get("tool_input"), dict) else {}
    if not (isinstance(cwd, str) and os.path.isabs(cwd)):
        return
    if UNSEEN_DIR.search(tool_input.get("command") if isinstance(tool_input.get("command"), str) else ""):
        mark(sid, [UNSEEN])
    done = seen_changed(sid)  # one only counted as changed is still compared, to see whether a call changes it
    states = {}
    for top in checkouts_named(cwd, tool_input.get("command")):
        if top in done:
            continue
        found = state(top)
        if found is None:
            mark(sid, [top])  # a git error in a checkout: changed
            continue
        if found[0] not in done:
            states[found[0]] = found[1]
    if tool_input.get("run_in_background") is True or hook.get("tool_name") == "Monitor":
        # it goes on after the call: whatever it touches is changed
        mark(sid, [t for t in states if t not in recorded(sid)[1]])
        states = {}
    if not (isinstance(tool_use, str) and ID.fullmatch(tool_use)):
        mark(sid, list(states))
        return
    try:
        os.makedirs(calls(sid), mode=0o700, exist_ok=True)
        fd = os.open(os.path.join(calls(sid), tool_use), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape") as f:
            json.dump(states, f)
    except OSError:
        mark(sid, list(states))


def settle(sid, path, until=None):
    """Compares a call's kept states with now, but for checkouts recorded already, and appends what moved (all of it
    once `until` is past); (the kept states, those that did not move), or (None, None) when lost."""
    try:
        with open(path, encoding="utf-8", errors="surrogateescape") as f:
            states = json.load(f)
    except (OSError, ValueError):
        return None, None
    if not isinstance(states, dict):
        states = {}
    done, named = seen_changed(sid), recorded(sid)[1]
    now = {top: state(top) for top in states if top not in done
           and not (until is not None and time.monotonic() >= until)}
    still = {top: states[top] for top, found in now.items() if found and found[1] == states[top]}
    mark(sid, [top for top, found in now.items() if found and top not in still], seen=True)
    mark(sid, [top for top in states if not now.get(top) and top not in done and top not in named])
    return states, still


def post(hook, sid):
    tool = hook.get("tool_name")
    tool_input = hook.get("tool_input") if isinstance(hook.get("tool_input"), dict) else {}
    cwd = hook.get("cwd")
    if tool in EDITS:
        path = tool_input.get("file_path") or tool_input.get("notebook_path")
        if isinstance(path, str) and path:
            base = cwd if isinstance(cwd, str) and os.path.isabs(cwd) else "/"
            mark(sid, [top_of(os.path.join(base, path))], seen=True)
        return
    tool_use = hook.get("tool_use_id")
    path = os.path.join(calls(sid), tool_use) if isinstance(tool_use, str) and ID.fullmatch(tool_use) else None
    states = settle(sid, path)[0] if path else None
    if isinstance(cwd, str) and os.path.isabs(cwd):
        # its state from before is lost, or the call moved the shell to a checkout pre did not see: changed
        top = top_of(cwd)
        if states is None or (top not in states and top not in recorded(sid)[1]):
            mark(sid, [top])
    if path is None:
        return
    try:
        os.remove(path)
    except OSError:
        pass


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
    kept = load("server-fields.py")["read_cache"](os.path.join(data(), "server-fields.json"), time.time())
    if kept is None:
        ask_later(sid, cwd)
    return "checkouts" in ((kept or {}).get(tool) or [])


def checkouts(sid, cwd, until, checkout_of, fingerprints, fingerprint=None):
    """The list for Ergana (`checkout_of` and `fingerprints` are ergana-hook.py's), or None outside a checkout."""
    own = checkout_of(cwd, max(until, time.monotonic() + 1))
    if own is None:
        return None
    try:
        pending = os.listdir(calls(sid))
    except OSError:
        pending = []
    for name in filter(ID.fullmatch, pending):  # a call whose post has not come (yet): what moved since is changed
        path = os.path.join(calls(sid), name)
        # never written back (its post may remove it meanwhile): what moved is recorded, so not compared again
        if settle(sid, path, until - 1)[1] == {}:
            try:
                os.remove(path)
            except OSError:
                pass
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
            entry["changed"] = True
        elif complete or (top == own[0] and as_started(sid, entry.get("fingerprint"))):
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
    """The checkouts other than `own` (a top level) whose work may still need its check (server#3737):
    {top, key, pushed, asked, entry}, `entry` as `checkouts` lists it. Any doubt leaves one out. Each: a call of this
    session was seen changing it, it still exists, on a branch of its own, with a commit made in it, something to
    check, and no check sent nor cleared at this state. `pushed`: its branch is on origin, without which nothing of
    it lands (`landing`: only those); `asked`: a stop was already refused, or a check begun, for this state. `hook` is
    ergana-hook.py's names. Read at once, as each takes git and fingerprint.sh several runs."""
    def look(top):
        try:
            return left_to_check(sid, top, until, hook, landing)
        except ValueError:  # a name git gives that is not text
            return None

    tops = sorted(seen_changed(sid) - {own})
    if not tops:
        return []
    from concurrent.futures import ThreadPoolExecutor  # here only: 13 ms, and `pre` runs before every command

    with ThreadPoolExecutor(8) as pool:
        return [found for found in pool.map(look, tops) if found]


def left_to_check(sid, top, until, hook, landing):
    """One checkout of `unjudged`, or None."""
    found = hook["checkout_of"](top, until) if os.path.isdir(top) else None
    if found is None or found[0] != top:
        return None
    _, branch, origin, _ = found
    if not (branch and re.fullmatch(r"[A-Za-z0-9._/+@-]{1,255}", branch)
            and origin and len(origin) <= 500 and re.fullmatch(r"[A-Za-z0-9._/:@+~%-]+", origin)):
        return None
    git = hook["git"]
    pushed = git(top, ["rev-parse", "--verify", "-q", "refs/remotes/origin/" + branch], until) is not None
    if landing and not pushed:
        return None
    if git(top, ["rev-parse", "--abbrev-ref", "origin/HEAD"], until) in (None, "origin/" + branch):
        return None
    if not git(top, ["log", "-g", "-1", "--no-show-signature", "--format=%h", "-E", "--grep-reflog=" + MADE_HERE,
                     "HEAD", "--"], until):
        return None
    fingerprint, empty = hook["fingerprints"](top, until)
    key = key_of(top)
    name = "%s.%s" % (sid, key)
    if empty or key is None or fingerprint in ("unknown", kept("cleared", name), kept("sent", name + ".record_check")):
        return None
    return {"top": top, "key": key, "pushed": pushed,
            "asked": fingerprint in (kept("refused", name), kept("sent", name + ".begin_check")),
            "entry": {"branch": branch, "repo": origin, "fingerprint": fingerprint, "empty": False, "changed": True}}


def refuse(sid, found):
    """Keeps that a stop is refused for this checkout at this state, so it never is again (DR-0319.D1); False when it
    cannot be kept: the stop then goes through."""
    try:
        for folder, name, line in (("due", sid + ".stop", found["top"]),
                                   ("refused", "%s.%s" % (sid, found["key"]), found["entry"]["fingerprint"])):
            os.makedirs(os.path.join(data(), folder), mode=0o700, exist_ok=True)
            fd = os.open(os.path.join(data(), folder, name), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape") as f:
                f.write(line + "\n")
    except OSError:
        return False
    return True


def one_unjudged(sid, cwd):
    """The checkout a check started from a clean one is for: the one the last stop was refused for, else the only one
    left to check, those pushed first. None when there is none, or no telling which."""
    until = time.monotonic() + 5
    hook = load("ergana-hook.py")
    own = hook["checkout_of"](cwd, until)
    if own is None or not seen_changed(sid) - {own[0]} or not takes("begin_check", sid, cwd):
        return None
    left = unjudged(sid, own[0], until, hook)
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
