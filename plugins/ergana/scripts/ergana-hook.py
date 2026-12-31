#!/usr/bin/env python3
"""One hook's call to Ergana, with headers taken fresh at that moment (DR-0059.D1).

    ergana-hook.py <tool> <timeout seconds> [key=value ...]     (run as python3 -I, the hook input on stdin)

An mcp_tool hook sends the headers the MCP connection got at its start, so a token renewed or rotated since
is not in them. A command hook runs workspace-headers.sh on each call (which renews the token under its
lock), then POSTs one tools/call to Ergana's /mcp (stateless, JSON answers, no initialize) and prints the
tool's text on stdout exactly as a command hook's output, so deny decisions, additionalContext and the Stop
block behave as before.

A value `@transcript` (StopFailure's quota_resets_at) is the usage limit's reset time, an integer read from the
tail of the input's transcript_path (the last rate_limit line's apiErrorParams.rate_limit_info.resetsAt, else
quotaLimits.resetsAt); without one in the future nothing is sent (exit 0): only that number leaves the machine.

A value starting with `.` is a dotted path into the hook input (a missing one is left out); any other value
is a literal. A key starting with `?` is a condition, not a field: `?tool_response.task_type=local_agent` sends
nothing (exit 0) unless that dotted path of the input holds exactly that string. session_id comes from the input (none: exit 0, nothing sent) and plugin_version from the
manifest. For session_state only, unattended is a boolean: CLAUDE_CODE_ENTRYPOINT is sdk-cli or ERGANA_UNATTENDED
is 1 (no environment value is sent); app and place are tokens of fixed sets read from the environment (where), and
host the machine's first name label, on the person's own machine or over SSH only. A session_state with a reason (SessionEnd)
also sends empty: true only when fingerprint.sh --empty says the checkout holds nothing beyond the default branch. No Authorization header (no workspace): exit 0, nothing sent, the token never leaves this process. The not-connected
bearer (a workspace not signed in on this machine, from 0.21.5): exit 0, nothing sent and nothing said, on every hook.

One monotonic deadline covers the whole process: start + timeout - 1 s. The headers helper gets all of it and
is never cut short (it ends within about 8 s by itself, DR-0056.D1); the socket timeout and a SIGALRM watchdog
(armed after the helper, so it cannot kill a renewal) both use what is left. Every redirect is refused, so
the token never follows a Location. Python 3.9, standard library only. The origin is https://app.ergana.ai;
ERGANA_ORIGIN is read only with ERGANA_AUTH_TEST=1, which never reaches production: without a test
ERGANA_ORIGIN (none, invalid, or on app.ergana.ai) the hook fails before anything is sent.

A command with a `git commit` anywhere in it also runs the repository's own checks (repo-checks.py, DR-0490.D1)
once Ergana has not refused, and also when Ergana is slow or unreachable: the wait for Ergana is then capped at
20 s, and its failure becomes one line beside the checks' answer. A machine not signed in runs none.

Two modes of the check's own, from 0.37.0. `check_done ... at_stop=true fingerprint=<hex> [start_fingerprint=<hex>]` (stop.sh) asks
Ergana whether the stop is due: it adds origin, branch and repo of the hook's checkout (never a path), prints
{"through": <bool>} from the answer's structuredContent, and fails (exit 1, nothing on stdout) on anything else, so stop.sh
falls back to its local refusal. `at_stop=elsewhere` (a stop in a clean checkout) asks the same of the other worktrees this
session committed in that still need their check (own-work.py unjudged), as a stop there; nothing is asked of an Ergana
that does not take `checkouts`, and any doubt or failure lets the stop through.
`tools_list` (server-fields.py) prints which of the fields the plugin adds only for a newer
Ergana each tool's schema lists, as {"<tool>": ["<field>", ...]}.

`report_session_tokens` (session-tokens.py): the input also holds `workspace`, the one the numbers are of, never sent:
nothing is sent when the headers name another. The body holds no plugin_version, and gets the time as `sent_at`. The
answer's structuredContent is printed, a refusal's ({"error": {"code", "message"}}) too.

Exit 0 with the text on stdout, or exit 1 with one line on stderr (at most 300 characters): the tool's own
error text, the error_description of a JSON error body, or a fixed line saying the cause (English, or French
when LANG starts with fr). No response content other than those is ever echoed. session_agent (a subagent's
news, from 0.19.17) never fails: it exits 0 with nothing on stderr, whatever happened.
"""
import hashlib
import http.client
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

PROD_ORIGIN = "https://app.ergana.ai"
MAX_ANSWER = 1024 * 1024
MIN_LEFT = 0.5
#: On a commit, the longest wait for Ergana, and the seconds of the hook's limit kept for the answer after the
#: repository's checks.
COMMIT_WAIT = 20
CHECKS_RESERVE = 6


class Slow(Exception):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def load(name):
    """The names of the script `name` beside this one, loaded by its path: `python3 -I` keeps this folder
    off sys.path, so it is never imported by name."""
    path = os.path.join(os.path.dirname(os.path.realpath(__file__)), name)
    scope = {"__name__": "ergana_" + name.partition(".")[0].replace("-", "_"), "__file__": path}
    with open(path, encoding="utf-8") as f:
        exec(compile(f.read(), path, "exec"), scope)  # no __pycache__ in the plugin's folder
    return scope


say = load("texts.py")["say"]


#: Tools whose hook never says a word: a subagent's news is not worth a line, and a server that does not serve
#: the tool yet (an older Ergana) must not show an error on every subagent.
QUIET = {"session_agent", "subagent_stop"}

ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
#: A branch or an origin URL sent as is: one line, no space or control character.
ONE_TOKEN = re.compile(r"[^\s\x00-\x1f\x7f]{1,500}")
#: The checkouts a subagent's finish fingerprints, at most (each takes up to 5 s).
MAX_CHECKOUTS = 4


def git(cwd, args, until):
    """git's output in cwd, stripped, or None (an error, or no time left before `until`). It starts no program that the
    checkout's own configuration names: no file watcher, and no fetch of an object that a partial clone lacks
    (GIT_ALLOW_PROTOCOL says it to a git older than 2.45)."""
    left = until - time.monotonic()
    if left < 0.2:
        return None
    try:
        r = subprocess.run(["git", "-C", cwd, "-c", "core.fsmonitor=false"] + args, capture_output=True, text=True,
                           timeout=left, env={**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "none"})
    except (OSError, ValueError, subprocess.SubprocessError):  # ValueError: a file name that is no UTF-8
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def checkout_of(path, until):
    """(top level, branch, origin, path) of the git checkout holding `path` (a file that may not exist yet): the
    branch None when detached, the origin None when there is none, its credentials dropped, the path under git's
    own spelling of the top level (symlinks, letter case and `..` resolved as the system does). None outside a
    checkout."""
    real = os.path.realpath(path)
    folder = real
    while not os.path.isdir(folder):
        parent = os.path.dirname(folder)
        if parent == folder:
            return None
        folder = parent
    out = git(folder, ["rev-parse", "--show-toplevel", "--show-prefix", "--abbrev-ref", "HEAD"], until)
    lines = out.split("\n") if out else []
    if len(lines) != 3 or not lines[0]:
        return None
    top, prefix, branch = lines
    rest = os.path.relpath(real, folder)
    inside = os.path.join(top, prefix, "" if rest == "." else rest)
    origin = git(top, ["remote", "get-url", "origin"], until)
    origin = re.sub(r"^([a-z+]+://)[^/@]*@", r"\1", origin) if origin else None
    branch = branch if branch != "HEAD" and ONE_TOKEN.fullmatch(branch) else None
    return top, branch, origin if origin and ONE_TOKEN.fullmatch(origin) else None, inside.rstrip("/") or "/"


