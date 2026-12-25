"""Where a rule pack applies in a checkout, from its `applies_to` as Ergana's plugin_settings gives it (DR-0404.D1):
a folder holds the file it names (a plain file name), within its depth, under no ignored folder, and that file (JSON,
or TOML when the Python running has tomllib) is an object with one of its `json_has_any` keys; a TOML file this Python
cannot read counts as holding them (before Python 3.11 a pyproject.toml that exists matches the pack's keys, and
pack-install.py's session-start probe reports no state for it). The Python packs find their projects by that
pyproject.toml; pack-checks.py then runs ESLint (with .vue files), Ruff (.venv/bin/ruff, --force-exclude) and Squawk
(node_modules/.bin/squawk), the last two only when the project has them. pack-install.py's probe and pack-checks.py's `folders` both use it.

The scripts run under `python3 -I`, which keeps their own folder off sys.path: each loads this file by its path
(`load_packs`), never by name. Python 3.9, standard library only.
"""
import json
import os
import re

SKIP_DIRS = {"node_modules", ".next", "dist", "out", "coverage", ".vercel"}
NAME = re.compile(r"[A-Za-z0-9._-]{1,80}")
MAX_FILE = 1024 * 1024


def has_key(data, dotted):
    for part in dotted.split("."):
        if not isinstance(data, dict) or part not in data:
            return False
        data = data[part]
    return True


def names(value):
    return value if isinstance(value, list) and all(isinstance(v, str) for v in value) else []


UNKNOWN = "unknown"  # a TOML file this Python cannot read (no tomllib before 3.11): it exists, its keys are not known


def read_manifest(path, top):
    """A manifest of the checkout as a dict, None when it is missing, unreadable or not an object, or UNKNOWN for a
    .toml file when the Python running has no tomllib. A path that resolves outside the checkout (a symlink) is never
    read."""
    try:
        real = os.path.realpath(path)
        if not real.startswith(os.path.realpath(top) + os.sep):
            return None
        if not os.path.isfile(real) or os.path.getsize(real) > MAX_FILE:  # a FIFO would block the read
            return None
        if real.endswith(".toml"):
            try:
                import tomllib
            except ImportError:
                return UNKNOWN
            with open(real, "rb") as f:
                data = tomllib.load(f)
        else:
            with open(real, encoding="utf-8") as f:
                data = json.load(f)
    except (OSError, ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def rule_of(pack):
    """The pack's `applies_to` when it is usable (a plain file name, an integer depth), else None."""
    rule = pack.get("applies_to") if isinstance(pack, dict) else None
    if not isinstance(rule, dict):
        return None
    file, depth = rule.get("file"), rule.get("max_depth")
    if not isinstance(file, str) or not NAME.fullmatch(file) or not isinstance(depth, int) or isinstance(depth, bool):
        return None
    return rule


def applies(top, rule, folder):
    """Whether the rule (from `rule_of`) applies to the repo-relative folder (`.` for the root)."""
    parts = [] if folder == "." else folder.split("/")
    if len(parts) > rule["max_depth"] or (set(names(rule.get("ignore"))) | SKIP_DIRS) & set(parts):
        return False
    data = read_manifest(os.path.join(top, *parts, rule["file"]), top)
    if data == UNKNOWN:
        return True
    return data is not None and any(has_key(data, k) for k in names(rule.get("json_has_any")))
