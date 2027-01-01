#!/usr/bin/env python3
"""PreToolUse (through review-gate.sh) around Ergana's Reviewer, the ergana:reviewer subagent. The hook's input comes on
stdin; no output means no opinion.

- Agent: a Reviewer starts with the prompt Ergana's instructions give and nothing else. What its caller believes about
  the change is not evidence, and an isolated copy would not be the review Ergana holds the proof of. A model named in
  the call, which a person's own hook may ask of every agent, is left out: the Reviewer runs on its own.
- SendMessage: nobody writes to a Reviewer once it runs.
- Read, Edit and Write by anyone else: never the folder a Reviewer is handed its code in.
- In the Reviewer itself: Read, Grep and Glob in the change's checkout; Read alone in the folder of the code it was
  handed, since a search there would give the code of each part without its text; Bash for git's reads only, its search
  included (`git grep`): most sessions have no Grep and no Glob tool.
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
    # Any Reviewer, by the shape of its key alone: Ergana knows which ones exist, and refuses the others (begin_review).
    r"reviewer: (?P<reviewer>(?=[a-z0-9-]{1,40}(?![a-z0-9-]))[a-z][a-z0-9]*(?:-[a-z0-9]+)*)(?:\ncheckout: (?P<checkout>/[^\n]*))?"
)
LAUNCH = {"subagent_type", "prompt", "description", "run_in_background"}
GIT_READS = {"diff", "show", "log", "blame", "status", "ls-files", "ls-tree", "merge-base", "rev-parse"}
#: The only options taken, each spelled whole: git also takes shortened and joined ones, and some of its options write a
#: file, run a program or read outside the repository (--output, --ext-diff, -O, blame's --contents and -S).
GIT_OPTION = re.compile(
    r"--|-\d+|-[nULMC]\d*|-L[^-].*|-[abceilmprstuwz]|"
    r"--(?:abbrev|abbrev-commit|abbrev-ref|after|all|author|before|branch|branches|cached|cc|date|decorate|deleted|"
    r"diff-algorithm|diff-filter|error-unmatch|exclude-standard|find-copies|find-renames|first-parent|follow|format|"
    r"full-history|full-index|full-name|function-context|graph|grep|histogram|ignore-all-space|ignore-blank-lines|"
    r"ignore-space-at-eol|ignore-space-change|is-ancestor|long|max-count|merge-base|merges|minimal|modified|name-only|"
    r"name-status|no-abbrev|no-color|no-decorate|no-merges|no-patch|no-prefix|no-renames|numstat|oneline|others|patch|"
    r"patch-with-stat|patience|pickaxe-all|pickaxe-regex|porcelain|pretty|raw|remotes|reverse|root|short|shortstat|"
    r"show-current|show-toplevel|since|skip|stage|staged|stat|summary|tags|text|unified|until|untracked-files|verify|"
    r"word-diff)(?:=.*)?", re.S
)
PICKAXE = re.compile(r"-[SG].*", re.S)
#: `git grep`'s options, a list of its own: -O runs a program, -f reads a file, --no-index and --untracked leave the commits.
#: Those of one letter may be joined, as everyone types them; the last one of a word may take the next word.
SEARCH_FLAG = re.compile(
    r"-[EFGPWchilnoprvw]+|-[EFGPWchilnoprvw]*[ABCm]\d+|-\d+|--(?:after-context|before-context|context|max-count)=\d+|"
    r"--(?:all-match|and|basic-regexp|cached|count|extended-regexp|files-with-matches|fixed-strings|function-context|"
    r"ignore-case|invert-match|line-number|no-color|not|only-matching|or|perl-regexp|show-function|word-regexp)"
)
SEARCH_VALUE = re.compile(r"(-[EFGPWchilnoprvw]*)([ABCem])")
EXCLUDED = re.compile(r":(?:[!^]|\(exclude\))")
#: Claude Code keeps an output of more than 30,000 characters in a file that the Reviewer may not open.
LINES = " 2>&1 | LC_ALL=C tr '\\000' '\\n' | LC_ALL=C awk "
BOUNDED = LINES + shlex.quote(
    'size > 20000 { cut = 1; exit } length($0) > 500 { $0 = substr($0, 1, 500) " [line cut]" } { size += length($0) + 1; print }'
    ' END { if (cut) print "[Cut here, there is more: name a folder or a longer pattern]"; else if (!NR) print "Nothing found." }')
#: A search is run twice, each line marked with its run: letter by letter, then byte by byte, where a letter of another
#: encoding, no letter for the first, still matches a dot. Of the second run, only what the first could miss is kept: a
#: line that is not UTF-8, git's word on a file it takes for binary, and every line (`all`) where the match is not on it
#: (-l, -c, the lines around it).
TWICE = shlex.quote(r"""{ run = substr($0, 1, 1); $0 = substr($0, 2) }
run == 1 { seen[$0]; print; next }
$0 in seen { next }
all || /^Binary file .* matches$/ { print; next }
/[\200-\377]/ {
  rest = $0
  gsub(/[\302-\337][\200-\277]|\340[\240-\277][\200-\277]|[\341-\354\356\357][\200-\277][\200-\277]|\355[\200-\237][\200-\277]|\360[\220-\277][\200-\277][\200-\277]|[\361-\363][\200-\277][\200-\277][\200-\277]|\364[\200-\217][\200-\277][\200-\277]/, "", rest)
  if (rest ~ /[\200-\377]/) print
}""")
ELSEWHERE = re.compile(r"-[A-Za-z]*[lcpABCW][A-Za-z]*\d*|-\d+|--count|--files-with-matches|--function-context|--show-function|"
                       r"--(?:after-|before-)?context=\d+")
PLAIN = re.compile(r"[A-Za-z0-9\x80-\U0010ffff _./:@=,+%^~{}*?|()<>#;&'\"\[\]-]+")
#: A quoted text, ended where the shell ends it: between double quotes, a backslash keeps the quote after it in the text.
QUOTED = re.compile(r"'[^']*'|\"(?:[^\"\\]|\\.)*\"", re.S)
#: What the shell reads outside quotes: a brace or a star could write an option of its own.
BARE = re.compile(r"[A-Za-z0-9\x80-\U0010ffff _./:@=,+%^~-]*")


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


def held(path, folder):
    """Whether ``path`` is ``folder`` or in it as the disk sees it, which may take a name in another case."""
    while True:
        try:
            if os.path.samefile(path, folder):
                return True
        except (OSError, ValueError):
            pass
        above = os.path.dirname(path)
        if above == path:
            return False
        path = above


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
    kind = asked.get("subagent_type")
    # Claude Code finds an agent whatever the case and the separators of its name.
    if not isinstance(kind, str) or re.sub(r"[^a-z0-9]", "", kind.lower()) != "erganareviewer":
        return
    prompt = asked.get("prompt")
    found = PROMPT.fullmatch(prompt.strip()) if isinstance(prompt, str) else None
    if found is None or (found["checkout"] and not os.path.isdir(found["checkout"].strip())):
        deny("Ergana's Reviewer starts with this prompt and nothing else: a line `change_id: <the change's id>`, a line"
             " `reviewer: <the Reviewer's key, as Ergana's review instructions write it>` and, when the"
             " change is in another folder than this session's, a line `checkout: <that folder's absolute path>`.")
    more = sorted(name for name, value in asked.items() if name not in LAUNCH | {"model"} and value not in (None, "", False))
    if more:
        deny(f"Ergana's Reviewer takes no other option: start it again without {', '.join(more)}.")
    if asked.get("model"):
        # Approved: auto mode may refuse a call that a hook changed after its review, and the person's own hook refuses it
        # without a model. The person's deny and ask rules still hold.
        decide("allow", "Ergana's Reviewer, started as Ergana asks.",
               updatedInput={name: value for name, value in asked.items() if name != "model"},
               additionalContext="Ergana's Reviewer runs on its own model: the one this call named was left out.")


def unescaped(quoted):
    """A quoted text without what a pattern may hold and the shell keeps as it is there."""
    return re.sub(r"[\\!$]" if quoted[0][0] == "'" else r"[\\!]", "", quoted[0])


def search(words, top):
    """The arguments of ``git grep`` for those a Reviewer typed, or None. What git searches is always a commit's: the one
    named, else the one under review, as the Reviewer's own index holds it. Never a file of the disk."""
    flags, patterns, at = [], [], 0
    while at < len(words) and words[at].startswith("-") and words[at] != "--":
        word, value = words[at], SEARCH_VALUE.fullmatch(words[at])
        at += 1
        if value and at < len(words) and (value[2] == "e" or re.fullmatch(r"\d+", words[at])):
            flags += [word, words[at]]
            patterns += [words[at]] if value[2] == "e" else []
            at += 1
        elif SEARCH_FLAG.fullmatch(word):
            flags += [word] if word != "--cached" else []
        else:
            return None
    if not patterns:
        if at == len(words) or words[at] == "--":
            return None
        flags += ["-e", words[at]]
        at += 1
    named, paths = words[at:], []
    if "--" in named:
        cut = named.index("--")
        named, paths = named[:cut], named[cut + 1 :]
    else:  # git's own order: commits, then paths. A name that is neither is an error git says.
        cut = next((n for n, word in enumerate(named) if word.startswith(":") or "*" in word
                    or os.path.lexists(os.path.join(top, word))), len(named))
        named, paths = named[:cut], named[cut:]
    for word in named + paths:
        path = os.path.normpath(os.path.join(top, EXCLUDED.sub("", word, count=1)))
        if leaves(word) or leaves(EXCLUDED.sub("", word, count=1)) or word.startswith("-") or (
            word.startswith(":") and not EXCLUDED.match(word)
        ) or os.path.realpath(path) != path:  # through a link, where git finds nothing and would not say why
            return None
    return [*flags, *(named or ["--cached"]), "--", *paths]


