#!/usr/bin/env python3
"""The existing code closest to what a check's files add, for the judge to read beside them. No model, nothing sent.

Usage: python3 -I existing-code.py --cwd <folder> --folder <check folder> [--seconds N]
(standard library only; Python 3.9; git). The check folder is the one check-prepare.py wrote (files.json and one
<sha256>.diff per file). For each file whose prepared diff has not been looked at yet it writes
`existing/<diff sha256>.txt` in that folder (0600; empty when nothing resembles it) and prints one JSON object:
{"units": <how many units the files hold in all>, "computed": [<paths looked at now>], "indexed": <units indexed now>},
and "skipped", why files were left without an answer now: "files" (too many), "time", "base" (no base commit) or "other".

Where the code comes from: the change's base commit (`git merge-base HEAD origin/HEAD`, else HEAD), read as git
objects (`git ls-tree`, `git cat-file --batch`), never the working tree: a file the change edits is seen as the base
had it, so the judge is shown what the change was written beside, not the change itself. The index is built only when
a file has no answer yet, so a check that gains one file looks at that file alone. A unit is a Python function, class
method or module-level assignment (python's `ast`), or a TypeScript/TSX declaration (a regular expression), each with
its words (identifiers cut into their parts, strings, numbers); the words are weighted by how rare they are in the
repository (idf), and a file's added lines are matched to the units sharing the most weight (cosine). At most 6 units
per file and 5,000 characters, never a unit of the file itself. The prototype held 25 of 39 known violations in the judge's
view without it, and 32 with it.

Any failure (no git, no base, too many files, over its time budget) writes nothing for the files left: the check runs
as it did before. Never an exception, never a path outside the repository's own objects.

The code is data on this machine: it goes to the judge in its conversation (check-work.py), never to Ergana.
"""

import argparse
import ast
import collections
import json
import math
import os
import re
import subprocess
import sys
import time

CODE_EXTENSIONS = (".py", ".ts", ".tsx")
PROSE = (".md", ".txt", ".rst")  # judged with their own question, and no code of the repository resembles them
SKIPPED_FOLDERS = frozenset(
    "tests test __tests__ node_modules vendor generated migrations dist build .venv venv __pycache__".split()
)
SKIPPED_NAME = re.compile(r"api-types|\.stories\.|\.test\.|\.spec\.|(^|/)test_[^/]*\.py$|\.d\.ts$")
MAX_FILE_BYTES = 200_000
MAX_INDEXED_FILES = 8_000
MAX_INDEXED_BYTES = 40_000_000
MAX_DOC_FREQUENCY = 400  # a word in more units than this tells nothing
TOP_UNITS = 6
MAX_CHARS = 5_000
SNIPPET_LINES = 14
SNIPPET_CHARS = 900
MIN_SIMILARITY = 0.22
DEFAULT_SECONDS = 8

WORDS = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}|\b\d{2,}\b|'[^'\n]{3,40}'|\"[^\"\n]{3,40}\"")
SUBWORDS = re.compile(r"[A-Z]?[a-z]{3,}|[A-Z]{3,}|\d{2,}")
TS_START = re.compile(r"(export |async )*(function|const|class|type|interface)\b")
DEFINITION = re.compile(r"(?m)^(?=(?:export |async )*(?:def|class|function|const) |[A-Z_]{3,}\b.*=)")


class Skip(Exception):
    """Nothing can be shown: the check goes on without."""


def words(text):
    out = set()
    for raw in WORDS.findall(text):
        raw = raw.strip("'\"")
        out.add(raw.lower())
        for part in SUBWORDS.findall(raw):
            out.add(part.lower())
    return out


