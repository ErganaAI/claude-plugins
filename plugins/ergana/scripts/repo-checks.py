#!/usr/bin/env python3
"""The list of a repository's own checks, as merged on its default branch (DR-0491.D1).

    repo-checks.py <session folder> [<folder>]    what would be read, as JSON
    repo-checks.py asked | answered                AskUserQuestion's two hooks, the hook input on stdin
    repo-checks.py probe                           SessionStart's input on stdin
    repo-checks.py send                            one commit's report on stdin, started by `gate`

Read from `.ergana` at the commit `refs/remotes/origin/HEAD` names: never from the working copy, the index, another
branch or a look-alike tag, and never from the network. Only a checkout of the session's own repository (the same
git common directory) has checks. With no usable origin/HEAD the state is `unknown`: nothing runs, no count is to
be sent, no setup offered. There is no fallback to another branch.

    check.<name> = <command>               split with shlex, never given to a shell; `{files}` alone is the files
    check.<name>.files = <glob>, <glob>    from the repository's root: `*` and `?` stay in a folder, `**` crosses them
    check.<name>.dir = <folder>            optional: the command runs there, with the files under it only

Other lines are not this script's. Callers load it by its path (with `__file__`) and use `read`, `plan` (one check's command for a
list of changed files), `changed_line` (tells the developer, once, that the merged list changed), `commits` (the
commits of a command line) and `gate` (runs the checks of those commits and says whether they are refused,
DR-0490.D1). A refused commit stays refused until the check passes, or the person allows that one commit in the
question dialog: `asked` and `answered` read their answer (DR-0492.D1).

What Ergana is told goes through ergana-hook.py (fresh headers, DR-0059.D1): the repository's remote URL, names,
results, durations, a count, a commit and its date; never a command, an output, a file name or a path. Each run of
a commit's checks is sent by a detached process (report_repo_checks), so the commit never waits. At session start
`probe` sends how many checks the default branch declares (report_repo_setup) while pack-install.py probes the rule
packs, and prints one of the two answers, the packs' first. A failure is written to checks/report.log in the
plugin's data folder, never shown. Python 3.9, standard library only.
"""
import hashlib
import json
import os
import re
import secrets
import selectors
import shlex
import shutil
import signal
import subprocess
import sys
import time

NAME = re.compile(r"[a-z0-9-]{1,40}")
MAX_CHECKS = 20
MAX_FILES = 2000
#: `.ergana` past this is not a list a person wrote.
MAX_BYTES = 65536
ORIGIN = "refs/remotes/origin/"
FILES = "{files}"
GIT_SECONDS = 2
#: Variables that would point git at another repository than the folder's.
REDIRECTS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
             "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE")


def load_texts():
    """`say` from texts.py beside this script, loaded by its path (`python3 -I` keeps this folder off sys.path)."""
    path = os.path.join(os.path.dirname(os.path.realpath(__file__)), "texts.py")
    scope = {"__name__": "ergana_texts"}
    with open(path, encoding="utf-8") as f:
        exec(compile(f.read(), path, "exec"), scope)  # no __pycache__ in the plugin's folder
    return scope["say"]


say = load_texts()


class Failed(Exception):
    """git did not answer."""


def git(folder, *args, seconds=GIT_SECONDS):
    """(exit status, stdout). No network (no protocol, no lazy fetch) and no replaced objects."""
    env = {k: v for k, v in os.environ.items() if k not in REDIRECTS}
    env.update(GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0",
               GIT_OPTIONAL_LOCKS="0")
    try:
        done = subprocess.run(["git", "-C", folder, *args], capture_output=True, env=env, timeout=seconds)
    except (OSError, subprocess.SubprocessError) as error:
        raise Failed(str(error)) from error
    return done.returncode, done.stdout


def checkout(folder):
    """(top level, git common directory) of the folder's checkout, or None when it is not in one."""
    folder = os.path.realpath(folder)
    status, out = git(folder, "rev-parse", "--show-toplevel", "--git-common-dir")
    lines = os.fsdecode(out).split("\n")
    if status != 0 or len(lines) < 2:
        print("repo-checks: no git checkout at %r" % folder, file=sys.stderr)
        return None
    return os.path.realpath(lines[0]), os.path.realpath(os.path.join(folder, lines[1]))


def merged_commit(top):
    """The commit of the default branch's remote-tracking ref, by full ref names only, or None."""
    status, out = git(top, "symbolic-ref", "--quiet", ORIGIN + "HEAD")
    ref = os.fsdecode(out).strip()
    if status != 0 or not ref.startswith(ORIGIN):
        return None
    # show-ref --verify takes the exact ref: rev-parse would fall back to a tag or a branch of that name.
    status, out = git(top, "show-ref", "--verify", "--hash", ref)
    if status != 0:
        return None
    status, out = git(top, "rev-parse", "--verify", "--quiet", out.decode("ascii").strip() + "^{commit}")
    return out.decode("ascii").strip() if status == 0 else None


def merged_file(top, commit):
    """`.ergana`'s text at the commit, "" when it has none. Raises Failed when it cannot be read."""
    status, out = git(top, "ls-tree", "-l", "--full-tree", commit, "--", ".ergana")
    if status != 0:
        raise Failed("ls-tree")
    if not out:
        return ""
    mode, kind, blob, size = out.split(b"\t")[0].split()
    if kind != b"blob" or not mode.startswith(b"100") or int(size) > MAX_BYTES:
        raise Failed(".ergana is not a small file")
    status, out = git(top, "cat-file", "blob", blob.decode("ascii"))
    if status != 0:
        raise Failed("cat-file")
    try:
        return out.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise Failed(".ergana is not UTF-8") from error


def has_shell_syntax(command):
    """An operator or a substitution a shell would act on: outside quotes, or `$(` and backticks in double ones."""
    quote, i = "", 0
    while i < len(command):
        c = command[i]
        if c == "\\" and quote != "'":
            i += 2
            continue
        if quote:
            if c == quote:
                quote = ""
            elif quote == '"' and (c == "`" or command.startswith("$(", i)):
                return True
        elif c in "'\"":
            quote = c
        elif c in ";&|<>()`" or command.startswith("$(", i):
            return True
        i += 1
    return False


