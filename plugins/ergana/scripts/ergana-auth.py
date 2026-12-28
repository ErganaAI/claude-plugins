#!/usr/bin/env python3
"""Ergana's sign-in per workspace: login, status, logout, later, header.

    ergana-auth.py login [--workspace <slug>]   browser sign-in (PKCE), the token kept per workspace; the
                                                workspace is optional, the account signed in decides
    ergana-auth.py status                       the repository's workspace and whether it is connected
    ergana-auth.py logout [--workspace <slug>]  revoke, then forget the token
    ergana-auth.py later                        do not offer the sign-in again in this repository
    ergana-auth.py header <slug|-> <budget>     the access token for the MCP headers helper (renewed when
                                                it expires within 5 minutes); nothing but the token on stdout.
                                                `-`: the origin's one workspace, `<slug> <token>` on one line
                                                (exit 3: two or more, 4: none, 1 with the slug alone: no token)

Python 3.9, standard library only. The origin is https://app.ergana.ai; ERGANA_ORIGIN (and
ERGANA_AUTH_KEYCHAIN, ERGANA_LOGIN_WAIT) are read only when ERGANA_AUTH_TEST=1, which never reaches production:
without an ERGANA_ORIGIN, or with one on app.ergana.ai, every command that needs the origin fails. Every secret is filed under its origin's host and
is renewed or revoked only at the origin filed with it. A secret never reaches stdout or stderr, except the
access token that `header` prints; errors are one line with no response content.
"""
import base64
import hashlib
import html
import http.client
import json
import os
import re
import secrets
import shlex
import shutil
import socketserver
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

PROD_ORIGIN = "https://app.ergana.ai"
PROD_HOST = "app.ergana.ai"
SLUG_RE = re.compile(r"^[a-z0-9]{3,30}$")
HOST_RE = re.compile(r"^[a-z0-9.-]+(:[0-9]{1,5})?$")
REFRESH_MARGIN = 300  # renew an access token that expires within 5 minutes
LOCK_STALE = 15  # a lock older than this many seconds is taken over
LOGIN_WAIT = 300


class Fail(Exception):
    """An error whose text is safe to show (no secret, no response content)."""

    def __init__(self, message, code=1):
        Exception.__init__(self, message)
        self.code = code


def load_texts():
    """`say` from texts.py beside this script, loaded by its path: `python3 -I` keeps this folder
    off sys.path, so it is never imported by name."""
    path = os.path.join(os.path.dirname(os.path.realpath(__file__)), "texts.py")
    scope = {"__name__": "ergana_texts"}
    with open(path, encoding="utf-8") as f:
        exec(compile(f.read(), path, "exec"), scope)  # no __pycache__ in the plugin's folder
    return scope["say"]


say = load_texts()


# ---- origin, host, paths

def test_mode():
    return os.environ.get("ERGANA_AUTH_TEST") == "1"


def origin():
    o = os.environ.get("ERGANA_ORIGIN", "") if test_mode() else ""
    o = (o or PROD_ORIGIN).rstrip("/")
    m = re.match(r"^(https?)://([A-Za-z0-9.-]+)(:[0-9]{1,5})?$", o)
    # outside the tests the origin is PROD_ORIGIN; in them, http only for the loopback
    if not m or (m.group(1) == "http" and m.group(2) not in ("127.0.0.1", "localhost")):
        raise Fail(say("auth.invalid_origin"))
    # a test never reaches production: ERGANA_ORIGIN must name a test server
    if test_mode() and m.group(2).lower().rstrip(".") == PROD_HOST:
        raise Fail(say("auth.test_mode_never_production"))
    return o


def host_of(o):
    host = urllib.parse.urlparse(o).netloc.lower()
    if not HOST_RE.match(host):
        raise Fail(say("auth.invalid_host"))
    return host


def check_slug(slug):
    if not isinstance(slug, str) or not SLUG_RE.fullmatch(slug):
        raise Fail(say("auth.invalid_workspace_3_to"), 2)
    return slug


def cfg_dir():
    return os.path.join(os.environ.get("HOME") or os.path.expanduser("~"), ".config", "ergana")


def private_dir(path):
    if not os.path.isdir(path):
        parent = os.path.dirname(path)
        if not os.path.isdir(parent):
            os.makedirs(parent)
        os.mkdir(path, 0o700)
        os.chmod(path, 0o700)
    return path


def host_dir(host):
    private_dir(cfg_dir())
    return private_dir(os.path.join(cfg_dir(), host.replace(":", "_")))


def write_private(path, data):
    tmp = "%s.tmp%d" % (path, os.getpid())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(data)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


# ---- secret storage: macOS Keychain (service ergana, account <slug>@<host>), else a 0600 file

def use_keychain():
    if test_mode() and os.environ.get("ERGANA_AUTH_KEYCHAIN") in ("0", "1"):
        return os.environ["ERGANA_AUTH_KEYCHAIN"] == "1"
    return sys.platform == "darwin"


