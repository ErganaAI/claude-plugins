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
list of changed files), `changed_line` (tells the developer, once, that the merged list changed), `line_of` (the
commits and the pushes of a command line, #276), `commits`, `carries` and `committed` (what such a push takes), `worth_checking` (those that may have checks), `without_heredocs` and `gate` (runs the checks of those commits and says whether they are refused,
DR-0490.D1). A refused commit stays refused until the check passes, or the person allows that one commit in the
question dialog: `asked` and `answered` read their answer (DR-0492.D1).

What Ergana is told goes through ergana-hook.py (fresh headers, DR-0059.D1): the repository's remote URL, names,
results, durations, a count, a commit and its date; never a command, an output, a file name or a path. Each run of
a commit's checks is sent by a detached process (report_repo_checks), so the commit never waits. At session start
`probe` sends how many checks the default branch declares (report_repo_setup) while pack-install.py probes the rule
packs, and prints one of the two answers, the packs' first; with neither, when pack-install.py's probe says so, the
offer of the demo video tool (demo-video/demo-video.py). The person's waiting Ideation jobs, which the same probe
counts, get their own line before it. A failure is written to checks/report.log in the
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

ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\+?=")
#: Words that may stand before the command of a segment.
LEADING = {"then", "do", "else", "elif", "if", "while", "until", "!", "{", "}"}
#: Programs that run the command after their options, in the same folder: (options alone, options whose value is
#: attached or the next word, whether a duration comes before the command). Any other form is not read through.
WRAPPERS = {"time": ({"-p"}, {"-f", "-o", "--format", "--output"}, False),
            "env": ({"-", "-i", "--ignore-environment"}, {"-u", "--unset"}, False),
            "command": ({"-p"}, set(), False), "builtin": (set(), set(), False),
            "nohup": (set(), set(), False), "exec": ({"-c", "-l"}, {"-a"}, False),
            "nice": (set("-%d" % n for n in range(1, 20)), {"-n", "--adjustment"}, False),
            "stdbuf": (set(), {"-i", "-o", "-e", "--input", "--output", "--error"}, False),
            "timeout": ({"--foreground", "--preserve-status", "-v", "--verbose"},
                        {"-k", "--kill-after", "-s", "--signal"}, True)}
WRAPPERS["gtimeout"] = WRAPPERS["timeout"]
#: The commands `commits` reads itself, and the verbs that add to the index.
READ = {"git", "cd", "pushd", "popd", "eval"}
ADDS = ("add", "stage")
DURATION = re.compile(r"[0-9]+(\.[0-9]*)?[smhd]?")
#: What a push's checks need to judge a commit before it runs (#276): every command of the line up to the push is one of these,
#: used in a way that changes no file and no branch. Anything else, and the line is not judged. STEADY and STEADY_GIT: those
#: that do not fail in ordinary use, so what follows their `&&` runs.
STEADY = {"echo", "printf", "export", "set", "true", ":", "pwd", "date", "sleep", "cd"}
QUIET = STEADY | {"grep", "egrep", "fgrep", "rg", "which", "type", "test", "[", "[[", "ls", "cat", "head", "tail", "wc", "jq",
                  "basename", "dirname"}
FILTERS = {"cat", "head", "tail", "wc"}  # steady behind a pipe
STEADY_GIT = {"add", "stage", "commit", "push", "status", "log", "show", "branch", "checkout", "switch"}
QUIET_GIT = {"status", "log", "show", "diff", "rev-parse", "rev-list", "ls-files", "ls-remote", "describe", "merge-base"}
BRANCH_READS = {"--show-current", "--list", "-l", "-a", "--all", "-r", "--remotes", "-v", "-vv"}
#: git's settings (`-c`) and variables that change nothing of what a commit takes.
QUIET_SETTINGS = ("user.", "color.", "advice.", "gpg.", "commit.gpgsign=", "core.hookspath=", "core.editor=", "core.pager=")
MOVING_VARIABLE = re.compile(r"GIT_(?!AUTHOR_|COMMITTER_|EDITOR|SEQUENCE_EDITOR|PAGER|SSH|TERMINAL_PROMPT|TRACE)\w*\+?=")
#: The options of `git add`, `git commit` and `git push` with which what is taken is known.
ADD_OPTIONS = re.compile(r"-[Aufv]+|--(all|update|force|verbose|)")
COMMIT_OPTIONS = re.compile(
    r"-[aqvsnoieS]*([mFCct].*|S.*|u(no|all|normal)?)?|--(all|quiet|verbose|signoff|no-verify|only|include|edit|no-edit|amend|"
    r"allow-empty|allow-empty-message|reset-author|no-gpg-sign|gpg-sign(=.*)?|no-signoff|no-status|status|)"
    r"|--(message|file|reuse-message|reedit-message|fixup|squash|author|date|template|cleanup|trailer)(=.*)?", re.DOTALL)
PUSH_OPTIONS = re.compile(r"-[ufqvn46]+|--(set-upstream|force|force-with-lease(=.*)?|force-if-includes|quiet|verbose|no-verify|"
                          r"progress|porcelain|tags|follow-tags|atomic|thin|no-thin|dry-run|push-option=.*)")
PUSH_VALUES = {"-o", "--push-option"}
#: How a push names the current branch without its name.
CURRENT_BRANCH = re.compile(r"\$\(\s*git\s+(branch\s+--show-current|rev-parse\s+--abbrev-ref\s+HEAD)\s*\)")
#: Programs that only print or search the words they are given, and those of which it is only sure when they come
#: first: elsewhere such a word may be another program's value (`sudo -u claude git commit`).
PRINTS = {"echo", "printf", "grep", "egrep", "fgrep", "zgrep", "rg", "ag", "ack", "man", "which", "whereis", "tldr",
          "gh"}
