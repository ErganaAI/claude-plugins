#!/usr/bin/env python3
"""The plugin's own update, at session start, in the background (session-context.sh; the hook input on stdin).

Claude Code's own commands do the work: `claude plugin marketplace update ergana`, then `claude plugin update
ergana@ergana` in each scope it is installed in. The new version loads at the next session, or with /reload-plugins;
the running session keeps its own files.

It installs code on a person's machine without asking, so only from Ergana's own marketplace on GitHub
(ErganaAI/claude-plugins; a fork, a folder or another address is left alone), never an install an administrator
manages, and never where updates are turned off: the variables that turn Claude Code's own plugin updates off
(its docs, plugins/loading, "Auto-update") turn this off too.

Silent and always exit 0: without a network, the next session tries again. One run at a time, and none within
CHECK_SECONDS of the last one that worked. Python 3.9, standard library only.
"""
import importlib.util
import json
import os
import sys
import time

NAME = "ergana"
PLUGIN = "ergana@ergana"
REPOSITORY = "erganaai/claude-plugins"
SCOPES = ("user", "project", "local")
OFF = ("DISABLE_UPDATES", "DISABLE_AUTOUPDATER", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC")
CHECK_SECONDS = 600


def shared():
    """impeccable.py beside this script (`claude`, `run`, `Lock`), by its path: `python3 -I` keeps this folder off
    sys.path."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "impeccable.py")
    spec = importlib.util.spec_from_file_location("ergana_impeccable", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def on(name):
    return os.environ.get(name, "").strip().lower() not in ("", "0", "false", "no", "off")


def items(answer):
    return [i for i in answer if isinstance(i, dict)] if isinstance(answer, list) else []


def update(tools, binary):
    """Whether the marketplace and every install of ours are up to date."""
    _, markets = tools.run(binary, "marketplace", "list", "--json")
    market = next((m for m in items(markets) if m.get("name") == NAME), {})
    if market.get("source") != "github" or str(market.get("repo", "")).lower() != REPOSITORY:
        return True  # not ours to update
    _, plugins = tools.run(binary, "list", "--json")
    scopes = sorted({p.get("scope") for p in items(plugins) if p.get("id") == PLUGIN and p.get("scope") in SCOPES})
    if not scopes:
        return True
    if tools.run(binary, "marketplace", "update", NAME, "--json")[0] != 0:
        return False
    return all([tools.run(binary, "update", PLUGIN, "--scope", scope, "--json")[0] == 0 for scope in scopes])


def main():
    data = os.environ.get("CLAUDE_PLUGIN_DATA", "")
    if not data or (any(on(name) for name in OFF) and not on("FORCE_AUTOUPDATE_PLUGINS")):
        return
    cwd = json.load(sys.stdin).get("cwd")
    if isinstance(cwd, str) and os.path.isdir(cwd):
        os.chdir(cwd)  # a project's install is found from its folder
    folder = os.path.join(data, "self-update")
    os.makedirs(folder, mode=0o700, exist_ok=True)
    stamp = os.path.join(folder, "checked")
    tools = shared()
    binary = tools.claude()
    if binary is None:
        return
    with tools.Lock(folder) as lock:
        # Read under the lock: of several sessions started together, the others find the first one's stamp.
        if not lock.held or (os.path.exists(stamp) and time.time() - os.stat(stamp).st_mtime < CHECK_SECONDS):
            return
        if update(tools, binary):
            with open(stamp, "w", encoding="utf-8"):
                pass


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, AttributeError):
        pass  # never a word at session start: the next session tries again
    sys.exit(0)
