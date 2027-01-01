#!/usr/bin/env python3
"""check-prepare.py: the code the rules check judges is prepared on the machine, and only file names,
sizes and hashes (plus the suppression lines detect.changed reads) leave it:
    python3 tests/check-prepare.test.py
Each case runs the script on a throwaway repository: git's drivers (the changed function whole), every
left-out kind judged by the base commit only (a marker or a NUL byte the change adds, a new file's own
header or a local attribute hide no code), a new binary file shown by its header, a rename, a subfolder
as working folder, the suppression lines, the limits and the git options (nothing newer than 2.28)."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

here = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(here, "..", "plugins", "ergana", "scripts", "check-prepare.py")
fails = 0
ENV = {
    "PATH": os.environ.get("PATH", ""),
    "HOME": "/nonexistent",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@t",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@t",
    "LC_ALL": "C",
}


def check(name, ok, detail=""):
    global fails
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else "  " + str(detail)[:600]))
    fails += not ok


def git(repo, *args):
    done = subprocess.run(["git", *args], cwd=repo, env=ENV, capture_output=True)
    assert done.returncode == 0, (args, done.stderr)
    return done.stdout


def put(repo, path, content):
    full = os.path.join(repo, path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "wb") as handle:
        handle.write(content if isinstance(content, bytes) else content.encode())


def fresh(base_files):
    """A repository whose first commit holds ``base_files``; returns (root, plugin data folder)."""
    root = tempfile.mkdtemp()
    repo = os.path.join(root, "repo")
    os.makedirs(repo)
    git(repo, "init", "-q")
    for path, content in base_files.items():
        put(repo, path, content)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base")
    return root, repo


def prepare(repo, data, cwd=None, session="s1"):
    done = subprocess.run(
        [sys.executable, "-I", SCRIPT, "--session", session, "--cwd", cwd or repo],
        env=dict(ENV, CLAUDE_PLUGIN_DATA=data),
        capture_output=True,
        text=True,
    )
    try:
        out = json.loads(done.stdout)
    except ValueError:
        out = {"error": "not json: " + done.stdout + done.stderr}
    return done.returncode, out


def folder_of(data):
    root = os.path.join(data, "check")
    names = os.listdir(root) if os.path.isdir(root) else []
    return os.path.join(root, names[0]) if names else None


def diff_of(data, entry):
    with open(os.path.join(folder_of(data), entry["sha256"] + ".diff"), encoding="utf-8") as handle:
        return handle.read()


def paths(out):
    return [f["path"] for f in out.get("files", [])]


def left(out):
    return {e["path"]: e["why"] for e in out.get("left_out", [])}


def with_case(base_files, change):
    root, repo = fresh(base_files)
    data = os.path.join(root, "data")
    change(repo)
    code, out = prepare(repo, data)
    return code, out, data, repo, root


PY = "".join(f"    v{n} = {n}\n" for n in range(30))
BASE_PY = f"import os\n\n\ndef first():\n{PY}    return 1\n\n\ndef second():\n{PY}    return 2\n"

# -- git's drivers: the changed function whole ----------------------------------------------------
GO_BODY = "".join(f"\tv{n} := {n}\n" for n in range(25))
JAVA_BODY = "".join(f"        int v{n} = {n};\n" for n in range(25))
RS_BODY = "".join(f"    let v{n} = {n};\n" for n in range(25))
TS_BODY = "".join(f"  const v{n} = {n};\n" for n in range(25))
drivers = {
    "a.py": BASE_PY,
    "a.go": f"package a\n\nfunc First() int {{\n{GO_BODY}\treturn 1\n}}\n\nfunc Second() int {{\n{GO_BODY}\treturn 2\n}}\n",
    "A.java": f"class A {{\n    int first() {{\n{JAVA_BODY}        return 1;\n    }}\n\n    int second() {{\n{JAVA_BODY}        return 2;\n    }}\n}}\n",
    "a.rs": f"fn first() -> i32 {{\n{RS_BODY}    1\n}}\n\nfn second() -> i32 {{\n{RS_BODY}    2\n}}\n",
    "a.ts": f"export function first() {{\n{TS_BODY}  return 1;\n}}\n\nexport function second() {{\n{TS_BODY}  return 2;\n}}\n",
}


def edit_second(repo):
    for name, old, new in (
        ("a.py", "    return 2", "    return 22"),
        ("a.go", "\treturn 2", "\treturn 22"),
        ("A.java", "        return 2;", "        return 22;"),
        ("a.rs", "    2\n}", "    22\n}"),
        ("a.ts", "  return 2;", "  return 22;"),
    ):
        full = os.path.join(repo, name)
        text = open(full).read()
        assert old in text
        put(repo, name, text.replace(old, new))


code, out, data, repo, root = with_case(drivers, edit_second)
check("drivers-run", code == 0 and sorted(paths(out)) == sorted(drivers), out)
for entry in out.get("files", []):
    text = diff_of(data, entry)
    # the function the change sits in is shown from its first line to its last, and not the other one
    head = {"a.py": "def second", "a.go": "func Second", "A.java": "    int second", "a.rs": "fn second",
            "a.ts": "export function second"}[entry["path"]]
    lines = text.splitlines()
    first_line = next((i for i, l in enumerate(lines) if l.startswith(" " + head)), None)
    check("driver-" + entry["path"], first_line is not None and any("v24" in l for l in lines[first_line:])
          and not any("first" in l for l in lines[4:] if not l.startswith("@@")), text[:500])
check("sha-and-length", all(hashlib.sha256(diff_of(data, e).encode()).hexdigest() == e["sha256"]
                            and len(diff_of(data, e)) == e["chars"] for e in out["files"]), out)
check("only-names-sizes-hashes", all(set(e) == {"path", "sha256", "chars"} for e in out["files"])
      and "diff" not in out, out)
fmode = os.stat(folder_of(data)).st_mode & 0o777
modes = {os.stat(os.path.join(folder_of(data), n)).st_mode & 0o777 for n in os.listdir(folder_of(data))}
check("folder-0700-files-0600", fmode == 0o700 and modes == {0o600}, (oct(fmode), modes))
shutil.rmtree(root)

# -- the left-out kinds ---------------------------------------------------------------------------
base = {
    ".gitattributes": "gen/** linguist-generated\n*.pb.go linguist-generated=true\nhand/** -linguist-generated\n",
    "uv.lock": "a\n",
    "web/package-lock.json": "{}\n",
    "gen/old.py": "x = 1\n",
    "hdr_at.py": "# auto-generated by tool\nx = 1\n",
    "hdr_gen.ts": "// @generated\nx\n",
    "hdr_go.go": "// Code generated by protoc. DO NOT EDIT.\npackage a\n",
    "hdr_edit.c": "/* DO NOT EDIT */\nint x;\n",
    "late.py": "a\nb\nc\nd\ne\n# auto-generated\nx = 1\n",
    "blob.dat": b"a\0b\n",
    "plain.py": "x = 1\n",
    "plain2.py": "# a plain file\nx = 1\n",
    "script": "#!/bin/sh\necho hi\n",
}


def change_all(repo):
    for name in ("uv.lock", "web/package-lock.json", "gen/old.py", "hdr_at.py", "hdr_gen.ts", "hdr_go.go",
                 "hdr_edit.c", "late.py", "blob.dat", "plain.py"):
        full = os.path.join(repo, name)
        with open(full, "ab") as handle:
            handle.write(b"y\n")
    # what the change adds hides no code: a marker, a NUL byte, in a file that was plain at the base
    put(repo, "plain2.py", "# auto-generated\nDO NOT EDIT\nx = 2\n")
    with open(os.path.join(repo, "script"), "ab") as handle:
        handle.write(b"\0more\n")
    # new files: a path the base marks is left out; a header of its own never is
    put(repo, "gen/new.py", "x = 1\n")
    put(repo, "api/x.pb.go", "package x\n")
    put(repo, "hand/y.py", "x = 1\n")
    put(repo, "newgen.py", "# auto-generated\nx = 1\n")
    put(repo, "other/package-lock.json", "{}\n")
    put(repo, "sub/yarn.lock", "x\n")


code, out, data, repo, root = with_case(base, change_all)
why = left(out)
check("left-out-lock", why.get("uv.lock") == "lock" and why.get("web/package-lock.json") == "lock"
      and why.get("other/package-lock.json") == "lock" and why.get("sub/yarn.lock") == "lock", out)
check("left-out-attribute-by-path", why.get("gen/old.py") == "generated" and why.get("gen/new.py") == "generated"
      and why.get("api/x.pb.go") == "generated", out)
check("attribute-unset-judged", "hand/y.py" in paths(out), out)
check("left-out-base-header", all(why.get(p) == "generated" for p in ("hdr_at.py", "hdr_gen.ts", "hdr_go.go", "hdr_edit.c")), out)
check("header-past-line-5-judged", "late.py" in paths(out) and "late.py" not in why, out)
check("left-out-base-binary", why.get("blob.dat") == "binary", out)
check("marker-the-change-adds-hides-nothing", "plain2.py" in paths(out) and "plain2.py" not in why, out)
check("new-files-own-header-hides-nothing", "newgen.py" in paths(out) and "newgen.py" not in why, out)
check("extensionless-with-nul-judged-as-text", "script" in paths(out), out)
script_entry = next((e for e in out["files"] if e["path"] == "script"), None)
text = diff_of(data, script_entry) if script_entry else ""
check("extensionless-nul-text-shown", "+\0more" in text and "Binary files" not in text, text)
check("plain-judged", "plain.py" in paths(out), out)
check("left-out-count", out.get("left_out_count") == len(why) == 12, (out.get("left_out_count"), why))
check("paths-sorted", paths(out) == sorted(paths(out)) and [e["path"] for e in out["left_out"]] == sorted(why), out)
shutil.rmtree(root)

# -- new files: NUL bytes -------------------------------------------------------------------------


def new_files(repo):
    put(repo, "data.xlsx", b"PK\0\0binary")
    put(repo, "src.py", b"x = '\0'\n")
    put(repo, "App.tsx", b"const a = '\0';\n")
    put(repo, "tracked.png", b"\x89PNG\0\0")
    git(repo, "add", "tracked.png", "src.py")
    put(repo, "notes.txt", "plain\n")


code, out, data, repo, root = with_case({"keep.txt": "k\n"}, new_files)
by = {e["path"]: diff_of(data, e) for e in out.get("files", [])}
check("new-xlsx-header-only", "Binary files /dev/null and b/data.xlsx differ" in by.get("data.xlsx", "")
      and "PK" not in by.get("data.xlsx", ""), by.get("data.xlsx"))
check("new-tracked-png-header-only", "Binary files /dev/null and b/tracked.png differ" in by.get("tracked.png", ""), by)
check("new-source-with-nul-is-text", "+x = '\0'" in by.get("src.py", "") and "+const a = '\0';" in by.get("App.tsx", ""), by)
check("new-text-judged", "+plain" in by.get("notes.txt", ""), by)
check("header-only-has-no-plus-line", "+++ b/data.xlsx" not in by.get("data.xlsx", ""), by)
shutil.rmtree(root)

# -- a local attribute hides no code --------------------------------------------------------------


def local_attrs(repo):
    with open(os.path.join(repo, ".git", "info", "attributes"), "a") as handle:
        handle.write("*.py -diff\nsecret.py linguist-generated\n*.bin binary\n")
    put(repo, "secret.py", "x = 1\n")
    put(repo, "plain.py", "x = 2  # changed\n")
    put(repo, "thing.bin", "text but named bin\n")


code, out, data, repo, root = with_case({"plain.py": "x = 1\n"}, local_attrs)
by = {e["path"]: diff_of(data, e) for e in out.get("files", [])}
check("info-attributes-generated-not-trusted", "secret.py" in by and not out.get("left_out"), out)
check("local-minus-diff-still-shows-code", "+x = 2  # changed" in by.get("plain.py", ""), by)
check("local-binary-attribute-still-shows-code", "+text but named bin" in by.get("thing.bin", ""), by)
shutil.rmtree(root)

# worktree .gitattributes of the change (not the base) never leaves a file out
code, out, data, repo, root = with_case(
    {"x.py": "a = 1\n"},
    lambda r: (put(r, ".gitattributes", "x.py linguist-generated\n"), put(r, "x.py", "a = 2\n")),
)
check("gitattributes-the-change-adds-hides-nothing", "x.py" in paths(out) and not out.get("left_out"), out)
shutil.rmtree(root)

# -- a rename, a deletion, a subfolder ------------------------------------------------------------


def rename(repo):
    git(repo, "mv", "old_name.py", "new_name.py")
    with open(os.path.join(repo, "new_name.py"), "a") as handle:
        handle.write("extra = 1\n")
    git(repo, "mv", "gen_old.py", "gen_new.py")
    os.remove(os.path.join(repo, "gone.py"))


big = "".join(f"line {n}\n" for n in range(40))
code, out, data, repo, root = with_case(
    {"old_name.py": big, "gen_old.py": "# @generated\n" + big, "gone.py": "bye = 1\n"}, rename
)
by = {e["path"]: diff_of(data, e) for e in out.get("files", [])}
check("rename-judged-under-new-path", "new_name.py" in by and "rename from old_name.py" in by["new_name.py"]
      and "+extra = 1" in by["new_name.py"], by)
check("rename-of-generated-at-base-left-out", left(out).get("gen_new.py") == "generated", out)
check("deletion-header-only", "gone.py" in by and "-bye" not in by["gone.py"] and "deleted file mode" in by["gone.py"], by)
shutil.rmtree(root)

root, repo = fresh({"app/a.py": BASE_PY, "app/b.py": "b = 1\n"})
data = os.path.join(root, "data")
put(repo, "app/a.py", BASE_PY.replace("return 2", "return 22"))
put(repo, "top.txt", "new\n")
os.makedirs(os.path.join(repo, "deep", "er"))
code, out = prepare(repo, data, cwd=os.path.join(repo, "deep", "er"))
check("subfolder-cwd-from-the-top-level", code == 0 and paths(out) == ["app/a.py", "top.txt"], out)
code2, out2 = prepare(repo, data, cwd=os.path.join(repo, "deep"))
check("one-folder-per-checkout", len(os.listdir(os.path.join(data, "check"))) == 1 and out2 == out, (out, out2))
shutil.rmtree(root)

# -- untracked: ignored files and nested checkouts are left out --------------------------------------
root, repo = fresh({".gitignore": "ignored.txt\n", "k.txt": "k\n"})
data = os.path.join(root, "data")
put(repo, "ignored.txt", "x\n")
put(repo, "fresh.txt", "x\n")
nested = os.path.join(repo, "nested")
os.makedirs(nested)
git(nested, "init", "-q")
put(nested, "inner.py", "x = 1\n")
code, out = prepare(repo, data)
check("ignored-and-nested-left-out", code == 0 and paths(out) == ["fresh.txt"] and not out["left_out"], out)
shutil.rmtree(root)

# -- bytes that are not UTF-8 ---------------------------------------------------------------------
root, repo = fresh({"k.txt": "k\n"})
data = os.path.join(root, "data")
put(repo, "latin.txt", b"caf\xe9\n")
code, out = prepare(repo, data)
text = diff_of(data, out["files"][0]) if code == 0 else ""
check("non-utf8-replaced", "caf�" in text and out["files"][0]["chars"] == len(text)
      and out["files"][0]["sha256"] == hashlib.sha256(text.encode()).hexdigest(), out)
shutil.rmtree(root)

# -- the suppression lines detect.changed reads ---------------------------------------------------
base = {
    "a.py": "x = 1\n",
    "b.ts": "let y = 1\n",
    "pyproject.toml": "[project]\nname = 'a'\n\n[tool.ruff]\nline-length = 88\n",
    "ruff.toml": "line-length = 88\n",
    "c.py": "z = 1\n",
}


def suppress(repo):
    put(repo, "a.py", "x = 1  # noqa: E501\nsecret_code = 2\n")
    put(repo, "b.ts", "let y = 1\n// eslint-disable-next-line no-console\nconsole.log(secret)\n")
    put(repo, "pyproject.toml", "[project]\nname = 'a'\n\n[tool.ruff]\nline-length = 100\n")
    put(repo, "ruff.toml", "line-length = 100\nsecret = 1\n")
    put(repo, "c.py", "z = 1\nother = 2  # not a suppression\n")


code, out, data, repo, root = with_case(base, suppress)
d = out.get("diff", "")
check("diff-has-paths-and-suppressions", all(s in d.splitlines() for s in (
    "+++ b/a.py", "+x = 1  # noqa: E501", "+++ b/b.ts", "+// eslint-disable-next-line no-console",
    "+++ b/c.py", "+++ b/pyproject.toml", "+++ b/ruff.toml")), d)
check("diff-has-ruff-lines", "+line-length = 100" not in d and "-[tool.ruff]" not in d and " [tool.ruff]" in d.splitlines(), d)
check("diff-never-other-code", not any(s in d for s in ("secret_code", "console.log", "secret = 1", "not a suppression")), d)
with open(os.path.join(folder_of(data), "diff.txt"), encoding="utf-8") as handle:
    check("diff-in-diff-txt", handle.read() == d, d)
shutil.rmtree(root)

code, out, data, repo, root = with_case({"a.py": "x = 1\n"}, lambda r: put(r, "a.py", "x = 2\n"))
check("no-diff-when-not-needed", code == 0 and "diff" not in out and not os.path.exists(os.path.join(folder_of(data), "diff.txt")), out)
shutil.rmtree(root)
code, out, data, repo, root = with_case({"pyproject.toml": "[project]\nname = 'a'\n"},
                                        lambda r: put(r, "pyproject.toml", "[project]\nname = 'b'\n"))
check("no-diff-for-pyproject-without-ruff", "diff" not in out, out)
shutil.rmtree(root)

# -- limits ---------------------------------------------------------------------------------------
root, repo = fresh({"k.txt": "k\n"})
data = os.path.join(root, "data")
put(repo, "fixtures/big.json", "x" * 100 + "\n" + ("y" * 79 + "\n") * 12000)  # ~960,000 characters
code, out = prepare(repo, data)
check("a-file-up-to-the-limit-is-handed-over-whole", code == 0 and out["files"][0]["chars"] > 900_000, out)
put(repo, "fixtures/huge.json", ("y" * 79 + "\n") * 13000)
code, out = prepare(repo, data)
left = [e for e in out.get("left_out", []) if e["path"] == "fixtures/huge.json"]
check("a-file-past-the-limit-is-left-out-and-the-rest-handed-over",
      code == 0 and len(left) == 1 and left[0]["why"] == "oversized" and left[0]["chars"] > 1_000_000
      and [f["path"] for f in out["files"]] == ["fixtures/big.json"], out)
shutil.rmtree(root)

# A folder removed never holds a change back: past the limit its files go together, every name still shown.
gone = [f"bench/docs/run{n % 3}/case{n}.{'json' if n % 2 else 'py'}" for n in range(1_300)]
root, repo = fresh({"k.txt": "k\n", "old.py": "o = 1\n", **{path: f"{path}\n" for path in gone}})
data = os.path.join(root, "data")
shutil.rmtree(os.path.join(repo, "bench"))
put(repo, "k.txt", "k2\n")
code, out = prepare(repo, data)
parts = {}
for item in out.get("files", []):
    with open(os.path.join(folder_of(data), item["sha256"] + ".diff"), encoding="utf-8") as handle:
        parts[item["path"]] = handle.read()
check("a-large-removal-is-taken", code == 0 and len(parts) < 1_200 and "+k2" in parts["k.txt"], out.get("error") or list(parts))
check("its-files-go-by-folder-and-extension", all(
    path in gone and len({(os.path.dirname(p), p[-3:]) for p in re.findall(r"^diff --git a/(\S+)", part, re.M)}) == 1
    for path, part in parts.items() if path != "k.txt"), list(parts))
check("every-deleted-name-is-shown", sorted(re.findall(r"^diff --git a/(\S+)", "".join(parts.values()), re.M))
      == sorted([*gone, "k.txt"]) and "".join(parts.values()).count("deleted file mode") == 1_300)
check("a-folder-goes-together-only-when-needed", any(path != "k.txt" and part.count("diff --git") == 1
      for path, part in parts.items()), len(parts))
git(repo, "checkout", "-q", ".")
os.unlink(os.path.join(repo, gone[0]))
os.unlink(os.path.join(repo, gone[3]))
code, out = prepare(repo, data)
check("a-small-removal-goes-file-by-file", sorted(f["path"] for f in out["files"]) == sorted([gone[0], gone[3]]), out)
git(repo, "checkout", "-q", ".")
for n in range(1_201):
    put(repo, f"new/n{n}.txt", "n\n")
code, out = prepare(repo, data)
check("too-many-files-to-read-still-refuse", code == 1 and "1201 files to check" in out["error"], out)
shutil.rmtree(root)

# Files of different folders are never judged as one: a rule of one folder would miss its own.
apart = [f"area{n}/old.py" for n in range(1_201)]
root, repo = fresh({"k.txt": "k\n", **{path: f"{path}\n" for path in apart}})
for path in apart:
    os.unlink(os.path.join(repo, path))
code, out = prepare(repo, os.path.join(root, "data"))
check("removed-folders-are-never-mixed", code == 1 and "1201 files to check" in out["error"], out)
shutil.rmtree(root)

# Long names fill the request to Ergana before the count does: their folders go together too.
long = [f"{'d' * 90}{n % 30:02}/{'f' * 20}{n:04}.txt" for n in range(1_500)]
root, repo = fresh({"k.txt": "k\n", **{path: f"{path}\n" for path in long}})
for path in long:
    os.unlink(os.path.join(repo, path))
code, out = prepare(repo, os.path.join(root, "data"))
check("long-names-leave-room-in-the-request", code == 0 and len(json.dumps(out["files"]).encode()) < 130_000
      and len(out["files"]) > 30, out.get("error") or len(json.dumps(out["files"])))
shutil.rmtree(root)

# A folder whose names alone pass what one file may hold is handed in several, none left out.
flat = [f"flat/{'n' * 190}{n:05}.txt" for n in range(2_400)]
root, repo = fresh({"k.txt": "k\n", **{path: "" if n % 2 else f"{n}\n" for n, path in enumerate(flat)}})
data = os.path.join(root, "data")
shutil.rmtree(os.path.join(repo, "flat"))
code, out = prepare(repo, data)
text = ""
for item in out.get("files", []):
    with open(os.path.join(folder_of(data), item["sha256"] + ".diff"), encoding="utf-8") as handle:
        text += handle.read()
check("a-very-large-folder-is-shown-whole", code == 0 and out["left_out_count"] == 0 and len(out["files"]) > 1
      and sorted(re.findall(r"^diff --git a/(\S+)", text, re.M)) == flat, out.get("error") or len(out["files"]))
shutil.rmtree(root)

root, repo = fresh({"k.txt": "k\n"})
data = os.path.join(root, "data")
put(repo, "bad\tname.txt", "x\n")
code, out = prepare(repo, data)
check("a-path-with-a-control-character-refuses", code == 1 and "not one the check accepts" in out["error"], out)
shutil.rmtree(root)

# -- failures -------------------------------------------------------------------------------------
root = tempfile.mkdtemp()
code, out = prepare(root, os.path.join(root, "data"))
check("no-git-repository-refuses", code == 1 and "git repository" in out["error"], out)
empty = os.path.join(root, "empty")
os.makedirs(empty)
git(empty, "init", "-q")
code, out = prepare(empty, os.path.join(root, "data"))
check("no-commit-refuses", code == 1 and out.get("error"), out)
check("no-folder-left-after-a-failure", not os.path.exists(os.path.join(root, "data", "check"))
      or not os.listdir(os.path.join(root, "data", "check")), os.listdir(root))
shutil.rmtree(root)

# -- reuse: the same fingerprint keeps the folder, another empties it ---------------------------------
root, repo = fresh({"a.py": "x = 1\n"})
data = os.path.join(root, "data")
put(repo, "a.py", "x = 2\n")
code, first = prepare(repo, data)
folder = folder_of(data)
with open(os.path.join(folder, "check_id"), "w") as handle:
    handle.write("11111111-1111-1111-1111-111111111111\n")
with open(os.path.join(folder, "nonce"), "w") as handle:
    handle.write("0123456789abcdef\n")
stamp = os.stat(os.path.join(folder, "files.json")).st_mtime_ns
code, again = prepare(repo, data)
check("same-fingerprint-reused-as-is", again == first and os.path.exists(os.path.join(folder, "check_id"))
      and os.stat(os.path.join(folder, "files.json")).st_mtime_ns == stamp, (first, again))
put(repo, "a.py", "x = 3\n")
code, third = prepare(repo, data)
check("changed-fingerprint-empties-and-prepares-again", code == 0 and third != first
      and not os.path.exists(os.path.join(folder, "check_id")) and not os.path.exists(os.path.join(folder, "nonce"))
      and len(os.listdir(folder)) == 2, (third, sorted(os.listdir(folder))))
shutil.rmtree(root)

# -- git options: nothing newer than git 2.28 --------------------------------------------------------
source = open(SCRIPT, encoding="utf-8").read()
newer = ["--pathspec-from-file", "--pathspec-file-nul", "--batch-command", "--end-of-options", "--default",
         "--merge-base", "--output-indicator", "--ignore-matching-lines", "--remerge-diff", "--no-diff-merges",
         "--diff-merges", "--objects-edge-aggressive", "sparse-checkout", '"switch"', '"restore"', "--no-rename-empty",
         "--ahead-behind", "--stat-count", "--dd", "cat-file\", \"-z", "--attr-source", "--source"]
check("no-git-option-newer-than-2.28", not [o for o in newer if o in source], [o for o in newer if o in source])
flags = re.search(r"DIFF_FLAGS = \[(.*?)\]", source, re.S).group(1)
check("diff-flags-are-the-planned-ones", re.findall(r'"([^"]+)"', flags) == [
    "-M", "--function-context", "--irreversible-delete", "--text", "--no-color", "--no-relative",
    "--no-ext-diff", "--no-textconv", "--src-prefix=a/", "--dst-prefix=b/"], flags)
used = set(re.findall(r'git\(\s*"([a-z][a-z-]+)"', source)) | {"diff", "check-attr"}
check("git-commands-used-are-old-ones", used <= {"merge-base", "rev-parse", "ls-files", "diff", "read-tree",
                                                   "check-attr", "hash-object", "cat-file"}, used)

sys.exit(1 if fails else 0)
