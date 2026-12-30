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

A push after a commit on the same line (#276): the commit is sent as above and, at the same time, plugin_settings is asked
for the pushed checkout's packs, whose answer is not waited for much longer than the commit's. With one on, the push gets its own before_edit and the checks run on what it changes and
on the files the commits are about to take (line_packs). A line with anything but known commands (repo-checks.py) cannot be judged
beforehand: it goes through, Enforced or not, and one line says so (DR-0405.D1: only a check that finishes and fails refuses).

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
import threading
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
#: the tool yet (an older Ergana) must not show an error on every subagent or at every session start (the rule packs'
#: probe, report_pack_tools). report_pack_checks is not quiet: a push whose checks could not be reported says so.
QUIET = {"session_agent", "subagent_stop", "report_pack_tools"}

ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
#: A branch or an origin URL sent as is: one line, no space or control character.
ONE_TOKEN = re.compile(r"[^\s\x00-\x1f\x7f]{1,500}")
#: The checkouts a subagent's finish fingerprints, at most (each takes up to 5 s).
MAX_CHECKOUTS = 4


def git(cwd, args, until):
    """git's output in cwd, stripped, or None (an error, or no time left before `until`)."""
    left = until - time.monotonic()
    if left < 0.2:
        return None
    try:
        r = subprocess.run(["git", "-C", cwd] + args, capture_output=True, text=True, timeout=left)
    except (OSError, subprocess.SubprocessError):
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
SEGMENTS = re.compile(r"&&|\|\||;|\||\n")
CD = re.compile(r"cd\s+(" + PLAIN_DIR + r")")
GIT_SHELL = re.compile(
    r"git((?:\s+(?:-C\s+" + PLAIN_DIR + r"|-c\s+[^\s$`'\"\\]+|--no-pager"
    r"|--paginate|-p|-P))*)\s+(commit|push)(?:\s.*)?")
#: `git checkout <x>` alone is left out: x may be a file.
SWITCH = re.compile(r"git\s+(?:switch(?:\s+(?:-c|-C|--create))?|checkout\s+-[bB])\s+(?!-)(" + PLAIN_DIR + r")(?:\s+[^\s-]\S*)?")
GIT_C = re.compile(r"-C\s+(" + PLAIN_DIR + r")")
GH_PR = re.compile(r"gh\s+pr\s+create(\s.*)?")
GH_HEAD = re.compile(r"(?:^|\s)(?:--head|-H)(?:\s+|=)(\S+)")
QUOTED = re.compile(r"'[^']*'|\"(?:[^\"\\]|\\.)*\"")


def unquoted(command):
    """The command with every heredoc's body dropped and every quoted string replaced by a bare Q: data the
    command only writes or prints (a script in a heredoc, a commit message, a PR body) is never read as a
    command, never splits a segment, and never reaches a request."""
    if "<<" in command:
        command = load("repo-checks.py")["without_heredocs"](command)
    return QUOTED.sub("Q", command)


def classify_shell(command, base):
    """(kind, directory, branch or None) of a shell command that commits, pushes or opens a pull request, or None.
    Fixed anchored patterns on each segment (split on && ; || |): `git [global options, -C dir] commit|push`,
    `gh pr create [--head branch]`. The directory is the -C directory, else the last plain `cd dir` before it,
    else `base`, each relative to the one before; a directory that is not a literal path gives None. The branch is
    `--head`'s, or the one the line switches to there first: this hook runs before it."""
    if not isinstance(command, str):
        return None
    here = base
    switched = {}
    for segment in SEGMENTS.split(unquoted(command)):
        segment = segment.strip()
        m = CD.fullmatch(segment)
        if m:
            here = None if here is None else os.path.normpath(os.path.join(here, m.group(1)))
            continue
        if re.fullmatch(r"cd(\s.*)?", segment):
            here = None  # a directory the hook cannot read from the text
            continue
        m = SWITCH.fullmatch(segment)
        if m:
            switched[here] = m.group(1) if m.group(1) != "Q" else None
            continue
        m = GIT_SHELL.fullmatch(segment)
        if m:
            where = here
            for d in GIT_C.findall(m.group(1)):
                where = None if where is None else os.path.normpath(os.path.join(where, d))
            return (m.group(2), where, switched.get(where)) if where else None
        m = GH_PR.fullmatch(segment)
        if m:
            head = GH_HEAD.search(m.group(1) or "")
            # `--head owner:branch` names a fork's branch: the branch is after the owner.
            value = head.group(1).rsplit(":", 1)[-1] if head else ""
            branch = value if value and value != "Q" and ONE_TOKEN.fullmatch(value) else None
            return ("pr", here, branch) if here else None
    return None


def shell_checkout(arguments, found, until):
    """before_edit for a shell command: `shell` (commit, push or pr) and the checkout's root hash, branch and
    origin (DR-0038.D1), never the command. The checkout's root, or None when the directory is no checkout:
    nothing is sent."""
    kind, folder, named = found
    if not os.path.isdir(folder):
        return None
    checked = checkout_of(folder, until)
    if checked is None:
        return None
    top, branch, origin, _ = checked
    fill_checkout(arguments, top, branch, origin)
    arguments["shell"] = kind
    if named:
        arguments["branch"] = named
    return top


#: Seconds kept after the checks of a push for the report to Ergana (its fresh headers included).
PACK_RESERVE = 30
#: The server's bound on one report's results (_RESULTS_MAX): more go in several reports.
PACK_PART = 200


#: Seconds the push gives plugin_settings to learn the packs on and where they apply: a cold start of the server
#: fits; the headers are the ones before_edit is sent with, made once (a token renewal is in their own budget).
PACK_SETTINGS_SECONDS = 12
#: On a commit and a push on one line, the packs are asked for with the commit: the seconds they may take after its answer,
#: and in all when the commit is not one Ergana is told of.
PACK_LATE_SECONDS = 1
PACK_ALONE_SECONDS = 3
#: On a commit and a push on one line, the seconds from the hook's start the packs' part may take when the repository has
#: checks of its own, which run after it.
PACK_BEFORE_CHECKS = 60


def tool_answer(url, headers, name, arguments, left):
    """The `result` of one tools/call, or None on a failure. No alarm: a thread can run it."""
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": name, "arguments": arguments}}).encode()
    try:
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        with urllib.request.build_opener(NoRedirect).open(req, timeout=left) as resp:
            res = json.loads(resp.read(MAX_ANSWER + 1).decode("utf-8"))["result"]
        return None if res.get("isError", False) else res
    except (OSError, ValueError, LookupError, TypeError, AttributeError, http.client.HTTPException):
        return None


def packs_on(url, headers, arguments, left):
    """plugin_settings' `rule_packs`, [] when no pack is on, None when they could not be learned."""
    try:
        res = tool_answer(url, headers, "plugin_settings", arguments, left)
        packs = json.loads("".join(i["text"] for i in res["content"] if i.get("type") == "text")).get("rule_packs")
    except (ValueError, LookupError, TypeError, AttributeError):
        return None
    return packs if isinstance(packs, list) else None


def projects_of(top, here, packs, also=(), whole=True):
    """The folders of the push's projects these packs apply to (pack-checks.py folders), or None. `also`: files about to
    be committed; not `whole`: they are not all known, and every project of the checkout counts."""
    given = {"packs": packs, "also": sorted(also), "all": not whole} if also or not whole else packs
    try:
        r = subprocess.run([sys.executable, "-I", os.path.join(here, "pack-checks.py"), "folders", top],
                           input=json.dumps(given), capture_output=True, text=True, timeout=10)
        folders = json.loads(r.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return [f for f in folders if isinstance(f, str) and not os.path.isabs(f)] if isinstance(folders, list) else None


def pack_folders(top, here, url, headers, arguments, until):
    """The push's projects a rule pack on applies to, repo-relative (pack-checks.py folders, with plugin_settings'
    `rule_packs`, asked with before_edit's headers): Ergana serves `pack_checks` for those folders only. Returns
    (folders, learned): an answer with no pack on is ([], True); a failure, or the packs not learned by `until`, is
    ([], False), and the push then goes through with the not-run line, never silently (DR-0405.D1)."""
    left = min(PACK_SETTINGS_SECONDS, until - time.monotonic())
    if left < MIN_LEFT:
        return [], False
    signal.signal(signal.SIGALRM, on_alarm)
    signal.setitimer(signal.ITIMER_REAL, left)
    try:
        packs = packs_on(url, headers, arguments, left)
    except Slow:
        packs = None
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
    folders = projects_of(top, here, packs) if packs else packs
    return folders or [], folders is not None


def printable(line):
    """A server-worded line on one line with no control character (it could hold an escape sequence)."""
    return "".join(c for c in " ".join(str(line).split()) if c.isprintable())


def pack_gate(text, hook, sid, top, here, deadline, learned, repo=None, start=None, also=()):
    """The answer of a push's before_edit with the rule packs' checks run (DR-0402.D1 to DR-0405.D1, DR-0456.D1): `pack_checks`
    is taken out of it (Claude Code is only ever told its own hook JSON); with checks and no deny already, pack-checks.py
    runs them on the files the push changes, report_pack_checks carries the results (one report per PACK_PART, sent
    one after another), and Ergana's answers decide: any refuse is a deny with its line and the findings as
    additionalContext, allow lets the push through (an Advisory
    pack's findings, DR-0463.D1, still reach the agent as additionalContext and its line the developer). With no refusal, a
    report that fails is the usual could-not-reach line (exit 1: the push goes through). Packs not learned (pack_folders) add the
    not-run line to an answer that does not deny. The plugin words no line but those. `also`: files about to be committed."""
    try:
        body = json.loads(text) if text.strip() else {}
    except ValueError:
        return text
    if not isinstance(body, dict):
        return text
    if "pack_checks" not in body:
        out = body.get("hookSpecificOutput")
        if learned or (isinstance(out, dict) and out.get("permissionDecision") == "deny"):
            return text
        before = [body["systemMessage"]] if isinstance(body.get("systemMessage"), str) and body["systemMessage"] else []
        body["systemMessage"] = "\n".join(before + [say("hook.pack_check_not_run")])
        return json.dumps(body, separators=(",", ":"))
    checks = body.pop("pack_checks")
    wants_lines = body.pop("pack_lines", None) is True  # only exactly true; never shown to Claude Code
    denied = isinstance(body.get("hookSpecificOutput"), dict) and body["hookSpecificOutput"].get("permissionDecision") == "deny"
    if denied or not isinstance(checks, list) or not checks:
        return json.dumps(body, separators=(",", ":"))
    folder = os.environ.get("CLAUDE_PROJECT_DIR") or hook.get("cwd")
    session = checkout_of(folder, time.monotonic() + 3) if isinstance(folder, str) and os.path.isabs(folder) else None
    budget = max(deadline - time.monotonic() - PACK_RESERVE, 0)
    found = {"results": [], "time_budget_exhausted": False, "notes": ["not_run"]}
    try:
        r = subprocess.run([sys.executable, "-I", os.path.join(here, "pack-checks.py")], capture_output=True, text=True,
                           input=json.dumps({"top": top, "session_top": session[0] if session else None,
                                             "checks": checks, "budget": budget, **({"lines": True} if wants_lines else {}),
                                             **({"also": sorted(also)} if also else {})}),
                           timeout=budget + 10)
        found = json.loads(r.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    if not isinstance(found, dict):
        found = {"results": [], "notes": ["not_run"]}
    lines = {"not_run": say("hook.pack_check_not_run"), "capped": say("hook.pack_files_capped"),
             "unparsed": say("hook.pack_files_unparsed"), "partly": say("hook.pack_line_partly")}
    shown = [lines[n] for n in found.get("notes", []) if n in lines]
    # a file a check could not lint (a parse error, one the type checker cannot find): named with ESLint's reason
    unchecked = found.get("unchecked")
    shown += ["%s: %s (%s)" % (say("hook.pack_file_unchecked"), printable(u["file"]), printable(u["reason"]))
              for u in (unchecked if isinstance(unchecked, list) else [])
              if isinstance(u, dict) and isinstance(u.get("file"), str) and isinstance(u.get("reason"), str)]
    results, exhausted = found.get("results"), found.get("time_budget_exhausted") is True
    answers, failure = [], None
    if (isinstance(results, list) and results) or exhausted:
        results = results if isinstance(results, list) else []
        # the server takes PACK_PART results a report (#267): parts one after another, never two at once (two parts of a
        # push writing the same pack's tool state could deadlock on the server), each in the time left; a refusal one
        # part gave still refuses when another fails or the time runs out before it is sent
        if len(results) > PACK_PART:  # a missing tool goes last: the state the server keeps is the last part's
            results = sorted(results, key=lambda r: isinstance(r, dict) and r.get("outcome") == "tool_missing")
        parts = [results[i:i + PACK_PART] for i in range(0, len(results), PACK_PART)] or [[]]
        for i, part in enumerate(parts):
            # repo: the pushed checkout's origin, so the results are judged for its packs, not the session's (#2684)
            pack = {"results": part, "time_budget_exhausted": exhausted and i == len(parts) - 1, "repo": repo}
            if start is not None and i == 0:  # whole milliseconds from the hook's start to the report, once a push
                pack["duration_ms"] = min(int((time.monotonic() - start) * 1000), 600000)  # the server's bound
            if isinstance(found.get("changed_lines"), bool):  # an old pack-checks.py never sends it, nor an old server asks
                pack["changed_lines"] = found["changed_lines"]
            left = min(deadline - time.monotonic(), 25)
            if left < MIN_LEFT + 2:
                failure = failure or say("hook.server_too_slow")
                break
            try:
                r = subprocess.run([sys.executable, "-I", os.path.abspath(__file__), "report_pack_checks",
                                    str(max(1, int(min(15, left - 2)))), "results=.pack_report.results",
                                    "time_budget_exhausted=.pack_report.time_budget_exhausted",
                                    "repo=.pack_report.repo", "duration_ms=.pack_report.duration_ms",
                                    "changed_lines=.pack_report.changed_lines"],
                                   capture_output=True, text=True, timeout=left,
                                   input=json.dumps({"session_id": sid, "cwd": hook.get("cwd"), "pack_report": pack}))
            except (OSError, subprocess.SubprocessError):
                failure = failure or say("hook.server_too_slow")
                continue
            if r.returncode != 0:
                failure = failure or r.stderr or say("hook.server_unreachable")
                continue
            try:
                answer = json.loads(r.stdout) if r.stdout.strip() else {}
            except ValueError:
                answer = {}
            answers.append(answer if isinstance(answer, dict) else {})
    said = lambda a: isinstance(a.get("message"), str) and a["message"].strip()
    refused = [a for a in answers if a.get("decision") == "refuse" and said(a)]
    if failure and not refused:
        fail(failure)
    ordered = refused + [a for a in answers if a not in refused]
    contexts = [a["additionalContext"] for a in ordered if isinstance(a.get("additionalContext"), str)]
    context = "\n\n".join(c for c in contexts if c.strip())
    messages = list(dict.fromkeys(printable(a["message"]) for a in ordered if said(a)))
    if refused:
        body["hookSpecificOutput"] = {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                      "permissionDecisionReason": messages[0]}
        if contexts:
            body["hookSpecificOutput"]["additionalContext"] = context
        shown += messages[1:]
    elif messages:
        shown += messages
        out = body.get("hookSpecificOutput")
        if context and (out is None or isinstance(out, dict)):
            out = body["hookSpecificOutput"] = out or {"hookEventName": "PreToolUse"}
            before = out.get("additionalContext")
            out["additionalContext"] = f"{before}\n\n{context}" if isinstance(before, str) and before else context
    if shown:
        before = [body["systemMessage"]] if isinstance(body.get("systemMessage"), str) and body["systemMessage"] else []
        body["systemMessage"] = "\n".join(before + shown)
    return json.dumps(body, separators=(",", ":"))


def denies(text):
    """Whether a hook's answer refuses the call."""
    try:
        return json.loads(text)["hookSpecificOutput"]["permissionDecision"] == "deny"
    except (ValueError, LookupError, TypeError):
        return False


def with_lines(text, lines):
    """A hook's answer with these lines for the person, each once."""
    try:
        body = json.loads(text) if text.strip() else {}
    except ValueError:
        body = {}
    body = body if isinstance(body, dict) else {}
    before = body.get("systemMessage")
    shown = [before] if isinstance(before, str) and before else []
    shown += [x for x in dict.fromkeys(lines) if x not in "\n".join(shown).split("\n")]
    if shown:
        body["systemMessage"] = "\n".join(shown)
    return json.dumps(body, separators=(",", ":"))


def line_pushes(line, base, checks, until):
    """The checkouts a line with a commit before a push pushes: {"top", "branch", "origin", "commits", those the pushes
    take there, "sure", whether the text tells them}. The session's own, with "top" None, stands for the pushes whose folder the text does not tell."""
    out = {}
    for push in line["pushes"]:
        folder = push["folder"]
        there = checkout_of(folder, until) if folder and os.path.isdir(folder) else None
        top, branch, repo = there[:3] if there else (None, None, None)
        if there is None:
            own = checkout_of(os.environ.get("CLAUDE_PROJECT_DIR") or base, until)
            repo = own[2] if own else None
        one = out.setdefault(top, {"top": top, "branch": branch, "origin": repo, "commits": [], "sure": True})
        exists = lambda name: git(top, ["show-ref", "--verify", "refs/heads/" + name], until) is not None
        if top and push["commits"]:
            takes = checks["carries"](push, branch, exists) if push["sure"] else None
            if takes is None:
                one["sure"] = False
            elif takes:
                one["commits"] = push["commits"]  # a later push has the commits before it too
    return list(out.values())


def learn_packs(pushes, url, headers, arguments):
    """Asks for each push's packs, in threads, while the commit is asked about: the answer lands in `packs`."""
    for one in pushes:
        asked = {k: arguments[k] for k in ("session_id", "plugin_version") if k in arguments}
        if one["origin"]:
            asked["repo"] = one["origin"]

        def learn(one=one, asked=asked):
            one["packs"] = packs_on(url, headers, asked, PACK_SETTINGS_SECONDS)
        one["packs"], one["learning"] = None, threading.Thread(target=learn, daemon=True)
        one["started"] = time.monotonic()
        one["learning"].start()


def line_packs(text, failure, pushes, call, checks, arguments, hook, sid, version, here, cwd, deadline, start):
    """The commit's answer with the rule packs' checks of the pushes after it (learn_packs came first): (text, failure).
    No pack on: both as they came. A push that cannot be judged beforehand goes through with one line; "plain", a push this
    hook judged before it read the whole line, still gets the checks of what is already there. Packs not learned by the time
    the commit is answered: no pack is known to be on, and the line goes through as a commit alone does, with no more wait."""
    global HELD
    url, headers = call
    if failure:  # its line says already that Ergana did not answer
        return text, failure
    answered = time.monotonic()
    for one in pushes:
        ends = one["started"] + (PACK_SETTINGS_SECONDS if one.get("plain") else 0 if text else PACK_ALONE_SECONDS)
        one["learning"].join(max(min(max(ends, answered + PACK_LATE_SECONDS), deadline - MIN_LEFT) - time.monotonic(), 0))
        packs, top = one["packs"], one["top"]
        if packs == []:
            continue
        if packs is None:
            if one.get("plain"):
                text = with_lines(text, [say("hook.pack_check_not_run")])
            else:
                print("ergana: the rule packs on were not learned in time, so this push is not checked", file=sys.stderr)
            continue
        if top is None:
            text = with_lines(text, [say("hook.pack_line_partly")])
            continue
        folder = os.environ.get("CLAUDE_PROJECT_DIR") or cwd
        until = min(deadline, start + PACK_BEFORE_CHECKS) if checks["own_checkouts"](folder, folder) else deadline
        also, whole = checks["committed"](os.path.realpath(top), one["commits"], min(time.monotonic() + 10, until - 5)) \
            if one["sure"] else ((), False)
        folders = projects_of(top, here, packs, also, whole)
        if not folders:
            if folders is None:
                text = with_lines(text, [say("hook.pack_check_not_run")])
            continue
        given = {k: arguments[k] for k in ("session_id", "plugin_version", "agent_type", "agent_id") if k in arguments}
        fill_checkout(given, top, one["branch"], one["origin"])
        given.update(shell="push", pack_folders=folders)
        HELD = True
        try:
            answer = ask("before_edit", url, headers, given, hook, sid, version, None, top, here, cwd, until, start,
                         commit_wait() - (time.monotonic() - start))  # both questions in the wait of one
            if denies(answer):
                return answer, None
            try:
                served = json.loads(answer) if answer.strip() else {}
            except ValueError:
                served = {}
            served = served if isinstance(served, dict) else {}
            if isinstance(served.get("systemMessage"), str) and served["systemMessage"]:
                text = with_lines(text, served["systemMessage"].split("\n"))
            pack_checks = served.get("pack_checks")
            if not isinstance(pack_checks, list) or not pack_checks:
                continue
            if not whole and not one.get("plain"):
                text = with_lines(text, [say("hook.pack_line_partly")])
                continue
            body = json.loads(with_lines(text, []))
            body.update({k: served[k] for k in ("pack_checks", "pack_lines") if k in served})
            text = pack_gate(json.dumps(body), hook, sid, top, here, until, True, one["origin"], start,
                             also if whole else ())
            if not whole and not denies(text) and say("hook.pack_check_not_run") not in \
                    str(json.loads(text).get("systemMessage")).split("\n"):
                text = with_lines(text, [say("hook.pack_line_partly")])
        except Unanswered as error:
            text = with_lines(text, [str(error)])
        finally:
            HELD = False
        if denies(text):
            return text, None
    return text, None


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
    found, pushes = [], []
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
            line = checks["line_of"](command, base)
            found = checks["worth_checking"](line["commits"], os.environ.get("CLAUDE_PROJECT_DIR") or base, base)
            if any(push["commits"] for push in line["pushes"]):
                pushes = line_pushes(line, base, checks, min(deadline, start + 3))
                if shell is not None and shell[0] == "push":  # a commit classify_shell does not read; the push is below
                    judged = checkout_of(shell[1], min(deadline, start + 3)) if os.path.isdir(shell[1]) else None
                    for one in pushes:
                        one["plain"] = judged is not None and one["top"] == judged[0]
                    shell = ("commit",) + shell[1:]
        if shell is None and not found and not pushes:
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
            if not found and not pushes:
                return 0
            shell = None
    elif tool == "before_edit" and not found and not pushes:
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

    if found or pushes:
        text, failure = "", None
        learn_packs(pushes, url, headers, arguments)
        HELD = True
        try:
            if shell is not None:  # else a commit Ergana is not told of: only its checks
                text = ask(tool, url, headers, arguments, hook, sid, version, shell, pushed, here, cwd, deadline,
                           start, commit_wait())
        except Unanswered as error:
            failure = str(error)
        finally:
            HELD = False
        if pushes and not denies(text):
            text, failure = line_packs(text, failure, pushes, (url, headers), checks, arguments, hook, sid, version, here,
                                       cwd, deadline, start)
        return commit_answer(text, failure, checks, found, hook, sid, start, timeout, parent)
    if elsewhere:
        sent = {"plugin_version": version} if "plugin_version" in arguments else {}
        text = ask_elsewhere(sid, hook.get("cwd"), deadline, min(deadline - 1, time.monotonic() + 3),
                             lambda facts: ask(tool, url, headers, dict(sent, **facts), hook, sid, version, shell,
                                               pushed, here, cwd, deadline, start))
    else:
        text = ask(tool, url, headers, arguments, hook, sid, version, shell, pushed, here, cwd, deadline, start)
    sys.stdout.buffer.write(text.encode("utf-8", "replace"))
    return 0


def ask(tool, url, headers, arguments, hook, sid, version, shell, pushed, here, cwd, deadline, start, wait=None):
    """The call to Ergana and the text of its answer; `fail` on anything else. `wait` caps the call."""
    listing, stop_ask = tool == "tools_list", tool == "check_done" and arguments.get("at_stop") is True
    learned = True
    if shell is not None and shell[0] == "push":
        asked = {"session_id": sid, "plugin_version": version} if "plugin_version" in arguments else {"session_id": sid}
        if "repo" in arguments:
            asked["repo"] = arguments["repo"]  # the pushed checkout's packs, not the session's last repository
        arguments["pack_folders"], learned = pack_folders(pushed, here, url, headers, asked, deadline - MIN_LEFT)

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
    if shell is not None and shell[0] == "push":
        text = pack_gate(text, hook, sid, pushed, here, deadline, learned, arguments.get("repo"), start)
    return text


if __name__ == "__main__":
    sys.exit(main())