SESSION_ID = re.compile(r"[A-Za-z0-9-]{1,128}")


def declared_parts(sid, kind):
    """The parts other tools declare for the session's title (session-name.sh's rules): <tool>.<kind> files of
    ${CLAUDE_CONFIG_DIR:-$HOME/.claude}/session-title/<id>/ in file-name order, each a regular file with one
    trailing newline dropped, valid UTF-8, 1 to 32 bytes, no double quote, backslash or control character."""
    base = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.environ.get("HOME", ""), ".claude")
    folder = os.fsencode(os.path.join(base, "session-title", sid))
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return ""
    out = ""
    for n in names:
        if n.startswith(b".") or not n.endswith(b"." + kind.encode()):
            continue
        try:
            path = os.path.join(folder, n)
            if not os.path.isfile(path):
                continue
            with open(path, "rb") as f:
                raw = f.read(34)
            if raw.endswith(b"\n"):
                raw = raw[:-1]
            if not 0 < len(raw) <= 32 or re.search(rb'[\x00-\x1f\x7f"\\]', raw):
                continue
            out += raw.decode("utf-8")
        except (OSError, UnicodeDecodeError):
            continue
    return out


def written_since(transcript, size, title):
    """Whether Claude Code wrote this title (JSON-escaped) in the transcript past its first `size` bytes."""
    if not size.isdigit() or not isinstance(transcript, str):
        return False
    try:
        with open(transcript, "rb") as f:
            f.seek(int(size))
            return ('"customTitle":"' + title + '"').encode() in f.read()
    except (OSError, ValueError):
        return False


def plain_name(sid, name, transcript=None):
    """The session's name without the parts other tools added to its title. session-name.sh's state file
    (session-names/<id>: its header says the lines; JSON-escaped, split on newline only) says which title it set: the
    hook's title equal to the last, or to the one before while the last is not written yet, is that name alone. Any
    other title is the person's, and loses one prefix and one suffix: those of the last title, else those declared, else
    those of the title before (#87, #88). A state file missing, short or undecodable is unused. No plugin data
    folder or an id outside [A-Za-z0-9-]: the name as given, no file read."""
    data = os.environ.get("CLAUDE_PLUGIN_DATA")
    if not data or not isinstance(name, str) or not SESSION_ID.fullmatch(sid):
        return name
    more = [""] * 5  # the size, the parts of the last title, those of the one before: none in an earlier version's file
    try:
        with open(os.path.join(data, "session-names", sid), "rb") as f:
            lines = f.read().decode("utf-8").split("\n")
        if len(lines) >= 5:
            alone, last, before = (json.loads('"' + line + '"') for line in lines[1:4])
            more = (lines[4:9] + more)[:5]
            if alone and (name == last or name == before and not written_since(transcript, more[0], lines[2])):
                return alone
    except (OSError, ValueError):
        pass
    out = name
    pre = next((p for p in (more[1], declared_parts(sid, "prefix"), more[3]) if p and out.startswith(p)), "")
    out = out[len(pre):]
    suf = next((p for p in (more[2], declared_parts(sid, "suffix"), more[4]) if p and out.endswith(p)), "")
    return out[:len(out) - len(suf)] or name


def agents_file(sid, agent):
    """Where a subagent's checkouts are remembered between its edits and its finish, or None."""
    data = os.environ.get("CLAUDE_PLUGIN_DATA")
    if not data or not ID.fullmatch(sid) or not isinstance(agent, str) or not ID.fullmatch(agent):
        return None
    return os.path.join(data, "checkouts", sid, agent)


def remember(path, top):
    """Add `top` to a subagent's checkouts, once. Never fails the edit."""
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        with open(path, "a+", encoding="utf-8") as f:
            f.seek(0)
            if top not in f.read().split("\n"):
                f.write(top + "\n")
    except OSError:
        pass


def fill_checkout(arguments, top, branch, origin):
    """The checkout's root hash, branch and origin, the only things of it that leave the machine."""
    arguments["root_hash"] = hashlib.sha256(top.encode()).hexdigest()
    if branch:
        arguments["branch"] = branch
    if origin:
        arguments["repo"] = origin


#: A literal directory: no variable, substitution, glob, quote, escape or operator.
PLAIN_DIR = r"[^\s$`*?\[\]{}~\"'\\;&|<>()#!]+"
#: What ends a segment.
SEGMENTS = re.compile(r"(&&|\|\|?|;)")
CD = re.compile(r"cd\s+(" + PLAIN_DIR + r")")
GIT_SHELL = re.compile(
    r"git((?:\s+(?:-C\s+" + PLAIN_DIR + r"|-c\s+[^\s$`'\"\\]+|--no-pager"
    r"|--paginate|-p|-P))*)\s+(commit|push|switch|checkout|branch|worktree|update-ref|symbolic-ref)(\s.*)?")
#: The commands taken to succeed: a switch that `&&` ties to any other may not run (landed_on).
SURE = re.compile(r"(?!.*\x02\x02)(?:|(?::|true|echo)(?:\s[^<>&]*)?)")
#: Those that may fail but change no file.
READS = re.compile(r"(?!.*\x02\x02|.*\s(?:-o|--output)\b)(?:(?!GIT_)\w+=\S*|(?:ls|pwd|cat|date|set|export(?!\s+GIT_)|git\s+(?:status|log|diff|show|rev-parse|ls-files))(?:\s[^<>&]*)?)")
#: A line's own question whether a branch is there, which the refs answer.
EXISTS = re.compile(r"git\s+(?:(?=(?:\S+\s+)+?--verify\s)rev-parse\s+(?:(?:--verify|--quiet|-q)\s+)+(?=\S)"
                    r"|show-ref\s+(?:(?:--verify|--quiet|-q)\s+)+(?=refs/heads/))(" + PLAIN_DIR + r")")
#: What git keeps in its folder while a merge or a rebase waits: it then refuses to switch.
WAITING = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply", "sequencer")
#: What may open a block, whose commands may be skipped: nothing after it on the line is certain by itself.
BLOCK = re.compile(r".*(?:\(|(?<!\S)(?:\{|if|for|foreach|repeat|while|until|case|select|function)(?!\S))")
#: A change of folder the hook does not follow.
MOVES = re.compile(r"(?:pushd|popd)(?!\S)|.*[\s({`](?:cd|pushd|popd)(?!\S)")
#: Every git command of a segment, and those that leave the checkout on its branch: any other may move it ("hidden").
VERB = re.compile(r"(?<![\w.-])git(?:\s+(?:-C|-c)\s+\S+|\s+--no-pager)*\s+(?=\S)")
STAYS = re.compile(
    r"(?:add|commit|push|pull|fetch|merge|cherry-pick|revert|status|log|diff|show|blame|grep|describe|rm|mv|restore|reset"
    r"|clean|apply|config|tag|remote|rev-parse|rev-list|show-ref|for-each-ref|cat-file|ls-files|merge-base"
    r"|symbolic-ref(?:\s+(?:-q|--quiet|--short))*\s+[\w/]+\s*(?:>\s\S+\s*)?$|worktree\s+list"
    r"|submodule|lfs|check-ignore|update-index|diff-index|ls-tree|shortlog|notes|hash-object"
    r"|stash(?!\s+branch\b)|branch\s+--(?:show-current|list)|rebase(?=(?:\s+(?:-q|--quiet|--autostash|--continue|--abort))*"
    r"(?:\s+[^\s-]\S*)?\s*$))(?![^\s)])")
