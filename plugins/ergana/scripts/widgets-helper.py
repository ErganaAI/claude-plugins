#!/usr/bin/env python3
"""The helper of Ergana's Dashboard widgets: a small web server on the person's own computer that runs the widget
scripts they installed (~/.ergana/widgets/<read>/read.py) and answers Ergana's page alone, for that person alone.
Its contract is the server's docs/widgets.md, part two; "section" below means that part's.

    widgets-helper.py session <pid>   a session's side (widgets-session.sh, in the background): registers the session
                                      of the Claude whose process id is <pid>, starts the helper when the port is
                                      free, replaces one of an older plugin
    widgets-helper.py problem         prints what kept the helper from running, a line for the person, and forgets it
                                      (session-context.sh, at the next session's start)
    widgets-helper.py serve           the helper itself, on 127.0.0.1:3742
    widgets-helper.py check           the helper's own: asks Ergana whether a ticket is the person's. The ticket and
                                      the sign-in come on standard input, never on a command line

No figure leaves the computer. A script runs only for a request that passed, in this order, the Host, the Origin, the
read, the query and the ticket, and only from a file nobody else can write. Nothing is logged. What keeps the helper
from running is left for the person (`leave`): the port's number, the folder, or the name of an error's type, never its
text.

One thread sleeps until a connection, a process or a time: at rest the helper wakes once a minute. The call to Ergana
is a process of its own, so that the helper never holds a TLS library and a call that hangs is simply stopped.

Python 3.9, standard library only, run as `python3 -I`. The origin, the port and the times are fixed; ERGANA_ORIGIN and
ERGANA_WIDGETS_TEST (a JSON object: `port`, and the times of TIMES) are read only with ERGANA_AUTH_TEST=1, which never
reaches production. ERGANA_WIDGETS_NAMES is how `session` gives `serve` the names the computer has had.
"""
import base64
import errno
import heapq
import json
import os
import re
import selectors
import signal
import socket
import stat
import subprocess
import sys
import time
from collections import deque
from datetime import date, datetime, timedelta, timezone
from urllib.parse import parse_qsl

SELF = os.path.abspath(__file__)
#: This Python itself, not the link of a project's virtual environment, which goes with the project.
PYTHON = os.path.realpath(sys.executable)
HERE = os.path.dirname(SELF)
SIGN_IN = os.path.join(HERE, "ergana-auth.py")
PROD_ORIGIN = "https://app.ergana.ai"
ADDRESS = "127.0.0.1"
#: ERGA on a phone's keypad; outside the ports a system hands out at random (Linux's 32768 to 60999, macOS's 49152 to
#: 65535). Up to 0.36.0 it was 47615, in Linux's range: Ergana's page asks both during the switch.
PORT = 3742
#: The port of the plugin up to 0.36.0. A ticket for it names no port, and a helper's file that names none is of it.
LEGACY_PORT = 47615
CHECK_PATH = "/v1/dashboard/own/ticket/check"
#: Seconds (section 1 and 6): headers complete, a request answered, a sign-in taken, a script stopped, SIGKILL after
#: SIGTERM, an answer kept, the sessions looked at, the helper stopped after the last session, and what holds the port
#: asked who it is.
TIMES = {"headers": 5, "answer": 8, "sign_in": 6, "run": 60, "kill": 2, "kept": 60, "tick": 60, "idle": 600, "hello": 2}
#: The second argument of `ergana-auth.py header`: its own budget.
SIGN_IN_BUDGET = "6"
#: An answer leaves this long before its time is up, so that it is there in time.
EARLY = 0.05
#: A page that does not take its answer is let go after this many seconds.
SEND = 10
#: Scripts at once; and sign-ins and calls to Ergana at once, which a forged ticket costs too: only Ergana can tell.
PLACES = 4
ASKS = 4
MAX_HEAD = 16 * 1024
MAX_ANSWER = 1024 * 1024
MAX_TICKET = 2048
MAX_COLUMNS = 62
#: Connections held at once; the others wait in the system's queue (macOS gives a process 256 files).
MAX_CONNECTIONS = 64
READ, WRITE = selectors.EVENT_READ, selectors.EVENT_WRITE

#: What a widget's read is named (its folder), and a workspace.
READ_NAME = re.compile(r"[a-z][a-z0-9-]{0,38}[a-z0-9]")
WORKSPACE = re.compile(r"[a-z0-9]{3,30}")
TICKET = re.compile(r"w1\.([A-Za-z0-9_-]+)\.[A-Za-z0-9_-]+")
REQUEST_LINE = re.compile(rb"([!#$%&'*+.^_`|~0-9A-Za-z-]+) ([!-~]+) HTTP/1\.1")
HEADER = re.compile(rb"([!#$%&'*+.^_`|~0-9A-Za-z-]+):([^\r\n\0]*)")
ZONE = re.compile(r"[A-Za-z0-9_+-]+(/[A-Za-z0-9_+-]+)*")
DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
MOMENT = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})(?:\.([0-9]{1,6}))?"
                    r"(?:Z|([+-])([01][0-9]|2[0-3]):([0-5][0-9]))")
#: Where a computer keeps its time zone database.
ZONES = ("/usr/share/zoneinfo", "/usr/lib/zoneinfo", "/usr/share/lib/zoneinfo", "/etc/zoneinfo")
SESSION_FILE = re.compile(r"(.+)\.([1-9][0-9]*)\.session", re.S)
#: A process that started this long after its session's file was written is another one: the two clocks' difference.
CLOCKS = 5
ETIME = re.compile(r"(?:(?:([0-9]+)-)?([0-9]{1,2}):)?([0-9]{1,2}):([0-9]{1,2})")
RUN = re.compile(r"[A-Za-z0-9_-]{16,64}")
PROBLEM = re.compile(r"(?:port [0-9]{1,5}|folder|error [A-Za-z0-9_]{1,64})\n")
HELPER_LINE = re.compile(r"(^|[ /])widgets-helper\.py serve$")
REASONS = {200: "OK", 204: "No Content", 400: "Bad Request", 401: "Unauthorized", 403: "Forbidden", 404: "Not Found",
           421: "Misdirected Request", 431: "Request Header Fields Too Large", 500: "Internal Server Error",
           502: "Bad Gateway"}


