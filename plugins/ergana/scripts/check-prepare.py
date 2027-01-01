#!/usr/bin/env python3
"""Prepares the code of Ergana's rules check, on begin_check, in the plugin's data folder.

Usage: python3 -I check-prepare.py --session <id> --cwd <folder> [--fingerprint <64 hex>]
(standard library only; git 2.28 or later; no other tool). It works from the checkout's top level
and writes, to $CLAUDE_PLUGIN_DATA/check/<session>.<checkout>/ (folder 0700, files 0600):
  <sha256>.diff  one changed file's prepared diff (the judge's code, which never leaves the machine
                 but through the judge's own conversation, and which Ergana never receives);
  files.json     the list that goes to Ergana (path, sha256, length), what was left out, the part of
                 the diff Ergana reads (below) and the repository's fingerprint it was prepared for;
  diff.txt       that part of the diff, when there is one.
It prints one JSON object: {"files": [{path, sha256, chars}], "left_out": [the first 50 {path, why}],
"left_out_count": n, "diff": <only when needed>} on success, or {"error": "<the reason>"} with exit
status 1 (the folder is deleted then), which makes begin_check refuse with that reason.

What is prepared (DR-0208.D1, DR-0211.D1, DR-0212.D1, DR-0213.D1, DR-0214.D1):
- the change: `git diff -M` from the base (`git merge-base HEAD origin/HEAD`, else HEAD) and the
  untracked files git does not ignore, nested checkouts' folders left out;
- left out, judged by the BASE commit only: lock files by name; files the base commit's
  .gitattributes mark linguist-generated (read from a temporary index of the base, with no system
  or global attributes; not trusted when .git/info/attributes names linguist-generated); files
  whose base version says auto-generated, @generated, "Code generated" or DO NOT EDIT in its first 5
  lines; files whose base version is binary. A new file's own header or content never leaves it out;
- a new file that is binary (a NUL byte in its first 8,000 bytes) and whose extension is not a
  source code one (an extensionless file is judged as text) is shown by its header only, as git prints a binary file; any other file is
  judged as text, whatever bytes it holds (`--text`);
- a deleted file is its header alone. Past 1,200 files to check, or a list too long to send, the deleted ones of one folder and extension go
  together under the first one's path, the largest folders first, until the change fits: every name stays shown;
- each file's part of `git diff --function-context`, the changed functions whole; a file whose part
  passes 1,000,000 characters is left out (`why` "oversized", with its `chars`), never refusing the check;
- `diff` (read by Ergana's linter detection, never other code): each judged file's `+++ b/` line, the
  added lines that carry noqa or eslint-disable, and the lines naming ruff in ruff.toml,
  .ruff.toml, eslint.config.* and pyproject.toml; present only when one of them is there.

A folder already prepared for the same fingerprint is reused as it is; any other is emptied first.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

MAX_FILE_CHARS = 1_000_000
MAX_FILES = 1_200  # what Ergana's begin_check takes
LIST_BYTES = 120_000  # of the 240,000 check-input.py sends at most, for the list of files: the rest and the verdicts need room
ENTRY_BYTES = 110  # one file of that list, its path aside
MAX_CANDIDATES = 5_000  # changed files looked at before refusing, the deleted ones aside
MAX_PATH_CHARS = 1_024  # what Ergana's begin_check takes
LEFT_OUT_SHOWN = 50
HEAD_BYTES = 8_000
DEADLINE_SECONDS = 50  # the hook's own timeout is 60

LOCK_FILES = (
    "uv.lock poetry.lock Pipfile.lock package-lock.json npm-shrinkwrap.json yarn.lock"
    " pnpm-lock.yaml bun.lock Cargo.lock go.sum Gemfile.lock composer.lock flake.lock"
).split()
SOURCE_EXTENSIONS = frozenset(
    (
        "py pyi ts tsx mts cts js jsx mjs cjs go java kt kts rb php rs c h cc cpp cxx hpp hh hxx cs"
        " swift m mm scala sh bash zsh sql html htm css scss sass less vue svelte astro pl pm lua r"
        " dart ex exs erl hs clj cljs zig nim jl fs fsx vb groovy gradle ps1 bat cmd erb ejs hbs"
        " twig j2 graphql proto tf"
    ).split()
)
GENERATED_MARKS = ("auto-generated", "@generated", "code generated", "do not edit")
DIFF_FLAGS = [
    "-M",
    "--function-context",
    "--irreversible-delete",
    "--text",
    "--no-color",
    "--no-relative",
    "--no-ext-diff",
    "--no-textconv",
    "--src-prefix=a/",
    "--dst-prefix=b/",
]
DRIVERS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "diff-drivers.gitattributes")
FINGERPRINT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fingerprint.sh")
ZEROS = re.compile(r"^0+$")

# What Ergana's linter detection reads (app/catalogue/compliance/detect.py, changed()).
CONFIG_PATH = re.compile(r"(?:^|/)(\.?ruff\.toml|eslint\.config\.[cm]?[jt]s)$")
NOQA = re.compile(r"#\s*noqa\b(?:\s*:\s*([A-Za-z0-9, ]+))?", re.IGNORECASE)
DISABLE = re.compile(r"eslint-disable(?:-next-line|-line)?\b([^*\n]*)")


class Refused(Exception):
    """The check cannot be prepared: the message is begin_check's reason."""


