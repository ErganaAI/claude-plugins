#!/usr/bin/env python3
"""plugins/ergana/scripts/demo-video/demo-video.py, the real program with a throwaway home folder, and a PATH holding
a fake python3 (its pip) and a fake uv, which makes an environment whose python holds a fake Playwright: each writes
down its calls. The last groups install for real, once, from PyPI, and draw the film (render.py, film/) in a real
browser: the machine's, ERGANA_DEMO_BROWSER, or the tool's own.

    python3 tests/demo-video.test.py [group…]
"""
import glob
import hashlib
import http.server
import json
import os
import platform
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.parse
import urllib.request

sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOL = os.path.join(ROOT, "plugins", "ergana", "scripts", "demo-video")
ENTRY = os.path.join(TOOL, "demo-video.py")
REQUIREMENTS = os.path.join(TOOL, "requirements.txt")
UVTXT = os.path.join(TOOL, "uv.txt")
BOARD = os.path.join(ROOT, "tests", "fixtures", "demo-video", "board.json")
SKILL = os.path.join(ROOT, "plugins", "ergana", "skills", "demo-video", "SKILL.md")
TMP = os.path.realpath(tempfile.mkdtemp())
failed, groups, installed = [], [], []

# The fake python3: `-m pip` is the fake pip (it installs the fake uv), anything else is the real Python.
PYTHON3 = r'''#!@PYTHON@
import json, os, shutil, sys
W = @WORLD@
args = sys.argv[1:]
flags = json.load(open(W + "/flags.json"))
plain = [a for a in args if a != "-I"]
if plain[:2] == ["-m", "pip"]:
    open(W + "/calls", "a").write(json.dumps(["pip"] + plain[2:]) + "\n")
    if flags.get("no_pip"):
        sys.exit("No module named pip")
    if plain[2:3] == ["install"]:
        to = plain[plain.index("--target") + 1] + "/bin"
        os.makedirs(to)
        shutil.copy(W + "/uv", to + "/uv")
    sys.exit(0)
os.execv("@PYTHON@", ["@PYTHON@"] + args)
'''

# The fake uv: `python find`, `venv` (the environment's fake python) and `pip sync`.
UV = r'''#!@PYTHON@
import json, os, shutil, signal, sys
W = @WORLD@
args = [a for a in sys.argv[1:] if a != "--no-cache"]
flags = json.load(open(W + "/flags.json"))
open(W + "/calls", "a").write(json.dumps(["uv"] + args) + "\n")
if args[:2] == ["python", "find"]:
    sys.exit(2 if flags.get("no_new_python") else 0)
if args[0] == "venv":
    to = args[-1]
    os.makedirs(to + "/bin")
    shutil.copy(W + "/envpython", to + "/bin/python")
    sys.exit(0)
if args[:2] == ["pip", "sync"]:
    env = os.path.dirname(os.path.dirname(args[args.index("--python") + 1]))
    open(env + "/half", "w").write("half")
    if flags.get("sync") == "fail":
        sys.exit("error: Failed to download playwright\n  Caused by: connection refused")
    if flags.get("sync") == "killed":
        os.kill(os.getpid(), signal.SIGKILL)
    if flags.get("sync") == "stop_tool":
        import time
        os.kill(os.getppid(), signal.SIGTERM)
        time.sleep(20)
    os.remove(env + "/half")
    open(env + "/synced", "w").write("yes")
    sys.exit(0)
sys.exit("fake uv: unknown " + repr(args))
'''

# The environment's fake python: the imports, `-m playwright`, the ffmpeg question, and the browser's probe, whose real
# code runs here against a fake playwright.sync_api.
ENVPYTHON = r'''#!@PYTHON@
import json, os, sys, types
W = @WORLD@
env = os.path.dirname(os.path.dirname(os.path.abspath(sys.argv[0])))
args = [a for a in sys.argv[1:] if a != "-I"]
flags = json.load(open(W + "/flags.json"))
def call(*what):
    open(W + "/calls", "a").write(json.dumps(list(what)) + "\n")
if args[:2] == ["-m", "playwright"]:
    call("playwright", *args[2:])
    if args[2:3] == ["install"]:
        to = os.environ["PLAYWRIGHT_BROWSERS_PATH"]
        os.makedirs(to + "/chromium_headless_shell-1/shell", exist_ok=True)
        if flags.get("browser_download") == "fail":
            sys.exit("Error: Failed to download Chrome Headless Shell")
        open(to + "/downloaded", "w").write("yes")
    sys.exit(0)
assert args[0] == "-c", args
code, rest = args[1], args[2:]
if not os.path.exists(env + "/synced"):
    sys.exit("ModuleNotFoundError: No module named 'playwright'")
if "get_ffmpeg_exe" in code:
    print(W + "/ffmpeg")
    sys.exit(0)
if "sync_playwright" not in code:
    sys.exit(0)

class Page:
    text = ""
    def set_content(self, html):
        self.text = html
        if flags.get("font_crash") and "Ergana" in html:
            raise Exception("Page.set_content: Target page, context or browser has been closed\nCall log:\n  - setting")
    def screenshot(self):
        return b"blank" if flags.get("no_font") or "Ergana" not in self.text else b"text"

class Browser:
    def new_page(self, **kw): return Page()
    def close(self): pass

class Chromium:
    def launch(self, **kw):
        which = kw.get("executable_path") or kw.get("channel") or "own"
        call("launch", which, kw.get("chromium_sandbox"))
        call("cache", os.environ.get("XDG_CACHE_HOME", ""))
        how = flags.get("browsers", {}).get(which)
        if which == "own" and how is None:
            how = "ok" if os.path.exists(os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "/none") + "/downloaded") else "absent"
        if how is None:
            how = "absent"
        if how == "absent":
            raise Exception("BrowserType.launch: Chromium distribution '%s' is not found at /opt/x" % which)
        if how == "no_sandbox" and kw.get("chromium_sandbox"):
            raise Exception("BrowserType.launch: Target page, context or browser has been closed\nBrowser logs:\n\n"
                            "  - [pid=7][err] [FATAL:zygote_host_impl_linux.cc(128)] No usable sandbox! Update your kernel")
        if how == "broken":
            raise Exception("BrowserType.launch: Target page, context or browser has been closed\nCall log:\n"
                            "  - <launching> /opt/x --headless\n  - [pid=7][err] Trace/breakpoint trap: bad CPU")
        if how == "closes":
            raise Exception("BrowserType.launch: Target page, context or browser has been closed\nBrowser logs:\n\n"
                            "<launching> /opt/x --headless\nCall log:\n  - [pid=7] <process did exit: exitCode=1, signal=null>")
        if how == "libraries":
            raise Exception("BrowserType.launch: \n" + "\u2554" + "\u2550" * 20 + "\u2557\n"
                            "\u2551 Host system is missing dependencies to run browsers. \u2551\n"
                            "\u2551 Missing libraries: \u2551\n\u2551     libnss3.so \u2551\n\u2551     libnspr4.so \u2551\n"
                            "\u255a" + "\u2550" * 20 + "\u255d")
        return Browser()

class Playwright:
    chromium = Chromium()
    def __enter__(self): return self
    def __exit__(self, *a): return False

sync = types.ModuleType("playwright.sync_api")
sync.sync_playwright = Playwright
sys.modules["playwright"] = types.ModuleType("playwright")
sys.modules["playwright.sync_api"] = sync
sys.argv = ["-c"] + rest
exec(code, {"__name__": "__main__"})
'''

FFMPEG = r'''#!@PYTHON@
import json
W = @WORLD@
flags = json.load(open(W + "/flags.json"))
if not flags.get("no_x264"):
    print(" V....D libx264              libx264 H.264 (codec h264)")
print(" A....D aac                  AAC (Advanced Audio Coding)")
'''


def check(name, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else ": %s" % (str(detail)[:900],)))
    sys.stdout.flush()
    if not cond:
        failed.append(name)


def group(f):
    groups.append(f)
    return f


def write(path, text, mode=0o600):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(path, mode)


