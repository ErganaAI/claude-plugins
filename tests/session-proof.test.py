#!/usr/bin/env python3
"""plugins/ergana/scripts/session-proof.py (and session-proof.sh) against fakes:

    python3 tests/session-proof.test.py

A fake ps, sysctl and ioreg on PATH (the macOS path), a fake /proc root (the Linux path; ERGANA_PROOF_ROOT is read
only with ERGANA_AUTH_TEST=1) and a loopback fake Ergana. Each case checks what was sent and the records left, and
that nothing is sent when the judgement is unsure. Every pid here is a fake's, never a real session's process.
"""
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler

sys.dont_write_bytecode = True
import loopback  # noqa: E402
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "plugins", "ergana", "scripts")
PROOF = os.path.join(SCRIPTS, "session-proof.py")
TMP = tempfile.mkdtemp()
HOME, BIN, STATE = (os.path.join(TMP, d) for d in ("home", "bin", "state"))
SESSIONS = os.path.join(STATE, "ergana", "sessions")
LOG = os.path.join(STATE, "ergana", "session-proof.log")
PS, BOOTF, HOSTF = (os.path.join(TMP, f) for f in ("ps.table", "boot", "host"))
EMPTY_ROOT = os.path.join(TMP, "noproc")  # no /proc under it: the macOS path, on Linux too
HOST, BOOT = "HOST-UUID-1", "BOOT-UUID-1"
ME = 4242  # this session's Claude, in the fakes
GONE = 5000000  # above any pid_max (Linux: 4194304, macOS: 99999): the fakes' other pids never exist on the host
START = "Tue Dec 22 15:59:28 2026"
failed = []


def check(name, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else ": %s" % (detail,)))
    if not cond:
        failed.append(name)


def default_answer(a):
    return {"own": "stored", "ended": [{"session_id": e["session_id"], "answer": "ended"} for e in a["ended"]]}


class Fake:
    """Ergana: answers session_process with `answer(arguments)` as structuredContent, or a JSON-RPC error."""

    def __init__(self):
        self.calls, self.unknown, self.answer = [], False, default_answer
        outer = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
                if body.get("method") == "tools/call":
                    outer.calls.append(body["params"]["arguments"])
                if outer.unknown:
                    data = {"jsonrpc": "2.0", "id": 1, "error": {"code": -32602, "message": "Unknown tool: session_process"}}
                else:
                    sc = outer.answer(body["params"]["arguments"])
                    data = {"jsonrpc": "2.0", "id": 1, "result": {
                        "content": [{"type": "text", "text": json.dumps(sc)}], "structuredContent": sc}}
                raw = json.dumps(data).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.httpd = loopback.Server(("127.0.0.1", 0), H)
        self.httpd.daemon_threads = True
        self.origin = "http://127.0.0.1:%d" % self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()


srv = Fake()
cfg = os.path.join(HOME, ".config", "ergana", "127.0.0.1_%d" % srv.httpd.server_address[1])
os.makedirs(cfg, mode=0o700)
with open(os.path.join(cfg, "acme"), "w") as f:
    json.dump({"access": "T", "refresh": "R", "expires_at": int(time.time()) + 86400, "origin": srv.origin}, f)
REPO = os.path.join(TMP, "repo")
subprocess.run(["git", "init", "-q", REPO], check=True)
with open(os.path.join(REPO, ".ergana"), "w") as f:
    f.write("workspace = acme\n")

# ps prints the table's lines for the pids asked (its last argument), and another date format unless LC_ALL=C and
# TZ=UTC0, as a French Mac does. It exits 1 when it prints nothing, as the real one.
FAKE_PS = ('#!/bin/sh\nfor a; do last=$a; done\nout=$(for p in $(printf %s "$last" | tr , " "); do\n'
           '  grep "^ *$p " "$FAKE_PS"; done)\n[ -n "$out" ] || exit 1\n'
           'if [ "$LC_ALL" = C ] && [ "$TZ" = UTC0 ]; then printf "%s\\n" "$out"\n'
           'else printf "%s\\n" "$out" | sed "s/Dec/déc./"; fi\n')
