#!/usr/bin/env python3
"""The plugin's own update, at session start, in the background (session-context.sh; the hook input on stdin).

Claude Code's own commands do the work: `claude plugin marketplace update ergana`, then `claude plugin update
ergana@ergana` in each scope it is installed in. The new version loads at the next session, or with /reload-plugins;
the running session keeps its own files.

It installs code on a person's machine without asking, so only from Ergana's own marketplace on GitHub
(ErganaAI/claude-plugins; a fork, a folder or another address is left alone), never an install an administrator
manages, and never where updates are turned off: the variables that turn Claude Code's own plugin updates off, and
the company's managed settings saying `"autoUpdate": false` for this marketplace (its docs, plugins/loading,
"Auto-update"), turn this off too.

Silent and always exit 0: without a network, the next session tries again, and self-update/last in the plugin's data
folder says what happened. One run at a time, and none within CHECK_SECONDS of the last one that worked. Python 3.9,
standard library only.
"""
import glob
import importlib.util
import json
import os
import re
import sys
import time

NAME = "ergana"
PLUGIN = "ergana@ergana"
REPOSITORY = "erganaai/claude-plugins"
#: The same repository, when the marketplace was added by its git address.
ADDRESS = re.compile(r"^(https://github\.com/|(ssh://)?git@github\.com[:/])erganaai/claude-plugins(\.git)?/?$", re.I)
SCOPES = ("user", "project", "local")
OFF = ("DISABLE_UPDATES", "DISABLE_AUTOUPDATER", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC")
CHECK_SECONDS = 600
#: Where Claude Code reads a company's managed settings (its docs, settings, "Settings files").
MANAGED = "/Library/Application Support/ClaudeCode" if sys.platform == "darwin" else "/etc/claude-code"


class Failed(Exception):
    """A step Claude Code could not do: the next session tries again."""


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


def company_says_no(tools):
    """The company's managed settings turn this marketplace's updates off."""
    folder = MANAGED
    if os.environ.get("ERGANA_AUTH_TEST") == "1":
        folder = os.environ.get("ERGANA_MANAGED_SETTINGS", "")
    found = None
    for path in [os.path.join(folder, "managed-settings.json"),
                 *sorted(glob.glob(os.path.join(glob.escape(folder), "managed-settings.d", "*.json")))]:
        settings = tools.read_json(path)
        markets = settings.get("extraKnownMarketplaces") if isinstance(settings, dict) else None
        entry = markets.get(NAME) if isinstance(markets, dict) else None
        if isinstance(entry, dict) and isinstance(entry.get("autoUpdate"), bool):
            found = entry["autoUpdate"]  # a later file wins
    return found is False


def ours(market):
    if market.get("source") == "github":
        return str(market.get("repo", "")).lower() == REPOSITORY
    return market.get("source") == "git" and bool(ADDRESS.match(str(market.get("url", ""))))


def here(plugin):
    """An install of ours that this session uses: the person's, or this project's own."""
    if plugin.get("id") != PLUGIN or plugin.get("scope") not in SCOPES:
        return False
    project = plugin.get("projectPath")
    return not isinstance(project, str) or os.path.realpath(project) == os.path.realpath(os.getcwd())


def update(tools, binary):
    """Brings the marketplace and this session's installs up to date; what was done, in a few words."""
    def do(*args):
        code, answer = tools.run(binary, *args, "--json")
        if code != 0:
            raise Failed("claude plugin %s: exit %d" % (" ".join(args), code))
        return answer

    if company_says_no(tools):
        return "turned off by the company's managed settings"
    if not any(m.get("name") == NAME and ours(m) for m in items(do("marketplace", "list"))):
        return "not Ergana's marketplace: nothing to do"
    scopes = sorted({p["scope"] for p in items(do("list")) if here(p)})
    if not scopes:
        return "no install to update"
    do("marketplace", "update", NAME)
    for scope in scopes:
        do("update", PLUGIN, "--scope", scope)
    return "up to date (%s)" % ", ".join(scopes)


def note(folder, what):
    """What the last run did, for whoever looks; never shown."""
    with open(os.path.join(folder, "last"), "w", encoding="utf-8") as f:
        f.write("%s %s\n" % (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), what))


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
        try:
            note(folder, update(tools, binary))
        except Failed as failure:
            note(folder, failure)
            return
        with open(stamp, "w", encoding="utf-8"):
            pass


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, AttributeError):
        pass  # never a word at session start: the next session tries again
    sys.exit(0)