class Refused(Exception):
    """A request's answer when it is an error: its status and its body."""

    def __init__(self, status, code, **more):
        Exception.__init__(self, code)
        self.status, self.body = status, dict({"error": code}, **more)


# ---- this computer: the settings, the folders, the files

def settings(env):
    """The origin, the port and the times. Another one only in a test, which never reaches production."""
    found = dict(TIMES, origin=PROD_ORIGIN, port=PORT)
    if env.get("ERGANA_AUTH_TEST") != "1":
        return found
    origin = env.get("ERGANA_ORIGIN", "").rstrip("/")
    m = re.fullmatch(r"(https?)://([A-Za-z0-9.-]+)(:[0-9]{1,5})?", origin)
    if not m or (m.group(1) == "http" and m.group(2) not in ("127.0.0.1", "localhost")) \
            or m.group(2).lower().rstrip(".") == "app.ergana.ai":
        raise ValueError("a test names its own server")
    found["origin"] = origin
    changed = json.loads(env.get("ERGANA_WIDGETS_TEST") or "{}")
    found.update({name: changed[name] for name in changed if name in TIMES or name == "port"})
    return found


def ergana_folder():
    return os.path.join(os.environ.get("HOME") or os.path.expanduser("~"), ".ergana")


def machine():
    return socket.gethostname()


def file_name(name, rest):
    """What a file of the computer `name` is called in the helper's folder."""
    return name.replace("/", "_") + rest


def version():
    with open(os.path.join(os.path.dirname(HERE), ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
        return json.load(f)["version"]


def installed(widgets):
    """Whether one read at least has its script: without one nothing starts (section 7)."""
    try:
        return any(READ_NAME.fullmatch(n) and os.path.lexists(os.path.join(widgets, n, "read.py"))
                   for n in os.listdir(widgets))
    except OSError:
        return False


def file_problem(widgets, read):
    """Why the script of `read` may not run, or None (section 5, step 5): no link on its way, all of it the person's
    and writable by nobody else, the script a regular file."""
    folder = os.path.join(widgets, read)
    found = []
    for path in (os.path.dirname(widgets), widgets, folder, os.path.join(folder, "read.py")):
        try:
            one = os.lstat(path)
        except OSError:
            return "missing"
        if stat.S_ISLNK(one.st_mode):
            return "symlink"
        found.append(one)
    if any(one.st_uid != os.getuid() for one in found):
        return "owner"
    if any(one.st_mode & (stat.S_IWGRP | stat.S_IWOTH) for one in found):
        return "writable"
    return None if stat.S_ISREG(found[-1].st_mode) else "not_a_file"


def helper_folder():
    """~/.ergana/helper, 0700, made when it is missing; None when it cannot be used: a link, another person's, a folder
    that cannot be made."""
    path = os.path.join(ergana_folder(), "helper")
    try:
        try:
            os.mkdir(path, 0o700)
        except FileExistsError:
            pass
        found = os.lstat(path)
        if not stat.S_ISDIR(found.st_mode) or found.st_uid != os.getuid():
            return None
        if stat.S_IMODE(found.st_mode) != 0o700:
            os.chmod(path, 0o700)
        return path
    except OSError:
        return None


def put(path, text):
    """Writes a file, 0600, whole or not at all, never through a link. Whether it is written."""
    new = "%s.%d" % (path, os.getpid())
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600), "w") as f:
            f.write(text)
        os.replace(new, path)
        return True
    except OSError:
        return False


def helper_file(folder, name):
    """The file of the helper of the computer `name`: its process id, its plugin's version and the names the computer
    has had, `name` included: the sessions registered under each are its own."""
    return os.path.join(folder, file_name(name, ".json"))


def read_helper_file(path):
    """(process id, version, names, port) of a helper's file, or (None, None, [], None). A file of the plugin up to
    0.36.0 names no port: it is LEGACY_PORT's."""
    try:
        with open(path, encoding="utf-8") as f:
            held = json.load(f)
        port = held.get("port", LEGACY_PORT)
        if type(held["pid"]) is int and held["pid"] > 1 and isinstance(held["version"], str) and type(port) is int:
            return held["pid"], held["version"], [name for name in held.get("names", []) if isinstance(name, str)], port
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return None, None, [], None


# ---- what keeps the helper from running, for the person

def problem_files():
    """Where it is left, for this computer: beside the helper's file and, when that folder cannot be used, in the
    plugin's data folder."""
    name = file_name(machine(), ".problem")
    folder, data = helper_folder(), os.environ.get("CLAUDE_PLUGIN_DATA")
    return ([os.path.join(folder, name)] if folder else []) + ([os.path.join(data, "widgets-" + name)] if data else [])


def leave(*words):
    """Leaves one of PROBLEM for the next session's start to show. With neither folder, there is nowhere to say it."""
    for path in problem_files():
        if put(path, " ".join(words) + "\n"):
            return


def left(path):
    """(what, its value) of a file `leave` wrote, or (None, "")."""
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read(100)
    except (OSError, ValueError):
        return None, ""
    what, _, value = text.strip().partition(" ")
    return (what, value) if PROBLEM.fullmatch(text) else (None, "")


def forget(*whats):
    """Drops what was left: these, or anything."""
    for path in problem_files():
        if not whats or left(path)[0] in whats:
            try:
                os.remove(path)
            except OSError:
                pass  # none there


def tell(found):
    """`problem`: what was left, a line each, once. A port that is free since, or a helper's, is no problem any more."""
    lines = []
    for what, value in map(left, problem_files()):
        if what == "port" and holder(found, helper_folder() or "") != "other":
            continue
        if what == "port":
            lines.append(say("widgets.problem_port") % (int(value), int(value)))
        elif what == "folder":
            lines.append(say("widgets.problem_folder"))
        elif what == "error":
            lines.append(say("widgets.problem_error") % value)
    sys.stdout.buffer.write("".join(line + "\n" for line in lines).encode("utf-8"))
    sys.stdout.flush()
    forget()
    return 0