PRINTS_FIRST = PRINTS | {"claude", "codex", "gemini", "say", "print", "type", "help", "info", "apropos", "whatis",
                         "logger", "notify-send", "osascript", "glab", "for", "select", "case", "test", "[", "[[",
                         "export", "declare", "typeset", "local", "readonly", "set", "unset", "alias", "unalias",
                         "read", "return", "exit", ":", "true", "false", "ls", "cat", "head", "tail", "wc", "sed",
                         "awk", "jq", "basename", "dirname", "touch", "mkdir", "rm", "cp", "mv"}
SHELLS = ("sh", "bash", "zsh", "dash", "ksh")
#: git's global options whose value is the next word.
GLOBAL_VALUES = {"-C", "-c"}
GLOBAL_FLAGS = {"--no-pager", "--paginate", "-p", "-P", "--no-optional-locks", "--no-advice"}
#: Those that print something instead of running a command, and those that point git elsewhere with the next word.
GLOBAL_PRINTS = {"--help", "-h", "--version", "-v", "--exec-path", "--html-path", "--man-path", "--info-path"}
GLOBAL_ELSEWHERE = {"--git-dir", "--work-tree", "--namespace", "--super-prefix", "--config-env", "--attr-source"}
#: What names the current folder or its checkout's root, and a plain path after it.
CURRENT = re.compile(r"(?:(\$\(\s*git\s+rev-parse\s+--show-toplevel(?:\s+2>\s*/dev/null)?\s*\))"
                     r"|\$\(\s*pwd(?:\s+-[LP])?\s*\)|\$PWD|\$\{PWD\})(/[^$`*?\[{]*)?")
SEQUENCE = re.compile(r"(-?[0-9]{1,9})\.\.(-?[0-9]{1,9})(?:\.\.(-?[0-9]{1,9}))?|([A-Za-z])\.\.([A-Za-z])")
#: More words than this from one word's braces, or braces nested deeper or twice as many: the word is not read.
MAX_WORDS = 1000
MAX_DEPTH = 40
#: `git commit`'s options whose value is the next word when it is not attached.
COMMIT_VALUES = {"--message", "--file", "--reuse-message", "--reedit-message", "--fixup", "--squash", "--author",
                 "--date", "--template", "--cleanup", "--trailer", "--pathspec-from-file"}
SHORT_VALUES = "mFCct"
#: An escape of `$'...'`: octal, \\x, \\u, \\U, \\c, or one character.
ESCAPE = re.compile(r"\\(?:([0-7]{1,3})|x([0-9A-Fa-f]{1,2})|u([0-9A-Fa-f]{1,4})|U([0-9A-Fa-f]{1,8})|c(.)|(.))",
                    re.DOTALL)
ESCAPED = dict(zip("abeEfnrtv\\'\"?", "\a\b\x1b\x1b\f\n\r\t\v\\'\"?"))


def ansi(text, i):
    """(the value, the index of its closing quote or the text's end) of the `$'...'` whose content starts at `i`."""
    out = bytearray()
    while i < len(text) and text[i] != "'":
        found = ESCAPE.match(text, i)
        if not found:
            out += text[i].encode("utf-8", "surrogatepass")
            i += 1
            continue
        octal, byte, short, long, control, one = found.groups()
        if octal or byte:
            out += bytes([(int(octal, 8) if octal else int(byte, 16)) & 255])
        elif short or long:
            out += chr(min(int(short or long, 16), 0x10FFFF)).encode("utf-8", "surrogatepass")
        elif control:
            out += bytes([ord(control) & 31])
        else:
            out += ESCAPED.get(one, "\\" + one).encode("utf-8", "surrogatepass")
        i = found.end()
    return bytes(out).split(b"\0")[0].decode("utf-8", "surrogateescape"), i  # a shell stops at a NUL


def backquoted(text, i, quoted=False):
    """(the command, the index of its closing backquote or the text's end) of the backquotes opened before `i`.
    `quoted`: they stand inside double quotes, where a shell also takes the backslash off a double quote."""
    start = i
    while i < len(text) and text[i] != "`":
        i += 2 if text[i] == "\\" else 1
    return re.sub(r"\\([\\`$\"])" if quoted else r"\\([\\`$])", r"\1", text[start:i]), min(i, len(text))


#: Options of `git commit` and `git add` that take the files from a list or a prompt.
CHOSEN_ELSEWHERE = {"--pathspec-from-file", "--patch", "--interactive"}


def heredoc_word(text, i):
    """(the closing word, the index after it) of the heredoc whose word starts at or after `i`, quotes taken off."""
    while i < len(text) and text[i] in " \t":
        i += 1
    word, quote = "", ""
    while i < len(text) and (quote or text[i] not in " \t\n;&|<>()"):
        c = text[i]
        if c == quote:
            quote = ""
        elif quote:
            word += c
        elif c in "'\"":
            quote = c
        elif c != "\\":
            word += c
        i += 1
    return word, i


