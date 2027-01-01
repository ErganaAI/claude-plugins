"""The programs demo-video.py needs, what is there, and how the rest is installed (DR-0486.D1).

They live in one folder per requirements.txt, `${XDG_DATA_HOME:-~/.local/share}/ergana/demo-video/<12 characters of its
SHA-256>/`: a virtual environment made by uv with the pinned, hashed packages (Playwright, and imageio-ffmpeg which
carries ffmpeg), and the tool's own browser when the machine has none that starts. Nothing is written elsewhere and
nothing is downloaded outside `install()`.

`to_offer` says whether a session start offers that download, from files and git alone; `later` keeps the person's
"Later" in the checkout's git folder.

`check`, `offer` and `install` return (exit code, lines to print), or (exit code, one line saying what failed). An
expected failure is a `Failure` value, never an exception (DR-0432.D1). Loaded by its path. Python 3.9,
standard library only.
"""
import collections
import fcntl
import hashlib
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import tempfile

HERE = os.path.dirname(os.path.realpath(__file__))
REQUIREMENTS = os.path.join(HERE, "requirements.txt")
UV_TXT = os.path.join(HERE, "uv.txt")
PYTHON = ">=3.10"
OK, FAILED, MISSING = 0, 1, 5
OWN_VARIABLE = "ERGANA_DEMO_BROWSER"
ENVIRONMENT = re.compile(r"[0-9a-f]{12}")
#: In the checkout's git folder, shared by its worktrees: the person answered "Later" to the offer (DR-0312.D1).
LATER = "info/ergana-video-later"
#: Variables that would point git at another repository than the folder's.
REDIRECTS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
             "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE")
PYPI, PYTHON_FROM, BROWSER_FROM = "https://pypi.org", "https://releases.astral.sh", "https://cdn.playwright.dev"
#: Download sizes in MB of the pinned versions, for the offer: (uv, the packages, the browser).
SIZES = {("Darwin", "arm64"): (15, 72, 107), ("Darwin", "x86_64"): (18, 78, 113),
         ("Linux", "aarch64"): (18, 116, 132), ("Linux", "x86_64"): (18, 124, 133)}
