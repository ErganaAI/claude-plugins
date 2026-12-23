"""Where an app's data comes from: the hosts its settings name, before anything is filmed (DR-0488.D1).

    hosts(root, variables)   (exit code, lines to print), or (exit code, one line saying what failed)

It reads the .env* files of the repository and the shell's variables, and prints for each setting its file, its name
and every host in its value, local or not. Of a value only what is strictly a host name or an IP address is printed:
where a password could be taken for a host, the line says "cannot tell". Standard library only, nothing installed.
Loaded by its path, as programs.py is. Python 3.9.
"""
import ipaddress
import os
import re
import socket

MOST_BYTES = 1000000
SKIPPED = ("node_modules", ".git")
STILL = ("Still to read: compose files, config files and the defaults in the code. "
         "This list alone does not say that the app can be filmed.")

SETTING = re.compile(r"[ \t]*(?:export[ \t]+)?([A-Za-z_][A-Za-z0-9_.-]*)(?:[ \t]*=[ \t]*|:[ \t]+)")
#: An address starts a value or follows a separator; anywhere else, "://" may be a part of a password.
ADDRESS = re.compile(r"""(?<![^\s,;=&"'`(\[{|<>])([A-Za-z][A-Za-z0-9+.:_-]*)://""")
#: What user names and passwords never hold unencoded in an address that can be read without a doubt.
UNSURE = re.compile(r"""[\s;,"'`|]""")
FILE_SCHEME = re.compile(r"(?:.*:)?(sqlite3?|file|duckdb|unix)(?:\+\w+)?", re.I)
FILE_VALUE = re.compile(r"(?:jdbc:)?(?:sqlite3?|file|duckdb):(?!.*://)", re.I)
PATH = re.compile(r"\.{0,2}/(?!/)|~|[A-Za-z]:[\\/]|:memory:$")
DATABASE_FILE = re.compile(r"(?![^/]*\w\.\w[^/]*/)[^@:$\\]+\.(?:db3?|sqlite3?|duckdb|mdb)", re.I)
PAIR = re.compile(r"""([A-Za-z][\w ]{0,40}?)\s*=\s*('(?:[^'\\]|\\.)*'|"[^"]*"|[^;&\s]*)""")
HOST_KEY = re.compile(r"(?:^|\s)(?:server(?:\s?name)?|data\s?source|host(?:name|addr)?|(?:network\s+)?addr(?:ess)?)$", re.I)
LABEL = r"[A-Za-z0-9_](?:[A-Za-z0-9_-]{0,61}[A-Za-z0-9_])?"
NAME = re.compile(r"(?=.{1,253}$)%s(?:\.%s)*" % (LABEL, LABEL))

HOST_WORDS = ("SERVER", "SERVERS", "ADDR", "BROKER", "BROKERS", "ENDPOINT", "ENDPOINTS", "NODES")
DATABASE_WORDS = {"DATABASE", "DB", "DSN", "DATASOURCE", "SQLITE", "SQLALCHEMY", "POSTGRES", "POSTGRESQL", "PG",
                  "PGDATABASE", "MYSQL", "MARIADB", "MSSQL", "MONGO", "MONGODB", "REDIS", "DUCKDB"}
SECRET_WORDS = {"PASSWORD", "PASSWD", "PGPASSWORD", "PASS", "PASSPHRASE", "PWD", "SECRET", "TOKEN", "SALT",
                "CREDENTIALS"}
#: What may follow HOST in the name of a setting that holds a host. After anything else its value is never printed.
AFTER_HOST = {"NAME", "ADDR", "ADDRESS", "PRIMARY", "SECONDARY", "REPLICA", "READ", "READER", "WRITE", "WRITER", "RO",
              "RW", "MASTER", "SLAVE", "MAIN", "BACKUP", "LOCAL", "DEV", "DEVELOPMENT", "TEST", "STAGING", "PROD",
              "PRODUCTION", "INTERNAL", "EXTERNAL", "PUBLIC", "PRIVATE"}


# ---- one value ----

def host_of(text):
    """The host of "host", "host:port" or "[IPv6]:port", or None when it is not strictly one."""
    found = re.fullmatch(r"\[([0-9A-Fa-f:.]+)\](?::\d{1,5})?|([0-9A-Fa-f:.]*:[0-9A-Fa-f.]*:[0-9A-Fa-f:.]*)", text)
    if found:
        try:
            return str(ipaddress.IPv6Address(found[1] or found[2]))
        except ValueError:
            return None
    host = re.sub(r":\d{1,5}$", "", text)
    host = host[:-1] if host.endswith(".") else host
    if not NAME.fullmatch(host):
        return None
    if host.rpartition(".")[2].isdigit():
        try:
            return str(ipaddress.IPv4Address(host))
        except ValueError:
            return None
    return host