# ---- the port and the processes

def listen(port):
    """A socket that listens on the port, or OSError (EADDRINUSE: it is taken)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # the last helper's closed connections do not hold it
        s.bind((ADDRESS, port))
        s.listen(128)
        s.setblocking(False)
    except OSError:
        s.close()
        raise
    return s


def holder(found, folder):
    """Who listens on the port: "helper", the person's (this computer's own, or a container's whose port the editor
    forwards here), "other", or None: nobody, or one that is just leaving. Asked /hello once, as the page does; this
    computer's own is known by its file, also when it is too busy to answer in time. One that says it is this computer
    without that file is another account's: it refuses this person every time."""
    until, got = time.monotonic() + found["hello"], b""
    try:
        with socket.create_connection((ADDRESS, found["port"]), timeout=found["hello"]) as s:
            s.sendall(("GET /hello HTTP/1.1\r\nHost: %s:%d\r\nOrigin: %s\r\n\r\n"
                       % (ADDRESS, found["port"], found["origin"])).encode("ascii"))
            while len(got) <= MAX_HEAD:
                s.settimeout(max(until - time.monotonic(), 0.001))
                chunk = s.recv(4096)
                if not chunk:
                    break
                got += chunk
        head, _, body = got.partition(b"\r\n\r\n")
        says = json.loads(body.decode("utf-8"))
        if head.startswith(b"HTTP/1.1 200 ") and RUN.fullmatch(says["run"]) and isinstance(says["machine"], str) \
                and says["machine"] != machine():
            return "helper"
    except (ConnectionRefusedError, ConnectionResetError):
        return None
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        pass
    return "helper" if is_helper(read_helper_file(helper_file(folder, machine()))[0]) else "other"


def lives(pid):
    """Whether a process of this person runs. A zombie does not (a container's first process may never reap it), nor
    does another person's process that took the number since."""
    try:
        os.kill(pid, 0)
    except (OSError, OverflowError):
        return False
    try:
        with open("/proc/%d/stat" % pid, "rb") as f:
            return f.read().rsplit(b")", 1)[1].split()[0] not in (b"Z", b"X")
    except (OSError, IndexError):
        return True  # no /proc (macOS): a zombie counts until its parent reaps it


def ps(column, pid):
    """One column of ps for a process, or an empty text."""
    try:
        return subprocess.run(["ps", "-ww", "-o", column, "-p", str(pid)], stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=5).stdout.decode("utf-8", "replace").strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def elapsed(text):
    """The seconds of ps's `etime`, [[days-]hours:]minutes:seconds, or None."""
    m = ETIME.fullmatch(text)
    return m and sum(int(n or 0) * seconds for n, seconds in zip(m.groups(), (86400, 3600, 60, 1)))


def started(pid):
    """When a process started, by this computer's clock, or None where it cannot be read."""
    try:
        with open("/proc/%d/stat" % pid, "rb") as f:
            ticks = int(f.read().rsplit(b")", 1)[1].split()[19])
        return time.time() - time.clock_gettime(time.CLOCK_BOOTTIME) + ticks / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, IndexError, AttributeError):
        since = elapsed(ps("etime=", pid))  # no /proc (macOS)
        return None if since is None else time.time() - since


def is_session(path, pid):
    """Whether the process is the session that wrote the file `path`. One that started after it took the number since:
    the computer or the container started again. Where its start cannot be read, the number alone tells."""
    if not lives(pid):
        return False
    start = started(pid)
    return start is None or start <= os.stat(path).st_mtime + CLOCKS


def uprooted():
    """Whether a file this helper runs is gone: the plugin's folder it was started from, which an update or the end of
    a copy deletes, or its Python, which an upgrade replaces."""
    return not all(os.path.exists(path) for path in (SELF, SIGN_IN, PYTHON))


# ---- what a request says (sections 2, 3 and 5)

def read_request(data):
    """(method, target, headers) of a request's head, or None while more of it has to come. The headers' names are in
    lowercase; one that is repeated holds every value, so that it equals none of them."""
    line, ended, rest = data.partition(b"\r\n")
    if len(line) > MAX_HEAD + (0 if ended else 1):
        raise Refused(431, "headers_too_large")
    rest = b"\r\n" + rest
    end = rest.find(b"\r\n\r\n") if ended else -1
    if max(end - 2, 0) > MAX_HEAD or (end < 0 and len(rest) - 2 > MAX_HEAD + 3):
        raise Refused(431, "headers_too_large")
    if end < 0:
        return None
    asked = REQUEST_LINE.fullmatch(line)
    if not asked:
        raise Refused(400, "bad_request")
    headers = {}
    for one in rest[2:end].split(b"\r\n") if end > 0 else ():
        m = HEADER.fullmatch(one)
        if not m:
            raise Refused(400, "bad_request")
        name, value = m.group(1).decode("ascii").lower(), m.group(2).strip(b" \t").decode("latin-1")
        headers[name] = headers[name] + ", " + value if name in headers else value
    return asked.group(1).decode("ascii"), asked.group(2).decode("ascii"), headers


def day(text):
    if not DAY.fullmatch(text):
        raise ValueError("not a day")
    return date(int(text[:4]), int(text[5:7]), int(text[8:]))


def moment(text):
    m = MOMENT.fullmatch(text)
    if not m:
        raise ValueError("not a date-time")
    away = timedelta(hours=int(m.group(9) or 0), minutes=int(m.group(10) or 0))
    return datetime(*(int(m.group(i)) for i in range(1, 7)), int((m.group(7) or "").ljust(6, "0")),
                    tzinfo=timezone(-away if m.group(8) == "-" else away))


def zone(text):
    """The time zone's name, when it is one and the computer's database, if it has one, holds it."""
    if len(text) > 64 or not ZONE.fullmatch(text):
        raise ValueError("not a time zone")

    def holds(folder, name):
        try:
            with open(os.path.join(folder, name), "rb") as f:
                return f.read(4) == b"TZif"
        except OSError:
            return False
    database = [folder for folder in ZONES if holds(folder, "UTC")]
    if database and not any(holds(folder, text) for folder in database):
        raise ValueError("no such time zone")
    return text


