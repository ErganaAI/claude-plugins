#!/usr/bin/env python3
"""Which fields of its tools this Ergana accepts, so a new field is never sent to a server that refuses it.

Ergana refuses a field it does not know, and the plugin adds some only for a newer server (begin_check's
existing_code, record_check's tokens, from 0.37.0; session_agent's tokens, from 0.49.0;
report_session_tokens' minutes, from 0.50.0; begin_review's unread, from 0.55.0). The plugin has no server version to compare: it asks Ergana's own tool
list (ergana-hook.py tools_list: the tools' schemas, nothing sent) and keeps the answer in the data folder
(server-fields-<the plugin's version>.json, 0600: sessions of several versions run at once, and each version looks for its
own fields only, so the answer of one says nothing to another): an hour when it answered, five minutes when it did not. An answer that cannot be read means
no new field: the check runs as it did before.

With them, in the same shape, the files that a Reviewer reads when it does not read all the code: {"begin_review:<its
key>": [ends of names, folders ending with "/"]}, from begin_review's `_meta` (review-input.py, `only_of`).

    python3 -I server-fields.py <session id> <cwd>        prints {"begin_check": [...], "record_check": [...]}

check-input.py loads `fields` from here by its path. Python 3.9, standard library only.
"""
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
KEEP_SECONDS = 3600
RETRY_SECONDS = 300
CALL_SECONDS = 12
STALE_SECONDS = 7 * 86400


def read_cache(path, now):
    try:
        with open(path, encoding="utf-8") as handle:
            cached = json.load(handle)
        at, ok, fields = cached["at"], cached["ok"], cached["fields"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not (isinstance(at, (int, float)) and isinstance(ok, bool) and isinstance(fields, dict)):
        return None
    if now - at > (KEEP_SECONDS if ok else RETRY_SECONDS) or at > now + 60:
        return None
    return {k: v for k, v in fields.items() if isinstance(k, str) and isinstance(v, list)}


def cache_path(data):
    """Where this version of the plugin keeps Ergana's answer."""
    try:
        with open(os.path.join(HERE, "..", ".claude-plugin", "plugin.json"), encoding="utf-8") as handle:
            version = json.load(handle)["version"]
    except (OSError, ValueError, KeyError, TypeError):
        version = "unknown"
    return os.path.join(data, "server-fields-%s.json" % version)


def drop_old(data, now):
    """Deletes the answers that no session refreshed for a week: their version is gone."""
    for name in os.listdir(data):
        path = os.path.join(data, name)
        if name.startswith("server-fields") and now - os.lstat(path).st_mtime > STALE_SECONDS:
            os.remove(path)


def ask(session, cwd):
    """ergana-hook.py's tool list answer, or None."""
    hook = json.dumps({"session_id": session, "cwd": cwd})
    try:
        done = subprocess.run(
            [sys.executable, "-I", os.path.join(HERE, "ergana-hook.py"), "tools_list", str(CALL_SECONDS)],
            input=hook, capture_output=True, text=True, timeout=CALL_SECONDS + 3,
        )
        listed = json.loads(done.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if done.returncode != 0 or not isinstance(listed, dict):
        return None
    return {k: [f for f in v if isinstance(f, str)] for k, v in listed.items() if isinstance(v, list)}


def fields(data, session, cwd, now=None, asker=ask):
    """{tool: [new fields it lists]}, from the cache or from Ergana; {} when it cannot be known."""
    now = time.time() if now is None else now
    path = cache_path(data) if data else None
    if path:
        cached = read_cache(path, now)
        if cached is not None:
            return cached
    listed = asker(session, cwd)
    if path:
        try:
            os.makedirs(data, exist_ok=True)
            fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump({"at": now, "ok": listed is not None, "fields": listed or {}}, handle)
            os.replace(path + ".tmp", path)
            drop_old(data, now)
        except OSError:
            pass
    return listed or {}


if __name__ == "__main__":
    print(json.dumps(fields(os.environ.get("CLAUDE_PLUGIN_DATA", ""), sys.argv[1], sys.argv[2])))