os.makedirs(BIN)
os.makedirs(EMPTY_ROOT)
for name, body in {"ps": FAKE_PS, "sysctl": '#!/bin/sh\ncat "$FAKE_BOOT"\n',
                   "ioreg": '#!/bin/sh\nprintf \'  | "IOPlatformUUID" = "%s"\\n\' "$(cat "$FAKE_HOST")"\n'}.items():
    with open(os.path.join(BIN, name), "w") as f:
        f.write(body)
    os.chmod(os.path.join(BIN, name), 0o755)


def facts(boot=BOOT, host=HOST):
    with open(BOOTF, "w") as f:
        f.write(boot + "\n")
    with open(HOSTF, "w") as f:
        f.write(host)


def table(rows):
    with open(PS, "w") as f:
        for pid, st, start in rows:
            f.write("%5d %-4s %s\n" % (pid, st, start))


def env(**over):
    e = {"PATH": BIN + os.pathsep + os.environ["PATH"], "HOME": HOME, "ERGANA_AUTH_TEST": "1",
         "ERGANA_AUTH_KEYCHAIN": "0", "ERGANA_ORIGIN": srv.origin, "XDG_STATE_HOME": STATE, "CLAUDE_PROJECT_DIR": REPO,
         "FAKE_PS": PS, "FAKE_BOOT": BOOTF, "FAKE_HOST": HOSTF, "ERGANA_PROOF_ROOT": EMPTY_ROOT,
         "ERGANA_PROOF_WAIT": "0", "LC_ALL": "C", "TZ": "UTC"}
    for k, v in over.items():
        if v is None:
            e.pop(k, None)
        else:
            e[k] = v
    return e


def run(mode, sid="own", owner=ME, workspace="acme", **over):
    hook = json.dumps({"session_id": sid, "cwd": REPO, "hook_event_name": "SessionStart"})
    argv = [sys.executable, "-I", PROOF, mode] + ([str(owner), workspace] if mode == "start" else [])
    return subprocess.run(argv, input=hook, capture_output=True, text=True, env=env(**over), timeout=60)


