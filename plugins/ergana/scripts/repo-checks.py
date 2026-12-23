#!/usr/bin/env python3
"""The list of a repository's own checks, as merged on its default branch (DR-0491.D1).

    repo-checks.py <session folder> [<folder>]    what would be read, as JSON

Read from `.ergana` at the commit `refs/remotes/origin/HEAD` names: never from the working copy, the index, another
branch or a look-alike tag, and never from the network. Only a checkout of the session's own repository (the same
git common directory) has checks. With no usable origin/HEAD the state is `unknown`: nothing runs, no count is to
be sent, no setup offered. There is no fallback to another branch.

    check.<name> = <command>               split with shlex, never given to a shell; `{files}` alone is the files
    check.<name>.files = <glob>, <glob>    from the repository's root: `*` and `?` stay in a folder, `**` crosses them
    check.<name>.dir = <folder>            optional: the command runs there, with the files under it only

Other lines are not this script's. Callers load it by its path (with `__file__`) and use `read`, `plan` (one check's command for a
list of changed files) and `changed_line` (tells the developer, once, that the merged list changed). Nothing here
runs a check. Python 3.9, standard library only.
"""
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys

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


def git(folder, *args):
    """(exit status, stdout). No network (no protocol, no lazy fetch) and no replaced objects."""
    env = {k: v for k, v in os.environ.items() if k not in REDIRECTS}
    env.update(GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0",
               GIT_OPTIONAL_LOCKS="0")
    try:
        done = subprocess.run(["git", "-C", folder, *args], capture_output=True, env=env, timeout=GIT_SECONDS)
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
            # Without a remote named origin the advice cannot work, and nothing was ever merged: silent.
            if git(here[0], "config", "--get", "remote.origin.url")[0] == 0:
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


def main(args):
    if not args:
        print("usage: repo-checks.py <session folder> [<folder>]", file=sys.stderr)
        return 2
    print(json.dumps(read(args[0], args[1] if len(args) > 1 else args[0])))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