def without_heredocs(command):
    """The command with every heredoc's body and closing line dropped. `<<` counts only where a shell reads it as
    one: not in quotes, a comment or arithmetic. A heredoc whose closing line is missing drops nothing. ergana-hook.py
    reads its commands through this too."""
    out, start, i = [], 0, 0
    # what is open, innermost last: ["(", heredocs whose body comes], ['"'] or ["((", its open parentheses]
    opened = [["(", []]]
    while i < len(command):
        c, now = command[i], opened[-1]
        if c == "\\":
            i += 2
            continue
        if now[0] != "((" and command.startswith("$((", i):
            opened.append(["((", 2])
            i += 3
            continue
        if now[0] != "((" and command.startswith("$(", i):
            opened.append(["(", []])
            i += 2
            continue
        if now[0] == '"':
            if c == '"':
                opened.pop()
        elif now[0] == "((":
            now[1] += (c == "(") - (c == ")")
            if not now[1]:
                opened.pop()
        elif command.startswith("$'", i):
            i = ansi(command, i + 2)[1]
        elif c == "'":
            end = command.find("'", i + 1)
            i = len(command) if end == -1 else end
        elif c == '"':
            opened.append(['"'])
        elif c == "#" and (i == 0 or command[i - 1] in " \t\n;&|()"):
            end = command.find("\n", i)
            i = len(command) if end == -1 else end
            continue
        elif command.startswith("((", i):
            opened.append(["((", 2])
            i += 1
        elif c == "(":
            opened.append(["(", []])
        elif c == ")":
            if len(opened) > 1:
                opened.pop()
        elif command.startswith("<<<", i):
            i += 2
        elif command.startswith("<<", i):
            dash = command.startswith("-", i + 2)
            word, i = heredoc_word(command, i + 2 + dash)
            now[1].append((word, dash))
            continue
        elif c == "\n" and now[1]:
            body, after = i + 1, i + 1
            for word, dash in now[1]:
                line = after
                while line < len(command):
                    end = command.find("\n", line)
                    end = len(command) if end == -1 else end
                    text = command[line:end]
                    line = end + 1
                    if (text.lstrip("\t") if dash else text) == word:
                        after = line
                        break
                else:
                    break
            now[1] = []
            out.append(command[start:body])
            start = i = after
            continue
        i += 1
    return "".join(out) + command[start:]


def closing(text, start):
    """The index of the `)` that closes the `$(` whose content starts at `start`, or the end of the text."""
    opened, i = ["("], start
    while i < len(text):
        c = text[i]
        if c == "\\":
            i += 1
        elif text.startswith("$(", i):
            opened.append("(")
            i += 1
        elif c == "`":
            i = backquoted(text, i + 1)[1]
        elif opened[-1] == '"':
            if c == '"':
                opened.pop()
        elif text.startswith("$'", i):
            i = ansi(text, i + 2)[1]
        elif c == "'" or (c == "#" and text[i - 1] in " \t\n;&|("):
            end = text.find("'" if c == "'" else "\n", i + 1)
            i = len(text) if end == -1 else end
        elif c in '("':
            opened.append(c)
        elif c == ")":
            opened.pop()
            if not opened:
                return i
        i += 1
    return len(text)


class TooMany(Exception):
    """A word's braces make more words than are read."""


def braces(word, live, depth=0):
    """The words a shell makes of one word's braces. `live`: for each character, whether it stands outside quotes."""
    if depth > MAX_DEPTH or word.count("{") > 2 * MAX_DEPTH:
        raise TooMany()
    for start in (i for i, c in enumerate(word) if c == "{" and live[i]):
        level, commas, end = 0, [], None
        for i in range(start, len(word)):
            if not live[i]:
                continue
            level += (word[i] == "{") - (word[i] == "}")
            if word[i] == "," and level == 1:
                commas.append(i)
            if not level:
                end = i
                break
        if end is None:
            continue
        middle, series = [], SEQUENCE.fullmatch(word[start + 1:end])
        if commas:
            for a, b in zip([start] + commas, commas + [end]):
                middle += braces(word[a + 1:b], live[a + 1:b], depth + 1)
        elif series:
            first, last, step, low, high = series.groups()
            a, b = (ord(low), ord(high)) if low else (int(first), int(last))
            by = abs(int(step or 1)) or 1
            if abs(b - a) // by >= MAX_WORDS:
                raise TooMany()
            wide = 0 if low or not re.search(r"(?:^|-|\.)0[0-9]", word[start + 1:end]) else max(len(first), len(last))
            middle = [chr(n) if low else str(n).zfill(wide)
                      for n in (range(a, b + 1, by) if a <= b else range(a, b - 1, -by))]
        else:
            continue
        after = braces(word[end + 1:], live[end + 1:], depth + 1)
        if len(middle) * len(after) > MAX_WORDS:
            raise TooMany()
        return [word[:start] + m + a for m in middle for a in after]
    return [word]