class World:
    """A home folder and a PATH of its own. `flags` steer the fakes."""

    def __init__(self, uv=True, apt=False, **flags):
        self.top = tempfile.mkdtemp(dir=TMP)
        self.home, self.bin = self.top + "/home", self.top + "/bin"
        os.makedirs(self.home)
        os.makedirs(self.bin)
        self.tool = self.home + "/.local/share/ergana/demo-video"
        with open(REQUIREMENTS, "rb") as f:
            self.env = self.tool + "/" + hashlib.sha256(f.read()).hexdigest()[:12]
        self.flags(browsers={"chrome": "ok"}, **flags) if "browsers" not in flags else self.flags(**flags)
        for name, text in (("uv", UV), ("envpython", ENVPYTHON), ("ffmpeg", FFMPEG), ("bin/python3", PYTHON3)):
            write(self.top + "/" + name,
                  text.replace("@PYTHON@", sys.executable).replace("@WORLD@", repr(self.top)), 0o700)
        if uv:
            shutil.copy(self.top + "/uv", self.bin + "/uv")
        if apt:
            write(self.bin + "/apt-get", "#!/bin/sh\n", 0o700)
        for name in ("sudo", "apt"):
            write(self.bin + "/" + name, "#!/bin/sh\necho '[\"%s\"]' >> %s/calls\n" % (name, self.top), 0o700)

    def flags(self, **flags):
        write(self.top + "/flags.json", json.dumps(flags))

    def run(self, *args, **env):
        base = {"PATH": self.bin, "HOME": self.home}
        base.update(env)
        r = subprocess.run([sys.executable, "-I", ENTRY] + list(args), env=base, capture_output=True, text=True,
                           timeout=120)
        r.all = r.stdout + r.stderr
        return r

    def calls(self, who=None):
        try:
            with open(self.top + "/calls") as f:
                lines = [json.loads(line) for line in f]
        except FileNotFoundError:
            return []
        return [c for c in lines if who is None or c[0] == who]

    def forget(self):
        if os.path.exists(self.top + "/calls"):
            os.remove(self.top + "/calls")


def downloads(world):
    """The calls that fetch something."""
    return [c for c in world.calls() if c[:2] in (["pip", "install"], ["uv", "venv"], ["uv", "pip"],
                                                  ["playwright", "install"])]


def one_line(r):
    return len(r.stderr.strip().splitlines()) == 1 and "Traceback" not in r.all


@group
def test_1_no_yes():
    w = World(uv=False, browsers={})
    r = w.run("install")
    check("1 without --yes: exit 5", r.returncode == 5, (r.returncode, r.all))
    check("1 nothing that downloads is called", not downloads(w), w.calls())
    check("1 nothing is written", os.listdir(w.home) == [], os.listdir(w.home))
    for what in ("uv 0.13", "playwright 1.65.3", "imageio-ffmpeg 0.8.2", "browser"):
        check("1 says what: " + what, what in r.stdout, r.all)
    for where in ("https://pypi.org", "https://cdn.playwright.dev"):
        check("1 says from where: " + where, where in r.stdout, r.all)
    check("1 every download has a size", all(re.search(r"about \d+ MB", line) for line in r.stdout.splitlines()
                                             if "https://" in line), r.stdout)
    w = World()
    r = w.run("install")
    check("1 with uv and Python there, neither is offered",
          r.returncode == 5 and "uv 0.13" not in r.stdout and "- Python" not in r.stdout, r.all)
    w = World(no_new_python=True)
    r = w.run("install")
    check("1 without Python 3.10, it is offered too", r.returncode == 5 and "- Python 3.10" in r.stdout
          and "https://releases.astral.sh" in r.stdout and not downloads(w), (r.all, w.calls()))


@group
def test_2_install():
    w = World()
    old = w.tool + "/0123456789ab"
    os.makedirs(old)
    r = w.run("check")
    check("2 check before: exit 5, says the packages and ffmpeg are missing",
          r.returncode == 5 and "packages: missing" in r.stdout and "ffmpeg: missing" in r.stdout, r.all)
    r = w.run("install", "--yes")
    check("2 install --yes: exit 0", r.returncode == 0, (r.returncode, r.all))
    check("2 the environment is in the tool's folder", os.path.exists(w.env + "/bin/python"), w.env)
    for folder in (w.tool, w.env):
        check("2 mode 700: " + os.path.basename(folder), stat.S_IMODE(os.stat(folder).st_mode) == 0o700)
    sync = [c for c in w.calls("uv") if c[1:3] == ["pip", "sync"]]
    check("2 made with --require-hashes from the shipped list",
          len(sync) == 1 and "--require-hashes" in sync[0] and "--only-binary" in sync[0] and sync[0][-1] == os.path.realpath(REQUIREMENTS), sync)
    venv = [c for c in w.calls("uv") if c[1] == "venv"]
    check("2 on Python 3.10 or later", venv and venv[0][venv[0].index("--python") + 1] == ">=3.10", venv)
    check("2 an older environment is gone", not os.path.exists(old))
    check("2 nothing else is left in the tool's folder",
          sorted(os.listdir(w.tool)) == sorted([".lock", os.path.basename(w.env)]), os.listdir(w.tool))
    check("2 no browser is downloaded when the machine has one", not w.calls("playwright"), w.calls())
    r = w.run("check")
    check("2 check then says so", r.returncode == 0 and "missing" not in r.stdout
          and "packages: found" in r.stdout and "ffmpeg: found" in r.stdout and "browser: found Chrome" in r.stdout, r.all)
    check("2 the browser's caches stay in the tool's folder",
          w.calls("cache") and all(c[1].startswith(w.env + "/") for c in w.calls("cache")), w.calls("cache"))
    w.forget()
    r = w.run("install", "--yes")
    check("2 a second install downloads nothing", r.returncode == 0 and not downloads(w), (r.all, w.calls()))

    w = World(uv=False)
    r = w.run("install", "--yes")
    pip = [c for c in w.calls("pip") if c[1] == "install"]
    check("2 without uv: the pinned one, by pip with hashes, in the tool's folder",
          r.returncode == 0 and len(pip) == 1 and "--require-hashes" in pip[0]
          and pip[0][pip[0].index("--target") + 1].startswith(w.tool + "/")
          and pip[0][pip[0].index("-r") + 1] == os.path.realpath(UVTXT), (r.all, pip))

    w = World(browsers={})
    r = w.run("install", "--yes")
    check("2 no browser on the machine: the tool's own is downloaded", r.returncode == 0
          and w.calls("playwright") == [["playwright", "install", "--only-shell", "chromium"]]
          and os.path.exists(w.env + "/browsers/downloaded"), (r.all, w.calls()))
    r = w.run("check")
    check("2 check finds it", r.returncode == 0 and "browser: found the tool's own" in r.stdout, r.all)

    w = World(browsers={}, browser_download="fail")
    r = w.run("install", "--yes")
    check("2 a failed browser download: one line, exit 1, nothing half-made", r.returncode == 1 and one_line(r)
          and not os.path.exists(w.env + "/browsers") and not glob.glob(w.env + "/browsers*"), (r.returncode, r.all))


@group
def test_3_half_way():
    for how in ("fail", "killed", "stop_tool"):
        w = World(sync=how)
        r = w.run("install", "--yes")
        check("3 uv %s: one line, exit 1" % how, r.returncode == 1 and one_line(r), (r.returncode, r.all))
        check("3 uv %s: nothing left half-made" % how, sorted(os.listdir(w.tool)) == [".lock"], os.listdir(w.tool))
        w.flags(browsers={"chrome": "ok"})
        r = w.run("install", "--yes")
        check("3 uv %s: the next install works" % how, r.returncode == 0 and os.path.exists(w.env + "/synced"), r.all)


@group
def test_4_no_uv_no_pip():
    w = World(uv=False, no_pip=True)
    r = w.run("install", "--yes")
    check("4 one line that says what to install, exit 5",
          r.returncode == 5 and one_line(r) and "install uv" in r.stderr and "pip" in r.stderr, (r.returncode, r.all))


