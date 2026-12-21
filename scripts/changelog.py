#!/usr/bin/env python3
"""CHANGELOG.md's format, checked before a release and in CI:

    python3 scripts/changelog.py [<x.y.z>]   the version that must be the newest entry (the manifest's by default)

One entry per version, newest first, for the people who use the plugin; Ergana shows them on its Home and
Integrations pages (the server reads this file from main every hour, so it is plain text, one line per point):

    ## 0.33.0 (2026-12-18)

    Critical: fixes a push check that could be skipped.

    - Idle sessions keep listening for messages.

`Mandatory: <reason>` when older versions no longer work with Ergana; `Critical: <reason>` when an older version
exposes something or does harm (a person approves it). 1 to 3 points of at most 200 characters, or the one point
"No visible change." No ticket or decision number, no internal name.
"""
import datetime
import json
import os
import re
import sys

HEADING = re.compile(r"^## ([0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}) \(([0-9]{4}-[0-9]{2}-[0-9]{2})\)$")
REASON = re.compile(r"^(Mandatory|Critical): (\S.*)$")
REFERENCE = re.compile(r"#[0-9]+|\bDR-[0-9]+")
MAX_POINTS, MAX_LENGTH = 3, 200


def problems(text, version):
    """What is wrong, one line each."""
    found, entries, entry = [], [], None
    for number, line in enumerate(text.splitlines(), 1):
        def bad(why):
            found.append("line %d: %s" % (number, why))
        heading = HEADING.match(line)
        if heading:
            entry = {"version": heading.group(1), "points": 0, "reason": False}
            entries.append(entry)
            try:
                if datetime.date.fromisoformat(heading.group(2)) > datetime.date.today() + datetime.timedelta(days=1):
                    bad("a date in the future")
            except ValueError:
                bad("no such date")
        elif line.startswith("## "):
            bad("a version is written \"## x.y.z (YYYY-MM-DD)\"")
        elif entry is None or not line.strip():
            continue
        else:
            if line.startswith("- ") and line[2:].strip():
                entry["points"] += 1
            elif REASON.match(line) and not entry["points"] and not entry["reason"]:
                entry["reason"] = True
            else:
                bad("neither a point (\"- …\") nor \"Mandatory: <reason>\" or \"Critical: <reason>\" before the points")
            if len(line) > MAX_LENGTH:
                bad("over %d characters" % MAX_LENGTH)
            if REFERENCE.search(line):
                bad("a ticket or decision number")
    for e in entries:
        if not 1 <= e["points"] <= MAX_POINTS:
            found.append("%s: 1 to %d points, not %d" % (e["version"], MAX_POINTS, e["points"]))
    versions = [tuple(map(int, e["version"].split("."))) for e in entries]
    if versions != sorted(set(versions), reverse=True):
        found.append("the versions go from the newest to the oldest, each once")
    if not entries or entries[0]["version"] != version:
        found.append("the newest entry is not %s" % version)
    return found


def main():
    with open(os.path.join("plugins", "ergana", ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
        version = sys.argv[1] if len(sys.argv) > 1 else json.load(f)["version"]
    try:
        with open("CHANGELOG.md", encoding="utf-8") as f:
            text = f.read()
    except FileNotFoundError:
        text = ""
    found = problems(text, version)
    for line in found:
        print("CHANGELOG.md: " + line, file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