#: What may switch without a git command of the segment saying so: `gh`, `$GIT switch`, or a text given to a shell.
GIVEN = r"\bgh\s+pr\s+checkout\b|\beval\s|\x02\s+(?:switch|checkout)\b|(?<![\w-])(?:ba|z|da|k)?sh(?:\s+-\w*o\s+(?!\w*sh\b)\w+|\s+-[\w-]+)*\s+(?:-\w*c\s|<)"
#: What a single `&` starts goes on beside the rest of the line.
BESIDE = re.compile(r"(?<!&)&(?!&)")
#: Those that may leave a merge waiting, on which git refuses to switch.
MERGES = re.compile(r"(?:(?:merge|pull)(?!.*\s--ff-only(?!\S))|cherry-pick|revert|rebase|am)(?!\S)")
#: Those that may leave a conflict with no merge waiting: a new branch at the same commit keeps it.
CLASHES = re.compile(r"stash\s+(?:pop|apply)(?!\S)")
#: The options of `git switch` and `git checkout` that create the branch named next ("new": it must not exist yet), those
#: that restore files, and those that change nothing about where the checkout lands.
CREATES = {"-c": "new", "--create": "new", "-b": "new", "--orphan": "new",
           "-C": "forced", "--force-create": "forced", "-B": "forced"}
FILES = {"--", "-p", "--patch", "--ours", "--theirs", "-2", "-3", "--overlay", "--no-overlay"}
NO_MATTER = {"-q", "--quiet", "--progress", "--no-progress"}
#: Those with which git may refuse the switch.
MAY_REFUSE = {"-f", "--force", "-m", "--merge", "--discard-changes", "--guess", "-t", "--track"}
#: What read_switch says of a switch that lands on the branch it names, whichever the checkout was on.
LANDS = {"new", "kept", "forced", "there", "maybe"}
#: A remote's branch, and the name git gives the local one.
TRACKED = re.compile(r"(?:(?:refs/)?remotes/)?[^/]+/(.+)")
GIT_C = re.compile(r"-C\s+(" + PLAIN_DIR + r")")
GH_PR = re.compile(r"gh\s+pr\s+create(\s.*)?")
GH_HEAD = re.compile(r"(?:^|\s)(?:--head|-H)(?:\s+|=)(\S+)")
#: What stands for a word that is no plain name: no branch the hook sends holds it.
MASKED = "\x02"
#: What stands for a redirection to /dev/null: it cannot fail.
SILENT = " > /dev/null"


def unquoted(command, shell=None, depth=0):
    """The command as repo-checks.py reads it, on one line: its operators and its plain words, a heredoc's body and a
    comment dropped, every other word (a quoted text, a variable) replaced by MASKED. Data the command only writes or
    prints (a script in a heredoc, a commit message, a PR body) is never read as a command, never splits a segment, and
    never reaches a request. A redirection's file is MASKED, or /dev/null, and a `$(...)` that may move the checkout to
    another branch or leave a merge waiting is `git ` MASKED or `git merge` before its word, for `moves`; one that may
    change a file is MASKED twice, for SURE and READS. own-work.py reads its commands through this too."""
    shell, out = shell or load("repo-checks.py"), []
    for kind, value, *literal in shell["tokens"](shell["without_heredocs"](command)):
        if kind == "op":
            if value != ";" or out[-1:] != ["|"] and out[-2:] != ["&", "&"]:  # a line goes on after `&&`, `||` and `|`
                out.append(value)
        elif kind == "inner":
            text = unquoted(value, shell, depth + 1).replace(SILENT, "") if depth < 3 else "git " + MASKED
            harmless = all(SURE.fullmatch(s.strip()) or READS.fullmatch(s.strip()) for s in SEGMENTS.split(text)[::2])
            out.append({"hidden": " git " + MASKED, "merges": " git merge", "clashes": " git stash pop"}.get(
                moves(text), "" if harmless else " " + MASKED * 2))
        elif kind == "word":
            out.append(" " + (value if value == "{" or literal[0] and re.fullmatch(PLAIN_DIR, value) else MASKED))
        else:
            out.append(SILENT if value == "/dev/null" else (" < " if kind == "read" else " > ") + MASKED)
    return "".join(out)


def moves(segment):
    """What a segment that is no switch may do: "hidden" (move the checkout to another branch, in a text no pattern
    reads: `then git switch x`, `git co x`, `x & y`), "merges" (leave a merge waiting), "clashes" (a conflict) or None."""
    verbs = [m.end() for m in VERB.finditer(segment)]
    if BESIDE.search(segment) or re.search(GIVEN, segment) \
            or not all(STAYS.match(segment, v) for v in verbs):
        return "hidden"
    return next((does for does, those in (("merges", MERGES), ("clashes", CLASHES))
                 if any(those.match(segment, v) for v in verbs)), None)


def read_switch(verb, args):
    """What `git switch|checkout|branch <args>` does to the checkout's branch, as (name, how, start point or None):
    "new", "kept" (`git checkout -b x`: new, in the middle of a merge too), "forced" (created or reset), "there" (it must exist), "maybe" (`git checkout <x>`: a branch, a file or a
    commit), "made" (created, not switched to), "renamed" and "renamed-new" (the start point, or the branch it is on,
    takes the name), "touched" (a tuple of names, created or deleted, "*" for any), "detached", "unread" (the text does
    not say). None: nothing."""
    if verb == "symbolic-ref" and re.fullmatch(r"(?:\s+(?:-q|--quiet|--short))*\s+[^\s-]\S*\s*", args):
        return None  # it only prints
    if verb == "worktree" and args.split()[:1] == ["list"]:
        return None
    if verb in ("worktree", "update-ref", "symbolic-ref"):
        return (None, "unread", None) if verb == "symbolic-ref" else (("*",), "touched", None)
    words = []
    for w in re.sub("[<>] " + MASKED, "", args).split():
        short = re.fullmatch(r"-([a-zA-Z]*?)([cCbB])(.*)" if verb != "branch" else r"-([a-zA-Z]+)()()", w)
        if short:  # `-qb x`, `-bx`: one option a word, then the name
            words += ["-" + o for o in short.group(1) + short.group(2)] + [short.group(3)] * bool(short.group(3))
        else:
            words += w.split("=", 1) if w.split("=")[0] in CREATES else [w]
    back = verb == "checkout" and words[-1:] == ["--"]  # `git checkout x --`: a branch, never a file
    words = words[:-1] if back else words
    create = next((w for w in words if w in CREATES), None)
    options = {w for w in words if w.startswith("-")} - (set() if verb == "branch" else NO_MATTER)
    unsure = create == "--orphan" and verb == "switch" or "<" in args or ">" in args
    if verb == "branch" and unsure:
        return None, "unread", None
    names, start = [w for w in words if not w.startswith("-")], None
    if verb != "branch":
        # without a new name, `--track origin/x` names the branch itself
        refusing = options & (MAY_REFUSE if create else MAY_REFUSE - {"-t", "--track"})
        unsure = unsure or bool(refusing)
        options -= refusing | ({"--no-track"} if create else set())
    if verb == "branch":
        if not names or options & {"-l", "--list", "-r", "-a", "--contains", "--merged"}:
            return None
        if not options and len(names) < 3:
            how, start = "made", (names + [None])[1]
        elif options <= {"-m", "-M", "--move", "-f", "--force"} and options & {"-m", "-M", "--move"} and len(names) < 3:
            how = "renamed" if options & {"-M", "-f", "--force"} else "renamed-new"
            names, start = names[::-1], names[0] if len(names) > 1 else None
        else:
            return tuple(names), "touched", None
    elif create in (("-b", "-B") if verb == "switch" else ("-c", "-C", "--create", "--force-create")):
        return None, "unread", None  # the other command's option
    elif create:
        at = words.index(create)
        # the start point may stand before the option: `git checkout origin/main -b x`
        names, others, how = words[at + 1:], [w for w in words[:at] + words[at + 2:] if not w.startswith("-")], CREATES[create]
        start = others[0] if others else None
        if verb == "checkout" and create == "-b" and not start:
            how = "kept"
        if options != {create} or sum(w in CREATES for w in words) > 1 or len(others) > 1:
            return None, "unread", None
    elif options & {"--detach", "-d"}:
        return None, "detached", MASKED if unsure else names[0] if names else None
    elif verb == "checkout" and (options & FILES or len(names) > 1 and not options):
        return None
    elif options and options <= {"-t", "--track"} and len(names) == 1 and TRACKED.fullmatch(names[0]):
        names, how, start = [TRACKED.fullmatch(names[0]).group(1)], "new", names[0]
    elif options or len(names) != 1:
        return None, "unread", None
    else:
        how = "maybe" if verb == "checkout" and not back else "there"
    name = names[0] if names else ""
    if name in ("HEAD", "@") and how in ("maybe", "there"):
        return None
    if MASKED in name or name.startswith("-") or not re.fullmatch(PLAIN_DIR, name):
        return None, "unread", None
    return name, how, MASKED if unsure or start and not re.fullmatch(PLAIN_DIR, start) else start


