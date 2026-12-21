#!/usr/bin/env python3
"""scripts/changelog.py, and this repository's own CHANGELOG.md against its manifest:

    python3 tests/changelog.test.py
"""
import importlib.util
import os
import subprocess
import sys

sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "scripts", "changelog.py")
spec = importlib.util.spec_from_file_location("changelog", SCRIPT)
changelog = importlib.util.module_from_spec(spec)
spec.loader.exec_module(changelog)
failed = []
GOOD = """# Changelog

What changed in Ergana's plugin.

## 0.33.0 (2026-12-01)

Critical: fixes a push check that could be skipped.

- Idle sessions keep listening for messages.

## 0.9.0 (2026-11-30)

- No visible change.
"""


def check(name, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else ": %s" % (detail,)))
    if not cond:
        failed.append(name)


got = changelog.problems(GOOD, "0.33.0")
check("a good file", got == [], got)
for name, text, version in (
    ("no entry for the version", GOOD, "0.34.0"),
    ("an empty file", "", "0.33.0"),
    ("an entry without a point", GOOD.replace("- Idle sessions keep listening for messages.\n", ""), "0.33.0"),
    ("a critical release without its reason", GOOD.replace(": fixes a push check that could be skipped.", ":"), "0.33.0"),
    ("a heading without its date", GOOD.replace(" (2026-12-01)", ""), "0.33.0"),
    ("a date that does not exist", GOOD.replace("2026-12-01", "2026-13-01"), "0.33.0"),
    ("a date in the future", GOOD.replace("2026-12-01", "2126-12-01"), "0.33.0"),
    ("a ticket number", GOOD.replace("messages.", "messages (#404)."), "0.33.0"),
    ("a decision number", GOOD.replace("messages.", "messages, DR-0469."), "0.33.0"),
    ("a line that is too long", GOOD.replace("messages.", "m" * 200), "0.33.0"),
    ("four points", GOOD.replace("- Idle", "- One.\n- Two.\n- Three.\n- Idle"), "0.33.0"),
    ("a version written twice", GOOD.replace("0.9.0", "0.33.0"), "0.33.0"),
    ("the oldest first", GOOD.replace("0.9.0", "0.40.0"), "0.33.0"),
):
    check("refused: " + name, changelog.problems(text, version) != [])

p = subprocess.run([sys.executable, SCRIPT], cwd=ROOT, capture_output=True, text=True)
check("this repository's CHANGELOG.md says what its version brings", p.returncode == 0, p.stderr)
sys.exit(1 if failed else 0)