def pattern(glob):
    """The glob as a regular expression over a whole path from the root, or None when it is not one."""
    if glob.startswith("./"):
        glob = glob[2:]
    if not glob or glob.startswith("/") or "{" in glob or "}" in glob:
        return None
    out, i = "", 0
    while i < len(glob):
        c = glob[i]
        end = glob.find("]", i + 2) if c == "[" else -1
        if glob.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
            continue
        if glob.startswith("**", i):
            out, i = out + ".*", i + 2
            continue
        if end != -1:
            inside = glob[i + 1:end].replace("\\", "\\\\")
            if inside.startswith("!"):
                inside = "^/" + inside[1:]
            elif inside.startswith("^"):
                inside = "\\" + inside
            out, i = out + "[" + inside + "]", end + 1
            continue
        out += "[^/]*" if c == "*" else "[^/]" if c == "?" else re.escape(c)
        i += 1
    try:
        re.compile(out, re.DOTALL)
    except re.error:
        return None
    return out


def inside(top, path):
    """Whether the path's real path stays in the checkout."""
    real = os.path.realpath(path)
    return real == top or real.startswith(top + os.sep)


def check_of(top, name, fields):
    """(the check, None) or (None, the key of the reason it does not run). `fields`: key suffix -> values."""
    if not NAME.fullmatch(name):
        return None, "checks.why_name"
    if set(fields) - {"", "files", "dir"}:
        return None, "checks.why_key"
    if any(len(values) > 1 for values in fields.values()):
        return None, "checks.why_twice"
    command = fields.get("", [""])[0]
    if "\0" in command or has_shell_syntax(command):
        return None, "checks.why_shell"
    try:
        words = shlex.split(command)
    except ValueError:
        return None, "checks.why_quote"
    if not words or words[0] == FILES:  # a changed file must never be the program
        return None, "checks.why_command"
    globs = [g.strip() for g in fields.get("files", [""])[0].split(",") if g.strip()]
    if not globs or any(pattern(g) is None for g in globs):
        return None, "checks.why_files"
    folder = ""
    if "dir" in fields:
        given = fields["dir"][0]
        if not given or "\0" in given or os.path.isabs(given) or ".." in given.split("/") \
                or not inside(top, os.path.join(top, given)):
            return None, "checks.why_dir"
        folder = os.path.normpath(given)
        folder = "" if folder == "." else folder
    return {"name": name, "command": words, "files": globs, "dir": folder}, None


def parse(top, text):
    """(the checks that may run, one line per check that may not)."""
    found = {}
    for line in text.split("\n"):
        line = line.strip()
        if not line.startswith("check."):
            continue
        key, equals, value = line.partition("=")
        name, _, field = key.strip()[len("check."):].partition(".")
        # A line with no `=` is a key this syntax does not have.
        found.setdefault(name, {}).setdefault(field if equals else "=", []).append(value.strip())
    checks, lines = [], []
    for position, (name, fields) in enumerate(found.items()):
        check, why = (None, "checks.why_many") if position >= MAX_CHECKS else check_of(top, name, fields)
        if check:
            checks.append(check)
        else:
            shown = name if NAME.fullmatch(name) else ascii(name[:40])[1:-1]
            lines.append(say("checks.invalid") % (shown, say(why)))
    return checks, lines


def lists_checks(top):
    """Whether the working copy's file has a check line: only to say why none runs, never to run one."""
    try:
        with open(os.path.join(top, ".ergana"), "rb") as f:
            return any(line.strip().startswith(b"check.") for line in f.read(MAX_BYTES).split(b"\n"))
    except OSError:
        return False


def read(session_folder, folder):
    """The checks of the checkout at `folder`, for a session opened in `session_folder`:
    {"state", "repository", "top", "commit", "checks", "lines"}. State: `ok`; `elsewhere`, not the session's
    repository (silent); `unknown`, with the line that says why."""
    result = {"state": "elsewhere", "repository": None, "top": None, "commit": None, "checks": [], "lines": []}
    try:
        own, here = checkout(session_folder), checkout(folder)
        if not own or not here or own[1] != here[1]:
            return result
        result.update(state="unknown", top=here[0], repository=here[1])
        commit = merged_commit(here[0])
        if not commit:
            # Silent without a remote named origin (the advice cannot work) and when the working copy's own file
            # lists no check: most repositories have none, and nothing is missing there.
            if lists_checks(here[0]) and git(here[0], "config", "--get", "remote.origin.url")[0] == 0:
                result["lines"] = [say("checks.no_origin_head")]
            return result
        text = merged_file(here[0], commit)
    except Failed as error:
        print("repo-checks: %s" % error, file=sys.stderr)
        result.update(state="unknown", lines=[say("checks.unreadable")])
        return result
    checks, lines = parse(here[0], text)
    result.update(state="ok", commit=commit, checks=checks, lines=lines)
    return result


def plan(top, check, changed):
    """{"argv", "cwd", "line"} of one check for the changed files (paths from the root). `argv` is None when the
    check does not run: no matching file (silent), or `line` says why."""
    idle = {"argv": None, "cwd": None, "line": None}
    patterns = [re.compile(pattern(g), re.DOTALL) for g in check["files"]]
    under = check["dir"] + "/" if check["dir"] else ""
    matching = [f for f in changed
                if f.startswith(under) and not os.path.isabs(f) and ".." not in f.split("/")
                and any(p.fullmatch(f) for p in patterns) and inside(top, os.path.join(top, f))]
    if not matching:
        return idle
    folder = os.path.join(top, check["dir"]) if check["dir"] else top
    if not os.path.isdir(folder) or not inside(top, folder):
        return dict(idle, line=say("checks.invalid") % (check["name"], say("checks.why_dir")))
    argv = check["command"]
    if FILES in argv:
        there = ["./" + f[len(under):] for f in matching if os.path.isfile(os.path.join(top, f))]
        if not there:  # deleted files only
            return idle
        if len(there) > MAX_FILES:
            return dict(idle, line=say("checks.too_many_files") % check["name"])
        argv = [word for part in argv for word in (there if part == FILES else [part])]
    return {"argv": list(argv), "cwd": folder, "line": None}


