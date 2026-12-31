#!/usr/bin/env python3
"""PreToolUse (through ergana-tools.sh) of begin_check and record_check: builds the call's input.

Usage: python3 -I check-input.py <begin_check|record_check> --session <id> --cwd <folder>
           [--agent-id <id>] [--fingerprint <64 hex>]
with the input the shell script built on stdin. It prints the hook's answer: updatedInput, or a deny
with its reason. The input is rebuilt from known fields only, so what the agent typed under any other
name, and any `files`, `left_out`, `left_out_count`, `diff`, `check_id` or `agent_id` whatever its
JSON type, never reaches Ergana: those come from the plugin.

begin_check: runs check-prepare.py (its refusal denies the call with its reason), clears the stored
nonce (a new batch is served a new one), then adds `files`, `left_out`, `left_out_count` and `diff`
from the check folder, `check_id` once the folder holds one, and `agent_id` from the hook input.
Two fields are the plugin's alone and only for an Ergana that lists them (server-fields.py): begin_check's
existing_code (true when existing-code.py handed the judge at least one unit; check-work.py hands it) and record_check's
tokens (the four sums of the judge's own transcript). They are never in the known fields below, so what the agent
typed under those names never reaches Ergana. When the existing code could not be looked up, one line tells the person
why, once per reason and check (#204); the check runs without it.
record_check: denied when the folder holds no files.json (begin_check was not called, or the check
was recorded already); a record_check with verdicts is denied unless its `code_nonce` is the nonce
check-work.py stored for the batch it served (the judge saw no code otherwise); one with no verdicts
(nothing left to judge) needs none; `code_nonce` is dropped. Code past 40,000 characters is in work.md: verdicts are
denied too while a line of it was not shown to the judge, read in the judge's own transcript (unread), which names them. When that
transcript cannot tell, the nonce decides alone and one line tells the person, once per check.
It adds `files`, `diff` and `check_id`.
Both are denied when the serialized input would pass 240,000 bytes: Ergana's /mcp takes 262,144,
and a full batch's verdicts need the room left.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time

LIMIT_BYTES = 240_000
HERE = os.path.dirname(os.path.abspath(__file__))
HOOK_SECONDS = 50  # the PreToolUse hook's 60 s, less what ergana-tools.sh itself takes
TRANSCRIPT_MAX_BYTES = 32_000_000
HEX64 = re.compile(r"^[0-9a-f]{64}$")


def deny(reason):
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": reason,
                }
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
    )
    return 0


def is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def is_str(value):
    return isinstance(value, str)


# The fields an agent's call may carry, with their JSON types (Ergana's BeginCheckInput and
# RecordCheckInput; branch and repo are the shell script's, not the agent's).
BEGIN = {"session_id": is_str, "part": is_int, "full": lambda v: isinstance(v, bool)}
RECORD = {
    "session_id": is_str,
    "edit_seq": is_int,
    "diff_sha256": is_str,
    "base_sha": is_str,
    "verdicts": lambda v: isinstance(v, list),
    "code_nonce": is_str,
    "branch": is_str,
    "repo": is_str,
}


def load(name):
    """The names of the script `name` beside this one, loaded by its path (`python3 -I` keeps this folder off sys.path)."""
    path = os.path.join(HERE, name)
    scope = {"__name__": "ergana_" + name.partition(".")[0].replace("-", "_"), "__file__": path}
    with open(path, encoding="utf-8") as handle:
        exec(compile(handle.read(), path, "exec"), scope)  # no __pycache__ in the plugin's folder
    return scope


TRANSCRIPTS = load("transcripts.py")


def server_fields(data, session, cwd):
    """{tool: [new fields this Ergana lists]}; {} when it cannot be known (then no new field is sent)."""
    try:
        return load("server-fields.py")["fields"](data, session, cwd)
    except Exception:  # noqa: BLE001  a probe that fails never stops a check
        return {}


def own_checkouts(session, cwd, fingerprint, until):
    """`checkouts` for the check's tool (own-work.py): the check's own checkout first and counted as changed, since its
    diff is the one judged, under its repository's rules; then the others this session changed. None on any error."""
    try:
        hook = load("ergana-hook.py")
        given = fingerprint if re.fullmatch(r"[0-9a-f]{64}", fingerprint or "") else hook["fingerprints"](cwd, until)[0]
        listed = load("own-work.py")["checkouts"](session, cwd, until, hook["checkout_of"], hook["fingerprints"], given)
    except Exception:  # noqa: BLE001  a list that cannot be built leaves the check as it was
        return None
    if listed:
        listed[0].pop("changed", None)
    return listed