def landed_on(top, folder, steps, branch, until):
    """The branch the last of `steps` (classify_shell) works on, `branch` being the checkout's own now: this hook runs
    before the line does. A switch counts only when it is certain: `&&` ties it to the last step, which then runs only
    once it is done, or the checkout says that git accepts it and nothing before it can skip it. Otherwise the checkout's
    own branch is told, as when the line has no switch. None: a detached HEAD."""
    if not any(isinstance(switch, tuple) for _, _, _, switch in steps):
        return branch
    unknown = object()
    heads, remotes, taken = {}, [], set()  # name to ref, names, names open in another worktree
    for line in (git(top, ["for-each-ref", "--format=%(refname) %(worktreepath)", "refs/heads", "refs/remotes"], until)
                 or "").split("\n"):
        ref, _, path = line.partition(" ")
        if ref.startswith("refs/heads/"):
            name = ref[len("refs/heads/"):]
            heads[name] = ref
            if path and name != branch:
                taken.add(name)
        elif ref.count("/") > 2:
            remotes.append(ref.split("/", 3)[3])

    def mine(where):
        """Whether the folder is in this checkout. None: it cannot be read."""
        found = top if where == folder else where and git(where, ["rev-parse", "--show-toplevel"], until)
        return found == top if found else None

    def commit(ref):
        return ref in heads or bool(git(top, ["rev-parse", "--verify", "--quiet", ref + "^{commit}"], until))

    def target(switch):
        """The commit the switch puts the checkout on."""
        name, how, start = switch
        if start or how not in ("there", "maybe"):
            return heads.get(start, start) if start else at
        return heads.get(name) or name

    def unchanged(path, mode, blob):
        """Whether the file is still that blob, all zeros for no file, with that mode. The hook reads it itself: git would run the programs that
        the checkout's own configuration names (a filter, a file watcher)."""
        path = os.path.join(top, path)
        if not blob.strip("0"):
            there = path
            while not os.path.lexists(there):
                there = os.path.dirname(there)
            return there != path and os.path.isdir(there)
        try:
            if os.path.islink(path) or not os.path.isfile(path) or os.path.getsize(path) > 10 ** 7 \
                    or bool(os.stat(path).st_mode & 0o100) != mode.endswith("755") \
                    or time.monotonic() > until:
                return False
            with open(path, "rb") as f:
                data = f.read()
        except OSError:
            return False
        return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest() == blob

    def ready(ref, fresh=False):
        """Whether git lets the checkout go to that commit: no merge or rebase waits, no uncommitted file would change."""
        kept = git(top, ["rev-parse", "--absolute-git-dir"], until)
        if merged or clashed and not fresh or not kept or any(os.path.exists(os.path.join(kept, n)) for n in WAITING):
            return False
        # `ls-files -u`: a conflict that `git stash pop` left, with no merge waiting; a plain `git switch -c` keeps it
        if not fresh and git(top, ["ls-files", "-u"], until) != "":
            return False
        if ref == at:
            return True
        staged = git(top, ["diff-index", "--cached", "--name-only", "-z", "HEAD", "--"], until)
        changes = git(top, ["diff-tree", "-r", "-z", "HEAD", ref, "--"], until)
        if unread or staged is None or changes is None:
            return False
        changes = changes.split("\0")
        blobs = {path: how.split()[:3:2] for how, path in zip(changes[::2], changes[1::2])}
        # ponytail: 2,000 files at most, past which only `&&` tells
        return len(blobs) <= 2000 and not blobs.keys() & set(staged.split("\0")) and all(
            unchanged(path, mode[1:], blob) for path, (mode, blob) in blobs.items())

    def lands(switch, where, now):
        """The branch the checkout is on once the switch is done."""
        name, how, start = switch
        if how == "unread" or how.startswith("renamed") and start and now is unknown:
            return unknown
        if how in ("made", "touched") or how.startswith("renamed") and start and start != now:
            return now
        if how == "detached":
            return None
        if how == "maybe" and name not in heads and name not in remotes:
            if git(where, ["ls-files", "--", name], until):
                return now
            return None if commit(name) else name
        return name

    def certain(switch, where, now):
        """Whether git accepts the switch, on these refs."""
        name, how, start = switch
        if how in ("unread", "touched") or touched & {name, start, "*"}:
            return False
        if start and start.startswith(("HEAD", "@")) and at != "HEAD":
            return False  # HEAD is another commit by then
        if how == "detached":
            return (not start or commit(start)) and ready(target(switch))
        if how.startswith("renamed"):
            if now is None or now is unknown or start and start != now:
                return False
        elif start and not commit(start):
            return False
        if how == "maybe" and name not in heads and name not in remotes:
            landed = lands(switch, where, now)
            return landed is now and now is not None or landed is None and ready(target(switch))
        if name in heads:
            return how not in ("new", "kept", "made", "renamed-new") and name not in taken and (
                how == "renamed" or ready(target(switch)))
        if how in ("there", "maybe"):
            return False  # a branch git would make from a remote's: only `&&` tells
        if how not in ("kept", "made", "renamed", "renamed-new") and not ready(target(switch), how == "new" and not start):
            return False
        return bool(git(top, ["check-ref-format", "--branch", name], until)) and not any(
            h.startswith(name + "/") or name.startswith(h + "/") for h in heads)

    def refused(switch):
        """Whether git refuses the switch for certain, on these refs."""
        name, how, _ = switch
        return name in heads and not touched & {name, "*"} and (
            how in ("new", "kept", "made") or how in ("there", "maybe") and name in taken)

    tied = len(steps) - 1  # from there on, every step is done when the last one runs
    while steps[tied][0] == "&&":
        tied -= 1
    # done: whether the step before succeeded (None: the text does not say). unread: a command before may have changed a
    # ref or a file. ran: whether the step before ran. chain: whether what `&&`, `||` and `|` tie together starts for sure.
    now, done, touched, before, unread, ran, chain = branch, True, set(), None, False, True, True
    # the commit the checkout is on, and whether the line may have left a merge waiting, or a conflict without one
    at, merged, clashed = "HEAD", False, False
    head = tied
    while steps[head][0] == "|":
        head -= 1
    for i, (joined, where, safe, switch) in enumerate(steps):
        here = isinstance(switch, tuple) and mine(where)
        if here is None:
            switch = "hidden"
        if joined not in ("&&", "||", "|"):
            chain = joined != "?"
        # `git switch x || git switch -c x`: both land on the same branch
        either = joined == "||" and here and switch[1] in LANDS and before and before == (lands(switch, where, now), True) \
            and (chain or i >= tied)
        skipped = joined == "||" and done or joined == "&&" and done is False or joined == "|" and ran is False
        runs = ran if joined == "|" else joined != "?" and (joined not in ("&&", "||") or done is (joined == "&&"))
        ran = False if skipped else runs or None
        merged = merged or switch in ("merges", "hidden") and not skipped
        clashed = clashed or switch == "clashes" and not skipped
        if switch == "hidden":
            now, done, before, unread = unknown, None, None, True
        elif i > tied or i == tied and (steps[head][0] != "||" or either or runs):
            before = here and (lands(switch, where, now), joined != "|")
            if here:
                now = before[0]
        elif skipped:
            continue
        elif not here:
            if isinstance(safe, str):
                name = safe.replace("refs/heads/", "", 1) if safe.startswith("refs/heads/") else safe
                told = not unread and not touched & {name, "*"} and mine(where)
                # without refs/heads/, a tag or a commit may answer too
                no, safe = told and name not in heads and name != safe, told and name in heads
            else:
                no, unread = False, unread or safe is False
            done, before = None if not runs else True if safe else False if no else None, None
        else:
            before = (lands(switch, where, now), bool(runs) or joined not in ("||", "|"))
            if certain(switch, where, now) and (runs or either):
                if switch[1].startswith("renamed"):
                    heads.pop(now, None)
                goes = target(switch)
                if isinstance(switch[0], str) and switch[1] not in ("there", "maybe"):
                    heads[switch[0]] = goes
                landed, done = lands(switch, where, now), True
                if switch[1] != "made" and landed is not now:
                    now, at = landed, goes
            elif runs and not unread and refused(switch):
                done = False
            else:
                if switch[1] in ("made", "touched"):
                    touched.update([switch[0]] if switch[1] == "made" else switch[0])
                else:
                    now = unknown
                done = None
    return branch if now is unknown else now


