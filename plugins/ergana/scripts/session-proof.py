#!/usr/bin/env python3
"""The proof on this machine that a Claude session ended (lifecycle L1, server#3993).

    session-proof.py start <claude pid> <workspace slug>   SessionStart (session-proof.sh), the hook input on stdin
    session-proof.py end                                   SessionEnd: this session's record is deleted
    session-proof.py resend                                Stop (inbox.sh): this session's process, until Ergana stored it

A record per session, in $XDG_STATE_HOME/ergana/sessions/<session id> (0600 in 0700 folders, written whole then renamed):
the workspace, the Claude process's pid and start time, the boot id, the pid namespace, the host id, and `process`, the
sha256 of host|boot|ns|pid|start. Only that hash and the session ids leave the machine. At start this session's record is
written, every other record of the same workspace is judged, and one session_process call (through ergana-hook.py)
stores this session's process and declares the sessions whose process ended, at most 20, newest first:

  another workspace: not judged;            older than 30 days: deleted, whatever its workspace, never sent;
  no trusted process list (ps missing, or this session's own Claude not in it): nothing written, nothing sent;
  another pid namespace, or an empty or other host: unknown, never sent;   another boot: ended, `reboot` on macOS,
  unknown on Linux (clones that share a machine-id, a hostname and a home cannot be told from a reboot);
  runs, not a zombie, same start time: alive;                              otherwise: ended, `process_gone`.

When it is not sure, it declares nothing. Only records sent in the call are touched by its answer, and only while their
process is still the one sent. Nothing is ever printed: a failure goes to session-proof.log in the state folder.
Python 3.9, standard library only. ERGANA_PROOF_ROOT (a fake / for /proc and /etc/machine-id) and ERGANA_PROOF_WAIT
(the seconds before a `recent` answer is sent again) are read only with ERGANA_AUTH_TEST=1.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import time

SID = re.compile(r"[A-Za-z0-9_-]{1,128}")
SLUG = re.compile(r"[a-z0-9]{3,30}")
HEX = re.compile(r"[0-9a-f]{64}")
TEST = os.environ.get("ERGANA_AUTH_TEST") == "1"
ROOT = os.environ.get("ERGANA_PROOF_ROOT", "") if TEST else ""
MONTH = 30 * 86400
MOST = 20
RUN = 5  # seconds for one process lookup (ps, ioreg, sysctl)
CALL = 15  # seconds ergana-hook.py gets for one session_process call, 2 more before it is killed
WAIT = 130.0  # seconds before a `recent` answer is sent again
WORST = 3 * RUN + 2 * (CALL + 2) + WAIT  # a start at worst: under its hook timeout (hooks.test.sh)
DELETE = {"ended", "already_ended", "mismatch", "not_found"}
HERE = os.path.dirname(os.path.abspath(__file__))
_xdg = os.environ.get("XDG_STATE_HOME", "")
STATE = os.path.join(_xdg if os.path.isabs(_xdg) else os.path.join(os.path.expanduser("~"), ".local", "state"), "ergana")
SESSIONS = os.path.join(STATE, "sessions")
LOG = os.path.join(STATE, "session-proof.log")


def wait():
    try:
        return float(os.environ["ERGANA_PROOF_WAIT"]) if TEST else WAIT
    except (KeyError, ValueError):
        return WAIT


def save(path, text):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    tmp = "%s.%d.tmp" % (path, os.getpid())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.replace(tmp, path)


def log(line):
    try:
        with open(LOG) as f:
            lines = f.read().splitlines()[-199:]
    except OSError:
        lines = []
    try:
        save(LOG, "\n".join(lines + [time.strftime("%Y-%m-%dT%H:%M:%S ") + line.replace("\n", " ")[:300]]) + "\n")
    except OSError:
        pass


def read(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return ""


def run(argv, **kw):
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=RUN, **kw).stdout
    except (OSError, subprocess.SubprocessError):
        return None


def facts():
    """host, boot, ns and lookup(pids): {pid: (state, start)}, or None when the process list cannot be trusted."""
    proc = ROOT + "/proc"
    if os.access(proc + "/self/stat", os.R_OK):
        try:
            ns = os.readlink(proc + "/self/ns/pid")
        except OSError:
            ns = ""

        def lookup(pids):
            out = {}
            for pid in pids:
                rest = read("%s/%d/stat" % (proc, pid)).rsplit(")", 1)[-1].split()
                if len(rest) > 19:
                    out[pid] = (rest[0], rest[19])
                    continue
                try:
                    os.lstat("%s/%d" % (proc, pid))
                except FileNotFoundError:
                    continue  # gone only when /proc/<pid> does not exist
                except OSError:
                    pass
                return None  # it exists or cannot be told, and its stat cannot be read: unknown
            return out
        # no pid namespace: containers of one image share the boot and the machine-id, their pids cannot be compared
        # with the hostname: clones of one image that bake in its machine-id and share a home are not one machine
        mid = read(ROOT + "/etc/machine-id")
        host = mid + "|" + os.uname().nodename if ns and mid else ""
        return host, read(proc + "/sys/kernel/random/boot_id"), ns, lookup
    m = re.search(r'"IOPlatformUUID" = "([^"]+)"', run(["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"]) or "")

    def lookup(pids):
        out = run(["ps", "-o", "pid=", "-o", "stat=", "-o", "lstart=", "-p", ",".join(map(str, pids))],
                  env=dict(os.environ, LC_ALL="C", TZ="UTC0"))
        if out is None:
            return None
        table = {}
        for line in out.splitlines():
            parts = line.split(None, 2)
            if len(parts) == 3 and parts[0].isdigit():
                table[int(parts[0])] = (parts[1], " ".join(parts[2].split()))
        for pid in set(pids) - set(table):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                continue  # gone only when the kernel has no such pid
            except OSError:
                pass
            table[pid] = ("?", None)  # it exists, ps did not show it: unknown
        return table
    return m.group(1) if m else "", (run(["sysctl", "-n", "kern.bootsessionuuid"]) or "").strip(), "", lookup


def digest(r):
    return hashlib.sha256("|".join([r["host"], r["boot"], r["ns"], str(r["pid"]), r["start"]]).encode()).hexdigest()


def load(sid):
    try:
        with open(os.path.join(SESSIONS, sid)) as f:
            r = json.load(f)
    except (OSError, ValueError):
        return None
    ok = isinstance(r, dict) and type(r.get("pid")) is int and r["pid"] > 1 \
        and all(isinstance(r.get(k), str) for k in ("workspace", "start", "boot", "ns", "host", "process")) \
        and HEX.fullmatch(r["process"]) and isinstance(r.get("at"), (int, float))
    return r if ok else None


def forget(sid, process=None):
    """Deletes a record, only while it still holds `process` when one is given."""
    if process is None or (load(sid) or {}).get("process") == process:
        try:
            os.remove(os.path.join(SESSIONS, sid))
        except OSError:
            pass


def records(now):
    """Every valid record; those older than 30 days are deleted first, whatever their workspace."""
    out = {}
    try:
        names = os.listdir(SESSIONS)
    except OSError:
        return out
    for sid in names:
        if sid.endswith(".tmp"):  # a write killed before its rename; a recent one may still be renamed
            try:
                path = os.path.join(SESSIONS, sid)
                if now - os.lstat(path).st_mtime > MONTH:
                    os.remove(path)
            except OSError:
                pass
            continue
        r = load(sid) if SID.fullmatch(sid) else None
        if r is None:
            continue
        if now - r["at"] > MONTH:
            forget(sid)
        else:
            out[sid] = r
    return out


def judge(r, table, host, boot, ns):
    """The reason a record's session ended, or None: alive, or unknown."""
    if r["ns"] != ns or not r["host"] or r["host"] != host:
        return None
    if r["boot"] != boot:
        # Linux: clones of one image that share a machine-id, a hostname and a home see each other as another boot
        # in the same (init) pid namespace. macOS (ns empty) keeps it: its host is the machine's IOPlatformUUID.
        return None if ns else "reboot"
    row = table.get(r["pid"])
    if row and (row[1] is None or not row[0].startswith("Z") and row[1] == r["start"]):
        return None
    return "process_gone"