_deadline = [time.monotonic() + DEADLINE_SECONDS]


def run(argv, *, cwd=None, env=None, data=None, ok=(0,)):
    """argv's stdout as bytes; Refused on any other exit status than those in ``ok``."""
    left = _deadline[0] - time.monotonic()
    if left <= 0:
        raise Refused("preparing the change took too long")
    try:
        done = subprocess.run(
            argv,
            cwd=cwd,
            env=env,
            input=data,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=left,
        )
    except subprocess.TimeoutExpired:
        raise Refused("preparing the change took too long") from None
    except OSError as error:
        raise Refused(f"cannot run {argv[0]}: {error.strerror}") from None
    if done.returncode not in ok:
        message = done.stderr.decode("utf-8", "replace").strip().splitlines()
        what = message[-1] if message else f"exit status {done.returncode}"
        raise Refused(f"{' '.join(argv[:3])} failed: {what}"[:300])
    return done.stdout


def git(*args, data=None, ok=(0,), env=None):
    """``git -c core.quotePath=false <args>``, in the current folder."""
    environ = dict(os.environ, LC_ALL="C", GIT_OPTIONAL_LOCKS="0", **(env or {}))
    return run(["git", "-c", "core.quotePath=false", *args], env=environ, data=data, ok=ok)


def text_of(raw):
    return raw.decode("utf-8", "replace")


def split_z(raw):
    return [part for part in raw.decode("utf-8", "surrogateescape").split("\0")]


def parse_raw(raw):
    """``git diff -M --raw -z --no-abbrev`` as [{status, old, new, old_sha, mode}]."""
    parts = split_z(raw)
    entries = []
    at = 0
    while at < len(parts) and parts[at].startswith(":"):
        meta = parts[at][1:].split(" ")
        status = meta[4]
        if status[0] in "RC":
            old, new = parts[at + 1], parts[at + 2]
            at += 3
        else:
            old = new = parts[at + 1]
            at += 2
        entries.append(
            {"status": status[0], "old": old, "new": new, "old_sha": meta[2], "mode": meta[1]}
        )
    return entries


def unquote(name):
    """A path as git prints it, unquoting a C-style quoted one."""
    name = name.rstrip("\t")
    if not (len(name) >= 2 and name[0] == '"' and name[-1] == '"'):
        return name
    out = bytearray()
    body = name[1:-1].encode("utf-8", "surrogateescape")
    simple = {b"n": 10, b"t": 9, b"a": 7, b"b": 8, b"f": 12, b"r": 13, b"v": 11, b'"': 34, b"\\": 92}
    at = 0
    while at < len(body):
        char = body[at : at + 1]
        if char != b"\\":
            out += char
            at += 1
        elif body[at + 1 : at + 2] in simple:
            out.append(simple[body[at + 1 : at + 2]])
            at += 2
        else:
            octal = re.match(rb"[0-7]{1,3}", body[at + 1 :])
            if not octal:
                out += char
                at += 1
                continue
            out.append(int(octal.group(), 8) & 255)
            at += 1 + len(octal.group())
    return out.decode("utf-8", "replace")