def units_of(path, source):
    """(first line, text) of each unit of one file."""
    lines = source.split("\n")
    if path.endswith(".py"):
        try:
            tree = ast.parse(source)
        except (SyntaxError, ValueError):
            return
        for node in tree.body:
            found = [node]
            if isinstance(node, ast.ClassDef):
                found += [m for m in node.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))]
            for unit in found:
                if isinstance(unit, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Assign, ast.AnnAssign)):
                    yield unit.lineno, "\n".join(lines[unit.lineno - 1 : unit.end_lineno])
    else:
        starts = [i for i, line in enumerate(lines) if TS_START.match(line)] + [len(lines)]
        for first, last in zip(starts, starts[1:]):
            yield first + 1, "\n".join(lines[first:last]).rstrip()


def git(top, args, data=None, timeout=20):
    timeout = max(1.0, timeout)
    try:
        done = subprocess.run(["git", "-C", top] + args, input=data, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise Skip("time")
    except (OSError, subprocess.SubprocessError):
        raise Skip("git")
    if done.returncode != 0:
        raise Skip("git")
    return done.stdout


def base_of(top):
    try:
        return git(top, ["merge-base", "HEAD", "origin/HEAD"]).decode().strip()
    except Skip:
        try:
            return git(top, ["rev-parse", "--verify", "HEAD"]).decode().strip()
        except Skip:
            raise Skip("base")


def wanted(path):
    parts = path.split("/")
    return (
        path.endswith(CODE_EXTENSIONS)
        and not SKIPPED_FOLDERS.intersection(parts[:-1])
        and not SKIPPED_NAME.search(path)
    )


class Index:
    """The units of the base commit's code, found by their words."""

    def __init__(self, top, base, until):
        listing = git(top, ["ls-tree", "-r", "-z", "--long", base], timeout=until - time.monotonic())
        chosen = []
        for entry in listing.split(b"\0"):
            head, _, raw = entry.partition(b"\t")
            fields = head.split()
            if len(fields) != 4 or fields[1] != b"blob" or not fields[3].isdigit():
                continue
            path = raw.decode("utf-8", "replace")
            if wanted(path) and int(fields[3]) <= MAX_FILE_BYTES:
                chosen.append((path, fields[2].decode(), int(fields[3])))
        if len(chosen) > MAX_INDEXED_FILES:
            raise Skip("files")
        chosen.sort()
        total, kept = 0, []
        for item in chosen:
            if total + item[2] > MAX_INDEXED_BYTES:
                break
            total += item[2]
            kept.append(item)
        blobs = git(top, ["cat-file", "--batch"], b"".join(sha.encode() + b"\n" for _, sha, _ in kept),
                     timeout=until - time.monotonic())
        self.units = []  # (path, line, text, words)
        offset = 0
        for path, sha, _size in kept:
            if time.monotonic() > until:
                raise Skip("time")
            end = blobs.index(b"\n", offset)
            header = blobs[offset:end].split()
            if len(header) != 3 or header[0].decode() != sha or header[1] != b"blob":
                raise Skip("cat-file")
            size = int(header[2])
            body = blobs[end + 1 : end + 1 + size]
            offset = end + 1 + size + 1
            for line, text in units_of(path, body.decode("utf-8", "replace")):
                self.units.append((path, line, text, words(text)))
        frequency = collections.Counter(w for unit in self.units for w in unit[3])
        count = len(self.units)
        self.idf = lambda w: math.log(1 + count / (1 + frequency[w]))
        self.postings = collections.defaultdict(list)
        for number, unit in enumerate(self.units):
            for w in unit[3]:
                if frequency[w] < MAX_DOC_FREQUENCY:
                    self.postings[w].append(number)
        self.norms = [math.sqrt(sum(self.idf(w) ** 2 for w in unit[3])) for unit in self.units]

    def closest(self, path, diff):
        """The `[path:line]` snippets nearest the blocks `diff` adds, never a unit of `path`."""
        best = {}
        for hunk in re.split(r"(?m)^@@.*$", diff)[1:]:
            blocks, run = [], []
            for line in hunk.split("\n") + [""]:
                if line.startswith("+"):
                    run.append(line[1:])
                elif run:
                    blocks.append("\n".join(run))
                    run = []
            for block in blocks:
                for piece in DEFINITION.split(block):
                    mine = words(piece)
                    if len(mine) < 3:
                        continue
                    score = collections.Counter()
                    for w in mine:
                        for number in self.postings.get(w, ()):
                            score[number] += self.idf(w) ** 2
                    norm = math.sqrt(sum(self.idf(w) ** 2 for w in mine))
                    for number, value in score.most_common(40):
                        if self.units[number][0] == path:
                            continue
                        similarity = value / (norm * self.norms[number])
                        if similarity > best.get(number, 0):
                            best[number] = similarity
        out, size = [], 0
        ranked = sorted(best.items(), key=lambda kv: (-kv[1], self.units[kv[0]][0], self.units[kv[0]][1]))
        for number, similarity in ranked[:TOP_UNITS]:
            if similarity < MIN_SIMILARITY:
                break
            unit = self.units[number]
            snippet = "\n".join(unit[2].split("\n")[:SNIPPET_LINES])[:SNIPPET_CHARS]
            if size + len(snippet) > MAX_CHARS:
                break
            out.append(f"[{unit[0]}:{unit[1]}]\n{snippet}")
            size += len(snippet)
        return out


def write_private(path, text):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)