def changed_line(result, data):
    """The line saying the merged list differs from the one last seen on this machine for this repository,
    once; None otherwise. `data`: the plugin's data folder, where that list is kept."""
    if result["state"] != "ok":
        return None
    if not data:
        print("repo-checks: no data folder, the list of checks is not compared", file=sys.stderr)
        return None
    now = {c["name"]: [c["command"], c["files"], c["dir"]] for c in result["checks"]}
    path = os.path.join(data, "checks", hashlib.sha256(os.fsencode(result["repository"])).hexdigest() + ".json")
    before = {}
    try:
        with open(path, encoding="utf-8") as f:
            before = json.load(f)
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as error:
        print("repo-checks: %s" % error, file=sys.stderr)
    if before == now:
        return None
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(now, f)
        os.replace(path + ".tmp", path)
    except OSError as error:  # the line shows again next time
        print("repo-checks: %s" % error, file=sys.stderr)
    old = before if isinstance(before, dict) else {}
    names = [name for name in now if old.get(name) != now[name]]
    return say("checks.list_changed") % ", ".join(names) if names else say("checks.list_shrunk")

# --- the commits of a command line -----------------------------------------------------------------------------

HEREDOC = re.compile(r"(?<!<)<<(?!<)-?\s*\\?['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?")
ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\+?=")
#: Words that may stand before the command of a segment.
LEADING = {"then", "do", "else", "elif", "if", "while", "until", "!", "{", "}", "time", "env", "command", "nohup", "exec"}
#: git's global options whose value is the next word.
GLOBAL_VALUES = {"-C", "-c"}
GLOBAL_FLAGS = {"--no-pager", "--paginate", "-p", "-P"}
#: `git commit`'s options whose value is the next word when it is not attached.
COMMIT_VALUES = {"--message", "--file", "--reuse-message", "--reedit-message", "--fixup", "--squash", "--author",
                 "--date", "--template", "--cleanup", "--trailer"}
SHORT_VALUES = "mFCct"


def without_heredocs(command):
    kept, end = [], None
    for line in command.split("\n"):
        if end is not None:
            if line.strip() == end:
                end = None
            continue
        kept.append(line)
        found = HEREDOC.search(line)
        if found:
            end = found.group(1)
    return "\n".join(kept)


def closing(text, start):
    """The index of the `)` that closes the `$(` whose content starts at `start`, or the end of the text."""
    depth, quote, i = 1, "", start
    while i < len(text):
        c = text[i]
        if c == "\\" and quote != "'":
            i += 2
            continue
        if quote:
            quote = "" if c == quote else quote
        elif c in "'\"":
            quote = c
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if not depth:
                return i
        i += 1
    return len(text)


def tokens(text, inner):
    """The command's words and operators: ("word", value, literal) and ("op", one of ; & | ( )). Redirections and
    comments are left out. A word is not literal when a shell would change it (a variable, a substitution, a glob);
    what a `$(...)` holds is added to `inner`."""
    out, word, literal, redirect, quote, i = [], None, True, False, "", 0

    def end():
        nonlocal word, literal, redirect
        if word is not None:
            if not redirect:
                out.append(("word", word, literal))
            word, literal, redirect = None, True, False

    while i < len(text):
        c = text[i]
        if quote == "'":
            if c == "'":
                quote = ""
            else:
                word += c
        elif c == "\\":
            if i + 1 < len(text) and text[i + 1] != "\n":
                word = (word or "") + (text[i + 1] if not quote or text[i + 1] in '"\\$`' else c + text[i + 1])
            i += 1
        elif text.startswith("$(", i):
            stop = closing(text, i + 2)
            inner.append(text[i + 2:stop])
            word, literal, i = (word or ""), False, stop
        elif quote:
            if c == '"':
                quote = ""
            else:
                literal = literal and c not in "$`"
                word += c
        elif c in "'\"":
            quote, word = c, word or ""
        elif c in " \t":
            end()
        elif c == "#" and word is None:
            while i + 1 < len(text) and text[i + 1] != "\n":
                i += 1
        elif c in "<>" or (c == "&" and text.startswith("&>", i)):
            if word is not None and word.isdigit():
                word = None  # the descriptor of `2>&1`
            end()
            while i + 1 < len(text) and text[i + 1] in "<>&|":
                i += 1
            redirect = True
        elif c in ";&|()\n":
            end()
            redirect = False
            out.append(("op", ";" if c == "\n" else c))
        else:
            literal = literal and c not in "$`*?[{"
            word = (word or "") + c
        i += 1
    end()
    return out


def folder_after(here, word, literal):
    """The folder a `cd` or `-C` with this word leads to from `here`, or None when the text does not tell."""
    if word == "~" or word.startswith("~/"):
        word = os.path.expanduser(word)
    if not literal or word == "-" or word.startswith("~"):
        return None
    if os.path.isabs(word):
        return os.path.normpath(word)
    return None if here is None else os.path.normpath(os.path.join(here, word))


def commit_options(words):
    """{"all", "include", "paths"} of the words after `git commit`."""
    taken = {"all": False, "include": False, "paths": []}
    i = 0
    while i < len(words):
        word = words[i]
        if word == "--":
            taken["paths"] += words[i + 1:]
            break
        if word.startswith("--"):
            taken["all"] = taken["all"] or word == "--all"
            taken["include"] = taken["include"] or word == "--include"
            i += 1 if word in COMMIT_VALUES else 0
        elif word.startswith("-") and len(word) > 1:
            for position, letter in enumerate(word[1:], 1):
                if letter in SHORT_VALUES:
                    i += 1 if position == len(word) - 1 else 0
                    break
                if letter in "Su":  # an optional value, attached only
                    break
                taken["all"] = taken["all"] or letter == "a"
                taken["include"] = taken["include"] or letter == "i"
        else:
            taken["paths"].append(word)
        i += 1
    return taken