def read_query(read, query):
    """What the script of `read` is given, but for its workspace, from the page's query: each value as it was sent."""
    try:
        fields = parse_qsl(query, keep_blank_values=True, strict_parsing=True, encoding="utf-8", errors="strict")
        one = dict(fields)
        columns = [value for name, value in fields if name == "columns"]
        names = [name for name, _ in fields if name != "columns"]
        if sorted(names) != ["first", "last", "running", "until", "view", "zone"] \
                or not 1 <= len(columns) <= MAX_COLUMNS:
            raise ValueError("a name is missing, repeated or unknown")
        if one["view"] not in ("columns", "shares") or one["running"] not in ("true", "false"):
            raise ValueError("another word")
        if day(one["last"]) < day(one["first"]):
            raise ValueError("a period that ends before it starts")
        moment(one["until"])
        spans, before = [], None
        for column in columns:
            start, _, end = column.partition("/")
            if moment(end) <= moment(start) or (before and moment(start) < before):
                raise ValueError("columns out of order")
            before = moment(end)
            spans.append({"start": start, "end": end})
        return {"read": read, "view": one["view"], "zone": zone(one["zone"]), "first": one["first"],
                "last": one["last"], "until": one["until"], "running": one["running"] == "true", "columns": spans}
    except (ValueError, OverflowError):
        raise Refused(400, "bad_query")


def read_ticket(authorization, run, port):
    """(the ticket, what it says) when it is one, for this helper's run and port and not expired by this computer's
    clock. A ticket names the port it was given for (`p`), but for LEGACY_PORT, whose tickets name none: one caught on
    another port is no use here. Whether it is genuine is Ergana's to say."""
    scheme, _, ticket = authorization.partition(" ")
    m = TICKET.fullmatch(ticket) if scheme == "Bearer" and len(ticket) <= MAX_TICKET else None
    try:
        says = json.loads(base64.urlsafe_b64decode(m.group(1) + "=" * (-len(m.group(1)) % 4)).decode("utf-8"))
        names = {"u", "t", "s", "h", "e"} | ({"p"} if port != LEGACY_PORT else set())
        if set(says) == names and all(isinstance(says[k], str) and says[k] for k in "utsh") \
                and type(says["e"]) is int and says["e"] > time.time() and says["h"] == run \
                and WORKSPACE.fullmatch(says["s"]) and (port == LEGACY_PORT or type(says["p"]) is int and says["p"] == port):
            return ticket, says
    except (AttributeError, TypeError, ValueError, RecursionError):
        pass
    raise Refused(403, "ticket_refused")


def is_answer(raw):
    """Whether a script's output is one JSON object, strictly. What it holds is the page's to judge."""
    def no(_):
        raise ValueError("not JSON")
    try:
        return isinstance(json.loads(raw.decode("utf-8"), parse_constant=no, parse_int=float), dict)
    except (ValueError, RecursionError):
        return False


# ---- the loop: connections, processes and times, in one thread

class Loop:
    """Sleeps until there is something to do."""

    def __init__(self, kill):
        self.selector = selectors.DefaultSelector()
        self.timers, self.made, self.children, self.groups = [], 0, set(), {}
        self.kill = kill
        self.on_stop = None
        self.woken, waker = socket.socketpair()
        self.woken.setblocking(False)
        waker.setblocking(False)
        self.waker = waker
        for number in (signal.SIGCHLD, signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            signal.signal(number, lambda *_: None)
        signal.set_wakeup_fd(waker.fileno(), warn_on_full_buffer=False)
        self.watch(self.woken, READ, self.signalled)

    def at(self, seconds, callback):
        """Calls `callback` once in `seconds`; `drop` what this returns to change one's mind."""
        self.made += 1
        timer = [time.monotonic() + seconds, self.made, callback]
        heapq.heappush(self.timers, timer)
        return timer

    @staticmethod
    def drop(timer):
        if timer:
            timer[2] = None

    def watch(self, file, events, callback):
        try:
            self.selector.modify(file.fileno(), events, callback)
        except KeyError:
            self.selector.register(file.fileno(), events, callback)

    def unwatch(self, file):
        try:
            self.selector.unregister(file.fileno())
        except (KeyError, ValueError):
            pass

    def close(self, file):
        self.unwatch(file)
        file.close()

    @staticmethod
    def call(callback):
        """Calls it; whether it went well. The person is told an error's type, never its text: it could hold what is
        never logged."""
        try:
            callback()
            return True
        except Exception as e:
            leave("error", type(e).__name__)
            return False

    def turn(self):
        while self.timers and self.timers[0][2] is None:
            heapq.heappop(self.timers)
        wait = max(self.timers[0][0] - time.monotonic(), 0) if self.timers else None
        for key, _ in self.selector.select(wait):
            if self.selector.get_map().get(key.fd) is not key:
                continue  # closed, or watched for something else, by another callback of this turn
            if not self.call(key.data) and self.selector.get_map().get(key.fd) is key:
                self.selector.unregister(key.fd)  # not called again and again
        while self.timers and self.timers[0][0] <= time.monotonic():
            callback = heapq.heappop(self.timers)[2]
            if callback:
                self.call(callback)

    def signalled(self):
        numbers = self.woken.recv(4096)
        if any(n in numbers for n in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)):
            self.call(self.on_stop)
        for child in list(self.children):
            self.call(child.reap)

    def stop_group(self, group):
        """SIGTERM to a process group, then SIGKILL to what is left of it."""
        def kill():
            del self.groups[group]
            signal_group(group, signal.SIGKILL)
        if group not in self.groups and signal_group(group, signal.SIGTERM):
            self.groups[group] = self.at(self.kill, kill)

    def group_ended(self, group):
        """The group's first process has ended: what it left behind is stopped too."""
        if signal_group(group, 0):
            self.stop_group(group)
        else:
            self.drop(self.groups.pop(group, None))


def signal_group(group, number):
    """Whether the group is there to receive it."""
    try:
        os.killpg(group, number)
        return True
    except OSError:
        return False


