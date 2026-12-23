#!/usr/bin/env python3
"""The tool that makes a product news video on the developer's own machine (DR-0486.D1):

    python3 -I demo-video.py check            what is there and what is missing (exit 0 when all is there, 5 otherwise)
    python3 -I demo-video.py install          what would be downloaded, how big and from where; downloads nothing
    python3 -I demo-video.py install --yes    downloads it, with the person's yes

programs.py beside it holds the work. Exit 1: an install failed; 2: usage. Python 3.9, standard library only.
"""
import os
import signal
import sys

USAGE = "usage: demo-video.py check | install [--yes]"


def load_programs():
    """programs.py beside this script, loaded by its path: `python3 -I` keeps this folder off sys.path."""
    path = os.path.join(os.path.dirname(os.path.realpath(__file__)), "programs.py")
    scope = {"__name__": "ergana_demo_programs", "__file__": path}
    with open(path, encoding="utf-8") as f:
        exec(compile(f.read(), path, "exec"), scope)  # no __pycache__ in the plugin's folder
    return scope


def stopped(number, frame):
    raise KeyboardInterrupt


def fail(message, code):
    sys.stderr.write("demo-video: %s\n" % " ".join(message.split()))
    return code


def main(argv):
    if argv not in (["check"], ["install"], ["install", "--yes"]):
        return fail(USAGE, 2)
    if os.name != "posix":
        return fail("this tool runs on macOS and Linux only", 5)
    signal.signal(signal.SIGTERM, stopped)
    try:
        programs = load_programs()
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
