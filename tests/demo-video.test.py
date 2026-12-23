#!/usr/bin/env python3
"""plugins/ergana/scripts/demo-video/demo-video.py, the real program with a throwaway home folder, and a PATH holding
a fake python3 (its pip) and a fake uv, which makes an environment whose python holds a fake Playwright: each writes
down its calls. The last groups install for real, once, from PyPI, and draw the film (render.py, film/) in a real
browser: the machine's, ERGANA_DEMO_BROWSER, or the tool's own.

    python3 tests/demo-video.test.py [group…]
"""
import glob
import hashlib
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile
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
