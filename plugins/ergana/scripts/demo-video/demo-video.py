#!/usr/bin/env python3
"""The tool that makes a product news video on the developer's own machine (DR-0486.D1):

    python3 -I demo-video.py check            what is there and what is missing (exit 0 when all is there, 5 otherwise)
    python3 -I demo-video.py install          what would be downloaded, how big and from where; downloads nothing
    python3 -I demo-video.py install --yes    downloads it, with the person's yes
    python3 -I demo-video.py later            no download offered again at session start in this repository
    python3 -I demo-video.py hosts            the hosts the app's settings name, local or not (hosts.py)
    python3 -I demo-video.py make <script.json> <out.mp4> [--voice <file>]    the video of a script (board.py says
                                              its shape), spoken by the narration command in <file> (voice.py)

The command holds a secret link: it comes by that file only, which is read once and deleted at once, never by an
argument or a variable. Without it, or when it is "off", the video is silent. `make` writes <out.mp4>,
<out.mp4>.txt (the transcript), <out.mp4>.png (its title frame) and <out.mp4>.sheet.png (one frame per phrase, to look
at before it is sent; a long film has .sheet-2.png and so on). Exit 0: made; 2: usage, or the script is refused; 3: made silent although a voice was asked,
with why; 4: the voice's link is refused; 5: a program is missing; 1: anything else. Each failure is one line on
stderr. programs.py beside it holds the install, make.py the making. `video_offer` is the session start's offer of the
download, which repo-checks.py loads. Python 3.9, standard library only.
"""
import json
import os
import shlex
import signal
import stat
import sys

USAGE = "usage: demo-video.py check | install [--yes] | later | hosts | make <script.json> <out.mp4> [--voice <file>]"
HERE = os.path.dirname(os.path.realpath(__file__))
OLD_VOICE = "ERGANA_NARRATION_COMMAND"  # no longer read; nothing inherits it
MOST_VOICE = 8192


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


def video_offer(folder, seconds):
    """(what a session start in `folder` tells the agent to offer the download, or None; why git could not say, or
    None). It decides from files and git alone (programs.py's to_offer) and downloads nothing."""
    programs = load("programs.py")
    found = programs["to_offer"](folder, seconds)
    if isinstance(found, programs["Failure"]):
        return None, found.message
    if not found:
        return None, None
    most, sources = found
    say = load(os.path.join("..", "texts.py"))["say"]
    tool = "python3 -I %s" % shlex.quote(os.path.join(HERE, "demo-video.py"))
    question, now, later = say("video.question") % ((most,) + tuple(sources)), say("video.download"), say("video.later")
    text = ('Ergana can make demo videos of changes, and its video tool is not installed on this computer. Ask the '
            'person with AskUserQuestion this exact question: "%s", with exactly two options, "%s" first and "%s" '
            'second. On "%s", run `%s install`, which lists what will be downloaded, show that list, then run '
            '`%s install --yes` (allow it 10 minutes). On "%s", or any other no, run `%s later` (the offer is not '
            'repeated in this repository). With no answer, download nothing and run nothing.'
            % (question, now, later, now, tool, tool, later, tool))
    return text, None


def take_voice(path):
    """(the narration command, None) and its file deleted, or (None, why it is refused). A file that may not be the
    command's (elsewhere, too long, not a file) is refused before it is deleted."""
    again = "write the command to a new file in a folder made by mktemp -d"
    root = load("board.py")["repository"](os.getcwd())
    if root and (os.path.realpath(path) + os.sep).startswith(root.rstrip(os.sep) + os.sep):
        return None, "the voice's file is inside the repository: delete it, and " + again
    try:
        # Neither a link nor a pipe that waits for a writer.
        opened = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None, "the voice's file is missing (it is deleted once read): " + again
    except OSError as error:
        if os.path.islink(path):
            return None, "the voice's file is not a regular file: " + again
        return None, "the voice's file cannot be read (%s): %s" % (error.strerror, again)
    with os.fdopen(opened, "rb") as f:
        about = os.fstat(f.fileno())
        if not stat.S_ISREG(about.st_mode):
            return None, "the voice's file is not a regular file: " + again
        folder = os.stat(os.path.dirname(os.path.abspath(path)))
        if about.st_mode & 0o044 and folder.st_mode & 0o011:
            return None, "other users of this computer can read the voice's file: delete it, and " + again
        if about.st_size > MOST_VOICE:
            return None, "the voice's file is over 8 KB: it holds the narration command only"
        try:
            data = f.read(MOST_VOICE)
        finally:
            os.unlink(path)
    try:
        command = data.decode("utf-8").strip()
    except UnicodeDecodeError:
        return None, "the voice's file is not UTF-8 text: " + again
    return (command, None) if command else (None, "the voice's file is empty: " + again)


def make(script, out, voice):
    """The voice's command, then the programs, then make.py in the tool's environment, which takes over this process."""
    command = None
    if voice is not None:
        try:
            command, refused = take_voice(voice)
        except (OSError, ValueError) as error:
            refused = "the voice's file cannot be read or deleted: %s" % error
        if refused:
            return fail(refused, 2)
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
    read, write = os.pipe()
    os.write(write, given)  # at most 8 KB of command: a pipe takes it before anyone reads
    os.close(write)
    os.dup2(read, 0)
    python = programs["python_of"](folder)
    env = programs["variables"](PLAYWRIGHT_BROWSERS_PATH=os.path.join(folder, "browsers"),
                                XDG_CACHE_HOME=os.path.join(folder, "cache"))
    sys.stdout.flush()
    os.execve(python, [python, "-I", os.path.join(HERE, "make.py"), script, out], env)


def main(argv):
    os.environ.pop(OLD_VOICE, None)  # before any other program starts
    making = argv[:1] == ["make"] and (len(argv) == 3 or len(argv) == 5 and argv[3] == "--voice")
    if not making and argv not in (["check"], ["later"], ["hosts"], ["install"], ["install", "--yes"]):
        return fail(USAGE, 2)
    if os.name != "posix":
        return fail("this tool runs on macOS and Linux only", 5)
    signal.signal(signal.SIGTERM, stopped)
    try:
        if making:
            return make(argv[1], argv[2], argv[4] if len(argv) == 5 else None)
        programs = load("programs.py")
        if argv == ["hosts"]:
            code, lines = load("hosts.py")["hosts"](load("board.py")["repository"](os.getcwd()), dict(os.environ))
        elif argv == ["later"]:
            code, lines = programs["later"](os.getcwd())
        elif argv == ["check"]:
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
