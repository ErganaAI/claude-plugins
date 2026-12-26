#!/usr/bin/env python3
"""The rule packs' tool probe at session start and the install answer (DR-0404.D1), both through ergana-hook.py
(fresh headers, DR-0059.D1). The agent never calls these Ergana tools itself (ergana-tools.sh denies it): it runs this
script.

    pack-install.py probe                                       SessionStart's input on stdin
    pack-install.py answer <session id> <pack> <later|yes|closed> [<pull request link>]

probe: Ergana's plugin_settings names the rule packs on in the session's repository, with where each applies
(`applies_to`) and how its tool is detected (`detect`). This reads manifest files (package.json, pyproject.toml) of the checkout (tracked files
only, existence and keys, nothing run), finds the folders each pack applies to and whether its tool is declared there,
sends report_pack_tools, and prints the install offer or the waiting pull request's line the answer carries, which
repo-checks.py's probe, run by session-context.sh, puts in the agent's context. The same plugin_settings answer says
whether the demo video tool may be offered (news.video_offer): the probe then exits VIDEO_OFFER instead of 0, for
repo-checks.py; and how many Ideation jobs wait for the person (ideation.jobs_waiting): above 0, the first line printed is
`ideation_jobs=<n>`, which repo-checks.py turns into the agent's line. A failure is silent. It stays within about 5 s from its first call:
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
SESSION = re.compile(r"[A-Za-z0-9-]{1,128}")
PULL = re.compile(r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/pull/[0-9]+")
MAX_TOOLS = 200
#: The whole probe, from its first call: session start has 10 s in all and buffers every line it prints.
PROBE_SECONDS = 5
#: probe's exit code when Ergana says the demo video tool may be offered; repo-checks.py holds the same number.
VIDEO_OFFER = 10


def call(tool, timeout, args, stdin, hard=None):
    """(exit code, stdout, stderr) of one ergana-hook.py call, killed at `hard` seconds (default: its own timeout),
    or (1, "", "") when it cannot run."""
    try:
        r = subprocess.run([sys.executable, "-I", HOOK, tool, str(timeout)] + args, input=stdin, capture_output=True,
                           text=True, timeout=hard or timeout)
    except (OSError, subprocess.SubprocessError):
        return 1, "", ""
    return r.returncode, r.stdout, r.stderr


def load_packs():
    """packs.py beside this script, loaded by its path: `python3 -I` keeps this folder off sys.path."""
    path = os.path.join(os.path.dirname(os.path.realpath(__file__)), "packs.py")
    scope = {"__name__": "ergana_packs"}
    with open(path, encoding="utf-8") as f:
        exec(compile(f.read(), path, "exec"), scope)  # no __pycache__ in the plugin's folder
    return scope


PACKS = load_packs()
NAME = PACKS["NAME"]


def tool_states(top, packs):
    """One {pack, folder, state} per folder a pack applies to: present when the tool's file there has one of the keys."""
    try:
        listed = subprocess.run(["git", "-C", top, "ls-files", "-z"], capture_output=True, timeout=2)
    except (OSError, subprocess.SubprocessError):
        return []
    tracked = [n for n in listed.stdout.decode("utf-8", "replace").split("\0") if n]
    tools = []
    for pack in packs:
        if not isinstance(pack, dict):
            continue
        rule, detect = PACKS["rule_of"](pack), pack.get("detect")
        if not isinstance(pack.get("pack"), str) or rule is None or not isinstance(detect, dict) \
                or not isinstance(detect.get("file"), str) or not NAME.fullmatch(detect["file"]):
            continue
        for name in tracked:
            parts = name.split("/")
            folder = "/".join(parts[:-1]) or "."
            if parts[-1] != rule["file"] or not PACKS["applies"](top, rule, folder):
                continue
            there = PACKS["read_manifest"](os.path.join(top, *parts[:-1], detect["file"]), top)
            if there == PACKS["UNKNOWN"]:
                continue  # a file this Python cannot read: no state, never a false "missing"
            present = there is not None and any(PACKS["has_key"](there, k) for k in PACKS["names"](detect.get("json_has_any")))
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
        settings = json.loads(out) if code == 0 else {}
        packs, news, ideation = settings.get("rule_packs"), settings.get("news"), settings.get("ideation")
    except (ValueError, AttributeError):
        return 0
    jobs = ideation.get("jobs_waiting") if isinstance(ideation, dict) else None
    if type(jobs) is int and jobs > 0:  # never a boolean
        print("ideation_jobs=%d" % jobs)
    # An older Ergana says nothing of news: 0, as before.
    done = VIDEO_OFFER if isinstance(news, dict) and news.get("video_offer") is True else 0
    if not isinstance(packs, list) or not packs:
        return done
    try:
        top = subprocess.run(["git", "-C", cwd, "rev-parse", "--show-toplevel"], capture_output=True, text=True,
                             timeout=1).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return done
    if not top:
        return done
    body = json.dumps({"session_id": sid, "cwd": cwd, "pack_probe": {"tools": tool_states(top, packs)}})
    left = until - time.monotonic()
    if left < 1.5:
        return done
    code, out, _ = call("report_pack_tools", 3, ["tools=.pack_probe.tools"], body, hard=left)
    try:
        said = json.loads(out).get("pack_install") if code == 0 else None
    except (ValueError, AttributeError):
        return done
    if isinstance(said, str) and said.strip():
        print(said)
    return done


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