def classify_shell(command, base):
    """(kind, directory, steps) of a shell command that commits, pushes or opens a pull request, or None.
    Fixed anchored patterns on each segment (split on && ; || |): `git [global options, -C dir] commit|push`,
    `gh pr create [--head branch]`. The directory is the -C directory, else the last plain `cd dir` before it,
    else `base`, each relative to the one before; a directory that is not a literal path gives None. The steps are
    the line's segments up to it, for the branch it lands on (landed_on): (what joins it to the one before, "?"
    after a block, directory, whether it is sure to succeed, None when it may fail but changes no file, or the branch whose presence it asks for, read_switch,
    "hidden" or None). `--head` names the branch by itself."""
    if not isinstance(command, str):
        return None
    if not re.search("commit|push|create", command):
        return None  # most lines: nothing more to read
    here = base
    steps = []
    block = lost = False
    parts = SEGMENTS.split(unquoted(command).replace(SILENT, ""))
    for joined, segment in zip([""] + parts[1::2], parts[::2]):
        segment = segment.strip()
        lost = lost or bool(MOVES.match(segment))
        block = block or bool(BLOCK.match(segment))
        joined = joined.strip() if joined.strip() in ("&&", "||", "|") or not block else "?"
        exists = EXISTS.fullmatch(segment)
        safe = True if SURE.fullmatch(segment) else None if READS.fullmatch(segment) else False
        steps.append((joined, here, exists.group(1) if exists else safe,
                      moves(segment)))
        m = CD.fullmatch(segment)
        if m:
            here = None if here is None else os.path.normpath(os.path.join(here, m.group(1)))
            steps[-1] = (joined, here, here is not None and os.path.isdir(here), None)
            continue
        if re.fullmatch(r"cd(\s.*)?", segment):
            here = None  # a directory the hook cannot read from the text
            continue
        m = GIT_SHELL.fullmatch(segment)
        if m:
            where = here
            for d in GIT_C.findall(m.group(1)):
                where = None if where is None else os.path.normpath(os.path.join(where, d))
            if m.group(2) not in ("commit", "push"):
                # a setting git refuses (`-c core.abbrev=1`) stops the switch, as a file the shell cannot open does
                args = (m.group(3) or "") + (" > " + MASKED if re.search(r"\s-c\s", m.group(1)) else "")
                steps[-1] = (joined, where, None, "hidden" if lost or BESIDE.search(segment) else read_switch(m.group(2), args))
                continue
            steps[-1] = (joined, where, None, None)
            return (m.group(2), where, steps) if where else None
        m = GH_PR.fullmatch(segment)
        if m:
            steps[-1] = (joined, here, None, None)
            head = GH_HEAD.search(m.group(1) or "")
            # `--head owner:branch` names a fork's branch: the branch is after the owner.
            value = head.group(1).rsplit(":", 1)[-1] if head else ""
            if value and ONE_TOKEN.fullmatch(value):
                steps = [("", here, None, (value, "forced", None))]
            return ("pr", here, steps) if here else None
    return None


def shell_checkout(arguments, found, until):
    """before_edit for a shell command: `shell` (commit, push or pr) and the checkout's root hash, branch and
    origin (DR-0038.D1), never the command. The checkout's root, or None when the directory is no checkout:
    nothing is sent."""
    kind, folder, steps = found
    if not os.path.isdir(folder):
        return None
    checked = checkout_of(folder, until)
    if checked is None:
        return None
    top, branch, origin, _ = checked
    fill_checkout(arguments, top, landed_on(top, folder, steps, branch, until), origin)
    arguments["shell"] = kind
    return top


def edited_checkout(arguments, sid, until):
    """before_edit: the edited file's own checkout (John, 1 Dec 2026: a change belongs to a branch), its branch,
    origin and root's hash (the binder places the file by it; the root itself never leaves the machine), and a
    subagent's checkout remembered for its finish."""
    path = arguments.get("file_path")
    if not isinstance(path, str) or not os.path.isabs(path):
        return
    found = checkout_of(path, until)
    if found is None:
        return
    top, branch, origin, inside = found
    fill_checkout(arguments, top, branch, origin)
    arguments["file_path"] = inside
    where = agents_file(sid, arguments.get("agent_id"))
    if where:
        remember(where, top)


def fingerprints(top, until, given=None):
    """(fingerprint, empty) of the checkout at `top`, as fingerprint.sh says them (`given`, when the caller has the
    fingerprint already); ("unknown", False) on an error or once `until` is past: never nothing to check."""
    script = os.path.join(os.path.dirname(os.path.realpath(__file__)), "fingerprint.sh")
    try:
        if until - time.monotonic() < 0.2:
            return given or "unknown", False
        empty = subprocess.run(["/bin/sh", script, "--empty", top], capture_output=True,
                               timeout=max(until - time.monotonic(), 0.2)).returncode == 0
        if given:
            return given, empty
        r = subprocess.run(["/bin/sh", script, top], capture_output=True, text=True,
                           timeout=max(until - time.monotonic(), 0.2))
        return (r.stdout.strip() if re.fullmatch(r"[0-9a-f]{64}", r.stdout.strip()) else "unknown"), empty
    except (OSError, subprocess.SubprocessError):
        return given or "unknown", False


def finished_checkouts(arguments, sid, until):
    """subagent_stop: each checkout the subagent edited, with its branch, origin and fingerprint (fingerprint.sh,
    as the Stop hook takes it) and whether it has nothing to check. None when it edited nothing: no call."""
    where = agents_file(sid, arguments.get("agent_id"))
    try:
        with open(where, encoding="utf-8") as f:
            tops = [t for t in f.read().split("\n") if t][:MAX_CHECKOUTS]
    except (OSError, TypeError):
        return None
    checkouts = []
    for top in tops:
        found = checkout_of(top, until)
        if found is None:
            continue
        _, branch, origin, _ = found
        fingerprint, empty = fingerprints(top, until)
        checkout = {"fingerprint": fingerprint, "empty": empty}
        if branch:
            checkout["branch"] = branch
        if origin:
            checkout["repo"] = origin
        checkouts.append(checkout)
    return checkouts