def commits(command, base, depth=0):
    """The `git commit`s of a command line, in order: {"folder", "all", "include", "paths", "adds"}, `adds` being
    the `git add`s before it, each (folder, words after `add`). A commit whose folder the text does not tell is
    left out."""
    if not isinstance(command, str) or depth > 3:
        return []
    found, adds, here, outer, words, inner = [], [], base, [], [], []

    def segment():
        nonlocal here
        values = list(words)
        del words[:]
        while values and (values[0][0] in LEADING or ASSIGNMENT.match(values[0][0])):
            values.pop(0)
        if not values:
            return
        name = os.path.basename(values[0][0])
        if name == "cd":
            args = [v for v in values[1:] if v[0] == "-" or not v[0].startswith("-")]
            here = folder_after(here, *args[0]) if args else os.path.expanduser("~")
        elif name in ("pushd", "popd"):
            here = None
        elif name in ("sh", "bash", "zsh"):
            for i, (value, _) in enumerate(values[1:-1], 1):
                if value.startswith("-") and not value.startswith("--") and "c" in value:
                    found.extend(commits(values[i + 1][0], here, depth + 1))
                    break
        elif name == "git":
            where, i = here, 1
            while i < len(values) and values[i][0].startswith("-"):
                if values[i][0] in GLOBAL_VALUES and i + 1 < len(values):
                    if values[i][0] == "-C":
                        where = folder_after(where, *values[i + 1])
                    i += 2
                elif values[i][0] in GLOBAL_FLAGS:
                    i += 1
                else:
                    return
            if i >= len(values):
                return
            verb, rest = values[i][0], [v[0] for v in values[i + 1:]]
            if verb not in ("add", "commit"):
                return
            if where is None:  # as the hook's own reading of the command: a folder held in a variable is not read
                return
            if verb == "add":
                adds.append((where, rest))
            else:
                found.append(dict(commit_options(rest), folder=where, adds=list(adds)))

    for token in tokens(without_heredocs(command), inner):
        if token[0] == "word":
            words.append(token[1:])
            continue
        segment()
        if token[1] == "(":
            outer.append(here)
        elif token[1] == ")" and outer:
            here = outer.pop()
    segment()
    for text in inner:
        found.extend(commits(text, base, depth + 1))
    return found


# --- the files, the state and the memory -----------------------------------------------------------------------

#: The whole run's limit, listing and hashing included, and the checks running at once.
BUDGET_SECONDS = 60
PARALLEL = 4
MAX_OUTPUT = 1024 * 1024
SHOWN_OUTPUT = 4000
REMEMBERED = 20
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


def read_git(folder, ends, *args):
    """git's stdout, inside the run's limit. Raises Failed."""
    left = ends - time.monotonic()
    if left <= 0:
        raise Failed("out of time")
    status, out = git(folder, *args, seconds=left)
    if status != 0:
        raise Failed("git " + args[0])
    return out


def names(folder, ends, *args):
    return [os.fsdecode(n) for n in read_git(folder, ends, *args).split(b"\0") if n]


def head_of(top, ends):
    status, out = git(top, "rev-parse", "--verify", "--quiet", "HEAD", seconds=max(ends - time.monotonic(), 0.01))
    return out.decode("ascii").strip() if status == 0 else None


DIFF = ("diff", "--name-only", "--no-renames", "--no-relative", "--no-ext-diff", "-z")


def added(folder, words, ends):
    """(tracked, untracked) files a `git add` with these words would add."""
    flags = [w for w in words[:words.index("--") if "--" in words else len(words)] if w.startswith("-")]
    short = "".join(f[1:] for f in flags if not f.startswith("--"))
    specs = [w for i, w in enumerate(words) if w != "--" and (w not in flags or "--" in words[:i])]
    update = "u" in short or "--update" in flags
    if "n" in short or "--dry-run" in flags:
        return [], []
    if not specs and (update or "A" in short or "--all" in flags):
        specs = [":/"]
    if not specs:
        return [], []
    tracked = names(folder, ends, *DIFF, "--", *specs)
    if update:
        return tracked, []
    ignore = [] if "f" in short or "--force" in flags else ["--exclude-standard"]
    return tracked, names(folder, ends, "ls-files", "-z", "--others", "--full-name", *ignore, "--", *specs)


def taken(top, commit, ends):
    """The files the commit takes, from the root, deleted ones included. Raises Failed."""
    base = head_of(top, ends) or EMPTY_TREE
    tracked, untracked = set(), set()
    for folder, words in commit["adds"]:
        if checkout(folder) is None or checkout(folder)[0] != top:
            continue
        more, new = added(folder, words, ends)
        tracked.update(more)
        untracked.update(new)
    paths, folder = commit["paths"], commit["folder"]
    if paths and not commit["include"]:  # only those, as git does
        matched = set(names(folder, ends, "ls-files", "-z", "--others", "--full-name", "--", *paths))
        return set(names(folder, ends, *DIFF, base, "--", *paths)) | (untracked & matched)
    files = set(names(top, ends, *DIFF, "--cached")) | tracked | untracked
    if commit["all"]:
        files.update(names(top, ends, *DIFF))
    if paths:
        files.update(names(folder, ends, *DIFF, "--", *paths))
    return files