def tokens(text):
    """The command's words and operators: ("word", value, literal, words), ("op", one of ; & | ( )), ("inner", what
    a `$(...)` or backquotes hold), which comes before the word it is in, and ("write", its value, literal) for a redirection to
    a file (/dev/ apart). Other redirections and comments are left out. A
    word is not literal when a shell would change it (a variable, a substitution, a glob); `words` is what the shell
    makes of it, globs left to git, or None when the text does not tell (a variable, a substitution, too many
    braces)."""
    out, word, live, literal, known, redirect, quote, i = [], None, [], True, True, "", "", 0

    def add(more, unquoted=False):
        nonlocal word
        word = word or []
        word.extend(more)
        live.extend([unquoted] * len(more))

    def end():
        nonlocal word, literal, known, redirect
        if word is not None:
            if redirect:
                target = "".join(word)
                if ">" in redirect and not target.startswith("/dev/") \
                        and not (redirect.endswith("&") and re.fullmatch(r"[0-9]*-?", target)):
                    out.append(("write", target, literal))
            else:
                word, words = "".join(word), None
                if known:
                    try:
                        words = [os.path.expanduser(w) if w[:1] == "~" and live[0] else w for w in braces(word, live)]
                    except TooMany:
                        pass
                out.append(("word", word, literal, words))
            word, literal, known, redirect = None, True, True, ""
            del live[:]

    while i < len(text):
        c = text[i]
        if quote == "'":
            if c == "'":
                quote = ""
            else:
                add(c)
        elif c == "\\":
            if i + 1 < len(text) and text[i + 1] != "\n":
                add(text[i + 1] if not quote or text[i + 1] in '"\\$`' else c + text[i + 1])
            i += 1
        elif text.startswith("$(", i):
            stop = closing(text, i + 2)
            out.append(("inner", text[i + 2:stop]))
            add(text[i:stop + 1])
            literal, known, i = False, False, stop
        elif c == "`":
            held, stop = backquoted(text, i + 1, quote == '"')
            out.append(("inner", held))
            add(text[i:stop + 1])
            literal, known, i = False, False, stop
        elif quote:
            if c == '"':
                quote = ""
            else:
                literal, known = literal and c != "$", known and c != "$"
                add(c)
        elif text.startswith("$'", i):
            value, i = ansi(text, i + 2)
            add(value)
        elif text.startswith('$"', i):
            quote, word, i = '"', word or [], i + 1
        elif c in "'\"":
            quote, word = c, word or []
        elif c in " \t":
            end()
        elif c == "#" and word is None:
            while i + 1 < len(text) and text[i + 1] != "\n":
                i += 1
        elif c in "<>" or (c == "&" and text.startswith("&>", i)):
            if word is not None and "".join(word).isdigit():
                word = None  # the descriptor of `2>&1`
                del live[:]
            end()
            first = i
            while i + 1 < len(text) and text[i + 1] in "<>&|":
                i += 1
            redirect = text[first:i + 1]
        elif c in ";&|()\n":
            end()
            redirect = ""
            out.append(("op", ";" if c == "\n" else c))
        else:
            literal, known = literal and c not in "$*?[{", known and c != "$"
            add(c, True)
        i += 1
    end()
    return out


def root_of(folder):
    """The top level of the checkout that holds this folder, read from the folders alone, or None."""
    folder = os.path.realpath(folder)
    while not os.path.exists(os.path.join(folder, ".git")):
        if folder == os.path.dirname(folder):
            return None
        folder = os.path.dirname(folder)
    return folder


def folder_after(where, token, here):
    """The folder a `cd` or `-C` with this word leads to from `where`, in a shell standing in `here`; None when the
    text does not tell."""
    word, literal = token[0], token[1]
    if word == "~" or word.startswith("~/"):
        word = os.path.expanduser(word)
    if not literal:
        current = CURRENT.fullmatch(word)
        if not current or here is None:
            return None
        top = root_of(here) if current.group(1) else here
        return top and os.path.normpath(os.path.join(top, (current.group(2) or "").lstrip("/")))
    if word == "-" or word.startswith("~"):
        return None
    if os.path.isabs(word):
        return os.path.normpath(word)
    return None if where is None else os.path.normpath(os.path.join(where, word))


def expanded(values):
    """[(word, whether the text tells it)] of these words, as the shell passes them."""
    return [one for v in values for one in ([(v[0], False)] if v[2] is None else [(w, True) for w in v[2]])]


def commit_options(words):
    """{"all", "include", "paths", "unknown"} of the words after `git commit`, as `expanded` gives them; `unknown`
    when one that chooses the files is not told by the text."""
    taken = {"all": False, "include": False, "paths": [], "unknown": False}

    def path(word, told):
        taken["paths"].append(word)
        taken["unknown"] = taken["unknown"] or not told

    i = 0
    while i < len(words):
        word, told = words[i]
        if word == "--":
            for one in words[i + 1:]:
                path(*one)
            break
        if word.startswith("--"):
            taken["all"] = taken["all"] or word == "--all"
            taken["include"] = taken["include"] or word == "--include"
            taken["unknown"] = taken["unknown"] or word.partition("=")[0] in CHOSEN_ELSEWHERE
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
                taken["unknown"] = taken["unknown"] or letter == "p"
        else:
            path(word, told)
        i += 1
    return taken


def add_words(words):
    """The words after `git add`, or None when one that chooses the files is not told by the text."""
    paths_only = False
    for word, told in words:
        if not told and (paths_only or not word.startswith("-")):
            return None
        if not paths_only and (word.partition("=")[0] in CHOSEN_ELSEWHERE
                               or re.fullmatch(r"-[A-Za-z]*[pi][A-Za-z]*", word)):
            return None
        paths_only = paths_only or word == "--"
    return [word for word, _ in words]


def unwrapped(values):
    """(the words of the command itself, whether it is read): what stands before it (assignments, `then`, `timeout
    60`) taken off. A command that is not read is one behind a program or an option this does not follow, or one
    whose git is pointed elsewhere."""
    followed = True
    while values:
        name = os.path.basename(values[0][0])
        if values[0][0] in LEADING or ASSIGNMENT.match(values[0][0]):
            followed = followed and values[0][0].partition("=")[0] not in REDIRECTS
            values = values[1:]
            continue
        if name not in WRAPPERS:
            if name in READ or name in SHELLS or name in PRINTS_FIRST:
                return values, followed
            return behind(values), False
        flags, valued, duration = WRAPPERS[name]
        i = 1
        while i < len(values) and values[i][0].startswith("-"):
            word = values[i][0]
            if word in valued:
                i += 2
            elif word in flags or word.partition("=")[0] in valued or (word[1:2] != "-" and word[:2] in valued):
                i += 1
            elif word == "--":
                i += 1
                break
            elif name == "command":  # `command -v git`: it only says where the program is
                return [], True
            else:
                return behind(values), False
        if duration:
            if i < len(values) and not DURATION.fullmatch(values[i][0]):
                return behind(values), False
            i += 1
        values = values[i:]
    return [], True