class Child:
    """A process the helper started, in a group of its own: `given` goes to its standard input; `ended(code, output)`
    is called when it has ended, `over()` when it writes more than `limit`. Its standard error is dropped."""

    def __init__(self, loop, argv, given, limit, ended, over=None, **how):
        self.loop, self.given, self.limit, self.ended, self.over = loop, given, limit, ended, over
        self.output = bytearray()
        self.process = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                        bufsize=0, start_new_session=True, **how)
        self.pid = self.process.pid
        os.set_blocking(self.process.stdin.fileno(), False)
        os.set_blocking(self.process.stdout.fileno(), False)
        loop.children.add(self)
        loop.watch(self.process.stdout, READ, self.read)
        self.write()

    def write(self):
        pipe = self.process.stdin
        try:
            while self.given:
                self.given = self.given[os.write(pipe.fileno(), self.given):]
        except BlockingIOError:
            self.loop.watch(pipe, WRITE, self.write)
            return
        except OSError:
            pass  # it does not read it
        self.loop.close(pipe)

    def read(self):
        pipe = self.process.stdout
        try:
            while len(self.output) <= self.limit:
                chunk = os.read(pipe.fileno(), 65536)
                if not chunk:
                    self.loop.close(pipe)
                    return
                self.output += chunk
        except BlockingIOError:
            return
        self.loop.close(pipe)
        if self.over:
            self.over()

    def reap(self):
        code = self.process.poll()
        if code is None:
            return
        self.loop.children.discard(self)
        if not self.process.stdout.closed:
            self.read()  # what it wrote last; a process it left behind may still hold the pipe
        for pipe in (self.process.stdin, self.process.stdout):
            if not pipe.closed:
                self.loop.close(pipe)
        self.ended(code, bytes(self.output))


# ---- one connection, one request, one answer

class Connection:
    def __init__(self, helper, sock):
        sock.setblocking(False)
        self.helper, self.loop, self.sock = helper, helper.loop, sock
        self.data, self.bodyless, self.until = b"", False, None
        self.timer = self.loop.at(helper.times["headers"], self.close)
        helper.connections.add(self)
        self.loop.watch(sock, READ, self.read)

    def read(self):
        try:
            chunk = self.sock.recv(65536)
        except BlockingIOError:
            return
        except OSError:
            chunk = b""
        if not chunk:
            self.close()
            return
        self.data += chunk
        try:
            asked = read_request(self.data)
            if not asked:
                return
            self.data = b""  # anything after the head, a body or another request, is never looked at
            self.bodyless = asked[0] == "HEAD"
            self.loop.drop(self.timer)
            self.until = time.monotonic() + self.helper.times["answer"]
            self.timer = self.loop.at(self.helper.times["answer"] - EARLY, self.late)
            self.loop.watch(self.sock, READ, self.left)
            self.helper.serve(self, *asked)
        except Refused as no:
            self.refuse(no)

    def left(self):
        """Something came while the request waits: the page left, or a body, which nobody reads."""
        if self.gone():
            self.close()
        else:
            self.loop.unwatch(self.sock)

    def gone(self):
        """Whether the page closed its side, or had its answer."""
        try:
            return self.sock is None or self.sock.recv(1, socket.MSG_PEEK) == b""
        except BlockingIOError:
            return False
        except OSError:
            return True

    def late(self):
        """The request's eight seconds are over, or Ergana cannot say now: the page asks again soon."""
        self.answer(200, {"machine": machine(), "counting": {}})

    def refuse(self, no):
        self.answer(no.status, no.body)

    def answer(self, status, body, headers=()):
        """Sends the one answer: an object, a script's own bytes, or None for no body. Whether the page was there."""
        if self.gone():
            self.close()
            return False
        lines = ["HTTP/1.1 %d %s" % (status, REASONS[status]), "Connection: close", "Vary: Origin",
                 "Access-Control-Allow-Origin: " + self.helper.origin]
        if body is not None:
            body = body if isinstance(body, bytes) else json.dumps(body).encode("ascii")
            lines += ["Content-Type: application/json; charset=utf-8", "Cache-Control: no-store",
                      "Content-Length: %d" % len(body)]
        lines.extend(headers)
        self.data = memoryview("\r\n".join(lines + ["", ""]).encode("ascii") + (b"" if self.bodyless else body or b""))
        self.loop.drop(self.timer)
        self.timer = self.loop.at(SEND, self.close)
        self.send()
        return True

    def send(self):
        try:
            while self.data:
                self.data = self.data[self.sock.send(self.data):]
        except BlockingIOError:
            self.loop.watch(self.sock, WRITE, self.send)
            return
        except OSError:
            pass
        self.close()

    def close(self):
        if self.sock is None:
            return
        self.loop.drop(self.timer)
        self.loop.close(self.sock)
        self.sock, self.data = None, b""
        self.helper.connections.discard(self)
        self.helper.welcome()


class Request:
    """A `GET /widgets/<read>` that passed every check the helper makes alone."""

    def __init__(self, connection, asked, says):
        self.connection, self.read, self.expires = connection, asked["read"], says["e"]
        self.given = dict(asked, workspace=says["s"])
        spans = [(c["start"], c["end"]) for c in asked["columns"]]
        until = asked["until"]
        if asked["running"]:  # a running period's end is now, which moves with each request
            until, spans[-1] = None, spans[-1][:1]
        self.key = (says["s"], self.read, asked["view"], asked["zone"], asked["first"], asked["last"], until,
                    tuple(spans))