def hosts_of(texts):
    """The host of each text, or None when one of them is not strictly a host."""
    found = [host_of(text) for text in texts]
    return found if found and None not in found else None


def is_local(host):
    if host.lower() in ("localhost", socket.gethostname().lower()) or host.lower().endswith(".localhost"):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_loopback or address.is_unspecified


class Reading:
    """What a value says: its hosts in order, whether it names a file, whether a part of it cannot be told."""

    def __init__(self):
        self.hosts, self.file, self.unclear, self.address = [], False, False, False

    def add(self, hosts):
        if hosts is None:
            self.unclear = True
        else:
            self.hosts += [h for h in hosts if h not in self.hosts]

    def said(self):
        parts = []
        for host in self.hosts:
            mark = "local" if is_local(host) else "not local"
            if mark == "not local" and "." not in host and ":" not in host:
                mark += ", unless it is a container of this project"
            parts.append("%s (%s)" % (host, mark))
        if self.file:
            parts.append("a file")
        if self.unclear:
            parts.append("cannot tell the rest" if parts else "cannot tell")
        return ", ".join(parts) or "no host found"


def read_addresses(value, reading):
    """Reads every address of a value. Returns the value without them, for its key=value pairs."""
    starts = list(ADDRESS.finditer(value))
    reading.address = "://" in value or bool(re.search("%3a%2f%2f", value, re.I))
    if value.count("://") != len(starts) or re.search("%3a%2f%2f", value, re.I):
        reading.unclear = True
    left = value[:starts[0].start()] if starts else value
    for n, start in enumerate(starts):
        part = value[start.end():starts[n + 1].start() if n + 1 < len(starts) else len(value)]
        authority = re.match(r"[^/?#\\]*", part)[0]
        tail = part[len(authority):]
        user, _, host = authority.rpartition("@")
        host = re.match(r"""(?:\[[^\]]*\]|[^\s;"'`)>\]}|&])*""", host)[0]
        if FILE_SCHEME.fullmatch(start[1]):
            if authority.strip("\"' ,;") and not start[1].lower().rpartition(":")[2].startswith("sqlite"):
                reading.unclear = True
            else:
                reading.file = True
        elif UNSURE.search(user) or "@" in tail:  # the password may hold what ends a host: nothing here is sure
            reading.unclear = True
        else:
            if host.strip(","):
                reading.add(hosts_of(host.rstrip(",").split(",")))
            left += "\0" + authority[len(user) + bool(user):][len(host):] + tail
    return left


def read_pairs(text, reading):
    """Server=, Data Source=, host= and the like, in a connection string or an address's query."""
    # An escaped space or quote, a doubled quote or a brace: what follows may still be the password.
    if re.search(r"""\\[\s'"]|[{}]|=\s*(?:'[^']*'|"[^"]*")[^\s;&\0]""", text):
        reading.unclear = True
        return
    for key, value in PAIR.findall(text):
        value = value.strip("'\"").strip()
        if not HOST_KEY.search(key) or not value or "\0" in value:
            continue
        if PATH.match(value):
            reading.file = True
            continue
        value = re.sub(r"^(?:tcp|np|lpc):", "", value, flags=re.I)
        value = re.sub(r",\s*\d{1,5}$", "", value).partition("\\")[0].strip()
        if value.lower() in (".", "(local)", "(localdb)"):
            value = "localhost"
        reading.add(hosts_of(value.split(",")))


def words_of(name):
    return re.split(r"[_.-]+", re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name).upper().strip("_.-"))


def read_setting(name, value):
    """What to say of a setting, or None when it is about no host and no database."""
    words, reading = words_of(name), Reading()
    last = words[-1]
    holds_host = [w in HOST_WORDS or w.endswith(("HOST", "HOSTS", "HOSTNAME", "HOSTADDR")) and w != "GHOST" for w in words]
    until = len(words)
    while until > 1 and not holds_host[until - 1] and (words[until - 1] in AFTER_HOST or words[until - 1].isdigit()):
        until -= 1
    names_host = holds_host[until - 1]
    names_url = last in ("URL", "URI", "URLS")
    if (SECRET_WORDS.intersection(words) or last == "KEY") and not (names_host or names_url or last == "DSN"):
        reading.unclear = True
        return reading if "://" in value else None
    if any(holds_host) and not names_host and "://" not in value and last not in ("USER", "USERNAME") \
            and not (last == "PORT" and value.isdigit()):
        reading.unclear = True
        return reading
    if SECRET_WORDS.intersection(words) and names_url and "://" not in value:
        reading.unclear = True
        return reading
    names_database = value.lower().startswith("jdbc:") or bool(DATABASE_WORDS.intersection(words)) \
        and last not in ("USER", "USERNAME", "PORT")
    read_pairs(read_addresses(value, reading), reading)
    if reading.address or reading.hosts or reading.file or reading.unclear:
        return reading
    if FILE_VALUE.match(value) or DATABASE_FILE.fullmatch(value) or (names_host or names_database) and PATH.match(value):
        reading.file = True
        return reading
    items = [item for item in re.split(r"[,\s]+", value) if item]
    if names_host and items:
        reading.add(hosts_of(items))
        return reading
    if names_url and items and value[0] not in "/.":
        found = hosts_of(items)
        reading.add(found if found and all("." in i or ":" in i or is_local(h) for i, h in zip(items, found)) else None)
        return reading
    if names_database:
        reading.unclear = not re.fullmatch(r"[\w-]*", value)
        return reading
    return reading if names_host else None