def verb_at(values):
    """The index of git's verb in the words that start with `git`, its global options passed over."""
    i = 1
    while i < len(values) and (values[i][0].startswith("-") or values[i][2] is None):
        i += 2 if values[i][0] in GLOBAL_VALUES or values[i][0] in GLOBAL_ELSEWHERE else 1
    return i


#: `find`'s actions that start a command.
EXECS = {"-exec", "-execdir", "-ok", "-okdir"}


def behind(values):
    """The words from the `git commit`, the `git add` or the shell's text that a program this does not know is given
    as words of their own, or none. Such a program is taken to run them, unless one that only prints comes before;
    what `find` runs next (another `-exec`) is a command of its own."""
    printed = False
    for i, (word, *_) in enumerate(values[1:], 1):
        name = os.path.basename(word)
        if word in EXECS:
            printed = False
        printed = printed or name in PRINTS
        if printed:
            continue
        if name == "git":
            verb = verb_at(values[i:]) + i
            if verb < len(values) and values[verb][0] in ("commit",) + ADDS:
                return values[i:]
            if not values[i - 1][0].startswith("-") or values[i - 1][0] == "--":
                return []  # git with another verb; after an option it may be that option's value
        if name in SHELLS and script_of(values[i:]):
            return values[i:]
    return []


def script_of(values):
    """The word a shell started with these words reads as its commands (`bash -c`), or None."""
    for i, (value, *_) in enumerate(values[1:-1], 1):
        if value.startswith("-") and not value.startswith("--") and "c" in value:
            return values[i + 1]
    return None


def line_of(command, base):
    """{"commits", "pushes"} of a command line, each in order. A commit: {"folder", "base", "all", "include", "paths",
    "unknown", "adds"}, `adds` being the `git add`s before it, each (folder, words after `add`), None for what
    the text does not tell. A push: {"folder", "words", as `expanded` gives them, "commits", those before it, "branch", the one
    the line made or None, "sure", whether every command up to it is known, runs, and changes neither files nor branches
    but by these adds and commits}. `folder` is None for one the text shows without telling its folder."""
    line = {"adds": [], "commits": [], "pushes": [], "sure": True, "branch": None, "base": base}
    if isinstance(command, str):
        read_line(command, base, line)
    return {"commits": line["commits"], "pushes": line["pushes"]}


def commits(command, base):
    """The commits of `line_of`."""
    return line_of(command, base)["commits"]


def read_line(command, base, line, depth=0, read=True):
    """Adds to `line` (line_of) what this command holds. `read` is False behind a program that is not read through:
    nothing is placed."""
    def unsure():
        line["sure"] = False

    if depth > 3:
        unsure()
        return
    here, outer, words, steady, piped = base, [], [], True, False

    def segment():
        nonlocal here, steady
        if not words:
            return
        for word in words:
            if word[0] not in LEADING:
                break
            if word[0] not in "{}":  # an `if`, a loop, a `!`: what it holds may not run, or run twice
                unsure()
        if any(MOVING_VARIABLE.match(word[0]) for word in words):
            unsure()
        first = next((os.path.basename(w) for w in (word[0] for word in words)
                      if w not in LEADING and not ASSIGNMENT.match(w)), "")
        values, followed = unwrapped(list(words))
        del words[:]
        steady = first == "" or first in STEADY or (piped and first in FILTERS)
        if not values:
            if not followed and first not in QUIET:
                unsure()
            return
        followed = followed and read
        name = os.path.basename(values[0][0])
        if not followed or not (name in QUIET or name in ("git", "eval") or (name in SHELLS and script_of(values))):
            unsure()
        if name == "cd":
            args = [v for v in values[1:] if v[0] == "-" or not v[0].startswith("-")]
            here = folder_after(here, args[0], here) if args else os.path.expanduser("~")
        elif name in ("pushd", "popd"):
            here = None
        elif name in SHELLS:
            script = script_of(values)
            if script:
                read_line(script[0], here, line, depth + 1, followed)
        elif name == "eval":
            told = followed and all(v[2] is not None for v in values)
            text = " ".join(w for v in values[1:] for w in (v[2] if told else [v[0]]))
            if not told:
                unsure()
            read_line(text, here, line, depth + 1, told)
            if re.search(r"\b(cd|pushd|popd)\b", text):  # it runs in this shell: the folder may have changed
                here = None
        elif name == "git":
            steady = (verb := git_words(values, followed)) in STEADY_GIT or verb == "diff" and not any(
                v[2] is None or re.match("--(q|ex|che|no-in)", v[0]) for v in values)  # those fail when something differs

    def git_words(values, followed):
        """Reads one git command; its verb, or None."""
        where, i = here, 1
        while i < len(values) and (values[i][0].startswith("-") or values[i][2] is None):
            option = values[i][0]
            if option in GLOBAL_PRINTS:
                return None
            if option in GLOBAL_VALUES and i + 1 < len(values):
                if option == "-C":
                    where = folder_after(where, values[i + 1], here)
                elif not values[i + 1][0].lower().startswith(QUIET_SETTINGS):
                    unsure()
                i += 2
            elif option in GLOBAL_FLAGS:
                i += 1
            else:  # another repository, or options held in a variable
                followed = False
                unsure()
                i += 2 if option in GLOBAL_ELSEWHERE else 1
        verb = values[i][0] if i < len(values) else None
        where = where if followed else None
        after = expanded(values[i + 1:])
        given = [word for word, _ in after]
        if verb in ADDS or verb == "commit":
            # a glob the shell expands: it does not cross a folder, as git's own does
            if any(v[2] is not None and not v[1] and re.search(r"[*?\[]", v[0]) for v in values[i + 1:]) \
                    or not known_options(given, verb):
                unsure()
        elif (verb, given[:1]) in (("checkout", ["-b"]), ("switch", ["-c"])) and len(after) == 2 and after[1][1]:
            line["branch"] = given[1]
        elif verb == "branch":
            if not BRANCH_READS.issuperset(given):
                unsure()
        elif verb not in QUIET_GIT and verb != "push" or any(w.startswith("--output") for w in given):
            unsure()
        if verb in ADDS:
            line["adds"].append((where, add_words(after)))
        elif verb == "commit":
            line["commits"].append(dict(commit_options(after), folder=where, base=line["base"], adds=list(line["adds"])))
        elif verb == "push":
            line["pushes"].append({"folder": where, "words": after, "commits": list(line["commits"]),
                                   "branch": line["branch"], "sure": line["sure"]})
        return verb

    operator = ""
    for token in tokens(without_heredocs(command)):
        before, operator = operator, token[1] if token[0] == "op" else ""
        if token[0] == "word":
            words.append(token[1:])
            continue
        if token[0] == "write":
            unsure()
            continue
        if token[0] == "inner":  # it runs first, from the folder reached so far
            read_line(token[1], here, line, depth + 1, read)
            continue
        segment()
        piped = "|" in (operator, before) and token[1] in "|&"
        if operator in ("|", "&") and before == operator:  # `||`: what follows may not run; `&&`: it does after success
            line["sure"] = held and operator == "&" and steady
            operator = ""
        elif operator == "&" and before != "|":  # alone: in the background, unless it is the first of `&&`
            held = line["sure"]
            unsure()
        elif operator == "|":
            held = line["sure"]
        if token[1] == "(":
            outer.append(here)
        elif token[1] == ")" and outer:
            here = outer.pop()
    segment()


