#!/usr/bin/env python3
"""The rule packs' tool probe at session start and the install answer (DR-0404.D1), both through ergana-hook.py
(fresh headers, DR-0059.D1). The agent never calls these Ergana tools itself (ergana-tools.sh denies it): it runs this
script.

    pack-install.py probe                                       SessionStart's input on stdin
    pack-install.py answer <session id> <pack> <later|yes|closed> [<pull request link>]

probe: Ergana's plugin_settings names the rule packs on in the session's repository, with where each applies
(`applies_to`) and how its tool is detected (`detect`). This reads package.json files of the checkout (tracked files
only, existence and keys, nothing run), finds the folders each pack applies to and whether its tool is declared there,
sends report_pack_tools, and prints the install offer or the waiting pull request's line the answer carries, which
session-context.sh puts in the agent's context. A failure is silent. It stays within about 5 s from its first call:
session start has 10 s in all. Python 3.9, standard library only.
"""
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
HOOK = os.path.join(HERE, "ergana-hook.py")
SKIP_DIRS = {"node_modules", ".next", "dist", "out", "coverage", ".vercel"}
NAME = re.compile(r"[A-Za-z0-9._-]{1,80}")
SESSION = re.compile(r"[A-Za-z0-9-]{1,128}")
PULL = re.compile(r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/pull/[0-9]+")
MAX_FILE = 1024 * 1024
MAX_TOOLS = 200
#: The whole probe, from its first call: session start has 10 s in all and buffers every line it prints.
PROBE_SECONDS = 5


def call(tool, timeout, args, stdin, hard=None):
    """(exit code, stdout, stderr) of one ergana-hook.py call, killed at `hard` seconds (default: its own timeout),
    or (1, "", "") when it cannot run."""
    try:
        r = subprocess.run([sys.executable, "-I", HOOK, tool, str(timeout)] + args, input=stdin, capture_output=True,
                           text=True, timeout=hard or timeout)
    except (OSError, subprocess.SubprocessError):
        return 1, "", ""
    return r.returncode, r.stdout, r.stderr


def has_key(data, dotted):
    for part in dotted.split("."):
        if not isinstance(data, dict) or part not in data:
            return False
        data = data[part]
    return True


def read_json(path, top):
    """A package.json of the checkout as a dict, or None: a path that resolves outside the checkout (a symlink) is
    never read, and nothing is read but the files the pack file names, which must be plain file names."""
    try:
        real = os.path.realpath(path)
        if not real.startswith(os.path.realpath(top) + os.sep):
            return None
        path = real
        if os.path.getsize(path) > MAX_FILE:
            return None
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def names(value):
    return value if isinstance(value, list) and all(isinstance(v, str) for v in value) else []


def tool_states(top, packs):
    """One {pack, folder, state} per folder a pack applies to: present when the tool's file there has one of the keys."""
    try:
        listed = subprocess.run(["git", "-C", top, "ls-files", "-z"], capture_output=True, timeout=2)
    except (OSError, subprocess.SubprocessError):
        return []
    tracked = [n for n in listed.stdout.decode("utf-8", "replace").split("\0") if n]
    tools = []
    for pack in packs:
        rule, detect = pack.get("applies_to"), pack.get("detect")
        if not isinstance(pack.get("pack"), str) or not isinstance(rule, dict) or not isinstance(detect, dict):
            continue
        file, depth = rule.get("file"), rule.get("max_depth")
        if not isinstance(file, str) or not NAME.fullmatch(file) or not isinstance(detect.get("file"), str) \
                or not NAME.fullmatch(detect["file"]) or not isinstance(depth, int) or isinstance(depth, bool):
            continue
        ignore = set(names(rule.get("ignore"))) | SKIP_DIRS
        for name in tracked:
            parts = name.split("/")
            if parts[-1] != file or ignore & set(parts[:-1]) or len(parts) - 1 > depth:
                continue
            folder = "/".join(parts[:-1]) or "."
            data = read_json(os.path.join(top, name), top)
            if data is None or not any(has_key(data, k) for k in names(rule.get("json_has_any"))):
                continue
            there = read_json(os.path.join(top, *parts[:-1], detect["file"]), top)
            present = there is not None and any(has_key(there, k) for k in names(detect.get("json_has_any")))
            tools.append({"pack": pack["pack"], "folder": folder, "state": "present" if present else "missing"})
    return tools[:MAX_TOOLS]


def probe(raw):
    try:
        hook = json.loads(raw)
        sid, cwd = hook["session_id"], hook["cwd"]
    except (ValueError, KeyError, TypeError):
        return 0
    if not isinstance(sid, str) or not isinstance(cwd, str) or not os.path.isdir(cwd):
        return 0
    until = time.monotonic() + PROBE_SECONDS
    code, out, _ = call("plugin_settings", 3, [], raw, hard=3)
    try:
        packs = json.loads(out).get("rule_packs") if code == 0 else None
    except (ValueError, AttributeError):
        return 0
    if not isinstance(packs, list) or not packs:
        return 0
    try:
        top = subprocess.run(["git", "-C", cwd, "rev-parse", "--show-toplevel"], capture_output=True, text=True,
                             timeout=1).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return 0
    if not top:
        return 0
    body = json.dumps({"session_id": sid, "cwd": cwd, "pack_probe": {"tools": tool_states(top, packs)}})
    left = until - time.monotonic()
    if left < 1.5:
        return 0
    code, out, _ = call("report_pack_tools", 3, ["tools=.pack_probe.tools"], body, hard=left)
    try:
        said = json.loads(out).get("pack_install") if code == 0 else None
    except (ValueError, AttributeError):
        return 0
    if isinstance(said, str) and said.strip():
        print(said)
    return 0


def answer(argv):
    if len(argv) not in (3, 4) or not SESSION.fullmatch(argv[0]) or not NAME.fullmatch(argv[1]) \
            or argv[2] not in ("later", "yes", "closed") or (len(argv) == 4 and (argv[2] != "yes" or not PULL.fullmatch(argv[3]))):
        sys.stderr.write("usage: pack-install.py answer <session id> <pack> <later|yes|closed> [<pull request link>, with yes]\n")
        return 2
    fields = {"pack": argv[1], "answer": argv[2]}
    if len(argv) == 4:
        fields["pr_url"] = argv[3]
    body = json.dumps({"session_id": argv[0], "cwd": os.getcwd(), "pack_answer": fields})
    keys = ["%s=.pack_answer.%s" % (k, k) for k in fields]
    code, out, err = call("answer_pack_install", 10, keys, body, hard=15)
    sys.stdout.write(out)
    sys.stderr.write(err)
    return 0 if code == 0 else 1


def main():
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "probe" and len(sys.argv) == 2:
        return probe(sys.stdin.read())
    if command == "answer":
        return answer(sys.argv[2:])
    sys.stderr.write("usage: pack-install.py probe | answer <session id> <pack> <later|yes|closed> [<link>]\n")
    return 2


if __name__ == "__main__":
    sys.exit(main())