@group
def test_5_starts():
    w = World(no_x264=True)
    w.run("install", "--yes")
    r = w.run("check")
    check("5 an ffmpeg without libx264 is said missing",
          r.returncode == 5 and re.search(r"ffmpeg: missing.*libx264", r.stdout), r.all)

    w = World(browsers={"chrome": "no_sandbox"})
    w.run("install", "--yes")
    w.forget()
    r = w.run("check")
    check("5 a forbidden sandbox: started again without it",
          [c[1:] for c in w.calls("launch")] == [["chrome", True], ["chrome", False]], w.calls("launch"))
    check("5 and one line says so", r.returncode == 0
          and len([line for line in r.stdout.splitlines() if "without its sandbox" in line]) == 1, r.all)

    w = World(browsers={"chrome": "broken"})
    w.run("install", "--yes")
    w.flags(browsers={"chrome": "broken"})
    shutil.rmtree(w.env + "/browsers", ignore_errors=True)
    w.forget()
    r = w.run("check")
    check("5 another failure: not started without its sandbox",
          all(c[2] is True for c in w.calls("launch")), w.calls("launch"))
    check("5 and its reason is printed", r.returncode == 5 and "sandbox" not in r.stdout
          and re.search(r"browser: missing.*bad CPU", r.stdout), r.all)

    w = World(no_font=True)
    w.run("install", "--yes")
    r = w.run("check")
    check("5 a browser that draws no text is missing", r.returncode == 5 and "font" in r.stdout, r.all)

    w = World(font_crash=True)
    w.run("install", "--yes")
    r = w.run("check")
    check("5 one that dies drawing text: a font is asked for",
          r.returncode == 5 and re.search(r"browser: missing.*cannot draw.*font", r.stdout), r.all)

    w = World(browsers={"chrome": "closes"})
    w.run("install", "--yes")
    shutil.rmtree(w.env + "/browsers", ignore_errors=True)
    r = w.run("check")
    check("5 one that closes without a word: its exit code",
          r.returncode == 5 and re.search(r"browser: missing.*closed as soon as it started \(exit code 1\)", r.stdout), r.all)

    w = World(browsers={"msedge": "ok"})
    w.run("install", "--yes")
    r = w.run("check")
    check("5 Edge when there is no Chrome", r.returncode == 0 and "browser: found Edge" in r.stdout, r.all)

    w = World(browsers={"/opt/mine": "ok", "chrome": "ok"})
    w.run("install", "--yes")
    w.forget()
    r = w.run("check", ERGANA_DEMO_BROWSER="/opt/mine")
    check("5 ERGANA_DEMO_BROWSER comes first", r.returncode == 0 and "/opt/mine" in r.stdout
          and [c[1] for c in w.calls("launch")] == ["/opt/mine"], (r.all, w.calls()))
    w.forget()
    r = w.run("install", "--yes", ERGANA_DEMO_BROWSER="/opt/other")
    check("5 one that does not start is said, and nothing is downloaded instead",
          r.returncode == 5 and "ERGANA_DEMO_BROWSER" in r.stdout and not w.calls("playwright"), (r.all, w.calls()))


@group
def test_6_libraries():
    for apt in (True, False):
        w = World(apt=apt, browsers={"own": "libraries"})
        r = w.run("install", "--yes")
        check("6 exit 5 (apt=%s)" % apt, r.returncode == 5 and "Traceback" not in r.all, (r.returncode, r.all))
        command = "sudo %s/bin/python -m playwright install-deps chromium" % w.env
        if apt:
            check("6 with apt: the command is printed", command in r.stdout, r.stdout)
        else:
            check("6 without apt: the names", "libnss3.so" in r.stdout and "libnspr4.so" in r.stdout
                  and "sudo" not in r.stdout, r.stdout)
        check("6 nothing is run with sudo (apt=%s)" % apt, not w.calls("sudo") and not w.calls("apt")
              and not [c for c in w.calls("playwright") if "install-deps" in c], w.calls())


def pins(path):
    """[(name, version, {sha256}, line)] of a requirements file, and the lines that are neither."""
    with open(path, encoding="utf-8") as f:
        text = f.read().replace("\\\n", " ")
    found, other = [], []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"([A-Za-z0-9_.-]+)==([^ ;]+)", line)
        if m:
            found.append((m[1], m[2], set(re.findall(r"--hash=sha256:([0-9a-f]{64})", line)), line))
        else:
            other.append(line)
    return found, other


MACHINES = {"macOS arm64": r"macosx.*(arm64|universal2)", "macOS x86_64": r"macosx.*(x86_64|universal2)",
            "Linux arm64": r"manylinux.*aarch64", "Linux x86_64": r"manylinux.*(x86_64|manylinux1)|manylinux1_x86_64"}


@group
def test_7_pins():
    for path, names in ((REQUIREMENTS, {"playwright", "imageio-ffmpeg", "greenlet"}), (UVTXT, {"uv"})):
        found, other = pins(path)
        file = os.path.basename(path)
        check("7 %s: every line pinned with ==" % file, not other and {p[0] for p in found} == names, (found, other))
        for name, version, hashes, _ in found:
            with urllib.request.urlopen("https://pypi.org/pypi/%s/%s/json" % (name, version), timeout=30) as r:
                wheels = [u for u in json.load(r)["urls"] if u["filename"].endswith(".whl")]
            for machine, tag in MACHINES.items():
                check("7 %s: a hash of %s for %s" % (file, name, machine),
                      any(u["digests"]["sha256"] in hashes and re.search(tag, u["filename"]) for u in wheels),
                      [u["filename"] for u in wheels])
    versions = {name: version for name, version, _, _ in pins(REQUIREMENTS)[0]}
    check("7 the chosen versions", versions.get("playwright") == "1.65.3" and versions.get("imageio-ffmpeg") == "0.8.2",
          versions)


@group
def test_8_real_install():
    """A failed install fails the suite in CI, and here too: there is no skip."""
    home = tempfile.mkdtemp(dir=TMP)
    installed.append(home)
    # A browser that cannot start stands for the machine's: none is downloaded, whatever this machine has.
    env = dict(os.environ, HOME=home, ERGANA_DEMO_BROWSER=shutil.which("false"))
    env.pop("XDG_DATA_HOME", None)
    r = subprocess.run([sys.executable, "-I", ENTRY, "install", "--yes"], env=env, capture_output=True, text=True,
                       timeout=600)
    envs = glob.glob(home + "/.local/share/ergana/demo-video/????????????")
    check("8 the environment is installed", r.returncode in (0, 5) and len(envs) == 1, (r.returncode, r.stdout, r.stderr))
    if len(envs) != 1:
        return
    python = envs[0] + "/bin/python"
    v = subprocess.run([python, "-m", "playwright", "--version"], capture_output=True, text=True, timeout=60)
    check("8 after the move, playwright answers", v.returncode == 0 and "1.65.3" in v.stdout, v.stdout + v.stderr)
    f = subprocess.run([python, "-I", "-c", "import imageio_ffmpeg,subprocess,sys;"
                        "sys.exit(subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),'-version']).returncode)"],
                       capture_output=True, text=True, timeout=60)
    check("8 after the move, ffmpeg answers", f.returncode == 0 and "ffmpeg version" in f.stdout, f.stdout + f.stderr)
    r = subprocess.run([sys.executable, "-I", ENTRY, "check"], env=env, capture_output=True, text=True, timeout=120)
    check("8 check says packages and ffmpeg are there", "packages: found" in r.stdout and "ffmpeg: found" in r.stdout,
          r.stdout + r.stderr)


# Run by the environment's python: opens films and says what it saw, as JSON.
DRIVER = r"""
import hashlib, json, os, sys

tool, work, films = sys.argv[1], sys.argv[2], json.load(open(sys.argv[3], encoding="utf-8"))

def load(name):
    path = os.path.join(tool, name)
    scope = {"__name__": name, "__file__": path}
    with open(path, encoding="utf-8") as f:
        exec(compile(f.read(), path, "exec"), scope)
    return scope

programs, render = load("programs.py"), load("render.py")
browser = programs["find_browser"](programs["environment"]())
seen = {"browser": str(browser)}
asked = []
Film = render["Film"]
serve = Film.serve

async def recorded(self, route):
    asked.append(route.request.url)
    await serve(self, route)

Film.serve = recorded

def digest(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()

def opened(name):
    film = render["open_film"](films[name], browser)
    if isinstance(film, render["Failure"]):
        seen[name] = {"failure": film.message}
        return None
    seen[name] = {"total": film.total, "problems": film.problems, "warnings": film.warnings,
                  "refused": film.refused}
    return film

def page(film, script):
    return film.loop.run_until_complete(film.pages[0].evaluate(script))

def draw(film, frame, name, kind="png"):
    path = os.path.join(work, "%s.%s" % (name, kind))
    result = film.draw(frame, path)
    return result.message if result else digest(path)

TITLE = ("(() => { const t = document.querySelector('.hero-title'), s = getComputedStyle(t.closest('.scene'));"
         " return {text: t.textContent, visible: s.visibility, opacity: s.opacity}; })()")

for name in ("en", "fr"):
    film = opened(name)
    if not film:
        continue
    out = seen[name]
    out["first"], out["still"] = draw(film, 0, name + "0"), draw(film, 26, name + "26")
    out["title"] = page(film, TITLE)
    out["after"] = draw(film, 30, name + "30")
    frames = [0, film.total - 1]
    for scene in films[name]["scenes"]:
        frames += [scene["start"] - 3, scene["start"] + 21, scene["start"] + scene["len"] // 2]
    frames += [films[name]["scenes"][0]["start"] + n for n in (68, 83, 95, 153, 157)]
    out["frames"] = frames
    out["forwards"] = [draw(film, f, "a%d" % f) for f in sorted(frames)]
    out["backwards"] = [draw(film, f, "b%d" % f) for f in sorted(frames, reverse=True)][::-1]
    if name == "en":
        folder = os.path.join(work, "range")
        os.mkdir(folder)
        some = list(range(100, 112)) + [5]
        result = film.draw_range(some, folder)
        out["range"] = result.message if result else sorted(os.listdir(folder))
        out["pages"] = len(film.pages)
        out["range_same"] = [digest(os.path.join(folder, "%06d.jpg" % (f + 1))) == draw(film, f, "one%d" % f, "jpg")
                             for f in (111, 5, 100)]
    film.close()

del asked[:]
film = opened("hostile")
if film:
    out = seen["hostile"]
    out["texts"] = page(film, "Array.from(document.querySelectorAll('.fit'), (n) => n.textContent)")
    out["said"] = page(film, "Array.from(document.querySelectorAll('.word'), (n) => n.textContent)")
    for f in range(0, film.total, 25):
        draw(film, f, "h%d" % f)
    out["ran"] = page(film, "window.pwned || 0")
    out["elements"] = page(film, "[document.querySelectorAll('img[src=x], b, iframe').length, "
                                 "document.querySelectorAll('script').length, "
                                 "document.querySelectorAll('[onerror], [onload], [onclick]').length]")
    out["fetch"] = page(film, "fetch('https://example.com/').then(() => 'reached', () => 'refused')")
    out["asked"] = list(asked)
    # What the page's own policy lets through is still refused by the routing.
    out["goto"] = page(film, "new Promise((done) => { const l = document.createElement('link'); "
                             "l.rel = 'stylesheet'; l.href = 'other.css'; l.onload = () => done('reached'); "
                             "l.onerror = () => done('refused'); document.head.appendChild(l); })")
    out["refused_after"] = list(film.refused)
    film.close()

film = opened("broken")
if film:
    film.close()

nowhere = programs["Browser"]("none", "path", os.path.join(work, "no-browser"), True)
result = render["open_film"](films["en"], nowhere)
seen["nowhere"] = result.message if isinstance(result, render["Failure"]) else "opened"
print(json.dumps(seen))
"""