def state_of(top, files, checks, ends):
    """The hash of HEAD, the diff, the untracked files, the files taken and the merged list; None when any of it
    could not be read, which counts as changed."""
    total = hashlib.sha256()

    def add(part):
        total.update(b"%d:" % len(part) + part)

    diff = ("diff", "--binary", "--no-ext-diff", "--no-textconv")
    try:
        head = head_of(top, ends)
        add(os.fsencode(top))
        add((head or "").encode("ascii"))
        add(read_git(top, ends, *diff, head or EMPTY_TREE))
        add(read_git(top, ends, *diff, "--cached"))
        # a nested checkout is an untracked "dir/", which is left out (fingerprint.sh)
        untracked = [n for n in names(top, ends, "ls-files", "-z", "--others", "--exclude-standard")
                     if not n.endswith("/")]
        add(os.fsencode("\0".join(untracked)))
        # a link counts as where it points, as git stores it: hash-object fails on one to a folder or to nothing
        links = [n for n in untracked if os.path.islink(os.path.join(top, n))]
        add(b"\0".join(os.fsencode(os.readlink(os.path.join(top, n))) for n in links))
        plain = [n for n in untracked if n not in set(links)] if links else untracked
        for i in range(0, len(plain), 200):
            add(read_git(top, ends, "hash-object", "--", *plain[i:i + 200]))
        add(os.fsencode("\0".join(sorted(files))))
        add(json.dumps(checks, sort_keys=True).encode())
    except (Failed, OSError) as error:
        print("repo-checks: %s" % error, file=sys.stderr)
        return None
    return total.hexdigest()


def state_folder():
    data = os.environ.get("CLAUDE_PLUGIN_DATA")
    return os.path.join(data, "checks", "state") if data else None


def state_path(top):
    folder = state_folder()
    return os.path.join(folder, hashlib.sha256(os.fsencode(top)).hexdigest() + ".json") if folder else None


def recall(path):
    """A checkout's memory: {"passed": [state], "standing": {check: its failure}, "question", "yes"}."""
    memory = {}
    if path:
        try:
            with open(path, encoding="utf-8") as f:
                memory = json.load(f)
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as error:
            print("repo-checks: %s" % error, file=sys.stderr)
    if not isinstance(memory, dict):
        memory = {}
    memory.setdefault("passed", [])
    memory.setdefault("standing", {})
    return memory


def keep(path, memory):
    if not path:
        print("repo-checks: no data folder, nothing is remembered", file=sys.stderr)
        return
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        temporary = "%s.%d" % (path, os.getpid())
        with open(temporary, "w", encoding="utf-8") as f:
            json.dump(memory, f)
        os.replace(temporary, path)
    except OSError as error:
        print("repo-checks: %s" % error, file=sys.stderr)


def marker(top, ends):
    """What changes when HEAD moves, a move back to the same commit included: HEAD and its reflog's size."""
    status, out = git(top, "rev-parse", "--git-path", "logs/HEAD", seconds=max(ends - time.monotonic(), 0.01))
    try:
        size = os.path.getsize(os.path.join(top, os.fsdecode(out).strip())) if status == 0 else 0
    except OSError:
        size = 0
    return [head_of(top, ends), size]


# --- running the checks ----------------------------------------------------------------------------------------

#: What a runner says when it cannot find the program it was asked to run, as whole lines.
UV_MISSING = re.compile(r"error: Failed to spawn: `?([^`\n]+?)`?")
PNPM_CODE = "ERR_PNPM_RECURSIVE_EXEC_FIRST_FAIL"
PNPM_MISSING = re.compile(r"(?:\s*\u00d7\s+|\s*%s\s+)?Command \"([^\"]+)\" not found\s*" % PNPM_CODE)
PNPM_HEAD = re.compile(r"(?:Error:)?\s*%s(?:\s+Command \"[^\"]+\" not found)?\s*" % PNPM_CODE)
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def check_env():
    """A check's environment: no ERGANA_* variable, and runners that install nothing."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("ERGANA_") and k not in REDIRECTS}
    env.update(UV_NO_SYNC="1", UV_OFFLINE="1",
               # pnpm installs before a run unless told not to: pnpm 10 reads the first name, 11 on the second
               npm_config_verify_deps_before_run="false", pnpm_config_verify_deps_before_run="false")
    return env


def found(program, folder, env):
    """Whether the program can be found before the run."""
    if os.sep in program:
        path = os.path.join(folder, program)
        return os.path.isfile(path) and os.access(path, os.X_OK)
    return shutil.which(program, path=env.get("PATH")) is not None


def says_missing(argv, output):
    runner = os.path.basename(argv[0])
    lines = ANSI.sub("", output).split("\n")
    if runner == "uv" and "run" in argv:
        return any((m := UV_MISSING.fullmatch(line.rstrip())) and m.group(1) in argv for line in lines)
    if runner == "pnpm" and any(PNPM_HEAD.fullmatch(line) for line in lines):
        return any((m := PNPM_MISSING.fullmatch(line)) and m.group(1) in argv for line in lines)
    return False


def kill_group(process):
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass  # nothing of it is left


def drain(running, selector, key):
    """Read what one check wrote, keeping its last MAX_OUTPUT bytes."""
    one = running[key]
    try:
        chunk = os.read(one["pipe"], 65536)
    except BlockingIOError:
        return False
    if not chunk:
        selector.unregister(one["pipe"])
        one["open"] = False
        return False
    one["output"] += chunk
    del one["output"][:-MAX_OUTPUT]
    return True


def run(planned, ends, parent, spent=None):
    """Run the planned checks, {name: {"argv", "cwd"}}, four at a time until `ends`: {name: (result, output)},
    result being pass, fail, missing, slow or unstarted. `spent` gets each started check's milliseconds. Every check has its own process group, killed at the
    limit, on SIGTERM and when the hook's parent goes away."""
    env, results, waiting, running = check_env(), {}, list(planned.items()), {}
    stopped = []
    spent = {} if spent is None else spent

    def clock(name):
        spent[name] = min(int((time.monotonic() - running[name]["started"]) * 1000), MAX_DURATION_MS)

    handled = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)
    before = {s: signal.signal(s, lambda number, frame: stopped.append(number)) for s in handled}
    selector = selectors.DefaultSelector()
    try:
        while (waiting or running) and not stopped and os.getppid() == parent and time.monotonic() < ends:
            while waiting and len(running) < PARALLEL:
                name, one = waiting.pop(0)
                if not found(one["argv"][0], one["cwd"], env):
                    results[name] = ("missing", "")
                    continue
                try:
                    process = subprocess.Popen(one["argv"], cwd=one["cwd"], env=env, stdin=subprocess.DEVNULL,
                                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                               start_new_session=True)
                except (OSError, ValueError) as error:
                    results[name] = ("unstarted", str(error))
                    continue
                pipe = process.stdout.fileno()
                os.set_blocking(pipe, False)
                running[name] = {"process": process, "pipe": pipe, "open": True, "output": bytearray(),
                                 "argv": one["argv"], "started": time.monotonic()}
                selector.register(pipe, selectors.EVENT_READ, name)
            for key, _ in selector.select(0.05):
                drain(running, selector, key.data)
            if not selector.get_map():
                time.sleep(0.01)
            for name, one in list(running.items()):
                status = one["process"].poll()
                if status is None:
                    continue
                clock(name)
                kill_group(one["process"])  # what it left running
                until = time.monotonic() + 0.5
                while one["open"] and time.monotonic() < until:
                    if not drain(running, selector, name):
                        time.sleep(0.005)
                if one["open"]:
                    selector.unregister(one["pipe"])
                one["process"].stdout.close()
                del running[name]
                output = one["output"].decode("utf-8", "replace")
                if status == 0:
                    results[name] = ("pass", output)
                elif status in (126, 127) or (status > 0 and says_missing(one["argv"], output)):
                    results[name] = ("missing", output)
                else:  # ended by a signal: it did not finish
                    results[name] = ("fail" if status > 0 else "slow", output)
    finally:
        for name, one in running.items():
            clock(name)
            kill_group(one["process"])
            one["process"].wait()
            one["process"].stdout.close()
        selector.close()
        for number, handler in before.items():
            signal.signal(number, handler)
    if stopped or os.getppid() != parent:
        sys.exit(1)  # nobody waits for the answer
    for name in planned:
        results.setdefault(name, ("slow", ""))
    return results