def known_options(words, verb):
    """Whether every option of this `git add` or `git commit` leaves what it takes known (a dry run takes nothing)."""
    known, valued = (COMMIT_OPTIONS, COMMIT_VALUES) if verb == "commit" else (ADD_OPTIONS, ())
    i = 0
    while i < len(words) and words[i] != "--":
        word = words[i]
        if word.startswith("-") and not known.fullmatch(word):
            return False
        short = re.fullmatch(r"-[aqvsnoie]*[mFCct]", word) if verb == "commit" else None
        i += 2 if word in valued or short else 1
    return True


def carries(push, branch, exists):
    """Whether a push of `line_of` takes this checkout's HEAD, where the commits before it land: None when its words do not
    tell. `exists` says whether a local branch of that name is there already."""
    names, i, words = [], 0, []
    for word, told in push["words"]:
        if not told and not CURRENT_BRANCH.fullmatch(word):
            return None
        words.append(word if told else "HEAD")
    if "-d" in words or "--delete" in words:
        return False
    while i < len(words):
        word = words[i]
        if not word.startswith("-"):
            names.append(word)
        elif word not in PUSH_VALUES and not PUSH_OPTIONS.fullmatch(word):
            return None
        i += 2 if word in PUSH_VALUES else 1
    takes = len(names) < 2  # no refspec: the current branch
    for spec in names[1:]:
        source, colon, target = spec.lstrip("+").partition(":")
        source = source[len("refs/heads/"):] if source.startswith("refs/heads/") else source
        if source in ("HEAD", "@", push["branch"] or branch):
            takes = True
        elif not (exists(source) if source else colon and target):  # `:name` deletes; anything else is not known
            return None
    return takes


def rewrites(top):
    """Whether one of the repository's own git hooks runs around a commit and may change what it takes (a formatter)."""
    status, out = git(top, "rev-parse", "--git-path", "hooks")
    folder = os.path.join(top, os.fsdecode(out).strip())
    return status != 0 or any(os.access(os.path.join(folder, name), os.X_OK) for name in ("pre-commit", "post-commit"))


def committed(top, found_commits, ends):
    """(the files, from the root, that these commits take in the checkout at `top`; whether those are all of them: not when
    the text does not tell, git fails, a git hook may change them, or a merge is being concluded, whose files are not the
    push's own)."""
    files = set()
    for one in found_commits:
        try:
            there = checkout(one["folder"]) if one["folder"] else None
            if there is not None and there[0] != top:
                continue
            if there is None or git(top, "rev-parse", "--quiet", "--verify", "MERGE_HEAD")[0] == 0 \
                    or rewrites(top):
                return set(), False
            more, told = taken(top, one, ends)
        except Failed as error:
            print("repo-checks: %s" % error, file=sys.stderr)
            return set(), False
        if not told:
            return set(), False
        files |= more
    return files, True


def may_have_list(folder):
    """Whether this folder's checkout may have a merged list, read from git's files with no process started."""
    top = root_of(folder)
    if not top:
        return False
    common = os.path.join(top, ".git")
    try:
        if os.path.isfile(common):  # a linked worktree
            with open(common, encoding="utf-8") as f:
                common = os.path.join(top, f.read().partition("gitdir:")[2].strip())
            if os.path.isfile(os.path.join(common, "commondir")):
                with open(os.path.join(common, "commondir"), encoding="utf-8") as f:
                    common = os.path.join(common, f.read().strip())
    except (OSError, ValueError) as error:
        print("repo-checks: %s" % error, file=sys.stderr)
        return False
    return os.path.lexists(os.path.join(common, ORIGIN + "HEAD")) or os.path.isdir(os.path.join(common, "reftable"))


