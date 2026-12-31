#!/usr/bin/env python3
"""plugins/ergana/scripts/widgets-helper.py, the real process on a port of the test's own, with a fake Ergana (it
signs and checks tickets as the server does) and a fake home folder. The contract is the server's docs/widgets.md,
part two; each group below names its section:

    python3 tests/widgets-helper.test.py [group…]
"""
import base64
import hashlib
import hmac
import importlib.util
import json
import os
import random
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler

sys.dont_write_bytecode = True
import loopback  # noqa: E402
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "plugins", "ergana", "scripts")
TMP = os.path.realpath(tempfile.mkdtemp())
MACHINE = socket.gethostname()
TOKEN = "SIGNIN-of-person-one"
KEY = b"only Ergana holds it"
#: The port of the plugin up to 0.36.0: a ticket for it names no port (`p`), and a helper that names none is on it.
LEGACY_PORT = 47615
failed, groups, worlds, tickets, ports = [], [], [], [], set()
# The contract's times in seconds, shortened; a world changes the one it looks at.
TIMES = {"headers": 0.6, "answer": 6, "sign_in": 5, "run": 20, "kill": 0.5, "kept": 20, "tick": 60, "idle": 600,
         "hello": 0.5}


def check(name, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else ": %s" % (detail,)))
    sys.stdout.flush()
    if not cond:
        failed.append(name)


def group(f):
    groups.append(f)
    return f


def wait_for(what, seconds=8.0):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        found = what()
        if found:
            return found
        time.sleep(0.02)
    return what()


def runs(pid):
    """Whether a process runs; a zombie does not (a container's first process may never reap it)."""
    if os.path.exists("/proc/self/stat"):  # ps takes a second where there are many processes
        state = read("/proc/%d/stat" % pid).rpartition(")")[2].strip()
    else:
        state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(state) and not state.startswith("Z")


def free_port():
    """A port for a helper to take a moment later: below those a system hands out at random (32768 up on Linux, 49152 up
    on macOS), which any server of a suite that runs beside this one could be given meanwhile; and never one twice."""
    while True:
        port = random.randrange(20000, 32768)
        if port in ports:
            continue
        ports.add(port)
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                pass  # taken


def write(path, text, mode=0o600):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(path, mode)


def read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except (FileNotFoundError, ProcessLookupError):  # the second: a process that ends as its /proc file is read
        return ""


# ---- the fake Ergana (app/dashboard/own/ticket.py and router.py)

def b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def sign(body, key=KEY):
    payload = "w1." + b64(body if isinstance(body, bytes) else json.dumps(body, separators=(",", ":")).encode())
    ticket = payload + "." + b64(hmac.new(key, payload.encode(), hashlib.sha256).digest())
    tickets.append(ticket)
    return ticket