def split_parts(diff):
    """``git diff``'s output as {path: part}, a part being one file's text from its
    ``diff --git`` line to the next; the path is the new one (the old one of a deletion)."""
    parts = {}
    # git ends a line with "\n" alone: a carriage return or a form feed inside one hides nothing after it
    lines = re.findall(r".*\n|.+", diff)
    starts = [i for i, line in enumerate(lines) if line.startswith("diff --git ")]
    for n, start in enumerate(starts):
        end = starts[n + 1] if n + 1 < len(starts) else len(lines)
        chunk = lines[start:end]
        path = path_of_part(chunk)
        if path is not None:
            parts[path] = "".join(chunk)
    return parts


def path_of_part(chunk):
    header = []
    for line in chunk[1:]:
        if line.startswith("@@"):
            break
        header.append(line.rstrip("\n"))
    rename = [line[len("rename to ") :] for line in header if line.startswith("rename to ")]
    if rename:
        return unquote(rename[0])
    plus = [line[4:] for line in header if line.startswith("+++ ")]
    minus = [line[4:] for line in header if line.startswith("--- ")]
    if plus and plus[0] != "/dev/null":
        name = unquote(plus[0])
        return name[2:] if name.startswith("b/") else name
    if minus and minus[0] != "/dev/null":
        name = unquote(minus[0])
        return name[2:] if name.startswith("a/") else name
    rest = chunk[0].rstrip("\n")[len("diff --git ") :]
    size = (len(rest) - 5) // 2  # "a/<name> b/<name>": the same name on both sides
    if rest.startswith("a/") and len(rest) == 2 * size + 5 and rest[2 : 2 + size] == rest[size + 5 :]:
        return rest[2 : 2 + size]
    quoted = re.match(r'^"a/(.*)" "b/(.*)"$', rest)
    if quoted:
        return unquote('"' + quoted.group(2) + '"')
    return None


def base_of(cwd_is_top=True):
    try:
        return text_of(git("merge-base", "HEAD", "origin/HEAD")).strip()
    except Refused:
        pass
    try:
        return text_of(git("rev-parse", "--verify", "-q", "HEAD")).strip()
    except Refused:
        raise Refused("this repository has no commit yet: nothing to check against") from None


def untracked_files():
    names = split_z(git("ls-files", "--others", "--exclude-standard", "-z"))
    return sorted(name for name in names if name and not name.endswith("/"))


def info_attributes_name_generated(top):
    try:
        path = text_of(git("rev-parse", "--git-path", "info/attributes")).strip()
        path = path if os.path.isabs(path) else os.path.join(top, path)
        with open(path, "rb") as handle:
            return b"linguist-generated" in handle.read()
    except (Refused, OSError):
        return False


def generated_by_attribute(base, paths, top):
    """The paths the base commit's .gitattributes mark linguist-generated (set or true)."""
    if not paths or info_attributes_name_generated(top):
        return set()
    work = tempfile.mkdtemp(prefix="ergana-check-")
    try:
        index = os.path.join(work, "index")
        git("read-tree", base, env={"GIT_INDEX_FILE": index})
        env = {"GIT_INDEX_FILE": index, "GIT_ATTR_NOSYSTEM": "1"}
        payload = "".join(f"{p}\0" for p in paths).encode("utf-8", "surrogateescape")
        out = git(
            "-c",
            "core.attributesFile=",
            "check-attr",
            "--cached",
            "--stdin",
            "-z",
            "linguist-generated",
            data=payload,
            env=env,
        )
    finally:
        shutil.rmtree(work, ignore_errors=True)
    fields = split_z(out)
    found = set()
    for at in range(0, len(fields) - 2, 3):
        if fields[at + 2] in ("set", "true"):
            found.add(fields[at])
    return found


