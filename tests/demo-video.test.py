#!/usr/bin/env python3
"""plugins/ergana/scripts/demo-video/demo-video.py, the real program with a throwaway home folder, and a PATH holding
a fake python3 (its pip) and a fake uv, which makes an environment whose python holds a fake Playwright: each writes
down its calls. The last group installs for real, once, from PyPI.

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
import urllib.request

sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOL = os.path.join(ROOT, "plugins", "ergana", "scripts", "demo-video")
ENTRY = os.path.join(TOOL, "demo-video.py")
REQUIREMENTS = os.path.join(TOOL, "requirements.txt")
UVTXT = os.path.join(TOOL, "uv.txt")
TMP = os.path.realpath(tempfile.mkdtemp())
failed, groups = [], []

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