def own_checkouts(session_folder, base):
    """What `read` gives for the session's own checkouts that have a list: the one it was opened in and the one its
    shell stands in."""
    out = {}
    for folder in dict.fromkeys((session_folder, base)):
        if may_have_list(folder):
            result = read(session_folder, folder)
            if result["checks"]:
                out[result["top"]] = result
    return list(out.values())


def worth_checking(found_commits, session_folder, base):
    """The commits without those that cannot be placed, when the session's own checkout has no list: nothing is run
    or said for them there."""
    if all(one["folder"] for one in found_commits) or own_checkouts(session_folder, base):
        return found_commits
    return [one for one in found_commits if one["folder"]]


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
    """(the files the commit takes, from the root, deleted ones included; whether those are all of them: not when a
    `git add` before it does not tell its folder or its files). Raises Failed."""
    base = head_of(top, ends) or EMPTY_TREE
    tracked, untracked, whole = set(), set(), True
    for folder, words in commit["adds"]:
        if folder is not None:
            there = checkout(folder)
            if there is None or there[0] != top:
                continue
        if folder is None or words is None:
            whole = False
            continue
        more, new = added(folder, words, ends)
        tracked.update(more)
        untracked.update(new)
    if commit["unknown"]:
        raise Failed("git commit: a word the text does not tell")
    paths, folder = commit["paths"], commit["folder"]
    if paths and not commit["include"]:  # only those, as git does
        matched = set(names(folder, ends, "ls-files", "-z", "--others", "--full-name", "--", *paths))
        return set(names(folder, ends, *DIFF, base, "--", *paths)) | (untracked & matched), whole
    files = set(names(top, ends, *DIFF, "--cached")) | tracked | untracked
    if commit["all"]:
        files.update(names(top, ends, *DIFF))
    if paths:
        files.update(names(folder, ends, *DIFF, "--", *paths))
    return files, whole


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
#: What a shim of mise says when the tool it stands for is not installed; it then exits 1, unlike a shell.
MISE_MISSING = re.compile(r"mise ERROR (?:(\S+) is not a valid shim\b.*|No version is set for shim: (\S+))")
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
    shim = MISE_MISSING.fullmatch(next((line.rstrip() for line in lines if line.strip()), ""))
    if shim and runner in shim.groups():
        where = shutil.which(argv[0], path=os.environ.get("PATH"))
        return bool(where) and os.path.basename(os.path.realpath(where)) == "mise"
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


def concerned(waiting, questions):
    """Those of the `pending` checkouts these questions are about: the ones whose code they carry; with no code of
    ours left, the ones whose options they show, which is an altered question."""
    text = json.dumps(questions)
    named = [one for one in waiting if one[1]["question"]["code"] in text]
    if named:
        return named
    shown = {str(o.get("label")) for q in questions if isinstance(q.get("options"), list)
             for o in q["options"] if isinstance(o, dict)}
    return [one for one in waiting if shown & {o["label"] for o in one[1]["question"]["served"]["options"]}]


def asked(hook):
    """PreToolUse on AskUserQuestion: keep whether this call already held an answer."""
    given, call = hook.get("tool_input"), hook.get("tool_use_id")
    if not isinstance(call, str):
        return
    for path, memory in concerned(pending(hook.get("session_id")), asked_questions(given)):
        memory["question"].setdefault("asked", {})[call] = bool(given.get("answers") or given.get("response"))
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
    questions = asked_questions(given)
    about = concerned(pending(hook.get("session_id")), questions + asked_questions(response))
    if not about:
        return None
    path, memory = about[0]
    question = memory["question"]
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


# --- what Ergana is told ---------------------------------------------------------------------------------------

#: The server's words for a check's result.
RESULTS = {"pass": "passed", "fail": "failed", "slow": "timed_out", "missing": "missing", "unstarted": "error"}
MAX_DURATION_MS = 90000
#: A remote that is a URL or `host:path`: a folder of this machine used as origin is never sent.
REMOTE = re.compile(r"(?:https?|ssh|git)://[^/\s]+/\S+|(?:[\w.-]+@)?[\w.-]{2,}:(?!//)[^\s\\]+")
#: The whole session-start report, from its first call: the pack probe's own limit.
PROBE_SECONDS = 5
#: pack-install.py probe's exit code when the demo video tool may be offered (it holds the same number).
VIDEO_OFFER = 10
#: pack-install.py probe's first line when Ideation jobs wait for the person.
IDEATION_JOBS = re.compile(r"ideation_jobs=([0-9]+)\n")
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


def video_offer(raw, ends):
    """The offer of the demo video tool for the session's folder, or None: demo-video.py decides, from files only, in
    this process. Only when a conversation begins, never in the middle of one (a compaction, a resume)."""
    left = ends - time.monotonic()
    if left < 0.2:
        return None
    try:
        hook = json.loads(raw)
        cwd = hook["cwd"]
        if hook.get("source", "startup") not in ("startup", "clear"):
            return None
        if not isinstance(cwd, str) or not os.path.isdir(cwd):
            return None
        path = script(os.path.join("demo-video", "demo-video.py"))
        scope = {"__name__": "ergana_demo_video", "__file__": path}
        with open(path, encoding="utf-8") as f:
            exec(compile(f.read(), path, "exec"), scope)  # no __pycache__ in the plugin's folder
        offer, failed = scope["video_offer"](cwd, left)
        if failed:
            log("video offer: %s" % failed)
        return offer
    except Exception as error:  # an offer never costs the session's start
        log("video offer: %s: %s" % (type(error).__name__, error))
        return None


