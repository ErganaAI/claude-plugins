#!/usr/bin/env python3
"""PreToolUse (through review-gate.sh) around Ergana's Reviewer, the ergana:reviewer subagent. The hook's input comes on
stdin; no output means no opinion.

- Agent: a Reviewer starts with the prompt Ergana's instructions give and nothing else. What its caller believes about
  the change is not evidence, and another model or an isolated copy would not be the review Ergana holds the proof of.
- SendMessage: nobody writes to a Reviewer once it runs.
- Read, Edit and Write by anyone else: never the code a Reviewer was handed.
- In the Reviewer itself: Read, Grep and Glob in the change's checkout; Read alone in the folder of the code it was
  handed, since a search there would give the code of each part without its text; Bash for git's reads only.
"""

import json
import os
import re
import shlex
import sys

AGENT = "ergana:reviewer"
IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,128}")
PROMPT = re.compile(
    r"change_id: (?P<change>[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})\n"
    r"reviewer: (?P<reviewer>general|security)(?:\ncheckout: (?P<checkout>/[^\n]*))?"
)
LAUNCH = {"subagent_type", "prompt", "description", "run_in_background"}
GIT_READS = {"diff", "show", "log", "blame", "status", "ls-files", "ls-tree", "merge-base", "rev-parse"}
#: Options that write a file, run a program or read outside the repository, in any shortened form git takes.
GIT_REFUSED = ("--ou", "--ext", "--no-i", "--textc")
#: `git blame`'s own ways to read another file, a link's target included.
BLAME_REFUSED = ("--cont", "--ignore-revs-f", "-S")
#: Said for it, so that no program named by git's configuration runs or writes what it reads.
UNTOUCHED = {"diff": ["--no-ext-diff", "--no-textconv"], "blame": ["--no-textconv"]}
UNTOUCHED["show"] = UNTOUCHED["log"] = UNTOUCHED["diff"]
PLAIN = re.compile(r"[A-Za-z0-9 _./:@=,+%^~{}*?|()<>#;&'\"\[\]-]+")
QUOTED = re.compile(r"'[^']*'|\"[^\"]*\"")
#: What the shell reads outside quotes: a brace or a star could write an option of its own.
BARE = re.compile(r"[A-Za-z0-9 _./:@=,+%^~-]*")


def decide(decision, reason, **more):
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": decision,
                                             "permissionDecisionReason": reason, **more}}, separators=(",", ":")))
    sys.exit(0)


def deny(reason):
    decide("deny", reason)


def review_folder(session, agent):
    """The folder of one Reviewer's prepared code, or None."""
    data = os.environ.get("CLAUDE_PLUGIN_DATA", "")
    if not data or not all(isinstance(each, str) and IDENTIFIER.fullmatch(each) for each in (session, agent)):
        return None
    return os.path.join(os.path.realpath(data), "review", f"{session}.{agent}")


def under(path, folder):
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def is_reviewer(hook, name):
    """Whether ``name`` is a Reviewer of this session, by its folder or by the type Claude Code keeps beside its transcript."""
    if not isinstance(name, str) or not IDENTIFIER.fullmatch(name):
        return False
    folder = review_folder(hook.get("session_id"), name)
    if folder and os.path.isdir(folder):
        return True
    transcript = hook.get("transcript_path")
    if not isinstance(transcript, str) or not transcript.endswith(".jsonl"):
        return False
    try:
        with open(os.path.join(transcript[:-6], "subagents", f"agent-{name}.meta.json"), encoding="utf-8") as handle:
            return json.load(handle).get("agentType") == AGENT
    except (OSError, ValueError, AttributeError):
        return False


def launch(asked):
    if asked.get("subagent_type") != AGENT:
        return
    prompt = asked.get("prompt")
    found = PROMPT.fullmatch(prompt.strip()) if isinstance(prompt, str) else None
    if found is None or (found["checkout"] and not os.path.isdir(found["checkout"].strip())):
        deny("Ergana's Reviewer starts with this prompt and nothing else: a line `change_id: <the change's id>`, a line"
             " `reviewer: general` or `reviewer: security` and, when the change is in another folder than this"
             " session's, a line `checkout: <that folder's absolute path>`.")
    more = sorted(name for name, value in asked.items() if name not in LAUNCH and value not in (None, "", False))
    if more:
        deny(f"Ergana's Reviewer takes no other option: start it again without {', '.join(more)}.")