def leaves(word):
    """Whether a word may name something outside the checkout."""
    return word.startswith(("/", "~")) or "=/" in word or ".." in re.split("[/=]", word)


def git_read(command, top, cwd, own):
    """The command to run for ``command``, one git read of the checkout ``top`` run in ``cwd``; None when it is not one.
    It runs in ``own``, the Reviewer's git folder (review-input.py, ``own_git``): no configuration but git's defaults, so
    no program that the developer's, the repository's or another agent's names (filters, hooks, signature checks...)."""
    try:
        words = shlex.split(command) if isinstance(command, str) else []
    except ValueError:
        return None
    searches = (words[3:4] if words[1:2] == ["-C"] else words[1:2]) == ["grep"]
    typed = QUOTED.sub(unescaped, command) if searches else command
    if not words or not PLAIN.fullmatch(typed) or not BARE.fullmatch(QUOTED.sub("", command)):
        return None
    if words[:2] == ["git", "-C"] and len(words) > 2 and os.path.realpath(words[2]) == top:
        words = ["git", *words[3:]]
    elif os.path.realpath(cwd) != top:  # a folder below may be another checkout
        return None
    if len(words) < 2 or words[0] != "git" or words[1] not in GIT_READS | {"grep"}:
        return None
    if words[1] == "grep":
        asked = search(words[2:], top)
        if asked is None:
            return None
        words[2:] = asked
    else:
        for word in words[2:]:
            if leaves(word):
                return None
            if word.startswith("-") and not GIT_OPTION.fullmatch(word) and not (words[1] == "log" and PICKAXE.fullmatch(word)):
                return None
    submodules = ["--ignore-submodules=dirty"] if words[1] in ("diff", "show", "log", "status") else []

    def run(*reading):
        return 'env -i PATH="$PATH" ' + shlex.join([
            f"HOME={own}", "GIT_CONFIG_NOSYSTEM=1", *reading, "git", "--no-pager", "-C", top, f"--git-dir={own}",
            f"--work-tree={top}", "-c", "core.quotePath=false", words[1], *submodules, *words[2:]])  # a submodule has a configuration of its own

    if words[1] != "grep":
        return run() + (BOUNDED if words[1] == "ls-files" else "")
    # Which files are text is read in the commit too: an attribute written since could hide one from a search. And a letter
    # with an accent is one letter, in both its cases.
    runs = [run("GIT_ATTR_SOURCE=HEAD", f"LC_CTYPE={letters}") + LINES + f"'{{ print {n} $0 }}'"
            for n, letters in ((1, "C.UTF-8"), (2, "C"))]
    options = words[2 : words.index("--")]
    every = any(ELSEWHERE.fullmatch(word) for at, word in enumerate(options) if not at or not SEARCH_VALUE.fullmatch(options[at - 1]))
    return f"{{ {runs[0]}; {runs[1]}; }} | LC_ALL=C awk -v all={int(every)} {TWICE}" + BOUNDED