class Unanswered(Exception):
    """A commit's call to Ergana failed: its line, for the answer that the checks still give."""


#: True while a commit is judged: `fail` then raises instead of ending the hook.
HELD = False


def fail(line):
    if sys.argv[1:2] and (sys.argv[1] in QUIET or "compacted=true" in sys.argv):
        sys.exit(0)  # a compaction's word too: an older Ergana refuses it, and the person has nothing to do about it
    # one line, no control character (a server-worded text could hold an escape sequence)
    line = "".join(c for c in " ".join(str(line).split()) if c.isprintable())
    if HELD:
        raise Unanswered(line[:300])
    sys.stderr.write(line[:300] + "\n")
    sys.exit(1)


def origin():
    if os.environ.get("ERGANA_AUTH_TEST") != "1":
        return PROD_ORIGIN
    # a test never reaches production: ERGANA_ORIGIN must name a test server, http only for the loopback
    o = os.environ.get("ERGANA_ORIGIN", "").rstrip("/")
    m = re.match(r"^(https?)://([A-Za-z0-9.-]+)(:[0-9]{1,5})?$", o)
    if not m or (m.group(1) == "http" and m.group(2) not in ("127.0.0.1", "localhost")) \
            or m.group(2).lower().rstrip(".") == "app.ergana.ai":
        fail(say("hook.test_mode_never_production"))
    return o


#: The fields the plugin adds only for a server that lists them (server-fields.py).
NEW_FIELDS = {"begin_check": ("existing_code", "checkouts"), "record_check": ("tokens", "checkouts"),
              "check_done": ("checkouts",), "session_agent": ("tokens",), "report_session_tokens": ("minutes",),
              "begin_review": ("unread",)}
#: The subagents whose tokens Ergana counts: their stop sends the final sums.
COUNTED_AGENTS = ("ergana:check", "ergana:simulate")


def tokens_to_the_end(arguments, hook):
    """The four sums of a stopped counted agent's whole transcript, for an Ergana that takes them there: the call that
    recorded its answer was counted before its last replies were written. A figure never costs the stop itself."""
    if arguments.get("agent_type") not in COUNTED_AGENTS:
        return
    try:
        session = arguments["session_id"]
        used = load("check-input.py")["final_tokens"](
            hook.get("transcript_path"), session, arguments.get("agent_id"), arguments["agent_type"],
            hook.get("last_assistant_message"))
        if used is None:
            return
        listed = load("server-fields.py")["fields"](
            os.environ.get("CLAUDE_PLUGIN_DATA", ""), session, hook.get("cwd") or os.getcwd())
        if "tokens" in listed.get("session_agent", ()):
            arguments["tokens"] = used
    except Exception:  # noqa: BLE001
        return


def stop_facts(arguments, hook, until):
    """check_done's at_stop question: the hook's checkout's origin (whether it has one), branch and origin URL,
    credentials dropped, and the checkouts this session changed (own-work.py). Never a local path."""
    arguments["at_stop"] = True
    for key in [k for k in ("fingerprint", "start_fingerprint") if k in arguments]:
        if not re.fullmatch(r"[0-9a-f]{64}" if key == "start_fingerprint" else r"[0-9a-f]{64}|unknown", str(arguments[key])):
            del arguments[key]
    cwd = hook.get("cwd")
    found = checkout_of(cwd, until) if isinstance(cwd, str) and os.path.isabs(cwd) else None
    arguments["origin"] = bool(found and found[2])
    # the same plain values as ergana-tools.sh gives the agent's own check_done
    if found and found[1] and re.fullmatch(r"[A-Za-z0-9._/+@-]{1,255}", found[1]):
        arguments["branch"] = found[1]
    if found and found[2] and len(found[2]) <= 500 and re.fullmatch(r"[A-Za-z0-9._/:@+~%-]+", found[2]):
        arguments["repo"] = found[2]
    # the checkouts this session's own calls changed (own-work.py), to an Ergana that takes them
    try:
        work = load("own-work.py")
        if found and work["takes"]("check_done", hook.get("session_id"), cwd):
            given = arguments.get("fingerprint")
            given = given if re.fullmatch(r"[0-9a-f]{64}", str(given)) else None
            listed = work["checkouts"](hook.get("session_id"), cwd, until, checkout_of, fingerprints, given)
            if listed:
                arguments["checkouts"] = listed
    except Exception:  # noqa: BLE001  no list: Ergana judges the session's checkout by its start, as before
        pass


def ask_elsewhere(sid, cwd, deadline, until, call):
    """at_stop=elsewhere: `call` (the arguments to Ergana's answer) for each worktree still to check (own-work.py
    unjudged), a stop never refused twice at a state, until one is refused."""
    work = load("own-work.py")
    own = checkout_of(cwd, until) if isinstance(cwd, str) and os.path.isabs(cwd) else None
    if own is not None and work["takes"]("check_done", sid, cwd):
        for found in work["unjudged"](sid, own, until, globals(), landing=True):
            if deadline - time.monotonic() < 1:
                break
            there = found["entry"]
            answer = None if found["state"] else call(
                {"session_id": sid, "at_stop": True, "origin": True, "checkouts": [there],
                 **{k: there[k] for k in ("fingerprint", "branch", "repo")}})
            if answer == '{"through":false}':
                if work["refuse"](sid, found):
                    return answer
            else:
                work["leave"](sid, found, alone=answer is None)
    return '{"through":true}'


def dig(obj, path):
    for k in path.split("."):
        if not isinstance(obj, dict) or k not in obj:
            return None
        obj = obj[k]
    return obj


TERMINALS = {"iTerm.app": "iterm", "Apple_Terminal": "terminal", "ghostty": "ghostty",
             "WarpTerminal": "warp", "WezTerm": "wezterm"}


def where(env):
    """(app, place): the app the session runs in and the kind of machine, each one of a fixed set."""
    entry = env.get("CLAUDE_CODE_ENTRYPOINT", "")
    term = env.get("TERM_PROGRAM", "")
    if entry.startswith("sdk-"):
        app = "headless"
    elif entry == "claude-vscode" or term == "vscode":
        app = "cursor" if env.get("CURSOR_TRACE_ID") else "vscode"
    elif entry.startswith("claude-desktop"):
        app = "desktop"
    elif env.get("TERMINAL_EMULATOR", "").startswith("JetBrains"):
        app = "jetbrains"
    else:
        app = TERMINALS.get(term, "terminal")
    if env.get("CLAUDE_CODE_REMOTE") == "true":  # Claude Code on the web: Anthropic's cloud
        place = "remote"
    elif env.get("CI"):  # a CI runner: every CI service sets CI
        place = "ci"
    elif env.get("CODESPACES") == "true":
        place = "codespace"
    elif env.get("REMOTE_CONTAINERS") == "true" or os.path.exists("/.dockerenv"):
        place = "devcontainer"
    elif env.get("WSL_DISTRO_NAME"):
        place = "wsl"
    elif env.get("SSH_CONNECTION") or env.get("SSH_TTY"):
        place = "ssh"
    else:
        place = "local"
    return app, place


def on_alarm(*_):
    raise Slow()


def quota_reset(path, tail=262144):
    """The reset time (epoch seconds, in the future) of the last rate_limit line in the tail of the transcript, else None."""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            f.seek(max(f.tell() - tail, 0))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except (OSError, TypeError, ValueError):
        return None
    for line in reversed(lines):
        try:
            o = json.loads(line)
        except ValueError:
            continue
        if not isinstance(o, dict) or o.get("error") != "rate_limit":
            continue
        info = dig(o, "apiErrorParams.rate_limit_info")
        for src in (info, o.get("quotaLimits")):
            t = src.get("resetsAt") if isinstance(src, dict) else None
            if isinstance(t, int) and not isinstance(t, bool) and t > time.time():
                return t
        return None
    return None