def film_of(board, language):
    """window.FILM for a language of the fixture: a voice says about 17 characters a second."""
    pictures = {name: "data:image/svg+xml;charset=utf-8," + urllib.parse.quote(svg)
                for name, svg in board["pictures"][language].items()}
    data = json.loads(json.dumps(board[language]))
    start = 36
    for scene in data["scenes"]:
        at, phrases = start + 8, []
        for text in scene.pop("lines"):
            frames = round(len(text) * 30 / 17)
            phrases.append({"from": at, "to": at + frames, "text": text})
            at += frames + 12
        length = max(at - start + 6, {"screen": 200, "terminal": 200, "chat": 165}.get(scene["kind"], 0))
        for picture in scene.get("pictures", []):
            picture["src"] = pictures[picture["src"][1:]]
        scene.update(start=start, len=length, phrases=phrases)
        start += length
    data["total"] = start
    return data


HOSTILE = '<img src=x onerror="window.pwned=1"><b>'


def hostile(data):
    """The same film with markup and an event handler in every text."""
    keys = {"title", "subtitle", "text", "note", "before", "after", "beforeLabel", "afterLabel", "from", "button",
            "heading", "label", "suffix", "command", "tag", "link"}

    def walk(value, key):
        if isinstance(value, dict):
            return {k: walk(v, k) for k, v in value.items()}
        if isinstance(value, list):
            return [walk(v, key) for v in value]
        return HOSTILE if isinstance(value, str) and key in keys | {"side", "output"} else value

    return walk(data, "")


def broken():
    """A film with what cannot be drawn: each is a problem that names its scene."""
    def scene(start, kind, **fields):
        return dict(fields, kind=kind, start=start, len=60, phrases=[])

    scenes = [scene(36, "steps", steps=[{"title": "A very long title " * 8}]),
              scene(96, "flow", boxes=[{"title": "x"}] * 6),
              scene(156, "hologram"),
              scene(216, "screen", pictures=[{"src": "https://example.com/a.png", "at": 0}]),
              scene(276, "numbers", figures=[{"value": "many", "label": "\u4e2d"}]),
              scene(336, "window")]
    return {"lang": "en", "title": "Supercalifragilisticexpialidocious" * 3, "total": 396, "scenes": scenes}


def real_environment():
    """The environment installed from PyPI, once, with a browser that starts: (folder, variables)."""
    home = installed[0] if installed else tempfile.mkdtemp(dir=TMP)
    if not installed:
        installed.append(home)
    env = dict(os.environ, HOME=home)
    env.pop("XDG_DATA_HOME", None)
    r = subprocess.run([sys.executable, "-I", ENTRY, "install", "--yes"], env=env, capture_output=True, text=True,
                       timeout=900)
    check("9 an environment and a browser that starts", r.returncode == 0, (r.returncode, r.stdout, r.stderr))
    folder = glob.glob(home + "/.local/share/ergana/demo-video/????????????")[0]
    env.update(PLAYWRIGHT_BROWSERS_PATH=folder + "/browsers", XDG_CACHE_HOME=folder + "/cache")
    return folder, env


@group
def test_9_film():
    for name in ("Inter", "JetBrainsMono"):
        check("9 %s.woff2 is under 120 KB, with its licence" % name,
              os.path.getsize(os.path.join(TOOL, "film", name + ".woff2")) < 120000
              and "SIL OPEN FONT LICENSE" in open(os.path.join(TOOL, "film", name + "-LICENSE.txt"),
                                                  encoding="utf-8").read().upper())
    with open(BOARD, encoding="utf-8") as f:
        board = json.load(f)
    films = {"en": film_of(board, "en"), "fr": film_of(board, "fr"), "broken": broken()}
    films["hostile"] = hostile(films["en"])
    folder, env = real_environment()
    work = tempfile.mkdtemp(dir=TMP)
    write(work + "/driver.py", DRIVER)
    write(work + "/films.json", json.dumps(films))
    r = subprocess.run([folder + "/bin/python", "-I", work + "/driver.py", TOOL, work, work + "/films.json"], env=env,
                       capture_output=True, text=True, timeout=600)
    check("9 the films are drawn", r.returncode == 0, (r.stdout, r.stderr))
    if r.returncode:
        return
    seen = json.loads(r.stdout.strip().splitlines()[-1])
    kinds = {"screen", "before-after", "steps", "flow", "window", "chat", "terminal", "numbers", "closing"}
    for language in ("en", "fr"):
        check("9 %s: the board holds every piece" % language,
              {s["kind"] for s in films[language]["scenes"]} == kinds)
        out = seen[language]
        check("9 %s: no problem, no warning, nothing refused" % language,
              "failure" not in out and not out["problems"] and not out["warnings"] and not out["refused"]
              and out["total"] == films[language]["total"], out)
        if "failure" in out:
            continue
        check("9 %s: the first frame is the title's still picture" % language,
              out["first"] == out["still"] and len(out["first"]) == 64 and out["after"] != out["first"],
              (out["first"], out["still"], out["after"]))
        check("9 %s: the title is on the page, fully drawn" % language,
              out["title"] == {"text": films[language]["title"], "visible": "visible", "opacity": "1"}, out["title"])
        differ = [f for f, a, b in zip(sorted(out["frames"]), out["forwards"], out["backwards"])
                  if a != b or len(a) != 64]
        check("9 %s: the same moment twice, in any order, is the same picture" % language, not differ, differ)
        check("9 %s: the moments differ from one another" % language,
              len(set(out["forwards"])) == len(set(out["frames"])), len(set(out["forwards"])))
    out = seen["en"]
    check("9 a range is drawn by four pages, each frame as alone",
          out["range"] == sorted("%06d.jpg" % (f + 1) for f in list(range(100, 112)) + [5]) and out["pages"] == 4
          and out["range_same"] == [True, True, True], (out["range"], out["pages"], out["range_same"]))

    out = seen["hostile"]
    check("9 markup is shown as typed", "failure" not in out and out["texts"].count(HOSTILE) > 30
          and "".join(films["hostile"]["scenes"][0]["phrases"][0]["text"].split()) in "".join(out["said"]), out)
    check("9 nothing of it is run or made into an element",
          out["ran"] == 0 and out["elements"] == [0, 1, 0], (out["ran"], out["elements"]))
    check("9 the film asks only for its own files", out["asked"]
          and all(url.startswith("http://film.invalid/") for url in out["asked"]), out["asked"])
    check("9 the page reaches no network", out["fetch"] == "refused" and out["goto"] == "refused"
          and out["refused_after"] == ["http://film.invalid/other.css"],
          (out["fetch"], out["goto"], out["refused_after"]))

    out = seen["broken"]
    problems = "\n".join(out.get("problems", []))
    for what in ("title: the title does not fit", "scene 1 (steps): the step 1 title does not fit",
                 "scene 2 (flow): \"boxes\" holds 6 items", "scene 3 (hologram): unknown kind",
                 "scene 4 (screen): picture 1 is not a data:image", "scene 5 (numbers): \"figures 1 value\"",
                 "scene 6 (window): \"title\" is missing"):
        check("9 a problem: " + what, what in problems, problems)
    check("9 a character the typefaces lack is a warning, and printed",
          len(out.get("warnings", [])) == 1 and "U+4E2D" in out["warnings"][0] and "U+4E2D" in r.stderr,
          (out.get("warnings"), r.stderr))
    check("9 the picture's address is never asked for", not out.get("refused"), out)
    check("9 a browser that does not start is a returned failure", "cannot be opened" in seen["nowhere"],
          seen["nowhere"])