class Check:
    """The sign-in and Ergana's check of one ticket, shared by the requests that carry it while it waits its turn and
    runs (section 5, step 4). Its verdict: True, a Refused, or None when nobody can say now. Its place, one of ASKS, is
    its process's: the sign-in, then the call."""

    def __init__(self, helper, key, ticket, says):
        self.helper, self.loop, self.key, self.ticket, self.says = helper, helper.loop, key, ticket, says
        self.waiting, self.settled, self.call, self.timer = [], False, None, None

    def wanted(self):
        """Whether a page still waits for it."""
        return any(not request.connection.gone() for request in self.waiting)

    def start(self):
        self.timer = self.loop.at(self.helper.times["sign_in"], self.slow)
        self.sign_in = self.child([SIGN_IN, "header", self.says["s"], SIGN_IN_BUDGET],
                                  b"", self.signed_in)

    def child(self, command, given, ended):
        """Its next process, in a place, or None: it cannot be started."""
        try:
            child = Child(self.loop, [PYTHON, "-I"] + command, given, 65536, ended)
        except OSError:
            self.settle(None)
            return None
        self.helper.asking += 1
        return child

    def slow(self):
        # SIGTERM to all of it, the `security` that waits for a locked Keychain included, never SIGKILL: between the
        # renewal of a sign-in and its store both ignore SIGTERM (ergana-auth.py), for stopping either would lose the
        # new one. They then end by themselves.
        signal_group(self.sign_in.pid, signal.SIGTERM)
        self.settle(None)

    def signed_in(self, code, output):
        self.helper.asking -= 1
        if not self.settled:
            self.loop.drop(self.timer)
            self.ask(code, output.strip())  # before the next one has the place
        self.helper.next_checks()

    def ask(self, code, token):
        if code != 0 and uprooted():  # nobody was asked who is signed in
            self.settle(None)
            self.helper.give_up()
            return
        if code != 0 or not token:
            self.settle(Refused(401, "not_signed_in"))
            return
        if not self.wanted():
            self.settle(None)
            return
        left = max(request.connection.until for request in self.waiting) - time.monotonic()
        self.timer = self.loop.at(left, self.late)
        given = {"ticket": self.ticket, "helper": self.helper.run, "sign_in": token.decode("latin-1"), "seconds": left}
        self.call = self.child([SELF, "check"], json.dumps(given).encode("ascii"), self.answered)

    def late(self):
        self.stop()
        self.settle(None)

    def stop(self):
        if self.call and self.call.process.returncode is None:
            self.call.process.kill()

    def answered(self, code, output):
        self.helper.asking -= 1
        self.judge(code, output)
        self.helper.next_checks()

    def judge(self, code, output):
        try:
            status, yes = json.loads(output) if code == 0 else (None, None)
        except (ValueError, TypeError):
            status = yes = None
        if status == 200 and yes is True:
            self.settle(True)
        else:
            self.settle(Refused(403, "ticket_refused") if status in (200, 401, 403, 404) else None)

    def settle(self, verdict):
        if self.settled:
            return
        self.settled = True
        self.loop.drop(self.timer)
        self.helper.checked(self, verdict)


class Run:
    """One run of a script, for every request of its key (section 6)."""
    FAILED = (502, {"error": "script_failed"})

    def __init__(self, helper, request):
        self.helper, self.loop, self.key, self.read, self.given = \
            helper, helper.loop, request.key, request.read, request.given
        self.waiting, self.outcome, self.taken = [], None, False
        self.child = self.timer = None

    def join(self, connection):
        if self.outcome:  # stopped, its process not ended yet
            self.taken |= connection.answer(*self.outcome)
        else:
            self.waiting.append(connection)

    def start(self):
        folder = os.path.join(self.helper.widgets, self.read)
        env = {name: os.environ[name] for name in ("PATH", "HOME", "LANG") if name in os.environ}
        env["TZ"] = self.given["zone"]
        self.child = Child(self.loop, ["python3", "-I", os.path.join(folder, "read.py")],
                           json.dumps(self.given).encode("ascii"), MAX_ANSWER, self.ended, self.stop,
                           cwd=folder, env=env)
        self.timer = self.loop.at(self.helper.times["run"], self.stop)

    def stop(self):
        """Sixty seconds are over, the output is over its limit, or the helper stops."""
        self.settle(self.FAILED)
        self.loop.stop_group(self.child.pid)

    def ended(self, code, output):
        self.loop.drop(self.timer)
        self.loop.group_ended(self.child.pid)
        self.settle((200, output) if code == 0 and is_answer(output) else self.FAILED)
        self.helper.ran(self)

    def settle(self, outcome):
        if self.outcome:
            return
        self.outcome = outcome
        for connection in self.waiting:
            self.taken |= connection.answer(*outcome)
        self.waiting = []