def answered(out):
    """The server's answer (G1, unconfirmed): {"own": "stored", "ended": [{"session_id", "answer"}]}. Returns whether
    this session's process is stored and {session id: answer}; None when it cannot be read. Its one home."""
    try:
        sc = json.loads(out)
    except ValueError:
        return None
    if not isinstance(sc, dict):
        return None
    each = {}
    for e in sc.get("ended") if isinstance(sc.get("ended"), list) else []:
        if isinstance(e, dict) and isinstance(e.get("session_id"), str) and isinstance(e.get("answer"), str):
            each[e["session_id"]] = e["answer"]
    return sc.get("own") == "stored", each


def call(hook, process, ended):
    data = dict(hook, process=process, ended=ended)
    try:
        p = subprocess.run([sys.executable, "-I", os.path.join(HERE, "ergana-hook.py"), "session_process", str(CALL),
                            "process=.process", "ended=.ended"], input=json.dumps(data), capture_output=True, text=True,
                           timeout=CALL + 2)
    except (OSError, subprocess.SubprocessError) as e:
        log("session_process: %s" % type(e).__name__)
        return None
    if p.returncode:
        log("session_process: %s" % (p.stderr.strip().splitlines() or ["exit %d" % p.returncode])[0])
        return None
    got = answered(p.stdout)
    if got is None:
        log("session_process: no answer (not signed in, or an answer it cannot read)")
    return got