# ---- `make`: the video from a script (the sample app, a real browser, a local fake voice) ----

FIXTURE_APP = "tests/fixtures/demo-video/app"
SECRET = "zz-private-link-7788"

# The fake voice: writes down what it was given and what every process holds, then answers as `how` says.
VOICE = r"""
import json, math, os, struct, subprocess, sys, wave
log, how = sys.argv[1], sys.argv[2]
secret = "zz-private-" + "link-7788"
with open(os.environ["NARRATION_SCRIPT"], encoding="utf-8") as f:
    said = f.read()
seen = {"said": said, "leaks": []}
if os.path.isdir("/proc"):
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        for part in ("cmdline", "environ"):
            try:
                with open("/proc/%s/%s" % (pid, part), "rb") as f:
                    held = f.read()
            except OSError:
                continue
            if secret.encode() in held or b"ERGANA_NARRATION_COMMAND=" in held:
                seen["leaks"].append([pid, part, held[:200].decode("utf-8", "replace")])
else:
    held = subprocess.run(["ps", "-A", "-E", "-ww", "-o", "command="], capture_output=True, text=True).stdout
    seen["leaks"] = [line[:200] for line in held.splitlines() if secret in line or "ERGANA_NARRATION_COMMAND=" in line]
with open(log, "a") as f:
    f.write(json.dumps(seen) + "\n")
status, body = {"ok": (200, b""), "401": (401, b"unknown link"),
                "allowance": (429, b'{"error": "narration_free_allowance_used"}')}[how]
with open(os.environ["NARRATION_OUT"], "wb") as f:
    if status == 200:
        with wave.open(f, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(24000)
            w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(i / 17))) for i in range(24000 * 2)))
    else:
        f.write(body)
with open(os.environ["NARRATION_HEADERS"], "w") as f:
    f.write("HTTP/1.1 %d\r\nX-Narration-Voice: fake\r\n" % status)
print(status, end="")
"""


class Make:
    """`demo-video.py make` in the real environment, with a voice of its own and a folder for what it writes."""

    def __init__(self, voice=None):
        self.folder, env = real_environment_once()
        self.top = tempfile.mkdtemp(dir=TMP)
        self.env = dict(os.environ, HOME=env["HOME"], XDG_CACHE_HOME=self.top + "/cache")
        self.env.pop("XDG_DATA_HOME", None)
        self.env.pop("ERGANA_NARRATION_COMMAND", None)
        for name in list(self.env):
            if name.lower().endswith("_proxy"):
                del self.env[name]
        self.log = self.top + "/voice.log"
        if voice:
            write(self.top + "/voice.py", VOICE)
            self.env["ERGANA_NARRATION_COMMAND"] = "LINK=%s\n%s %s %s %s" % (
                SECRET, sys.executable, self.top + "/voice.py", self.log, voice)
        self.out = self.top + "/out.mp4"

    def command(self, board):
        write(self.top + "/board.json", json.dumps(board))
        return [sys.executable, "-I", ENTRY, "make", self.top + "/board.json", self.out]

    def run(self, board, cwd=ROOT):
        r = subprocess.run(self.command(board), env=self.env, cwd=cwd, capture_output=True, text=True, timeout=600)
        r.all = r.stdout + r.stderr
        return r

    def spoken(self):
        try:
            with open(self.log) as f:
                return [json.loads(line) for line in f]
        except FileNotFoundError:
            return []


def real_environment_once():
    if not hasattr(real_environment_once, "made"):
        folder, env = real_environment()
        real_environment_once.made = (folder, env)
    return real_environment_once.made


def a_board(*scenes, **more):
    board = {"title": "The day in one list", "kind": "release", "lang": "en", "scenes": list(scenes)}
    board.update(more)
    return board


def a_screen(say=("Look at this.",), **screen):
    return {"say": list(say), "screen": screen}


def on(do, phrase=0, **more):
    return dict(more, do=do, phrase=phrase)


END = on("highlight", target="#the-end-is-not-there")  # ends a run once every move before it was made