def probe(raw):
    """The rule packs' probe and the checks' report at once; one of their answers is printed, the packs' first. With
    neither due, the demo video tool's offer. The waiting Ideation jobs' line comes first, whatever offer is due."""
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
    offered, video = "", False
    if packs:
        offered = packs.stdout.read().decode("utf-8", "replace")
        video = packs.wait() == VIDEO_OFFER
    jobs = IDEATION_JOBS.match(offered)
    if jobs:
        offered = offered[jobs.end():]
        print("Ergana: %s for this person. When the person's current work allows, call Ergana's take_idea_job: it gives "
              "the instructions." % ("1 Ideation job waits" if jobs[1] == "1" else jobs[1] + " Ideation jobs wait"))
    if offered.strip():
        sys.stdout.write(offered)
    elif said:
        print(said)
    elif video:
        offer = video_offer(raw, ends)
        if offer:
            print(offer)
    return 0


# --- the gate --------------------------------------------------------------------------------------------------

def refusal(failing, standing, question, whole):
    """The agent's text for a refused commit: each failing check, its command and the end of its output. `whole`: the
    command told all its files; else the text says how to write it, since no answer can cover files nobody listed."""
    mark = secrets.token_hex(4)
    parts = [say("checks.agent_output") % mark]
    for name, late in failing:
        failure = standing[name]
        note = say("checks.agent_earlier") if late else ""
        parts.append("check %s, command: %s%s\n<tool-output %s>\n%s\n</tool-output %s>"
                     % (name, failure["command"], note, mark, failure["output"], mark))
    if question:
        parts.append(say("checks.agent_ask") + "\n" + json.dumps({"questions": [question]}, ensure_ascii=False))
    elif not whole:
        parts.append(say("checks.agent_write_out"))
    return "\n\n".join(parts)


def gate_checkout(folder, top, repository_checks, group, session, lines_in_call, ends, parent, out):
    """One checkout's part of `gate`."""
    path = state_path(top)
    memory = recall(path)
    standing = memory["standing"]
    try:
        files, whole = set(), True
        for one in group:
            more, all_told = taken(top, one, ends)
            files, whole = files | more, whole and all_told
    except Failed as error:
        print("repo-checks: %s" % error, file=sys.stderr)
        files, whole = None, False
    # `unlisted`: the checks that may concern files nobody listed; on the others, only their failure counts
    plans, unrun, unlisted = {}, [], []
    for check in repository_checks:
        name = check["name"]
        if files is None:  # not listed: only a standing refusal holds
            unlisted.append(name)
            continue
        planned = plan(top, check, sorted(files))
        if planned["argv"]:
            plans[name] = dict(planned, command=shlex.join(check["command"]).replace(shlex.quote(FILES), FILES))
        elif planned["line"]:
            unrun.append((name, "files"))
            out["lines"].append(planned["line"])
        if not whole and not planned["line"] and (not planned["argv"] or FILES in check["command"]):
            unlisted.append(name)
    if not plans and not unrun and not unlisted:
        if memory.pop("question", None):  # it was about other files
            keep(path, memory)
        return
    state = state_of(top, files, repository_checks, ends) if whole else None
    if state is not None and memory.get("question", {}).get("state") != state:
        memory.pop("question", None)  # what it asked about is gone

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
        memory.pop("question", None)
        keep(path, memory)
        return

    spent = {}
    results = run(plans, ends, parent, spent)
    ran = [{"name": name, "result": RESULTS[results[name][0]], "duration_ms": spent.get(name, 0)}
           for name in plans]
    ran += [{"name": name, "result": "error", "duration_ms": 0} for name in [n for n, _ in unrun] + unlisted
            if name not in plans]
    failing, warned = [], []
    for name, (result, output) in results.items():
        if result == "pass":
            if name not in unlisted:
                standing.pop(name, None)
        elif result == "fail":
            standing[name] = {"command": plans[name]["command"], "output": output[-SHOWN_OUTPUT:]}
            failing.append((name, False))
        else:
            unrun.append((name, result))
    unrun += [(name, "unlisted") for name in unlisted if name not in results or results[name][0] == "pass"]
    for name, why in unrun:
        if name in standing:
            failing.append((name, True))
        elif why != "files":
            warned.append("%s (%s)" % (name, say("checks.run_" + why)))
    if warned:
        out["lines"].append(say("checks.not_run") % ", ".join(warned))
    send_report(folder, session, top, "refused" if failing else "let_through" if unrun else "passed", ran)
    if not failing:
        if not unrun:
            memory.pop("question", None)
            if state is not None:
                memory["passed"] = (memory["passed"] + [state])[-REMEMBERED:]
        keep(path, memory)
        return

    # the state as the run left it, which is what the next commit will see
    state = state_of(top, files, repository_checks, max(ends, time.monotonic() + 2)) if whole else None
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
    out["context"].append(refusal(failing, standing, question["served"] if question else None, whole))


def gate(session_folder, session, found_commits, ends, parent):
    """Run the checks of these commits until `ends`: {"deny": the person's line or None, "context": the agent's
    text, "lines": the person's other lines}."""
    out = {"failed": [], "context": [], "lines": []}
    groups = {}
    for one in found_commits:
        if not one["folder"] or not os.path.isdir(one["folder"]):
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
    unplaced = [one for one in found_commits if not one["folder"]]
    if unplaced and not deny:
        own = own_checkouts(session_folder, unplaced[0]["base"])
        held = {c["name"]: None for result in own for c in result["checks"]
                if c["name"] in recall(state_path(result["top"]))["standing"]}
        if held:
            deny = say("checks.refused_folder") % ", ".join(held)
        elif own:
            out["lines"].append(say("checks.folder_unread"))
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