class Ergana:
    """`how`: None (checks as the server does), or a function of the handler that answers in its place."""

    def __init__(self):
        self.calls, self.how, self.delay = [], None, 0
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, status, body, **headers):
                raw = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                fake.calls.append((self.command, self.path, dict(self.headers), None))
                self.reply(200, {})

            def do_POST(self):
                asked = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.calls.append((self.command, self.path, dict(self.headers), asked))
                time.sleep(fake.delay)
                try:
                    (fake.how or Handler.as_the_server)(self, asked)
                except OSError:
                    pass  # the helper gave up on it

            def as_the_server(self, asked):
                head, payload, mac = asked["ticket"].split(".")
                right = b64(hmac.new(KEY, (head + "." + payload).encode(), hashlib.sha256).digest())
                says = json.loads(base64.urlsafe_b64decode(payload + "=="))
                port = says.get("p", LEGACY_PORT)
                if (self.headers["Authorization"] != "Bearer " + TOKEN or mac != right or says["u"] != "person-one"
                        or says["t"] != "workspace-acme" or says["h"] != asked["helper"] or says["e"] <= time.time()
                        or says.get("p") == LEGACY_PORT or port != asked.get("port", LEGACY_PORT)):
                    return self.reply(403, {"error": "ticket_refused"})
                self.reply(200, {"expires_at": "x", "person": says["u"], "workspace": says["t"], "helper": says["h"]})

        self.httpd = loopback.Server(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.origin = "http://127.0.0.1:%d" % self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()


# ---- one computer: a home folder, the plugin's scripts, the helper

# Stands for ergana-auth.py: what it was asked goes to `asked`; `mode` says how it answers.
SIGN_IN = r'''import os, signal, subprocess, sys, time
home = os.environ["HOME"]
with open(os.path.join(home, "asked"), "a") as f:
    f.write(" ".join(sys.argv[1:]) + "\n")
try:
    mode = open(os.path.join(home, "mode")).read()
except OSError:
    mode = ""
if mode == "slow":
    signal.signal(signal.SIGTERM, lambda *a: (open(os.path.join(home, "stopped"), "w").close(), sys.exit(1)))
    time.sleep(30)
if mode == "renewing":  # as the real one between the renewal and its store, which `security` writes: both ignore SIGTERM
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    subprocess.run(["/bin/sh", "-c", 'sleep 1.5; : >"$HOME/stored"'])
if mode == "locked":  # as the real one on a locked keychain: it waits for a `security` that waits for the person
    waits = subprocess.Popen(["sleep", "99"])
    open(os.path.join(home, "security"), "w").write(str(waits.pid))
    waits.wait()
if mode in ("busy", "held"):  # says when it began and when it ended; a held one waits for the test's word
    def span(change):
        with open(os.path.join(home, "spans"), "a") as f:
            f.write("{} {}\n".format(time.time(), change))
    span(1)
    while mode == "held" and not os.path.exists(os.path.join(home, "go")):
        time.sleep(0.02)
    time.sleep(0.4 if mode == "busy" else 0)
    span(-1)
if mode == "fails":
    sys.exit(1)
if mode != "empty":
    print("%s")
''' % TOKEN

# A widget's script: says it started in `log`, keeps what it was given, then does what `then` says.
SCRIPT = r'''import json, os, sys, time
home = os.environ["HOME"]
given = sys.stdin.read()
with open(os.path.join(home, "log"), "a") as f:
    f.write(json.dumps({"read": os.path.basename(os.getcwd()), "pid": os.getpid(), "given": given, "cwd": os.getcwd(),
                        "argv": sys.argv, "isolated": sys.flags.isolated, "env": dict(os.environ)}) + "\n")
asked = json.loads(given)
answer = {"machine": "here", "label": "FIGURES of " + asked["workspace"], "until": asked["until"]}
%s
print(json.dumps(answer))
'''
# What a script does when the test says how long it runs, with World.hold and World.release: a fixed time would be too
# short for what must happen meanwhile on a computer that is busy.
HELD = "while os.path.exists(os.path.join(home, 'hold')): time.sleep(0.01)"


# The plugin's helper with a thing or two replaced, for what a test cannot bring about from outside.
PATCHED = r'''import importlib.util, os, sys
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("h", %r)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
m.SELF = os.path.abspath(__file__)
%s
sys.exit(m.main(sys.argv[1:]))
'''


class World:
    def __init__(self, name, ergana=None, real=False, version="0.35.0", **times):
        self.dir = os.path.join(TMP, name)
        self.home = os.path.join(self.dir, "home")
        self.widgets = os.path.join(self.home, ".ergana", "widgets")
        self.folder = os.path.join(self.home, ".ergana", "helper")
        self.bin = os.path.join(self.dir, "bin")
        os.makedirs(self.home)
        os.makedirs(self.bin)
        os.symlink(os.path.realpath(sys.executable), os.path.join(self.bin, "python3"))
        self.ergana = ergana or Ergana()
        self.port = free_port()
        self.times = dict(TIMES, **times)
        self.plugins, self.process = {}, None
        self.helper = os.path.join(SCRIPTS, "widgets-helper.py") if real else self.plugin(version)
        worlds.append(self)

    def plugin(self, version):
        """The path of the helper in a copy of the plugin, of that version, whose sign-in is the stub."""
        at = os.path.join(self.dir, "plugin-" + version)
        if not os.path.exists(at):
            write(os.path.join(at, ".claude-plugin", "plugin.json"), json.dumps({"name": "ergana", "version": version}))
            write(os.path.join(at, "scripts", "ergana-auth.py"), SIGN_IN)
            for name in ("widgets-helper.py", "texts.py"):
                shutil.copy(os.path.join(SCRIPTS, name), os.path.join(at, "scripts"))
        return os.path.join(at, "scripts", "widgets-helper.py")

    def patched(self, version, code):
        """The same, through a file that changes the helper first: `code`, where it is `m`."""
        at = os.path.join(self.dir, "patched-" + version, "widgets-helper.py")
        write(at, PATCHED % (self.plugin(version), code))
        return at

    def script(self, name, then="", body=None):
        path = os.path.join(self.widgets, name, "read.py")
        for folder in (os.path.dirname(self.widgets), self.widgets, os.path.dirname(path)):
            os.makedirs(folder, exist_ok=True)
            os.chmod(folder, 0o700)
        write(path, body if body is not None else SCRIPT % then)
        return path

    def env(self, **extra):
        env = {"PATH": self.bin + os.pathsep + os.environ["PATH"], "HOME": self.home, "LANG": "en_US.UTF-8",
               "SECRET": "never-for-a-script", "ERGANA_AUTH_TEST": "1", "ERGANA_ORIGIN": self.ergana.origin,
               "ERGANA_AUTH_KEYCHAIN": "0", "ERGANA_WIDGETS_TEST": json.dumps(dict(self.times, port=self.port))}
        env.update(extra)
        return {k: v for k, v in env.items() if v is not None}

    def start(self, answers=True, **extra):
        with open(os.path.join(self.dir, "out"), "ab") as out, open(os.path.join(self.dir, "err"), "ab") as err:
            self.process = subprocess.Popen([sys.executable, "-I", self.helper, "serve"], stdin=subprocess.DEVNULL,
                                            stdout=out, stderr=err, env=self.env(**extra))
        self.run = wait_for(self.hello) if answers else None

    def hello(self):
        try:
            return self.ask("/hello", ticket=None).json["run"]
        except (OSError, KeyError, TypeError):
            return None

    def ticket(self, key=KEY, **change):
        """A ticket no other test has, for this helper's port: two of the same second are the same ticket."""
        return sign(dict(self.claims(), **change), key)

    def claims(self, **change):
        """What Ergana's ticket for this helper says: its port too, but LEGACY_PORT's, which a ticket never names."""
        body = {"u": "person-one", "t": "workspace-acme", "s": "acme", "h": self.run, "e": int(time.time()) + 600 + len(tickets)}
        return dict(body, **(dict(p=self.port) if self.port != LEGACY_PORT else {}), **change)

    def ask(self, target, ticket=None, method="GET", drop=(), timeout=15, **headers):
        """One request with the page's headers, changed by `headers` (None: left out)."""
        sent = {"Host": "127.0.0.1:%d" % self.port, "Origin": self.ergana.origin,
                "Authorization": "Bearer " + ticket if ticket else None}
        sent.update({k.replace("_", "-"): v for k, v in headers.items()})
        lines = ["%s: %s" % (k, one) for k, v in sent.items() if v is not None
                 for one in (v if isinstance(v, list) else [v])]
        return self.raw(("%s %s HTTP/1.1\r\n" % (method, target) + "".join(l + "\r\n" for l in lines) + "\r\n")
                        .encode("latin-1"), timeout)

    def raw(self, data, timeout=15):
        with socket.create_connection(("127.0.0.1", self.port), timeout=timeout) as s:
            s.sendall(data)
            return Answer(s)

    def figures(self, ticket=None, name="cpu", **change):
        return self.ask("/widgets/%s?%s" % (name, query(**change)), ticket or self.ticket())

    def together(self, *asks):
        """What each of `asks` (functions) gave, all started at once."""
        got = [None] * len(asks)

        def one(i):
            got[i] = asks[i]()
        threads = [threading.Thread(target=one, args=(i,)) for i in range(len(asks))]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        return got

    def hold(self):
        write(os.path.join(self.home, "hold"), "")

    def release(self, once=None):
        """Lets the held scripts end, half a second after `once` is true; then waits until the last one has."""
        if once:
            wait_for(once)
        time.sleep(0.5)
        os.remove(os.path.join(self.home, "hold"))
        wait_for(lambda: not any(runs(entry["pid"]) for entry in self.log()[-2:]))
        time.sleep(0.3)  # and until the helper has seen it

    def warm(self):
        """A ticket whose yes is held, whatever the time that took: for a world whose requests are short."""
        good = self.ticket()
        if not os.path.exists(os.path.join(self.widgets, "warm")):
            self.script("warm", body="print('{\"warm\": 1}')\n")
        wait_for(lambda: self.figures(good, "warm").json == {"warm": 1}, 30)
        return good

    def log(self):
        return [json.loads(line) for line in read(os.path.join(self.home, "log")).splitlines()]

    def asked(self):
        return read(os.path.join(self.home, "asked")).splitlines()

    def sign_in_is(self, mode):
        write(os.path.join(self.home, "mode"), mode)

    def untouched(self):
        """No sign-in taken, Ergana not called, no script started."""
        return (self.asked(), self.ergana.calls, self.log()) == ([], [], [])

    def did(self):
        return "%d sign-ins, %d calls, %d scripts" % (len(self.asked()), len(self.ergana.calls), len(self.log()))

    def stop(self):
        if self.process and self.process.poll() is None:
            self.process.terminate()
            self.process.wait(10)


class Answer:
    """What came back until the connection closed."""

    def __init__(self, s):
        started, raw = time.monotonic(), b""
        while True:
            try:
                chunk = s.recv(65536)
            except ConnectionResetError:
                break
            if not chunk:
                break
            raw += chunk
        self.seconds, self.raw = time.monotonic() - started, raw
        head, _, self.body = raw.partition(b"\r\n\r\n")
        lines = head.decode("latin-1").split("\r\n")
        self.status = int(lines[0].split(" ")[1]) if raw else None
        self.headers = {}
        for line in lines[1:]:
            name, _, value = line.partition(": ")
            self.headers[name.lower()] = value if name.lower() not in self.headers else "twice"
        try:
            self.json = json.loads(self.body.decode())
        except ValueError:
            self.json = None

    def is_(self, status, code):
        return self.status == status and self.json == {"error": code}

    def __repr__(self):
        return "%s %s in %.1f s" % (self.status, self.body[:200], self.seconds)


FIELDS = [("view", "columns"), ("zone", "Europe/Paris"), ("first", "2026-12-16"), ("last", "2026-12-17"),
          ("until", "2026-12-17T10:00:00+01:00"), ("running", "true"),
          ("columns", "2026-12-16T00:00:00+01:00/2026-12-17T00:00:00+01:00"),
          ("columns", "2026-12-17T00:00:00+01:00/2026-12-17T10:00:00+01:00")]


def query(add=(), **change):
    """The page's query (URLSearchParams), each changed name with its value, its list of values, or None: left out."""
    fields = [(k, v) for k, v in FIELDS if k not in change]
    for k, v in change.items():
        fields += [(k, one) for one in ([] if v is None else v if isinstance(v, list) else [v])]
    return urllib.parse.urlencode(fields + list(add))


def counting(got):
    return got.status == 200 and got.json == {"machine": MACHINE, "counting": {}}


def shows(got, workspace):
    """The script's own answer: a request whose time is over, or whose ticket could not be checked, is a 200 too."""
    return got.status == 200 and isinstance(got.json, dict) and got.json.get("label") == "FIGURES of " + workspace


# ---- the risky part first (sections 3 and 5): whose page, whose ticket, whose script

@group
def page():
    w = World("page")
    w.script("cpu")
    w.start()
    good = w.ticket()
    got = w.figures(good)
    check("Ergana's page, with the person's ticket, gets the script's answer",
          got.status == 200 and got.json.get("label") == "FIGURES of acme", got)
    scripts = len(w.log())
    host = "127.0.0.1:%d" % w.port
    for name, value in {"none": None, "a name resolved to this computer": "evil.example:%d" % w.port,
                        "localhost": "localhost:%d" % w.port, "another port": "127.0.0.1:80", "no port": "127.0.0.1",
                        "a longer one": host + "0", "two": [host, "evil.example"]}.items():
        for target in ("/hello", "/widgets/cpu?" + query()):
            got = w.ask(target, good, Host=value)
            check("Host, %s: 421 on %s" % (name, target[:8]), got.is_(421, "host_refused"), got)
    origin = w.ergana.origin
    for name, value in {"none": None, "another site": "https://evil.example", "null": "null", "empty": "",
                        "a prefix of ours": origin[:-1], "ours and more": origin + ".evil.example",
                        "ours, then a path": origin + "/", "another case": origin.replace("http", "HTTP"),
                        "ours and another": [origin, "https://evil.example"],
                        "another and ours": ["https://evil.example", origin]}.items():
        for target in ("/hello", "/widgets/cpu?" + query()):
            got = w.ask(target, good, Origin=value)
            check("Origin, %s: 403 on %s" % (name, target[:8]), got.is_(403, "origin_refused"), got)
            check("Origin, %s: the answer can be read by Ergana's page only, on %s" % (name, target[:8]),
                  got.headers.get("access-control-allow-origin") == origin, got.headers)
    got = w.ask("/hello", Host="evil.example", Origin="https://evil.example")
    check("the Host is looked at before the Origin", got.is_(421, "host_refused"), got)
    check("no script ran for another page", len(w.log()) == scripts, w.did())
    check("no sign-in and no call for another page", len(w.asked()) == len(w.ergana.calls) == 1, w.did())


@group
def ticket():
    w = World("ticket")
    w.script("cpu")
    w.start()
    body = w.claims()
    good = sign(body)
    head, payload, mac = good.split(".")
    for name, value in {
        "none": None, "another scheme": "Basic " + good, "no ticket after Bearer": "Bearer ", "a bare ticket": good,
        "two parts": "Bearer w1." + payload, "four parts": "Bearer %s.x" % good, "another version": "Bearer w2.%s.%s" % (payload, mac),
        "an empty mac": "Bearer w1.%s." % payload, "not ASCII": "Bearer w1.%s.\xe9%s" % (payload, mac),
        "over 2048 characters": "Bearer w1.%s.%s" % (payload, "a" * 2048), "two tickets": ["Bearer " + good, "Bearer " + good],
        "a payload that is no base64": "Bearer w1.%s=.%s" % (payload, mac),
        "a payload that is no JSON": "Bearer " + sign(b"nothing"), "a payload that is a list": "Bearer " + sign([1]),
        "a payload with a name missing": "Bearer " + sign({k: v for k, v in body.items() if k != "t"}),
        "a payload with one more name": "Bearer " + sign(dict(body, x=1)),
        "an expiry that is no number": "Bearer " + sign(dict(body, e="9999999999")),
        "an expiry that is true": "Bearer " + sign(dict(body, e=True)),
        "a person that is no text": "Bearer " + sign(dict(body, u=1)),
        "expired": "Bearer " + w.ticket(e=int(time.time()) - 1), "expiring now": "Bearer " + w.ticket(e=int(time.time())),
        "another helper's run": "Bearer " + w.ticket(h="another-run-of-a-helper"),
        "a slug with a path": "Bearer " + w.ticket(s="../acme"), "a slug that is an option": "Bearer " + w.ticket(s="--acme"),
        "a slug and a new line": "Bearer " + w.ticket(s="acme\n"), "a short slug": "Bearer " + w.ticket(s="ac"),
        "another port's": "Bearer " + w.ticket(p=w.port + 1), "a port that is text": "Bearer " + w.ticket(p=str(w.port)),
        "a port that is true": "Bearer " + w.ticket(p=True), "the old port's, named": "Bearer " + w.ticket(p=LEGACY_PORT),
        "the old port's, which names none": "Bearer " + sign({k: v for k, v in body.items() if k != "p"}),
    }.items():
        got = w.ask("/widgets/cpu?" + query(), Authorization=value)
        check("ticket, %s: 403" % name, got.is_(403, "ticket_refused"), got)
    check("no sign-in, no call and no script for any of them", w.untouched(), w.did())

    for name, value in {"another person's": w.ticket(u="person-two"), "another workspace's": w.ticket(t="workspace-other"),
                        "signed by another key": w.ticket(key=b"someone's"), "a changed slug": "w1.%s.%s" % (
                            b64(json.dumps(dict(body, s="other"), separators=(",", ":")).encode()), mac)}.items():
        calls = len(w.ergana.calls)
        got = w.figures(value)
        check("ticket, %s: Ergana says no, 403" % name, got.is_(403, "ticket_refused"), got)
        check("ticket, %s: Ergana was asked once" % name, len(w.ergana.calls) == calls + 1, w.did())
        w.figures(value)
        check("ticket, %s: a no is not kept" % name, len(w.ergana.calls) == calls + 2, w.did())
    check("and no script ran", w.log() == [], w.did())

    asked, calls = len(w.asked()), len(w.ergana.calls)
    got = w.figures(good)
    check("the person's own: the script's answer", got.status == 200 and "label" in (got.json or {}), got)
    check("with one sign-in for the ticket's workspace, of 6 seconds", w.asked()[asked:] == ["header acme 6"], w.asked()[asked:])
    method, path, headers, sent = w.ergana.calls[-1]
    check("and one check: the ticket, the run id and the port it listens on, nothing else", len(w.ergana.calls) == calls + 1 and
          (method, path, sent) == ("POST", "/v1/dashboard/own/ticket/check", {"ticket": good, "helper": w.run, "port": w.port}),
          (path, list(sent)))
    check("carrying that sign-in", headers.get("Authorization") == "Bearer " + TOKEN, sorted(headers))
    given = json.loads(w.log()[-1]["given"])
    check("the workspace is the ticket's", given["workspace"] == "acme", given)


@group
def expiry():
    w = World("expiry")
    w.script("cpu")
    w.start()
    short = w.ticket(e=int(time.time()) + 3)
    first, second = w.figures(short), w.figures(short)
    check("a yes is kept: the second request asks nobody", (first.status, second.status, w.did())
          == (200, 200, "1 sign-ins, 1 calls, 2 scripts"), (first, second, w.did()))
    w.figures()
    check("for that exact ticket only", w.did() == "2 sign-ins, 2 calls, 3 scripts", w.did())
    time.sleep(3.2)
    got = w.figures(short)
    check("and never past its expiry", got.is_(403, "ticket_refused") and len(w.log()) == 3, (got, w.did()))

    # Ergana's yes that comes after the expiry is no yes.
    w.ergana.how = lambda h, asked: (time.sleep(1.8), h.reply(200, {"person": "p", "workspace": "w", "helper": asked["helper"]}))
    got = w.figures(w.ticket(e=int(time.time()) + 1))
    check("a yes that comes after the expiry is refused", got.is_(403, "ticket_refused") and len(w.log()) == 3, (got, w.did()))
    w.ergana.how = None

    old = w.ticket()
    w.figures(old)
    asked = w.did()
    run = w.run
    w.stop()
    w.start()
    got = w.figures(old)
    check("a restart draws a new run id and drops every yes", w.run != run and got.is_(403, "ticket_refused"), got)
    check("without asking anyone", w.did() == asked, (asked, w.did()))
    check("a run id is 16 to 64 characters of A-Za-z0-9_-", re.fullmatch("[A-Za-z0-9_-]{16,64}", w.run), w.run)


@group
def script_file():
    w = World("files")
    w.script("cpu")
    w.start()
    ergana, cpu = os.path.join(w.home, ".ergana"), os.path.join(w.widgets, "cpu")
    path = os.path.join(cpu, "read.py")
    good = w.ticket()
    got = w.figures(good)
    check("a script that is the person's alone runs", got.status == 200 and len(w.log()) == 1, got)

    def refused(name, problem, do, undo):
        do()
        got = w.figures(good)
        check("%s: 500 script_refused, %s" % (name, problem),
              got.status == 500 and got.json == {"error": "script_refused", "problem": problem}, got)
        got = w.figures("w1.x.y")
        check("%s: nothing is said of it without a ticket" % name, got.is_(403, "ticket_refused"), got)
        undo()

    def linked(at):
        return (lambda: (os.rename(at, at + ".real"), os.symlink(at + ".real", at)),
                lambda: (os.remove(at), os.rename(at + ".real", at)))

    for at in (ergana, w.widgets, cpu, path):
        refused("a link at " + os.path.relpath(at, w.home), "symlink", *linked(at))
        mode = os.stat(at).st_mode & 0o777
        for bit, who in ((0o020, "the group"), (0o002, "others")):
            refused("%s writable by %s" % (os.path.relpath(at, w.home), who), "writable",
                    lambda: os.chmod(at, mode | bit), lambda: os.chmod(at, mode))
    refused("no read.py", "missing", lambda: os.rename(path, path + ".away"), lambda: os.rename(path + ".away", path))
    refused("read.py is a folder", "not_a_file", lambda: (os.rename(path, path + ".away"), os.mkdir(path, 0o700)),
            lambda: (os.rmdir(path), os.rename(path + ".away", path)))
    refused("read.py is a pipe", "not_a_file", lambda: (os.rename(path, path + ".away"), os.mkfifo(path, 0o600)),
            lambda: (os.remove(path), os.rename(path + ".away", path)))
    check("none of them ran", len(w.log()) == 1, w.did())

    # Another person's file: this test owns all its files, so the rule is read with another uid (as root, for real).
    helper = module()
    mine, os.getuid = os.getuid, lambda: 12345
    try:
        problem = helper.file_problem(w.widgets, "cpu")
    finally:
        os.getuid = mine
    check("a script that is another person's: owner", problem == "owner", problem)
    if os.getuid() == 0:
        refused("another person's read.py", "owner", lambda: os.chown(path, 12345, -1), lambda: os.chown(path, 0, -1))

    # Looked at again when a script is about to start: 4 runs hold the places, the file changes, the 5th waits its turn.
    w = World("files-again")
    w.script("cpu", "time.sleep(1.2)")
    last = w.script("last")
    w.start()
    good = w.ticket()
    w.figures(good, first="2026-12-01")
    asks = [lambda d=d: w.figures(good, first="2026-12-%02d" % d) for d in range(2, 6)]
    held = threading.Thread(target=lambda: w.together(*asks))
    held.start()
    wait_for(lambda: len(w.log()) == 5)
    late = []
    waits = threading.Thread(target=lambda: late.append(w.figures(good, "last")))
    waits.start()
    time.sleep(0.3)
    os.chmod(last, 0o622)
    waits.join()
    held.join()
    check("a script changed while it waited its turn does not start",
          late[0].json == {"error": "script_refused", "problem": "writable"} and len(w.log()) == 5, (late, w.did()))


# ---- section 5, step 4: the check of a ticket, every way it ends

@group
def ticket_check():
    w = World("check", answer=2.5, sign_in=1.5)
    w.script("cpu")
    w.start()
    w.ergana.delay = 0.4
    same = w.ticket()
    got = w.together(*[lambda: w.figures(same)] * 6)
    check("six requests at once with one ticket: one sign-in, one check, one script, six answers",
          [g.status for g in got] == [200] * 6 and w.did() == "1 sign-ins, 1 calls, 1 scripts", (got, w.did()))
    w.ergana.delay = 0
    scripts = len(w.log())
    elsewhere = Ergana()

    def says(status, body=None, **headers):
        return lambda h, asked: h.reply(status, {} if body is None else body, **headers)
    refuse = lambda g: g.is_(403, "ticket_refused")
    right = {"expires_at": "x", "person": "p", "workspace": "w", "helper": w.run}
    for name, how, expected in (
        ("401", says(401), refuse), ("403", says(403), refuse), ("404", says(404), refuse),
        ("a yes for another run", says(200, dict(right, helper="another")), refuse),
        ("a yes without a person", says(200, {k: v for k, v in right.items() if k != "person"}), refuse),
        ("a yes without a workspace", says(200, dict(right, workspace="")), refuse),
        ("a yes that is no JSON", says(200, b"yes"), refuse),
        ("503", says(503), counting), ("500", says(500), counting), ("429", says(429), counting),
        ("400", says(400), counting), ("204", says(204, b""), counting),
        ("a redirect", says(302, Location=elsewhere.origin + "/v1/dashboard/own/ticket/check"), counting),
        ("a redirect that keeps the request", says(307, Location=elsewhere.origin + "/"), counting),
        ("a redirect to itself", says(301, Location="/v1/dashboard/own/ticket/check"), counting),
        ("a connection cut", lambda h, asked: h.connection.close(), counting),
    ):
        w.ergana.how = how
        calls, value = len(w.ergana.calls), w.ticket()
        got = w.figures(value)
        check("the check answers %s: %s" % (name, "403" if expected is refuse else "counting"), expected(got), got)
        check("the check answers %s: at once" % name, got.seconds < 2, got)
        w.figures(value)
        check("the check answers %s: asked again" % name, len(w.ergana.calls) == calls + 2, len(w.ergana.calls) - calls)
    check("no redirect was followed: the sign-in went nowhere else", elsewhere.calls == [], elsewhere.calls)
    w.ergana.how = None
    w.ergana.delay = 4
    got = w.figures()
    check("no answer in time: counting, within the time of a request", counting(got) and 2 < got.seconds < 3, got)
    w.ergana.delay = 0

    def drip(h, asked):
        h.send_response(200)
        h.send_header("Content-Length", "100")
        h.end_headers()
        for _ in range(40):
            h.wfile.write(b" ")
            time.sleep(0.1)
    w.ergana.how = drip
    got = w.figures()
    check("an answer that never ends: counting too", counting(got) and got.seconds < 3, got)
    w.ergana.how = None

    calls = len(w.ergana.calls)
    for mode in ("fails", "empty"):
        w.sign_in_is(mode)
        got = w.figures()
        check("a sign-in that %s: 401" % mode, got.is_(401, "not_signed_in"), got)
    w.sign_in_is("slow")
    got = w.figures()
    check("a sign-in still running at its time: counting", counting(got) and 1.3 < got.seconds < 2.4, got)
    check("and it is stopped", wait_for(lambda: os.path.exists(os.path.join(w.home, "stopped"))), "")
    w.sign_in_is("renewing")
    got = w.figures()
    check("a sign-in being renewed is never killed: it stores its new token",
          counting(got) and wait_for(lambda: os.path.exists(os.path.join(w.home, "stored"))), got)
    w.sign_in_is("locked")
    got = w.figures()
    waits = int(read(os.path.join(w.home, "security")))
    gone = wait_for(lambda: not runs(waits), 2)
    check("a sign-in that waits for the Keychain is stopped with the `security` it started", counting(got) and gone, got)
    if not gone:
        os.kill(waits, signal.SIGKILL)
    check("Ergana was not called without a sign-in", len(w.ergana.calls) == calls, w.did())
    check("and no script ran in all this", len(w.log()) == scripts, w.did())
    w.sign_in_is("")
    check("then the same helper answers again", w.figures().status == 200, w.did())


def most_at_once(spans):
    """The most of them that ran at the same time: (when, +1 as one began or -1 as one ended)."""
    now = most = 0
    for _, change in sorted(spans):
        now += change
        most = max(most, now)
    return most


@group
def asks_at_once():
    """A forged ticket costs its sender nothing and this computer a sign-in, then a call: at most 4 at once."""
    def spans(w):
        return [(float(l.split()[0]), int(l.split()[1])) for l in read(os.path.join(w.home, "spans")).splitlines()]

    def asks(w, value, name="cpu"):
        return ("GET /widgets/%s?%s HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nOrigin: %s\r\nAuthorization: Bearer %s\r\n\r\n"
                % (name, query(), w.port, w.ergana.origin, value)).encode()

    def send(w, value):
        s = socket.create_connection(("127.0.0.1", w.port), timeout=15)
        s.sendall(asks(w, value))
        return s
    w = World("asks", answer=15, sign_in=14)
    w.script("cpu")
    w.start()
    w.sign_in_is("busy")
    calls = []

    def slowly(h, asked):
        calls.append((time.time(), 1))
        time.sleep(0.3)
        calls.append((time.time(), -1))
        h.as_the_server(asked)
    w.ergana.how = slowly
    slugs = ["acme%02d" % i for i in range(12)]
    got = []
    threads = [threading.Thread(target=lambda v=w.ticket(s=slug): got.append(w.figures(v))) for slug in slugs]
    for t in threads:
        t.start()
        time.sleep(0.03)
    for t in threads:
        t.join()
    most = most_at_once(spans(w) + calls)
    check("twelve tickets at once: at most 4 sign-ins and calls at the same time", most == 4, most)
    check("and all of them get their figures, each in its turn",
          len(got) == 12 and all(any(shows(g, slug) for g in got) for slug in slugs), got)
    order = [line.split()[1] for line in w.asked()]
    check("in the order of arrival", len(order) == 12 and all(abs(i - slugs.index(s)) < 4 for i, s in enumerate(order)), order)

    # Four hold their place; ten come and leave at once; one stays.
    w.ergana.how = None
    w.sign_in_is("held")
    before, calls = len(w.asked()), len(w.ergana.calls)
    holding = [send(w, w.ticket()) for _ in range(4)]
    wait_for(lambda: len(w.asked()) == before + 4)
    for _ in range(10):
        send(w, w.ticket()).close()
    stays = send(w, w.ticket(s="stays"))
    time.sleep(1)
    check("the fifth waits its turn", len(w.asked()) == before + 4, w.asked()[before:])
    write(os.path.join(w.home, "go"), "")
    # How long each took from here tells why one has no figures (#292): at its time, or at once, its check having failed.
    got = Answer(stays)
    check("a page that stayed gets its figures", shows(got, "stays"), (got, w.did()))
    got = [Answer(s) for s in holding]
    check("and so do the four", all(shows(g, "acme") for g in got), (got, w.did()))
    time.sleep(0.5)
    check("a check nobody waits for any more is not started", [l.split()[1] for l in w.asked()[before + 4:]] == ["stays"]
          and len(w.ergana.calls) == calls + 5, (w.asked()[before:], w.did()))

    # One under way, whose page leaves.
    os.remove(os.path.join(w.home, "go"))
    before, calls, scripts, done = len(w.asked()), len(w.ergana.calls), len(w.log()), len(spans(w))
    left = send(w, w.ticket())
    wait_for(lambda: len(w.asked()) == before + 1)
    left.close()
    time.sleep(0.2)
    write(os.path.join(w.home, "go"), "")
    wait_for(lambda: len(spans(w)) == done + 2)
    time.sleep(1)
    check("a sign-in under way when its page leaves ends by itself, and nothing starts after it",
          spans(w)[-1][1] == -1 and len(w.ergana.calls) == calls and len(w.log()) == scripts, (spans(w)[done:], w.did()))
    got = w.together(*[lambda v=w.ticket(): w.figures(v) for _ in range(5)])
    check("its place is free again", all(shows(g, "acme") for g in got), (got, w.did()))

    # Its eight seconds go on while it waits.
    w = World("asks-late", answer=1.2, sign_in=14)
    w.script("cpu")
    w.start()
    w.sign_in_is("held")
    holding = [send(w, w.ticket()) for _ in range(4)]
    wait_for(lambda: len(w.asked()) == 4)
    got = w.figures(w.ticket())
    check("one still waiting its turn at its time: counting", counting(got) and 0.9 < got.seconds < 2, got)
    write(os.path.join(w.home, "go"), "")
    time.sleep(1)
    check("and it is not started later", len(w.asked()) == 4 and w.ergana.calls == [], w.did())
    for s in holding:
        s.close()


@group
def real_sign_in():
    w = World("real-sign-in", real=True)
    w.script("cpu")
    host = w.ergana.origin.split("//")[1].replace(":", "_")
    secret = {"access": TOKEN, "refresh": "R", "expires_at": int(time.time()) + 3600, "origin": w.ergana.origin}
    write(os.path.join(w.home, ".config", "ergana", host, "acme"), json.dumps(secret))
    w.start()
    got = w.figures()
    check("with the plugin's own ergana-auth.py: the script's answer", got.status == 200 and "label" in got.json, got)
    check("and the person's sign-in to the ticket's workspace", w.ergana.calls[0][2]["Authorization"] == "Bearer " + TOKEN,
          len(w.ergana.calls))
    got = w.figures(w.ticket(s="other"))
    check("a workspace this computer is not signed in to: 401", got.is_(401, "not_signed_in"), got)


# ---- sections 2 and 4: the routes, the query, the browser

@group
def routes():
    w = World("routes")
    w.script("cpu")
    w.start()
    good, origin = w.ticket(), w.ergana.origin

    def has(got, code, body=True):
        h = got.headers
        return (h.get("access-control-allow-origin"), h.get("vary"), h.get("connection")) == (origin, "Origin", "close") \
            and not any(k in h for k in ("access-control-allow-private-network", "access-control-allow-credentials")) \
            and (not body or (h.get("content-type"), h.get("cache-control"), h.get("content-length"))
                 == ("application/json; charset=utf-8", "no-store", str(len(got.body))))
    got = w.ask("/hello")
    check("/hello: the run id and the computer's name, nothing else",
          got.status == 200 and got.json == {"run": w.run, "machine": MACHINE}, got)
    check("/hello: its headers", has(got, 200), got.headers)
    got = w.figures(good)
    check("a script's answer: its headers", has(got, 200), got.headers)
    log = len(w.log())

    for method, target in (("GET", "/"), ("GET", "/widgets"), ("GET", "/widgets/"), ("GET", "/widgets/cpu/"),
                           ("GET", "/widgets/cpu/read.py"), ("GET", "/hello/"), ("GET", "//hello"), ("GET", "/Hello"),
                           ("GET", "http://127.0.0.1:%d/hello" % w.port), ("POST", "/hello"), ("POST", "/widgets/cpu"),
                           ("HEAD", "/hello"), ("PUT", "/widgets/cpu"), ("DELETE", "/widgets/cpu"), ("get", "/hello"),
                           ("OPTIONS", "/"), ("OPTIONS", "*"), ("OPTIONS", "/widgets/"), ("OPTIONS", "/widgets/a/b")):
        got = w.ask(target, good, method=method)
        check("%s %s: 404 not_found" % (method, target), got.status == 404 and has(got, 404, method != "HEAD")
              and (method == "HEAD" or got.is_(404, "not_found")), (got, got.headers))
        for code, error, headers in ((403, "origin_refused", {"Origin": "https://evil.example"}),
                                     (421, "host_refused", {"Host": "evil.example"})):
            got = w.ask(target, good, method=method, **headers)
            check("%s %s: %s first" % (method, target, error), got.status == code and has(got, code, method != "HEAD"), got)
    got = w.raw(("POST /hello HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nOrigin: %s\r\nContent-Length: 999999\r\n\r\nGET /hello"
                 % (w.port, origin)).encode())
    check("a body is not waited for", got.is_(404, "not_found") and got.seconds < 1, got)
    two = ("GET /hello HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nOrigin: %s\r\n\r\n" % (w.port, origin)).encode() * 2
    got = w.raw(two)
    check("one request per connection", got.raw.count(b"HTTP/1.1 ") == 1, got.raw)

    preflight = {"access-control-allow-origin": origin, "access-control-allow-methods": "GET",
                 "access-control-allow-headers": "Authorization", "access-control-max-age": "600", "vary": "Origin",
                 "connection": "close"}
    for target in ("/hello", "/widgets/cpu?" + query(), "/widgets/nothing-here", "/widgets/NO%20SLUG"):
        got = w.ask(target, method="OPTIONS", Access_Control_Request_Method="GET")
        check("OPTIONS %s: 204, these headers and no body" % target[:20],
              (got.status, got.headers, got.body) == (204, preflight, b""), (got, got.headers))
        for code, error, headers in ((403, "origin_refused", {"Origin": "https://evil.example"}), (403, "origin_refused", {"Origin": None}),
                                     (421, "host_refused", {"Host": "evil.example"})):
            got = w.ask(target, method="OPTIONS", **headers)
            check("OPTIONS %s from elsewhere: %s, and nothing is allowed" % (target[:20], error), got.is_(code, error) and has(got, code)
                  and not any(k in got.headers for k in ("access-control-allow-methods", "access-control-allow-headers")), got.headers)

    write(os.path.join(w.widgets, "a-file"), "")
    os.makedirs(os.path.join(w.widgets, "Upper"), mode=0o700)
    for name in ("nothing-here", "a-file", "Upper", "..", "%2e%2e", "c%70u", "cpu%2Fread.py", "-cpu", "cpu-", "c", "a" * 41, "cpu%00"):
        got = w.ask("/widgets/%s?nonsense" % name)
        check("/widgets/%s: 404 unknown_read, before the query and the ticket" % name[:12], got.is_(404, "unknown_read") and has(got, 404), got)
    check("no script ran for any of them", len(w.log()) == log, w.did())

    # A request that cannot be parsed, a slow one, a long one.
    host = "Host: 127.0.0.1:%d\r\nOrigin: %s\r\n" % (w.port, origin)
    for name, text in {"no version": "GET /hello\r\n" + host, "HTTP/1.0": "GET /hello HTTP/1.0\r\n" + host,
                       "HTTP/2": "PRI * HTTP/2.0\r\n", "two spaces": "GET  /hello HTTP/1.1\r\n" + host,
                       "a header without a colon": "GET /hello HTTP/1.1\r\n" + host + "nothing\r\n",
                       "a space before the colon": "GET /hello HTTP/1.1\r\n" + host + "X : y\r\n",
                       "a folded header": "GET /hello HTTP/1.1\r\n" + host + " more\r\n",
                       "a bare line feed": "GET /hello HTTP/1.1\r\n" + host + "X: a\nb\r\n",
                       "an empty first line": "\r\nGET /hello HTTP/1.1\r\n" + host}.items():
        got = w.raw((text + "\r\n").encode())
        check("%s: 400 bad_request" % name, got.is_(400, "bad_request") and has(got, 400), got)
    long = "x" * 16384
    for name, text in {"a request line over 16 KiB": "GET /hello?%s HTTP/1.1\r\n%s\r\n" % (long, host),
                       "a request line that does not end": "GET /hello?" + long + "x" * 100,
                       "a header block over 16 KiB": "GET /hello HTTP/1.1\r\n%sX: %s\r\n\r\n" % (host, long),
                       "a header block that does not end": "GET /hello HTTP/1.1\r\n%sX: %s" % (host, long + "x" * 100)}.items():
        got = w.raw(text.encode())
        check("%s: 431 headers_too_large" % name, got.is_(431, "headers_too_large") and has(got, 431), got)
    got = w.raw(("GET /hello HTTP/1.1\r\n%sX: %s\r\n\r\n" % (host, "x" * (16384 - len(host) - 10))).encode())
    check("a header block just under 16 KiB passes", got.status == 200, got)

    def slow(data, every):
        with socket.create_connection(("127.0.0.1", w.port), timeout=10) as s:
            started = time.monotonic()
            s.settimeout(0.1)
            while time.monotonic() - started < 5:
                try:
                    s.sendall(data if not every else b"a")
                    data = b""
                    if s.recv(1000) == b"":
                        return time.monotonic() - started, True
                    return time.monotonic() - started, False
                except socket.timeout:
                    continue
                except OSError:
                    return time.monotonic() - started, True
            return 99, False
    for name, args in {"nothing sent": (b"", False), "half a request": (b"GET /hello HTTP/1.1\r\nHost:", False),
                       "a byte at a time": (b"", True)}.items():
        seconds, closed = slow(*args)
        check("%s: closed at its time (0.6 s here), with no answer" % name, closed and 0.5 < seconds < 1.5, (seconds, closed))
    check("and another request is answered meanwhile", w.ask("/hello").status == 200)


@group
def questions():
    w = World("query")
    w.script("cpu")
    w.start()
    good = w.ticket()
    day, half = "2026-12-17T00:00:00", "2026-12-17T12:00:00"
    many = ["2026-12-17T%02d:%02d:00Z/2026-12-17T%02d:%02d:30Z" % (m // 60, m % 60, m // 60, m % 60) for m in range(63)]
    has_zones = os.path.exists("/usr/share/zoneinfo/UTC")
    bad = {
        "no view": {"view": None}, "another view": {"view": "flow"}, "an empty view": {"view": ""},
        "two views": {"view": ["columns", "shares"]}, "the same view twice": {"view": ["columns", "columns"]},
        "no zone": {"zone": None}, "a zone that is a path": {"zone": "../../etc/passwd"}, "an absolute zone": {"zone": "/etc/passwd"},
        "a zone with a space": {"zone": "Europe/Paris "}, "a zone and a new line": {"zone": "Europe/Paris\n"}, "a long zone": {"zone": "a" * 65},
        "no first": {"first": None}, "a first that does not exist": {"first": "2026-02-30"}, "a short first": {"first": "2026-12-1"},
        "a first with digits of another script": {"first": "\u0662026-12-16"}, "a first with a time": {"first": "2026-12-16T00:00:00"},
        "no last": {"last": None}, "a last before the first": {"last": "2026-12-15"},
        "no until": {"until": None}, "an until with no offset": {"until": day}, "an until with a short offset": {"until": day + "+0100"},
        "an until with a space": {"until": "2026-12-17 00:00:00Z"}, "an until at 24:00": {"until": "2026-12-17T24:00:00Z"},
        "an until with 7 digits": {"until": day + ".1234567Z"}, "an until with no digit": {"until": day + ".Z"},
        "an until with a wrong offset": {"until": day + "+24:00"}, "an until and a new line": {"until": day + "Z\n"},
        "no running": {"running": None}, "another running": {"running": "True"}, "running as 1": {"running": "1"},
        "no column": {"columns": None}, "63 columns": {"columns": many}, "a column with no end": {"columns": day + "Z"},
        "a column with two ends": {"columns": "%sZ/%sZ/%sZ" % (day, half, half)}, "a column that ends at its start": {"columns": "%sZ/%sZ" % (day, day)},
        "a column that ends before its start, by its offset": {"columns": "%sZ/2026-12-17T00:30:00+01:00" % day},
        "a column that starts before the last one's end": {"columns": ["%sZ/%sZ" % (day, half), "2026-12-17T11:59:59Z/2026-12-18T00:00:00Z"]},
        "an unknown name": {"add": [("figures", "1")]}, "the workspace": {"add": [("workspace", "other")]}, "a read": {"add": [("read", "cpu")]},
    }
    if has_zones:
        bad.update({"a zone that does not exist": {"zone": "Europe/Nowhere"}, "a zone that is a folder": {"zone": "Europe"}})
    for name, change in bad.items():
        got = w.figures(good, **change)
        check("%s: 400 bad_query" % name, got.is_(400, "bad_query"), got)
    for name, text in {"a value that is no UTF-8": query(zone=None) + "&zone=%FF", "no query": "", "a name with no value": query() + "&figures",
                       "a plus that is a space": query(until=None) + "&until=2026-12-17T10:00:00+01:00"}.items():
        got = w.ask("/widgets/cpu?" + text, good)
        check("%s: 400 bad_query" % name, got.is_(400, "bad_query"), got)
    got = w.ask("/widgets/cpu?" + query(view="flow"))
    check("the query is read before the ticket", got.is_(400, "bad_query"), got)
    check("no sign-in, no call and no script for any of them", w.untouched(), w.did())

    for name, change in {
        "shares": {"view": "shares"}, "UTC": {"zone": "UTC"}, "a zone of three parts": {"zone": "America/Argentina/Buenos_Aires"},
        "a zone with a sign": {"zone": "Etc/GMT+5"}, "one day": {"first": "2026-12-17"}, "a period that ended": {"running": "false"},
        "a fraction and Z": {"until": day + ".123456Z"}, "one digit of a second": {"until": day + ".1-11:30"}, "62 columns": {"columns": many[:62]},
        "a gap between two columns": {"columns": ["%sZ/2026-12-17T01:00:00Z" % day, "%sZ/%s.5Z" % (half, half)]},
    }.items():
        got = w.figures(good, **change)
        check("%s: accepted" % name, got.status == 200 and "label" in (got.json or {}), got)
    got = w.figures(good, "cpu", until="2026-12-17T10:00:00.000100+01:00")
    entry = w.log()[-1]
    check("the script receives each value as it was sent", json.loads(entry["given"]) == {
        "read": "cpu", "view": "columns", "workspace": "acme", "zone": "Europe/Paris", "first": "2026-12-16", "last": "2026-12-17",
        "until": "2026-12-17T10:00:00.000100+01:00", "running": True,
        "columns": [{"start": c.split("/")[0], "end": c.split("/")[1]} for k, c in FIELDS if k == "columns"]}, entry["given"])


# ---- sections 6 and 7: how a script runs, for how long, and who gets its answer

@group
def run():
    w = World("run")
    path = w.script("cpu")
    os.remove(os.path.join(w.bin, "python3"))
    write(os.path.join(w.bin, "python3"), '#!/bin/sh\nenv >"$HOME/env"\necho "$@" >"$HOME/argv"\nexec "%s" "$@"\n'
          % os.path.realpath(sys.executable), 0o700)
    w.start()
    got = w.figures()
    entry = w.log()[0] if w.log() else {}
    check("it runs under the first python3 of PATH, isolated", read(os.path.join(w.home, "argv")) == "-I %s\n" % path
          and entry.get("isolated") == 1, (got, read(os.path.join(w.home, "argv"))))
    env = dict(l.split("=", 1) for l in read(os.path.join(w.home, "env")).splitlines())
    for of_the_shell in ("PWD", "OLDPWD", "SHLVL", "_", "__CF_USER_TEXT_ENCODING"):
        env.pop(of_the_shell, None)
    check("its environment holds PATH, HOME, LANG and TZ alone", env == {
        "PATH": w.env()["PATH"], "HOME": w.home, "LANG": "en_US.UTF-8", "TZ": "Europe/Paris"}, sorted(env))
    check("its folder is the read's", entry.get("cwd") == os.path.dirname(path), entry.get("cwd"))
    everything = json.dumps(entry) + read(os.path.join(w.home, "env"))
    check("it gets no ticket, no sign-in and no run id",
          not any(s in everything for s in [TOKEN, w.run, "never-for-a-script"] + tickets), "")

    good = w.ticket()
    big = "x" * (1024 * 1024)
    for name, body, expected in (
        ("an answer with space around it", "print(' \\n {\"a\": 1, \"b\": [1e2, null]} \\n\\n')", b' \n {"a": 1, "b": [1e2, null]} \n\n\n'),
        ("an answer of just 1 MiB", "import sys; sys.stdout.write('{\"a\": \"' + 'x' * (1024 * 1024 - 9) + '\"}')", b'{"a": "' + big[9:].encode() + b'"}'),
        ("an answer in UTF-8", "import sys; sys.stdout.buffer.write('{\"a\": \"\\u00e9\"}'.encode('utf-8'))", '{"a": "\u00e9"}'.encode()),
        ("an answer the page will refuse", "print('{}', end='')", b"{}"),
        ("words on standard error", "import sys; sys.stderr.write('FIGURES'); print('{}', end='')", b"{}"),
        ("a script that does not read its input", "import os; os.close(0); print('{}', end='')", b"{}"),
        ("nothing", "pass", None), ("no JSON", "print('FIGURES')", None), ("a list", "print('[{}]')", None),
        ("two objects", "print('{}{}')", None), ("an object, then words", "print('{} FIGURES')", None),
        ("NaN", "print('{\"a\": NaN}')", None), ("Infinity", "print('{\"a\": -Infinity}')", None),
        ("a trailing comma", "print('{\"a\": 1,}')", None), ("no UTF-8", "import sys; sys.stdout.buffer.write(b'{\"a\": \"\\xff\"}')", None),
        ("a byte order mark", "import sys; sys.stdout.buffer.write(b'\\xef\\xbb\\xbf{}')", None),
        ("over 1 MiB", "import sys; sys.stdout.write('{\"a\": \"' + 'x' * (1024 * 1024 - 8) + '\"}')", None),
        ("depth without end", "print('{\"a\":' + '[' * 200000 + ']' * 200000 + '}')", None),
        ("a good answer, then exit 1", "import sys; print('{}'); sys.exit(1)", None),
        ("a good answer, then a signal", "import os, sys; print('{}'); sys.stdout.flush(); os.kill(os.getpid(), 9)", None),
        ("an error", "raise ValueError('FIGURES')", None),
    ):
        w.script("one", body=body + "\n")
        got = w.figures(good, "one")
        if expected is None:
            check("%s: 502 script_failed, and not a word of it" % name, got.is_(502, "script_failed"), got)
        else:
            check("%s: passed on unchanged" % name, (got.status, got.body) == (200, expected), got)
    w.script("one", body="import sys\nwhile True: sys.stdout.write('x' * 65536)\n")
    got = w.figures(good, "one")
    check("an output without end: 502 at once", got.is_(502, "script_failed") and got.seconds < 5, got)
    w.script("one", "import subprocess; subprocess.Popen(['sleep', '77'])\nanswer['pid'] = os.getpid()")
    got = w.figures(good, "one", first="2026-12-01")  # another key: the one above is still being stopped
    check("a script that leaves a process behind is answered all the same", got.status == 200 and got.seconds < 5, got)
    check("and what it left is stopped", wait_for(lambda: not in_group(got.json["pid"])), in_group(got.json["pid"]))


def in_group(group_id):
    """The processes of a group that still run."""
    out = subprocess.run(["ps", "-A", "-o", "pid=,pgid=,stat="], capture_output=True, text=True).stdout
    rows = [line.split() for line in out.splitlines()]
    return [int(r[0]) for r in rows if len(r) == 3 and r[1] == str(group_id) and not r[2].startswith("Z")]


@group
def sharing():
    w = World("sharing", answer=14, sign_in=12)
    w.script("cpu", HELD)
    w.start()
    good = w.ticket()
    w.figures(good, first="2026-12-01")  # the ticket's yes is held from here on
    later = {"until": "2026-12-17T10:00:09+01:00", "columns": [FIELDS[6][1], "2026-12-17T00:00:00+01:00/2026-12-17T10:00:09+01:00"]}

    def held(started, *asks, calls=0):
        """What `asks` gave, all running until `started` more scripts run and `calls` more tickets were checked."""
        scripts, checks = len(w.log()) + started, len(w.ergana.calls) + calls
        w.hold()
        return w.together(*asks, lambda: w.release(lambda: len(w.log()) >= scripts and len(w.ergana.calls) >= checks))[:-1]
    before = len(w.log())
    got = held(1, lambda: w.figures(good), lambda: w.figures(good), lambda: w.figures(good, **later), lambda: w.figures(w.ticket(), **later), calls=1)
    check("a running period's requests share a run, whatever its end: one script, one answer for all",
          len(w.log()) == before + 1 and [g.status for g in got] == [200] * 4 and len({g.body for g in got}) == 1, (got, w.did()))
    before = len(w.log())
    ended = dict(running="false")
    got = held(2, lambda: w.figures(good, **ended), lambda: w.figures(good, **dict(later, **ended)), lambda: w.figures(good, **ended))
    check("a period that ended is its end too: one script each, at the same time",
          len(w.log()) == before + 2 and [g.status for g in got] == [200] * 3 and got[0].body == got[2].body != got[1].body, (got, w.did()))
    for name, change in {"view": {"view": "shares"}, "zone": {"zone": "UTC"}, "first": {"first": "2026-12-15"}, "last": {"last": "2026-12-18"},
                         "a column": {"columns": FIELDS[7][1]}}.items():
        before = len(w.log())
        got = held(2, lambda: w.figures(good), lambda: w.figures(good, **change))
        check("another %s is another run" % name, len(w.log()) == before + 2 and [g.status for g in got] == [200] * 2, (got, w.did()))
    before = len(w.log())
    w.figures(good)
    w.figures(good)
    check("an answer given to who waited for it is not kept", len(w.log()) == before + 2, w.did())

    w = World("kept", answer=0.8)
    w.script("cpu", HELD)
    w.start()
    good = w.warm()
    w.hold()
    got = w.figures(good)
    check("a script that takes longer: counting, at the latest at the request's time, with no share",
          counting(got) and 0.5 < got.seconds < 3, got)
    w.release()
    w.hold()
    got = w.figures(good)
    check("its answer is kept: the next request gets it, and starts nothing", got.status == 200 and "label" in got.json
          and len(w.log()) == 1, (got, w.did()))
    got = w.figures(good)
    check("once only: the one after starts another run", counting(got) and len(w.log()) == 2, (got, w.did()))
    w.release()

    w.script("cpu", HELD + "\nraise SystemExit(1)")
    w.hold()
    check("a failing one: counting first", counting(w.figures(good, first="2026-12-02")))
    w.release()
    got = w.figures(good, first="2026-12-02")
    check("then its script_failed, kept too", got.is_(502, "script_failed") and len(w.log()) == 3, (got, w.did()))

    w = World("dropped", answer=0.8, kept=0.5)
    w.script("cpu", HELD)
    w.start()
    good = w.warm()
    w.hold()
    w.figures(good)
    w.release()
    time.sleep(0.5)
    w.hold()
    got = w.figures(good)
    check("an answer is dropped after its minute (0.5 s here)", counting(got) and len(w.log()) == 2, (got, w.did()))
    w.release()

    # A request whose connection is closed no longer waits: the answer is kept for the next.
    w = World("gone")
    w.script("cpu", HELD)
    w.start()
    good = w.ticket()
    w.figures(good, first="2026-12-01")
    before = len(w.log())
    w.hold()
    with socket.create_connection(("127.0.0.1", w.port)) as s:
        s.sendall(("GET /widgets/cpu?%s HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nOrigin: %s\r\nAuthorization: Bearer %s\r\n\r\n"
                   % (query(), w.port, w.ergana.origin, good)).encode())
        wait_for(lambda: len(w.log()) == before + 1)
    w.release()
    w.hold()
    got = w.figures(good)
    check("a page that left does not take the answer with it", got.status == 200 and len(w.log()) == before + 1, (got, w.did()))
    w.release()


@group
def places():
    w = World("places", answer=1.0)
    w.script("cpu", HELD)  # until all is counted: on a slow Mac a script that ends by itself makes room for a fifth
    w.start()
    good = w.warm()
    w.hold()
    asks = [lambda d=d: w.figures(good, first="2026-12-%02d" % d) for d in range(1, 8)]
    got = []
    for ask in asks:
        threading.Thread(target=lambda a=ask: got.append(a())).start()
        time.sleep(0.05)
    wait_for(lambda: len(w.log()) >= 4)
    time.sleep(0.5)
    check("at most 4 scripts at once", len(w.log()) == 4, w.did())
    wait_for(lambda: len(got) == 7)
    check("the others are answered counting", all(counting(g) for g in got), got)
    got = w.figures(good, first="2026-12-06")
    check("a later request joins the run that waits its turn", counting(got) and len(w.log()) == 4, (got, w.did()))
    w.release()
    wait_for(lambda: len(w.log()) >= 7)
    time.sleep(0.3)
    order = [json.loads(e["given"])["first"][-2:] for e in w.log()]
    check("a run keeps its place after its requests were answered, in the order of arrival, and runs once",
          (sorted(order[:4]), sorted(order[4:])) == (["01", "02", "03", "04"], ["05", "06", "07"]), order)


@group
def sixty_seconds():
    w = World("sixty", run=1.2, kill=2, answer=3)  # two seconds to look at it stopped: ps alone may take a third of one
    stubborn = ("import signal, subprocess\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                "subprocess.Popen(['sleep', '88'])\ntime.sleep(30)")
    w.script("cpu", stubborn)
    w.start()
    good = w.warm()
    got = w.figures(good)
    pid = w.log()[0]["pid"]
    check("a script still running at 60 s (1.2 s here): script_failed", got.is_(502, "script_failed") and 1.0 < got.seconds < 2.4, got)
    got = w.figures(good)
    check("a request meanwhile shares its end, and starts nothing", got.is_(502, "script_failed") and len(w.log()) == 1, (got, w.did()))
    check("it counted as running until it ended", runs(pid), "")
    check("SIGTERM was not enough: SIGKILL, to all it started", wait_for(lambda: not in_group(pid)), in_group(pid))
    w.script("cpu", "import signal\nsignal.signal(signal.SIGTERM, lambda *a: (print('{}'), sys.stdout.flush(), os._exit(0)))\ntime.sleep(30)")
    got = w.figures(good)
    check("an answer written when it is stopped is no answer", got.is_(502, "script_failed"), got)
    w.script("cpu", "import signal, subprocess\nsubprocess.Popen([sys.executable, '-c', 'import signal, time; "
                    "signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(30)'])\ntime.sleep(30)")
    w.figures(good)
    pid = w.log()[-1]["pid"]
    check("what it started stops too, though it ignores SIGTERM and its parent is gone", wait_for(lambda: not in_group(pid)), in_group(pid))


# ---- section 1: where it listens, when it starts and stops

def session(w, pid, version="0.35.0", helper=None, **extra):
    return subprocess.run([sys.executable, "-I", helper or w.plugin(version), "session", str(pid)], env=w.env(**extra),
                          capture_output=True, timeout=20)


def held(w, name=MACHINE):
    try:
        return json.loads(read(os.path.join(w.folder, name + ".json")))
    except ValueError:
        return {}


def files(w):
    return sorted(os.listdir(w.folder)) if os.path.isdir(w.folder) else None


def stop_held(w, name=MACHINE):
    """Stops the helper a session started in this world."""
    pid = held(w, name).get("pid")
    if pid and runs(pid):
        os.kill(pid, signal.SIGTERM)
        wait_for(lambda: not runs(pid))


def claude():
    """A process that stands for a session's Claude."""
    return subprocess.Popen(["sleep", "300"])


def ended(*processes):
    for p in processes:
        if p.poll() is None:
            p.kill()
        p.wait()


@group
def listening():
    w = World("listening")
    w.start(answers=False)
    check("no installed read: it does not start", w.process.wait(5) == 0 and w.hello() is None, w.process.returncode)
    os.makedirs(os.path.join(w.widgets, "cpu"), mode=0o700)
    w.start(answers=False)
    check("a folder with no read.py: it does not start", w.process.wait(5) == 0, w.process.returncode)
    w.script("cpu")
    for origin in (None, "https://app.ergana.ai", "https://APP.ergana.ai:443", "http://evil.example", "nonsense"):
        p = subprocess.run([sys.executable, "-I", w.helper, "serve"], env=w.env(ERGANA_ORIGIN=origin), capture_output=True, timeout=10)
        check("in a test, never with the origin %s" % origin, p.returncode != 0 and p.stdout + p.stderr == b"", p)
    w.start()
    others = []
    for family, address in ((socket.AF_INET, "127.0.0.2"), (socket.AF_INET6, "::1"), (socket.AF_INET, own_address())):
        with socket.socket(family) as s:
            s.settimeout(2)
            try:
                if address:
                    s.connect((address, w.port))
                    others.append(address)
            except OSError:
                pass
    check("it listens on 127.0.0.1 and nowhere else", w.run and others == [], others)
    p = subprocess.run([sys.executable, "-I", w.helper, "serve"], env=w.env(), capture_output=True, text=True, timeout=10)
    check("a port that is taken: one line on standard error, and it does not start",
          p.returncode == 1 and p.stdout == "" and len(p.stderr.splitlines()) == 1 and str(w.port) in p.stderr, p)
    check("the one that held it goes on", w.hello() == w.run)
    # Many connections that say nothing: the next page's is served once they are closed, and the helper still rests.
    idle = [socket.create_connection(("127.0.0.1", w.port)) for _ in range(100)]
    started = time.monotonic()
    got = w.ask("/hello")
    check("a hundred silent connections hold it no longer than their time", got.status == 200 and time.monotonic() - started < 3, got)
    for s in idle:
        s.close()
    before = cpu_seconds(w.process.pid)
    time.sleep(2)
    used = cpu_seconds(w.process.pid) - before
    check("at rest it uses no processor time", used <= 0.02, used)


def own_address():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))
            address = s.getsockname()[0]
            return None if address.startswith("127.") else address
        except OSError:
            return None


def cpu_seconds(pid):
    out = subprocess.run(["ps", "-o", "time=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    stat = "/proc/%d/stat" % pid
    if os.path.exists(stat):  # ps counts whole seconds on Linux
        fields = read(stat).rsplit(")", 1)[1].split()
        return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")
    total = 0.0
    for part in out.split(":"):
        total = total * 60 + float(part)
    return total


@group
def sessions():
    claude = subprocess.Popen(["sleep", "300"])
    other = subprocess.Popen(["sleep", "300"])
    name = "%s.%d.session" % (MACHINE, claude.pid)
    w = World("sessions", tick=0.2, idle=1.0)
    try:
        session(w, claude.pid)
        check("a session on a computer with no installed read leaves nothing", files(w) is None and not w.hello(), files(w))
        w.script("cpu")
        session(w, claude.pid, ERGANA_ORIGIN=None)
        check("a test session with no test server: nothing either", files(w) is None and not w.hello(), files(w))
        started = time.monotonic()
        p = session(w, claude.pid)
        check("a session that finds the port free starts the helper, says nothing and does not wait for it",
              (p.returncode, p.stdout + p.stderr) == (0, b"") and time.monotonic() - started < 5, p)
        w.run = wait_for(w.hello)
        first = wait_for(lambda: held(w))
        check("the helper's file holds its process id, the plugin's version, the computer's name and its port",
              sorted(first) == ["names", "pid", "port", "version"] and first["port"] == w.port
              and first["names"] == [MACHINE] and first["version"] == "0.35.0" and runs(first["pid"]), first)
        check("the session's file is named by the computer and its Claude, and empty", name in files(w)
              and os.path.getsize(os.path.join(w.folder, name)) == 0, files(w))
        modes = [oct(os.stat(p).st_mode & 0o777) for p in [w.folder] + [os.path.join(w.folder, f) for f in files(w)]]
        check("the folder is 0700, its files 0600", modes == ["0o700", "0o600", "0o600"], modes)
        check("it is detached: a session of its own", subprocess.run(
            ["ps", "-o", "pgid=", "-p", str(first["pid"])], capture_output=True, text=True).stdout.strip() == str(first["pid"]), first)
        everything = "".join(read(os.path.join(w.folder, f)) for f in files(w))
        check("the run id is written nowhere", w.run and w.run not in everything, everything)

        session(w, claude.pid)
        check("a session of the same version leaves it", held(w) == first and w.hello() == w.run, held(w))
        session(w, claude.pid, "0.34.9")
        check("so does one of an older version", held(w) == first and w.hello() == w.run, held(w))
        w.script("cpu", "import subprocess; subprocess.Popen(['sleep', '66'])\ntime.sleep(30)")
        with socket.create_connection(("127.0.0.1", w.port)) as s:
            s.sendall(("GET /widgets/cpu?%s HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nOrigin: %s\r\nAuthorization: Bearer %s\r\n\r\n"
                       % (query(), w.port, w.ergana.origin, w.ticket())).encode())
            script = wait_for(w.log)[0]["pid"]
            session(w, claude.pid, "0.35.10")
        second = wait_for(lambda: held(w).get("version") == "0.35.10" and held(w)) or held(w)
        check("a newer version replaces it", second.get("version") == "0.35.10" and second["pid"] != first["pid"]
              and wait_for(lambda: not runs(first["pid"])) and wait_for(w.hello) not in (None, w.run), (first, held(w)))
        check("and the scripts it ran are stopped with it", wait_for(lambda: not in_group(script)), in_group(script))

        for pid, machine in ((other.pid, MACHINE), (2 ** 22 + 1, MACHINE), (2 ** 22 + 1, "another-computer")):
            write(os.path.join(w.folder, "%s.%d.session" % (machine, pid)), "")
        dead, theirs = "%s.%d.session" % (MACHINE, 2 ** 22 + 1), "another-computer.%d.session" % (2 ** 22 + 1)
        check("the file of a session that ended is removed", wait_for(lambda: dead not in files(w)), files(w))
        time.sleep(0.5)
        check("another computer's is left alone, and so are the sessions that run",
              {theirs, name, "%s.%d.session" % (MACHINE, other.pid)} < set(files(w)), files(w))
        claude.kill()
        claude.wait()
        check("the last but one ends: its file goes", wait_for(lambda: name not in files(w)), files(w))
        time.sleep(1.4)
        check("and the helper stays for the one that runs", w.hello() is not None)
        other.kill()  # not reaped where /proc tells: a zombie has ended too
        if not os.path.exists("/proc/self/stat"):
            other.wait()
        wait_for(lambda: files(w) == [MACHINE + ".json", theirs] or files(w) == [theirs, MACHINE + ".json"])
        gone = time.monotonic()
        check("10 minutes after the last one went (1 s here) it stops", wait_for(lambda: not runs(second["pid"]), 5)
              and time.monotonic() - gone > 0.7, time.monotonic() - gone)
        check("and takes its own file with it", files(w) == [theirs], files(w))
    finally:
        for p in (claude, other):
            if p.poll() is None:
                p.kill()
            p.wait()
        for pid in (held(w).get("pid"),):
            if pid and runs(pid):
                os.kill(pid, signal.SIGTERM)

    # A Mac's name changes with its network: the helper's file follows, and the sessions of both names are its own.
    w = World("renamed", tick=0.2)
    w.script("cpu")
    named = os.path.join(w.dir, "name")
    write(named, "studio.home")
    renamed = ("import importlib.util, os, sys\nspec = importlib.util.spec_from_file_location('h', sys.argv[1])\n"
               "m = importlib.util.module_from_spec(spec)\nspec.loader.exec_module(m)\n"
               "m.machine = lambda: open(sys.argv[2]).read()\nm.serve(m.settings(os.environ))\n")
    w.process = subprocess.Popen([sys.executable, "-IB", "-c", renamed, w.helper, named], env=w.env())
    wait_for(w.hello)
    check("the helper's file has the computer's name", files(w) == ["studio.home.json"], files(w))
    write(os.path.join(w.folder, "studio.home.%d.session" % os.getpid()), "")
    write(named, "studio.office")
    check("a new name: the file follows it", wait_for(lambda: "studio.office.json" in files(w) and "studio.home.json" not in files(w)), files(w))
    write(os.path.join(w.folder, "studio.home.%d.session" % (2 ** 22 + 1)), "")
    check("and a session registered under the old one is still looked at",
          wait_for(lambda: files(w) == ["studio.home.%d.session" % os.getpid(), "studio.office.json"]), files(w))

    # A port held by something else, and a file that names a process that is no helper: it is left alone.
    w = World("not-ours")
    w.script("cpu")
    stranger = subprocess.Popen(["sleep", "300"])
    try:
        with socket.socket() as s:
            s.bind(("127.0.0.1", w.port))
            s.listen(1)
            for content in ('{"pid": %d, "version": "0.1.0"}' % stranger.pid, '{"pid": 1, "version": "0.1.0"}', '{"pid": -1, "version": "0.1.0"}',
                            '{"pid": "x"}', "[]", "nonsense"):
                write(os.path.join(w.folder, MACHINE + ".json"), content)
                p = session(w, stranger.pid)
                check("a file that says %s: no process is stopped" % content[:28], stranger.poll() is None
                      and (p.returncode, p.stdout + p.stderr) == (0, b""), p)
        shutil.rmtree(w.folder)
        os.symlink(w.dir, w.folder)
        session(w, stranger.pid)
        check("a helper folder that is a link: nothing is written through it", not any(f.endswith(".session") for f in os.listdir(w.dir)),
              os.listdir(w.dir))
    finally:
        stranger.kill()
        stranger.wait()


@group
def reused_number():
    """A session's file names a process id, which another process may have since the computer started again."""
    w = World("reused", tick=0.2, idle=1.0)
    w.script("cpu")
    another, mine = claude(), claude()

    def registered(p, ago):
        path = os.path.join(w.folder, "%s.%d.session" % (MACHINE, p.pid))
        write(path, "")
        os.utime(path, (time.time() - ago,) * 2)
        return os.path.basename(path)
    try:
        os.makedirs(w.folder, mode=0o700)
        old, new = registered(another, 3600), registered(mine, 2)
        w.start()
        check("a process that started after the file was written is not that session",
              wait_for(lambda: old not in files(w), 2), files(w))
        time.sleep(1.5)
        check("one that started just before, give or take the clocks, is", new in files(w) and w.hello() == w.run, files(w))
        old = registered(another, 3600)
        ended(mine)
        check("and the helper stops, 10 minutes after the last session (1 s here)", wait_for(lambda: not runs(w.process.pid) or
              w.process.poll() is not None, 5) and old not in files(w), files(w))
        # The number of a session long gone, and this time it is a session's Claude again.
        old = registered(another, 3600)
        session(w, another.pid)
        wait_for(w.hello)
        time.sleep(2)
        check("a session that takes the number of one long gone is registered as of now", old in files(w) and w.hello(), files(w))
    finally:
        stop_held(w)
        ended(another, mine)

    m = module()
    here = m.started(os.getpid())

    def no(*a, **k):
        raise OSError("no /proc")
    m.open = no

    def from_ps():  # None when ps took too long
        asked = time.monotonic()
        said = m.started(os.getpid())
        return said and (abs(said - here) < 3 + time.monotonic() - asked, said)
    said = wait_for(from_ps, 30) or (False, None)
    check("without /proc (macOS), ps says when a process started", said[0], (said, here))
    for text, seconds in {"00:07": 7, "05:12": 312, "02:03:04": 7384, "1-02:03:04": 93784, "12-00:00:00": 1036800,
                          "": None, "-": None, "Thu Dec 17 11:26:19 2026": None}.items():
        check("ps's etime %r" % text, m.elapsed(text) == seconds, m.elapsed(text))
    m.subprocess = type("no ps", (), {"run": no, "SubprocessError": subprocess.SubprocessError, "DEVNULL": None})
    check("where neither says it, it is not known", m.started(os.getpid()) is None, m.started(os.getpid()))
    old = os.path.join(TMP, "old.session")
    write(old, "")
    os.utime(old, (1, 1))
    check("and the process id alone tells, as before", m.is_session(old, os.getpid()) is True)


@group
def another_name():
    """A Mac's name changes with its network, then a newer plugin's helper replaces the one that saw it change."""
    w = World("another-name", tick=0.2, idle=1.0)
    w.script("cpu")
    name = os.path.join(w.dir, "name")
    write(name, "studio.home")
    named = "m.machine = lambda: open(%r).read()" % name
    first, second = claude(), claude()
    old = "studio.home.%d.session" % first.pid
    try:
        session(w, first.pid, helper=w.patched("0.35.0", named))
        wait_for(lambda: held(w, "studio.home"))
        write(name, "studio.office")
        before = wait_for(lambda: held(w, "studio.office"))
        check("the helper's file holds the names the computer has had", before.get("names") == ["studio.home", "studio.office"], before)
        session(w, second.pid, helper=w.patched("0.35.10", named))
        after = wait_for(lambda: held(w, "studio.office").get("version") == "0.35.10" and held(w, "studio.office")) or {}
        check("the one that replaces it takes them over", after.get("names") == ["studio.home", "studio.office"], after)
        ended(second)
        time.sleep(2)
        check("so a session registered under the former name holds it", w.hello() and old in files(w), files(w))
        ended(first)
        check("and its file goes when it ends", wait_for(lambda: old not in files(w), 2), files(w))
        # One that was killed left its file, names and all.
        write(os.path.join(w.folder, "studio.home.%d.session" % os.getpid()), "")
        os.kill(after["pid"], signal.SIGKILL)
        wait_for(lambda: not runs(after["pid"]))
        session(w, os.getpid(), helper=w.patched("0.35.10", named))
        again = wait_for(lambda: held(w, "studio.office").get("pid") != after["pid"] and held(w, "studio.office")) or {}
        check("so does the one that comes after a killed one", again.get("names") == ["studio.home", "studio.office"], again)
    finally:
        stop_held(w, "studio.office")
        stop_held(w, "studio.home")
        ended(first, second)


@group
def moving():
    """A newer plugin's helper that listens on another port (47615 to 3742): the older one is stopped first, wherever it
    listens, so that there are never two, each writing the helper's file as its own."""
    w = World("moving", tick=0.2)
    w.script("cpu")
    one = claude()
    try:
        session(w, one.pid, "0.36.0")
        w.run = wait_for(w.hello)
        old = wait_for(lambda: held(w)) or {}
        w.port = free_port()
        session(w, one.pid, "0.37.0", ERGANA_WIDGETS_TEST=json.dumps(dict(w.times, port=w.port)))
        new = wait_for(lambda: held(w).get("version") == "0.37.0" and held(w)) or held(w)
        check("a newer version on another port stops the older one first", bool(old.get("pid"))
              and wait_for(lambda: not runs(old["pid"]), 5) and new.get("pid") not in (None, old.get("pid")), (old, new))
        check("and answers on its own port", wait_for(w.hello) not in (None, w.run))
        time.sleep(1)  # a few of its ticks: the file stays the new one's
        check("one helper, one file: the new one's", held(w).get("pid") == new.get("pid") and runs(new["pid"]), (held(w), new))
    finally:
        stop_held(w)
        for pid in (old.get("pid"),):
            if pid and runs(pid):
                os.kill(pid, signal.SIGKILL)
        ended(one)


@group
def moving_unreleased():
    """The port moved before the version did (main between two releases): the same version on another port gives way too,
    and a helper an older session starts beside this one is stopped at this one's next tick."""
    w = World("moving-same", tick=0.2)
    w.script("cpu")
    one = claude()
    others = []
    try:
        old_port = free_port()
        before = dict(w.times, port=old_port)
        session(w, one.pid, "0.36.0", ERGANA_WIDGETS_TEST=json.dumps(before))
        old = wait_for(lambda: held(w).get("port") == old_port and held(w)) or {}
        session(w, one.pid, "0.36.0")
        new = wait_for(lambda: held(w).get("port") == w.port and held(w)) or held(w)
        check("the same version on another port: the one on the old port is stopped first", bool(old.get("pid"))
              and wait_for(lambda: not runs(old["pid"]), 5) and new.get("pid") not in (None, old.get("pid")), (old, new))
        # An older plugin's session starts its helper on the old port again, beside this one, and takes the file.
        with open(os.path.join(w.dir, "again-err"), "ab") as err:
            again = subprocess.Popen([sys.executable, "-I", w.plugin("0.35.0"), "serve"], stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=err, env=w.env(ERGANA_WIDGETS_TEST=json.dumps(before)))
        others.append(again)
        check("an older one started beside it is stopped at its next tick", wait_for(lambda: again.poll() is not None, 5),
              again.poll())
        check("and the file is this one's again", wait_for(lambda: held(w).get("pid") == new.get("pid"), 3), held(w))
        newer = subprocess.Popen([sys.executable, "-I", w.plugin("0.37.0"), "serve"], stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=w.env(ERGANA_WIDGETS_TEST=json.dumps(before)))
        others.append(newer)
        wait_for(lambda: held(w).get("pid") == newer.pid, 3)
        time.sleep(1)
        check("a newer one on another port is never stopped by it", newer.poll() is None, newer.poll())
    finally:
        for p in others:
            if p.poll() is None:
                p.terminate()
            p.wait(10)
        stop_held(w)
        ended(one)


@group
def lasting():
    """The helper outlives what started it: a project's Python, its own folder."""
    w = World("lasting", tick=0.2)
    w.script("cpu")
    theirs = os.path.join(w.dir, "project", ".venv", "bin", "python3")
    os.makedirs(os.path.dirname(theirs))
    os.symlink(os.path.realpath(sys.executable), theirs)
    one = claude()
    try:
        subprocess.run([theirs, "-I", w.helper, "session", str(one.pid)], env=w.env(), timeout=20)
        w.run = wait_for(w.hello)
        shutil.rmtree(os.path.join(w.dir, "project"))
        got = w.figures(w.ticket())
        check("the project whose Python started it is gone: it still answers", got.status == 200 and not counting(got), got)
        pid = held(w).get("pid")
        shutil.rmtree(w.folder)
        again = wait_for(lambda: held(w)) or {}
        check("its folder was removed: its file comes back, so that it can be found, stopped and replaced", again.get("pid") == pid, again)
    finally:
        stop_held(w)
        ended(one)


@group
def stopping():
    w = World("stopping", kill=0.5)
    w.script("cpu", "import signal, subprocess\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\nsubprocess.Popen(['sleep', '55'])\n"
                    "open(os.path.join(home, 'ready'), 'w').close()\ntime.sleep(30)")
    w.start()
    cut = []
    asks = threading.Thread(target=lambda: cut.append(w.figures()))
    asks.start()
    wait_for(lambda: os.path.exists(os.path.join(w.home, "ready")))  # it ignores SIGTERM from here on
    script = w.log()[0]["pid"]
    started = time.monotonic()
    w.process.terminate()
    code = w.process.wait(10)
    seconds = time.monotonic() - started
    check("stopped, it stops its running scripts first: SIGTERM, then SIGKILL", code == 0 and not in_group(script)
          and 0.4 < seconds < 5, (code, in_group(script), seconds))
    asks.join()
    check("a request under way is cut, not answered: the page then asks the next helper", cut[0].raw == b"", cut)
    check("its file is gone", os.listdir(w.folder) == [], os.listdir(w.folder))


@group
def uprooted():
    """The plugin's folder it runs from is deleted (an update, a copy made to try one): it ends, and the next end of a
    turn starts the installed one."""
    w = World("uprooted", tick=0.3)
    w.script("cpu")
    open_session, other = claude(), claude()
    foreign = "another-computer.%d.session" % open_session.pid
    try:
        for p in (open_session, other):
            session(w, p.pid)
        first = wait_for(w.hello)
        write(os.path.join(w.folder, foreign), "")
        time.sleep(1)
        check("with its files there, it goes on", first and w.hello() == first and len(files(w)) == 4, files(w))
        shutil.rmtree(os.path.dirname(os.path.dirname(w.helper)))
        check("its files gone, it ends within a look at the sessions", wait_for(lambda: not w.hello(), 5), w.hello())
        check("and forgets this computer's sessions, never another's", wait_for(lambda: files(w) == [foreign], 5), files(w))
        session(w, open_session.pid)  # the installed one, of the same version; the end of a turn: the session has no file any more
        w.run = wait_for(w.hello)
        got = w.figures()
        check("the installed one then answers", w.run and w.run != first and got.status == 200, got)
    finally:
        stop_held(w)
        ended(open_session, other)

    # The page asks before that look: it is never told that nobody is signed in.
    w = World("uprooted-asked", tick=60)
    w.script("cpu")
    w.start()
    w.sign_in_is("fails")
    got = w.figures()
    check("signed out, its files there: it says so", got.is_(401, "not_signed_in") and w.hello() == w.run, got)
    os.remove(os.path.join(os.path.dirname(w.helper), "ergana-auth.py"))
    got = w.figures()
    check("its sign-in's file gone: never \"not signed in\"", got.status != 401, got)
    check("and it ends at once", w.process.wait(10) == 0 and files(w) == [], files(w))


def run_hook(w, name, shell=True, cwd="", **extra):
    """(what came back, seconds) of one of the plugin's hooks, as Claude Code runs it: this test stands for Claude."""
    write(os.path.join(w.bin, "gh"), "#!/bin/sh\nexit 1\n", 0o700)
    env = w.env(**dict({"PATH": w.bin + ":/usr/bin:/bin:" + os.environ["PATH"], "DISABLE_UPDATES": "1",
                        "GIT_CONFIG_GLOBAL": "/dev/null"}, **extra))
    script = os.path.join(SCRIPTS, name)
    argv = ["/bin/sh", "-c", '"$0"; exit $?', script] if shell else [script]
    given = {"session_id": "abc-1", **({"cwd": cwd} if cwd else {})}
    started = time.monotonic()
    p = subprocess.run(argv, input=json.dumps(given, separators=(",", ":")), capture_output=True, text=True, env=env, timeout=30)
    return p, time.monotonic() - started


@group
def hook():
    """session-context.sh, as Claude Code runs it: this test stands for Claude."""
    def start(w, shell):
        return run_hook(w, "session-context.sh", shell)
    plain = World("hook-plain", real=True)
    p, _ = start(plain, True)
    check("a session with no widget: no helper, no folder, no file", p.returncode == 0 and not plain.hello()
          and not os.path.exists(os.path.join(plain.home, ".ergana")), p)
    for shell in (True, False):
        w = World("hook-%s" % shell, real=True, tick=0.3)
        w.script("cpu")
        got, _ = start(w, shell)
        check("a session with a widget starts the helper (%s)" % ("through a shell" if shell else "directly"), wait_for(w.hello), got)
        check("registered under its Claude's process id", os.path.exists(
            os.path.join(w.folder, "%s.%d.session" % (MACHINE, os.getpid()))), os.listdir(w.folder))
        check("and the hook says what it says without it", (got.returncode, got.stdout, got.stderr) == (p.returncode, p.stdout, p.stderr), got)
        os.kill(json.loads(read(os.path.join(w.folder, MACHINE + ".json")))["pid"], signal.SIGTERM)
    w = World("hook-slow", real=True)
    w.script("cpu")
    python = os.path.join(w.bin, "python3")
    os.remove(python)
    write(python, '#!/bin/sh\ncase "$*" in *widgets-helper.py*) sleep 8 ;; esac\nexec "%s" "$@"\n'
          % os.path.realpath(sys.executable), 0o700)
    got, seconds = start(w, True)
    check("the session never waits for it, however slow it is", got.stdout == p.stdout and seconds < 6, seconds)
    shutil.rmtree(w.widgets)  # it then finds nothing to start


def message(got):
    """The line a session's start shows to the person, or None."""
    try:
        said = json.loads(got.stdout)
        return said["systemMessage"] if "GitHub: gh=" in said["hookSpecificOutput"]["additionalContext"] else None
    except ValueError:
        return None


@group
def problems():
    """What keeps the helper from running is told to the person, once, at the next session's start."""
    def left(w, at=None):
        return read(os.path.join(at or w.folder, ("" if not at else "widgets-") + MACHINE + ".problem"))
    plain = World("problem-none", real=True)
    silent, _ = run_hook(plain, "session-context.sh")

    # The port is another program's.
    stranger = Ergana()
    w = World("problem-port", real=True)
    w.port = int(stranger.origin.rsplit(":", 1)[1])
    w.script("cpu")
    got, _ = run_hook(w, "session-context.sh")
    check("the port is another program's: the session that meets it says nothing yet", got.stdout == silent.stdout, got)
    check("it leaves a word beside the helper's file", wait_for(lambda: left(w)) == "port %d\n" % w.port, files(w))
    path = os.path.join(w.folder, MACHINE + ".problem")
    check("for the person alone", os.path.exists(path) and os.stat(path).st_mode & 0o777 == 0o600)
    asked = [(c[1], c[2].get("Host"), c[2].get("Origin")) for c in stranger.calls]
    check("after asking /hello there once, as the page does", asked == [("/hello", "127.0.0.1:%d" % w.port, w.ergana.origin)], asked)
    got, _ = run_hook(w, "session-context.sh")
    line = message(got) or ""
    check("the next session's start tells the person: the port and what to do", line.startswith("Ergana \u203a ") and str(w.port) in line
          and "new session" in line and len(line.splitlines()) == 1, got)
    check("and the agent gets its lines as always", line and json.loads(got.stdout)["hookSpecificOutput"]["additionalContext"] == silent.stdout, got)
    check("that session met it too, and leaves the word for the one after", wait_for(lambda: left(w)) == "port %d\n" % w.port, files(w))
    stranger.httpd.shutdown()
    stranger.httpd.server_close()
    got, _ = run_hook(w, "session-context.sh")
    check("the program was closed: the next session says nothing", got.stdout == silent.stdout, got)
    check("and its helper runs, with no word left", wait_for(w.hello) and wait_for(lambda: left(w) == ""), files(w))
    stop_held(w)

    def tells(w, **extra):
        p = subprocess.run([sys.executable, "-I", w.plugin("0.35.0"), "problem"], env=w.env(**extra), capture_output=True, text=True, timeout=10)
        return p.stdout if (p.returncode, p.stderr) == (0, "") else repr(p)

    # What holds a port without being a helper, however it answers; and one that is.
    holding = {}

    def holds(answer):
        """A port whose holder sends `answer` (a list: piece by piece, without end) to who connects."""
        s = socket.create_server(("127.0.0.1", 0))
        s.settimeout(0.05)  # accept() looks up between two connections: on a Mac nothing wakes it
        stop = threading.Event()

        def one(c):
            try:
                c.recv(4096)
                c.sendall(b"".join(answer) if isinstance(answer, list) else answer)
                while isinstance(answer, list):
                    time.sleep(0.1)
                    c.sendall(b" ")
                c.close()
            except OSError:
                pass

        def accept():
            while not stop.is_set():
                try:
                    c, _ = s.accept()
                except socket.timeout:
                    continue
                c.settimeout(None)
                threading.Thread(target=one, args=(c,), daemon=True).start()
            s.close()
        accepts = threading.Thread(target=accept, daemon=True)
        accepts.start()
        holding[s] = lambda: (stop.set(), accepts.join())
        return s

    def freed(s):
        """Closed for real, by the thread that accepts: one that waits in accept() would hold the port."""
        holding.pop(s)()
    ok = b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n"
    for name, answer in {"hangs up": b"", "speaks something else": b"SSH-2.0-x\r\n", "never ends": [ok, b"{"],
                         "gives no run": ok + b'{"machine": "x"}', "gives no machine": ok + b'{"run": "%s"}' % (b"r" * 32),
                         "gives a run that is no name": ok + b'{"run": 1, "machine": "x"}', "gives a list": ok + b"[]",
                         "refuses": b'HTTP/1.1 403 No\r\n\r\n{"run": "%s", "machine": "x"}' % (b"r" * 32)}.items():
        w = World("problem-" + name.replace(" ", "-"))
        w.script("cpu")
        s = holds(answer)
        w.port = s.getsockname()[1]
        started = time.monotonic()
        p = session(w, os.getpid())
        check("a holder that %s is no helper" % name, left(w) == "port %d\n" % w.port and p.stdout + p.stderr == b"", (p, files(w)))
        check("a holder that %s: it is not waited for" % name, time.monotonic() - started < 3, time.monotonic() - started)
        line = tells(w, LANG="fr_FR.UTF-8")
        check("a holder that %s is told, in French too" % name, str(w.port) in line and "nouvelle session" in line, line)
        freed(s)
    session(w, os.getpid())
    check("no holder at all: the port is free, nothing is said", wait_for(w.hello) and tells(w) == "", files(w))
    stop_held(w)

    # Another account of this very computer: its helper refuses this person every time, so it is no helper of theirs.
    w = World("problem-account")
    w.script("cpu")
    s = holds(ok + json.dumps({"run": "r" * 32, "machine": MACHINE}).encode())
    w.port = s.getsockname()[1]
    session(w, os.getpid())
    check("another account's helper on this computer is a port taken", left(w) == "port %d\n" % w.port, files(w))
    freed(s)
    check("what is no longer so when the next session starts is not said, and is forgotten", tells(w) == "" and left(w) == "", files(w))
    write(os.path.join(w.folder, "another-name.problem"), "port %d\n" % w.port)
    got, _ = run_hook(w, "session-context.sh")
    check("a word left under another name of the computer is not this session's", message(got) is None
          and read(os.path.join(w.folder, "another-name.problem")) != "", got)
    stop_held(w)

    mac, container = World("problem-mac"), World("problem-container")
    container.helper = container.patched("0.35.0", "m.machine = lambda: 'a-container'")
    container.script("cpu")
    container.start()
    mac.script("cpu")
    mac.port, mac.ergana = container.port, container.ergana
    write(os.path.join(mac.folder, MACHINE + ".problem"), "port %d\n" % mac.port)
    session(mac, os.getpid())
    check("a port another helper holds (a container's, forwarded) is no problem, and ends the one there was",
          files(mac) == ["%s.%d.session" % (MACHINE, os.getpid())], files(mac))
    p = subprocess.run([sys.executable, "-I", mac.helper, "serve"], env=mac.env(), capture_output=True, text=True, timeout=10)
    check("not for a helper that meets it either", p.returncode == 1 and left(mac) == "", (p, files(mac)))

    # The folder cannot be used: the word goes to the plugin's data folder.
    def linked(w):
        os.symlink(w.dir, w.folder)

    def a_file(w):
        write(w.folder, "")

    def closed(w):
        os.chmod(os.path.dirname(w.folder), 0o500)
    for name, do in {"a link": linked, "a file": a_file, "not to be made": closed}.items():
        if name == "not to be made" and os.getuid() == 0:
            continue  # root writes anywhere
        w = World("folder-" + name.replace(" ", "-"))
        data = os.path.join(w.dir, "data")
        w.script("cpu")
        do(w)
        there = sorted(os.listdir(w.dir))
        p = session(w, os.getpid(), CLAUDE_PLUGIN_DATA=data)
        check("~/.ergana/helper is %s: said in the plugin's data folder" % name, left(w, data) == "folder\n"
              and p.stdout + p.stderr == b"", p)
        check("~/.ergana/helper is %s: nothing is written there, and no helper runs" % name,
              sorted(set(os.listdir(w.dir)) - {"data"}) == there and not w.hello(), os.listdir(w.dir))
        p = session(w, os.getpid())
        check("~/.ergana/helper is %s: without a data folder, no word and no error" % name, p.stdout + p.stderr == b"", p)
        got, _ = run_hook(w, "session-context.sh", CLAUDE_PLUGIN_DATA=data)
        line = message(got) or ""
        check("~/.ergana/helper is %s: the next session's start tells the person" % name, "~/.ergana/helper" in line
              and "new session" in line and len(line.splitlines()) == 1, got)
        wait_for(lambda: left(w, data))  # the same session met it again
        os.chmod(os.path.dirname(w.folder), 0o700)
        line = tells(w, CLAUDE_PLUGIN_DATA=data, LANG="fr_FR.UTF-8")
        check("~/.ergana/helper is %s: in French too, once" % name, "~/.ergana/helper" in line and "nouvelle session" in line
              and tells(w, CLAUDE_PLUGIN_DATA=data) == "" and left(w, data) == "", line)

    # What nobody expected: its type's name, never its text.
    secret = "raise type('Odd', (ValueError,), {})('THE-TEXT of an error')"
    for name, code in {"as it starts": "def no(*a): %s\nm.version = no" % secret,
                       "as it answers": "def no(*a): %s\nm.Helper.serve = no" % secret}.items():
        w = World("error-" + name.replace(" ", "-"))
        w.script("cpu")
        session(w, os.getpid(), helper=w.patched("0.35.0", code))
        if "answers" in name:
            def asks():
                try:
                    return w.ask("/hello", timeout=1)
                except OSError:
                    return None
            wait_for(lambda: held(w))
            wait_for(lambda: asks() or left(w))
        check("an error nobody expected, %s: its type's name alone is left" % name, wait_for(lambda: left(w)) == "error Odd\n", (left(w), files(w)))
        if "answers" in name:
            session(w, os.getpid())
            check("a session that finds that helper running leaves the word where it is", left(w) == "error Odd\n", files(w))
        line = tells(w)
        check("an error nobody expected, %s: the person is told its name alone" % name, "Odd" in line and "THE-TEXT" not in line, line)
        stop_held(w)
    w = World("error-then-runs")
    w.script("cpu")
    for text in ("error Odd\n", "port 1\n", "folder\n"):
        write(os.path.join(w.folder, MACHINE + ".problem"), text)
        w.start()
        check("a helper that runs ends the word %r" % text, wait_for(lambda: left(w) == ""), files(w))
        w.stop()
    for text in ("", "nonsense", "port x; rm\n", "error a b\n", "error %s\n" % ("x" * 100), "folder\nfolder\n"):
        write(os.path.join(w.folder, MACHINE + ".problem"), text)
        check("a word that is none of these (%r) is dropped and not shown" % text[:12], tells(w) == "" and left(w) == "", files(w))

    # Beside the line of a repository that is not signed in.
    w = World("problem-two", real=True)
    w.script("cpu")
    repo = os.path.join(w.dir, "repo")
    subprocess.run(["git", "init", "-q", repo], check=True, env=w.env())
    write(os.path.join(repo, ".ergana"), "workspace = acme\n")
    write(os.path.join(w.folder, MACHINE + ".problem"), "error ValueError\n")
    got, _ = run_hook(w, "session-context.sh", cwd=repo)
    lines = (message(got) or "").splitlines()
    check("two things to tell: a line each", len(lines) == 2 and "acme" in lines[0] and "ValueError" in lines[1], got)
    wait_for(w.hello)
    stop_held(w)


@group
def turn_end():
    """inbox.sh, at the end of a turn: a session open before the first widget was installed is registered then."""
    def counted(w):
        """Python runs of the helper from here on, one line each in `python`."""
        python = os.path.join(w.bin, "python3")
        os.remove(python)
        write(python, '#!/bin/sh\ncase "$*" in *widgets-helper.py*) echo "$*" >>"$HOME/python" ;; esac\n'
              'case "$*" in *"widgets-helper.py session"*) sleep "${SLOWLY:-0}" ;; esac\nexec "%s" "$@"\n'
              % os.path.realpath(sys.executable), 0o700)
        return lambda: [l for l in read(os.path.join(w.home, "python")).splitlines() if " session " in l]
    name = "%s.%d.session" % (MACHINE, os.getpid())
    w = World("turn", real=True)
    ran = counted(w)
    got, _ = run_hook(w, "inbox.sh")
    time.sleep(0.5)
    check("with no widget: nothing runs, no folder, no file", (got.returncode, got.stdout, got.stderr, ran()) == (0, "", "", [])
          and not os.path.exists(os.path.join(w.home, ".ergana")), (got, ran()))
    w.script("cpu")  # installed while the session is open
    got, seconds = run_hook(w, "inbox.sh", SLOWLY="4")
    check("a widget installed since: the turn's end registers the session and starts the helper", wait_for(w.hello)
          and name in files(w), files(w))
    check("the hook does not wait for it, says nothing and wakes nobody", (got.returncode, got.stdout, got.stderr) == (0, "", "")
          and seconds < 3, (got, seconds))
    for _ in range(2):
        run_hook(w, "inbox.sh")
    time.sleep(0.5)
    check("a session that has its file: the next turns run nothing", len(ran()) == 1, ran())
    run_hook(w, "session-context.sh")
    check("a session's start registers it whatever is there: it may bring a newer plugin", wait_for(lambda: len(ran()) == 2), ran())
    stop_held(w)

    # A session whose listener already runs, as most do, is registered all the same.
    w = World("turn-listens", real=True)
    w.script("cpu")
    data, listener = os.path.join(w.dir, "data"), claude()
    try:
        write(os.path.join(data, "inbox", "abc-1.key"), "k" * 43 + "\n")
        write(os.path.join(data, "inbox", "abc-1.pid"), "%d\n" % listener.pid)
        got, _ = run_hook(w, "inbox.sh", CLAUDE_PLUGIN_DATA=data)
        check("so is one whose listener runs already", got.returncode == 0 and wait_for(w.hello) and name in files(w), (got, files(w)))
        check("and that listener is left alone", listener.poll() is None and read(os.path.join(data, "inbox", "abc-1.pid")) == "%d\n" % listener.pid)
    finally:
        stop_held(w)
        ended(listener)


# ---- what no test above can see from outside

def module():
    spec = importlib.util.spec_from_file_location("widgets_helper", os.path.join(SCRIPTS, "widgets-helper.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


@group
def constants():
    m = module()
    auth = read(os.path.join(SCRIPTS, "ergana-auth.py"))
    check("the port, the origin and the times of the contract", m.settings({}) == {
        "origin": "https://app.ergana.ai", "port": 3742, "headers": 5, "answer": 8, "sign_in": 6, "run": 60, "kill": 2,
        "kept": 60, "tick": 60, "idle": 600, "hello": 2}, m.settings({}))
    check("the origin is ergana-auth.py's", 'PROD_ORIGIN = "%s"' % m.settings({})["origin"] in auth)
    set_outside = {"ERGANA_ORIGIN": "http://127.0.0.1:1", "ERGANA_WIDGETS_TEST": '{"port": 1, "answer": 1}'}
    check("no setting changes them outside the tests", m.settings(set_outside) == m.settings({}), m.settings(set_outside))
    aimed = {"ERGANA_AUTH_TEST": "1", "ERGANA_ORIGIN": "http://127.0.0.1:1", "ERGANA_WIDGETS_TEST": '{"origin": "https://app.ergana.ai", "run": 1}'}
    got = m.settings(aimed)
    check("and a test's settings are its port and its times, never an origin", (got["origin"], got["run"]) == ("http://127.0.0.1:1", 1), got)
    for value in ("", "0", "true"):
        check("nor with ERGANA_AUTH_TEST=%s" % value, m.settings(dict(set_outside, ERGANA_AUTH_TEST=value)) == m.settings({}))


def nothing_written():
    """Over everything the groups above left: the helpers' output, and every file but the sign-in's own."""
    # A hook's helper runs on the real ergana-auth.py, whose store is the sign-in's place; a script's log is its own.
    secret = [t.split(".")[2] for t in tickets if len(t.split(".")) == 3 and len(t.split(".")[2]) > 20] + [w.run for w in worlds if getattr(w, "run", None)]
    found = []
    for w in worlds:
        for at, _, names in os.walk(w.dir):
            for name in names:
                path = os.path.join(at, name)
                if os.path.islink(path) or not os.path.isfile(path):
                    continue
                text = read(path)
                if any(s in text for s in secret):
                    found.append(path)
                if TOKEN in text and name != "ergana-auth.py" and ".config" not in path:
                    found.append(path)
                if "FIGURES" in text and name not in ("read.py",):
                    found.append(path)
    check("no file holds a ticket, a run id, a sign-in or a figure", found == [], found)
    errors = [os.path.basename(w.dir) for w in worlds if os.path.isdir(w.folder) and not os.path.basename(w.dir).startswith("error-")
              and any(read(os.path.join(w.folder, name)).startswith("error") for name in os.listdir(w.folder) if name.endswith(".problem"))]
    check("no helper met an error nobody expected", errors == [], errors)
    said = {w.dir: read(os.path.join(w.dir, "out")) + read(os.path.join(w.dir, "err")) for w in worlds}
    check("no helper ever wrote a word", not any(said.values()), {k: v[-600:] for k, v in said.items() if v})


try:
    for g in groups:
        if not sys.argv[1:] or g.__name__ in sys.argv[1:]:
            try:
                g()
            except Exception:  # the groups after it still run: a Mac's one run tells everything
                check("%s ran to its end" % g.__name__, False, traceback.format_exc()[-900:])
    nothing_written()
finally:
    for w in worlds:
        w.stop()
    shutil.rmtree(TMP, ignore_errors=True)
if failed:
    print("%d failed: %s" % (len(failed), "; ".join(failed)))
    sys.exit(1)
print("all passed")