class Helper:
    def __init__(self, found, listener, folder, names):
        self.origin, self.times, self.listener = found["origin"], found, listener
        self.port = found["port"]
        self.host = "%s:%d" % (ADDRESS, found["port"])
        self.widgets = os.path.join(ergana_folder(), "widgets")
        self.run = base64.urlsafe_b64encode(os.urandom(24)).decode("ascii")  # never written anywhere
        self.loop = Loop(found["kill"])
        self.loop.on_stop = self.stop
        self.connections, self.stopping = set(), False
        self.checks, self.turns, self.asking, self.held = {}, deque(), 0, {}
        self.runs, self.queue, self.running, self.kept = {}, deque(), 0, {}
        self.folder, self.version = folder, version()
        self.name, self.names, self.known, self.alone = None, set(names), set(), None

    def work(self):
        """Answers until it is stopped. Whether it could: not when its own file cannot be written."""
        if not self.name_file():
            return False
        forget()
        self.tick()
        self.welcome()
        while not self.stopping or self.running or self.loop.groups:
            self.loop.turn()
        return True

    # ---- connections and routes

    def welcome(self):
        if not self.stopping and len(self.connections) < MAX_CONNECTIONS:
            self.loop.watch(self.listener, READ, self.accept)

    def accept(self):
        while len(self.connections) < MAX_CONNECTIONS:
            try:
                sock, _ = self.listener.accept()
            except BlockingIOError:
                return
            except OSError:  # no file left for it: later, not at once again
                self.loop.at(1, self.welcome)
                break
            Connection(self, sock)
        self.loop.unwatch(self.listener)

    def serve(self, connection, method, target, headers):
        """The checks of section 5, in their order: the first to fail answers and nothing after it is done."""
        if headers.get("host") != self.host:
            raise Refused(421, "host_refused")
        if headers.get("origin") != self.origin:
            raise Refused(403, "origin_refused")
        path, _, query = target.partition("?")
        widget = re.fullmatch(r"/widgets/([^/]+)", path)
        if method not in ("GET", "OPTIONS") or not (widget or path == "/hello"):
            raise Refused(404, "not_found")
        if method == "OPTIONS":
            connection.answer(204, None, ("Access-Control-Allow-Methods: GET",
                                          "Access-Control-Allow-Headers: Authorization", "Access-Control-Max-Age: 600"))
            return
        if not widget:
            connection.answer(200, {"run": self.run, "machine": machine()})
            return
        read = widget.group(1)
        if not READ_NAME.fullmatch(read) or not os.path.isdir(os.path.join(self.widgets, read)):
            raise Refused(404, "unknown_read")
        asked = read_query(read, query)
        ticket, says = read_ticket(headers.get("authorization", ""), self.run, self.port)
        self.check(ticket, says, Request(connection, asked, says))

    # ---- the ticket

    def check(self, ticket, says, request):
        import hashlib  # here: a helper no page asks never loads it
        key = hashlib.sha256(ticket.encode("ascii")).digest()
        if key in self.held:  # its expiry was looked at: it is the ticket's own
            self.passed(request)
            return
        check = self.checks.get(key)
        if not check:
            check = self.checks[key] = Check(self, key, ticket, says)
            self.turns.append(check)
        check.waiting.append(request)
        self.next_checks()

    def next_checks(self):
        """Starts the checks whose turn it is, in the order of arrival; one no page waits for any more is dropped."""
        for check in [c for c in self.turns if not c.wanted()]:
            self.turns.remove(check)
            check.settle(None)
        while self.turns and self.asking < ASKS and not self.stopping:
            self.turns.popleft().start()

    def checked(self, check, verdict):
        del self.checks[check.key]
        if verdict is True and check.says["e"] > time.time():
            self.held[check.key] = check.says["e"]
        for request in check.waiting:
            if verdict is True:
                self.passed(request)
            elif verdict:
                request.connection.refuse(verdict)
            else:
                request.connection.late()

    # ---- the scripts

    def passed(self, request):
        """The ticket is the person's: the script's file, then its run."""
        connection = request.connection
        if connection.gone():
            return
        if request.expires <= time.time():
            connection.refuse(Refused(403, "ticket_refused"))
            return
        problem = file_problem(self.widgets, request.read)
        if problem:
            connection.refuse(Refused(500, "script_refused", problem=problem))
            return
        if request.key in self.kept:
            outcome, timer = self.kept.pop(request.key)
            self.loop.drop(timer)
            connection.answer(*outcome)
            return
        run = self.runs.get(request.key)
        if not run:
            run = self.runs[request.key] = Run(self, request)
            self.queue.append(run)
        run.join(connection)
        self.next_runs()

    def next_runs(self):
        while self.queue and self.running < PLACES and not self.stopping:
            run = self.queue.popleft()
            problem = file_problem(self.widgets, run.read)
            try:
                if not problem:
                    run.start()
                    self.running += 1
                    continue
                outcome = (500, {"error": "script_refused", "problem": problem})
            except OSError:  # no python3 on the PATH
                outcome = Run.FAILED
            del self.runs[run.key]
            run.settle(outcome)

    def ran(self, run):
        """The run's process has ended: its place is free, and an outcome nobody took is kept for the next request."""
        del self.runs[run.key]
        self.running -= 1
        if not run.taken:
            self.kept[run.key] = (run.outcome, self.loop.at(self.times["kept"], lambda: self.kept.pop(run.key)))
        self.next_runs()

    # ---- the sessions, and the end

    def name_file(self):
        """This helper's file, under the computer's name of now: a Mac changes it with its network, and a person may
        remove the folder. Whether it is there."""
        name = machine()
        pid, theirs, _, port = read_helper_file(helper_file(self.folder, name))
        if name == self.name and pid == os.getpid():
            return True
        # Another helper took the file: an older one, or one on another port (a session of the plugin up to 0.36.0
        # started it on 47615 beside this one) is stopped; a newer one stops this one in its turn.
        if pid and pid != os.getpid() and outdated(theirs, port, self.version, self.port) and is_helper(pid):
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass  # it has just ended by itself
        self.remove_file()
        self.names.add(file_name(name, ""))
        says = {"pid": os.getpid(), "version": self.version, "names": sorted(self.names), "port": self.port}
        self.name = name if put(helper_file(self.folder, name), json.dumps(says)) else None
        return self.name is not None

    def remove_file(self):
        if self.name and read_helper_file(helper_file(self.folder, self.name))[0] == os.getpid():
            os.remove(helper_file(self.folder, self.name))

    def tick(self):
        """Once a minute: the sessions that ended, and the helper's own end ten minutes after the last one."""
        if uprooted():
            self.give_up()
            return
        self.loop.at(self.times["tick"], self.tick)
        now = time.time()
        self.held = {key: expires for key, expires in self.held.items() if expires > now}
        if self.sessions():
            self.alone = None
        elif self.alone is None:
            self.alone = time.monotonic()
        elif time.monotonic() - self.alone >= self.times["idle"]:
            self.stop()
            return
        if not self.name_file():
            leave("folder")

    def sessions(self):
        """Whether a session of this computer runs; the files of those that ended are removed, never another
        computer's (the folder may be shared with a container). A process's start is looked at once, the first time: a
        number is not given again within a minute, and a laptop that slept may have moved a container's clock."""
        running = set()
        try:
            for name in os.listdir(self.folder):
                m = SESSION_FILE.fullmatch(name)
                if not m or m.group(1) not in self.names:
                    continue
                path, pid = os.path.join(self.folder, name), int(m.group(2))
                if lives(pid) if name in self.known else is_session(path, pid):
                    running.add(name)
                else:
                    os.remove(path)
        except OSError:
            pass  # the folder is gone: no session in it
        self.known = running
        return bool(running)

    def give_up(self):
        """Its own files are gone: it ends, and this computer's sessions are registered no more, so that the next end
        of a turn starts the installed one (widgets-session.sh, "missing"). It stops first: a session that registers
        meanwhile finds the port free."""
        self.stop()
        try:
            for name in os.listdir(self.folder):
                m = SESSION_FILE.fullmatch(name)
                if m and m.group(1) in self.names:
                    os.remove(os.path.join(self.folder, name))
        except OSError:
            pass  # the folder is gone, or a session has just removed its file

    def stop(self):
        """Nothing more is taken; the running scripts are stopped as at sixty seconds. A page whose request is cut
        asks the next helper. A sign-in being taken ends by itself."""
        if self.stopping:
            return
        self.stopping = True
        self.loop.at(self.times["kill"] + 2, lambda: os._exit(0))  # a process that cannot be stopped does not hold it
        self.loop.close(self.listener)
        for connection in list(self.connections):
            connection.close()
        for check in self.checks.values():
            check.stop()
        for run in list(self.runs.values()):
            if run.child:
                run.stop()
        self.remove_file()