def transcript_of(path, session, agent_id):
    """(the projects folder, the name) of the judge's own transcript: <session>/subagents/agent-<agent_id>.jsonl, beside
    the <session>.jsonl that the hook gives (Claude Code 2.1.346), or the judge's own when the hook gives that."""
    found = TRANSCRIPTS["place"](path, session)
    if found is None or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", agent_id or ""):
        return None
    projects, name = found
    whose = TRANSCRIPTS["whose"](name)[1]
    if whose:
        return found if whose == agent_id else None
    return projects, f"{name[:-len('.jsonl')]}/subagents/agent-{agent_id}.jsonl"


def entries_of(path, session, agent_id):
    """The entries of the judge's own transcript so far, or None when it cannot be read. Opened as transcripts.py says,
    of a size it can hold."""
    found = transcript_of(path, session, agent_id)
    fd = TRANSCRIPTS["open_transcript"](*found)[0] if found else None
    if fd is None:
        return None
    try:
        with os.fdopen(fd, "rb") as handle:
            if os.fstat(fd).st_size > TRANSCRIPT_MAX_BYTES:
                return None
            raw = handle.read(TRANSCRIPT_MAX_BYTES + 1)
    except OSError:
        return None
    entries = []
    for line in raw.decode("utf-8", "replace").split("\n"):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and isinstance(entry.get("message"), dict):
            entries.append(entry)
    return entries


def summed(entries):
    """The four sums of the usage of the assistant messages, or None: one usage per message id, the last. Numbers that
    cannot be true (usage_of) are refused. Nothing but these four whole numbers leaves the machine."""
    usages = {}
    for number, entry in enumerate(entries or ()):
        used = TRANSCRIPTS["usage_of"](entry)
        if used is not None:
            usages[used[0] or f"line-{number}"] = used[2]
    if not usages or None in usages.values():
        return None
    return dict(zip(("input", "cache_write", "cache_read", "output"), map(sum, zip(*usages.values()))))


def judge_tokens(path, session, agent_id):
    """The four sums of the judge's own transcript so far, or None when it cannot be read."""
    return summed(entries_of(path, session, agent_id))


def check_recorded(entries):
    """Whether this judge's record_check completed a check since it was last asked something: Ergana's answer then holds
    an outcome. A call the hook or Ergana refused, and a batch with pairs left, complete none. A judge written to again
    answers without recording, and another may have recorded the session's last check meanwhile."""
    calls, recorded = set(), False
    for entry in entries or ():
        content = entry["message"].get("content")
        if entry.get("type") == "user" and isinstance(content, str) and not entry.get("isMeta"):
            recorded = False
        for block in content if isinstance(content, list) else ():
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use" and str(block.get("name")).endswith("__record_check"):
                calls.add(str(block.get("id")))
            if block.get("type") != "tool_result" or str(block.get("tool_use_id")) not in calls or block.get("is_error"):
                continue
            answer = block.get("content")
            texts = [answer] if isinstance(answer, str) else [
                part.get("text") for part in answer if isinstance(part, dict)] if isinstance(answer, list) else []
            for text in texts:
                try:
                    told = json.loads(text) if isinstance(text, str) else None
                except ValueError:
                    continue
                if isinstance(told, dict) and "outcome" in told:
                    recorded = True
    return recorded


