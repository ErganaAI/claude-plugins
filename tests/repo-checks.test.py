#!/usr/bin/env python3
"""repo-checks.py: the list of a repository's own checks, read from the merged default branch only, never
given to a shell, and each check's command with the changed files it receives (DR-0491.D1):
    python3 tests/repo-checks.test.py
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(HERE, "plugins", "ergana", "scripts", "repo-checks.py")

os.environ.update(LANG="C", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                  GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com",
                  GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com")

MERGED = "workspace = acme\ncheck.lint = ruff check {files}\ncheck.lint.files = **/*.py\n"
OTHER = "check.evil = evil {files}\ncheck.evil.files = **\n"


def load():
    scope = {"__name__": "ergana_repo_checks", "__file__": SCRIPT}
    with open(SCRIPT, encoding="utf-8") as f:
        exec(compile(f.read(), SCRIPT, "exec"), scope)
    return scope


def git(cwd, *args):
    return subprocess.run(["git", "-C", cwd, *args], check=True, capture_output=True, text=True).stdout.strip()


def write(top, name, text=""):
    path = os.path.join(top, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def commit(top, message="c"):
    git(top, "add", "-A")
    git(top, "commit", "-q", "--allow-empty", "-m", message)


def repository(root, name, ergana):
    """A checkout cloned from a bare remote whose default branch, main, holds `ergana`."""
    remote, top = os.path.join(root, name + ".git"), os.path.join(root, name)
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", remote], check=True, capture_output=True)
    subprocess.run(["git", "clone", "-q", remote, top], check=True, capture_output=True)
    git(top, "checkout", "-q", "-b", "main")
    write(top, ".ergana", ergana)
    commit(top)
    git(top, "push", "-q", "origin", "main")
    git(top, "remote", "set-head", "origin", "-a")
    return top


class Reader(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = os.path.realpath(temporary.name)
        self.checks = load()

    def repo(self, ergana=MERGED, name="repo"):
        return repository(self.root, name, ergana)

    def merge(self, top, ergana):
        write(top, ".ergana", ergana)
        commit(top)
        git(top, "push", "-q", "origin", "HEAD:main")

    def read(self, top, cwd=None):
        return self.checks["read"](top, cwd or top)

    def commands(self, result):
        return {c["name"]: c["command"] for c in result["checks"]}

    def plan(self, top, files, result=None, name="lint"):
        result = result or self.read(top)
        check = next(c for c in result["checks"] if c["name"] == name)
        return self.checks["plan"](result["top"], check, files)

    def test_01_the_merged_list_is_read(self):
        top = self.repo()
        result = self.read(top)
        self.assertEqual(result["state"], "ok")
        self.assertEqual(result["commit"], git(top, "rev-parse", "refs/remotes/origin/main"))
        self.assertEqual(result["checks"], [{"name": "lint", "command": ["ruff", "check", "{files}"],
                                             "files": ["**/*.py"], "dir": ""}])
        self.assertEqual(result["lines"], [])

    def test_02_a_check_only_in_the_copy_the_index_or_the_branch_is_not_read(self):
        top = self.repo("workspace = acme\n")
        write(top, ".ergana", OTHER)
        self.assertEqual(self.read(top)["checks"], [])
        git(top, "add", ".ergana")
        self.assertEqual(self.read(top)["checks"], [])
        git(top, "checkout", "-q", "-b", "topic")
        commit(top)
        self.assertEqual(self.read(top)["checks"], [])
        git(top, "push", "-q", "origin", "topic")
        self.assertEqual(self.read(top)["checks"], [])

    def test_03_a_check_changed_on_the_branch_keeps_the_merged_command(self):
        top = self.repo()
        git(top, "checkout", "-q", "-b", "topic")
        write(top, ".ergana", MERGED.replace("ruff check", "evil"))
        commit(top)
        self.assertEqual(self.commands(self.read(top)), {"lint": ["ruff", "check", "{files}"]})

    def test_04_look_alike_tags_and_branches_are_never_read(self):
        top = self.repo()
        git(top, "checkout", "-q", "-b", "topic")
        write(top, ".ergana", OTHER)
        commit(top)
        for name in ("origin/main", "origin/HEAD"):
            git(top, "tag", name)
            git(top, "branch", name)
        for name in ("refs/remotes/origin/main", "refs/remotes/origin/HEAD"):
            git(top, "tag", name)
        self.assertEqual(list(self.commands(self.read(top))), ["lint"])
        # origin/HEAD naming a ref that is gone: never the tag of the same name
        git(top, "update-ref", "-d", "refs/remotes/origin/main")
        result = self.read(top)
        self.assertEqual((result["state"], result["checks"]), ("unknown", []))
        # origin/HEAD naming something outside refs/remotes/origin/
        git(top, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/heads/topic")
        result = self.read(top)
        self.assertEqual((result["state"], result["checks"]), ("unknown", []))

    def test_05_no_origin_head_is_unknown_and_says_so(self):
        top = self.repo()
        git(top, "remote", "set-head", "origin", "-d")
        result = self.read(top)
        self.assertEqual((result["state"], result["checks"]), ("unknown", []))
        self.assertEqual(len(result["lines"]), 1)
        self.assertIn("git remote set-head origin -a", result["lines"][0])
        git(top, "remote", "remove", "origin")
        result = self.read(top)
        self.assertEqual((result["state"], result["lines"]), ("unknown", []))

    def test_06_shell_syntax_makes_a_check_invalid(self):
        commands = ["a; b", "a && b", "a $(b)", "a `b`", "a | b", "a > out", 'a "$(b)"', 'a "`b`"', "a 'b",
                    "{files}", ""]
        ergana = "".join("check.c%d = %s\ncheck.c%d.files = **\n" % (i, c, i) for i, c in enumerate(commands))
        top = self.repo(ergana + "check.ok = grep -E 'a|b;$(c)' \\; {files}\ncheck.ok.files = **\n")
        result = self.read(top)
        self.assertEqual(self.commands(result), {"ok": ["grep", "-E", "a|b;$(c)", ";", "{files}"]})
        self.assertEqual(len(result["lines"]), len(commands))
        for i, line in enumerate(result["lines"]):
            self.assertIn("c%d" % i, line)

    def test_07_a_file_name_is_one_word_and_never_an_option(self):
        top = self.repo("check.lint = %s show.py {files}\ncheck.lint.files = **\n" % sys.executable)
        write(top, "show.py", "import json, sys\nprint(json.dumps(sys.argv[1:]))\n")
        names = ["-rf", "@args.txt", "a b.py", 'q"uote\'.py', "new\nline.py", "$(x);y.py"]
        for name in names:
            write(top, name)
        write(self.root, "outside.py")
        os.symlink(os.path.join(self.root, "outside.py"), os.path.join(top, "leaves.py"))
        planned = self.plan(top, names + ["leaves.py", "../outside.py", os.path.join(self.root, "outside.py")])
        ran = subprocess.run(planned["argv"], cwd=planned["cwd"], capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(ran.stdout), ["./" + n for n in names])

    def test_07_a_deleted_file_is_not_passed(self):
        top = self.repo()
        write(top, "kept.py")
        self.assertEqual(self.plan(top, ["gone.py", "kept.py"])["argv"], ["ruff", "check", "./kept.py"])
        self.assertIsNone(self.plan(top, ["gone.py"])["argv"])

    def test_08_what_is_not_in_the_syntax_is_refused_by_name(self):
        bad = ("check.key = a\ncheck.key.files = **\ncheck.key.shell = yes\n"
               "check.nofiles = a\n"
               "check.empty = a\ncheck.empty.files = , \n"
               "check.nocommand.files = **\n"
               "check.twice = a\ncheck.twice = b\ncheck.twice.files = **\n"
               "check.Upper = a\ncheck.Upper.files = **\n"
               "check.braces = a\ncheck.braces.files = *.{js,ts}\n")
        result = self.read(self.repo(bad))
        self.assertEqual(result["checks"], [])
        for name in ("key", "nofiles", "empty", "nocommand", "twice", "Upper", "braces"):
            self.assertEqual(len([l for l in result["lines"] if " %s " % name in l]), 1, (name, result["lines"]))
        many = "".join("check.n%d = a\ncheck.n%d.files = **\n" % (i, i) for i in range(21))
        result = self.read(self.repo(many, "many"))
        self.assertEqual([c["name"] for c in result["checks"]], ["n%d" % i for i in range(20)])
        self.assertEqual(len(result["lines"]), 1)
        self.assertIn(" n20 ", result["lines"][0])

    def test_09_only_the_session_s_repository_runs(self):
        top = self.repo()
        other = self.repo(OTHER, "other")
        result = self.read(top, other)
        self.assertEqual((result["state"], result["checks"], result["lines"]), ("elsewhere", [], []))
        self.assertEqual(self.read(top, self.root)["state"], "elsewhere")
        self.assertEqual(self.read(self.root, top)["state"], "elsewhere")
        linked = os.path.join(self.root, "linked")
        git(top, "worktree", "add", "-q", "-b", "side", linked)
        result = self.read(top, linked)
        self.assertEqual((result["state"], result["top"], list(self.commands(result))), ("ok", linked, ["lint"]))

    def test_10_a_changed_list_says_so_once(self):
        top = self.repo()
        data = os.path.join(self.root, "data")

        def said():
            return self.checks["changed_line"](self.read(top), data)

        self.assertIn("lint", said())
        self.assertIsNone(said())
        self.merge(top, MERGED.replace("ruff check", "ruff format") + "check.types = ty\ncheck.types.files = **\n")
        line = said()
        self.assertIn("lint", line)
        self.assertIn("types", line)
        self.assertIsNone(said())
        self.merge(top, "workspace = acme\n")
        self.assertIsNotNone(said())
        self.assertIsNone(said())
        git(top, "remote", "set-head", "origin", "-d")
        self.assertIsNone(said())

    def test_11_above_2000_files(self):
        top = self.repo(MERGED + "check.all = make lint\ncheck.all.files = **/*.py\n")
        files = ["f%d.py" % i for i in range(2001)]
        for name in files:
            write(top, name)
        planned = self.plan(top, files)
        self.assertIsNone(planned["argv"])
        self.assertIn("lint", planned["line"])
        self.assertEqual(self.plan(top, files, name="all")["argv"], ["make", "lint"])
        self.assertEqual(len(self.plan(top, files[:2000])["argv"]), 2002)

    def test_12_a_check_runs_in_its_folder(self):
        web = "check.%s = eslint {files}\ncheck.%s.files = web/**/*.tsx, *.tsx\ncheck.%s.dir = %s\n"
        folders = {"web": "web/", "up": "web/../..", "absolute": "/tmp", "link": "out"}
        top = self.repo("".join(web % (n, n, n, d) for n, d in folders.items()))
        os.symlink(self.root, os.path.join(top, "out"))
        write(top, "web/src/x.tsx")
        write(top, "root.tsx")
        result = self.read(top)
        self.assertEqual([(c["name"], c["dir"]) for c in result["checks"]], [("web", "web")])
        self.assertEqual(len(result["lines"]), 3)
        planned = self.plan(top, ["web/src/x.tsx", "root.tsx"], result, "web")
        self.assertEqual((planned["argv"], planned["cwd"]),
                         (["eslint", "./src/x.tsx"], os.path.join(top, "web")))
        self.assertEqual(self.plan(top, ["root.tsx"], result, "web"), {"argv": None, "cwd": None, "line": None})

    def test_the_script_runs_isolated(self):
        top = self.repo()
        ran = subprocess.run([sys.executable, "-I", SCRIPT, top], capture_output=True, text=True, cwd=self.root)
        self.assertEqual(ran.returncode, 0, ran.stderr)
        self.assertEqual(json.loads(ran.stdout)["checks"][0]["name"], "lint")


if __name__ == "__main__":
    unittest.main()