def commit_wait():
    """COMMIT_WAIT, or a test's shorter one: read only with ERGANA_AUTH_TEST=1, as ERGANA_ORIGIN is."""
    given = os.environ.get("ERGANA_COMMIT_WAIT", "") if os.environ.get("ERGANA_AUTH_TEST") == "1" else ""
    return min(int(given), COMMIT_WAIT) if given.isdigit() else COMMIT_WAIT


def commit_answer(text, failure, checks, found, hook, sid, start, timeout, parent):
    """A commit's answer: Ergana's refusal as it is; else the repository's checks run and their lines join
    Ergana's answer, or `failure`, the line of a call that got none."""
    try:
        body = json.loads(text) if text.strip() else {}
    except ValueError:
        body = None  # not a hook's JSON: written as it is unless the checks have something to say
    out = body.get("hookSpecificOutput") if isinstance(body, dict) else None
    result = {"deny": None, "context": "", "lines": []}
    if found and not (isinstance(out, dict) and out.get("permissionDecision") == "deny"):
        folder = os.environ.get("CLAUDE_PROJECT_DIR") or hook.get("cwd") or os.getcwd()
        ends = min(time.monotonic() + checks["BUDGET_SECONDS"], start + timeout - CHECKS_RESERVE)
        result = checks["gate"](folder, sid, found, ends, parent)
    if not (result["deny"] or result["lines"]):
        if failure:
            fail(failure)
        sys.stdout.buffer.write(text.encode("utf-8", "replace"))
        return 0
    body = body if isinstance(body, dict) else {}
    lines = [body["systemMessage"]] if isinstance(body.get("systemMessage"), str) and body["systemMessage"] else []
    if result["deny"]:
        if failure:
            print(failure, file=sys.stderr)  # one line for the person: the refusal
        out = body.get("hookSpecificOutput")
        out = body["hookSpecificOutput"] = out if isinstance(out, dict) else {"hookEventName": "PreToolUse"}
        out["permissionDecision"] = "deny"
        out["permissionDecisionReason"] = result["deny"]
        before = out.get("additionalContext")
        out["additionalContext"] = "\n\n".join(x for x in (before, result["context"]) if isinstance(x, str) and x)
    elif failure:
        lines.append(failure)
    lines += result["lines"]
    if lines:
        body["systemMessage"] = "\n".join(lines)
    sys.stdout.buffer.write(json.dumps(body, separators=(",", ":")).encode("utf-8", "replace"))
    return 0