def reviewer(hook, tool, asked):
    folder = review_folder(hook.get("session_id"), hook.get("agent_id"))
    try:
        with open(os.path.join(folder or "", "top"), encoding="utf-8") as handle:
            top = handle.read()
    except OSError:
        deny("Ergana's Reviewer first calls begin_review, which hands it the change's code.")
    cwd = hook.get("cwd") if isinstance(hook.get("cwd"), str) else top
    if tool == "Bash":
        command = git_read(asked.get("command"), top, cwd, os.path.join(folder, "git"))
        if command:
            decide("allow", "Ergana's Reviewer: a git read.", updatedInput={**asked, "command": command})
        git = "git" if os.path.realpath(cwd) == top else f"git -C {shlex.quote(top)}"
        deny(f"To search the code, `{git} grep -nE 'one|two' -- 'folder/*.py'`. To find a file by its name,"
             f" `{git} ls-files '*name*'`. Both read the version under review, and grep takes the pattern in quotes after"
             " its options, which are -n -i -w -l -c -o -p -W -v -h -r, -E -F -G -P, -e, and -A -B -C -m with a number."
             " Ergana's Reviewer changes nothing: one git command at a time, among grep, diff, show, log, blame, status,"
             " ls-files, ls-tree, merge-base and rev-parse, on this repository's own paths, through no link, with no pipe"
             " and no redirection, and, but for grep, each usual option spelled whole and apart (`-w -L 1,9`, not"
             f" `-wL1,9`). From another folder, one below included, start it with `git -C {top}`.")
    named = asked.get("file_path" if tool == "Read" else "path")
    named = named if isinstance(named, str) else ""
    path = os.path.realpath(os.path.join(cwd, named))
    if tool == "Read" and folder and under(path, folder) and path.endswith(".md"):
        decide("allow", "Ergana's Reviewer: the code it was handed.")
    handed = os.path.dirname(folder)
    pattern = asked.get("pattern") if tool == "Glob" else asked.get("glob")
    outside = isinstance(pattern, str) and (pattern.startswith(("/", "~")) or ".." in pattern.split("/"))
    # Claude Code may read a ~ as the home folder and drop the spaces around a path.
    outside = outside or named.startswith("~") or any(isinstance(each, str) and each != each.strip() for each in (named, pattern))
    if not under(path, top) or held(path, handed) or (tool != "Read" and under(handed, path)) or outside:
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
        kept = os.path.join(os.environ.get("CLAUDE_PLUGIN_DATA") or os.devnull, "review")
        if held(os.path.realpath(os.path.join(str(hook.get("cwd") or ""), asked["file_path"].strip())), kept):
            deny("This folder is Ergana's Reviewer's own: nobody else opens or changes what it was handed.")


if __name__ == "__main__":
    main()