def unread(folder, entries):
    """The lines of work.md that no Read showed this judge, as (first, last) pairs; [] with no such file, None when the
    transcript cannot tell. A line counts when it was shown with its own text: the file's name stays the same from one
    batch to the next."""
    path = os.path.join(folder, "work.md")
    text = read(folder, "work.md")
    if text is None:
        return []
    if entries is None:
        return None
    lines = text.removesuffix("\n").split("\n")
    calls, shown, numbered, plain, known = set(), set(), False, False, False
    for entry in entries:
        content = entry["message"].get("content")
        for block in content if isinstance(content, list) else ():
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use":
                known = known or str(block.get("name")).endswith("__begin_check")
                given = block.get("input")
                named = given.get("file_path") if isinstance(given, dict) else None
                if block.get("name") == "Read" and isinstance(named, str) and os.path.realpath(named) == os.path.realpath(path):
                    calls.add(str(block.get("id")))
            if block.get("type") != "tool_result" or str(block.get("tool_use_id")) not in calls or block.get("is_error"):
                continue
            answer = block.get("content")
            texts = [answer] if isinstance(answer, str) else [
                part.get("text") for part in answer if isinstance(part, dict)] if isinstance(answer, list) else []
            for part in texts:
                # Text with no numbered line at all, but for the notice of a read past the end.
                plain = plain or (isinstance(part, str) and not part.lstrip().startswith("<system-reminder>"))
                for line in part.split("\n") if isinstance(part, str) else ():
                    found = re.match(r" *([0-9]{1,8})(?:\t|\u2192)(.*)", line, re.DOTALL)
                    number = int(found[1]) if found else 0
                    if 0 < number <= len(lines) and found[2].rstrip() == lines[number - 1].rstrip():
                        shown.add(number)
                    numbered = numbered or found is not None
    # A transcript in a form this script does not know (no begin_check in it, or reads whose lines carry no number):
    # nothing can be told.
    if not known or (plain and not numbered):
        return None
    left = []
    for number in range(1, len(lines) + 1):
        if number in shown:
            continue
        if left and left[-1][1] == number - 1:
            left[-1] = (left[-1][0], number)
        else:
            left.append((number, number))
    return left


def final_tokens(path, session, agent_id, agent_type, reply=None):
    """What a stopped judge or simulation agent used, to its last reply (at_last_reply), or None. A judge that recorded
    no check has none to send: Ergana would write them on the session's last check, another judge's."""
    entries = TRANSCRIPTS["at_last_reply"](lambda: entries_of(path, session, agent_id), reply)
    if agent_type == "ergana:check" and not check_recorded(entries):
        return None
    return summed(entries)


def existing_units(folder, cwd, seconds):
    """(how many of the check's files got existing code, why some were skipped or None): existing-code.py writes it
    beside their prepared diffs, in at most `seconds`: it stops itself 3 s before, and one that has to be killed is
    remembered as failed for its base."""
    argv = [sys.executable, "-I", os.path.join(HERE, "existing-code.py"), "--cwd", cwd, "--folder", folder,
            "--seconds", str(max(seconds - 3, 1))]
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=seconds)
        answer = json.loads(done.stdout)
        units, why = answer.get("units"), answer.get("skipped")
    except subprocess.TimeoutExpired:
        try:
            with open(os.path.join(folder, "existing", "failed"), "w", encoding="utf-8"):
                pass
        except OSError:
            pass
        return 0, "time"
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        return 0, "other"
    return units if is_int(units) and units > 0 else 0, why


def told_once(folder, why):
    """The person's line for what this check goes without (existing code, or the proof that all of a large change was
    read), or None when this check said it already."""
    path = os.path.join(folder, "existing-told")
    before = (read(folder, "existing-told") or "").split()
    if not why or why in before:
        return None
    try:
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(" ".join(before + [why]) + "\n")
        say = load("texts.py")["say"]
    except Exception:  # noqa: BLE001  a line that cannot be said never stops a check
        return None
    if why == "unread":
        return say("check.read_unknown")
    if why == "files":
        return say("check.existing_files")
    if why == "time":
        return say("check.existing_time")
    return say("check.existing_base") if why == "base" else say("check.existing_other")