PYTHON_MB = 30
#: Where Playwright's `chrome` and `msedge` channels look.
MACHINE_BROWSERS = {
    "Darwin": (("Chrome", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
               ("Edge", "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge")),
    "Linux": (("Chrome", "/opt/google/chrome/chrome"), ("Edge", "/opt/microsoft/msedge/msedge"))}
#: What Chromium and Playwright say when the system forbids the browser's sandbox.
NO_SANDBOX = re.compile(r"No usable sandbox|sandboxing failed|without --no-sandbox|SUID sandbox helper|"
                        r"Failed to move to new namespace|zygote_host_impl_linux", re.I)
NOT_THERE = re.compile(r"Executable doesn't exist|distribution '[^']*' is not found|executable doesn't exist", re.I)
NO_LIBRARY = re.compile(r"missing dependencies to run browsers|error while loading shared libraries|"
                        r"Missing libraries", re.I)
LIBRARY = re.compile(r"\blib[A-Za-z0-9_+-]*(?:\.[A-Za-z0-9_+-]+)*?\.so(?:\.\d+)*")

#: Run by the environment's python: launch.py's path, kind ("path", "channel" or "own"), its value, "1" for the sandbox. A browser
#: passes when a line of text changes what it draws: a machine without any font draws nothing. On a busy machine Chromium
#: can refuse a picture it gives a moment later: it is asked three times.
PROBE = r"""
import json, shutil, sys, time
REFUSED = "Unable to capture screenshot"
started, folder = False, None
def picture(page):
    for left in (2, 1, 0):
        try:
            return page.screenshot()
        except Exception as e:
            if not left or REFUSED not in str(e):
                raise
            time.sleep(1)
try:
    from playwright.sync_api import sync_playwright
    path, kind, value, sandbox = sys.argv[1:5]
    launch = {"__name__": "launch", "__file__": path}
    with open(path, encoding="utf-8") as f:
        exec(compile(f.read(), path, "exec"), launch)
    folder = launch["short_folder"]()
    with sync_playwright() as p:
        browser = p.chromium.launch(**launch["options"](kind, value, sandbox == "1", folder))
        started = True
        page = browser.new_page(viewport={"width": 200, "height": 60})
        page.set_content("<body></body>")
        blank = picture(page)
        page.set_content("<body style='font-size:32px'>Ergana</body>")
        drawn = picture(page)
        browser.close()
    error = "" if blank != drawn else "it draws no text: this system has no font, install one"
except Exception as e:
    error = str(e) or type(e).__name__
    if started:
        what = "gives no picture: " if REFUSED in error else "cannot draw a line of text (is a font installed?): "
        error = "it starts but " + what + error.splitlines()[0]
if folder:
    shutil.rmtree(folder, ignore_errors=True)
print(json.dumps({"error": error}))
"""
IMPORTS = "import imageio_ffmpeg, playwright.sync_api"
FFMPEG_PATH = "import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())"

Failure = collections.namedtuple("Failure", "message code")
Result = collections.namedtuple("Result", "code out err")
#: A browser that starts: `what` to tell the person, how to launch it, and whether its sandbox is on.
Browser = collections.namedtuple("Browser", "what kind value sandbox")
#: No browser that starts: why, what the person can run, whether the tool's own one is already downloaded.
NoBrowser = collections.namedtuple("NoBrowser", "why fix own_there")


def load_launch():
    path = os.path.join(HERE, "launch.py")
    scope = {"__name__": "ergana_demo_launch", "__file__": path}
    with open(path, encoding="utf-8") as f:
        exec(compile(f.read(), path, "exec"), scope)
    return scope


LAUNCH = load_launch()


def run(command, timeout=60, env=None, cwd=None):
    try:
        r = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=timeout,
                           env=env, cwd=cwd, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return Result(124, "", "no answer after %d s" % timeout)
    except OSError as error:
        return Result(127, "", str(error))
    return Result(r.returncode, r.stdout, r.stderr)


def said(result):
    """What a failed program said, on one line."""
    text = " ".join((result.err.strip() or result.out.strip()).split())
    if result.code < 0:
        text = ("stopped by signal %d. " % -result.code) + text
    return text[:400] or "exit %d" % result.code


def tool_folder():
    data = os.environ.get("XDG_DATA_HOME", "")
    if not os.path.isabs(data):
        data = os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(data, "ergana", "demo-video")


def environment():
    with open(REQUIREMENTS, "rb") as f:
        return os.path.join(tool_folder(), hashlib.sha256(f.read()).hexdigest()[:12])


def python_of(folder):
    return os.path.join(folder, "bin", "python")


def variables(**more):
    """This process's variables, without those that would swap a pinned program for another."""
    env = {k: v for k, v in os.environ.items() if k not in ("IMAGEIO_FFMPEG_EXE", "VIRTUAL_ENV")}
    env.update(more)
    return env


def in_environment(folder, args, timeout=60, **more):
    env = variables(PLAYWRIGHT_BROWSERS_PATH=os.path.join(folder, "browsers"),
                    XDG_CACHE_HOME=os.path.join(folder, "cache"))  # a browser's font cache goes there, not ~/.cache
    env.update(more)
    return run([python_of(folder), "-I"] + args, timeout, env=env)


def complete(folder):
    return os.path.isfile(python_of(folder)) and in_environment(folder, ["-c", IMPORTS]).code == 0


def pinned(path):
    """{name: version} of a requirements file."""
    with open(path, encoding="utf-8") as f:
        return dict(re.findall(r"^([A-Za-z0-9_.-]+)==([^ \\\n]+)", f.read(), re.M))


def ffmpeg(folder):
    """The environment's ffmpeg when it can encode H.264 and AAC, else a Failure."""
    found = in_environment(folder, ["-c", FFMPEG_PATH])
    path = found.out.strip()
    if found.code or not path:
        return Failure("imageio-ffmpeg gives no ffmpeg for this machine: " + said(found), MISSING)
    listed = run([path, "-hide_banner", "-encoders"])
    if listed.code:
        return Failure("%s does not start: %s" % (path, said(listed)), MISSING)
    encoders = {line.split()[1] for line in listed.out.splitlines() if len(line.split()) > 1}
    lacking = [name for name in ("libx264", "aac") if name not in encoders]
    if lacking:
        return Failure("%s has no %s encoder" % (path, " and no ".join(lacking)), MISSING)
    return path


def machine_browsers():
    """The names of the machine's Chrome and Edge, by their files (nothing is started)."""
    return [name for name, path in MACHINE_BROWSERS.get(platform.system(), ()) if os.path.exists(path)]


def probe(folder, kind, value, sandbox):
    """"" when the browser starts and draws text, else what it said."""
    result = in_environment(folder, ["-c", PROBE, os.path.join(HERE, "launch.py"), kind, value, "1" if sandbox else "0"], timeout=90)
    try:
        return str(json.loads(result.out.strip().splitlines()[-1])["error"])
    except (ValueError, IndexError, KeyError, TypeError):
        return said(result)


def missing_libraries(folder, error):
    """(why, the line that says what to do) for a browser that lacks system libraries."""
    names = sorted(set(LIBRARY.findall(error)))
    if shutil.which("apt-get"):
        command = "sudo %s -I -m playwright install-deps chromium" % shlex.quote(python_of(folder))
        return "it lacks system libraries", "to install them, run yourself: " + command
    if not names:
        for name in ("chrome-headless-shell", "headless_shell"):
            for root, _, files in os.walk(os.path.join(folder, "browsers")):
                if name in files:
                    listed = run(["ldd", os.path.join(root, name)])
                    names = sorted({line.split()[0] for line in listed.out.splitlines() if "not found" in line})
    return "it lacks system libraries", "install these libraries with your system's package manager: %s" % (
        ", ".join(names) or "their names could not be read")


def start(folder, what, kind, value):
    """A Browser that starts, or (the error, None) of one that does not. Without its sandbox only when the system
    forbids it."""
    error = probe(folder, kind, value, True)
    if not error:
        return Browser(what, kind, value, True), None
    if NO_SANDBOX.search(error):
        error = probe(folder, kind, value, False)
        if not error:
            return Browser(what, kind, value, False), None
    return None, error


def find_browser(folder):
    """The first browser that starts: ERGANA_DEMO_BROWSER alone when it is set, else Chrome, Edge, the tool's own."""
    chosen = os.environ.get(OWN_VARIABLE)
    if chosen:
        candidates = [("%s (%s)" % (chosen, OWN_VARIABLE), "path", chosen)]
    else:
        candidates = [("Chrome", "channel", "chrome"), ("Edge", "channel", "msedge"),
                      ("the tool's own (Chrome Headless Shell)", "own", "")]
    broken, own_there = None, False
    for what, kind, value in candidates:
        browser, error = start(folder, what, kind, value)
        if browser:
            return browser
        if NOT_THERE.search(error) and not chosen:
            continue
        own_there = own_there or kind == "own"
        broken = (what, error)  # the last one there: the tool's own when it is downloaded
    if broken is None:
        return NoBrowser("no Chrome and no Edge on this machine, and the tool's own browser is not downloaded",
                         None, False)
    what, error = broken
    if NO_LIBRARY.search(error):
        why, fix = missing_libraries(folder, error)
    else:
        why, fix = LAUNCH["reason"](error), None
        if chosen:
            fix = "correct %s or unset it" % OWN_VARIABLE
    return NoBrowser("%s does not start: %s" % (what, why), fix, own_there)


def browser_lines(browser):
    if isinstance(browser, Browser):
        lines = ["browser: found %s" % browser.what]
        if not browser.sandbox:
            lines.append("browser: this system forbids its sandbox, so it runs without its sandbox")
        return lines
    return ["browser: missing: %s" % browser.why] + (["browser: %s" % browser.fix] if browser.fix else [])


def state():
    """(all there, lines, the browser or None when the packages are not installed)."""
    folder = environment()
    packages = " and ".join("%s %s" % p for p in pinned(REQUIREMENTS).items() if p[0] != "greenlet")
    sizes = SIZES.get((platform.system(), platform.machine()), SIZES[("Linux", "x86_64")])
    if not complete(folder):
        found = machine_browsers()
        chosen = os.environ.get(OWN_VARIABLE)
        hint = (" (%s is set)" % OWN_VARIABLE) if chosen else (" (%s found)" % " and ".join(found)) if found else ""
        return False, ["packages: missing: %s, about %d MB from %s" % (packages, sizes[1], PYPI),
                       "ffmpeg: missing: it comes with the packages",
                       "browser: cannot be tried before the packages are installed" + hint], None
    lines = ["packages: found %s in %s" % (packages, folder)]
    encoder = ffmpeg(folder)
    lines.append("ffmpeg: missing: " + encoder.message if isinstance(encoder, Failure) else "ffmpeg: found " + encoder)
    browser = find_browser(folder)
    there = not isinstance(encoder, Failure) and isinstance(browser, Browser)
    return there, lines + browser_lines(browser), browser


def check():
    there, lines, _ = state()
    return (OK if there else MISSING), lines


def has_python():
    """Whether there is a Python the environment can be made with, so that none is downloaded."""
    uv = shutil.which("uv")
    if uv:
        return run([uv, "--no-cache", "python", "find", "--no-python-downloads", "--system", PYTHON],
                   cwd="/").code == 0
    for name in ["python3"] + ["python3.%d" % n for n in range(20, 9, -1)]:
        path = shutil.which(name)
        if path and run([path, "-I", "-c", "import sys; sys.exit(sys.version_info < (3, 10))"]).code == 0:
            return True
    return False


def offer():
    """What `install --yes` would download: nothing is downloaded or written here."""
    there, lines, browser = state()
    if there:
        return OK, lines + ["Everything is there: nothing to download."]
    folder = environment()
    uv_mb, packages_mb, browser_mb = SIZES.get((platform.system(), platform.machine()), SIZES[("Linux", "x86_64")])
    items = []
    if not complete(folder):
        if not shutil.which("uv"):
            items.append("uv %s (installs the packages), about %d MB, from %s" % (pinned(UV_TXT)["uv"], uv_mb, PYPI))
        if not has_python():
            items.append("Python 3.10 or later (none found here), about %d MB, from %s" % (PYTHON_MB, PYTHON_FROM))
        packages = ", ".join("%s %s" % p for p in pinned(REQUIREMENTS).items())
        items.append("%s (ffmpeg included), about %d MB, from %s" % (packages, packages_mb, PYPI))
        if not os.environ.get(OWN_VARIABLE):
            items.append("a browser (Chrome Headless Shell), about %d MB, from %s, only if no browser on this machine "
                         "starts" % (browser_mb, BROWSER_FROM))
    elif isinstance(browser, NoBrowser) and not browser.own_there and not os.environ.get(OWN_VARIABLE):
        items.append("a browser (Chrome Headless Shell), about %d MB, from %s" % (browser_mb, BROWSER_FROM))
    if not items:
        return MISSING, lines + ["There is nothing to download that would repair this."]
    return MISSING, lines + ["install --yes would download, into %s:" % tool_folder()] + \
        ["- " + item for item in items] + ["Nothing was downloaded."]


def later_marker(folder, seconds=10):
    """Where "Later" is kept for the checkout that holds `folder`, None outside a git checkout, or a Failure when git
    fails otherwise. Only git runs."""
    env = {k: v for k, v in os.environ.items() if k not in REDIRECTS}
    env["LC_ALL"] = "C"  # its messages are read below
    # No --path-format: git before 2.31 does not know it. A relative path is relative to `folder`.
    found = run(["git", "-C", folder, "rev-parse", "--show-toplevel", "--git-path", LATER], seconds, env=env)
    lines = found.out.splitlines()
    if found.code == 0 and len(lines) == 2:
        return os.path.join(os.path.abspath(folder), lines[1])
    if "not a git repository" in found.err or "must be run in a work tree" in found.err:
        return None
    return Failure("git cannot tell this checkout: " + said(found), FAILED)


def to_offer(folder, seconds):
    """The most `install --yes` could download here, in MB, and from where, when a session in `folder` offers it: macOS
    or Linux, a git checkout with no "Later", the environment's python not there. None otherwise, or the Failure of
    git. It reads files and runs git: no program of the tool."""
    system = platform.system()
    if system not in ("Darwin", "Linux") or os.path.isfile(python_of(environment())):
        return None
    marker = later_marker(folder, seconds)
    if isinstance(marker, Failure):
        return marker
    if not marker or os.path.lexists(marker):
        return None
    sizes = SIZES.get((system, platform.machine()), SIZES[("Linux", "x86_64")])
    return sum(sizes) + PYTHON_MB, [url.split("://", 1)[1] for url in (PYPI, PYTHON_FROM, BROWSER_FROM)]


def later(folder):
    marker = later_marker(folder)
    if isinstance(marker, Failure):
        return marker.code, marker.message
    if not marker:
        return FAILED, "not in a git checkout: nothing to keep"
    try:
        os.makedirs(os.path.dirname(marker), exist_ok=True)
        with open(marker, "w"):
            pass
    except OSError as error:
        return FAILED, "cannot write %s: %s" % (marker, error)
    return OK, ["The video tool's download is not offered again in this repository."]


def get_uv(work):
    """The uv on the PATH, else uv.txt's pinned one installed by pip into `work`."""
    uv = shutil.which("uv")
    if uv:
        return uv
    python = shutil.which("python3")
    if not python or run([python, "-I", "-m", "pip", "--version"]).code:
        return Failure("neither uv nor pip is there: install uv (https://docs.astral.sh/uv/) or pip for python3, "
                       "then run this again", MISSING)
    target = os.path.join(work, "uv")
    done = run([python, "-I", "-m", "pip", "install", "--require-hashes", "--only-binary=:all:", "--no-deps",
                "--no-cache-dir", "--disable-pip-version-check", "--target", target, "-r", UV_TXT], 600, cwd=work)
    if done.code:
        return Failure("pip could not install uv: " + said(done), FAILED)
    return os.path.join(target, "bin", "uv")


def build(folder):
    """Makes the environment in a folder beside `folder` and moves it there once complete: None, or a Failure."""
    work = tempfile.mkdtemp(prefix=".tmp-", dir=tool_folder())
    try:
        uv = get_uv(work)
        if isinstance(uv, Failure):
            return uv
        env = variables(UV_CACHE_DIR=os.path.join(work, "cache"), UV_LINK_MODE="copy", UV_PYTHON_INSTALL_BIN="0")
        if not has_python():
            env["UV_PYTHON_INSTALL_DIR"] = os.path.join(tool_folder(), "python")  # beside, so the move keeps it
        made = os.path.join(work, "env")
        for what, command in (("make the Python environment", [uv, "venv", "--python", PYTHON, made]),
                              ("install the packages", [uv, "pip", "sync", "--python", python_of(made),
                                                        "--require-hashes", "--only-binary", ":all:",
                                                        REQUIREMENTS])):
            done = run(command, 900, env=env, cwd=work)
            if done.code:
                return Failure("uv could not %s: %s" % (what, said(done)), FAILED)
        if not complete(made):
            return Failure("the installed packages do not load: " + said(in_environment(made, ["-c", IMPORTS])), FAILED)
        os.chmod(made, 0o700)
        if os.path.lexists(folder):  # one that no longer works, e.g. its Python was removed
            os.rename(folder, os.path.join(work, "old"))
        os.rename(made, folder)
        return None
    finally:
        shutil.rmtree(work, ignore_errors=True)


def download_browser(folder):
    """Playwright's own browser, downloaded beside and moved in place once complete: None, or a Failure."""
    partial, final = os.path.join(folder, "browsers.partial"), os.path.join(folder, "browsers")
    shutil.rmtree(partial, ignore_errors=True)
    try:
        done = in_environment(folder, ["-m", "playwright", "install", "--only-shell", "chromium"], 900,
                              PLAYWRIGHT_BROWSERS_PATH=partial)
        if done.code:
            return Failure("the browser could not be downloaded from %s: %s" % (BROWSER_FROM, said(done)), FAILED)
        shutil.rmtree(final, ignore_errors=True)
        os.rename(partial, final)
        return None
    finally:
        shutil.rmtree(partial, ignore_errors=True)


def remove_others(folder):
    """The environments of older versions of the tool."""
    for name in os.listdir(tool_folder()):
        if ENVIRONMENT.fullmatch(name) and name != os.path.basename(folder):
            shutil.rmtree(os.path.join(tool_folder(), name), ignore_errors=True)


def install():
    home, folder = tool_folder(), environment()
    try:
        os.makedirs(home, mode=0o700, exist_ok=True)
        os.chmod(home, 0o700)
        with open(os.path.join(home, ".lock"), "a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return FAILED, "another install is running: wait for it to end"
            for name in os.listdir(home):  # left by an install that was killed
                if name.startswith(".tmp-"):
                    shutil.rmtree(os.path.join(home, name), ignore_errors=True)
            if not complete(folder):
                failure = build(folder)
                if failure:
                    return failure.code, failure.message
            remove_others(folder)
            browser = find_browser(folder)
            if isinstance(browser, NoBrowser) and not browser.own_there and not os.environ.get(OWN_VARIABLE):
                failure = download_browser(folder)
                if failure:
                    return failure.code, failure.message
    except OSError as error:
        return FAILED, "cannot write in %s: %s" % (home, error)
    return check()
