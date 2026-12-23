"""How every browser of this tool is started, and the folders a run leaves only when it is stopped by force.

    folder = short_folder()                              the browser's own TMPDIR: the caller removes it at the end
    options(kind, value, sandbox, folder, args)          what Playwright's launch takes
    await start(playwright, browser, folder, args)       the browser, or one line saying why it does not start
    reason(error)                                        the telling line of a launch error

A full Chrome keeps a Unix socket under TMPDIR, and a system limits a socket's path to 104 characters (macOS) or 108
(Linux): its TMPDIR is in /tmp, not in the work folder, which is under the person's home. programs.py's probe, render.py
and screens.py start theirs here, so that a browser the probe accepts also starts for them. Loaded by its path, as
programs.py is. Python 3.9, standard library only.
"""
import os
import re
import shutil
import tempfile

SHORT, SHORT_NAME = "/tmp", "ergana-demo-"


def remove_left(home, name):
    """Removes this person's folders `home`/`name`<pid>-... of runs whose process is gone (a forced stop, a crash)."""
    for entry in os.listdir(home):
        found = re.match(re.escape(name) + r"(\d+)-", entry)
        path = os.path.join(home, entry)
        if not found:
            continue
        try:
            if os.lstat(path).st_uid == os.getuid():
                os.kill(int(found[1]), 0)
        except ProcessLookupError:
            shutil.rmtree(path, ignore_errors=True)
        except (OSError, OverflowError):  # another person's process has taken the number, or the folder is gone
            pass


def remove_own():
    """Removes the short folders of this process, when it is stopped before its end."""
    for entry in os.listdir(SHORT):
        if entry.startswith("%s%d-" % (SHORT_NAME, os.getpid())):
            shutil.rmtree(os.path.join(SHORT, entry), ignore_errors=True)


def short_folder():
    remove_left(SHORT, SHORT_NAME)
    return tempfile.mkdtemp(prefix="%s%d-" % (SHORT_NAME, os.getpid()), dir=SHORT)  # mode 700


def options(kind, value, sandbox, folder, args=()):
    made = {"chromium_sandbox": sandbox, "args": list(args), "env": dict(os.environ, TMPDIR=folder)}
    if kind == "path":
        made["executable_path"] = value
    elif kind == "channel":
        made["channel"] = value
    return made


def reason(error):
    """The telling line of a launch error: Playwright's first line, or the browser's own when it just closed."""
    lines = [line.strip(" \u2551\u2554\u2557\u255a\u255d\u2550-") for line in error.splitlines()]
    lines = [line for line in lines if line]
    if not lines:
        return "it does not start"
    told = lines[0]
    if not told.startswith("it ") and ("has been closed" in told or told.endswith("launch:")):
        own = [line.split("[err]", 1)[1].strip() for line in lines if "[err]" in line]
        ended = re.search(r"process did exit: exitCode=(\w+), signal=(\w+)", error)
        if own:
            told = next((line for line in own if "FATAL" in line), own[0])
        elif ended:
            how = "exit code " + ended[1] if ended[1] != "null" else "signal " + ended[2]
            told = "it closed as soon as it started (%s)" % how
        else:
            told = lines[1] if len(lines) > 1 else told
    return " ".join(told.split())[:300]


async def start(playwright, browser, folder, args):
    try:
        return await playwright.chromium.launch(**options(browser.kind, browser.value, browser.sandbox, folder, args))
    except Exception as error:  # Playwright's
        return "the browser does not start: " + reason(str(error))