# ---- the files ----

def settings(text):
    """(line number, name or None, value, whether its quote is never closed, its comment) of each setting."""
    at, line = 0, 1
    while at < len(text):
        end = text.find("\n", at)
        end = len(text) if end < 0 else end
        found = SETTING.match(text, at, end)
        if not found:
            if "://" in text[at:end] and not text[at:end].lstrip().startswith("#"):
                yield line, None, "", False, ""
        else:
            start, value, unclosed, comment = found.end(), None, False, ""
            if text[start:start + 1] in ("'", '"', "`") and start < end:
                quote = text[start]
                closed = re.compile(r'"((?:[^"\\]|\\.)*)"' if quote == '"' else "%s([^%s]*)%s" % ((quote,) * 3),
                                    re.S).match(text, start)
                if closed and re.compile(r"[ \t]*(?:#[^\n]*)?(?:\n|\Z)").match(text, closed.end()):
                    value = closed[1]
                    end = text.find("\n", closed.end())
                    end = len(text) if end < 0 else end
                    comment = text[closed.end():end]
                elif not closed or closed.end() > end:
                    value, unclosed = text[start + 1:end], True
                else:  # a quote inside the value: the line as it is
                    value = text[start:end]
            if value is None:
                value, *more = re.split(r"(?:^|\s)#", text[start:end], maxsplit=1)
                comment = "".join(more)
            yield line, found[1], value.strip(), unclosed, comment
        line += text.count("\n", at, end) + 1
        at = end + 1


def shown(text):
    return "".join(c if c.isprintable() else "?" for c in text)


def content(path, root):
    """(the text, None), or (None, why it is not read)."""
    if not os.path.realpath(path).startswith(root + os.sep):
        return None, "it is a link out of the repository"
    if not os.path.isfile(path):
        return None, "it is not a regular file"
    try:
        with open(path, "rb") as f:
            data = f.read(MOST_BYTES + 1)
    except OSError as error:
        return None, error.strerror or type(error).__name__
    if len(data) > MOST_BYTES:
        return None, "it is over 1 MB"
    if b"\0" in data:
        return None, "it is not UTF-8 text"
    return data.decode("utf-8-sig", "replace").replace("\r\n", "\n").replace("\r", "\n"), None


def files(root, failed):
    """The .env* files of the repository, links to folders not followed."""
    for folder, folders, names in os.walk(root, onerror=failed.append):
        folders[:] = sorted(f for f in folders if f not in SKIPPED
                            and not os.path.exists(os.path.join(folder, f, "pyvenv.cfg")))
        for name in sorted(names):
            if name.startswith(".env"):
                yield os.path.join(folder, name)


def hosts(root, variables):
    if not root:
        return 2, "run this inside the app's repository: its .env files are what it reads"
    lines, failed = [], []
    for path in files(root, failed):
        where = shown(os.path.relpath(path, root))
        text, why = content(path, root)
        if why:
            lines.append("%s: not read: %s" % (where, why))
            continue
        for number, name, value, unclosed, comment in settings(text):
            if name is None:
                lines.append("%s: line %d: cannot tell" % (where, number))
                continue
            reading = read_setting(name, value)
            if reading and "@" in comment and re.search("[:=]", value):  # a password cut at its " #"?
                reading = Reading()
                reading.unclear = True
            if unclosed:
                reading = reading or Reading()
                reading.unclear = True
            if reading:
                lines.append("%s: %s: %s" % (where, name, reading.said()))
    lines += ["%s: not read: %s" % (shown(os.path.relpath(e.filename, root)), e.strerror) for e in failed]
    for name, value in sorted(variables.items()):
        reading = read_setting(name, value) if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) else None
        if reading:
            lines.append("the shell: %s: %s" % (name, reading.said()))
    return 0, (lines or ["No .env file and no variable of the shell names a host or a database."]) + [STILL]