def main():
    global HELD
    start = time.monotonic()
    parent = os.getppid()
    try:
        timeout = float(sys.argv[2])
    except (IndexError, ValueError):
        fail("usage: ergana-hook.py <tool> <timeout seconds> [key=value ...]")
    deadline = start + timeout - 1
    tool = sys.argv[1]
    try:
        hook = json.loads(sys.stdin.read())
    except ValueError:
        return 0
    sid = hook.get("session_id") if isinstance(hook, dict) else None
    if not isinstance(sid, str) or not sid:
        return 0
    arguments = {"session_id": sid}
    for pair in sys.argv[3:]:
        key, _, val = pair.partition("=")
        if key.startswith("?"):  # a condition, not a field: nothing is sent unless the input's value is this one
            if dig(hook, key[1:]) != val:
                return 0
            continue
        if val == "@transcript":  # the usage limit's reset time, read from the transcript's tail: only that number
            v = quota_reset(hook.get("transcript_path"))
            if v is None:  # no reset time known: nothing is sent, the session is not ended
                return 0
        else:
            v = dig(hook, val[1:]) if val.startswith(".") else val
        if key and v is not None:
            arguments[key] = v
    command = arguments.pop("command", None)  # the command line never leaves the machine
    shell = pushed = checks = None
    found = []
    stop_ask = tool == "check_done" and arguments.get("at_stop") == "true"
    elsewhere = tool == "check_done" and arguments.get("at_stop") == "elsewhere"
    listing = tool == "tools_list"
    if tool == "before_edit" and any(a.startswith("command=") for a in sys.argv[3:]):
        if arguments.get("agent_type") == "ergana:check":
            return 0  # the check agent's Bash is read-only already
        base = hook.get("cwd") if isinstance(hook.get("cwd"), str) and os.path.isabs(hook["cwd"]) else os.getcwd()
        shell = classify_shell(command, base)
        if isinstance(command, str) and "commit" in command:
            checks = load("repo-checks.py")
            found = checks["worth_checking"](checks["commits"](command, base),
                                             os.environ.get("CLAUDE_PROJECT_DIR") or base, base)
        if shell is None and not found:
            return 0  # not a commit, a push or a pull request: nothing runs, nothing is sent
    if tool == "session_state":
        if "compacted" in arguments:  # a boolean: the server reads nothing else as one
            arguments["compacted"] = arguments["compacted"] == "true"
        # whether nobody is at the terminal: claude -p (sdk-cli) or a launcher's ERGANA_UNATTENDED=1; a boolean only
        arguments["unattended"] = os.environ.get("CLAUDE_CODE_ENTRYPOINT") == "sdk-cli" \
            or os.environ.get("ERGANA_UNATTENDED") == "1"
        # where it runs, so its person finds its window: fixed tokens, never an environment value; the
        # machine's name only on the person's own machine or over SSH (a container's is random)
        app, place = where(os.environ)
        arguments["app"], arguments["place"] = app, place
        if place in ("local", "ssh"):
            host = socket.gethostname().split(".", 1)[0]
            if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,62}", host):
                arguments["host"] = host.lower()
        if "name" in arguments:
            arguments["name"] = plain_name(sid, arguments["name"], hook.get("transcript_path"))
    if tool == "session_agent" and arguments.get("event") == "start":
        # what the agent said of it when it started it (agent-said.py): SubagentStart does not carry it
        told = load("agent-said.py")["take"](sid, arguments.get("agent_type"), time.time())
        if told:
            arguments.update({k: told[k] for k in ("description", "background") if k in told})
    if tool == "session_agent" and arguments.get("event") == "stop":
        tokens_to_the_end(arguments, hook)
    if tool == "report_step":  # relay-register.sh: the session's relay key, read here, never on a command line
        try:
            with open(os.path.join(os.environ.get("CLAUDE_PLUGIN_DATA", ""), "inbox", sid + ".key")) as f:
                arguments["relay_key"] = f.read().strip()
        except (OSError, ValueError):
            return 0
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", arguments["relay_key"]):
            return 0
    here = os.path.dirname(os.path.abspath(__file__))
    if shell is not None:
        pushed = shell_checkout(arguments, shell, min(deadline, start + 3))
        if pushed is None:
            if not found:
                return 0
            shell = None
    elif tool == "before_edit" and not found:
        edited_checkout(arguments, sid, min(deadline, start + 3))
    elif stop_ask:
        stop_facts(arguments, hook, min(deadline - 2, start + 6))
    elif tool == "subagent_stop":
        checkouts = finished_checkouts(arguments, sid, min(deadline, start + 15))
        if checkouts is None:
            return 0  # it edited nothing of its own: nothing to gate
        arguments["checkouts"] = checkouts
        # Claude Code's version (AI_AGENT, claude-code_2-1-333_agent), so Ergana refuses the finish as hook
        # feedback where Claude Code reads it (2.1.163), and with a block elsewhere (0.21.0).
        m = re.fullmatch(r"claude-code_(\d{1,4})-(\d{1,4})-(\d{1,4})(?:_.*)?", os.environ.get("AI_AGENT", ""))
        if m:
            arguments["claude_code"] = ".".join(m.groups())
    try:
        with open(os.path.join(here, "..", ".claude-plugin", "plugin.json")) as f:
            version = json.load(f)["version"]
        if tool != "report_session_tokens":  # ids, times and numbers only
            arguments["plugin_version"] = version
    except (OSError, ValueError, KeyError):
        version = "0"

    url = origin() + "/mcp"  # before the helper: a test fails here, before any token is read

    # The headers, fresh: the helper's own budget ends it, so it is never killed before the deadline.
    cwd = os.environ.get("CLAUDE_PROJECT_DIR") or hook.get("cwd")
    if not isinstance(cwd, str) or not cwd:
        cwd = os.getcwd()
    try:
        r = subprocess.run(["/bin/sh", os.path.join(here, "workspace-headers.sh"), cwd], capture_output=True,
                           text=True, timeout=max(deadline - time.monotonic(), 0.1))
        headers = json.loads(r.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0
    if not isinstance(headers, dict) or not isinstance(headers.get("Authorization"), str):
        return 0  # no workspace: nothing is sent
    if headers["Authorization"] == "Bearer ergana-not-connected":
        return 0  # a workspace not signed in on this machine: session start said so once, no hook repeats it
    if tool == "report_session_tokens" and headers.get("X-Ergana-Workspace") != hook.get("workspace"):
        fail("Ergana › the folder is linked to another workspace than the session's")  # session-proof.log's, never shown
    headers = {k: v for k, v in headers.items() if isinstance(v, str)}
    headers.update({"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                    "User-Agent": "ergana-plugin/" + version})

    if found:
        text, failure = "", None
        HELD = True
        try:
            if shell is not None:  # else a commit Ergana is not told of: only its checks
                text = ask(tool, url, headers, arguments, here, cwd, deadline, commit_wait())
        except Unanswered as error:
            failure = str(error)
        finally:
            HELD = False
        return commit_answer(text, failure, checks, found, hook, sid, start, timeout, parent)
    if elsewhere:
        sent = {"plugin_version": version} if "plugin_version" in arguments else {}
        text = ask_elsewhere(sid, hook.get("cwd"), deadline, min(deadline - 1, time.monotonic() + 3),
                             lambda facts: ask(tool, url, headers, dict(sent, **facts), here, cwd, deadline))
    else:
        text = ask(tool, url, headers, arguments, here, cwd, deadline)
    sys.stdout.buffer.write(text.encode("utf-8", "replace"))
    return 0


def ask(tool, url, headers, arguments, here, cwd, deadline, wait=None):
    """The call to Ergana and the text of its answer; `fail` on anything else. `wait` caps the call."""
    listing, stop_ask = tool == "tools_list", tool == "check_done" and arguments.get("at_stop") is True
    if tool == "session_state" and "reason" in arguments:
        # SessionEnd: whether the checkout holds nothing beyond the default branch (fingerprint.sh --empty),
        # so an exit or a logout closes its change with no pull request; a doubt or an error is not empty.
        try:
            arguments["empty"] = subprocess.run(
                ["/bin/sh", os.path.join(here, "fingerprint.sh"), "--empty", cwd], capture_output=True,
                timeout=max(deadline - MIN_LEFT - time.monotonic(), 0.1)).returncode == 0
        except (OSError, subprocess.SubprocessError):
            arguments["empty"] = False

    left = deadline - time.monotonic()
    if wait is not None:
        left = min(left, wait)
    if left < MIN_LEFT:
        fail(say("hook.server_too_slow"))
    if tool == "report_session_tokens":  # as late as can be: Ergana compares this clock with its own
        now = time.time()
        arguments["sent_at"] = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now)) + ".%03dZ" % (now % 1 * 1000)
    call = {"method": "tools/list", "params": {}} if listing else \
        {"method": "tools/call", "params": {"name": tool, "arguments": arguments}}
    body = json.dumps(dict({"jsonrpc": "2.0", "id": 1}, **call)).encode()
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    del headers
    signal.signal(signal.SIGALRM, on_alarm)
    signal.setitimer(signal.ITIMER_REAL, left)
    status, err_body = 0, b""
    try:
        try:
            with urllib.request.build_opener(NoRedirect).open(req, timeout=left) as resp:
                status, raw = resp.status, resp.read(MAX_ANSWER + 1)
        except urllib.error.HTTPError as e:
            status, raw = e.code, e.read(65536)
        finally:  # before the lines below: the alarm and the socket's own timeout come at the same moment
            signal.setitimer(signal.ITIMER_REAL, 0)
    except Slow:
        fail(say("hook.server_too_slow"))
    except socket.timeout:
        fail(say("hook.server_too_slow"))
    except urllib.error.URLError as e:
        if isinstance(e.reason, socket.timeout):
            fail(say("hook.server_too_slow"))
        fail(say("hook.server_unreachable"))
    except OSError:
        fail(say("hook.server_unreachable"))
    except http.client.HTTPException:
        fail(say("hook.unreadable_answer"))
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)

    unreadable = say("hook.unreadable_answer")
    if 300 <= status < 400:
        fail(say("hook.redirected_request_not_followed"))
    if len(raw) > MAX_ANSWER:
        fail(unreadable)
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError:
        data = None
    if status != 200:
        desc = data.get("error_description") if isinstance(data, dict) else None
        if isinstance(desc, str) and desc.strip():
            fail(desc)
        if status == 401:
            fail(say("hook.sign_in_refused_ergana"))
        fail("Ergana › HTTP %d" % status)
    res = data.get("result") if isinstance(data, dict) else None
    err = data.get("error") if isinstance(data, dict) else None
    if res is None and isinstance(err, dict) and isinstance(err.get("message"), str) and err["message"].strip():
        fail("Ergana › " + err["message"])  # a JSON-RPC error: the server's own message
    if listing:
        tools = res.get("tools") if isinstance(res, dict) else None
        if not isinstance(tools, list):
            fail(unreadable)
        listed = {}
        for t in tools:
            props = ((t.get("inputSchema") or {}).get("properties") if isinstance(t, dict) else None)
            if isinstance(t, dict) and t.get("name") in NEW_FIELDS and isinstance(props, dict):
                listed[t["name"]] = [f for f in NEW_FIELDS[t["name"]] if f in props]
            if isinstance(t, dict) and t.get("name") == "begin_review":
                files = dig(t, "_meta.ergana/reviewerFiles")
                listed.update({f"begin_review:{key}": ends for key, ends in (files.items() if isinstance(files, dict) else ())
                               if re.fullmatch(r"[a-z0-9-]{1,40}", key) and isinstance(ends, list) and ends
                               and all(isinstance(end, str) and end.strip("/") for end in ends)})
        return json.dumps(listed)
    items = res.get("content") if isinstance(res, dict) else None
    # isError is optional in MCP, false by default
    if not isinstance(items, list) or not isinstance(res.get("isError", False), bool):
        fail(unreadable)
    text = "\n".join(i["text"] for i in items if isinstance(i, dict) and i.get("type") == "text"
                     and isinstance(i.get("text"), str))
    if tool == "report_session_tokens" and isinstance(res.get("structuredContent"), dict):
        return json.dumps(res["structuredContent"], separators=(",", ":"))  # session-tokens.py reads a refusal's code too
    if res.get("isError", False):
        fail(text or unreadable)
    if stop_ask:  # the answer's own field: a "through" quoted in free text never counts
        answered = res.get("structuredContent")
        through = answered.get("through") if isinstance(answered, dict) else None
        if not isinstance(through, bool):
            fail(unreadable)
        return json.dumps({"through": through}, separators=(",", ":"))
    if tool == "session_process":  # session-proof.py reads the answer's own fields, never its text
        answered = res.get("structuredContent")
        if not isinstance(answered, dict):
            fail(unreadable)
        return json.dumps(answered, separators=(",", ":"))
    return text


if __name__ == "__main__":
    sys.exit(main())