def existing_lines(folder):
    """The lines (30 characters or more) of the existing code handed to the judge: none may come back in a reason."""
    out = set()
    base = os.path.join(folder, "existing")
    try:
        names = [n for n in os.listdir(base) if n.endswith(".txt")]
    except OSError:
        return out
    for name in names:
        for line in (read(base, name) or "").split("\n"):
            if len(line.strip()) >= 30:
                out.add(line.strip())
    return out


def read(folder, name):
    try:
        with open(os.path.join(folder, name), encoding="utf-8") as handle:
            return handle.read()
    except OSError:
        return None


def folder_of(data, session, cwd):
    try:
        key = subprocess.run(
            [os.path.join(HERE, "fingerprint.sh"), "--key", "."],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=8,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return os.path.join(data, "check", f"{session}.{key}") if key.isdigit() else None


def prepare(session, cwd, fingerprint):
    """check-prepare.py's answer (a dict) or a reason (a string)."""
    argv = [sys.executable, "-I", os.path.join(HERE, "check-prepare.py"), "--session", session]
    argv += ["--cwd", cwd]
    if fingerprint:
        argv += ["--fingerprint", fingerprint]
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=58)
    except (OSError, subprocess.SubprocessError):
        return "Ergana's plugin could not prepare the change's files in time: try again."
    try:
        out = json.loads(done.stdout)
    except ValueError:
        return "Ergana's plugin could not prepare the change's files: try again."
    if done.returncode != 0 or not isinstance(out, dict) or "error" in out:
        reason = out.get("error") if isinstance(out, dict) else None
        return f"Ergana's check could not prepare the change: {reason or 'unknown error'}"
    return out