def security(args, stdin=None):
    exe = (shutil.which("security") if test_mode() else None) or "/usr/bin/security"
    try:
        return subprocess.run([exe] + args, input=stdin, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        raise Fail(say("auth.keychain_unavailable"))


def secret_file(slug, host):
    return os.path.join(cfg_dir(), host.replace(":", "_"), slug)


def valid_secret(s):
    return (isinstance(s, dict) and isinstance(s.get("access"), str) and isinstance(s.get("refresh"), str)
            and isinstance(s.get("origin"), str) and isinstance(s.get("expires_at"), (int, float))
            and not isinstance(s.get("expires_at"), bool))


def load_secret(slug, host=None):
    check_slug(slug)
    host = host or host_of(origin())
    if use_keychain():
        r = security(["find-generic-password", "-s", "ergana", "-a", "%s@%s" % (slug, host), "-w"])
        if r.returncode != 0:
            return None
        try:
            data = json.loads(base64.b64decode(r.stdout.strip()).decode("utf-8"))
        except ValueError:
            return None
    else:
        try:
            with open(secret_file(slug, host)) as f:
                data = json.load(f)
        except (OSError, ValueError):
            return None
    return data if valid_secret(data) else None


def store_secret(slug, secret, host=None):
    check_slug(slug)
    host = host or host_of(origin())
    if use_keychain():
        # On the standard input of `security -i`, never on its command line.
        b64 = base64.b64encode(json.dumps(secret).encode("utf-8")).decode("ascii")
        security(["-i"], "add-generic-password -U -s ergana -a %s@%s -w %s\n" % (slug, host, b64))
        if load_secret(slug, host) != secret:
            raise Fail(say("auth.token_not_stored_in"))
    else:
        host_dir(host)
        write_private(secret_file(slug, host), json.dumps(secret))


def delete_secret(slug, host=None):
    check_slug(slug)
    host = host or host_of(origin())
    if use_keychain():
        security(["delete-generic-password", "-s", "ergana", "-a", "%s@%s" % (slug, host)])
    else:
        try:
            os.remove(secret_file(slug, host))
        except OSError:
            pass


# ---- the index of connected workspaces: one "<host> <slug>" line each, no secret

def index_path():
    return os.path.join(cfg_dir(), "workspaces")


def index_lines():
    try:
        with open(index_path()) as f:
            return [l.strip() for l in f if l.strip()]
    except OSError:
        return []


def index_write(lines):
    if lines:
        private_dir(cfg_dir())
        write_private(index_path(), "".join(l + "\n" for l in lines))
    elif os.path.exists(index_path()):
        os.remove(index_path())


def index_add(slug, host=None):
    line = "%s %s" % (host or host_of(origin()), check_slug(slug))
    lines = index_lines()
    if line not in lines:
        index_write(lines + [line])


def index_remove(slug, host=None):
    line = "%s %s" % (host or host_of(origin()), check_slug(slug))
    lines = index_lines()
    if line in lines:
        index_write([l for l in lines if l != line])


# ---- git and the .ergana file (the same lookup as workspace-headers.sh)

def git(args, cwd):
    try:
        r = subprocess.run(["git", "-C", cwd] + args, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return 127, ""
    return r.returncode, r.stdout.strip()


def repository(start):
    """The root of the repository `start` is in, or None when git itself answers that it is in none, or in one
    with no working tree there (a bare repository beside its worktrees): nothing is written in either. Any other
    git failure (not installed, too slow, a folder it refuses) is a Fail: a sign-in never guesses."""
    try:  # LC_ALL=C: the answer is read from git's own message
        r = subprocess.run(["git", "-C", start, "rev-parse", "--show-toplevel"], capture_output=True,
                           encoding="utf-8", errors="replace", timeout=5, env=dict(os.environ, LC_ALL="C"))
    except subprocess.TimeoutExpired:
        raise Fail(say("auth.git_too_slow"))
    except OSError:
        raise Fail(say("auth.git_not_run"))
    if r.returncode == 0 and r.stdout.strip():
        return r.stdout.strip()
    lines = r.stderr.strip().split("\n")  # a trace or a warning may come before the reason; an old git's has a capital
    reason = next((l for l in lines if l.lower().startswith("fatal:")), lines[0])
    # "(or any": a broken worktree's "not a git repository: <gitdir>" is a failure, not a folder outside one
    if r.returncode == 128 and reason.lower().startswith(
            ("fatal: not a git repository (or any", "fatal: this operation must be run in a work tree")):
        return None
    raise Fail(say("auth.git_failed") % (reason or "exit %d" % r.returncode))


def main_of(common):
    return os.path.dirname(common) if os.path.basename(common) == ".git" else None


def find_ergana(start):
    """(path, tracked) of the repository's .ergana: the folder's, the main checkout's of a linked worktree,
    the root's, then git's main checkout when none; the first one git tracks wins, else the first."""
    cands = []

    def add(p):
        if os.path.lexists(p) and p not in cands:
            cands.append(p)

    add(os.path.join(start, ".ergana"))
    gitfile = os.path.join(start, ".git")
    if os.path.isfile(gitfile):
        try:
            with open(gitfile) as f:
                m = re.search(r"^gitdir: *(.+)$", f.read(), re.M)
            gd = os.path.join(start, m.group(1).strip())
            with open(os.path.join(gd, "commondir")) as f:
                common = os.path.realpath(os.path.join(gd, f.read().split("\n")[0].strip()))
            if main_of(common):
                add(os.path.join(main_of(common), ".ergana"))
        except (OSError, AttributeError):
            pass
    rc, top = git(["rev-parse", "--show-toplevel"], start)
    if rc == 0 and top:
        add(os.path.join(top, ".ergana"))
        if not cands:
            rc, common = git(["rev-parse", "--path-format=absolute", "--git-common-dir"], start)
            if rc == 0 and main_of(common):
                add(os.path.join(main_of(common), ".ergana"))
    for c in cands:
        d = os.path.dirname(c)
        # tracked: in the index, or still in HEAD (git rm --cached must not hide it)
        if (git(["ls-files", "--error-unmatch", "--", ".ergana"], d)[0] == 0
                or git(["cat-file", "-e", "HEAD:./.ergana"], d)[0] == 0):
            return c, True
    return (cands[0], False) if cands else (None, False)


def read_slug(path):
    """The validated slug a .ergana names; a file with none, or a bad one, is an error."""
    try:
        with open(path) as f:
            lines = f.read().split("\n")
    except OSError:
        raise Fail(say("auth.unreadable_ergana_file"), 2)
    for line in lines:
        if line.lstrip().startswith("#"):
            continue
        m = re.match(r"^\s*workspace\s*=(.*)$", line)
        if m:
            return check_slug(m.group(1).strip())
    raise Fail(say("auth.no_workspace_line_in"), 2)


def slug_arg(args):
    """The --workspace value of a subcommand's arguments, validated, or None."""
    if not args:
        return None
    if len(args) == 2 and args[0] == "--workspace":
        return check_slug(args[1])
    raise Fail("usage: ergana-auth.py <login|connected|logout> [--workspace <slug>]", 2)


def write_ergana(root, slug):
    """A new .ergana at the repository's root, kept out of git."""
    rc, excl = git(["rev-parse", "--path-format=absolute", "--git-path", "info/exclude"], root)
    if rc != 0 or not excl:  # before the file: never one that git would then show as new
        raise Fail(say("auth.git_failed") % ("exit %d" % rc))
    path = os.path.join(root, ".ergana")
    try:  # never through a symlink or over an existing file
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    except OSError:
        fd = None
    if fd is not None:
        with os.fdopen(fd, "w") as f:
            f.write("workspace = %s\n" % slug)
        os.makedirs(os.path.dirname(excl), exist_ok=True)
        try:
            with open(excl) as f:
                text = f.read()
        except OSError:
            text = ""
        if "/.ergana" not in text.split("\n"):
            with open(excl, "a") as f:
                f.write(("" if text == "" or text.endswith("\n") else "\n") + "/.ergana\n")


# ---- HTTP: form posts to the origin, never following a redirect

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def post_form(o, path, fields, timeout, deadline=None):
    """(status, parsed JSON object or None); errors are summarised without any response content. With a
    monotonic `deadline` the whole exchange (not each socket wait) ends by then."""
    if deadline is not None:
        box = []

        def work():
            try:
                box.append(post_form(o, path, fields, max(0.1, deadline - time.monotonic())))
            except Fail as e:
                box.append(e)

        th = threading.Thread(target=work, daemon=True)
        th.start()
        th.join(max(0.0, deadline - time.monotonic()))
        if not box:
            raise Fail(say("auth.server_unreachable"))
        if isinstance(box[0], Fail):
            raise box[0]
        return box[0]
    req = urllib.request.Request(o + path, data=urllib.parse.urlencode(fields).encode("ascii"),
                                 headers={"Accept": "application/json"})
    opener = urllib.request.build_opener(NoRedirect)
    try:
        with opener.open(req, timeout=timeout) as r:
            status, body = r.status, r.read(65536)
    except urllib.error.HTTPError as e:
        raise Fail(say("auth.refused_by_the_server") % e.code)
    except (OSError, http.client.HTTPException):
        raise Fail(say("auth.server_unreachable"))
    try:
        data = json.loads(body.decode("utf-8"))
    except ValueError:
        data = None
    return status, data if isinstance(data, dict) else None


def token_request(o, fields, timeout, deadline=None):
    _, data = post_form(o, "/oauth/token", fields, timeout, deadline)
    if (not data or not isinstance(data.get("access_token"), str) or not data["access_token"]
            or not isinstance(data.get("refresh_token"), str) or not data["refresh_token"]):
        raise Fail(say("auth.invalid_server_response"))
    exp = data.get("expires_in", 3600)
    if not isinstance(exp, (int, float)) or isinstance(exp, bool) or exp <= 0:
        raise Fail(say("auth.invalid_server_response"))
    return data, {"access": data["access_token"], "refresh": data["refresh_token"],
                  "expires_at": int(time.time() + exp), "origin": o}


def client_id(o):
    return o + "/oauth/clients/ergana-cli"


# ---- login

# The page the browser shows after /connect: tokens and markup of Ergana's /connect pages (card.css), self-contained
# (system fonts, inline SVG, nothing from the network), dark by default, light through prefers-color-scheme.
PAGE_CSS = """
:root{color-scheme:dark;--primary:#8b7bf0;--bg:#0a0e16;--card:#131822;--muted:#1e2530;--line:#2f3744;
--muted-fg:#98a2b2;--fg:#f7f9fb;--logo-top:#8b7bf0;--logo-mid:#c4baf8;--logo-bot:#6a55dd;--logo-eye:#46359c;
--attention:#ff8a3d;--attention-soft:color-mix(in oklab,var(--attention) 11%,var(--card))}
@media (prefers-color-scheme:light){:root{color-scheme:light;--primary:#5847c9;--bg:#f4f4f5;--card:#fff;
--muted:#ececef;--line:#e4e4e7;--muted-fg:#4b5563;--fg:#0e131c;--logo-top:#5847c9;--logo-mid:#8f7eec;
--logo-bot:#3f3095;--logo-eye:#d3ccf9;--attention:#a35200}}
*{box-sizing:border-box}
html,body{margin:0;min-height:100%;background:var(--bg);color:var(--fg)}
body{font:.875rem/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;-webkit-font-smoothing:antialiased}
main{display:flex;min-height:100vh;align-items:center;justify-content:center;padding:48px 16px}
.column{width:100%;max-width:480px}
svg{width:18px;height:18px;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
svg.logo{display:block;height:32px;width:auto;margin:0 auto 24px;stroke:none}
.logo-top{fill:var(--logo-top)}.logo-mid{fill:var(--logo-mid)}.logo-bot{fill:var(--logo-bot)}.logo-eye{fill:var(--logo-eye)}
.steps{display:flex;justify-content:center;gap:6px;margin:0 0 14px;padding:0;list-style:none;font-size:12px;
color:var(--muted-fg)}
.steps li{display:flex;align-items:center;gap:6px}
.steps li+li::before{content:"";width:18px;height:1px;background:var(--line)}
.steps b{display:grid;place-items:center;width:18px;height:18px;border-radius:50%;border:1px solid var(--line);
font-size:11px;font-weight:600}
.steps .now{color:var(--fg);font-weight:600}
.steps .now b{background:var(--primary);color:var(--bg);border-color:transparent}
.steps .done b{background:var(--muted);color:var(--muted-fg)}
.card{background:var(--card);border:1px solid var(--line);border-radius:.75rem;padding:32px;text-align:center}
.card>*+*{margin-top:20px}
.icon{display:flex;align-items:center;justify-content:center;width:48px;height:48px;margin:0 auto;border-radius:50%;
background:var(--muted);color:var(--primary)}
.icon.attention{background:var(--attention-soft);color:var(--attention)}
.icon svg{width:24px;height:24px}
h1{font-size:1.5rem;line-height:1.25;font-weight:600;letter-spacing:-.01em;margin:0;text-wrap:balance}
p{margin:6px auto 0;max-width:40ch;font-size:15px;color:var(--muted-fg);text-wrap:balance}
.copy{display:flex;align-items:center;gap:8px;border:1px solid var(--line);border-radius:.5rem;text-align:left;
background:color-mix(in oklab,var(--muted) 40%,transparent);padding:4px 4px 4px 12px}
.copy code{flex:1;min-width:0;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:14px}
.copy button{display:inline-flex;align-items:center;gap:6px;height:30px;padding:0 10px;border:0;border-radius:.5rem;
background:none;color:var(--fg);font:inherit;font-size:13px;font-weight:500;cursor:pointer}
.copy button:hover{background:var(--muted)}
.copy svg{width:14px;height:14px}
:focus-visible{outline:2px solid var(--primary);outline-offset:2px}
@media (max-width:520px){.card{padding:24px}}
"""
MARK = ('<svg class="logo" viewBox="0 0 34 42" role="img" aria-label="Ergana"><rect class="logo-top" y="2" width="34" '
        'height="8" rx="4"/><rect class="logo-mid" y="17" width="17" height="8" rx="4"/><circle class="logo-eye" '
        'cx="27" cy="21" r="4.5"/><rect class="logo-bot" y="32" width="34" height="8" rx="4"/></svg>')
ICON = '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">%s</svg>'  # Lucide (ISC licence)
ICON_CHECK = ICON % '<path d="M20 6 9 17l-5-5"/>'
ICON_ALERT = ICON % '<circle cx="12" cy="12" r="10"/><path d="M12 8v4"/><path d="M12 16h.01"/>'
ICON_COPY = ICON % ('<rect width="14" height="14" x="8" y="8" rx="2"/>'
                    '<path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/>')
COPY_JS = ("var b=document.querySelector('.copy button');b.onclick=function(){navigator.clipboard.writeText("
           "'/ergana:login').then(function(){b.lastChild.textContent=b.dataset.done})}")


def callback_page(workspace, reason, nonce, in_repo=True):
    """The HTML answer to /callback: connected to `workspace`, or nothing connected for `reason` (plain text).
    Outside a repository (`in_repo` false) the page names no repository."""
    esc = html.escape
    now = 3 if workspace else 2
    names = (say("auth.sign_in"), say("auth.allow"), say("auth.back_to_claude_code"))
    steps = "".join('<li%s><b>%s</b>%s</li>' % (
        ' class="now" aria-current="step"' if i == now else ' class="done"' if i < now else "",
        "✓" if i < now else i, n) for i, n in enumerate(names, 1))
    if workspace:
        title = say("auth.claude_code_is_connected")
        card = '<div class="icon">%s</div><div><h1>%s</h1><p>%s</p></div>' % (
            ICON_CHECK, title,
            say("auth.this_repository_now_uses" if in_repo else "auth.this_machine_now_uses") % esc(workspace))
        script = ""
    else:
        title = say("auth.nothing_was_connected")
        card = ('<div class="icon attention">%s</div><div><h1>%s</h1><p>%s %s</p></div><div class="copy">'
                '<code>/ergana:login</code><button type="button" data-done="%s">%s<span aria-live="polite">%s</span></button></div>') % (
            ICON_ALERT, title, esc(reason), say("auth.to_try_again_run"),
            say("auth.copied"), ICON_COPY, say("auth.copy"))
        script = '<script nonce="%s">%s</script>' % (nonce, COPY_JS)
    return ('<!doctype html><html lang="%s"><head><meta charset="utf-8"><meta name="viewport" content="width=device-'
            'width, initial-scale=1"><title>%s · Ergana</title><style nonce="%s">%s</style></head><body><main><div '
            'class="column">%s<ol class="steps" aria-label="%s">%s</ol><section class="card">%s</section></div></main>'
            '%s</body></html>') % (say("auth.html_lang"), title, nonce, PAGE_CSS, MARK, say("auth.steps"), steps, card,
                                   script)


class Callback(BaseHTTPRequestHandler):
    timeout = 5  # an idle connection must not hold the single-threaded server

    def log_message(self, *a):
        pass

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        if u.path != "/callback":
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        srv = self.server
        if not secrets.compare_digest(q.get("state", "").encode(), srv.state.encode()):
            body = b"Ergana: unexpected state."  # not the browser's answer: keep waiting for the real one
            self.send_response(400)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        elif q.get("code"):
            # The exchange runs here so the page can name the workspace; any error is kept for browser_login.
            try:
                srv.result = {"workspace": srv.exchange(q["code"])}
            except Exception as e:
                srv.result = {"error": e}
        else:
            srv.result = {"error": Fail(say("auth.sign_in_refused_in"))}
        ws = srv.result.get("workspace")
        if ws:
            reason = None
        elif q.get("code"):
            e = srv.result["error"]
            reason = str(e).replace("\n", " ") if isinstance(e, Fail) else say("auth.internal_error")
            reason = reason[:1].upper() + reason[1:] + ("" if reason.endswith(".") else ".")
        else:
            reason = say("auth.access_was_denied_in")
        nonce = secrets.token_urlsafe(16)
        body = callback_page(ws, reason, nonce, srv.in_repo).encode("utf-8")
        self.send_response(200 if ws else 400)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; style-src 'nonce-%s'; script-src 'nonce-%s'; base-uri 'none'; "
                         "form-action 'none'; frame-ancestors 'none'" % (nonce, nonce))
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def browser_commands(url):
    """The commands that may open ``url``, in order: each entry of $BROWSER, then open (macOS) or xdg-open.

    $BROWSER is read as Python's webbrowser reads it: entries separated by os.pathsep, each a command whose "%s"
    stands for the URL, else the URL is its last argument. VS Code's dev containers set it to a helper that opens
    the host's browser, where the container has no xdg-open (and VS Code forwards the callback's port).
    """
    commands = []
    for entry in os.environ.get("BROWSER", "").split(os.pathsep):
        try:
            argv = shlex.split(entry)
        except ValueError:
            continue
        if argv:
            commands.append([a.replace("%s", url) for a in argv] if "%s" in entry else argv + [url])
    commands.append(["open" if sys.platform == "darwin" else "xdg-open", url])
    return commands


def open_browser(url):
    """The first command of :func:`browser_commands` that exists and starts; the URL is an argument, never shell."""
    for argv in browser_commands(url):
        exe = shutil.which(argv[0])
        if not exe:
            continue
        try:
            subprocess.Popen([exe] + argv[1:], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        except OSError:
            continue


class CallbackServer(HTTPServer):
    # HTTPServer.server_bind calls socket.getfqdn, a reverse DNS lookup that takes 35 s on a slow resolver.
    server_bind = socketserver.TCPServer.server_bind

    def handle_error(self, request, client_address):
        # A tab closed while the exchange ran makes the page's write fail: the login's result stands, so print
        # nothing. Any other error keeps socketserver's report.
        if not isinstance(sys.exc_info()[1], OSError):
            super().handle_error(request, client_address)


def browser_login(o, slug, fslug=None, in_repo=True):
    """Sign in at the browser; the pair is stored under the workspace the token names, which is returned."""
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode()
    srv = CallbackServer(("127.0.0.1", 0), Callback)
    srv.state = secrets.token_urlsafe(24)
    srv.result = None
    srv.in_repo = in_repo
    redirect = "http://127.0.0.1:%d/callback" % srv.server_address[1]

    def exchange(code):
        """The code for the pair, stored under the workspace the token names, which is returned."""
        host = host_of(o)
        # From the exchange until the pair is stored nothing may kill this process: the server has superseded
        # the previous grant, and a pair lost here locks the person out.
        old = {s: signal.signal(s, signal.SIG_IGN)
               for s in (signal.SIGALRM, signal.SIGTERM, signal.SIGINT, signal.SIGHUP)}
        try:
            data, secret = token_request(o, {
                "grant_type": "authorization_code", "code": code, "redirect_uri": redirect,
                "client_id": client_id(o), "code_verifier": verifier, "resource": o + "/mcp"}, 15)
            got = data.get("ergana_workspace")
            refusal = None
            if not isinstance(got, str) or not SLUG_RE.fullmatch(got):
                refusal = say("auth.invalid_server_response")
            elif slug and got != slug:
                refusal = (say("auth.this_repository_is_linked_2")
                           if fslug else
                           say("auth.sign_in_asked_for")
                           ) % (slug, got)
                delete_secret(got, host)  # the server superseded it
                index_remove(got, host)
            if refusal:
                try:
                    post_form(o, "/oauth/revoke", {"token": secret["refresh"], "token_type_hint": "refresh_token",
                                                   "client_id": client_id(o)}, 5)
                except Fail as e:
                    refusal += "\n" + say("auth.revocation_not_confirmed_s") % e
                raise Fail(refusal)
            lock = secret_file(got, host) + ".lock"
            host_dir(host)
            acquire(lock, time.monotonic() + 10)
            try:
                store_secret(got, secret, host)
            finally:
                shutil.rmtree(lock, ignore_errors=True)
        finally:
            for sig, h in old.items():
                signal.signal(sig, h)
        return got

    srv.exchange = exchange
    url = o + "/oauth/authorize?" + urllib.parse.urlencode({
        "response_type": "code", "client_id": client_id(o), "redirect_uri": redirect,
        "code_challenge": challenge, "code_challenge_method": "S256", "state": srv.state,
        "resource": o + "/mcp", **({"workspace": slug} if slug else {})})
    print(say("auth.opening_the_browser_to") % url)
    sys.stdout.flush()
    open_browser(url)
    wait = float(os.environ.get("ERGANA_LOGIN_WAIT") or LOGIN_WAIT) if test_mode() else LOGIN_WAIT
    deadline = time.monotonic() + wait
    try:
        while srv.result is None:
            left = deadline - time.monotonic()
            if left <= 0:
                raise Fail(say("auth.sign_in_not_finished"))
            srv.timeout = min(left, 1.0)
            srv.handle_request()
    finally:
        srv.server_close()
    if "error" in srv.result:
        raise srv.result["error"]
    return srv.result["workspace"]


def login_target(args):
    """The workspace to sign in to (argument, else .ergana, else None), the .ergana path, its slug, and the
    repository's root (None outside one). A git that cannot answer stops here, before anything is done."""
    arg = slug_arg(args)
    root = repository(os.getcwd())
    path, _ = find_ergana(os.getcwd())
    fslug = read_slug(path) if path else None
    if arg and fslug and arg != fslug:
        raise Fail(say("auth.this_repository_is_linked")
                   % (fslug, arg))
    return arg or fslug, path, fslug, root


def link(slug, host, path, root):
    """The workspace in this machine's index, and in a new .ergana when the repository has none; outside a
    repository nothing is written there."""
    index_add(slug, host)
    if root and not path:
        write_ergana(root, slug)


def unchosen(host, path, root):
    """Outside a repository, with no .ergana and several workspaces signed in, the tools cannot pick one."""
    return not root and not path and len(host_slugs(host)) > 1


def already_connected(slug, o):
    have = load_secret(slug, host_of(o)) if slug else None
    return bool(have) and have["origin"] == o and have["expires_at"] - time.time() > 60


def cmd_connected(args):
    """/ergana:login's first step (I8): with the workspace already connected, link it and print the one line
    that says so; else exit 3 with nothing printed, and login opens the browser. No network."""
    slug, path, _, root = login_target(args)
    o = origin()
    if not already_connected(slug, o):
        return 3
    link(slug, host_of(o), path, root)
    print(say("auth.the_s_workspace_is") % slug)
    if unchosen(host_of(o), path, root):
        print(say("auth.several_workspaces_no_repository"))
    return 0


def cmd_login(args):
    if cmd_connected(args) == 0:
        return 0
    slug, path, fslug, root = login_target(args)
    o = origin()
    slug = browser_login(o, slug, fslug, bool(root))
    link(slug, host_of(o), path, root)
    print(say("auth.signed_in_to_the") % slug)
    # The server lets ergana-not-connected through the handshake and refuses only tool calls, on which Claude Code
    # runs the headers helper again: the session's next call carries the new token (#31).
    print(say("auth.several_workspaces_no_repository" if unchosen(host_of(o), path, root)
              else "auth.ergana_s_tools_work"))
    return 0


# ---- header: the access token, renewed under a lock

def pid_alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def lock_stale(lock):
    try:
        if time.time() - os.stat(lock).st_mtime > LOCK_STALE:
            return True
        with open(os.path.join(lock, "owner")) as f:
            return not pid_alive(int(f.read().split()[0]))
    except (OSError, ValueError, IndexError):
        return False


def acquire(lock, deadline):
    # ponytail: two reclaimers of one stale lock can race; the 30 s reuse grace of the server covers it.
    while True:
        try:
            os.mkdir(lock, 0o700)
            with open(os.path.join(lock, "owner"), "w") as f:
                f.write("%d %d\n" % (os.getpid(), int(time.time())))
            return
        except FileExistsError:
            pass
        if lock_stale(lock):
            gone = "%s.stale%d" % (lock, os.getpid())
            try:
                os.rename(lock, gone)
                shutil.rmtree(gone, ignore_errors=True)
            except OSError:
                pass
            continue
        if time.monotonic() >= deadline:
            raise Fail(say("auth.renewal_already_in_progress"))
        time.sleep(0.05)


def usable(sec, o):
    """The stored secret, only when its origin is exactly the origin in use (scheme included)."""
    return bool(sec) and sec["origin"] == o


def host_slugs(host):
    """The workspaces of that host in the index, without duplicates."""
    slugs = []
    for l in index_lines():
        f = l.split(" ")
        if len(f) == 2 and f[0] == host and SLUG_RE.fullmatch(f[1]) and f[1] not in slugs:
            slugs.append(f[1])
    return slugs


def workspace_of(start):
    """The workspace of the folder `start` as the MCP headers helper names it, signed in or not: its .ergana's, else the
    origin's one workspace on this machine; None when there is none, several, or a .ergana that names none. No network,
    no secret. A git that cannot answer is a Fail: nobody knows then."""
    repository(start)
    path, _ = find_ergana(start)
    if path:
        try:
            return read_slug(path)
        except Fail:
            return None
    slugs = host_slugs(host_of(origin()))
    return slugs[0] if len(slugs) == 1 else None


def cmd_only(args):
    """Print the origin's one workspace from the index (no network); exit 3 when there are 0 or 2+."""
    if args:
        raise Fail("usage: ergana-auth.py only", 2)
    slugs = host_slugs(host_of(origin()))
    if len(slugs) != 1:
        return 3
    print(slugs[0])
    return 0


def cmd_header(args):
    start = time.monotonic()
    if len(args) != 2:
        raise Fail("usage: ergana-auth.py header <slug|-> <budget>", 2)
    try:
        budget = float(args[1])
    except ValueError:
        raise Fail("usage: ergana-auth.py header <slug|-> <budget>", 2)
    deadline = start + budget - 0.3
    o = origin()
    host = host_of(o)
    if args[0] != "-":
        sys.stdout.write(header_token(check_slug(args[0]), host, o, deadline) + "\n")
        return 0
    # No .ergana (DR-0055.D1): the origin's one workspace on this machine, "<slug> <token>" on one line.
    slugs = host_slugs(host)
    if len(slugs) != 1:
        return 3 if slugs else 4
    try:
        tok = header_token(slugs[0], host, o, deadline)
    except Fail as e:  # not connected, out of time: the slug alone lets the helper name the workspace
        sys.stderr.write("ergana: %s\n" % e)
        sys.stdout.write(slugs[0] + "\n")
        return 1
    sys.stdout.write("%s %s\n" % (slugs[0], tok))
    return 0


def header_token(slug, host, o, deadline):
    """The workspace's access token, renewed when it expires within REFRESH_MARGIN."""
    sec = load_secret(slug, host)
    if not usable(sec, o):
        raise Fail(say("auth.workspace_not_connected"))
    if sec["expires_at"] - time.time() > REFRESH_MARGIN:
        return sec["access"]
    lock = secret_file(slug, host) + ".lock"
    host_dir(host)
    acquire(lock, deadline)
    try:
        sec = load_secret(slug, host)  # another session may have renewed it while this one waited
        if not usable(sec, o):
            raise Fail(say("auth.workspace_not_connected"))
        if sec["expires_at"] - time.time() <= REFRESH_MARGIN:
            if deadline - time.monotonic() < 2.0:  # the POST and the store both need room
                raise Fail(say("auth.out_of_time"))
            # From the POST until the new pair is stored (read-back included) nothing may kill this process:
            # the server has rotated the refresh token, and a pair lost here locks the person out.
            old = {s: signal.signal(s, signal.SIG_IGN)
                   for s in (signal.SIGALRM, signal.SIGTERM, signal.SIGINT, signal.SIGHUP)}
            try:
                _, new = token_request(sec["origin"], {
                    "grant_type": "refresh_token", "refresh_token": sec["refresh"],
                    "client_id": client_id(sec["origin"]), "resource": sec["origin"] + "/mcp"}, 4.0,
                    deadline - 1.5)
                store_secret(slug, new, host)
            finally:
                for s, h in old.items():
                    signal.signal(s, h)
            sec = new
    finally:
        shutil.rmtree(lock, ignore_errors=True)
    return sec["access"]


# ---- logout, status, later

def repo_slug():
    path, tracked = find_ergana(os.getcwd())
    return (read_slug(path), path, tracked) if path else (None, None, False)


def cmd_logout(args):
    arg = slug_arg(args)
    fslug, _, _ = repo_slug()
    slug = arg or fslug
    if not slug:
        raise Fail(say("auth.workspace_needed_logout_workspace"), 2)
    o = origin()
    host = host_of(o)
    sec = load_secret(slug, host)
    warn = None
    if sec:
        if sec["origin"] == o:
            try:
                post_form(sec["origin"], "/oauth/revoke", {
                    "token": sec["refresh"], "token_type_hint": "refresh_token",
                    "client_id": client_id(sec["origin"])}, 5)
            except Fail as e:
                warn = str(e)
        else:
            warn = say("auth.token_origin_differs")
        delete_secret(slug, host)
    index_remove(slug, host)
    print(say("auth.signed_out_of_the") % slug)
    if warn:
        print(say("auth.revocation_not_confirmed_s") % warn)
    return 0


def cmd_status(args):
    if args:
        raise Fail("usage: ergana-auth.py status", 2)
    slug, path, tracked = repo_slug()
    o = origin()
    host = host_of(o)
    only = host_slugs(host) if not slug else []
    if slug or len(only) == 1:
        if slug:
            source = say("auth.committed_ergana_file") if tracked else \
                say("auth.local_ergana_file")
        else:  # DR-0057.D1
            slug = only[0]
            source = say("auth.only_workspace_signed_in")
        print(say("auth.repository_workspace_s_s") % (slug, source))
        sec = load_secret(slug, host)
        if sec and sec["origin"] == o:
            until = time.strftime("%Y-%m-%d %H:%M", time.localtime(sec["expires_at"]))
            if sec["expires_at"] > time.time():
                print(say("auth.connected_token_valid_until") % until)
            else:
                print(say("auth.connected_token_expired_at") % until)
        else:
            print(say("auth.not_connected_ergana_login"))
    else:
        print(say("auth.no_ergana_file_in"))
    others = [l.split(" ", 1)[1] for l in index_lines() if l.split(" ", 1)[0] == host]
    if others:
        print(say("auth.workspaces_connected_on_this")
              % ", ".join(others))
    return 0


def cmd_later(args):
    if args:
        raise Fail("usage: ergana-auth.py later", 2)
    rc, p = git(["rev-parse", "--path-format=absolute", "--git-path", "info/ergana-later"], os.getcwd())
    if rc != 0 or not p:
        raise Fail(say("auth.not_in_a_git"))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        f.write("later\n")
    print(say("auth.sign_in_not_offered"))
    return 0


COMMANDS = {"login": cmd_login, "connected": cmd_connected, "status": cmd_status, "logout": cmd_logout, "later": cmd_later, "header": cmd_header, "only": cmd_only}


def main(argv):
    try:
        if not argv or argv[0] not in COMMANDS:
            raise Fail("usage: ergana-auth.py <%s> ..." % "|".join(COMMANDS), 2)
        return COMMANDS[argv[0]](argv[1:])
    except Fail as e:
        sys.stderr.write("".join("ergana: %s\n" % l for l in str(e).split("\n")))
        return e.code
    except KeyboardInterrupt:
        return 130
    except Exception as e:  # no trace: it could carry a secret
        sys.stderr.write("ergana: %s (%s)\n" % (say("auth.internal_error"), type(e).__name__))
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
