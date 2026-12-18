#!/usr/bin/env python3
"""plugins/ergana/agents/check.md: the judge starts without the repository's CLAUDE.md (2.6k tokens at start instead of
15.5k) and keeps the model Ergana's server pins in every remembered verdict's key (JUDGE_MODEL).

    python3 tests/check-agent.test.py
"""
import os
import re
import sys

sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
text = open(os.path.join(ROOT, "plugins", "ergana", "agents", "check.md"), encoding="utf-8").read()
front = re.match(r"---\n(.*?)\n---\n", text, re.S).group(1)
keys = dict(line.split(": ", 1) for line in front.split("\n"))
failed = []
for name, ok in (
    ("omit-claude-md", keys.get("omitClaudeMd") == "true"),
    ("model-stays-sonnet", keys.get("model") == "sonnet"),
    ("tools-unchanged", keys.get("tools") == "Read, mcp__plugin_ergana_ergana__begin_check, mcp__plugin_ergana_ergana__record_check"),
    ("write-denied", "Write" in keys.get("disallowedTools", "")),
):
    print(("ok   " if ok else "FAIL ") + name)
    if not ok:
        failed.append(name)
sys.exit(1 if failed else 0)