def stored(sid, process):
    r = load(sid)
    if r and r["process"] == process and not r.get("sent"):
        r["sent"] = True
        save(os.path.join(SESSIONS, sid), json.dumps(r))


def exchange(hook, sid, process, ended, again=True):
    """One call; applies its answer to the records sent in it. A `recent` one is sent once more after a wait."""
    got = call(hook, process, [{"session_id": s, "process": r["process"], "reason": why} for s, r, why in ended])
    if got is None:
        return
    own, each = got
    if own:
        stored(sid, process)
    recent = []
    for s, r, why in ended:
        if each.get(s) in DELETE:
            forget(s, r["process"])
        elif each.get(s) == "recent":
            recent.append((s, r, why))
        # not_yours, no answer or any other: kept
    if recent and again:
        time.sleep(wait())
        if (load(sid) or {}).get("process") != process:
            return  # the session ended or resumed meanwhile: the records wait for the next start
        exchange(hook, sid, process, [e for e in recent if (load(e[0]) or {}).get("process") == e[1]["process"]], False)


def start(hook, sid, owner, slug):
    host, boot, ns, lookup = facts()
    if not host or not boot:
        log("start: no host or boot id")
        return
    now = time.time()
    others = sorted(((s, r) for s, r in records(now).items() if s != sid and r["workspace"] == slug),
                    key=lambda e: e[1]["at"], reverse=True)  # newest first: records the server keeps refusing never crowd out new ones
    table = lookup([owner] + sorted({r["pid"] for _, r in others} - {owner}))
    if table is None or owner not in table or table[owner][1] is None:
        log("start: no trusted process list")
        return
    own = {"workspace": slug, "pid": owner, "start": table[owner][1], "boot": boot, "ns": ns, "host": host}
    own.update(process=digest(own), sent=False, at=now)
    save(os.path.join(SESSIONS, sid), json.dumps(own))
    ended = [(s, r, why) for s, r in others for why in [judge(r, table, host, boot, ns)] if why][:MOST]
    exchange(hook, sid, own["process"], ended)


def main():
    os.umask(0o077)
    try:
        hook = json.loads(sys.stdin.read())
    except ValueError:
        return
    sid = hook.get("session_id") if isinstance(hook, dict) else None
    if not isinstance(sid, str) or not SID.fullmatch(sid):
        return
    mode = sys.argv[1:2]
    if mode == ["start"] and len(sys.argv) == 4 and sys.argv[2].isdigit() and SLUG.fullmatch(sys.argv[3]):
        start(hook, sid, int(sys.argv[2]), sys.argv[3])
    elif mode == ["end"]:
        forget(sid)
    elif mode == ["resend"]:
        r = load(sid)
        if r and not r.get("sent"):
            exchange(hook, sid, r["process"], [])


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # never a line in the session: the log keeps it
        log("%s: %s" % (type(e).__name__, e))
    sys.exit(0)
