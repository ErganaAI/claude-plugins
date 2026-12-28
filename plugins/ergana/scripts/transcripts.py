"""Claude Code's transcripts of a session, for the scripts that count tokens (check-input.py, session-tokens.py): which
files they are, how one is opened, which line is a message's usage, and the wait for a stopped agent's last reply.
Loaded by its path, as texts.py: `python3 -I` keeps this folder off sys.path. Python 3.9, standard library only.

A transcript is <projects>/<folder>/<session>.jsonl, or <projects>/<folder>/<session>/subagents/**/agent-<id>.jsonl for
a subagent; no other name is ever opened. In the functions below its `name` is what follows <projects>/.
"""
import os
import re
import stat
import time

ID = "[A-Za-z0-9_-]{1,128}"
OWN = re.compile(r"[^/\0]+/(%s)\.jsonl" % ID)
AGENT = re.compile(r"[^/\0]+/(%s)/subagents/(?:[^/\0]+/)*agent-(%s)\.jsonl" % (ID, ID))
AGENT_FILE = re.compile(r"agent-%s\.jsonl" % ID)
USAGE_MAX = 10**9
REPLY_SECONDS = 2  # how long a stopped agent's last reply may take to reach its transcript
FOLDER = os.O_RDONLY | os.O_DIRECTORY
KINDS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")


def usage_of(entry):
    """(message id or None, the line's time as written, its four numbers) of an assistant message's line, or None for
    any other line. The numbers are input, cache write, cache read and output, or None when they cannot be true: not
    whole, or outside 0 to 10^9. Claude Code writes a message once per content block, each line with the message's
    usage: it is for the caller to count an id once."""
    message = entry.get("message") if isinstance(entry, dict) else None
    usage = message.get("usage") if isinstance(message, dict) and entry.get("type") == "assistant" else None
    if not isinstance(usage, dict):
        return None
    numbers = tuple(usage.get(kind, 0) for kind in KINDS)
    if not all(isinstance(n, int) and not isinstance(n, bool) and 0 <= n <= USAGE_MAX for n in numbers):
        numbers = None
    return message["id"] if isinstance(message.get("id"), str) else None, entry.get("timestamp"), numbers


def whose(name):
    """(session, agent id or "" for the session's own agent) of a transcript's name, or None when it is not one."""
    if not isinstance(name, str) or {".", ".."} & set(name.split("/")):
        return None
    own, agent = OWN.fullmatch(name), AGENT.fullmatch(name)
    return (own.group(1), "") if own else agent.groups() if agent else None


def place(path, session):
    """(the projects folder, the transcript's name) of the absolute path a hook gave for this session or for one of its
    subagents, or None."""
    if not (isinstance(path, str) and os.path.isabs(path)):
        return None
    folder = path.rpartition("/%s/subagents/" % session)[0] or os.path.dirname(path)
    projects = os.path.dirname(folder)
    name = path[len(projects.rstrip("/")) + 1:]
    found = whose(name)
    return (projects, name) if found and found[0] == session else None


def _folder(projects, parts):
    """A file descriptor of <projects>/<parts>, with no link followed under the project's own folder."""
    fd = os.open(os.path.join(projects, parts[0]), FOLDER)
    for part in parts[1:]:
        try:
            inner = os.open(part, FOLDER | os.O_NOFOLLOW, dir_fd=fd)
        finally:
            os.close(fd)
        fd = inner
    return fd


def open_transcript(projects, name):
    """(a file descriptor, "") of a transcript, else (None, "missing") or (None, "refused"): a name that is not a
    transcript's, a link in place of the file or of a folder of the session, anything but a regular file (a pipe never
    blocks), or no right to read it."""
    if whose(name) is None:
        return None, "refused"
    parts = name.split("/")
    try:
        folder = _folder(projects, parts[:-1])
        try:
            fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
        finally:
            os.close(folder)
        if stat.S_ISREG(os.fstat(fd).st_mode):
            return fd, ""
        os.close(fd)
    except FileNotFoundError:
        return None, "missing"
    except OSError:
        pass
    return None, "refused"


def agents_of(projects, own):
    """(the names of the transcripts of the subagents of the session whose transcript is `own`, whether every folder
    could be listed: a link is not followed, and counts as one that could not)."""
    names, whole, waiting = [], True, [own[: -len(".jsonl")] + "/subagents"]
    while waiting:
        base = waiting.pop()
        try:
            fd = _folder(projects, base.split("/"))
        except FileNotFoundError:
            continue
        except OSError:
            whole = False
            continue
        try:
            with os.scandir(fd) as entries:
                for entry in entries:
                    if entry.is_symlink():
                        whole = False
                    elif entry.is_dir(follow_symlinks=False):
                        waiting.append(base + "/" + entry.name)
                    elif AGENT_FILE.fullmatch(entry.name):
                        names.append(base + "/" + entry.name)
        except OSError:
            whole = False
        finally:
            os.close(fd)
    return sorted(names), whole


def _has_said(entries, reply):
    """Whether the last text of the transcript is the end of the agent's last reply."""
    for entry in reversed(entries or ()):
        message = entry.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if entry.get("type") != "assistant" or not isinstance(content, list):
            continue
        texts = [b["text"].strip() for b in content if isinstance(b, dict) and isinstance(b.get("text"), str)]
        if texts and texts[-1]:
            return reply.strip().endswith(texts[-1])
    return False


def at_last_reply(read, reply):
    """What `read()` gives, the entries of a transcript or None, once they hold `reply`, the last message the hook was
    given (compared here, never sent nor kept). Claude Code writes the transcript a little after the conversation, so it
    is read again, REPLY_SECONDS at most; then what is there is given."""
    entries = read()
    until = time.monotonic() + REPLY_SECONDS
    while entries is not None and isinstance(reply, str) and reply.strip() and not _has_said(entries, reply) \
            and time.monotonic() < until:
        time.sleep(0.1)
        entries = read()
    return entries
