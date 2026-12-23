#!/usr/bin/env python3
"""The tool that makes a product news video on the developer's own machine (DR-0486.D1):

    python3 -I demo-video.py check            what is there and what is missing (exit 0 when all is there, 5 otherwise)
    python3 -I demo-video.py install          what would be downloaded, how big and from where; downloads nothing
    python3 -I demo-video.py install --yes    downloads it, with the person's yes
    python3 -I demo-video.py make <script.json> <out.mp4>    the video of a script (board.py says its shape)

`make` speaks with $ERGANA_NARRATION_COMMAND (voice.py); absent or "off", the video is silent. It writes <out.mp4>,
<out.mp4>.txt (the transcript), <out.mp4>.png (its title frame) and <out.mp4>.sheet.png (one frame per phrase, to look
at before it is sent). Exit 0: made; 2: usage, or the script is refused; 3: made silent although a voice was asked,
with why; 4: the voice's link is refused; 5: a program is missing; 1: anything else. Each failure is one line on
stderr. programs.py beside it holds the install, make.py the making. Python 3.9, standard library only.
"""
import json
import os
import signal
import sys

USAGE = "usage: demo-video.py check | install [--yes] | make <script.json> <out.mp4>"
HERE = os.path.dirname(os.path.realpath(__file__))
VOICE = "ERGANA_NARRATION_COMMAND"


def load(name):
    """A file beside this script, loaded by its path: `python3 -I` keeps this folder off sys.path."""
    path = os.path.join(HERE, name)
    scope = {"__name__": "ergana_demo_" + name[:-3], "__file__": path}
    with open(path, encoding="utf-8") as f:
        exec(compile(f.read(), path, "exec"), scope)  # no __pycache__ in the plugin's folder
    return scope


def stopped(number, frame):
    raise KeyboardInterrupt


def fail(message, code):
    sys.stderr.write("demo-video: %s\n" % " ".join(message.split()))
    return code


def make(script, out, command):
    """The script, then the programs, then make.py in the tool's environment, which takes over this process."""
    board = load("board.py")
    loaded = board["load"](script, os.getcwd())
    if isinstance(loaded, board["Refused"]):
        return fail(loaded.message, 2)
    if not out.endswith(".mp4") or not os.path.isdir(os.path.dirname(os.path.abspath(out))):
        return fail("the video's name ends with .mp4, in a folder that exists", 2)
    programs = load("programs.py")
    folder = programs["environment"]()
    missing = "; run `demo-video.py check`, then `install`"
    if not programs["complete"](folder):
        return fail("missing: the packages (Playwright, and ffmpeg with them)" + missing, 5)
    ffmpeg = programs["ffmpeg"](folder)
    if isinstance(ffmpeg, programs["Failure"]):
        return fail("missing: ffmpeg: " + ffmpeg.message + missing, 5)
    browser = programs["find_browser"](folder)
    if isinstance(browser, programs["NoBrowser"]):
        return fail("missing: a browser: " + browser.why + missing, 5)
    # The voice's command goes through a pipe: in no argument and no variable of any program.
    given = json.dumps({"command": command, "cache": os.environ.get("XDG_CACHE_HOME"), "ffmpeg": ffmpeg,
                        "browser": list(browser)}).encode()
    if len(given) > 60000:  # what a pipe takes before anyone reads it
        return fail("the narration command is too long", 2)
    read, write = os.pipe()
    os.write(write, given)
    os.close(write)
    os.dup2(read, 0)
    python = programs["python_of"](folder)
    env = programs["variables"](PLAYWRIGHT_BROWSERS_PATH=os.path.join(folder, "browsers"),
                                XDG_CACHE_HOME=os.path.join(folder, "cache"))
    sys.stdout.flush()
    os.execve(python, [python, "-I", os.path.join(HERE, "make.py"), script, out], env)


def main(argv):
    command = os.environ.pop(VOICE, None)  # before any other program starts
    making = len(argv) == 3 and argv[0] == "make"
    if not making and argv not in (["check"], ["install"], ["install", "--yes"]):
        return fail(USAGE, 2)
    if os.name != "posix":
        return fail("this tool runs on macOS and Linux only", 5)
    signal.signal(signal.SIGTERM, stopped)
    try:
        if making:
            return make(argv[1], argv[2], command)
        programs = load("programs.py")
        if argv == ["check"]:
            code, lines = programs["check"]()
        elif argv == ["install"]:
            code, lines = programs["offer"]()
        else:
            code, lines = programs["install"]()
    except KeyboardInterrupt:
        return fail("stopped before the end; run it again", 1)
    except Exception as error:  # a bug, or a disk that fails: one line, never a stack trace
        return fail("unexpected error: %s: %s" % (type(error).__name__, error), 1)
    failure = None
    if isinstance(lines, str):  # a failure's one line
        failure, lines = lines, []
    for line in lines:
        print(line)
    return fail(failure, code) if failure else code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