def read_text(path):
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read()
    except OSError:
        return None


def run(cwd, folder, seconds):
    until = time.monotonic() + seconds
    top = git(cwd, ["rev-parse", "--show-toplevel"], timeout=until - time.monotonic()).decode().strip()
    base = base_of(top)
    stored = read_text(os.path.join(folder, "files.json"))
    try:
        files = json.loads(stored)["files"]
    except (TypeError, ValueError, KeyError):
        raise Skip("files.json")
    mine = os.path.join(folder, "existing")
    os.makedirs(mine, mode=0o700, exist_ok=True)
    # What was found is of one base commit: another base starts again, and a base that failed once is not tried
    # again by every begin_check.
    marker = os.path.join(mine, "base")
    if (read_text(marker) or "").strip() != base:
        for name in os.listdir(mine):
            os.remove(os.path.join(mine, name))
        write_private(marker, base + "\n")
    if os.path.exists(os.path.join(mine, "failed")):
        raise Skip(None)  # it failed before for this base, and that was told
    todo = []
    for entry in files:
        sha, path = entry.get("sha256"), entry.get("path")
        if isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{64}", sha) and isinstance(path, str):
            if not os.path.exists(os.path.join(mine, sha + ".txt")):
                todo.append((path, sha))
    computed, indexed, skipped = [], 0, {}
    if todo:
        try:
            index = Index(top, base, until)
        except Skip:
            write_private(os.path.join(mine, "failed"), "")
            raise
        indexed = len(index.units)
        for path, sha in todo:
            if time.monotonic() > until:
                skipped = {"skipped": "time"}
                break  # the files left are looked at by the next call
            diff = read_text(os.path.join(folder, sha + ".diff")) or ""
            found = [] if path.endswith(PROSE) else index.closest(path, diff)
            write_private(os.path.join(mine, sha + ".txt"), "\n\n".join(found) + ("\n" if found else ""))
            computed.append(path)
    units = sum(1 for e in files if (read_text(os.path.join(mine, str(e.get("sha256")) + ".txt")) or "").strip())
    return {"units": units, "computed": computed, "indexed": indexed, **skipped}


def main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("--cwd", required=True)
    parser.add_argument("--folder", required=True)
    parser.add_argument("--seconds", type=float, default=DEFAULT_SECONDS)
    args = parser.parse_args(argv)
    try:
        result = run(args.cwd, args.folder, args.seconds)
    except (Skip, OSError, ValueError, LookupError) as error:
        result = {"units": 0, "computed": [], "indexed": 0}
        why = error.args[0] if isinstance(error, Skip) else "other"
        if why:
            result["skipped"] = why if why in ("files", "time", "base") else "other"
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