def git_read(command, top, cwd):
    """The command to run for ``command``, one git read of the checkout ``top`` run in ``cwd``; None when it is not one."""
    if not isinstance(command, str) or not PLAIN.fullmatch(command) or not BARE.fullmatch(
        QUOTED.sub("", command)
    ):
        return None
    try:
        words = shlex.split(command)
    except ValueError:
        return None
    folder = []
    if words[:2] == ["git", "-C"] and len(words) > 2 and os.path.realpath(words[2]) == top:
        folder, words = ["-C", top], ["git", *words[3:]]
    elif not under(os.path.realpath(cwd), top):
        return None
    if len(words) < 2 or words[0] != "git" or words[1] not in GIT_READS:
        return None
    refused = ("/", "~", *GIT_REFUSED, *(BLAME_REFUSED if words[1] == "blame" else ()))
    for word in words[2:]:
        if word.startswith(refused) or "=/" in word or ".." in re.split("[/=]", word):
            return None
    return shlex.join(["git", *folder, "-c", "core.fsmonitor=false", words[1], *UNTOUCHED.get(words[1], ()), *words[2:]])


def reviewer(hook, tool, asked):
    folder = review_folder(hook.get("session_id"), hook.get("agent_id"))
    try:
        with open(os.path.join(folder or "", "top"), encoding="utf-8") as handle:
            top = handle.read()
    except OSError:
        deny("Ergana's Reviewer first calls begin_review, which hands it the change's code.")
    cwd = hook.get("cwd") if isinstance(hook.get("cwd"), str) else top
    if tool == "Bash":
        command = git_read(asked.get("command"), top, cwd)
        if command:
            decide("allow", "Ergana's Reviewer: a git read.", updatedInput={**asked, "command": command})
        deny("Ergana's Reviewer changes nothing: one git command at a time, among diff, show, log, blame, status, ls-files,"
             " ls-tree, merge-base and rev-parse, on this repository's own paths, with no pipe and no redirection. From"
             f" another folder, start it with `git -C {top}`.")
    named = asked.get("file_path" if tool == "Read" else "path")
    named = named if isinstance(named, str) else ""
    path = os.path.realpath(os.path.join(cwd, named))
    if tool == "Read" and folder and under(path, folder) and path.endswith(".md"):
        decide("allow", "Ergana's Reviewer: the code it was handed.")
    handed = os.path.dirname(folder)
    pattern = asked.get("pattern") if tool == "Glob" else asked.get("glob")
    outside = isinstance(pattern, str) and (pattern.startswith(("/", "~")) or ".." in pattern.split("/"))
    outside = outside or named.startswith("~")  # Claude Code may read it as the home folder
    if not under(path, top) or under(path, handed) or (tool != "Read" and under(handed, path)) or outside:
        deny(f"Ergana's Reviewer reads and searches in the change's checkout only ({top}), and opens the files it was"
             " handed with Read.")


def main():
    hook = json.loads(sys.stdin.buffer.read())
    tool, asked = hook.get("tool_name"), hook.get("tool_input")
    asked = asked if isinstance(asked, dict) else {}
    if tool == "Agent":
        launch(asked)
    elif tool == "SendMessage":
        if any(is_reviewer(hook, asked.get(key)) for key in ("to", "recipient")):
            deny("Nobody writes to Ergana's Reviewer: its review is its own. Start a fresh one instead.")
    elif hook.get("agent_type") == AGENT:
        reviewer(hook, tool, asked)
    elif isinstance(asked.get("file_path"), str):
        kept = os.path.realpath(os.path.join(os.environ.get("CLAUDE_PLUGIN_DATA") or os.devnull, "review"))
        if under(os.path.realpath(os.path.join(str(hook.get("cwd") or ""), asked["file_path"])), kept):
            deny("This is the code Ergana's Reviewer was handed: nobody else opens or changes it.")


if __name__ == "__main__":
    main()