# --- the person's yes (DR-0492.D1) -----------------------------------------------------------------------------

def the_question(failing, code):
    """AskUserQuestion's one question, in the person's language."""
    return {"header": say("checks.ask_header"),
            "question": say("checks.ask_question") % (", ".join(failing), code),
            # the safe answer first: it is the one a reflex Enter takes
            "options": [{"label": say("checks.ask_keep"), "description": say("checks.ask_keep_text")},
                        {"label": say("checks.ask_allow"), "description": say("checks.ask_allow_text")}],
            "multiSelect": False}


def pending(session):
    """[(path, memory)] of the checkouts with a question of this session not yet answered."""
    folder = state_folder()
    try:
        files = sorted(os.listdir(folder)) if folder else []
    except FileNotFoundError:
        return []
    out = []
    for name in files:
        if name.endswith(".json"):
            path = os.path.join(folder, name)
            memory = recall(path)
            if (memory.get("question") or {}).get("session") == session:
                out.append((path, memory))
    return out


def asked_questions(value):
    questions = value.get("questions") if isinstance(value, dict) else None
    return [q for q in questions if isinstance(q, dict)] if isinstance(questions, list) else []


def concerns(questions, question):
    """Whether this call is about that question, altered or not."""
    code, labels = question["code"], {o["label"] for o in question["served"]["options"]}
    for one in questions:
        options = one.get("options") if isinstance(one.get("options"), list) else []
        if code in json.dumps(one) or labels & {str(o.get("label")) for o in options if isinstance(o, dict)}:
            return True
    return False


def asked(hook):
    """PreToolUse on AskUserQuestion: keep whether this call already held an answer."""
    given, call = hook.get("tool_input"), hook.get("tool_use_id")
    for path, memory in pending(hook.get("session_id")):
        question = memory["question"]
        if isinstance(call, str) and concerns(asked_questions(given), question):
            question.setdefault("asked", {})[call] = bool(given.get("answers") or given.get("response"))
            keep(path, memory)


def differences(questions, served):
    """The parts of the call that are not word for word the stored ones, by name."""
    if len(questions) != 1:
        return ["it is not the only question of the call"]
    one = questions[0]
    out = [part for part in ("header", "question") if one.get(part) != served[part]]
    if bool(one.get("multiSelect")):
        out.append("single choice")
    options = one.get("options") if isinstance(one.get("options"), list) else []
    if len(options) != 2 or not all(isinstance(o, dict) for o in options):
        out.append("the list of options")
    else:
        for part in ("label", "description"):
            if any(o.get(part) != s[part] for o, s in zip(options, served["options"])):
                out.append("option " + part)
        if any(set(o) - {"label", "description"} for o in options):
            out.append("an option's extra part")
    if set(one) - {"header", "question", "options", "multiSelect"}:
        out.append("an extra part")
    return ["%s differs" % part for part in out]


def answered(hook):
    """PostToolUse on AskUserQuestion: what to tell the agent, or None when the call is none of ours. The yes is
    taken from the tool's response only."""
    given, response = hook.get("tool_input"), hook.get("tool_response")
    for path, memory in pending(hook.get("session_id")):
        question = memory["question"]
        questions = asked_questions(given)
        if not concerns(questions + asked_questions(response), question):
            continue
        served = question["served"]
        problems = differences(questions, served)
        if not problems:
            problems = differences(asked_questions(response), served)
        filled = question.get("asked", {}).get(hook.get("tool_use_id"))
        if filled is None:
            problems.append("the question was not seen before it was asked")
        elif filled:
            problems.append("an answer was already filled in")
        response = response if isinstance(response, dict) else {}
        marks = sorted(set(response) - {"questions", "answers", "annotations"})
        if marks:
            problems.append("it is not marked as the person's own answer (%s)" % ", ".join(marks))
        if not problems and response.get("answers") != {served["question"]: served["options"][1]["label"]}:
            problems.append("the person did not choose the allowing option")
        if problems:
            return say("checks.answer_refused") % "; ".join(problems)
        memory["yes"] = {"session": question["session"], "state": question["state"], "head": None,
                         "checks": question["checks"]}
        del memory["question"]
        keep(path, memory)
        return say("checks.answer_allows")
    return None