def base_heads(shas):
    """{sha: first 8,000 bytes of the blob} through one ``git cat-file --batch``; a sha that is no
    blob (a submodule) has none."""
    shas = sorted(shas)
    heads = {}
    if not shas:
        return heads
    environ = dict(os.environ, LC_ALL="C")
    proc = subprocess.Popen(
        ["git", "cat-file", "--batch"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=environ,
    )

    def feed():
        try:
            proc.stdin.write("".join(f"{sha}\n" for sha in shas).encode())
        except OSError:
            pass
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass

    writer = threading.Thread(target=feed, daemon=True)
    writer.start()
    for sha in shas:
        header = proc.stdout.readline().split()
        if len(header) != 3 or header[1] != b"blob":
            continue
        size = int(header[2])
        keep = proc.stdout.read(min(size, HEAD_BYTES))
        left = size - len(keep)
        while left > 0:
            chunk = proc.stdout.read(min(left, 1 << 20))
            if not chunk:
                break
            left -= len(chunk)
        proc.stdout.read(1)  # the newline after the content
        heads[sha] = keep
    writer.join()
    proc.wait()
    return heads


def extension(path):
    return os.path.splitext(path)[1].lower().lstrip(".")


def has_mark(head):
    first = text_of(head).splitlines()[:5]
    return any(mark in line.lower() for line in first for mark in GENERATED_MARKS)


def read_head(path):
    try:
        if os.path.islink(path):
            return b""
        with open(path, "rb") as handle:
            return handle.read(HEAD_BYTES)
    except OSError:
        return b""


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def binary_header(path, tracked_mode):
    """What git prints for a new binary file."""
    try:
        blob = text_of(git("hash-object", "--", path)).strip()[:7]
    except Refused:
        blob = "0000000"
    mode = tracked_mode or ("100755" if os.access(path, os.X_OK) else "100644")
    return (
        f"diff --git a/{path} b/{path}\nnew file mode {mode}\nindex 0000000..{blob}\n"
        f"Binary files /dev/null and b/{path} differ\n"
    )


def untracked_part(path):
    flags = [f for f in DIFF_FLAGS if f != "-M"]
    out = git(
        "-c",
        f"core.attributesFile={DRIVERS_FILE}",
        "diff",
        "--no-index",
        *flags,
        "--",
        "/dev/null",
        path,
        ok=(0, 1),
        env={"GIT_ATTR_NOSYSTEM": "1"},
    )
    return text_of(out)


def lint_lines(path, part):
    """The lines of a judged file's part that Ergana's linter detection reads."""
    lines = part.splitlines()
    out = []
    header = True
    watch = bool(CONFIG_PATH.search(path)) or path.endswith("pyproject.toml")
    for line in lines:
        if header:
            if line.startswith("@@"):
                header = False
            elif line.startswith("+++ b/"):
                out.append(("path", line))
            continue
        if line.startswith("+") and not line.startswith("+++"):
            if NOQA.search(line) or DISABLE.search(line):
                out.append(("suppress", line))
                continue
        if watch and "ruff" in line and not line.startswith("+++"):
            out.append(("config", line))
    return out


def suppression_diff(judged):
    """Ergana's ``diff``: only what ``detect.changed`` reads, and only when it finds something."""
    chunks = []
    needed = False
    for path, part in judged:
        found = lint_lines(path, part)
        chunks.extend(line for _, line in found)
        needed = needed or any(kind != "path" for kind, _ in found)
        if CONFIG_PATH.search(path) and any(kind == "path" for kind, _ in found):
            needed = True
    return "\n".join(chunks) + "\n" if needed else None


def listed_bytes(paths):
    """What these files take in the list sent to Ergana, as check-input.py writes it."""
    return sum(len(json.dumps(path)) + ENTRY_BYTES for path in paths)


def together(deleted, room, room_bytes):
    """The deleted files ({path: its part}) in at most ``room`` groups and ``room_bytes`` of list when they can: [[path, ...]].
    One a file, then the files of one folder and extension go together, the largest folders first, until they fit. Never across folders: a
    rule is picked by the path of a group's first file, and an area's rule must not miss a file of its own."""
    alike = {}
    for path in deleted:
        alike.setdefault((os.path.dirname(path), extension(path)), []).append(path)
    groups, count, size = [], len(deleted), listed_bytes(deleted)
    for paths in sorted(alike.values(), key=len, reverse=True):
        if count <= room and size <= room_bytes:
            groups += [[path] for path in paths]
            continue
        held, chars = [], MAX_FILE_CHARS
        for path in paths:  # a group stays short enough to be shown, its first line included
            if chars + len(deleted[path]) > MAX_FILE_CHARS - 2 * MAX_PATH_CHARS:
                held.append([])
                chars = 0
            held[-1].append(path)
            chars += len(deleted[path])
        groups += held
        count -= len(paths) - len(held)
        size -= listed_bytes(paths) - listed_bytes(group[0] for group in held)
    return groups


def prepare(top, base):
    """The change's prepared files: ({path, sha, text}, left_out [{path, why}], diff or None)."""
    raw = git("diff", "-M", "--raw", "-z", "--no-abbrev", base)
    tracked = parse_raw(raw)
    files = {}
    for entry in tracked:
        if entry["status"] == "D" and entry["new"] in files:
            continue
        files[entry["new"]] = entry
    for path in untracked_files():
        files.setdefault(path, {"status": "?", "old": None, "new": path, "old_sha": None, "mode": None})
    looked_at = sum(entry["status"] != "D" for entry in files.values())
    if looked_at > MAX_CANDIDATES:
        raise Refused(
            f"the change holds {looked_at} changed files: too many to check; commit or remove"
            " the files that are not part of it"
        )
    for path in files:
        if len(path) > MAX_PATH_CHARS or any(ord(c) < 32 or 127 <= ord(c) < 160 for c in path):
            raise Refused(f"the path {path[:200]!r} is not one the check accepts")
    paths = sorted(files)
    why = {}
    for path in paths:
        entry = files[path]
        names = {path, entry["old"] or path}
        if any(os.path.basename(name) in LOCK_FILES for name in names):
            why[path] = "lock"
    asked = []
    for path in paths:
        if path not in why:
            asked.append(path)
            if files[path]["old"] and files[path]["old"] != path:
                asked.append(files[path]["old"])
    marked = generated_by_attribute(base, asked, top)
    for path in paths:
        if path not in why and (path in marked or files[path]["old"] in marked):
            why[path] = "generated"
    heads = base_heads(
        {
            files[p]["old_sha"]
            for p in paths
            if p not in why and files[p]["old_sha"] and not ZEROS.match(files[p]["old_sha"])
        }
    )
    for path in paths:
        sha = files[path]["old_sha"]
        if path in why or not sha or sha not in heads:
            continue
        head = heads[sha]
        if has_mark(head):
            why[path] = "generated"
        elif b"\0" in head:
            why[path] = "binary"
    judged = [p for p in paths if p not in why]
    locks = [f":(exclude,glob)**/{name}" for name in LOCK_FILES]
    diff = text_of(
        git(
            "-c",
            f"core.attributesFile={DRIVERS_FILE}",
            "diff",
            *DIFF_FLAGS,
            base,
            "--",
            ".",
            *locks,
            env={"GIT_ATTR_NOSYSTEM": "1"},
        )
    )
    parts = split_parts(diff)
    deleted = {p: parts.get(p) or f"diff --git a/{p} b/{p}\n" for p in judged if files[p]["status"] == "D"}
    kept = len(judged) - len(deleted)
    room_bytes = LIST_BYTES - listed_bytes(p for p in judged if p not in deleted)
    groups = {group[0]: group for group in together(deleted, MAX_FILES - kept, room_bytes)}
    if kept + len(groups) > MAX_FILES:
        raise Refused(
            f"the change holds {kept + len(groups)} files to check, more than the {MAX_FILES} a check"
            " takes; commit or remove the files that are not part of it"
        )
    prepared = []
    oversized = []
    for path in judged:
        entry = files[path]
        if path in deleted and path not in groups:
            continue  # shown with the first of its group
        new_file = entry["status"] in ("A", "?")
        head = read_head(path) if new_file else b""
        ext = extension(path)
        if new_file and b"\0" in head and ext and ext not in SOURCE_EXTENSIONS:
            part = binary_header(path, entry["mode"] if entry["status"] == "A" else None)
        elif entry["status"] == "?":
            part = untracked_part(path)
        elif path not in deleted:
            part = parts.get(path) or f"diff --git a/{path} b/{path}\n"
        else:
            group = groups[path]
            part = "".join(deleted[p] for p in group)
            if len(group) > 1:
                part = f"{len(group)} deleted files, judged together: a verdict on any of them names {path}.\n{part}"
        if len(part) > MAX_FILE_CHARS:
            oversized.append({"path": path, "why": "oversized", "chars": len(part)})
            continue
        prepared.append({"path": path, "part": part})
    left_out = [{"path": p, "why": why[p]} for p in paths if p in why] + oversized
    return prepared, left_out, suppression_diff([(f["path"], f["part"]) for f in prepared])


def top_level():
    try:
        return text_of(git("rev-parse", "--show-toplevel")).strip()
    except Refused:
        raise Refused("this folder is not in a git repository") from None


def shell(argv, cwd):
    out = run(argv, cwd=cwd)
    return text_of(out).strip()


def write_private(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)


def reusable(folder, fingerprint):
    try:
        with open(os.path.join(folder, "files.json"), encoding="utf-8") as handle:
            stored = json.load(handle)
        if stored.get("fingerprint") != fingerprint:
            return None
        for item in stored["files"]:
            if not os.path.isfile(os.path.join(folder, item["sha256"] + ".diff")):
                return None
        return stored
    except (OSError, ValueError, KeyError, TypeError):
        return None


def answer(stored):
    out = {
        "files": stored["files"],
        "left_out": stored["left_out"][:LEFT_OUT_SHOWN],
        "left_out_count": stored["left_out_count"],
    }
    if stored.get("diff") is not None:
        out["diff"] = stored["diff"]
    return out


def main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("--session", required=True)
    parser.add_argument("--cwd", default=".")
    parser.add_argument("--fingerprint", default="")
    args = parser.parse_args(argv)
    data = os.environ.get("CLAUDE_PLUGIN_DATA", "")
    folder = None
    try:
        if not data:
            raise Refused("the plugin's data folder is not set")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", args.session):
            raise Refused("no session id")
        try:
            os.chdir(args.cwd)
        except OSError:
            raise Refused("no working folder") from None
        top = top_level()
        os.chdir(top)
        key = shell([FINGERPRINT, "--key", "."], top)
        if not key.isdigit():
            raise Refused("this folder is not in a git repository")
        fingerprint = args.fingerprint
        if not re.fullmatch(r"[0-9a-f]{64}", fingerprint):
            try:
                fingerprint = shell([FINGERPRINT, "."], top)
            except Refused:
                fingerprint = ""
        if not re.fullmatch(r"[0-9a-f]{64}", fingerprint):
            raise Refused("the repository's fingerprint cannot be computed: no commit yet?")
        os.umask(0o077)
        folder = os.path.join(data, "check", f"{args.session}.{key}")
        stored = reusable(folder, fingerprint)
        if stored is None:
            shutil.rmtree(folder, ignore_errors=True)
            base = base_of()
            prepared, left_out, diff = prepare(top, base)
            os.makedirs(folder, mode=0o700, exist_ok=True)
            os.chmod(folder, 0o700)
            listing = []
            for item in prepared:
                blob = item["part"].encode("utf-8")
                sha = hashlib.sha256(blob).hexdigest()
                write_private(os.path.join(folder, sha + ".diff"), blob)
                listing.append({"path": item["path"], "sha256": sha, "chars": len(item["part"])})
            if diff is not None:
                write_private(os.path.join(folder, "diff.txt"), diff.encode("utf-8"))
            stored = {
                "fingerprint": fingerprint,
                "files": listing,
                "left_out": left_out,
                "left_out_count": len(left_out),
                "diff": diff,
            }
            write_private(
                os.path.join(folder, "files.json"), json.dumps(stored, ensure_ascii=False).encode()
            )
        print(json.dumps(answer(stored), ensure_ascii=False))
        return 0
    except Refused as error:
        if folder:
            shutil.rmtree(folder, ignore_errors=True)
        print(json.dumps({"error": str(error)}, ensure_ascii=False))
        return 1
    except Exception as error:  # a bug here must refuse the check, never let it through unprepared
        if folder:
            shutil.rmtree(folder, ignore_errors=True)
        print(json.dumps({"error": f"preparing the change failed: {type(error).__name__}"}))
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