def serve_on(address, pages, hits):
    """An HTTP server on `address` that serves `pages` {path: (status, headers, body)} and writes down every request."""
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            hits.append((self.command, self.path, self.headers.get("cookie")))
            status, headers, body = pages.get(self.path.split("?")[0], (404, {}, ""))
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body.encode())

        do_POST = do_HEAD = do_GET

    server = http.server.ThreadingHTTPServer((address, 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def outside_address():
    """This machine's own non-loopback address."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("198.51.100.1", 9))  # nothing is sent: it only picks the interface
        return probe.getsockname()[0]
    finally:
        probe.close()


def raw_listener(address, kind, hits):
    s = socket.socket(socket.AF_INET, kind)
    s.bind((address, 0))

    def run():
        try:
            if kind == socket.SOCK_STREAM:
                s.listen(20)
                while True:
                    connection, _ = s.accept()
                    hits.append(("tcp",))
                    connection.close()
            while True:
                s.recvfrom(2000)
                hits.append(("udp",))
        except OSError:
            pass

    threading.Thread(target=run, daemon=True).start()
    return s


ATTACKS = ("link", "location", "meta", "open", "form", "frame", "fetch", "socket", "beacon", "rtc", "transport")


def attack_page(out, turn, stun):
    buttons = "".join('<button id="%s" onclick="go(\'%s\')">%s</button> ' % (a, a, a) for a in ATTACKS if a != "link")
    return """<!doctype html><link rel="stylesheet" href="%(out)s/style.css">
<body><a id="link" href="%(out)s/link">link</a> %(buttons)s<div id="box"></div><script>
const O = "%(out)s", box = document.getElementById("box");
function go(what) {
  if (what === "location") location = O + "/location";
  if (what === "meta") { const m = document.createElement("meta"); m.httpEquiv = "refresh"; m.content = "0;url=" + O + "/meta"; document.head.append(m); }
  if (what === "open") window.open(O + "/open");
  if (what === "form") { const f = document.createElement("form"); f.method = "post"; f.action = O + "/form"; box.append(f); f.submit(); }
  if (what === "frame") { const f = document.createElement("iframe"); f.src = O + "/frame"; box.append(f); }
  if (what === "fetch") fetch(O + "/fetch", {mode: "no-cors"}).catch(() => {});
  if (what === "socket") new WebSocket(O.replace("http", "ws") + "/socket");
  if (what === "beacon") navigator.sendBeacon(O + "/beacon", "data");
  if (what === "rtc") {
    const pc = new RTCPeerConnection({iceServers: [{urls: "stun:%(stun)s"},
      {urls: "turn:%(stun)s", username: "a", credential: "b"},
      {urls: "turn:%(turn)s?transport=tcp", username: "a", credential: "b"}]});
    pc.createDataChannel("x"); pc.createOffer().then((o) => pc.setLocalDescription(o));
  }
  if (what === "transport") { try { new WebTransport("https://%(stun)s/").ready.catch(() => {}); } catch (e) {} }
}
</script>""" % {"out": out, "buttons": buttons, "turn": turn, "stun": stun}


CONTROL = r"""
import sys
path = sys.argv[1] + "/programs.py"
scope = {"__name__": "p", "__file__": path}
exec(compile(open(path).read(), path, "exec"), scope)
chosen = scope["find_browser"](scope["environment"]())
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=chosen.value, chromium_sandbox=chosen.sandbox) if chosen.kind == "path" \
        else p.chromium.launch(channel=chosen.value or None, chromium_sandbox=chosen.sandbox)
    browser.new_page().goto(sys.argv[2])
    browser.close()
"""


@group
def test_10_only_this_computer():
    """test_spec 1"""
    for address in ("http://example.com/", "http://127.0.0.2:8000/", "http://192.168.1.10/",
                    "http://example.com\\@localhost/", "http://localhost@example.com/", "file:///etc/hosts",
                    "http://127.0.0.1.nip.io/"):
        w = World(browsers={})
        write(w.top + "/board.json", json.dumps(a_board(a_screen(url=address))))
        r = w.run("make", w.top + "/board.json", w.top + "/out.mp4")
        check("10 refused with exit 2: " + address, r.returncode == 2 and one_line(r) and "scene 1" in r.stderr.lower(),
              (r.returncode, r.all))
    w = World(browsers={})
    write(w.top + "/board.json", json.dumps(a_board(a_screen(
        url="http://localhost:1/", moves=[on("goto", url="http://example.com/")]))))
    r = w.run("make", w.top + "/board.json", w.top + "/out.mp4")
    check("10 so is a goto elsewhere", r.returncode == 2 and "scene 1" in r.stderr.lower(), r.all)

    ip = outside_address()
    check("10 the machine has a non-loopback address", not ip.startswith("127."), ip)
    hits, raw, local_hits = [], [], []
    outside = serve_on(ip, {"/style.css": (200, {"content-type": "text/css"}, "body{background:rgb(255,0,200)}"),
                            "/control": (200, {}, "ok")}, hits)
    there = "%s:%d" % (ip, outside.server_port)
    udp, tcp = raw_listener(ip, socket.SOCK_DGRAM, raw), raw_listener(ip, socket.SOCK_STREAM, raw)
    stun, turn = "%s:%d" % (ip, udp.getsockname()[1]), "%s:%d" % (ip, tcp.getsockname()[1])
    # A public name that starts with 127. and leads to the outside address.
    named = "127.0.0.1.%s.nip.io" % ip
    pages = {"/": (200, {"content-type": "text/html"}, attack_page("http://" + there, turn, stun)),
             "/to-address": (302, {"location": "http://%s/redirected" % there}, ""),
             "/to-name": (302, {"location": "http://%s:%d/named" % (named, outside.server_port)}, "")}
    local = serve_on("127.0.0.1", pages, local_hits)
    here = "http://127.0.0.1:%d" % local.server_port

    m = Make(voice="ok")
    control = subprocess.run([m.folder + "/bin/python", "-I", "-c", CONTROL, TOOL, "http://%s/control" % there],
                             env=dict(m.env, PLAYWRIGHT_BROWSERS_PATH=m.folder + "/browsers"),
                             capture_output=True, text=True, timeout=120)
    check("10 control: an unprotected browser does reach the outside server",
          any(h[1] == "/control" for h in hits), (control.stdout, control.stderr, hits))
    del hits[:]

    moves = [on("click", target="#" + a) for a in ATTACKS] + [END]
    r = m.run(a_board(a_screen(url=here + "/", moves=moves)))
    check("10 every attack is clicked, then the script's missing target is refused",
          r.returncode == 2 and "move %d" % len(moves) in r.stderr, (r.returncode, r.all))
    check("10 only the stylesheet reached the outside, without a cookie",
          hits and all(h == ("GET", "/style.css", None) for h in hits), hits)
    check("10 nothing by UDP or TCP", not raw, raw)
    check("10 the host fetched from is said", re.search(r"fetched from outside.*%s" % re.escape(ip), r.stdout), r.all)
    check("10 the host refused is said", re.search(r"refused.*%s" % re.escape(ip), r.stdout), r.all)
    check("10 a new window: one line says to use goto",
          len([line for line in r.stdout.splitlines() if "new window" in line and "goto" in line]) == 1, r.all)

    for path, host in (("/to-address", ip), ("/to-name", named)):
        del hits[:]
        r = m.run(a_board(a_screen(url=here + path)))
        check("10 a server redirect %s: exit 2, nothing sent, the host named" % path,
              r.returncode == 2 and not hits and re.search(r"refused.*%s" % re.escape(host), r.stdout),
              (r.returncode, r.all, hits))
    check("10 no phrase was spoken", not m.spoken(), m.spoken())
    for server in (outside, local):
        server.shutdown()
    udp.close()
    tcp.close()


@group
def test_11_folder():
    """test_spec 2"""
    repo = tempfile.mkdtemp(dir=TMP)
    os.mkdir(repo + "/.git")
    write(repo + "/dist/index.html", '<!doctype html><div id="root"></div><script type="module" src="/assets/m.js">'
          '</script>')
    write(repo + "/dist/assets/m.js", """
const add = (id) => { const d = document.createElement("div"); d.id = id; d.textContent = id; document.body.append(d); };
add("ran");
const got = await Promise.all(["/.env", "/link.txt", "/assets/.hidden", "/linked/secret.txt"].map((u) => fetch(u)));
if (got.every((r) => r.status === 404)) add("kept");
""")
    write(repo + "/dist/.env", "SECRET=1")
    write(repo + "/dist/assets/.hidden", "SECRET=1")
    write(repo + "/secret.txt", "SECRET=1")
    os.symlink(repo + "/secret.txt", repo + "/dist/link.txt")
    os.symlink(repo, repo + "/dist/linked")

    screens = load_module("screens.py")
    server = screens["serve_folder"](repo + "/dist")
    port = server.server_port

    def status(path, host="127.0.0.1"):
        with socket.create_connection(("127.0.0.1", port), timeout=10) as s:
            s.sendall(("GET %s HTTP/1.1\r\nHost: %s:%d\r\nConnection: close\r\n\r\n" % (path, host, port)).encode())
            return int(s.makefile("rb").readline().split()[1])

    check("11 the folder is served", status("/") == 200 and status("/assets/m.js?x=1") == 200)
    for path in ("/.env", "/../secret.txt", "/%2e%2e/secret.txt", "/assets/..%2f..%2fsecret.txt", "/link.txt",
                 "/linked/secret.txt", "/assets/.hidden", "/%2eenv"):
        check("11 not served: " + path, status(path) == 404, status(path))
    check("11 and only to this computer's own names", status("/", "evil.example") == 404)
    server.shutdown()
    server.server_close()

    m = Make()
    moves = [on("highlight", target="#ran"), on("highlight", target="#kept"), END]
    r = m.run(a_board(a_screen(folder="dist", moves=moves)), cwd=repo)
    check("11 a module script with absolute paths runs, and nothing hidden was given",
          r.returncode == 2 and "move 3" in r.stderr, (r.returncode, r.all))
    for folder in (os.path.dirname(repo), "..", "/etc"):
        r = m.run(a_board(a_screen(folder=folder)), cwd=repo)
        check("11 a folder outside the repository is refused: " + folder,
              r.returncode == 2 and "repository" in r.stderr, (r.returncode, r.all))


@group
def test_12_no_code():
    """test_spec 3"""
    typed = "'); window.pwned = 1; //\" <img src=x onerror=\"window.pwned=1\">"
    page = """<!doctype html><input id="in"><button id="check" onclick="
if (!window.pwned &amp;&amp; document.getElementById('in').value === window.wanted) document.body.insertAdjacentHTML('beforeend', '<p id=clean>clean</p>')
">check</button><script>window.wanted = %s</script>""" % json.dumps(typed).replace("<", "\\u003c")
    local = serve_on("127.0.0.1", {"/": (200, {"content-type": "text/html"}, page)}, [])
    here = "http://localhost:%d/" % local.server_port
    m = Make(voice="ok")
    r = m.run(a_board(a_screen(url=here, moves=[on("type", target="#in", text=typed), on("click", target="#check"),
                                                on("highlight", target="#clean"), END])))
    check("12 the text is typed as it is and runs nothing", r.returncode == 2 and "move 4" in r.stderr, r.all)
    for target in ('#x"); window.pwned = 1; ("', "text=');alert(1);//"):
        r = m.run(a_board(a_screen(url=here, moves=[on("click", target=target)])))
        check("12 a target holding code is only a target: " + target,
              r.returncode == 2 and one_line(r) and "move 1" in r.stderr, (r.returncode, r.all))
    local.shutdown()


def load_module(name):
    path = os.path.join(TOOL, name)
    scope = {"__name__": name[:-3], "__file__": path}
    with open(path, encoding="utf-8") as f:
        exec(compile(f.read(), path, "exec"), scope)
    return scope


class FakeClock:
    def __init__(self):
        self.now, self.slept = 0.0, []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


# Answers the n-th call with the n-th line of `plan` (the last one for ever): status, voice, body.
PLANNED = r"""
import json, os, sys
plan, log = json.load(open(sys.argv[1])), sys.argv[2]
with open(os.environ["NARRATION_SCRIPT"]) as f:
    said = json.load(f)
with open(log, "a") as f:
    f.write(json.dumps(said) + "\n")
status, voice, body = plan[min(sum(1 for _ in open(log)), len(plan)) - 1]
with open(os.environ["NARRATION_OUT"], "w") as f:
    f.write(body)
with open(os.environ["NARRATION_HEADERS"], "w") as f:
    f.write("X-Narration-Voice: %s\r\nRetry-After: 7\r\n" % voice)
print(status, end="")
"""


class Voice:
    """voice.py on its own: a planned fake command, a fake clock, and no audio work."""

    def __init__(self, plan, cache=True):
        self.voice = load_module("voice.py")
        self.voice["process_audio"] = lambda ffmpeg, source, wav: bool(shutil.copy(source, wav))
        self.top = tempfile.mkdtemp(dir=TMP)
        write(self.top + "/fake.py", PLANNED)
        self.cache, self.clock, self.plan = (self.top + "/cache" if cache else None), FakeClock(), plan

    def speak(self, *phrases, command=None):
        write(self.top + "/plan.json", json.dumps(self.plan))
        command = command or "%s %s/fake.py %s/plan.json %s/log  # %s" % (
            sys.executable, self.top, self.top, self.top, SECRET)
        work = tempfile.mkdtemp(dir=self.top)
        return self.voice["speak"](command, list(phrases), work, self.cache, "en", "no-ffmpeg", self.clock)

    def calls(self):
        try:
            with open(self.top + "/log") as f:
                return [json.loads(line)["text"] for line in f]
        except FileNotFoundError:
            return []


@group
def test_13_voice_failures():
    """test_spec 5"""
    for status in (401, 404):
        v = Voice([[status, "a", "no"]])
        got = v.speak("One.", "Two.")
        check("13 %d: the link is refused, asked once" % status,
              type(got).__name__ == "Refused" and v.calls() == ["One."], (got, v.calls()))
    v = Voice([[429, "a", "narration_free_allowance_used"]])
    got = v.speak("One.", "Two.")
    check("13 429 of the allowance: silent, asked once", type(got).__name__ == "Silent" and "429" in got.why
          and v.calls() == ["One."], (got, v.calls()))
    v = Voice([[429, "a", "slow down"]])
    got = v.speak("One.")
    check("13 another 429: waits as told, at most 3 times", type(got).__name__ == "Silent" and len(v.calls()) == 4
          and v.clock.slept == [7, 7, 7], (got, v.calls(), v.clock.slept))
    v = Voice([[500, "a", "down"], [200, "a", "audio"]])
    got = v.speak("One.")
    check("13 500 is tried again once", type(got).__name__ == "Spoken" and v.calls() == ["One.", "One."],
          (got, v.calls()))
    v = Voice([[500, "a", "down"]])
    check("13 and only once", type(v.speak("One.")).__name__ == "Silent" and len(v.calls()) == 2, v.calls())
    v = Voice([[400, "a", "see https://example.com/t/%s" % SECRET]])
    got = v.speak("One.")
    check("13 a body that repeats the link is not repeated", type(got).__name__ == "Silent" and SECRET not in got.why
          and len(v.calls()) == 1, got)

    v = Voice([[200, "a", "audio"]])
    v.speak("One.", "Two.")
    got = v.speak("One.", "Two.", "Three.")
    check("13 what was spoken is kept", type(got).__name__ == "Spoken" and len(got.wavs) == 3
          and v.calls() == ["One.", "Two.", "Three."], v.calls())
    check("13 in a folder of mode 700", stat.S_IMODE(os.stat(v.cache).st_mode) == 0o700)
    v.plan = [[200, "b", "audio"]]
    del_log = os.remove(v.top + "/log")
    got = v.speak("One.", "Two.", "Four.")
    check("13 a second voice: every phrase is spoken again", type(got).__name__ == "Spoken"
          and sorted(v.calls()) == ["Four.", "One.", "Two."], (got, v.calls(), del_log))

    v = Voice([[200, "a", "audio"]], cache=False)
    v.speak(*["Phrase %d." % n for n in range(45)])
    check("13 at most 20 calls a minute", v.clock.now >= 120 and len(v.calls()) == 45, v.clock.now)

    m = Make(voice="401")
    r = m.run(a_board({"say": ["One."], "draw": {"piece": "closing", "title": "Bye"}}))
    check("13 401: exit 4, one line, no video", r.returncode == 4 and one_line(r) and not os.path.exists(m.out)
          and SECRET not in r.all, (r.returncode, r.all))


@group
def test_14_refusals():
    """test_spec 6"""
    good = {"say": ["One.", "Two."], "draw": {"piece": "closing", "title": "Bye"}}
    drawn = lambda **draw: {"say": ["One."], "draw": draw}
    screen = lambda *moves, **more: a_screen(url="http://localhost:1/", moves=list(moves), **more)
    bad = [
        ("an unknown field", a_board(good, voice="x"), "voice", "title"),
        ("an unknown scene field", a_board(dict(good, hold=3)), "scene 1", "say"),
        ("no title", {"kind": "release", "lang": "en", "scenes": [good]}, "title", "title"),
        ("an unknown piece", a_board(good, drawn(piece="hologram")), "scene 2", "closing"),
        ("an unknown field of a piece", a_board(drawn(piece="closing", title="x", logo="y")), "scene 1", "link"),
        ("an unknown field of an item", a_board(drawn(piece="steps", steps=[{"title": "x", "icon": "y"}])),
         "scene 1", "note"),
        ("an unknown move", a_board(screen(on("dance"))), "scene 1", "highlight"),
        ("an unknown field of a move", a_board(screen(on("wide", speed=2))), "scene 1", "delay"),
        ("a move keyed to a missing phrase", a_board(screen(on("wide", phrase=1))), "scene 1", "counted from 0"),
        ("an unknown screen field", a_board(screen(zoom=2)), "scene 1", "moves"),
        ("a phrase too long", a_board({"say": ["\u00e9" * 2500], "draw": good["draw"]}), "scene 1", "4800"),
        ("a text too long", a_board({"say": ["a" * 3500], "draw": good["draw"]},
                                    {"say": ["a" * 3000], "draw": good["draw"]}), "6000", "6000"),
        ("an unknown kind", a_board(good, kind="trailer"), "kind", "release"),
    ]
    for name, board, where, accepted in bad:
        w = World(browsers={})
        write(w.top + "/board.json", json.dumps(board))
        r = w.run("make", w.top + "/board.json", w.top + "/out.mp4",
                  ERGANA_NARRATION_COMMAND="touch %s/spoke" % w.top)
        check("14 %s: exit 2, one line that says where and what is accepted" % name,
              r.returncode == 2 and one_line(r) and where in r.stderr.lower() and accepted in r.stderr
              and not os.path.exists(w.top + "/spoke") and not downloads(w), (r.returncode, r.all))

    local = serve_on("127.0.0.1", {"/": (200, {"content-type": "text/html"},
                                         '<p>Hello</p><button id="h" style="display:none">h</button>')}, [])
    here = "http://localhost:%d/" % local.server_port
    m = Make(voice="ok")
    long = [{"say": ["This sentence goes on for quite a while, to fill the time of the film. " * 4],
             "draw": good["draw"]}] * 4
    for name, board, words in (
            ("a missing target", a_board(a_screen(url=here, moves=[on("click", target="#nope")])), "scene 1"),
            ("a hidden target", a_board(a_screen(url=here, moves=[on("click", target="#h")])), "hidden"),
            ("a text that overflows", a_board(drawn(piece="steps", steps=[{"title": "A very long title " * 8}])),
             "scene 1"),
            ("a film too long", a_board(*long), "60 s"),
            ("nothing answering", a_board(a_screen(url="http://localhost:1/")), "scene 1")):
        r = m.run(board)
        check("14 %s: exit 2, one line, nothing spoken" % name, r.returncode == 2 and one_line(r)
              and words in r.stderr.lower() and not m.spoken() and not os.path.exists(m.out), (r.returncode, r.all))
    local.shutdown()


def ffmpeg_of(folder):
    r = subprocess.run([folder + "/bin/python", "-I", "-c",
                        "import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())"],
                       capture_output=True, text=True, timeout=60)
    return r.stdout.strip()


def about(ffmpeg, video):
    """What ffmpeg says of a video, and how many frames it decodes."""
    r = subprocess.run([ffmpeg, "-hide_banner", "-i", video, "-map", "0:v:0", "-f", "null", "-"],
                       capture_output=True, text=True, timeout=120)
    frames = re.findall(r"frame=\s*(\d+)", r.stderr)
    return r.stderr, int(frames[-1]) if frames else 0


def pixels(ffmpeg, source, frame=0):
    r = subprocess.run([ffmpeg, "-v", "error", "-i", source, "-vf", "select=eq(n\\,%d),scale=320:180" % frame,
                        "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, timeout=120)
    return r.stdout


def green(data):
    """How many pixels are the fixture's "day finished" green."""
    return sum(1 for i in range(0, len(data), 3)
               if data[i] < 60 and 130 < data[i + 1] < 200 and 70 < data[i + 2] < 140)


def checked_video(name, m, r, ffmpeg):
    said, frames = about(ffmpeg, m.out)
    check("15 %s: 1280 by 720, H.264 High, yuv420p, 30 a second" % name,
          "1280x720" in said and "h264 (High)" in said and "yuv420p" in said and " 30 fps" in said, said)
    check("15 %s: under 4 MB" % name, os.path.getsize(m.out) <= 4000000, os.path.getsize(m.out))
    told = re.search(r"(\d+) frames", r.stdout)
    check("15 %s: its length is the timeline's, under 60 s" % name,
          told and int(told[1]) == frames and frames <= 1800, (told and told[1], frames))
    for suffix in (".txt", ".png", ".sheet.png"):
        check("15 %s: %s is beside it" % (name, suffix), os.path.getsize(m.out + suffix) > 0)
    title, first = pixels(ffmpeg, m.out + ".png"), pixels(ffmpeg, m.out)
    far = sum(abs(a - b) for a, b in zip(title, first)) / max(1, len(title))
    check("15 %s: its first frame is the title" % name, len(title) == len(first) == 320 * 180 * 3 and far < 4, far)
    with open(m.out, "rb") as f:
        data = f.read()
    check("15 %s: faststart" % name, 0 < data.find(b"moov") < data.find(b"mdat"))
    return said, frames


@group
def test_15_videos():
    """test_spec 4 and 7: the one real render of the sample app, and one of drawings alone."""
    moves = [on("zoom", target="#new"), on("type", delay=4, target="#new", text="Call the garage"),
             on("click", delay=8, target="text=Add task"), on("wide", phrase=1),
             on("click", phrase=1, delay=4, target="#finish")]
    board = a_board(a_screen(("Add a task to the list.", "Then finish the day."), folder=FIXTURE_APP,
                             moves=moves))
    m = Make(voice="ok")
    ffmpeg = ffmpeg_of(m.folder)
    r = m.run(board)
    check("15 the app is filmed: exit 0", r.returncode == 0 and os.path.exists(m.out), (r.returncode, r.all))
    if r.returncode:
        return
    said, frames = checked_video("app", m, r, ffmpeg)
    check("15 the voice is in it: AAC mono 48 kHz", re.search(r"Audio: aac.*48000 Hz, mono", said), said)
    check("15 the click's effect shows in a later frame", green(pixels(ffmpeg, m.out, 50)) < 50
          and max(green(pixels(ffmpeg, m.out, n)) for n in range(frames - 40, frames, 10)) > 500,
          [green(pixels(ffmpeg, m.out, n)) for n in (50, frames - 20, frames - 1)])
    spoken = m.spoken()
    check("15 the voice gets the phrase and nothing else", [json.loads(s["said"]) for s in spoken] ==
          [{"text": "Add a task to the list."}, {"text": "Then finish the day."}], spoken)
    check("15 the link is in no process's arguments or variables", not any(s["leaks"] for s in spoken),
          [s["leaks"] for s in spoken])
    check("15 nor in what is printed", SECRET not in r.all)
    kept = []
    for top in (m.top, m.env["HOME"]):
        for folder, _, names in os.walk(top):
            for name in names:
                path = os.path.join(folder, name)
                if name != "voice.py" and not os.path.islink(path) and os.path.getsize(path) < 5000000:
                    with open(path, "rb") as f:
                        if SECRET.encode() in f.read():
                            kept.append(path)
    check("15 nor in any file kept", not kept, kept)
    check("15 the transcript", open(m.out + ".txt").read() == "Add a task to the list. Then finish the day.\n")

    drawn = a_board({"say": ["No app is needed for this one."], "draw": {
        "piece": "steps", "steps": [{"title": "Write the script"}, {"title": "Make the video"}]}})
    m = Make(voice="allowance")
    r = m.run(drawn)
    check("15 drawings alone, the allowance used: a silent video, exit 3, why", r.returncode == 3
          and os.path.exists(m.out) and "silent" in r.stderr and "429" in r.stderr, (r.returncode, r.all))
    if os.path.exists(m.out):
        said, _ = checked_video("drawings", m, r, ffmpeg)
        check("15 no sound", "Audio:" not in said, said)


def processes_of(word):
    """The processes whose arguments hold `word`."""
    r = subprocess.run(["ps", "-A", "-ww", "-o", "pid=,args="], capture_output=True, text=True)
    return [line.strip()[:160] for line in r.stdout.splitlines() if word in line and "ps -A" not in line]


@group
def test_16_nothing_left():
    """test_spec 8"""
    scene = {"say": ["A sentence that lasts for a few seconds of film, to leave time to stop it."],
             "draw": {"piece": "closing", "title": "Bye"}}
    m = Make()
    tool = os.path.dirname(m.folder)
    works = lambda: glob.glob(tool + "/work-*")
    for name, number in (("SIGTERM", signal.SIGTERM), ("SIGHUP", signal.SIGHUP), ("SIGKILL", signal.SIGKILL)):
        p = subprocess.Popen(m.command(a_board(*[scene] * 6)), env=m.env, cwd=ROOT, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
        deadline = time.time() + 120
        while time.time() < deadline and p.poll() is None and not glob.glob(tool + "/work-*/frames/*.jpg"):
            time.sleep(0.05)
        check("16 %s: stopped half-way, with a browser and a work folder" % name,
              p.poll() is None and works() and processes_of(tool + "/work-"), (p.poll(), works()))
        check("16 %s: the work folder is mode 700" % name,
              all(stat.S_IMODE(os.stat(w).st_mode) == 0o700 for w in works()), works())
        p.send_signal(number)
        p.wait(timeout=60)
        deadline = time.time() + 15
        while time.time() < deadline and processes_of(tool + "/"):
            time.sleep(0.2)
        check("16 %s: no process left" % name, not processes_of(tool + "/"), processes_of(tool + "/"))
        if number != signal.SIGKILL:
            check("16 %s: no work folder left" % name, not works(), works())
    check("16 a forced stop leaves its folder", works(), works())
    r = m.run(a_board(a_screen(url="http://localhost:1/")))
    check("16 the next run removes it", r.returncode == 2 and not works(), (r.returncode, r.all, works()))
    check("16 no video was left", not os.path.exists(m.out))


@group
def test_17_missing_program():
    """test_spec 9"""
    drawn = a_board({"say": ["One."], "draw": {"piece": "closing", "title": "Bye"}})
    for name, world, install, word in (("the packages", World(), False, "packages"),
                                       ("ffmpeg", World(no_x264=True), True, "libx264"),
                                       ("a browser", World(browsers={"chrome": "broken"}), True, "browser")):
        if install:
            world.run("install", "--yes")
            shutil.rmtree(world.env + "/browsers", ignore_errors=True)
        world.forget()
        write(world.top + "/board.json", json.dumps(drawn))
        r = world.run("make", world.top + "/board.json", world.top + "/out.mp4",
                      ERGANA_NARRATION_COMMAND="touch %s/spoke" % world.top)
        check("17 missing %s: exit 5, named" % name, r.returncode == 5 and one_line(r) and word in r.stderr,
              (r.returncode, r.all))
        check("17 missing %s: nothing downloaded, nothing spoken" % name,
              not downloads(world) and not os.path.exists(world.top + "/spoke"), world.calls())


@group
def test_18_skill():
    """The skill's example passes the tool's own check, and nothing the tool accepts is left out of the skill."""
    with open(SKILL, encoding="utf-8") as f:
        text = f.read()
    examples = re.findall(r"^```json\n(.*?)^```", text, re.M | re.S)
    check("18 one example script", len(examples) == 1, len(examples))
    board = load_module("board.py")
    repository = tempfile.mkdtemp(dir=TMP)
    os.mkdir(repository + "/.git")
    write(repository + "/script.json", examples[0])
    loaded = board["load"](repository + "/script.json", repository)
    check("18 the tool accepts the example", isinstance(loaded, board["Board"]), getattr(loaded, "message", ""))
    pieces = [name for name in board["PIECES"] if "| `%s` |" % name not in text]
    check("18 every drawing is named", not pieces, pieces)
    fields = sorted({"%s.%s" % (piece, name) for piece, (names, items) in board["PIECES"].items()
                     for name in names.union(*items.values())
                     if not re.search(r"[`{ ]%s[?`,:} ]" % name, next(
                         (line for line in text.splitlines() if line.startswith("| `%s` |" % piece)), ""))})
    check("18 every drawing's fields are named", not fields, fields)
    moves = [name for name in board["MOVES"] if "| `%s` |" % name not in text]
    check("18 every move is named", not moves, moves)
    screen = [name for name in board["SCREEN"] if "`%s`" % name not in text]
    check("18 every field of a screen is named", not screen, screen)


def main():
    wanted = sys.argv[1:]
    for f in groups:
        if wanted and not any(w in f.__name__ for w in wanted):
            continue
        try:
            f()
        except Exception:
            check(f.__name__ + " raised", False, traceback.format_exc()[-900:])
    shutil.rmtree(TMP, ignore_errors=True)
    print("%d failed" % len(failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