# --- what Ergana is told ---------------------------------------------------------------------------------------

#: The server's words for a check's result.
RESULTS = {"pass": "passed", "fail": "failed", "slow": "timed_out", "missing": "missing", "unstarted": "error"}
MAX_DURATION_MS = 90000
#: A remote that is a URL or `host:path`: a folder of this machine used as origin is never sent.
REMOTE = re.compile(r"(?:https?|ssh|git)://[^/\s]+/\S+|(?:[\w.-]+@)?[\w.-]{2,}:(?!//)[^\s\\]+")
#: The whole session-start report, from its first call: the pack probe's own limit.
PROBE_SECONDS = 5
SEND_SECONDS = 20
MAX_LOG = 65536


def remote_url(top):
    """The origin URL to send, its credentials dropped, or None."""
    try:
        status, out = git(top, "remote", "get-url", "origin")
    except Failed as error:
        log(error)
        return None
    url = re.sub(r"^([a-z+]+://)[^/@]*@", r"\1", os.fsdecode(out).strip())
    return url if status == 0 and len(url) <= 500 and REMOTE.fullmatch(url) else None


def log(line):
    """A failure of a report: kept in the plugin's data folder, never shown."""
    print("repo-checks: %s" % line, file=sys.stderr)
    data = os.environ.get("CLAUDE_PLUGIN_DATA")
    if not data or not os.path.isdir(data):
        return
    path = os.path.join(data, "checks", "report.log")
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        full = os.path.exists(path) and os.path.getsize(path) > MAX_LOG
        with open(path, "w" if full else "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), str(line).strip()[:300]))
    except OSError as error:
        print("repo-checks: %s" % error, file=sys.stderr)


def script(name):
    return os.path.join(os.path.dirname(os.path.realpath(__file__)), name)


def tell(tool, timeout, fields, session, folder, hard):
    """Ergana's answer to one call through ergana-hook.py, "" when it says nothing; None, and logged, when the call
    failed."""
    keys = ["%s=.sent.%s" % (key, key) for key in fields]
    body = json.dumps({"session_id": session, "cwd": folder, "sent": fields})
    try:
        done = subprocess.run([sys.executable, "-I", script("ergana-hook.py"), tool, str(timeout)] + keys,
                              input=body, capture_output=True, text=True, timeout=hard)
    except (OSError, subprocess.SubprocessError) as error:
        log("%s: %s" % (tool, type(error).__name__))
        return None
    if done.returncode != 0:
        log("%s: %s" % (tool, done.stderr.strip()))
        return None
    return done.stdout


def send_report(folder, session, top, outcome, checks):
    """Start the process that reports one run of a commit's checks, and do not wait for it."""
    repo = remote_url(top)
    if not repo:
        return
    report = {"session_id": session, "cwd": folder,
              "report": {"repo": repo, "outcome": outcome, "checks": checks}}
    try:
        child = subprocess.Popen([sys.executable, "-I", os.path.realpath(__file__), "send"], stdin=subprocess.PIPE,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        child.stdin.write(json.dumps(report).encode())
        child.stdin.close()
    except OSError as error:
        log(error)


def send():
    given = json.loads(sys.stdin.read())
    tell("report_repo_checks", SEND_SECONDS, given["report"], given["session_id"], given["cwd"], SEND_SECONDS + 5)
    return 0


def setup(raw, ends):
    """What Ergana says of the checks of the session's repository at its start, or None: nothing is sent when the
    merged list cannot be told."""
    try:
        hook = json.loads(raw)
        session, cwd = hook["session_id"], hook["cwd"]
    except (ValueError, KeyError, TypeError) as error:
        log("probe: %s" % type(error).__name__)
        return None
    if not isinstance(session, str) or not isinstance(cwd, str) or not os.path.isdir(cwd):
        return None
    folder = os.environ.get("CLAUDE_PROJECT_DIR") or cwd
    result = read(folder, cwd)
    repo = remote_url(result["top"]) if result["state"] == "ok" else None
    if not repo:
        return None
    try:
        status, date = git(result["top"], "log", "-1", "--format=%cI", result["commit"])
    except Failed as error:
        log(error)
        return None
    left = ends - time.monotonic()
    if status != 0 or left < 1.5:
        log("report_repo_setup: not sent")
        return None
    # declared, the lines that do not run included: a broken list is still a list
    count = min(len(result["checks"]) + len(result["lines"]), MAX_CHECKS)
    fields = {"repo": repo, "checks": count, "commit": result["commit"], "committed_at": date.decode("ascii").strip()}
    out = tell("report_repo_setup", PROBE_SECONDS, fields, session, cwd, left)
    if not out:
        return None
    try:
        said = json.loads(out).get("repo_checks")
    except (ValueError, AttributeError):
        log("report_repo_setup: unreadable answer")
        return None
    return said if isinstance(said, str) and said.strip() else None


def probe(raw):
    """The rule packs' probe and the checks' report at once; one of their answers is printed, the packs' first."""
    ends = time.monotonic() + PROBE_SECONDS
    packs = None
    try:
        packs = subprocess.Popen([sys.executable, "-I", script("pack-install.py"), "probe"], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        packs.stdin.write(raw.encode())
        packs.stdin.close()
    except OSError as error:
        log("pack probe: %s" % error)
    said = setup(raw, ends)
    offered = ""
    if packs:
        offered = packs.stdout.read().decode("utf-8", "replace")
        packs.wait()
    if offered.strip():
        sys.stdout.write(offered)
    elif said:
        print(said)
    return 0


# --- the gate --------------------------------------------------------------------------------------------------

def refusal(failing, standing, question):
    """The agent's text for a refused commit: each failing check, its command and the end of its output."""
    mark = secrets.token_hex(4)
    parts = [say("checks.agent_output") % mark]
    for name, late in failing:
        failure = standing[name]
        note = say("checks.agent_earlier") if late else ""
        parts.append("check %s, command: %s%s\n<tool-output %s>\n%s\n</tool-output %s>"
                     % (name, failure["command"], note, mark, failure["output"], mark))
    if question:
        parts.append(say("checks.agent_ask") + "\n" + json.dumps({"questions": [question]}, ensure_ascii=False))
    return "\n\n".join(parts)


def gate_checkout(folder, top, repository_checks, group, session, lines_in_call, ends, parent, out):
    """One checkout's part of `gate`."""
    path = state_path(top)
    memory = recall(path)
    standing = memory["standing"]
    try:
        files = set()
        for one in group:
            files |= taken(top, one, ends)
    except Failed as error:
        print("repo-checks: %s" % error, file=sys.stderr)
        files = None
    plans, unrun = {}, []
    for check in repository_checks:
        name = check["name"]
        if files is None:  # not listed: only a standing refusal holds
            unrun.append((name, "unlisted"))
            continue
        planned = plan(top, check, sorted(files))
        if planned["argv"]:
            plans[name] = dict(planned, command=shlex.join(check["command"]).replace(shlex.quote(FILES), FILES))
        elif planned["line"]:
            unrun.append((name, "files"))
            out["lines"].append(planned["line"])
    if not plans and not unrun:
        return
    state = None if files is None else state_of(top, files, repository_checks, ends)

    yes = memory.get("yes")
    if yes and yes["head"] is not None and yes["head"] != marker(top, ends):
        del memory["yes"]  # spent: HEAD has moved
        keep(path, memory)
        yes = None
    if yes and lines_in_call == 1 and yes["session"] == session and state is not None and yes["state"] == state:
        if yes["head"] is None:
            yes["head"] = marker(top, ends)
            keep(path, memory)
        out["lines"].append(say("checks.allowed") % ", ".join(yes["checks"]))
        send_report(folder, session, top, "allowed_by_person", [])
        return

    if state is not None and state in memory["passed"]:
        for name in plans:
            standing.pop(name, None)
        keep(path, memory)
        return

    spent = {}
    results = run(plans, ends, parent, spent)
    ran = [{"name": name, "result": RESULTS[results[name][0]], "duration_ms": spent.get(name, 0)}
           for name in plans]
    ran += [{"name": name, "result": "error", "duration_ms": 0} for name, _ in unrun]  # never planned
    failing, warned = [], []
    for name, (result, output) in results.items():
        if result == "pass":
            standing.pop(name, None)
        elif result == "fail":
            standing[name] = {"command": plans[name]["command"], "output": output[-SHOWN_OUTPUT:]}
            failing.append((name, False))
        else:
            unrun.append((name, result))
    for name, why in unrun:
        if name in standing:
            failing.append((name, True))
        elif why != "files":
            warned.append("%s (%s)" % (name, say("checks.run_" + why)))
    if warned:
        out["lines"].append(say("checks.not_run") % ", ".join(warned))
    send_report(folder, session, top, "refused" if failing else "let_through" if unrun else "passed", ran)
    if not failing:
        if not unrun and state is not None:
            memory["passed"] = (memory["passed"] + [state])[-REMEMBERED:]
        keep(path, memory)
        return

    # the state as the run left it, which is what the next commit will see
    state = None if files is None else state_of(top, files, repository_checks, max(ends, time.monotonic() + 2))
    failed = [name for name, _ in failing]
    question = memory.get("question")
    if state is None or not path:
        question = None
    elif not (question and question["state"] == state and question["session"] == session
              and question["checks"] == failed
              and question["served"] == the_question(failed, question["code"])):
        code = secrets.token_hex(3)
        question = {"code": code, "session": session, "state": state, "checks": failed,
                    "served": the_question(failed, code), "asked": {}}
    if question:
        memory["question"] = question
    keep(path, memory)
    out["failed"] += failed
    out["context"].append(refusal(failing, standing, question["served"] if question else None))


def gate(session_folder, session, found_commits, ends, parent):
    """Run the checks of these commits until `ends`: {"deny": the person's line or None, "context": the agent's
    text, "lines": the person's other lines}."""
    out = {"failed": [], "context": [], "lines": []}
    groups = {}
    for one in found_commits:
        if not os.path.isdir(one["folder"]):
            continue
        result = read(session_folder, one["folder"])
        for line in result["lines"]:
            if line not in out["lines"]:
                out["lines"].append(line)
        changed = changed_line(result, os.environ.get("CLAUDE_PLUGIN_DATA"))
        if changed:
            out["lines"].append(changed)
        if result["checks"]:
            groups.setdefault(result["top"], (result["checks"], []))[1].append(one)
    for top, (repository_checks, group) in groups.items():
        gate_checkout(session_folder, top, repository_checks, group, session, len(found_commits), ends, parent, out)
    deny = say("checks.refused") % ", ".join(out["failed"]) if out["failed"] else None
    return {"deny": deny, "context": "\n\n".join(out["context"]), "lines": out["lines"]}


def question_hook(event):
    try:
        hook = json.loads(sys.stdin.read())
    except ValueError as error:
        print("repo-checks: %s" % error, file=sys.stderr)
        return 0
    if not isinstance(hook, dict) or not isinstance(hook.get("session_id"), str):
        return 0
    if event == "asked":
        asked(hook)
        return 0
    told = answered(hook)
    if told:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": told}}))
    return 0


def main(args):
    if not args:
        print("usage: repo-checks.py <session folder> [<folder>] | asked | answered | probe | send", file=sys.stderr)
        return 2
    if args[0] in ("asked", "answered"):
        return question_hook(args[0])
    if args == ["probe"]:
        return probe(sys.stdin.read())
    if args == ["send"]:
        return send()
    print(json.dumps(read(args[0], args[1] if len(args) > 1 else args[0])))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