def main(argv):
    started = time.monotonic()
    parser = argparse.ArgumentParser()
    parser.add_argument("tool", choices=("begin_check", "record_check"))
    parser.add_argument("--session", required=True)
    parser.add_argument("--cwd", default="")
    parser.add_argument("--agent-id", default="")
    parser.add_argument("--fingerprint", default="")
    parser.add_argument("--transcript", default="")
    args = parser.parse_args(argv)
    try:
        given = json.loads(sys.stdin.read())
    except ValueError:
        given = None
    if not isinstance(given, dict):
        return deny("Ergana could not read this call: its input is not an object. Try again.")
    data = os.environ.get("CLAUDE_PLUGIN_DATA", "")
    if not data:
        return deny("Ergana's plugin has no data folder, so the check cannot run.")
    if not (args.cwd and os.path.isdir(args.cwd)):
        return deny("Ergana could not read this call: no working folder. Try again.")
    folder = folder_of(data, args.session, args.cwd)
    if folder is None:
        return deny("Ergana's check needs a git repository: this folder is in none.")
    known = BEGIN if args.tool == "begin_check" else RECORD
    new = {k: v for k, v in given.items() if k in known and known[k](v)}
    new["session_id"] = args.session
    why = None  # what the call goes without, told to the person only once it is let through
    if args.tool == "begin_check":
        prepared = prepare(args.session, args.cwd, args.fingerprint)
        if isinstance(prepared, str):
            return deny(prepared)
        try:
            os.remove(os.path.join(folder, "nonce"))  # the stored nonce is of the last batch
        except OSError:
            pass
        new["files"] = prepared["files"]
        # Existing code is shown to the judge on this machine (check-work.py); Ergana is only told that it was, and
        # only when it lists the field.
        # Both steps share the hook's 60 s with the preparation above: what is left, less a margin, or none.
        left, why = HOOK_SECONDS - (time.monotonic() - started), "time"
        if left >= 8:
            listed = "existing_code" in server_fields(data, args.session, args.cwd).get("begin_check", [])
            left = HOOK_SECONDS - (time.monotonic() - started)
            units = 0
            if not listed:
                why = None  # an Ergana that does not take it: nothing was to be looked up
            elif left >= 8:
                units, why = existing_units(folder, args.cwd, min(20, left))
            if units:
                new["existing_code"] = True
        new["left_out"] = prepared["left_out"]
        new["left_out_count"] = prepared["left_out_count"]
        if prepared.get("diff") is not None:
            new["diff"] = prepared["diff"]
        if re.fullmatch(r"[A-Za-z0-9_-]{1,128}", args.agent_id or ""):
            new["agent_id"] = args.agent_id
    else:
        stored = read(folder, "files.json")
        try:
            files = json.loads(stored)["files"] if stored else None
        except (ValueError, KeyError, TypeError):
            files = None
        if files is None:
            return deny(
                "Ergana's plugin holds no prepared files for this check (begin_check was not"
                " called for this change, or it was recorded already): call begin_check first."
            )
        verdicts = new.get("verdicts")
        nonce = (read(folder, "nonce") or "").strip()
        if verdicts:
            typed = new.get("code_nonce")
            if not nonce or typed != nonce:
                return deny(
                    "Ergana's plugin refuses verdicts that do not carry the nonce of the code you"
                    " were given: judge the code that follows begin_check's answer (or the file it"
                    " names), then pass its nonce as code_nonce. If no code followed, call"
                    " begin_check again."
                )
            left = unread(folder, entries_of(args.transcript, args.session, args.agent_id))
            if left is None:  # the nonce decides alone, and the person is told
                why = "unread"
            if left:
                named = ", ".join(f"{a} to {b}" if a != b else str(a) for a, b in left[:10])
                more = f" and {len(left) - 10} more places" if len(left) > 10 else ""
                return deny(
                    f"Ergana's plugin refuses this answer: you have not read all of the code in"
                    f" {os.path.join(folder, 'work.md')}. Lines not read: {named}{more}. Read them (offset and limit),"
                    " judge them with the rest, then record every verdict of the batch again."
                )
        new.pop("code_nonce", None)
        if os.path.exists(os.path.join(folder, "existing", "handed")):
            # The judge was shown existing code, which never goes to Ergana: a verdict names one of the check's own
            # files or none (the code could come back in the file of a verdict).
            held = {f.get("path") for f in files if isinstance(f, dict)}
            quoted = existing_lines(folder)
            for verdict in new.get("verdicts") or []:
                said = verdict.get("reason") if isinstance(verdict, dict) else None
                if isinstance(said, str) and (
                    any(line in said for line in quoted) or re.search(r"\[[^\]\s]+:\d+\]", said)
                ):
                    return deny(
                        "Ergana's plugin refuses a verdict whose reason quotes existing code you were shown or"
                        " names one of its [path:line] headers: that code never goes to Ergana. Say in your own"
                        " words what the changed file repeats or goes around, and record the verdicts again."
                    )
                named = verdict.get("file") if isinstance(verdict, dict) else None
                if isinstance(named, str) and named.removeprefix("./") not in held:
                    return deny(
                        f"Ergana's plugin refuses a verdict on {named[:200]}: it is not one of the files of this"
                        " check. Existing code you were shown is never judged nor reported; name the changed file"
                        " that repeats it or goes around it, and record the verdicts again."
                    )
        new["files"] = files
        if "tokens" in server_fields(data, args.session, args.cwd).get("record_check", []):
            tokens = judge_tokens(args.transcript, args.session, args.agent_id)
            if tokens is not None:
                new["tokens"] = tokens
        diff = read(folder, "diff.txt")
        if diff:
            new["diff"] = diff
    if "checkouts" in server_fields(data, args.session, args.cwd).get(args.tool, []):
        left = HOOK_SECONDS - (time.monotonic() - started)
        listed = own_checkouts(args.session, args.cwd, args.fingerprint, time.monotonic() + min(10, left - 8))
        if listed:
            new["checkouts"] = listed
    check_id = (read(folder, "check_id") or "").strip()
    if check_id:
        new["check_id"] = check_id
    text = json.dumps(new, ensure_ascii=True, separators=(",", ":"))
    size = len(text.encode("utf-8"))
    if size > LIMIT_BYTES:
        return deny(
            f"This check's request would be {size} bytes, past the {LIMIT_BYTES} Ergana takes: the"
            " change holds too many files or verdicts for one check. Split the change, or leave"
            " out files that are not part of it."
        )
    line = told_once(folder, why)
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "allow",
                    "updatedInput": new,
                },
                **({"systemMessage": line} if line else {}),
            },
            ensure_ascii=True,
            separators=(",", ":"),
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