# ---- the commands

def serve(found):
    os.umask(0o077)
    if not installed(os.path.join(ergana_folder(), "widgets")):
        return 0
    folder = helper_folder()
    if not folder:
        leave("folder")
        return 1
    try:
        listener = listen(found["port"])
    except OSError as e:
        if e.errno != errno.EADDRINUSE:
            raise
        sys.stderr.write(say("widgets.port_taken") % found["port"] + "\n")
        if holder(found, folder) != "helper":
            leave("port", str(found["port"]))
        return 1
    os.chdir("/")  # the folder it was started from is not its own to hold
    if Helper(found, listener, folder, json.loads(os.environ.get("ERGANA_WIDGETS_NAMES") or "[]")).work():
        return 0
    leave("folder")
    return 1


def say(key):
    """The line `key` of texts.py, loaded by its path: `python3 -I` keeps this folder off sys.path."""
    scope = {"__name__": "ergana_texts"}
    with open(os.path.join(HERE, "texts.py"), encoding="utf-8") as f:
        exec(compile(f.read(), "texts.py", "exec"), scope)  # no __pycache__ in the plugin's folder
    return scope["say"](key)


def check_ticket(found):
    """One POST to Ergana with the person's sign-in; prints [status, whether it is a yes]. No redirect is followed:
    the sign-in goes nowhere else."""
    import urllib.error
    import urllib.request

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    given = json.load(sys.stdin)
    request = urllib.request.Request(
        found["origin"] + CHECK_PATH,
        data=json.dumps({"ticket": given["ticket"], "helper": given["helper"], "port": found["port"]}).encode(),
        headers={"Authorization": "Bearer " + given["sign_in"], "Content-Type": "application/json",
                 "Accept": "application/json"})
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=given["seconds"]) as r:
            status, body = r.status, r.read(65536)
    except urllib.error.HTTPError as e:
        status, body = e.code, b""
    try:
        yes = json.loads(body.decode("utf-8"))
        yes = yes["helper"] == given["helper"] and all(isinstance(yes[k], str) and yes[k]
                                                       for k in ("person", "workspace"))
    except (ValueError, KeyError, TypeError):
        yes = False
    print(json.dumps([status, yes]))
    return 0


def command_line(pid):
    """A process's command line, or an empty one."""
    try:
        with open("/proc/%d/cmdline" % pid, "rb") as f:
            return f.read().replace(b"\0", b" ").decode("utf-8", "replace").strip()
    except OSError:
        return ps("command=", pid)


def is_helper(pid):
    """Whether a helper's file names a process that is one, and not what has the number since."""
    return bool(pid and HELPER_LINE.search(command_line(pid)))


def older(theirs, ours):
    """Whether one version comes before another; one that is no version is left alone."""
    def parts(text):
        return [int(p) for p in text.split(".")] if re.fullmatch(r"[0-9]{1,9}(\.[0-9]{1,9}){2}", text) else None
    a, b = parts(theirs), parts(ours)
    return bool(a and b and a < b)


def outdated(theirs, their_port, ours, our_port):
    """Whether a helper of version `theirs` on `their_port` gives way to one of `ours` on `our_port`: it is older, or
    it is not newer and listens on another port (the plugin moved it)."""
    return older(theirs, ours) or (their_port != our_port and not older(ours, theirs))


def replace(found, folder, pid, theirs, port):
    """Stops this computer's helper when it gives way to this plugin's (`outdated`), wherever it listens; whether it
    has ended and the port is free then."""
    if not pid or not outdated(theirs, port, version(), found["port"]) or not is_helper(pid):
        return False
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        pass  # it has just ended by itself
    until = time.monotonic() + found["kill"] + 3
    while lives(pid) or holder(found, folder):
        if time.monotonic() > until:
            return False
        time.sleep(0.05)
    return True


def session(found, claude):
    os.umask(0o077)
    if claude <= 1 or not installed(os.path.join(ergana_folder(), "widgets")):
        return 0
    folder = helper_folder()
    # Written again when it is there: its date is this session's, not that of one long gone with the same number.
    if not folder or not put(os.path.join(folder, file_name(machine(), ".%d.session" % claude)), ""):
        leave("folder")
        return 1
    pid, theirs, names, port = read_helper_file(helper_file(folder, machine()))
    who = holder(found, folder)
    # An older helper is stopped first, even one that listens on another port: never two, each taking the file.
    if not replace(found, folder, pid, theirs, port) and who:
        if who == "helper":
            forget("port", "folder")
        else:
            leave("port", str(found["port"]))
        return 0
    subprocess.Popen([PYTHON, "-I", SELF, "serve"], cwd="/", start_new_session=True,
                     env=dict(os.environ, ERGANA_WIDGETS_NAMES=json.dumps(names)),
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return 0


def main(args):
    found = settings(os.environ)
    if args == ["problem"]:
        return tell(found)
    if args == ["check"]:
        return check_ticket(found)
    try:
        if args == ["serve"]:
            return serve(found)
        if len(args) == 2 and args[0] == "session" and re.fullmatch("[0-9]{1,10}", args[1]):
            return session(found, int(args[1]))
    except Exception as e:
        leave("error", type(e).__name__)
        return 1
    sys.stderr.write("usage: widgets-helper.py <serve | session <pid> | problem>\n")
    return 2


if __name__ == "__main__":
    try:
        code = main(sys.argv[1:])
    except Exception:
        code = 1  # not a word: an error's text could hold what is never logged
    sys.exit(code)