def record(sid):
    try:
        with open(os.path.join(SESSIONS, sid)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def records():
    return sorted(os.listdir(SESSIONS)) if os.path.isdir(SESSIONS) else []


def digest(host, boot, ns, pid, start):
    return hashlib.sha256("|".join([host, boot, ns, str(pid), start]).encode()).hexdigest()


def put(sid, pid, start=START, boot=BOOT, host=HOST, ns="", workspace="acme", at=None, sent=True):
    os.makedirs(SESSIONS, exist_ok=True)
    rec = {"workspace": workspace, "pid": pid, "start": start, "boot": boot, "ns": ns, "host": host,
           "process": digest(host, boot, ns, pid, start), "sent": sent, "at": time.time() if at is None else at}
    with open(os.path.join(SESSIONS, sid), "w") as f:
        json.dump(rec, f)


def fresh(rows=()):
    shutil.rmtree(STATE, ignore_errors=True)
    srv.calls.clear()
    srv.unknown, srv.answer = False, default_answer
    facts()
    table([(ME, "Ss", START)] + list(rows))


def ended(i=-1):
    return [(e["session_id"], e["reason"]) for e in srv.calls[i]["ended"]] if srv.calls else None


def silent(name, p):
    check(name + ": silent", p.stdout == "" and p.stderr == "" and p.returncode == 0, (p.returncode, p.stdout, p.stderr))


# --- this session's own record ----------------------------------------------------------------------------------
fresh()
p = run("start")
rec = record("own") or {}
want = digest(HOST, BOOT, "", ME, START)
check("own: process is sha256(host|boot|ns|pid|start)", rec.get("process") == want, (rec, p.stderr))
check("own: workspace, pid, start, boot, host", [rec.get(k) for k in ("workspace", "pid", "start", "boot", "host")]
      == ["acme", ME, START, BOOT, HOST], rec)
check("own: private file in private folders", bool(rec) and stat.S_IMODE(os.stat(os.path.join(SESSIONS, "own")).st_mode)
      == 0o600 and stat.S_IMODE(os.stat(SESSIONS).st_mode) == 0o700, records())
check("own: stored, so marked sent", rec.get("sent") is True, rec)
check("own: one call, its process, nothing ended", len(srv.calls) == 1 and srv.calls[0].get("process") == want
      and srv.calls[0].get("ended") == [], srv.calls)
check("own: only the hash leaves the machine", not any(s in json.dumps(srv.calls) for s in (HOST, BOOT, START, str(ME))),
      srv.calls)
silent("own", p)


# --- judgements -------------------------------------------------------------------------------------------------
def judged(name, rows, want, **kw):
    fresh(rows)
    put("old", GONE + 100, **kw)
    run("start")
    check(name, ended() == want, srv.calls)


judged("alive: same start, nothing ended", [(GONE + 100, "S", START)], [])
check("alive: its record kept", "old" in records(), records())
judged("pid reused: another start", [(GONE + 100, "S", "Tue Dec 22 16:30:00 2026")], [("old", "process_gone")])
check("pid reused: record deleted once ended", "old" not in records(), records())
judged("pid gone", [], [("old", "process_gone")])
judged("zombie", [(GONE + 100, "Z", START)], [("old", "process_gone")])
judged("reboot", [(GONE + 100, "S", START)], [("old", "reboot")], boot="BOOT-UUID-0")
# ps blind to a live process (a sandbox): the kernel still has its pid, so unknown, never gone.
fresh()
put("hidden", os.getpid())
run("start")
check("a live pid ps does not show: nothing sent", ended() == [] and "hidden" in records(), (srv.calls, records()))
judged("another host: unknown, not sent", [], [], host="HOST-UUID-9")
check("another host: record kept", "old" in records(), records())
judged("an empty host: unknown", [], [], host="")
judged("another pid namespace: unknown", [], [], ns="pid:[4026532000]")

fresh()
put("old", GONE + 100)
os.rename(os.path.join(BIN, "ps"), os.path.join(TMP, "ps.away"))
p = run("start", PATH=BIN)  # no ps anywhere on PATH
os.rename(os.path.join(TMP, "ps.away"), os.path.join(BIN, "ps"))
check("ps missing: nothing sent, nothing written", srv.calls == [] and records() == ["old"], (srv.calls, records()))
check("ps missing: logged", os.path.exists(LOG), LOG)
silent("ps missing", p)

fresh()
table([(GONE + 100, "S", START)])  # ps answers without this session's own process: broken, or blind to it
put("old", GONE + 100)
run("start")
check("ps without own process: nothing sent", srv.calls == [] and records() == ["old"], (srv.calls, records()))

# French locale and Paris time: what one session writes, the next reads the same.
fresh([(GONE + 100, "S", START)])
run("start", sid="fr", owner=GONE + 100, LC_ALL="fr_FR.UTF-8", LANG="fr_FR.UTF-8", TZ="Europe/Paris")
srv.calls.clear()
run("start")
check("French locale: writer and reader agree, alive", ended() == [] and "fr" in records(), (srv.calls, records()))

# The Linux path: a fake /proc root. ps is never run where /proc is.
fresh()
lin = os.path.join(TMP, "linux")
NS = "pid:[4026531836]"
LH = "lhost|" + os.uname().nodename  # the machine-id and the hostname


def proc_stat(pid, state, start):
    os.makedirs(os.path.join(lin, "proc", str(pid)), exist_ok=True)
    fields = [state, "1"] + ["0"] * 17 + [str(start)] + ["0"] * 10
    with open(os.path.join(lin, "proc", str(pid), "stat"), "w") as f:
        f.write("%s (claude (x) y) %s\n" % (pid, " ".join(fields)))


os.makedirs(os.path.join(lin, "proc", "sys", "kernel", "random"))
os.makedirs(os.path.join(lin, "proc", "self", "ns"))
os.makedirs(os.path.join(lin, "etc"))
with open(os.path.join(lin, "proc", "sys", "kernel", "random", "boot_id"), "w") as f:
    f.write("lboot\n")
with open(os.path.join(lin, "etc", "machine-id"), "w") as f:
    f.write("lhost\n")
os.symlink(NS, os.path.join(lin, "proc", "self", "ns", "pid"))
proc_stat("self", "R", 1)
proc_stat(ME, "S", 5000)
proc_stat(100, "S", 777)
proc_stat(101, "Z", 778)
put("alive", 100, start="777", boot="lboot", host=LH, ns=NS)
put("zomb", 101, start="778", boot="lboot", host=LH, ns=NS)
put("gone", 102, start="779", boot="lboot", host=LH, ns=NS)
os.rename(os.path.join(BIN, "ps"), os.path.join(TMP, "ps.away"))
run("start", ERGANA_PROOF_ROOT=lin)
os.rename(os.path.join(TMP, "ps.away"), os.path.join(BIN, "ps"))
check("linux: zombie and gone ended, the live one kept",
      sorted(ended() or []) == [("gone", "process_gone"), ("zomb", "process_gone")] and "alive" in records(), srv.calls)
rec = record("own") or {}
check("linux: own record from /proc", [rec.get(k) for k in ("start", "boot", "host", "ns")] == ["5000", "lboot", LH, NS],
      rec)
# /proc/<pid> exists but its stat cannot be read (here a folder, so root fails too): unknown, nothing sent.
fresh()
os.makedirs(os.path.join(lin, "proc", "103", "stat"))
put("unreadable", 103, start="780", boot="lboot", host=LH, ns=NS)
os.rename(os.path.join(BIN, "ps"), os.path.join(TMP, "ps.away"))
run("start", ERGANA_PROOF_ROOT=lin)
os.rename(os.path.join(TMP, "ps.away"), os.path.join(BIN, "ps"))
shutil.rmtree(os.path.join(lin, "proc", "103"))
check("linux, a process's stat unreadable: nothing sent", srv.calls == [] and "unreadable" in records(),
      (srv.calls, records()))
# Clones of one image that bake in its machine-id and share a home: another hostname is another host, never a reboot.
fresh()
put("clone", 100, start="777", boot="otherboot", host="lhost|another-node", ns=NS)
os.rename(os.path.join(BIN, "ps"), os.path.join(TMP, "ps.away"))
run("start", ERGANA_PROOF_ROOT=lin)
os.rename(os.path.join(TMP, "ps.away"), os.path.join(BIN, "ps"))
check("linux, same machine-id on another hostname: nothing sent", ended() == [] and "clone" in records(),
      (srv.calls, records()))
# The same machine-id, hostname and init pid namespace on another boot: a reboot, or a clone that shares the home
# while its session still runs. Linux cannot tell them apart: nothing sent.
fresh()
put("otherboot", 100, start="777", boot="otherboot", host=LH, ns=NS)
os.rename(os.path.join(BIN, "ps"), os.path.join(TMP, "ps.away"))
run("start", ERGANA_PROOF_ROOT=lin)
os.rename(os.path.join(TMP, "ps.away"), os.path.join(BIN, "ps"))
check("linux, another boot: nothing sent", ended() == [] and "otherboot" in records(), (srv.calls, records()))
# A Linux whose pid namespace cannot be read: two containers of one image share the host's boot and their
# machine-id, so their pids cannot be compared. Unsure: nothing sent.
fresh()
os.remove(os.path.join(lin, "proc", "self", "ns", "pid"))
put("othercontainer", 102, start="779", boot="lboot", host=LH, ns="")
os.rename(os.path.join(BIN, "ps"), os.path.join(TMP, "ps.away"))
run("start", ERGANA_PROOF_ROOT=lin)
os.rename(os.path.join(TMP, "ps.away"), os.path.join(BIN, "ps"))
os.symlink(NS, os.path.join(lin, "proc", "self", "ns", "pid"))
check("linux, no pid namespace: nothing sent", srv.calls == [] and records() == ["othercontainer"], (srv.calls, records()))
fresh()
run("start", ERGANA_PROOF_ROOT=lin, ERGANA_AUTH_TEST=None, ERGANA_ORIGIN=None)
check("the fake root is read only in tests", (record("own") or {}).get("host") != "lhost", record("own"))

# --- records ----------------------------------------------------------------------------------------------------
fresh()
put("other", GONE + 100, workspace="globex")
run("start")
check("another workspace: not sent, kept", ended() == [] and "other" in records(), (srv.calls, records()))

fresh()
put("ancient", GONE + 100, at=time.time() - 31 * 86400, workspace="globex")
run("start")
check("older than 30 days: dropped whatever its workspace, not sent", "ancient" not in records() and ended() == [],
      (records(), srv.calls))

# A write killed before its rename leaves a temporary file: deleted after 30 days, a recent one kept (#259).
fresh()
for name, age in (("old.1.tmp", 31 * 86400), ("new.2.tmp", 60)):
    put(name, GONE + 100)
    os.utime(os.path.join(SESSIONS, name), (time.time() - age,) * 2)
run("start")
check("leftover .tmp: the old one deleted, the recent one kept, neither sent",
      "old.1.tmp" not in records() and "new.2.tmp" in records() and ended() == [], (records(), srv.calls))

fresh()
now = time.time()
for i in range(21):
    put("s%02d" % i, GONE + 200 + i, at=now - 1000 + i)
run("start")
check("21 records: 20 sent, newest first", [s for s, _ in ended() or []] == ["s%02d" % i for i in range(20, 0, -1)], srv.calls)
check("21 records: the oldest waits for the next start", "s00" in records() and "s20" not in records(), records())

fresh()
os.makedirs(SESSIONS)
for name, body in {"junk": "{not json", "nopid": json.dumps({"workspace": "acme", "pid": "100; rm", "at": now}),
                   "bad.name": json.dumps({"workspace": "acme", "pid": 100, "at": now})}.items():
    with open(os.path.join(SESSIONS, name), "w") as f:
        f.write(body)
run("start")
check("malformed records and names are never sent", ended() == [], srv.calls)

# --- answers ----------------------------------------------------------------------------------------------------
fresh()
answers = {"a_ended": "ended", "a_already": "already_ended", "a_mismatch": "mismatch", "a_notfound": "not_found",
           "a_notyours": "not_yours", "a_odd": "something_new", "a_missing": None}
for i, sid in enumerate(answers):
    put(sid, GONE + 300 + i)
put("never_sent", GONE + 999, workspace="globex")
srv.answer = lambda a: {"own": "stored", "ended": [{"session_id": e["session_id"], "answer": answers[e["session_id"]]}
                                                   for e in a["ended"] if answers[e["session_id"]]]
                        + [{"session_id": "never_sent", "answer": "ended"}]}
run("start")
left = set(records())
check("answers: ended, already_ended, mismatch, not_found delete",
      not {"a_ended", "a_already", "a_mismatch", "a_notfound"} & left, left)
check("answers: not_yours, an unknown answer and no answer keep", {"a_notyours", "a_odd", "a_missing"} <= left, left)
check("answers: a record not sent in this call is never touched", "never_sent" in left, left)

fresh()
put("crashed", GONE + 100)
seen = []


def recent_once(a):
    seen.append([e["session_id"] for e in a["ended"]])
    return {"own": "stored", "ended": [{"session_id": e["session_id"], "answer": "recent" if len(seen) == 1 else "ended"}
                                       for e in a["ended"]]}


srv.answer = recent_once
run("start")
check("recent: re-sent once, then ended", seen == [["crashed"], ["crashed"]] and "crashed" not in records(), (seen, records()))

fresh()
put("crashed", GONE + 100)
srv.answer = lambda a: {"own": "stored", "ended": [{"session_id": e["session_id"], "answer": "recent"} for e in a["ended"]]}
run("start")
check("recent twice: two calls only, record kept", len(srv.calls) == 2 and "crashed" in records(), (srv.calls, records()))

# The session ends during the wait (SessionEnd deleted its record): its process is not sent again, the record
# waits for the next start.
fresh()
put("crashed", GONE + 100)
srv.answer = lambda a: {"own": "stored", "ended": [{"session_id": e["session_id"], "answer": "recent"} for e in a["ended"]]}
hook = json.dumps({"session_id": "own", "cwd": REPO, "hook_event_name": "SessionStart"})
bg = subprocess.Popen([sys.executable, "-I", PROOF, "start", str(ME), "acme"], stdin=subprocess.PIPE,
                      env=env(ERGANA_PROOF_WAIT="15"), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True)
bg.stdin.write(hook)
bg.stdin.close()
for _ in range(100):
    if srv.calls:
        break
    time.sleep(0.05)
run("end")
bg.wait(timeout=60)
check("recent, then the session ended: not sent again", len(srv.calls) == 1 and "crashed" in records(),
      (srv.calls, records()))

fresh()
put("old", GONE + 100)
srv.unknown = True
p = run("start")
check("unknown tool: everything kept, own not marked sent", {"old", "own"} <= set(records())
      and (record("own") or {}).get("sent") is False, records())
silent("unknown tool", p)

fresh()
put("old", GONE + 100)
p = run("start", ERGANA_ORIGIN="http://127.0.0.1:9")  # nothing listens there
check("unreachable: everything kept", {"old", "own"} <= set(records()) and (record("own") or {}).get("sent") is False,
      records())
silent("unreachable", p)

# --- session events ---------------------------------------------------------------------------------------------
fresh()
put("own", GONE + 100, start="Mon Dec 21 09:00:00 2026")  # this session, resumed in a new Claude
run("start")
rec = record("own") or {}
check("resume: own record rewritten for the new process", rec.get("pid") == ME and rec.get("start") == START, rec)
check("resume: its own old process is never sent as ended", ended() == [], srv.calls)

fresh()
run("start")
p = run("end")
check("SessionEnd: own record deleted", "own" not in records(), records())
silent("SessionEnd", p)

fresh()
srv.unknown = True
run("start")
srv.unknown = False
srv.calls.clear()
run("resend")
check("Stop: own process re-sent while not stored", len(srv.calls) == 1 and srv.calls[0]["ended"] == []
      and srv.calls[0]["process"] == (record("own") or {}).get("process"), srv.calls)
check("Stop: marked sent", (record("own") or {}).get("sent") is True, record("own"))
srv.calls.clear()
run("resend")
check("Stop: nothing sent once stored", srv.calls == [], srv.calls)

fresh()
p = run("start", owner="")
check("no Claude process known: nothing written or sent", records() == [] and srv.calls == [], (records(), srv.calls))
silent("no Claude process", p)
fresh()
run("start", workspace="")
check("no workspace: nothing written or sent", records() == [] and srv.calls == [], (records(), srv.calls))
fresh()
run("start", sid="../x")
check("an invalid session id: nothing written or sent", records() == [] and srv.calls == [], (records(), srv.calls))

# session-proof.sh on the real platform: claude-process.sh finds the hook's Claude, ergana-repo.sh the workspace. A
# `claude` (a link to sh, so ps and /proc name it claude) runs the hook's command through a shell, as Claude Code does.
e = env(PATH=os.environ["PATH"], ERGANA_PROOF_ROOT=None)
names = os.path.join(TMP, "names")
os.makedirs(names)
for n in ("claude", "fish", "tcsh", "csh", "ksh"):
    os.symlink("/bin/sh", os.path.join(names, n))
hook = "sh %s; :" % os.path.join(SCRIPTS, "session-proof.sh")
for shell in ("", "fish", "tcsh", "csh", "ksh"):
    fresh()
    cmd = "'%s' -c '%s; :'" % (os.path.join(names, shell), hook) if shell else hook
    p = subprocess.run([os.path.join(names, "claude"), "-c", "echo $$ >&2; " + cmd], capture_output=True, text=True,
                       env=e, timeout=60, input=json.dumps({"session_id": "viash", "cwd": REPO, "source": "startup"}))
    rec = record("viash") or {}
    check("session-proof.sh via %s: Claude's record, a 64-hex hash sent" % (shell or "sh"),
          str(rec.get("pid")) == p.stderr.split("\n")[0] and len(rec.get("process", "")) == 64 and bool(srv.calls)
          and srv.calls[0]["process"] == rec.get("process"), (rec, srv.calls, p.stderr))
# The process found is not recognisably Claude (here, python): nothing written or sent.
fresh()
p = subprocess.run(["sh", os.path.join(SCRIPTS, "session-proof.sh")], capture_output=True, text=True, env=e, timeout=60,
                   input=json.dumps({"session_id": "viash", "cwd": REPO, "source": "startup"}))
check("session-proof.sh under a process that is not Claude: nothing written or sent",
      records() == [] and srv.calls == [], (records(), srv.calls, p.stderr))
silent("session-proof.sh", p)

shutil.rmtree(TMP, ignore_errors=True)
if failed:
    print("FAILED: " + ", ".join(failed))
    sys.exit(1)
print("all passed")
