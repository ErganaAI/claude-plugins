#!/usr/bin/env python3
"""The SQL language of the rule packs' pattern checks: rules served as data, run by pack-checks.py with
pack-checks/sql-engine.mjs and the PostgreSQL parser it loads (pack-checks/vendor/libpg-query.*), with a real `node`
and git:

    python3 tests/sql-checks.test.py

The vendored parser is the pinned one; each block finds its fixture on its line and passes its clean twin; every abuse
of the rule runs nothing; what is read stays inside the folder and its limits, past which the run is an error; a
finding carries the check's id, its file and its line, and no output ever holds the code's text.
"""
import concurrent.futures
import hashlib
import importlib.util
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "plugins", "ergana", "scripts")
CHECKS = os.path.join(SCRIPTS, "pack-checks.py")
ENGINE = os.path.join(SCRIPTS, "pack-checks", "sql-engine.mjs")
VENDOR = os.path.join(SCRIPTS, "pack-checks", "vendor")
TMP = os.path.realpath(tempfile.mkdtemp())
HOME = os.path.join(TMP, "home")
os.mkdir(HOME)
ENV = {"PATH": os.environ["PATH"], "HOME": HOME, "GIT_CONFIG_GLOBAL": "/dev/null"}
FIXED = ("capped: limit", "capped: depth", "error: engine", "error: no rule on stdin", "no file given")
failed = []


def check(name, cond, detail=""):
    if cond:
        print("ok   " + name)
    else:
        print("FAIL %s: %s" % (name, str(detail)[:900]))
        failed.append(name)


# -- vendored parser pinned: the files of libpg-query 18.3.0's published tarball (vendor/README.md) -----------------
PINNED = {"libpg-query.cjs": "51a907f7a5e76317cdb7b0fe4bbe5352d93e0f9239804847bce864266ff1bf78",
          "libpg-query.wasm": "a25bef317620a7862466edf1fad148bb03b7e1514ff2eedd5032fc591ded4bc0"}
for vendored, digest in PINNED.items():
    with open(os.path.join(VENDOR, vendored), "rb") as f:
        got = hashlib.sha256(f.read()).hexdigest()
    check("vendored parser pinned: " + vendored, got == digest, got)


def sh(*argv, cwd=None):
    return subprocess.run(argv, cwd=cwd, capture_output=True, text=True, check=True, env=ENV).stdout


def git(top, *args):
    return sh("git", "-C", top, "-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false", *args)


def write(path, text=""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def repo(base, changed, gone=()):
    """A checkout holding `base` on main (pushed), then `changed` committed on a branch, `gone` deleted: the push's files."""
    top = os.path.realpath(tempfile.mkdtemp(dir=TMP))
    bare = top + ".git"
    sh("git", "init", "-q", "--bare", "-b", "main", bare)
    sh("git", "init", "-q", "-b", "main", top)
    for rel, text in base.items():
        write(os.path.join(top, rel), text)
    git(top, "add", "-A")
    git(top, "commit", "-q", "-m", "base", "--allow-empty")
    git(top, "remote", "add", "origin", bare)
    git(top, "push", "-q", "-u", "origin", "main")
    git(top, "checkout", "-q", "-b", "feat")
    for rel in gone:
        os.remove(os.path.join(top, rel))
    for rel, text in changed.items():
        write(os.path.join(top, rel), text)
    git(top, "add", "-A")
    git(top, "commit", "-q", "-m", "change")
    return top


def pattern(rule, check_id="s-check", folders=("db",), engine=9):
    return {"pack": "pg", "check_id": check_id, "kind": "pattern", "engine": engine, "rule": rule, "result": "exit_code",
            "folders": list(folders)}


def results(top, checks, **extra):
    payload = dict({"top": top, "session_top": top, "checks": checks, "budget": 120}, **extra)
    p = subprocess.run([sys.executable, "-I", CHECKS], input=json.dumps(payload), capture_output=True, text=True,
                       env=ENV, cwd=top, timeout=300)
    try:
        out = json.loads(p.stdout)
    except ValueError:
        out = {"error": p.stdout + p.stderr}
    return out, {r["check_id"]: r for r in out.get("results", [])}


def engine(folder, rule, files, env=None, timeout=300):
    e = dict(ENV)
    e.update(env or {})
    return subprocess.run(["node", ENGINE, "--"] + files, cwd=folder, input=json.dumps({"check_id": "x", "rule": rule}),
                          capture_output=True, text=True, env=e, timeout=timeout)


def sql(node, where=None, name=None, **report):
    rule = {"engine": 9, "language": "sql", "files": {"extensions": [".sql"]}, "report": dict(node=node, **report)}
    if name:
        rule["files"]["name"] = name
    if where is not None:
        rule["where"] = where
    return rule


def N(type_, **parts):
    return {"node": dict(type=type_, **parts)}


def F(path, **test):
    return dict(path=path, **test)


def lines(result):
    return sorted((f["file"], f["line"]) for f in result.get("findings", []))


DB = {"db/package.json": "{}"}

# -- 1 each block finds its fixture on its line and passes its clean twin -------------------------------------------
PG_PREFIX = sql(N("CreateStmt", fields=[F(["relation", "relname"], name={"prefix": "pg_"})]))
TIMETZ = sql(N("ColumnDef", fields=[F(["typeName", "names", "String", "sval"], **{"in": ["timetz"]})]))
NOT_CONCURRENT = sql(N("IndexStmt", fields=[F(["concurrent"], **{"in": [False]})]))
LIMIT_NO_ORDER = sql(N("SelectStmt", fields=[F(["limitCount"], present=True), F(["sortClause"], present=False)]))
DESC_SINGLE = sql(N("IndexStmt", fields=[F(["indexParams"], count={"max": 1}),
                                         F(["indexParams", "IndexElem", "ordering"], **{"in": ["SORTBY_DESC"]})]))
SECURITY = {"match": N("DefElem", fields=[F(["defname"], **{"in": ["security"]}), F(["arg", "Boolean", "boolval"], **{"in": [True]})])}
SEARCH_PATH = {"match": N("DefElem", fields=[F(["defname"], **{"in": ["set"]}),
                                             F(["arg", "VariableSetStmt", "name"], **{"in": ["search_path"]})])}
SECDEF = sql(N("CreateFunctionStmt", has=[SECURITY], lacks=[SEARCH_PATH]))
OWN_COLUMN = sql(N("ColumnDef", has=[{"match": N("Constraint", fields=[F(["contype"], **{"in": ["CONSTR_CHECK"]})])}],
                   lacks=[{"match": N("ColumnRef"), "same": [[["colname"], ["fields", "String", "sval"]]]}]))
ENABLES = {"match": N("AlterTableStmt", fields=[F(["cmds", "AlterTableCmd", "subtype"], **{"in": ["AT_EnableRowSecurity"]})]),
           "same": [[["table", "relname"], ["relation", "relname"]]]}
RLS_FILE = sql(N("CreatePolicyStmt", unless=[dict(ENABLES, scope="file")]))
RLS_FOLDER = sql(N("CreatePolicyStmt", unless=[dict(ENABLES, scope="folder")]))
SEVERAL_ALTERS = sql(N("AlterTableStmt", also=[{"match": N("AlterTableStmt"), "scope": "file",
                                                "same": [[["relation", "relname"], ["relation", "relname"]]]}]))
RANDOM = {"match": N("FuncCall", fields=[F(["funcname", "String", "sval"], **{"in": ["random", "setval", "nextval"]})])}
IMMUTABLE = {"match": N("DefElem", fields=[F(["defname"], **{"in": ["volatility"]}),
                                           F(["arg", "String", "sval"], **{"in": ["immutable", "stable"]})])}
VOLATILE_BODY = sql(N("CreateFunctionStmt", has=[IMMUTABLE, RANDOM]))
RANDOM_CALL = sql(RANDOM["match"])
CONCAT = sql(N("PLpgSQL_stmt_dynexecute", has=[{"match": N("A_Expr", fields=[
    F(["name", "String", "sval"], **{"in": ["||"]}), F(["rexpr", "ColumnRef"], present=True)])}]))
SINGLE_QUOTED = sql(N("Body", fields=[F(["quote"], **{"in": ["single"]})]))
TABLES = sql(N("CreateStmt"))

files = {
    "db/m1.sql": "-- héllo wörld, accents before the finding\n-- é é é é é é é é\nCREATE TABLE app_users (id int);\n"
                 "CREATE TABLE pg_users (id int);\n",
    "db/m1-ok.sql": "CREATE TABLE app_ok (id int, at timestamptz);\nCREATE INDEX CONCURRENTLY i ON app_ok (id);\n"
                    "SELECT 1 FROM app_ok ORDER BY id LIMIT 3;\nCREATE INDEX CONCURRENTLY j ON app_ok (id DESC, at);\n",
    "db/types.sql": "CREATE TABLE t1 (\n  a int,\n  b timetz\n);\n",
    "db/index.sql": "SELECT 1;\n\nCREATE INDEX i1 ON t1 (a DESC);\n",
    "db/limit.sql": "SELECT 1;\nSELECT a FROM t1\n  LIMIT 3;\n",
    "db/func.sql": "CREATE FUNCTION f1() RETURNS int LANGUAGE sql SECURITY DEFINER AS $$ SELECT 1 $$;\n"
                   "CREATE FUNCTION f2() RETURNS int LANGUAGE sql SECURITY DEFINER SET search_path = public, pg_temp\n"
                   "  AS $$ SELECT 1 $$;\n",
    "db/check.sql": "CREATE TABLE t2 (\n  a int CHECK (b > 0),\n  b int CHECK (b > 0)\n);\n",
    "db/rls.sql": "CREATE TABLE t3 (a int);\nCREATE POLICY p3 ON t3 USING (a = 1);\nCREATE TABLE t4 (a int);\n"
                  "ALTER TABLE t4 ENABLE ROW LEVEL SECURITY;\nCREATE POLICY p4 ON t4 USING (a = 1);\n",
    "db/alters.sql": "ALTER TABLE t5 ADD COLUMN a int;\nALTER TABLE t6 ADD COLUMN a int;\nALTER TABLE t5 ADD COLUMN b int;\n",
    "db/body.sql": "CREATE FUNCTION f3() RETURNS int LANGUAGE sql IMMUTABLE\nAS $$\n  SELECT 1;\n  SELECT random()::int;\n$$;\n"
                   "CREATE FUNCTION f4() RETURNS int LANGUAGE sql VOLATILE AS $$ SELECT random()::int $$;\n",
    "db/plpgsql.sql": "CREATE FUNCTION f5(t text, v text) RETURNS void LANGUAGE plpgsql AS $body$\nDECLARE n int;\nBEGIN\n"
                      "  EXECUTE format('select %I', t) USING v;\n  EXECUTE 'DELETE FROM ' || t;\n  n := nextval('s');\nEND\n"
                      "$body$;\n",
    "db/quoted.sql": "CREATE FUNCTION f6() RETURNS int LANGUAGE sql\n  AS 'SELECT 1';\n",
    "db/stmt.sql": "/* a block\n comment */\n\n  BEGIN;\nCREATE TABLE\n  t7 (a int);\n",
    "db/policy.sql": "SELECT 1;\nCREATE POLICY p9 ON t9\n    FOR DELETE USING (a = 1);\n",
}
top = repo(DB, files)
checks = [("pg_prefix", PG_PREFIX), ("timetz", TIMETZ), ("not_concurrent", NOT_CONCURRENT), ("limit", LIMIT_NO_ORDER),
          ("desc", DESC_SINGLE), ("secdef", SECDEF), ("own_column", OWN_COLUMN), ("rls_file", RLS_FILE),
          ("rls_folder", RLS_FOLDER), ("alters", SEVERAL_ALTERS), ("volatile", VOLATILE_BODY), ("random", RANDOM_CALL),
          ("concat", CONCAT), ("quoted", SINGLE_QUOTED), ("tables", TABLES),
          ("transaction", sql(N("TransactionStmt", fields=[F(["kind"], **{"in": ["TRANS_STMT_BEGIN"]})])))]
out, by = results(top, [pattern(rule, cid) for cid, rule in checks])
expected = {
    "pg_prefix": [("db/m1.sql", 4)],
    "timetz": [("db/types.sql", 3)],
    "not_concurrent": [("db/index.sql", 3)],
    "limit": [("db/limit.sql", 2)],
    "desc": [("db/index.sql", 3)],
    "secdef": [("db/func.sql", 1)],
    "own_column": [("db/check.sql", 2)],
    "rls_file": [("db/policy.sql", 2), ("db/rls.sql", 2)],
    "rls_folder": [("db/policy.sql", 2), ("db/rls.sql", 2)],
    "alters": [("db/alters.sql", 1), ("db/alters.sql", 3)],
    "volatile": [("db/body.sql", 1)],
    "random": [("db/body.sql", 4), ("db/body.sql", 6), ("db/plpgsql.sql", 6)],
    "concat": [("db/plpgsql.sql", 5)],
    "quoted": [("db/quoted.sql", 2)],
    "transaction": [("db/stmt.sql", 4)],
}
for cid, want in expected.items():
    check("block %s: finds its fixture on its line, passes its twin" % cid, lines(by.get(cid, {})) == want,
          (lines(by.get(cid, {})), by.get(cid), out.get("notes")))
tables = lines(by.get("tables", {}))
check("line: a node with no location of its own is on its table name's line", ("db/stmt.sql", 6) in tables, tables)
check("line: byte offsets after accented comments", ("db/m1.sql", 3) in tables and ("db/m1.sql", 4) in tables, tables)
check("a finding carries the check's id, the file and the line, nothing else",
      by.get("tables", {}).get("findings") and all(set(f) == {"file", "line", "rule_id", "message"} and f["message"] == ""
                                                   for f in by["tables"]["findings"]),
      by.get("tables"))

# also/unless in folder scope: a table another migration file enables row security on is not reported
top = repo(DB, {"db/a.sql": "CREATE POLICY p ON t8 USING (true);\n", "db/b.sql": "ALTER TABLE t8 ENABLE ROW LEVEL SECURITY;\n"})
out, by = results(top, [pattern(RLS_FOLDER, "folder"), pattern(RLS_FILE, "file")])
check("unless folder: another file of the folder settles it", by.get("folder", {}).get("outcome") == "passed", out)
check("unless file: only the same file counts", lines(by.get("file", {})) == [("db/a.sql", 1)], out)

# a PL/pgSQL expression's nodes are on their statement's line
top = repo(DB, {"db/p.sql": files["db/plpgsql.sql"]})
out, by = results(top, [pattern(RANDOM_CALL, "nextval")])
check("line: an expression parsed under a PL/pgSQL statement is on that statement's line",
      lines(by.get("nextval", {})) == [("db/p.sql", 6)], out)

# where predicates, outermost, once
top = repo(DB, {"db/migrations/1.up.sql": "CREATE TABLE a (x int);\nCREATE TABLE b (x int);\n",
                "db/seeds/1.up.sql": "CREATE TABLE c (x int);\n", "db/migrations/1.down.sql": "CREATE TABLE d (x int);\n"})
out, by = results(top, [
    pattern(sql(N("CreateStmt"), where=[{"segment": {"equals": "migrations"}}], name={"suffix": ".up.sql"}), "where"),
    pattern(sql(N("CreateStmt"), where=[{"has": N("CreateStmt", fields=[F(["relation", "relname"], name={"equals": "c"})])}]), "has"),
    pattern(sql(N("CreateStmt"), where=[{"lacks": N("CreateStmt", fields=[F(["relation", "relname"], name={"equals": "c"})])}],
                once=True), "once"),
    pattern(sql({"any": [N("CreateStmt"), N("ColumnDef")]}, outermost=True), "outermost")])
check("where: segment and file name", lines(by.get("where", {})) == [("db/migrations/1.up.sql", 1), ("db/migrations/1.up.sql", 2)], out)
check("where: has", lines(by.get("has", {})) == [("db/seeds/1.up.sql", 1)], out)
check("where: lacks, once", lines(by.get("once", {})) == [("db/migrations/1.down.sql", 1), ("db/migrations/1.up.sql", 1)], out)
check("outermost: a column inside a reported table is not reported again",
      len(by.get("outermost", {}).get("findings", [])) == 4, out)

# -- 1b engine 12: a transaction's statements, and the text of PL/pgSQL's EXECUTE -------------------------------------
CONNAME = ["cmds", "AlterTableCmd", "def", "Constraint", "conname"]
VALIDATE = {"match": N("AlterTableStmt", fields=[F(["cmds", "AlterTableCmd", "subtype"], **{"in": ["AT_ValidateConstraint"]})]),
            "same": [[CONNAME, ["cmds", "AlterTableCmd", "name"]]]}
NOT_VALID = [F(["cmds", "AlterTableCmd", "def", "Constraint", "skip_validation"], **{"in": [True]})]
TOGETHER = dict(sql(N("AlterTableStmt", fields=NOT_VALID, also=[dict(VALIDATE, scope="transaction")])), engine=12)
NEVER = dict(sql(N("AlterTableStmt", fields=NOT_VALID, unless=[dict(VALIDATE, scope="folder")])), engine=12)
ADD = "ALTER TABLE t ADD CONSTRAINT c CHECK (a > 0) NOT VALID;\n"
VAL = "ALTER TABLE t VALIDATE CONSTRAINT c;\n"
DYN_ADD = "  EXECUTE format('ALTER TABLE %I ADD CONSTRAINT %I CHECK (a > 0) NOT VALID', p, p || '_c');\n"
DYN_VAL = "  EXECUTE format('ALTER TABLE %I VALIDATE CONSTRAINT %I', p, p || '_c');\n"
OTHER_VAL = "  EXECUTE 'ALTER TABLE ' || quote_ident(p) || ' VALIDATE CONSTRAINT ' || quote_ident(q);\n"
NEXTVAL = sql(N("FuncCall", fields=[F(["funcname", "String", "sval"], **{"in": ["nextval"]})]))
NEXTVAL_12 = dict(NEXTVAL, engine=12)
DO = "DO $$\nDECLARE p text; q text;\nBEGIN\n%sEND $$;\n"
CASES = {  # file text, line of TOGETHER's finding (or None), line of NEVER's
    "one transaction": (ADD + VAL, 1, None),
    "explicit transaction": ("BEGIN;\n" + ADD + VAL + "COMMIT;\n", 2, None),
    "commit between": (ADD + "COMMIT;\n" + VAL, None, None),
    "two transactions": ("BEGIN;\n" + ADD + "COMMIT;\nBEGIN;\n" + VAL + "COMMIT;\n", None, None),
    "savepoint between": ("BEGIN;\n" + ADD + "SAVEPOINT s;\n" + VAL + "COMMIT;\n", 2, None),
    "a statement no transaction takes": ("CREATE INDEX CONCURRENTLY i ON t (a);\n" + ADD + VAL, None, None),
    "that statement, then a transaction": ("CREATE INDEX CONCURRENTLY i ON t (a);\nBEGIN;\n" + ADD + VAL + "COMMIT;\n", 3, None),
    "a tool told to open none": ("-- +goose NO TRANSACTION\n" + ADD + VAL, None, None),
    "another tool told to open none": ("-- postgres-migrations disable-transaction\n" + ADD + VAL, None, None),
    "a DO block that commits": (ADD + "DO $$ BEGIN UPDATE t SET a = 1 WHERE a < 1; COMMIT; END $$;\n" + VAL, None, None),
    "a procedure that commits is only created": (ADD + "CREATE PROCEDURE p() LANGUAGE plpgsql AS $$ BEGIN COMMIT; END $$;\n" + VAL, 1, None),
    "REINDEX CONCURRENTLY": ("REINDEX INDEX CONCURRENTLY i;\n" + ADD + VAL, None, None),
    "REINDEX alone": ("REINDEX INDEX i;\n" + ADD + VAL, 2, None),
    "DETACH CONCURRENTLY": ("ALTER TABLE p DETACH PARTITION q CONCURRENTLY;\n" + ADD + VAL, None, None),
    "ALTER SYSTEM": ("ALTER SYSTEM SET work_mem = '8MB';\n" + ADD + VAL, None, None),
    "Liquibase told to open none": ("--changeset me:1 runInTransaction:false\n" + ADD + VAL, None, None),
    "Flyway told to open none": ("-- flyway:executeInTransaction=false\n" + ADD + VAL, None, None),
    "tern told to open none": ("---- tern: disable-tx ----\n" + ADD + VAL, None, None),
    "two Liquibase changesets": ("--liquibase formatted sql\n--changeset me:1\n" + ADD + "--changeset me:2\n" + VAL, None, None),
    "one Liquibase changeset": ("--liquibase formatted sql\n--changeset me:1\n" + ADD + VAL, 3, None),
    "a second BEGIN opens nothing": ("BEGIN;\n" + ADD + "BEGIN;\n" + VAL + "COMMIT;\n", 2, None),
    "an author with a space": ("--liquibase formatted sql\n--changeset John Doe:1\n" + ADD + "--changeset John Doe:2\n" + VAL, None, None),
    "another changeset opens none": ("--liquibase formatted sql\n--changeset me:1 runInTransaction:false\nCREATE INDEX CONCURRENTLY i ON t (a);\n"
                                     "--changeset me:2\n" + ADD + VAL, 5, None),
    "prose on changesets": (ADD + "-- changeset notes: see the wiki\n" + VAL, 1, None),
    "prose on transactions": ("-- payments that have no tx hash, orders with no transaction yet\n" + ADD + VAL, 2, None),
    "sqlx told to open none": ("-- no-transaction\n" + ADD + VAL, None, None),
    "dbmate told to open none": ("-- migrate:up transaction:false\n" + ADD + VAL, None, None),
    "EXECUTE, long names that differ at their end": (DO % (
        "  EXECUTE format('ALTER TABLE t ADD CONSTRAINT a_rather_long_name_%s_%s_%s_new CHECK (a > 0) NOT VALID', p, q, p);\n"
        "  EXECUTE format('ALTER TABLE t VALIDATE CONSTRAINT a_rather_long_name_%s_%s_%s_old', p, q, p);\n"), None, None),
    "sql-migrate told to open none": ("-- +migrate Up notransaction\n" + ADD + VAL, None, None),
    "sqlx told to open none, and why": ("-- no-transaction because of an index\n" + ADD + VAL, None, None),
    "prose with a colon": ("-- each payment has one transaction: none may be lost\n" + ADD + VAL, 2, None),
    "EXECUTE, a name cut inside its run-time piece": (DO % (
        "  EXECUTE format('ALTER TABLE t ADD CONSTRAINT " + "n" * 59 + "%s CHECK (a > 0) NOT VALID', p);\n"
        "  EXECUTE format('ALTER TABLE t VALIDATE CONSTRAINT " + "n" * 59 + "%s', q);\n"), None, None),
    "EXECUTE, a name cut before a wide character": (DO % (
        "  EXECUTE format('ALTER TABLE t ADD CONSTRAINT %s" + "n" * 49 + "\u00e9_new CHECK (a > 0) NOT VALID', p);\n"
        "  EXECUTE format('ALTER TABLE t VALIDATE CONSTRAINT %s" + "n" * 49 + "\u00e9_old', p);\n"), None, None),
    "EXECUTE, the same long name": (DO % (
        "  EXECUTE format('ALTER TABLE t ADD CONSTRAINT %s" + "n" * 70 + " CHECK (a > 0) NOT VALID', p);\n"
        "  EXECUTE format('ALTER TABLE t VALIDATE CONSTRAINT %s" + "n" * 70 + "', p);\n"), 4, None),
    "EXECUTE, long quoted names with blanks": (DO % (
        "  EXECUTE format('ALTER TABLE t ADD CONSTRAINT \"a rather " + "n" * 50 + " %s_new\" CHECK (a > 0) NOT VALID', p);\n"
        "  EXECUTE format('ALTER TABLE t VALIDATE CONSTRAINT \"a rather " + "n" * 50 + " %s_old\"', p);\n"), None, None),
    "EXECUTE, a name whose known start fills the 63 bytes": (DO % (
        "  EXECUTE format('ALTER TABLE t ADD CONSTRAINT " + "n" * 70 + "%s CHECK (a > 0) NOT VALID', p);\n"
        "  EXECUTE 'ALTER TABLE t VALIDATE CONSTRAINT " + "n" * 70 + "';\n"), 4, None),
    "EXECUTE, a long name in another case": (DO % (
        "  EXECUTE format('ALTER TABLE t ADD CONSTRAINT A" + "n" * 55 + "%s CHECK (a > 0) NOT VALID', p);\n"
        "  EXECUTE format('ALTER TABLE t VALIDATE CONSTRAINT a" + "n" * 55 + "%s', p);\n"), 4, None),
    "never validated": (ADD, None, 1),
    "validated in a comment": (ADD + "-- " + VAL, None, 1),
    "another constraint validated": (ADD + VAL.replace(" c;", " d;"), None, 1),
    "EXECUTE, one block": (DO % (DYN_ADD + DYN_VAL), 4, None),
    "EXECUTE, a commit in the block": (DO % (DYN_ADD + "  COMMIT;\n" + DYN_VAL), None, None),
    "EXECUTE, another name": (DO % (DYN_ADD + OTHER_VAL), None, None),
    "EXECUTE, never validated": (DO % DYN_ADD, None, 4),
    "EXECUTE of a constant": (DO % ("  EXECUTE '" + ADD.strip() + "';\n  EXECUTE '" + VAL.strip() + "';\n"), 4, None),
    "a name known at run time validates any": (ADD + DO % OTHER_VAL, None, None),
}
for label, (text, together, never) in CASES.items():
    top = repo(DB, {"db/1.sql": text})
    out, by = results(top, [pattern(TOGETHER, "together", engine=12), pattern(NEVER, "never", engine=12)])
    want = {"together": together, "never": never}
    check("engine 12: " + label, all(lines(by.get(k, {})) == ([("db/1.sql", n)] if n else []) and by.get(k, {}).get("outcome")
                                     == ("failed" if n else "passed") for k, n in want.items()), by or out)
top = repo(DB, {"db/1.sql": ADD, "db/2.sql": VAL})
out, by = results(top, [pattern(TOGETHER, "together", engine=12), pattern(NEVER, "never", engine=12)])
check("engine 12: validated by a later file", [by.get(k, {}).get("outcome") for k in ("together", "never")] == ["passed"] * 2, out)
DROPS = {"match": N("DropStmt", fields=[F(["removeType"], **{"in": ["OBJECT_INDEX"]})]), "scope": "earlier",
         "same": [[["idxname"], ["objects", "List", "items", "String", "sval"]]]}
UNDROPPED = dict(sql(N("IndexStmt", unless=[DROPS])), engine=12)
top = repo(DB, {"db/1.sql": "DROP INDEX s.i;\nCREATE INDEX i ON t (a);\n", "db/2.sql": "CREATE INDEX i ON t (a);\nDROP INDEX i;\n"})
out, by = results(top, [pattern(UNDROPPED, "undropped", engine=12)])
check("engine 12: earlier reads the statements before, not after", lines(by.get("undropped", {})) == [("db/2.sql", 1)], out)
top = repo(DB, {"db/1.sql": "DO $$\nBEGIN\n  DROP INDEX i;\n  CREATE INDEX i ON t (a);\nEND $$;\n",
                "db/2.sql": "DO $$\nBEGIN\n  CREATE INDEX i ON t (a);\n  DROP INDEX i;\nEND $$;\n"})
out, by = results(top, [pattern(UNDROPPED, "undropped", engine=12)])
check("engine 12: earlier follows the order inside a DO block", lines(by.get("undropped", {})) == [("db/2.sql", 3)], out)
CHECKED = dict(sql(N("IndexStmt", unless=[{"match": N("A_Const"), "scope": "folder", "same": [[["idxname"], ["sval", "sval"]]]}])), engine=12)
READS = "SELECT 1 FROM pg_index WHERE indexrelid = to_regclass('%s') AND NOT indisvalid;\n"
for text, want in (('public."I_idx"', []), ('"I_idx"', []), ("I_idx", []), ("I_idx2", [("db/1.sql", 1)]), ("x I_idx", [("db/1.sql", 1)])):
    top = repo(DB, {"db/1.sql": 'CREATE INDEX "I_idx" ON t (a);\n', "db/2.sql": READS % text})
    out, by = results(top, [pattern(CHECKED, "checked", engine=12)])
    check("engine 12: the literal '%s' %s the index I_idx" % (text, "is not" if want else "names"), lines(by.get("checked", {})) == want, out)
top = repo(DB, {"db/1.sql": "CREATE INDEX i ON t (a);\n",
                "db/2.sql": DO % "  EXECUTE 'INSERT INTO log (msg) VALUES (''' || p || ''')';\n"})
out, by = results(top, [pattern(CHECKED, "checked", engine=12)])
check("engine 12: a literal known at run time only names no index", lines(by.get("checked", {})) == [("db/1.sql", 1)], out)
SAME_NAME = sql(N("IndexStmt", unless=[{"match": N("CreateStmt"), "scope": "file", "same": [[["relation", "relname"]] * 2]}]))
for number in (9, 12):
    top = repo(DB, {"db/1.sql": "CREATE TABLE ergana_hole_ (a int);\nCREATE INDEX i ON users (id);\n"})
    out, by = results(top, [pattern(dict(SAME_NAME, engine=number), "r", engine=number)])
    check("engine %d: a table named like a run-time piece hides nothing" % number, lines(by.get("r", {})) == [("db/1.sql", 2)], out)


def timed(text, rule):
    """(exit code, findings, seconds) of the engine alone on one file."""
    folder = os.path.realpath(tempfile.mkdtemp(dir=TMP))
    write(os.path.join(folder, "f.sql"), text)
    began = time.monotonic()
    try:
        p = engine(folder, rule, ["f.sql"], timeout=20)
    except subprocess.TimeoutExpired:
        return None, 0, 99.0
    return p.returncode, sum(len(r["messages"]) for r in json.loads(p.stdout or "[]")), time.monotonic() - began


# the cost of each grew with the square of the file, or its depth ended the check
CALLED = {"match": N("FuncCall"), "scope": "file", "same": [[["relation", "relname"], ["args", "A_Const", "sval", "sval"]]]}
DROPPED = ["objects", "List", "items", "String", "sval"]
TWICE = sql(N("DropStmt", unless=[{"match": N("DropStmt"), "scope": "file", "same": [[DROPPED, DROPPED]]}]))
SLOW = [
    ("300,000 blank lines", ADD + "\n" * 300000 + VAL, TOGETHER, (1, 1)),
    ("a changeset of 300,000 blanks", "--liquibase formatted sql\n--changeset" + " " * 300000 + "x\n" + ADD + VAL, TOGETHER, (1, 1)),
    ("a line of 300,000 dashes", ADD + "-" * 300000 + "x\n" + VAL, TOGETHER, (1, 1)),
    ("20,000 statements before 20,000 others", "".join("CREATE INDEX i%d ON t (a);\n" % i for i in range(20000)) + "DROP INDEX j;\n" * 20000,
     UNDROPPED, (1, 20000)),
    ("a long literal beside many tables", "SELECT f('%s');\n" % ("x" * 2000000) + "CREATE TABLE a (b int);\n" * 10000,
     dict(sql(N("CreateStmt", unless=[CALLED])), engine=12), (1, 10000)),
    ("two lists of 40,000 names", "".join("DROP TABLE %s;\n" % ", ".join("%s%d" % (k, i) for i in range(40000)) for k in "ab"),
     dict(TWICE, engine=12), (1, 2)),
    ("format() with one long argument many times", DO % ("  EXECUTE format('SELECT %s1', f('%s'));\n" % ("%1$s," * 50000, "x" * 500000)),
     NEXTVAL_12, (0, 0)),
    # what PostgreSQL's lexer reads again at each opening is refused, so said unread
    ("160,000 comment openings", "/*" * 160000, TOGETHER, (2, 0)),
    ("80,000 empty comments", "/**/" * 80000 + "SELECT 1;\n", TOGETHER, (2, 0)),
    ("320,000 escaped comment openings in a PL/pgSQL body", "CREATE FUNCTION f() RETURNS void LANGUAGE plpgsql AS E'"
     + "\\057*" * 320000 + "*/BEGIN END';\n", TOGETHER, (0, 0)),
    ("a run of 4,500,000 plus signs", "SELECT " + "+" * 4500000 + "1;\n", TOGETHER, (2, 0)),
    ("5,000 pieces joined", DO % ("  EXECUTE %s;\n" % " || ".join(["'SELECT nextval(''s'') '"] + ["' '"] * 5000)), NEXTVAL_12, (1, 1))]
with concurrent.futures.ThreadPoolExecutor(3) as pool:
    for (label, _text, _rule, want), got in zip(SLOW, pool.map(lambda c: timed(c[1], c[2]), SLOW)):
        check("engine 12: %s, in linear time" % label, got[:2] == want and got[2] < 10, got)

top = repo(DB, {"db/1.sql": DO % DYN_ADD})
out, by = results(top, [pattern(dict(NEVER, engine=9), "never")])
check("engine 9: the text of an EXECUTE stays opaque", by.get("never", {}).get("outcome") == "passed", out)

# -- 2 a rule outside the grammar runs nothing ----------------------------------------------------------------------
BAD = {
    "regex key": sql(N("CreateStmt", fields=[F(["relation", "relname"], regex="^pg_")])),
    "name on a literal": sql(N("A_Const", fields=[F(["sval", "sval"], name={"prefix": "sk_"})])),
    "unknown node key": sql(N("CreateStmt", like="x")),
    "location key": sql(N("A_Const", fields=[F(["location"], **{"in": [3]})])),
    "payload_location key": sql(N("NotifyStmt", fields=[F(["payload_location"], **{"in": [10]})])),
    "stmt_len key": sql(N("CreateStmt", fields=[F(["stmt_len"], present=True)])),
    "__proto__ key": sql(N("CreateStmt", fields=[F(["__proto__", "x"], present=True)])),
    "constructor key": sql(N("CreateStmt", fields=[F(["constructor"], present=True)])),
    "path of 9 keys": sql(N("CreateStmt", fields=[F(["a"] * 9, present=True)])),
    "list of 201": sql(N("CreateStmt", fields=[F(["relation", "relname"], **{"in": ["t%d" % i for i in range(201)]})])),
    "text of 201": sql(N("CreateStmt", fields=[F(["relation", "relname"], **{"in": ["x" * 201]})])),
    "null in a list": sql(N("CreateStmt", fields=[F(["relation", "relname"], **{"in": [None]})])),
    "transaction scope of engine 9": dict(TOGETHER, engine=9),
    "earlier scope of engine 9": sql(N("IndexStmt", unless=[DROPS])),
    "transaction scope of an unless": dict(sql(N("CreatePolicyStmt", unless=[dict(ENABLES, scope="transaction")])), engine=12),
    "js rule of engine 12": {"engine": 12, "language": "js", "files": {"extensions": [".js"]}, "report": {"node": {"jsx": {}}}},
    "bad scope": sql(N("CreatePolicyStmt", unless=[dict(ENABLES, scope="repo")])),
    "join without same": sql(N("CreatePolicyStmt", unless=[{"match": ENABLES["match"], "scope": "file"}])),
    "count with nothing": sql(N("IndexStmt", fields=[F(["indexParams"], count={})])),
    "count min over max": sql(N("IndexStmt", fields=[F(["indexParams"], count={"min": 3, "max": 1})])),
    "two tests in a field": sql(N("IndexStmt", fields=[F(["concurrent"], present=True, **{"in": [True]})])),
    "type not a name": sql(N("Create Stmt")),
    "pairs report": dict(sql(N("CreateStmt")), report={"node": N("CreateStmt"), "pairs": {}}),
    "sql rule of engine 1": dict(sql(N("CreateStmt")), engine=1),
    "js rule of engine 9": {"engine": 9, "language": "js", "files": {"extensions": [".js"]}, "report": {"node": {"jsx": {}}}},
    "js extension": dict(sql(N("CreateStmt")), files={"extensions": [".ts"]}),
    "a folder unless under where not": sql(N("CreateStmt"), where=[{"not": {"has": N("CreateStmt", unless=[
        dict(ENABLES, scope="folder")])}}]),
    "a folder also under lacks": sql(N("CreateStmt", lacks=[{"match": N("ColumnDef", also=[dict(ENABLES, scope="folder")])}])),
    "a folder unless inside an unless": sql(N("CreatePolicyStmt", unless=[dict(ENABLES, scope="file", match=N(
        "AlterTableStmt", unless=[dict(ENABLES, scope="folder")]))])),
    "differs under lacks": sql(N("ColumnDef", lacks=[{"match": N("ColumnRef"), "differs": [[["colname"], ["fields", -1, "String", "sval"]]]}])),
    "differs under unless": sql(N("CreatePolicyStmt", unless=[dict(ENABLES, scope="file", differs=ENABLES["same"])])),
    "differs under where lacks": sql(N("CreateStmt"), where=[{"lacks": N("ColumnDef", has=[
        {"match": N("ColumnRef"), "differs": [[["colname"], ["fields", "String", "sval"]]]}])}]),
    "differs under where not": sql(N("CreateStmt"), where=[{"not": {"has": N("ColumnDef", has=[
        {"match": N("ColumnRef"), "differs": [[["colname"], ["fields", "String", "sval"]]]}])}}]),
    "differs not a list of pairs": sql(N("ColumnDef", has=[{"match": N("ColumnRef"), "differs": [["colname"]]}])),
    "path of integers only": sql(N("CreateStmt", fields=[F([0, -1], present=True)])),
    "position not an integer": sql(N("VariableSetStmt", fields=[F(["args", 1.5, "A_Const"], present=True)])),
    "boolean step": sql(N("VariableSetStmt", fields=[F(["args", True, "A_Const"], present=True)])),
    "name on a literal by index": sql(N("A_Const", fields=[F(["sval", -1, "sval"], name={"prefix": "sk_"})])),
    "name on a list not of names": sql(N("VariableSetStmt", fields=[F(["args", "String", "sval"], name={"prefix": "pg_"})])),
    "depth past the limit": sql(json.loads('{"node": {"type": "A", "has": [{"match": ' * 13 + '{"node": {"type": "B"}}'
                                           + '}]}}' * 13)),
}
top = repo(DB, {"db/x.sql": "CREATE TABLE pg_x (a int);\n"})
out, by = results(top, [pattern(rule, "bad%d" % i, engine=rule["engine"]) for i, rule in enumerate(BAD.values())])
for i, label in enumerate(BAD):
    check("grammar: %s runs nothing" % label, "bad%d" % i not in by, by.get("bad%d" % i))
check("grammar: the refused checks are noted not_run, none ran", "not_run" in out.get("notes", []) and not by, out)
good = {"node": {"type": "CreateStmt", "fields": [{"path": ["relation", "relname"], "name": {"prefix": "pg_"}}]}}
out, by = results(top, [pattern(sql(good), "good")])
check("grammar: the same folder runs a valid rule", lines(by.get("good", {})) == [("db/x.sql", 1)], out)

# -- 3 limits: an error, never a pass; reads stay in the folder ------------------------------------------------------
folder = os.path.realpath(tempfile.mkdtemp(dir=TMP))
write(os.path.join(folder, "a.sql"), "CREATE TABLE a (x int);\n" * 50)
p = engine(folder, TABLES, ["a.sql"], {"ERGANA_PATTERN_LIMITS": "100"})
check("limit: the node budget hit exits 2 with a fixed text", p.returncode == 2 and p.stderr.strip() == "capped: limit"
      and not p.stdout, (p.returncode, p.stderr))
write(os.path.join(folder, "big.sql"), "CREATE TABLE b (x int);\n" + "--\n" * (3 * 1024 * 1024))
p = engine(folder, TABLES, ["big.sql"])
check("limit: a file over 5 MB is never read (exit 2)", p.returncode == 2 and not p.stdout, (p.returncode, p.stderr))
write(os.path.join(folder, "bad.sql"), "CREATE TABEL nope;\n")
p = engine(folder, TABLES, ["bad.sql"])
check("a file the parser refuses exits 2, a fixed text", p.returncode == 2 and "nope" not in p.stderr
      and "TABEL" not in p.stderr, (p.returncode, p.stderr))
p = engine(folder, TABLES, ["bad.sql", "a.sql"])
check("a refused file next to a finding: the finding counts, the file is said skipped", p.returncode == 1
      and p.stderr.strip() == "skipped: 1 file(s) the parser cannot read", (p.returncode, p.stderr))
write(os.path.join(folder, "ok.sql"), "SELECT 1;\n")
p = engine(folder, TABLES, ["bad.sql", "ok.sql"])
check("a refused file next to a clean one: exit 0, the file is said skipped", p.returncode == 0 and p.stdout.strip() == "[]"
      and p.stderr.strip() == "skipped: 1 file(s) the parser cannot read", (p.returncode, p.stdout, p.stderr))
many = os.path.realpath(tempfile.mkdtemp(dir=TMP))
write(os.path.join(many, "p.sql"), "CREATE POLICY p ON t USING (true);\n")
for i in range(5001):
    write(os.path.join(many, "m", "%04d.sql" % i), "SELECT 1;\n")
p = engine(many, RLS_FOLDER, ["p.sql"])
check("limit: a folder past 5000 files read exits 2", p.returncode == 2 and p.stderr.strip() == "capped: limit",
      (p.returncode, p.stderr))
outside = os.path.realpath(tempfile.mkdtemp(dir=TMP))
write(os.path.join(outside, "enable.sql"), "ALTER TABLE t ENABLE ROW LEVEL SECURITY;\n")
top = repo(DB, {"db/p.sql": "CREATE POLICY p ON t USING (true);\n",
                "db/.hidden/enable.sql": "ALTER TABLE t ENABLE ROW LEVEL SECURITY;\n"})
os.symlink(os.path.join(outside, "enable.sql"), os.path.join(top, "db", "linked.sql"))
out, by = results(top, [pattern(RLS_FOLDER, "rls")])
check("reads: a symlink out of the folder and a dot folder are never read", lines(by.get("rls", {})) == [("db/p.sql", 1)], out)
p = engine(folder, TABLES, ["../" + os.path.basename(outside) + "/enable.sql"])
check("reads: a pushed file outside the folder is skipped", p.returncode == 0 and p.stdout.strip() == "[]", (p.returncode, p.stdout))

# -- 4 fuzz: no output ever holds the code's text --------------------------------------------------------------------
rng = random.Random(4590)
MARK = "zq%04dmark"
fuzz = os.path.realpath(tempfile.mkdtemp(dir=TMP))


def statement(i):
    m = MARK % i
    return rng.choice([
        "CREATE TABLE %s (a int CHECK (a > 0), b text DEFAULT '%s');" % (m, m),
        "INSERT INTO t VALUES ('%s', %d);" % (m, i),
        "-- %s\nSELECT '%s' AS %s LIMIT 1;" % (m, m, m),
        "CREATE FUNCTION %s() RETURNS int LANGUAGE sql IMMUTABLE AS $$ SELECT length('%s') $$;" % (m, m),
        "DO $$ BEGIN EXECUTE 'SELECT ' || '%s'; END $$;" % m,
        "CREATE POLICY %s ON t USING (a = '%s');" % (m, m),
        "ALTER TABLE t ADD COLUMN %s int;" % m,
        "CREATE TABEL %s '%s';" % (m, m),
    ])


PATHS = [["relation", "relname"], ["colname"], ["sval", "sval"], ["funcname", "String", "sval"], ["policy_name"],
         ["fields", "String", "sval"], ["name"], ["defname"], ["kind"], ["contype"]]
TYPES = ["CreateStmt", "ColumnDef", "A_Const", "FuncCall", "CreatePolicyStmt", "DefElem", "ColumnRef", "SelectStmt",
         "PLpgSQL_stmt_dynexecute", "A_Expr", "Body"]


def random_node(depth=0):
    fields = []
    for _ in range(rng.randint(0, 2)):
        path = rng.choice(PATHS)
        kind = rng.choice(["in", "present", "count"] + (["name"] if path[-1] != "sval" else []))
        fields.append(F(path, **({"in": [MARK % rng.randint(0, 40), rng.randint(0, 3), True]} if kind == "in" else
                                 {"present": rng.random() < 0.5} if kind == "present" else
                                 {"count": {"min": rng.randint(0, 2)}} if kind == "count" else
                                 {"name": {"prefix": rng.choice(["zq", "a", "t", "pg_"])}})))
    node = {"type": rng.choice(TYPES), "fields": fields}
    if depth < 2 and rng.random() < 0.5:
        node[rng.choice(["has", "lacks"])] = [{"match": {"node": random_node(depth + 1)}}]
    if depth < 1 and rng.random() < 0.3:
        node[rng.choice(["also", "unless"])] = [{"match": {"node": random_node(depth + 1)}, "scope": rng.choice(["file", "folder"]),
                                                 "same": [[rng.choice(PATHS), rng.choice(PATHS)]]}]
    return node


names = []
for i in range(12):
    names.append("f%02d.sql" % i)
    write(os.path.join(fuzz, names[-1]), "\n".join(statement(rng.randint(0, 40)) for _ in range(rng.randint(1, 8))) + "\n")
spec = importlib.util.spec_from_file_location("pack_checks", CHECKS)
pack_checks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pack_checks)
with open(os.path.join(VENDOR, "libpg-query.wasm"), "rb") as f:
    positions = {k.decode() for k in re.findall(rb'"(\w*(?:location|list_start|list_end|lineno|stmt_len))":', f.read())}
check("grammar: no field the parser gives a position in is one a rule reads", len(positions) > 9
      and positions <= set(pack_checks.SQL_HIDDEN), positions - set(pack_checks.SQL_HIDDEN))
for link in ("has", "lacks", "also", "unless"):
    nested = [N("DropStmt")]  # nested[i]: i links deep
    for _ in range(12):
        beside = {"scope": "file", "same": [[["a"], ["a"]]]} if link in ("also", "unless") else {}
        nested.append(N("DropStmt", **{link: [dict(match=nested[-1], **beside)]}))
    check("grammar: 11 nested %s are 12 levels, the limit; 12 are refused" % link,
          [pack_checks.pattern_ok(sql(q)) for q in nested] == [True] * 12 + [False])
leaks, runs, found = [], 0, 0
while runs < 150:
    rule = sql({"node": random_node()}, outermost=rng.random() < 0.3, once=rng.random() < 0.3)
    if not pack_checks.pattern_ok(rule):  # only what a server can make the plugin run
        continue
    p = engine(fuzz, rule, rng.sample(names, rng.randint(1, len(names))))
    runs += 1
    found += p.returncode == 1
    if "mark" in p.stdout or "mark" in p.stderr or "zq" in p.stderr or p.returncode not in (0, 1, 2) or \
            (p.returncode == 2 and p.stderr.strip() not in FIXED and not p.stderr.strip().endswith("file(s) the parser cannot read")):
        leaks.append((p.returncode, p.stdout[:200], p.stderr[:200], rule))
check("fuzz: %d random rules, %d with findings, no output holds the code's text" % (runs, found), not leaks and found > 0,
      leaks[:2])

# -- 5 a join inside has or lacks, the read budget, the lines of a quoted body ------------------------------------------
nested = os.path.realpath(tempfile.mkdtemp(dir=TMP))
write(os.path.join(nested, "t.sql"), "CREATE TABLE t (x int);\nCREATE TABLE u (y int);\nCREATE INDEX i ON u (y);\n")
UNINDEXED = sql(N("CreateStmt", has=[{"match": N("ColumnDef", unless=[{
    "scope": "file", "match": N("IndexStmt"), "same": [[["colname"], ["indexParams", "IndexElem", "name"]]]}])}]))
p = engine(nested, UNINDEXED, ["t.sql"])
got = json.loads(p.stdout) if p.returncode == 1 else None
check("a file join nested in has: runs and finds the table whose column has no index", p.returncode == 1 and got
      and [m["line"] for r in got for m in r["messages"]] == [1], (p.returncode, p.stdout, p.stderr))
NO_INDEX = {"any": [N("ColumnDef", unless=[{
    "scope": "file", "match": N("IndexStmt"), "same": [[["colname"], ["indexParams", "IndexElem", "name"]]]}])]}
for label, rule, want in (("at the top", sql(NO_INDEX), [1]),
                          ("under has", sql(N("CreateStmt", has=[{"match": NO_INDEX}])), [1]),
                          ("under a file predicate has", sql(N("CreateStmt"), where=[{"has": NO_INDEX}]), [1, 2])):
    p = engine(nested, rule, ["t.sql"])
    got = json.loads(p.stdout) if p.returncode == 1 else None
    check("a file join under any %s: runs and reports lines %s" % (label, want), p.returncode == 1 and got
          and [m["line"] for r in got for m in r["messages"]] == want, (p.returncode, p.stdout, p.stderr))

budget = os.path.realpath(tempfile.mkdtemp(dir=TMP))
write(os.path.join(budget, "p.sql"), "CREATE POLICY p ON t USING (true);\n")
chunk = ("-- " + "x" * 1020 + "\n") * (4 * 1024 + 512)  # 4.5 MB of comments, under the 5 MB a file
for i in range(7):
    write(os.path.join(budget, "m", "%d.sql" % i), chunk)
p = engine(budget, RLS_FOLDER, ["p.sql"])
check("read budget: 31.5 MB of .sql in a folder join is read whole (each byte counted once)", p.returncode == 1
      and p.stderr.strip() == "", (p.returncode, p.stderr))
for i in range(7, 12):
    write(os.path.join(budget, "m", "%d.sql" % i), chunk)
p = engine(budget, RLS_FOLDER, ["p.sql"])
check("read budget: 54 MB of .sql in a folder join still exits 2", p.returncode == 2
      and p.stderr.strip() == "capped: limit", (p.returncode, p.stderr))

quoted = os.path.realpath(tempfile.mkdtemp(dir=TMP))
write(os.path.join(quoted, "e.sql"), "-- first\nCREATE FUNCTION f() RETURNS text LANGUAGE sql AS E'SELECT 1;\\nSELECT random()';\n")
write(os.path.join(quoted, "e2.sql"), "-- first\nCREATE FUNCTION f() RETURNS text LANGUAGE sql AS E'SELECT ''\\u00e9\\t\\x41\\\\'';\n"
      "SELECT random()';\n")
write(os.path.join(quoted, "s.sql"), "CREATE FUNCTION g() RETURNS text LANGUAGE sql AS 'SELECT ''a'',\nb FROM t';\n")
write(os.path.join(quoted, "c.sql"), "CREATE FUNCTION h() RETURNS text LANGUAGE sql AS 'SELECT 1;'\n  'SELECT random()';\n")
write(os.path.join(quoted, "d.sql"), "CREATE FUNCTION k() RETURNS text LANGUAGE sql AS $q$SELECT 'a''b',\n random()$q$;\n")
SQL_BODY, PL_BODY = ("CREATE FUNCTION f() RETURNS void LANGUAGE %s AS " % name for name in ("sql", "plpgsql"))
BODIES = [  # (file, its text, rule, line): a statement without a location, U&'', a comment before a newline, E'' in PL/pgSQL
    ("drop.sql", SQL_BODY + "$$\nSELECT 1;\n-- old\nDROP TABLE x;\n$$;\n", sql(N("DropStmt")), 4),
    ("dropped-name.sql", SQL_BODY + "$$\nSELECT 1;\nDROP TABLE x;\n$$;\n", sql(N("String", fields=[F(["sval"], **{"in": ["x"]})])), 3),
    ("show.sql", SQL_BODY + "'\nSHOW search_path;\n';\n", sql(N("VariableShowStmt")), 2),
    ("nested-drop.sql", "DO $$\nBEGIN\n  " + SQL_BODY + "$f$\n  DROP TABLE x;\n  $f$;\nEND $$;\n", sql(N("DropStmt")), 4),
    ("unicode.sql", SQL_BODY + "U&'SELECT 1;\nSELECT random()';\n", RANDOM_CALL, 2),
    ("unicode-escapes.sql", SQL_BODY + "U&'SELECT ''\\00e9\\+01F600\\d83d\\de00\\\\'';\nSELECT r\\0061ndom()';\n", RANDOM_CALL, 2),
    ("uescape.sql", SQL_BODY + "U&'SELECT ''!!'';\nSELECT r!0061ndom()' UESCAPE '!';\n", RANDOM_CALL, 2),
    ("comment.sql", SQL_BODY + "'SELECT 1;' -- it's a note\n -- two\n'SELECT random()';\n", RANDOM_CALL, 3),
    ("plpgsql-e.sql", PL_BODY + "E'BEGIN\\nPERFORM random();\\nEND';\n", RANDOM_CALL, 1),
    ("plpgsql-e-lines.sql", PL_BODY + "E'BEGIN\\n\n  PERFORM\\n random();\\nEND';\n", RANDOM_CALL, 2),
    ("plpgsql-parts.sql", PL_BODY + "'BEGIN\n' -- note\n'PERFORM random();\nEND';\n", RANDOM_CALL, 3),
    ("plpgsql-quoted.sql", PL_BODY + "'BEGIN\n  PERFORM ''a'', random();\nEND';\n", RANDOM_CALL, 2)]
for name, text, _rule, _want in BODIES:
    write(os.path.join(quoted, name), text)
for name, rule, want in [("e.sql", RANDOM_CALL, 2), ("e2.sql", RANDOM_CALL, 3), ("s.sql", sql(N("ColumnRef")), 2),
                         ("c.sql", RANDOM_CALL, 2), ("d.sql", RANDOM_CALL, 2)] + [(b[0], b[2], b[3]) for b in BODIES]:
    p = engine(quoted, rule, [name])
    got = json.loads(p.stdout) if p.returncode == 1 else None
    check("quoted body lines: %s reports on line %d" % (name, want), got
          and [m["line"] for r in got for m in r["messages"]] == [want], (p.returncode, p.stdout, p.stderr))

# -- 6 code strings: the SQL literals of JS, TS and Python files, each on its file line -----------------------------

STRINGS = os.path.join(SCRIPTS, "pack-checks", "sql-strings.mjs")


def literals(file, text):
    """The module's literals of `text` as a list of parts: (line, text) or None for an interpolation."""
    src = os.path.join(TMP, "code-strings.mjs")
    write(src, "import { sqlStrings } from %s;\nconst [file, text] = JSON.parse(process.argv[2]);\n"
          "process.stdout.write(JSON.stringify(sqlStrings(text, file)));\n" % json.dumps("file://" + STRINGS))
    out = sh("node", src, json.dumps([file, text]), cwd=TMP)
    got = json.loads(out)
    return [[None if p.get("hole") else (p["line"], p["text"]) for p in lit] for lit in got["literals"]]


check("code strings: text(...) in Python, a lowercase statement on the line after the quote",
      literals("a.py", 'x = 1\ny = text("""\nselect a from t\n""")\n') == [[(2, "\nselect a from t\n")]])
check("code strings: an f-string's interpolation is a hole and the next piece keeps its line",
      literals("a.py", 'db.execute(f"select {a}\\n from t")\n') == [[(1, "select "), None, (1, "  from t")]])
check("code strings: a raw string keeps its backslashes, bytes are not read",
      literals("a.py", 'execute(r"select \\d")\nexecute(b"select 1")\n') == [[(1, "select \\d")]])
check("code strings: a sql tagged template in TypeScript, lowercase on the next line",
      literals("a.ts", "const a = 1;\nawait sql`\nselect * from t where id = ${id}\n`;\n")
      == [[(2, "\nselect * from t where id = "), None, (3, "\n")]])
check("code strings: a JS escape that makes a newline, tab or return reads as a space, the other escapes decode",
      literals("a.ts", 'db.query("SELECT *\\nFROM\\tusers\\r\\x0a\\u{a} WHERE n = \'it\\\'s \\\\ \\u0041\'");\nx();\n')
      == [[(1, "SELECT * FROM users    WHERE n = 'it's \\ A'")]])
check("code strings: a JS line continuation splits the string, the next part on its file line",
      literals("a.ts", 'db.query("SELECT * \\\nFROM users");\n') == [[(1, "SELECT * "), (2, "FROM users")]])
check("code strings: a template's escapes and continuations keep its file lines, its real newlines stay",
      literals("a.ts", "sql`select 1\\n, 2 \\\nfrom t\nwhere ${a}`;\n")
      == [[(1, "select 1 , 2 "), (2, "from t\nwhere "), None, (3, "")]])
check("code strings: a Python line continuation splits the string, a newline escape reads as a space",
      literals("a.py", 'cur.execute("SELECT * \\\nFROM users \\\\ x\\x0aWHERE id = 1")\n')
      == [[(1, "SELECT * "), (2, "FROM users \\ x WHERE id = 1")]])
check("code strings: a capital-keyword constant is found, a lowercase one is not",
      literals("a.ts", 'const Q = "SELECT 1";\nconst q = "select 1";\n') == [[(1, "SELECT 1")]])
check("code strings: a file without a keyword after a quote or parenthesis is not parsed",
      literals("a.py", 'print("hello")\n') == [] and literals("a.ts", "foo(selected)\n") == [])


# -- 7 the SQL of code files: each string parsed as SQL, each node on its file line -----------------------------------
USERS = N("RangeVar", fields=[F(["relname"], **{"in": ["users"]})])


def code_rule(exts, node=USERS, **extra):
    rule = sql(node, **extra)
    rule["files"]["extensions"] = exts
    return rule


def run_code(files, rule, names):
    folder = os.path.realpath(tempfile.mkdtemp(dir=TMP))
    for rel, text in files.items():
        write(os.path.join(folder, rel), text)
    p = engine(folder, rule, names)
    try:
        got = [(os.path.relpath(r["filePath"], folder), m["line"]) for r in json.loads(p.stdout or "[]") for m in r["messages"]]
    except ValueError:
        got = None
    return p.returncode, got, p.stderr.strip()


TS = ('import x from "y";\nconst a = 1;\nawait db.query("select 1");\nawait sql`\n  select *\n  from users where id = ${id}\n`;\n'
      'const label = "Select an option";\nawait db.query("select from where ((");\n')
PY = ('import os\ndef f(db):\n    db.execute("select 1")\n    db.execute(f"""\n        select *\n'
      '        from {schema}.users where id = %s\n    """, (1,))\n    label = "Select an option"\n'
      '    db.execute("select from where ((")\n')
JS = 'const q = 1;\npool.query(`select a::int\n  from users where b = :b and c = ${c}`);\npool.query("select 1");\n'
for ext, text, want in ((".ts", TS, 6), (".py", PY, 6), (".js", JS, 3)):
    name = "a" + ext
    got = run_code({name: text}, code_rule([ext]), [name])
    check("code strings %s: the finding on its file line, the near-misses and the unparsable string give nothing" % ext,
          got == (1, [(name, want)], ""), got)
# Each sample: the finding on the line of `users`; a commented-out query, an English string starting with "select" or
# "update", and a string that does not parse give nothing.
LEXED = {
    ".go": ('package x\n// db.Query("SELECT * FROM users")\nfunc f() {\n  fmt.Println("select a file")\n'
            '  rows, err := db.QueryContext(ctx, `SELECT id\n  FROM users WHERE id = $1`, id)\n'
            '  db.Exec("update from where ((")\n}\n', 6),
    ".java": ('class A {\n  // jdbc.query("SELECT * FROM users");\n  void f() { log("update your profile"); char c = \'"\'; }\n'
              '  static final String Q = """\n    SELECT *\n    FROM users WHERE id = ?\n    """;\n'
              '  void g() { jdbc.update("update from where (("); }\n}\n', 6),
    ".kt": ('/* /* nested */ db.execute("SELECT * FROM users") */\nval label = "Select an option"\n'
            'fun f() = jdbc.queryForObject<Int>("SELECT count(*)\\n FROM users WHERE t = $table")\n'
            'val bad = jdbc.update("update from where ((")\n', 3),
    ".rb": ('class M < ActiveRecord::Migration\n  def up\n    # execute("SELECT * FROM users")\n'
            '    puts "update your profile"\n    x = a / b\n    execute <<~SQL\n      SELECT email\n'
            '      FROM users\n    SQL\n    execute("update from where ((")\n  end\nend\n', 8),
    ".php": ('<p>Don\'t select users</p><?php\n# $db->exec("SELECT * FROM users");\necho "select a file";\n'
             '$r = DB::select(<<<SQL\n    SELECT *\n    FROM users WHERE id = $id\n    SQL);\n'
             '$pdo->query(\'update from where ((\');\n?>\n<b>it\'s</b>\n', 6),
    ".cs": ('// conn.Query("SELECT * FROM users");\nConsole.WriteLine("Select an item");\n'
            'var q = @"SELECT *\nFROM users WHERE a = ""x""";\n'
            'ctx.Database.ExecuteSqlInterpolated($"update from where (( {a}");\n', 4),
    ".vue": ('<template>\n  <p>select users</p>\n</template>\n<script setup lang="ts">\n// db.query("SELECT * FROM users")\n'
             'const label = "Select an option";\nawait sql`\n  select * from users where id = ${id}\n`;\n'
             'await db.query("select from where ((");\n</script>\n', 8),
}
for ext, (text, want) in LEXED.items():
    name = "a" + ext
    got = run_code({name: text}, code_rule([ext]), [name])
    check("code strings %s: the finding on its file line, comments, English and unparsable strings give nothing" % ext,
          got == (1, [(name, want)], ""), got)
for name, text, want in (("a.java", 'interface R {\n  @Query(value = "SELECT * FROM users", nativeQuery = true)\n}\n', 2),
                         ("a.php", '<?php\n@mysqli_query($c, "SELECT * FROM users");\n', 2),
                         ("a.rb", 'n = s.count(?")\nx = $" + y\nexecute("SELECT * FROM users")\n', 3)):
    got = run_code({name: text}, code_rule([name[1:]]), [name])
    check("code strings %s: an annotation, @ or a ?\" character does not hide the call" % name, got == (1, [(name, want)], ""), got)
for name, text in (("a.php", '<?php\n$q = "SELECT * FROM users;\nfoo();\n'), ("a.go", 'package x\nvar q = "SELECT * FROM users"\n/* never closed\n'),
                   ("a.rb", 'x = <<~SQL\n  SELECT * FROM users\n')):
    got = run_code({name: text}, code_rule([name[1:]]), [name])
    check("code strings %s: a string, comment or heredoc never closed makes the file unreadable, not a pass" % name,
          got[0] == 2 and "cannot read" in got[2], got)
got = run_code({"a.rb": 'avg = total /\n  count\nexecute("SELECT * FROM users")\nhalf = n / 2\n'}, code_rule([".rb"]), ["a.rb"])
check("code strings a.rb: a / ending a line after a name divides, it opens no regex", got == (1, [("a.rb", 3)], ""), got)
got = run_code({"a.kt": 'val q = "SELECT * FROM users ${f("}")\nfun g() {}\n'}, code_rule([".kt"]), ["a.kt"])
check("code strings a.kt: an interpolation never closed makes the file unreadable", got[0] == 2 and "cannot read" in got[2], got)
for text, want in (('User.find_by_sql(%q{SELECT * FROM users})\n', 1), ('SQL = %Q[SELECT * FROM users]\n', 1),
                   ('x = cond ?\'a\' : \'b\'\narr <<"text"\nexecute("SELECT * FROM users")\n', 3),
                   ('execute <<"SQL"\n  SELECT * FROM users\nSQL\n', 2), ('execute <<"sql"\n  SELECT * FROM users\nsql\n', 2)):
    got = run_code({"a.rb": text}, code_rule([".rb"]), ["a.rb"])
    check("code strings a.rb: %%-literals of any delimiter, a ternary's ?'a' and an append's <<\"text\" read right: %r" % text,
          got == (1, [("a.rb", want)], ""), got)
RB_HOLE = ('x = "#{t(\n  a, # the article\'s title\n)}"\nR = /\n  a \\/ b\n/x\nexecute("SELECT * FROM users")\n')
got = run_code({"a.rb": RB_HOLE}, code_rule([".rb"]), ["a.rb"])
check("code strings a.rb: a comment in an interpolation and a multi-line /x regex do not hide the call",
      got == (1, [("a.rb", 7)], ""), got)
got = run_code({"a.go": "package x\nvar _ = " + "db.Query(" * 200000 + '"SELECT 1"'}, code_rule([".go"]), ["a.go"])
check("code strings: calls never closed stop at the node limit, not quadratic", got[0] == 2 and got[2] == "capped: limit", got)
folder = os.path.realpath(tempfile.mkdtemp(dir=TMP))
other = os.path.realpath(tempfile.mkdtemp(dir=TMP))
write(os.path.join(folder, "a.go"), LEXED[".go"][0])
write(os.path.join(other, "b.sql"), "select * from users;\n")
broken = code_rule([".go"])
broken["report"]["node"] = {"type": "RangeVar"}
jobs = [{"check_id": "one", "rule": code_rule([".go"]), "folder": folder, "files": ["a.go"]},
        {"check_id": "two", "rule": broken, "folder": folder, "files": ["a.go"]},
        {"check_id": "three", "rule": sql(USERS), "folder": other, "files": ["b.sql"]}]
p = subprocess.run(["node", ENGINE], input=json.dumps({"jobs": jobs}), capture_output=True, text=True, env=ENV,
                   cwd=TMP, timeout=300)
try:
    answers = [json.loads(line) for line in p.stdout.splitlines()]
    got = [(a["code"], [(r["filePath"], m["line"]) for r in json.loads(a["out"] or "[]") for m in r["messages"]], a["err"])
           for a in answers]
except (ValueError, KeyError, TypeError):
    got = p.stdout + p.stderr
check("one engine process runs several checks in their folders: same findings, a crashing check fails alone",
      p.returncode == 0 and got == [(1, [(os.path.join(folder, "a.go"), 6)], ""), (2, [], "error: engine"),
                                    (1, [(os.path.join(other, "b.sql"), 1)], "")], got)
# Jobs of one process stay apart: each reads only its own folder and gets a fresh node budget (1,300 holds 20 statements
# and their findings' end lines, measured at 1,000, not 40, at 1,950, so a budget carried over caps the second job).
write(os.path.join(other, "t.sql"), "CREATE TABLE a (x int);\n" * 20)
jobs = [{"check_id": "t%d" % i, "rule": TABLES, "folder": other, "files": ["t.sql"]} for i in range(3)]
jobs.insert(1, {"check_id": "out", "rule": code_rule([".go"]), "folder": other,
                "files": [os.path.join("..", os.path.basename(folder), "a.go")]})
e = dict(ENV, ERGANA_PATTERN_LIMITS="1300")
p = subprocess.run(["node", ENGINE], input=json.dumps({"jobs": jobs}), capture_output=True, text=True, env=e, cwd=TMP,
                   timeout=300)
got = [(a["code"], a["err"]) for a in map(json.loads, p.stdout.splitlines())] if p.returncode == 0 else p.stderr
check("one engine process: a job never reads another job's folder, and each starts with its own node budget",
      got == [(1, ""), (0, ""), (1, ""), (1, "")], got)
got = run_code({"a.ts": 'db.query("SELECT *\\n\\nFROM users");\nx();\n'}, code_rule([".ts"]), ["a.ts"])
check("code strings: a \\n escape in a JS string does not move the finding past its file line", got == (1, [("a.ts", 1)], ""), got)
got = run_code({"a.ts": 'db.query("SELECT * \\\nFROM users");\n'}, code_rule([".ts"]), ["a.ts"])
check("code strings: after a JS line continuation the finding is on the next file line", got == (1, [("a.ts", 2)], ""), got)
got = run_code({"a.ts": "db.query('select 1');\ndb.query(`%s select * from users`);\n" % ("/**/" * 20000)}, code_rule([".ts"]), ["a.ts"])
check("code strings: a string left unread for the time it would take is said skipped", got == (0, [], "skipped: 1 file(s) the parser cannot read"), got)
got = run_code({"a.ts": TS, "b.sql": "select 1;\n"}, code_rule([".sql"]), ["a.ts", "b.sql"])
check("code strings: a rule listing only .sql reads no code file", got == (0, [], ""), got)
got = run_code({"a.ts": "const q = sql`select * from users`;\nconst = ;;(\n"}, code_rule([".sql"]), ["a.ts"])
check("code strings: a code file the rule does not list is not read, even broken", got == (0, [], ""), got)
got = run_code({"a.ts": "const = (;\nsql`select * from users`;\n"}, code_rule([".ts"]), ["a.ts"])
check("code strings: a TypeScript file Babel cannot read, nothing found, is an error",
      got[0] == 2 and "cannot read" in got[2], got)
BROKEN_PY = "def f(:\n    db.execute('select * from users')\n"
got = run_code({"a.py": BROKEN_PY}, code_rule([".py"]), ["a.py"])
check("code strings: a Python file its parser marks broken, nothing found, is an error", got[0] == 2 and "cannot read" in got[2], got)
got = run_code({"a.py": BROKEN_PY, "b.ts": 'db.query("select * from users");\n'}, code_rule([".py", ".ts"]), ["a.py", "b.ts"])
check("code strings: a broken file beside a finding does not hide it", got == (1, [("b.ts", 1)], "skipped: 1 file(s) the parser cannot read"), got)
files = {"db/a.ts": 'db.query("select * from users");\n', "db/b.ts": 'db.query("drop table users");\n'}
join = N("RangeVar", fields=[F(["relname"], **{"in": ["users"]})],
         also=[{"match": N("DropStmt"), "scope": "folder", "same": [[["relname"], ["objects", "List", "items", "String", "sval"]]]}])
got = run_code(files, code_rule([".ts"], node=join), ["db/a.ts", "db/b.ts"])
check("code strings: a folder-wide join sees the SQL of the pushed code files", got == (1, [("db/a.ts", 1)], ""), got)
got = run_code(files, code_rule([".ts"], node=join), ["db/a.ts"])
check("code strings: a code file not pushed is not part of the folder's SQL", got == (0, [], ""), got)
top = repo({"db/m.sql": "select 1;\n"}, {"db/q.ts": TS, "db/r.py": PY})
out, by = results(top, [pattern(code_rule([".ts", ".py"]), "code")])
check("pack-checks.py routes a pushed code file to an sql check that lists its extension",
      lines(by.get("code", {})) == [("db/q.ts", 6), ("db/r.py", 6)], out)
out, by = results(top, [pattern(code_rule([".sql"]), "sqlonly")])
check("pack-checks.py: a rule listing only .sql is not run on a pushed code file", not by.get("sqlonly", {}).get("findings"), out)
top = repo({"package.json": "{}\n", "backend/m.sql": "select 1;\n"},
           {"backend/app/db.py": 'def f(cursor):\n    cursor.execute("select * from users")\n'})
out, by = results(top, [pattern(code_rule([".py"]), "pyroute", folders=("backend",))])
check("pack-checks.py routes a pushed .py file of an sql check to its deepest pack folder, not its nearest package.json",
      lines(by.get("pyroute", {})) == [("backend/app/db.py", 2)], out)

# -- 8 engine 9 additions: differs, integer steps, names in name lists, newname, opaque bodies, skipped files ---------
OTHER_COLUMN = sql(N("ColumnDef", has=[{"match": N("ColumnRef"), "differs": [[["colname"], ["fields", -1, "String", "sval"]]]}]))
SAME_ALTERS = sql(N("AlterTableStmt", also=[{"match": N("AlterTableStmt"), "scope": "file",
                                             "same": [[["relation", "relname"], ["relation", "relname"]]],
                                             "differs": [[["cmds", "AlterTableCmd", "def", "ColumnDef", "colname"],
                                                          ["cmds", "AlterTableCmd", "def", "ColumnDef", "colname"]]]}]))
LAST_PATH = sql(N("VariableSetStmt", fields=[F(["name"], **{"in": ["search_path"]}),
                                             F(["args", -1, "A_Const", "sval", "sval"], **{"in": ["public"]})]))
FIRST_PATH = sql(N("VariableSetStmt", fields=[F(["args", 0, "A_Const", "sval", "sval"], **{"in": ["pg_temp"]})]))
FAR_PATH = sql(N("VariableSetStmt", fields=[F(["args", 5000, "A_Const"], present=True), F(["args", -5000], present=True)]))
CHAR_STEP = sql(N("VariableSetStmt", fields=[F(["name", 0], present=True)]))
PG_FUNC = sql(N("CreateFunctionStmt", fields=[F(["funcname", -1, "String", "sval"], name={"prefix": "pg_"})]))
PG_RENAME = sql(N("RenameStmt", fields=[F(["newname"], name={"prefix": "pg_"})]))
ROUND_ZERO = sql(N("FuncCall", fields=[F(["funcname", -1, "String", "sval"], **{"in": ["round"]}),
                                       F(["args", 1, "A_Const", "ival", "ival"], **{"in": [0]})]))
files = {
    "db/check.sql": "CREATE TABLE c1 (\n  a int CHECK (a > 0),\n  b int CHECK (a > 0),\n  c int CHECK (c > d)\n);\n",
    "db/alters.sql": "ALTER TABLE t5 ADD COLUMN a int;\nALTER TABLE t5 ADD COLUMN a int;\nALTER TABLE t6 ADD COLUMN a int;\n"
                     "ALTER TABLE t6 ADD COLUMN b int;\n",
    "db/path.sql": "SET search_path = pg_temp, public;\nSET search_path = public, pg_temp;\n",
    "db/names.sql": "CREATE FUNCTION app.pg_f() RETURNS int LANGUAGE sql AS $$ SELECT 1 $$;\n"
                    "CREATE FUNCTION pg_catalog_x.f() RETURNS int LANGUAGE sql AS $$ SELECT 1 $$;\n"
                    "ALTER TABLE t1 RENAME TO pg_t1;\nALTER TABLE t2 RENAME TO t3;\n",
    "db/bodies.sql": "CREATE FUNCTION v1() RETURNS int LANGUAGE plv8\n  AS 'return 1';\n"
                     "CREATE FUNCTION v2() RETURNS int LANGUAGE c AS 'lib', 'sym';\n"
                     "CREATE FUNCTION v3() RETURNS int LANGUAGE plv8 AS $$ return 1 $$;\n"
                     "CREATE FUNCTION v4() RETURNS int LANGUAGE c AS 'v4';\n",
    "db/round.sql": "SELECT round(x) FROM t;\nSELECT round(x, y) FROM t;\nSELECT round(x, 0) FROM t;\n",
}
top = repo(DB, files)
checks = [("other_column", OTHER_COLUMN), ("same_alters", SAME_ALTERS), ("last_path", LAST_PATH), ("first_path", FIRST_PATH),
          ("far_path", FAR_PATH), ("char_step", CHAR_STEP), ("pg_func", PG_FUNC), ("pg_rename", PG_RENAME),
          ("quoted", SINGLE_QUOTED), ("opaque", sql(N("Body", fields=[F(["parsed"], **{"in": [False]})]))),
          ("plv8", sql(N("Body", fields=[F(["language"], **{"in": ["plv8"]})]))), ("round_zero", ROUND_ZERO)]
out, by = results(top, [pattern(rule, cid) for cid, rule in checks])
expected = {
    "other_column": [("db/check.sql", 3), ("db/check.sql", 4)],
    "same_alters": [("db/alters.sql", 3), ("db/alters.sql", 4)],
    "last_path": [("db/path.sql", 1)],
    "first_path": [("db/path.sql", 1)],
    "far_path": [],
    "char_step": [],
    "pg_func": [("db/names.sql", 1)],
    "pg_rename": [("db/names.sql", 3)],
    "quoted": [("db/bodies.sql", 1)],
    "opaque": [("db/bodies.sql", 1), ("db/bodies.sql", 4)],  # a C function (lines 3 and 5) has no body
    "plv8": [("db/bodies.sql", 1), ("db/bodies.sql", 4)],
    "round_zero": [("db/round.sql", 3)],  # no second argument, or another node there: not the default 0
}
for cid, want in expected.items():
    check("engine 9 additions: %s" % cid, lines(by.get(cid, {})) == want, by.get(cid))
check("engine 9 additions: every check ran", all(by.get(cid, {}).get("outcome") in ("passed", "failed") for cid in expected), out)
CLICKHOUSE = "CREATE TABLE e (id UInt64) ENGINE = MergeTree ORDER BY id;\n"
top = repo(DB, {"db/ch.sql": CLICKHOUSE, "db/vars.sql": "SELECT * FROM t WHERE id = :id;\n", "db/ok.sql": "SELECT 1;\n"})
out, by = results(top, [pattern(TABLES, "tables")])
check("skipped: files the parser cannot read beside a clean one pass, noted unparsed",
      by.get("tables", {}).get("outcome") == "passed" and "unparsed" in out.get("notes", []), out)
top = repo(DB, {"db/ch.sql": CLICKHOUSE, "db/t.sql": "CREATE TABLE t (a int);\n"})
out, by = results(top, [pattern(TABLES, "tables")])
check("skipped: a finding beside an unreadable file counts, noted unparsed",
      lines(by.get("tables", {})) == [("db/t.sql", 1)] and "unparsed" in out.get("notes", []), out)
top = repo(DB, {"db/ch.sql": CLICKHOUSE})
out, by = results(top, [pattern(TABLES, "tables")])
check("skipped: when no file parsed the check is an error, not a pass", by.get("tables", {}).get("outcome") == "error"
      and "unparsed" not in out.get("notes", []), out)
top = repo(DB, {"db/ok.sql": "SELECT 1;\n"})
out, by = results(top, [pattern(TABLES, "tables")])
check("skipped: no note when every file parsed", "unparsed" not in out.get("notes", []), out)
NO_RLS = sql(N("CreateStmt", unless=[{"match": N("AlterTableStmt"), "scope": "folder",
                                      "same": [[["relation", "relname"], ["relation", "relname"]]]}]))
top = repo(DB, {"db/acct.sql": "CREATE TABLE acct (a int);\n"})
out, by = results(top, [pattern(NO_RLS, "no_rls")])
check("unless over the folder: reported when every file reads", lines(by.get("no_rls", {})) == [("db/acct.sql", 1)], out)
top = repo(DB, {"db/acct.sql": "CREATE TABLE acct (a int);\n",
                "db/rls.sql": "\\set ON_ERROR_STOP on\nALTER TABLE acct ENABLE ROW LEVEL SECURITY;\n"})
out, by = results(top, [pattern(NO_RLS, "no_rls")])
check("unless over the folder: unknown, so not reported, when a file of it cannot be read, and noted unparsed",
      lines(by.get("no_rls", {})) == [] and by.get("no_rls", {}).get("outcome") == "passed"
      and "unparsed" in out.get("notes", []), out)
NO_RLS_CODE = code_rule([".sql", ".ts"], NO_RLS["report"]["node"])
BROKEN_RLS_TS = "const = (;\nsql`ALTER TABLE acct ENABLE ROW LEVEL SECURITY`;\n"
for order in (["acct.sql", "z.ts"], ["z.ts", "acct.sql"]):
    got = run_code({"acct.sql": "CREATE TABLE acct (a int);\n", "z.ts": BROKEN_RLS_TS}, NO_RLS_CODE, order)
    check("unless over the folder: a pushed code file it cannot read makes it unknown, whatever the order (%s first)"
          % order[0], got == (0, [], "skipped: 1 file(s) the parser cannot read"), got)

# -- 9 code the checks did not read is never passed (#356): an extension's case, a function body the parser refuses ------
DYNAMIC = sql(N("PLpgSQL_stmt_dynexecute"))


def plpgsql_fn(declared, statement, name="f"):
    """A PL/pgSQL function whose statement is on its line 4."""
    return "CREATE FUNCTION %s() RETURNS void LANGUAGE plpgsql AS $$\nDECLARE %s;\nBEGIN\n  %s\nEND $$;\n" \
        % (name, declared, statement)


def pushed(files, rule, base=DB):
    """(outcome, findings, whether the note `unparsed` is there, files checked) of a rule on a push."""
    out, by = results(repo(base, files), [pattern(rule, "r", engine=rule["engine"])])
    r = by.get("r", {})
    return r.get("outcome"), lines(r), "unparsed" in out.get("notes", []), len(r.get("checked_files", []))


got = pushed({"db/INIT.SQL": "CREATE TABLE t (a int);\n", "db/more.Sql": "\nCREATE TABLE u (a int);\n"}, TABLES)
check("extension: .SQL and .Sql files are read as .sql", got == ("failed", [("db/INIT.SQL", 1), ("db/more.Sql", 2)], False, 2), got)
got = pushed({"db/acct.sql": "CREATE TABLE acct (a int);\n"}, NO_RLS,
             dict(DB, **{"db/RLS.SQL": "ALTER TABLE acct ENABLE ROW LEVEL SECURITY;\n"}))
check("extension: a join over the folder reads a .SQL file", got == ("passed", [], False, 1), got)
CALL = {"call": {"callee": {"equals": "bad"}}}
THEME = {"at": {"name": ["theme"]}}
for language, number, ext, node, text in (
        ("js", 1, ".ts", CALL, "const x = <any>y; bad();\n"), ("js", 1, ".jsx", CALL, "const x = <a>{bad()}</a>;\n"),
        ("python", 1, ".py", CALL, "bad()\n"), ("python", 10, ".py", CALL, "bad()\n"),
        ("css", 6, ".scss", THEME, "@theme { } // c\n"), ("css", 6, ".vue", THEME, "<style>@theme { }</style>\n"),
        ("vue", 8, ".vue", CALL, "<script>bad()</script>\n"), ("vue", 8, ".html", CALL, "<p @click=\"bad()\"></p>\n"),
        ("sql", 9, ".ts", TABLES["report"]["node"], "const x = <any>y; sql`CREATE TABLE t (a int)`;\n"),
        ("sql", 9, ".vue", TABLES["report"]["node"], "<script>sql`CREATE TABLE t (a int)`</script>\n"),
        ("sql", 9, ".py", TABLES["report"]["node"], 'cursor.execute("CREATE TABLE t (a int)")\n'),
        ("sql", 9, ".go", TABLES["report"]["node"], 'package a\nfunc f() { db.Exec("CREATE TABLE t (a int)") }\n')):
    rule = {"engine": number, "language": language, "files": {"extensions": [ext]}, "report": {"node": node}}
    out, by = results(repo(DB, {"db/a" + ext.upper(): text}), [pattern(rule, "r", engine=number)])
    check("extension: engine %d (%s) reads a %s file" % (number, language, ext.upper()),
          [f["file"] for f in by.get("r", {}).get("findings", [])] == ["db/a" + ext.upper()], out)

for label, body, rule in (
        ("a cast in a subscript", plpgsql_fn("a int[]; t text", "a[t::int] := nextval('s');"), NEXTVAL),
        ("a slice", plpgsql_fn("n int[]", "n[1:2] := nextval('s');"), NEXTVAL),
        ("a plain subscript", plpgsql_fn("a int[]", "a[1] := nextval('s');"), NEXTVAL),
        ("a comparison in the value", plpgsql_fn("b bool", "b = 1 = nextval('s');"), NEXTVAL),
        ("a call in the subscript itself", plpgsql_fn("a int[]", "a[nextval('s')] := 1;"), NEXTVAL),
        ("a field of a %ROWTYPE variable", plpgsql_fn("v users%ROWTYPE; t text", "v.name := 'a'; EXECUTE 'DELETE FROM ' || t;"), DYNAMIC),
        ("a field of a quoted %ROWTYPE", plpgsql_fn('v app . "Us ers" %rowtype; t text', "v.name := 'a'; EXECUTE t;"), DYNAMIC)):
    got = pushed({"db/f.sql": body}, rule)
    check("body: PL/pgSQL with %s is read" % label, got == ("failed", [("db/f.sql", 4)], False, 1), got)
ROW_FIELD = plpgsql_fn("v users%ROWTYPE", "v.name := 'a'; SELECT * INTO v FROM users;")
got = pushed({"db/f.sql": ROW_FIELD}, sql(N("PLpgSQL_rec")))
check("body: a %ROWTYPE variable whose field is set is not reported as a record", got == ("passed", [], False, 1), got)
for label, test in (("its type", {"name": {"suffix": "%ROWTYPE"}}), ("no type the file does not hold", {"in": ["record"]})):
    got = pushed({"db/f.sql": ROW_FIELD}, sql(N("PLpgSQL_type", fields=[F(["typname"], **test)])))
    check("body: a rule sees of a %%ROWTYPE variable whose field is set %s" % label,
          got == (("failed", [("db/f.sql", 2)], False, 1) if "name" in test else ("passed", [], False, 1)), got)
# a string or a comment holding t%ROWTYPE keeps its text and its lines; the engine alone, as the runner refuses a rule on
# a literal's text
folder = os.path.realpath(tempfile.mkdtemp(dir=TMP))
write(os.path.join(folder, "f.sql"), plpgsql_fn("v users%ROWTYPE", "v.name := /* t\n%ROWTYPE */ 'use t%ROWTYPE';\n  "
                                                "RAISE NOTICE 'my t%ROWTYPE';\n  PERFORM 'a t\n%ROWTYPE\n', nextval('s');"))
for label, node, want in (
        ("an expression's string", N("A_Const", fields=[F(["sval", "sval"], **{"in": ["use t%ROWTYPE"]})]), [4]),
        ("a message", N("PLpgSQL_stmt_raise", fields=[F(["message"], **{"in": ["my t%ROWTYPE"]})]), [6]),
        ("a string over several lines", N("A_Const", fields=[F(["sval", "sval"], **{"in": ["a t\n%ROWTYPE\n"]})]), [7]),
        ("the call after it", NEXTVAL["report"]["node"], [7])):
    p = engine(folder, sql(node), ["f.sql"])
    got = [m["line"] for r in json.loads(p.stdout or "[]") for m in r["messages"]]
    check("body: t%%ROWTYPE in text, read with a %%ROWTYPE field: %s is the file's" % label, got == want, (got, p.stderr))
got = pushed({"db/f.sql": "DO $$\nBEGIN\n  CREATE FUNCTION g() RETURNS bigint LANGUAGE sql AS $f$\n    SELECT nextval('s')\n  $f$;\nEND $$;\n"}, NEXTVAL)
check("body: a function created inside a DO block is read, on its own line", got == ("failed", [("db/f.sql", 4)], False, 1), got)

# a pushed dot file, which no pattern engine reads, and a tagged template PostgreSQL refuses are said unread
T_SQL, OK_SQL = "CREATE TABLE t (a int);\n", {"db/ok.sql": "SELECT 1;\n"}
for label, files, rule, want in (
        ("a dotfile alone", {"db/.init.sql": T_SQL}, TABLES, ("passed", [], True, 0)),
        ("a dotfile beside a clean file", dict(OK_SQL, **{"db/.init.sql": T_SQL}), TABLES, ("passed", [], True, 1)),
        ("a dot folder's file beside a finding", {"db/.old/x.sql": T_SQL, "db/t.sql": T_SQL}, TABLES, ("failed", [("db/t.sql", 1)], True, 1)),
        ("not a dotfile the rule's name leaves out", dict(OK_SQL, **{"db/.init.sql": T_SQL}),
         sql(TABLES["report"]["node"], name={"equals": "ok.sql"}), ("passed", [], False, 1))):
    got = pushed(files, rule)
    check("unread: %s" % label, got == want, got)
MYSQL = "CREATE TABLE t (a int) ENGINE=InnoDB"
TAGGED = "db.query('select 1');\nconst q = %s;\n"
for label, text, want in (("a tagged statement PostgreSQL refuses", "sql`%s`" % MYSQL, ("passed", [], True, 0)),
                          ("a $queryRaw one, with an interpolation", "db.$queryRaw`%s, x=${y}`" % MYSQL, ("passed", [], True, 0)),
                          ("not a plain string: it may be prose", "'%s'" % MYSQL, ("passed", [], False, 0)),
                          ("a tagged one after a line comment", "sql`-- users\n%s`" % MYSQL, ("passed", [], True, 0)),
                          ("a tagged one after a comment", "sql`/* users */ %s`" % MYSQL, ("passed", [], True, 0)),
                          ("a tagged EXPLAIN", "sql`EXPLAIN SELECT * FROM t LIMIT 1, 2`", ("passed", [], True, 0)),
                          ("a tagged REPLACE", "sql`REPLACE INTO t VALUES (1)`", ("passed", [], True, 0)),
                          ("a tagged UPSERT", "sql`UPSERT INTO t VALUES (1)`", ("passed", [], True, 0)),
                          ("a tagged LOAD DATA", "sql`LOAD DATA INFILE 'x' INTO TABLE t`", ("passed", [], True, 0)),
                          ("not one in parentheses: it may be a subquery", "sql`(SELECT id FROM u) AS s ON s.id = t.id`", ("passed", [], False, 1)),
                          ("not an assignment to a column named comment", "sql`comment = ${a} WHERE id = ${b}`", ("passed", [], False, 1)),
                          ("not a column named start", "sql`start timestamptz NOT NULL`", ("passed", [], False, 1)),
                          ("not a tagged fragment", "sql`WHERE a = ${b}`", ("passed", [], False, 1)),
                          ("not a fragment after a comment", "sql`/* mine */ WHERE a = ${b}`", ("passed", [], False, 1)),
                          ("not a subquery's value", "sql`(SELECT count(*) FROM u)::int AS n`", ("passed", [], False, 1)),
                          ("not a call", "sql`replace(${a}, 'x', 'y') AS b`", ("passed", [], False, 1)),
                          ("not a column's order", "sql`comment DESC`", ("passed", [], False, 1))):
    for number in (9, 12):
        got = pushed({"db/a.ts": TAGGED % text}, dict(code_rule([".ts"], TABLES["report"]["node"]), engine=number))
        check("unread, engine %d: %s" % (number, label), got == want, got)
got = pushed({"db/a.ts": "const q = sql`-- users\n%s`;\n" % MYSQL}, code_rule([".ts"], TABLES["report"]["node"]))
check("unread: a file whose only SQL is a tagged statement after a comment", got == ("passed", [], True, 0), got)
got = pushed({"db/a.ts": "const q = sql<T>`-- users\nCREATE TABLE t (a int)`;\n"}, code_rule([".ts"], TABLES["report"]["node"]))
check("code strings: a tagged statement after a comment is read, alone in its file", got[:3] == ("failed", [("db/a.ts", 2)], False), got)
for label, tag, at in (("a tag and its template on two lines", "sql<T>\n  ", 3),
                       ("a type argument of 400 characters", "sql<{ %s }>" % " ".join("col%d: string;" % i for i in range(28)), 2)):
    got = pushed({"db/a.ts": "const q = %s`-- users\nCREATE TABLE t (a int)`;\n" % tag}, code_rule([".ts"], TABLES["report"]["node"]))
    check("code strings: %s, alone in its file" % label, got[:3] == ("failed", [("db/a.ts", at)], False), got)

# a statement with no location of its own ends where the next one of its function body starts
DROPS_SQL = "CREATE FUNCTION f() RETURNS void LANGUAGE sql AS $$\nDROP TABLE x;\nDROP TABLE %s;\n$$;\n"
out, by = results(repo(dict(DB, **{"db/a.sql": DROPS_SQL % "y"}), {"db/a.sql": DROPS_SQL % "y2"}), [pattern(sql(N("DropStmt")), "r")], lines=True)
r = by.get("r", {})
check("quoted body lines: an untouched statement before the changed one is an older finding",
      lines(r) == [("db/a.sql", 3)] and r.get("older_count") == 1, out)
SECDEF_SQL = DROPS_SQL.replace("LANGUAGE sql", "LANGUAGE sql SECURITY DEFINER")
NESTED_SQL = "CREATE FUNCTION g() RETURNS void LANGUAGE sql AS $g$\n" + SECDEF_SQL + "$g$;\n"
for label, text, at in (("a function", SECDEF_SQL, [1]), ("a function and the one in its body", NESTED_SQL, [1, 2])):
    out, by = results(repo(dict(DB, **{"db/a.sql": text % "y"}), {"db/a.sql": text % "y2"}), [pattern(SECDEF, "r")], lines=True)
    r = by.get("r", {})
    check("quoted body lines: %s, whose body the push edits, are the push's own findings" % label,
          lines(r) == [("db/a.sql", n) for n in at] and r.get("older_count") == 0, out)

BAD_PLPGSQL = plpgsql_fn("v int", "missing := 1; EXECUTE 'x';", "bad")
BAD_SQL = "CREATE FUNCTION bad() RETURNS int LANGUAGE sql AS $$ SELEC 1 $$;\n"
for label, bad in (("PL/pgSQL", BAD_PLPGSQL), ("SQL", BAD_SQL), ("nested", "DO $$ BEGIN\n%s\nEND $$;\n" % BAD_SQL.replace("$$", "$f$"))):
    got = pushed({"db/bad.sql": bad, "db/ok.sql": "SELECT 1;\n"}, DYNAMIC)
    check("body: a %s body the parser refuses is noted unparsed, its file not checked" % label, got == ("passed", [], True, 1), got)
    got = pushed({"db/bad.sql": "CREATE TABLE t (a int);\n" + bad}, TABLES)
    check("body: a finding beside a refused %s body stands, noted unparsed" % label,
          got == ("failed", [("db/bad.sql", 1)], True, 0), got)
got = pushed({"db/two.sql": plpgsql_fn("a int[]", "a[1] := nextval('s');") + BAD_PLPGSQL}, NEXTVAL)
check("body: a readable body beside a refused one keeps its finding, noted unparsed", got == ("failed", [("db/two.sql", 4)], True, 0), got)
got = pushed({"db/acct.sql": "CREATE TABLE acct (a int);\n"}, NO_RLS, dict(DB, **{"db/bad.sql": BAD_SQL}))
check("body: a refused body a join over the folder meets is noted, the finding stands", got == ("failed", [("db/acct.sql", 1)], True, 0), got)
OPAQUE = "CREATE FUNCTION p() RETURNS int LANGUAGE plpython3u AS $$ return ]] $$;\nCREATE FUNCTION c() RETURNS int LANGUAGE c AS 'lib', 'c';\n"
got = pushed({"db/o.sql": OPAQUE}, TABLES)
check("body: one in another language is opaque: no note, its file checked", got == ("passed", [], False, 1), got)

# the same of the text of PL/pgSQL's EXECUTE, which a rule of engine 12 reads
FN = "EXECUTE 'CREATE FUNCTION g() RETURNS bigint LANGUAGE sql AS $f$\n%s $f$';"
for label, statement, want in (
        ("a function it creates is read, on its own line", FN % "SELECT nextval(''s'')", ("failed", [("db/f.sql", 5)], False, 1)),
        ("a refused body of a function it creates is noted unparsed, its file not checked", FN % "SELEC 1", ("passed", [], True, 0)),
        ("a text the parser refuses is noted unparsed, its file not checked", "EXECUTE 'SELECT 1 ORDER BY 1 ' || t;", ("passed", [], True, 0)),
        ("SQL in a CASE is noted unparsed", "EXECUTE CASE WHEN t = '' THEN 'SELECT nextval(''s'')' ELSE t END;", ("passed", [], True, 0)),
        ("concat() is read", "EXECUTE concat('SELECT ', 'nextval(''s'')');", ("failed", [("db/f.sql", 4)], False, 1)),
        ("a text without blanks is read", "EXECUTE 'SELECT/**/nextval(''s'')';", ("failed", [("db/f.sql", 4)], False, 1)),
        ("FOR ... IN EXECUTE is read", "FOR t IN EXECUTE 'SELECT nextval(''s'')' LOOP NULL; END LOOP;", ("failed", [("db/f.sql", 4)], False, 1)),
        ("a cursor OPEN FOR EXECUTE is read", "OPEN c FOR EXECUTE 'SELECT nextval(''s'')';", ("failed", [("db/f.sql", 4)], False, 1)),
        ("SQL after a comment in another function is noted unparsed", "EXECUTE replace('-- c\nDO $x$ BEGIN PERFORM nextval(1); END $x$', 'x', t);",
         ("passed", [], True, 0)),
        ("a first word alone in a CASE is noted unparsed", "EXECUTE CASE WHEN t = '' THEN 'TRUNCATE ' ELSE 'ANALYZE ' END || quote_ident(t);", ("passed", [], True, 0)),
        ("words joined by another function are noted unparsed", "EXECUTE concat_ws(' ', 'SELECT', 'nextval(1)');", ("passed", [], True, 0)),
        ("a call in a CASE is noted unparsed", "EXECUTE 'SELECT ' || CASE WHEN t = '' THEN 'nextval(1)' ELSE '1' END;", ("passed", [], True, 0)),
        ("SQL after a block comment in another function is noted unparsed", "EXECUTE replace('/* c */ SELECT nextval(1)', 'x', t);", ("passed", [], True, 0)),
        ("SQL that NULLIF returns is noted unparsed", "EXECUTE NULLIF('SELECT nextval(1)', t);", ("passed", [], True, 0)),
        ("words a CASE compares in a list are no SQL", "EXECUTE 'SELECT nextval(1), ' || CASE WHEN t IN ('INSERT', 'UPDATE') THEN 'a' ELSE 'b' END;",
         ("failed", [("db/f.sql", 4)], False, 1)),
        ("words a CASE compares in an array are no SQL", "EXECUTE 'SELECT nextval(1), ' || CASE WHEN t = ANY (ARRAY['INSERT', 'UPDATE']) THEN 'a' ELSE 'b' END;",
         ("failed", [("db/f.sql", 4)], False, 1)),
        ("a JSON key is no SQL", "EXECUTE format('SELECT nextval(1) FROM %I', t::json->>'table');", ("failed", [("db/f.sql", 4)], False, 1)),
        ("a long name beside a dollar quote is read", "EXECUTE format('CREATE FUNCTION f() RETURNS int LANGUAGE sql AS $fn$SELECT nextval(1) AS " + "n" * 30
         + "_%s_%s_%s$fn$', t, t, t);", ("failed", [("db/f.sql", 4)], False, 1)),
        ("a word a CASE compares is no SQL", "EXECUTE 'SELECT nextval(1), ' || CASE t WHEN 'DELETE' THEN 'a' ELSE 'b' END;",
         ("failed", [("db/f.sql", 4)], False, 1)),
        ("a word compared in a CASE is no SQL", "EXECUTE 'SELECT nextval(1), ' || CASE WHEN t = 'DELETE' THEN 'a' ELSE 'b' END;",
         ("failed", [("db/f.sql", 4)], False, 1)),
        ("a number joined is read", "EXECUTE 'SELECT nextval(1) LIMIT ' || 10;", ("failed", [("db/f.sql", 4)], False, 1)),
        ("a variable and a semicolon are opaque", "EXECUTE t || ';';", ("passed", [], False, 1)),
        ("two variables joined are opaque", "EXECUTE t || ' ' || t;", ("passed", [], False, 1)),
        ("a variable's text is opaque, its file checked", "EXECUTE t;", ("passed", [], False, 1))):
    got = pushed({"db/f.sql": plpgsql_fn("t text; c refcursor", statement)}, NEXTVAL_12)
    check("engine 12, EXECUTE: " + label, got == want, got)
got = pushed({"db/f.sql": plpgsql_fn("t text", FN % "SELEC 1")}, NEXTVAL)
check("engine 9, EXECUTE: its text is not read, nor noted", got == ("passed", [], False, 1), got)
got = pushed({"db/f.sql": plpgsql_fn("t text", "RETURN QUERY EXECUTE 'SELECT nextval(''s'')';").replace("void", "SETOF bigint")}, NEXTVAL_12)
check("engine 12, EXECUTE: RETURN QUERY EXECUTE is read", got == ("failed", [("db/f.sql", 4)], False, 1), got)
SECURED = dict(sql(N("CreateStmt", also=[{"match": ENABLES["match"], "scope": "folder", "same": [[["relation", "relname"]] * 2]}])), engine=12)
got = pushed({"db/acct.sql": "CREATE TABLE acct (a int);\n"}, SECURED,
             dict(DB, **{"db/2.sql": plpgsql_fn("t text", "EXECUTE 'ALTER TABLE acct ENABLE ROW LEVEL SECURITY ' || t;")}))
check("engine 12, EXECUTE: a refused text a join over the folder meets is noted, nothing is checked", got == ("passed", [], True, 0), got)
got = pushed({"db/1.sql": ADD, "db/2.sql": VAL}, NEVER, dict(DB, **{"db/old.sql": plpgsql_fn("t text", "EXECUTE 'SELECT 1 ORDER BY 1 ' || t;")}))
check("engine 12, EXECUTE: a refused text of the folder hides nothing from an unless: the push is checked", got == ("passed", [], False, 2), got)
NAMED = "EXECUTE format('CREATE INDEX idx_order_items_%s_%s_customer_id_created_at_key ON t (a)', t, t);"
NAMED_LONG = NAMED.replace("idx_order_items_", "idx_customer_order_items_archive_")
for test, NAMED in (({"prefix": "idx_order_items_"}, NAMED), ({"suffix": "_created_at_key"}, NAMED), ({"prefix": "idx_customer_order_items_archive_"}, NAMED_LONG)):
    for name, want in ((test, "failed"), ({"not": test}, "passed")):
        got = pushed({"db/f.sql": plpgsql_fn("t text", NAMED)}, dict(sql(N("IndexStmt", fields=[F(["idxname"], name=name)])), engine=12))
        check("engine 12, EXECUTE: a long name keeps its known start and end: %s" % name, got[0] == want, got)
USERS = dict(sql(N("RangeVar", fields=[F(["relname"], **{"in": ["users"]})])), engine=12)
JOINED = " NATURAL JOIN users NATURAL JOIN customer_addresses NATURAL JOIN audit_log_ab "
for label, text in (("a quoted alias with parentheses", 'CREATE VIEW v AS SELECT a AS "Total (EUR)" FROM orders_%s' + JOINED + 'WHERE "Region" = 1'),
                    ("a lone quote in a string", """SELECT ''5" pipe'' FROM %s AS a""" + JOINED + 'NATURAL JOIN "z"'),
                    ("a lone quote in an escape string", """SELECT E''5\\''" pipe'' FROM %s AS a""" + JOINED + 'NATURAL JOIN "z"'),
                    ("a lone quote in a comment", """SELECT /* 5" */ 1 FROM %s AS a""" + JOINED + 'NATURAL JOIN "z"'),
                    ("a lone quote in a line comment", """SELECT 1 -- 5"\n FROM %s AS a""" + JOINED + 'NATURAL JOIN "z"')):
    got = pushed({"db/f.sql": plpgsql_fn("t text", "EXECUTE format('" + text + "', t);")}, USERS)
    check("engine 12, EXECUTE: nothing between two names is lost: " + label, got == ("failed", [("db/f.sql", 4)], False, 1), got)
for label, text in (("a dollar string", 'SELECT $$5"$$ FROM %s AS a' + JOINED + 'NATURAL JOIN "z"'),
                    ("a nested comment", 'SELECT /* a /* b */ 5" */ 1 FROM %s AS a' + JOINED + 'NATURAL JOIN "z"')):
    got = pushed({"db/f.sql": plpgsql_fn("t text", "EXECUTE format('" + text + "', t);").replace("$$", "$b$").replace("$b$5\"$b$", "$$5\"$$")}, USERS)
    check("engine 12, EXECUTE: a lone quote in " + label + " never passes unread SQL", got == ("passed", [], True, 0) or got[0] == "failed", got)
UNREAD_LACKS = dict(sql(N("CreateStmt", unless=[{"match": N("CreateFunctionStmt", lacks=[{"match": NEXTVAL["report"]["node"]}]), "scope": "folder",
                                                 "same": [[["relation", "relname"], ["funcname", "String", "sval"]]]}])), engine=12)
got = pushed({"db/a.sql": "CREATE TABLE f (a int);\n"}, UNREAD_LACKS,
             dict(DB, **{"db/old.sql": plpgsql_fn("t text", "EXECUTE 'SELECT nextval(1) ORDER BY 1 ' || t;")}))
check("engine 12, EXECUTE: a refused text of the folder may hide what an unless lacks: nothing is checked", got == ("passed", [], True, 0), got)
got = pushed({"db/bad.sql": ADD + VAL + BAD_SQL}, dict(TOGETHER))
check("engine 12: a finding beside a refused body stands, noted unparsed", got == ("failed", [("db/bad.sql", 1)], True, 0), got)
got = pushed({"db/f.sql": plpgsql_fn("v users%ROWTYPE", "v.name := 'a'; EXECUTE 'SELECT nextval(''s'')';")}, NEXTVAL_12)
check("engine 12: EXECUTE is read in a body with a %ROWTYPE field", got == ("failed", [("db/f.sql", 4)], False, 1), got)

# DR-0484.D1: the shared SQL process's findings are split on the push's changed lines, before the cap, SQL inside
# another language's strings included (lines are the host file's)
OLD_PY = 'def f(cursor):\n    cursor.execute("select * from users")\n'
top = repo({"db/package.json": "{}", "db/r.py": OLD_PY, "db/m.sql": "select * from users;\n"},
           {"db/r.py": OLD_PY + 'def g(cursor):\n    cursor.execute("select a from users")\n',
            "db/m.sql": "select * from users;\nselect b from users;\n"})
out, by = results(top, [pattern(code_rule([".py"]), "pysplit"), pattern(code_rule([".sql"]), "sqlsplit")], lines=True)
py, sq = by.get("pysplit", {}), by.get("sqlsplit", {})
check("pack-checks.py splits the shared SQL process's findings on changed lines, SQL in a Python string included",
      out.get("changed_lines") is True and lines(py) == [("db/r.py", 4)] and py.get("finding_count") == 1
      and [(f["file"], f["line"]) for f in py.get("older", [])] == [("db/r.py", 2)] and py.get("older_count") == 1
      and lines(sq) == [("db/m.sql", 2)] and sq.get("older_count") == 1, out)
moved = {"db/package.json": "{}", "db/dist/m.sql": "select * from users;\n", "db/old/n.sql": "select * from users;\n"}
top_moved = repo(moved, {"db/m.sql": moved["db/dist/m.sql"], "db/n.sql": moved["db/old/n.sql"] + "select 1;\n"},
                 gone=("db/dist/m.sql", "db/old/n.sql"))
out, by = results(top_moved, [pattern(code_rule([".sql"]), "sqlmoved")], lines=True)
sq = by.get("sqlmoved", {})
check("pack-checks.py: an SQL file moved from an ignored folder is all changed, from a covered one its findings are older",
      lines(sq) == [("db/m.sql", 1)] and [(f["file"], f["line"]) for f in sq.get("older", [])] == [("db/n.sql", 1)], out)
out, by = results(top, [pattern(code_rule([".py"]), "pysplit")])
check("pack-checks.py: without lines asked, the shared SQL process's findings are not split",
      "changed_lines" not in out and lines(by.get("pysplit", {})) == [("db/r.py", 2), ("db/r.py", 4)]
      and "older" not in by.get("pysplit", {}), out)

# a finding spans its node: an edit inside a multi-line statement counts it as changed, an edit beside a column does not
MULTI = 'def h(cursor):\n    cursor.execute("""\nselect *\nfrom t\nwhere a = 1\n""")\n'
OLD_TABLES = "".join("CREATE TABLE t%d (a int);\n" % i for i in range(25))
top = repo({"db/package.json": "{}", "db/s.py": MULTI, "db/c.sql": "CREATE TABLE t1 (\n  a int,\n  b timetz,\n  c int\n);\n",
            "db/many.sql": OLD_TABLES},
           {"db/s.py": MULTI.replace("a = 1", "a = 2"), "db/c.sql": "CREATE TABLE t1 (\n  a int,\n  b timetz,\n  c bigint\n);\n",
            "db/many.sql": OLD_TABLES + "CREATE TABLE t99 (a int);\n"})
out, by = results(top, [pattern(code_rule([".py"], node=N("SelectStmt")), "span"), pattern(TIMETZ, "column"),
                        pattern(sql(N("CreateStmt"), name={"prefix": "many"}), "many")], lines=True)
check("pack-checks.py: an edit on an inner line of a multi-line SQL statement in a Python string counts its finding as changed",
      lines(by.get("span", {})) == [("db/s.py", 3)] and by["span"].get("older_count") == 0, out)
check("pack-checks.py: an edit on another column leaves a column's SQL finding older",
      lines(by.get("column", {})) == [] and by.get("column", {}).get("older_count") == 1, out)
check("pack-checks.py: SQL findings are split before the 20-finding cap",
      lines(by.get("many", {})) == [("db/many.sql", 26)] and by["many"].get("older_count") == 25
      and len(by["many"].get("older", [])) == 20, out)

# the engine's span: a finding runs to its statement's last line (keyword-only lines included), not to trailing comments
SPANS = [
    ("SelectStmt", "s.sql", "SELECT a\n FROM t\n LIMIT 5\n FOR UPDATE;\n", [(1, 4)]),
    ("Constraint", "k.sql", "CREATE TABLE a (\n id int\n REFERENCES u(id)\n ON DELETE CASCADE\n);\n", [(3, 5)]),
    ("UpdateStmt", "f.sql", "CREATE FUNCTION f() RETURNS void LANGUAGE plpgsql AS $$\nBEGIN\n  UPDATE t\n   SET x = 1\n"
     "   WHERE y = 2;\n  PERFORM 1;\nEND\n$$;\n", [(3, 5)]),
    ("ColumnDef", "c.sql", "CREATE TABLE t (\n  a text,\n  -- c holds the owner\n\n  c int\n);\n", [(2, 2), (5, 6)]),
]
for node, name, text, want in SPANS:
    folder = os.path.realpath(tempfile.mkdtemp(dir=TMP))
    write(os.path.join(folder, name), text)
    p = engine(folder, sql(N(node)), [name])
    try:
        got = sorted((f["line"], f["endLine"]) for r in json.loads(p.stdout) for f in r["messages"])
    except (ValueError, KeyError, TypeError):
        got = None
    check("engine: a %s finding spans lines %s" % (node, " and ".join("%d to %d" % w for w in want)), got == want, (got, p.stdout, p.stderr))


# -- 7 new tables: the statements on a table the same file created before them, or proves empty (squawk's two new-table rules)
def new_tables(folder, files):
    p = subprocess.run(["node", ENGINE], cwd=folder, input=json.dumps({"new_tables": files, "folder": folder}),
                       capture_output=True, text=True, env=ENV, timeout=300)
    try:
        return {f: [a for a, *_ in spans] for f, spans in json.loads(p.stdout).items()}, p
    except (ValueError, TypeError, AttributeError):
        return None, p


# (file, text, the first lines of the statements on a new table, why)
NEW = [
    ("basic.sql", "CREATE TABLE t (id bigint, b bigint);\nCREATE INDEX i ON t (b);\nALTER TABLE t\n  ADD CONSTRAINT c CHECK (b > 0);\n"
     "CREATE INDEX j ON old (b);\nALTER TABLE ONLY t ADD CONSTRAINT d CHECK (b < 9);\nALTER TABLE IF EXISTS t VALIDATE CONSTRAINT c;\n",
     [2, 3, 6, 7], "an index and constraints on the table created above; another table's stays"),
    ("ifne.sql", "CREATE TABLE IF NOT EXISTS t (id bigint, b bigint);\nCREATE INDEX i ON t (b);\n"
     "ALTER TABLE t ADD CONSTRAINT c CHECK (b > 0);\n", [2, 3],
     "IF NOT EXISTS earlier in the file counts as new (bench: 15 false alarms to 1 true; a live table's is lost)"),
    ("ifne-later.sql", "CREATE INDEX i ON t (b);\nALTER TABLE t ADD CONSTRAINT c CHECK (b > 0);\n"
     "CREATE TABLE IF NOT EXISTS t (id bigint, b bigint);\n", [], "IF NOT EXISTS later in the file"),
    ("ifne-other.sql", "CREATE TABLE IF NOT EXISTS t (id bigint);\nCREATE INDEX i ON u (id);\n"
     "ALTER TABLE u ADD CONSTRAINT c CHECK (id > 0);\n", [], "IF NOT EXISTS of another table"),
    ("ifne-schema.sql", "CREATE TABLE IF NOT EXISTS app.t (id bigint);\nCREATE INDEX i ON t (id);\n"
     "CREATE INDEX j ON other.t (id);\nCREATE INDEX k ON app.t (id);\nCREATE TABLE IF NOT EXISTS u (id bigint);\n"
     "CREATE INDEX l ON app.u (id);\n", [4], "IF NOT EXISTS: another schema, or one on one side only, is not the same table"),
    ("ifne-quoted.sql", 'CREATE TABLE IF NOT EXISTS "Job" (id bigint);\nCREATE INDEX i ON "Job" (id);\nCREATE INDEX j ON Job (id);\n'
     'CREATE TABLE IF NOT EXISTS run (id bigint);\nCREATE INDEX k ON "RUN" (id);\nCREATE INDEX l ON RUN (id);\n', [2, 6],
     "IF NOT EXISTS: quoted names keep their case, unquoted ones fold to lower case"),
    ("ifne-again.sql", "CREATE TABLE t (id bigint);\nCREATE TABLE IF NOT EXISTS t (id bigint);\nCREATE INDEX i ON t (id);\n",
     [3], "IF NOT EXISTS after the file's own CREATE: still the new table"),
    ("after.sql", "CREATE INDEX i ON t (b);\nALTER TABLE t ADD CONSTRAINT c CHECK (b > 0);\nCREATE TABLE t (id bigint, b bigint);\n",
     [], "a table created after the statement"),
    ("dropped.sql", "DROP TABLE t;\nCREATE TABLE t (id bigint, b bigint);\nCREATE INDEX i ON t (b);\n"
     "DROP TABLE IF EXISTS u, t;\nCREATE INDEX j ON t (b);\n", [3], "dropped and recreated is new; dropped again is not"),
    ("renamed.sql", "CREATE TABLE t_new (id bigint, b bigint);\nALTER TABLE t_new RENAME TO t;\nCREATE INDEX i ON t (b);\n"
     "CREATE INDEX j ON t_new (b);\n", [3], "a new table renamed keeps being new under its new name only"),
    ("renamed-old.sql", "ALTER TABLE t RENAME TO t_old;\nCREATE TABLE t (id bigint, b bigint);\nCREATE INDEX i ON t_old (b);\n"
     "CREATE INDEX j ON t (b);\nCREATE TABLE u (id bigint);\nALTER TABLE big RENAME TO u;\nCREATE INDEX k ON u (id);\n",
     [4], "an old table renamed is not new, nor one renamed onto a new table's name"),
    ("schema.sql", "CREATE TABLE public.t (id bigint);\nCREATE INDEX i ON t (id);\nCREATE INDEX j ON public.t (id);\n"
     "CREATE TABLE u (id bigint);\nCREATE INDEX k ON public.u (id);\nCREATE INDEX l ON app.t (id);\n",
     [3], "schema-qualified on one side only is not the same table (search_path decides)"),
    ("search-path.sql", "CREATE TABLE t (id bigint);\nSET search_path TO other;\nCREATE INDEX i ON t (id);\n",
     [], "after SET search_path an unqualified name may be another table"),
    ("quoted.sql", 'CREATE TABLE "User" (id bigint);\nCREATE INDEX i ON "User" (id);\nCREATE INDEX j ON User_x (id);\n'
     'CREATE TABLE foo (id bigint);\nCREATE INDEX k ON "FOO" (id);\nCREATE INDEX l ON FOO (id);\nCREATE INDEX m ON "foo" (id);\n'
     'CREATE INDEX n ON "user" (id);\n', [2, 6, 7], "quoted names keep their case, unquoted ones fold to lower case"),
    ("temp.sql", "CREATE TEMP TABLE t (id bigint, b bigint);\nCREATE INDEX i ON t (b);\n", [2], "a temporary table is new"),
    ("ctas.sql", "CREATE TABLE t AS SELECT * FROM big;\nCREATE INDEX i ON t (b);\nCREATE TABLE IF NOT EXISTS u AS SELECT 1 AS b;\n"
     "CREATE INDEX j ON u (b);\nCREATE MATERIALIZED VIEW v AS SELECT 1 AS b;\nCREATE INDEX k ON v (b);\n",
     [2, 6, 4], "CREATE TABLE AS: new though filled (no live writer), with IF NOT EXISTS too, and a materialized view"),
    ("swapped-view.sql", "CREATE MATERIALIZED VIEW v AS SELECT 1 AS b;\nALTER MATERIALIZED VIEW v RENAME TO v2;\n"
     "ALTER MATERIALIZED VIEW big RENAME TO v;\nCREATE INDEX i ON v (b);\nCREATE INDEX j ON v2 (b);\n", [5],
     "a materialized view renamed keeps its newness, one renamed to its old name does not take it"),
    ("filled.sql", "CREATE TABLE t (id bigint, b bigint);\nINSERT INTO t SELECT id, b FROM big;\nCREATE INDEX i ON t (b);\n"
     "ALTER TABLE t ADD CONSTRAINT c FOREIGN KEY (b) REFERENCES big (id);\n", [3, 4],
     "filled by INSERT ... SELECT before the index: still new, no live writer"),
    ("parts.sql", "CREATE TABLE p (id bigint, b bigint) PARTITION BY RANGE (id);\n"
     "CREATE TABLE p1 PARTITION OF p FOR VALUES FROM (0) TO (10);\nCREATE INDEX i ON p (b);\nCREATE INDEX j ON p1 (b);\n"
     "CREATE TABLE p2 PARTITION OF oldp FOR VALUES FROM (10) TO (20);\nCREATE INDEX k ON oldp (b);\n"
     "ALTER TABLE p ATTACH PARTITION big FOR VALUES FROM (20) TO (30);\nCREATE INDEX l ON p (b);\n",
     [3, 4], "new partitions and parents are new; an old parent is not, nor a new one an old table is attached to"),
    ("one-line.sql", "CREATE TABLE t (id bigint); CREATE INDEX i ON t (id);\nCREATE INDEX j ON t (id); CREATE INDEX k ON big (id);\n"
     "ALTER TABLE big ADD CONSTRAINT c CHECK (id > 0); ALTER TABLE t ADD CONSTRAINT d CHECK (id > 0);\nCREATE INDEX l ON t (id);\n",
     [1, 4], "a line that also holds an index or a constraint on an old table is no span (Squawk's findings carry a line)"),
    *[("parent-%d.sql" % n, "CREATE TABLE p (id int);\n%s\nALTER TABLE p ADD UNIQUE (id);\n" % sql, want, why)
      for n, (sql, want, why) in enumerate([
          ("ALTER TABLE old INHERIT public.p;", [], "an old child, the parent spelled with its schema"),
          ("CREATE TABLE mid (id int); ALTER TABLE mid INHERIT p; ALTER TABLE old INHERIT mid;", [], "an old grandchild, the new link first"),
          ("CREATE TABLE mid () INHERITS (p); ALTER TABLE old INHERIT mid;", [], "an old grandchild, the link made by INHERITS"),
          ("CREATE TABLE mid (id int); ALTER TABLE mid INHERIT p; ALTER TABLE mid RENAME TO m2; ALTER TABLE old INHERIT public.m2;", [],
           "an old grandchild, the link renamed"),
          ("CREATE TABLE mid (id int); ALTER TABLE mid INHERIT p;", [2, 3], "only new children: still new"),
          ("CREATE TABLE q (id int); ALTER TABLE old INHERIT q;", [3], "another new table's old child"),
      ])],
    *[("ended-%d.sql" % n, "CREATE TABLE t (id int);\n%s\nALTER TABLE t ADD CONSTRAINT x UNIQUE (id);\n" % sql, want, why)
      for n, (sql, want, why) in enumerate([
          ("DROP TABLE public.t; ALTER TABLE public.big RENAME TO t;", [], "dropped under another spelling, an old table takes the name"),
          ("ALTER TABLE public.t RENAME TO gone; ALTER TABLE public.big RENAME TO t;", [], "renamed under another spelling, an old table takes the name"),
          ("ALTER TABLE public.t SET SCHEMA old; ALTER TABLE public.big RENAME TO t;", [], "moved to another schema, an old table takes the name"),
          ("ALTER TABLE big.t SET SCHEMA public;", [], "an old table of that name comes from another schema"),
          ("ALTER SCHEMA public RENAME TO gone; ALTER SCHEMA old RENAME TO public;", [], "two schemas renamed"),
          ("SELECT pg_catalog.set_config('search_path', 'old', false);", [], "search_path set by set_config"),
          ("SELECT set_config('Search_Path', 'old', false);", [], "search_path set by set_config, in another case"),
          ("SELECT set_config('lock_timeout', '5s', false);", [3], "set_config of another setting: still new"),
          ("DROP TABLE public.u; ALTER TABLE public.big RENAME TO v; ALTER TABLE w SET SCHEMA old;", [3], "other tables' names: still new"),
      ])],
    ("ended-schema.sql", "CREATE TABLE app.t (id int);\nALTER SCHEMA app RENAME TO gone;\nALTER SCHEMA old RENAME TO app;\n"
     "ALTER TABLE app.t ADD UNIQUE (id);\n", [], "two schemas renamed, the table qualified"),
    ("swap.sql", "CREATE TABLE t_new (id int);\nALTER TABLE t RENAME TO t_old;\nALTER TABLE t_new RENAME TO t;\n"
     "ALTER TABLE t ADD UNIQUE (id);\n", [4], "a new table that takes an old one's name: still new"),
    ("parts-deep.sql", "CREATE TABLE p (id int) PARTITION BY RANGE (id);\n"
     "CREATE TABLE mid PARTITION OF p DEFAULT PARTITION BY RANGE (id);\nALTER TABLE public.mid ATTACH PARTITION big DEFAULT;\n"
     "CREATE INDEX i ON p (id);\n", [], "an old table attached two levels down, the parent spelled with its schema"),
    # -- a table the file proves empty: PostgreSQL refuses ADD COLUMN ... NOT NULL with no value on a table with rows
    ("empty-after.sql", "ALTER TABLE t ADD COLUMN c TEXT NOT NULL;\nCREATE INDEX i ON t (c);\n"
     "ALTER TABLE t ADD CONSTRAINT k FOREIGN KEY (c) REFERENCES big (id);\nCREATE INDEX j ON big (id);\n", [1, 2, 3],
     "a NOT NULL column with no value proves the table empty; another table's index stays"),
    ("empty-same.sql", "ALTER TABLE t ADD CONSTRAINT k CHECK (b > 0), ADD COLUMN a int, ADD c timestamp(3) NOT NULL UNIQUE;\n", [1],
     "one ALTER of several subcommands, ADD without the word COLUMN"),
    ("empty-later-value.sql", "ALTER TABLE t ADD c int NOT NULL, ALTER c SET DEFAULT 5;\nCREATE INDEX i ON t (c);\n"
     "ALTER TABLE u ADD c int NOT NULL, ALTER c ADD GENERATED ALWAYS AS IDENTITY;\nCREATE INDEX j ON u (c);\n", [1, 2, 3, 4],
     "a default or an identity the same ALTER sets apart serves later rows only: refused on a full table too"),
    ("empty-names.sql", 'ALTER TABLE IF EXISTS ONLY app."Job" ADD COLUMN c uuid NOT NULL;\nCREATE INDEX i ON app."Job" (c);\n'
     'CREATE INDEX j ON app.Job (c);\nCREATE INDEX k ON "Job" (c);\nCREATE INDEX l ON other."Job" (c);\n', [1, 2],
     "IF EXISTS, quoted and schema-qualified names match as for a created table"),
    ("empty-before.sql", "CREATE INDEX i ON t (b);\nCREATE INDEX j ON big (b);\nALTER TABLE t ADD CONSTRAINT k CHECK (b > 0);\n"
     "ALTER TABLE t ADD COLUMN c int[] NOT NULL;\n", [1, 3, 4],
     "holds for the index and constraint just before the ALTER: nothing between them removes a row"),
    ("empty-emptied.sql", "CREATE INDEX i ON t (b);\nTRUNCATE t;\nALTER TABLE t ADD COLUMN c int NOT NULL;\nCREATE INDEX j ON t (c);\n"
     "CREATE INDEX k ON u (b);\nDELETE FROM u;\nALTER TABLE u ADD COLUMN c int NOT NULL;\nCREATE INDEX l ON u (c);\n", [3, 4, 7, 8],
     "TRUNCATE or DELETE before the ALTER: the statement before it met the rows, the one after the ALTER does not"),
    ("empty-insert-before.sql", "INSERT INTO t SELECT * FROM big;\nALTER TABLE t ADD COLUMN c int NOT NULL;\nCREATE INDEX i ON t (c);\n",
     [2, 3], "INSERT before the ALTER: it added no row, or the ALTER would be refused"),
    *[("empty-filled-%d.sql" % n, "ALTER TABLE t ADD COLUMN c int NOT NULL;\n%s;\nCREATE INDEX i ON t (c);\n" % fill, [1],
       "filled after the ALTER, an existing table has rows and live writers: " + fill)
      for n, fill in enumerate(["INSERT INTO t SELECT id FROM big", "COPY t FROM '/tmp/t.csv'",
                                "WITH x AS (INSERT INTO t SELECT id FROM big RETURNING c) SELECT * FROM x",
                                "DO $$ BEGIN INSERT INTO t SELECT id FROM big; END $$", "SELECT fill_t()", "CALL fill_t()"])],
    ("empty-rollback.sql", "BEGIN;\nDELETE FROM t;\nALTER TABLE t ADD COLUMN c int NOT NULL;\nROLLBACK;\nCREATE INDEX i ON t (b);\n",
     [3], "ROLLBACK brings the deleted rows back"),
    ("empty-schema-only.sql", 'ALTER TABLE t ADD COLUMN c int NOT NULL;\nCREATE TYPE e AS ENUM (\'a\');\nCREATE TABLE n (id int);\n'
     "DROP INDEX old_i;\nCREATE INDEX i ON n (id);\nCREATE INDEX j ON t (c);\n", [1, 5, 6],
     "statements that only change the schema add no row"),
    ("empty-dropped.sql", "ALTER TABLE t ADD COLUMN c int NOT NULL;\nDROP TABLE t;\nALTER TABLE big RENAME TO t;\nCREATE INDEX i ON t (b);\n",
     [1], "another table takes the name after the ALTER"),
    ("empty-renamed.sql", "ALTER TABLE t ADD COLUMN c int NOT NULL;\nALTER TABLE t RENAME TO u;\nCREATE INDEX i ON u (c);\n"
     "INSERT INTO u VALUES (1);\nCREATE INDEX j ON u (c);\n", [1, 3], "renamed it stays empty, until a row is added"),
    ("empty-renamed-before.sql", "CREATE INDEX i ON t (b);\nALTER TABLE t RENAME TO t_old;\nALTER TABLE t_new RENAME TO t;\n"
     "ALTER TABLE t ADD COLUMN c int NOT NULL;\n", [4], "the name was another table's before the ALTER"),
    *[("empty-down-%d.sql" % n, "%s\nALTER TABLE t ADD COLUMN c int NOT NULL;\nDROP INDEX i;\n%s\nCREATE INDEX i ON t (b);\n" % (up, down), [],
       "what follows runs later, on a table that has rows by then: " + " ".join(down.split()))
      for n, (up, down) in enumerate([("-- +goose Up", "-- +goose Down"), ("-- migrate:up", "-- migrate:down"),
                                      ("-- Up Migration", "-- Down Migration"),
                                      ("-- tern", "---- create above / drop below ----"),
                                      ("-- // add c", "-- //@UNDO"), ("-- !Ups", "-- !Downs"), ("-- up", "-- rollback"),
                                      ("/* Up */", "/* Down */"), ("/*\n * Up\n */", "/*\n * Down\n */"),
                                      ("-- +migrate Up", "-- +migrate Down"), ("-- atlas:txtar", "-- down.sql --"),
                                      ("-- Deploy app:t to pg", "-- Revert app:t from pg"), ("-- upgrade", "-- downgrade"),
                                      ("-- forward", "SELECT 1; -- backwards"), ("-- apply", "-- To roll back:"),
                                      ("--liquibase formatted sql", "--rollback DROP INDEX i;"),
                                      ("--changeset a:1", "--changeset a:2")])],
    ("empty-undo.sql", "CREATE INDEX i ON t (b);\nALTER TABLE t DROP COLUMN c;\n\n-- //@UNDO\n"
     "ALTER TABLE t ADD COLUMN c text NOT NULL;\nDROP INDEX i;\n", [],
     "the way back of a dropped column says nothing of the rows on the way up"),
    ("empty-down-column.sql", "ALTER TABLE t ADD COLUMN c int NOT NULL;\nCREATE INDEX i ON t (down, undo);\n", [1, 2],
     "a column named as a marker is no marker"),
    ("empty-schema-swap.sql", "ALTER TABLE app.t ADD COLUMN c int NOT NULL;\nALTER SCHEMA app RENAME TO app_old;\n"
     "ALTER SCHEMA app_new RENAME TO app;\nCREATE INDEX i ON app.t (b);\n", [1], "a renamed schema brings another table under the name"),
    ("empty-swap.sql", "ALTER TABLE t ADD COLUMN c int NOT NULL;\nALTER TABLE public.t RENAME TO t_old;\n"
     "ALTER TABLE public.big RENAME TO t;\nCREATE INDEX i ON t (b);\n", [1],
     "another table renamed to the name, schema-qualified on one side only"),
    *[("empty-other-%d.sql" % n, "ALTER TABLE %s ADD COLUMN c int NOT NULL;\n%s;\nCREATE INDEX i ON t (b);\n" % (table, sql), [1],
       "the name may be another table's after: " + sql)
      for n, (table, sql) in enumerate([
          ("t", "ALTER INDEX t RENAME TO t_old; ALTER INDEX big RENAME TO t"),
          ("t", "DROP TABLE public.t"), ("t", "ALTER TABLE public.t RENAME TO t_old"), ("t", "DROP SCHEMA app CASCADE")])],
    ("empty-column-renamed.sql", "ALTER TABLE t ADD COLUMN c int NOT NULL;\nALTER TABLE t RENAME COLUMN c TO d;\n"
     "CREATE INDEX i ON t (d);\n", [1, 3], "renaming a column keeps the proof"),
    ("empty-created.sql", "CREATE TABLE t (b int);\nALTER TABLE t ADD COLUMN c int NOT NULL;\nINSERT INTO t VALUES (1, 1);\n"
     "CREATE INDEX i ON t (b);\n", [2, 4], "a table the file created stays new after an INSERT, proof or not"),
    ("empty-path.sql", "CREATE INDEX i ON t (b);\nSET search_path TO app;\nALTER TABLE t ADD COLUMN c int NOT NULL;\n"
     "SET search_path TO other;\nCREATE INDEX j ON t (b);\n", [3], "SET search_path on either side may name another table"),
    ("empty-attach.sql", "ALTER TABLE t ADD COLUMN c int NOT NULL;\nALTER TABLE t ATTACH PARTITION big FOR VALUES FROM (0) TO (9);\n"
     "CREATE INDEX i ON t (c);\n", [1], "a full partition attached after the ALTER brings rows"),
    ("empty-attach-new.sql", "CREATE TABLE p AS SELECT * FROM big;\nALTER TABLE t ADD COLUMN c int NOT NULL;\n"
     "ALTER TABLE t ATTACH PARTITION p FOR VALUES FROM (0) TO (9);\nCREATE INDEX i ON t (c);\n", [2],
     "a partition the file created and filled brings rows too"),
    ("empty-detach.sql", "CREATE INDEX i ON t (b);\nALTER TABLE t DETACH PARTITION big;\nALTER TABLE t ADD COLUMN c int NOT NULL;\n",
     [3], "a full partition detached before the ALTER had rows"),
    ("empty-inherit.sql", "ALTER TABLE t ADD COLUMN c int NOT NULL;\nALTER TABLE big INHERIT t;\nALTER TABLE t ADD CONSTRAINT k CHECK (c > 0);\n"
     "ALTER TABLE u ADD CONSTRAINT k CHECK (b > 0);\nALTER TABLE big NO INHERIT u;\nALTER TABLE u ADD COLUMN c int NOT NULL;\n",
     [1, 6], "a full child table, inheriting after the ALTER or until it, is scanned with its parent"),
    *[("empty-not-%d.sql" % n, "ALTER TABLE t ADD COLUMN %s;\nCREATE INDEX i ON t (b);\n" % column, [], "no proof: " + why)
      for n, (column, why) in enumerate([
          ("c int", "the column may be null"), ("c int NULL", "the column is nullable"),
          ("c int NOT NULL DEFAULT 0", "DEFAULT gives the value"), ("c int DEFAULT 0 NOT NULL", "DEFAULT before NOT NULL"),
          ("c int GENERATED ALWAYS AS (b * 2) STORED NOT NULL", "a generated column has its value"),
          ("c int NOT NULL GENERATED BY DEFAULT AS IDENTITY", "an identity column has its value"),
          ("c serial NOT NULL", "serial has a sequence"), ("c BIGSERIAL NOT NULL", "bigserial has a sequence"),
          ("c serial4 NOT NULL", "serial4 has a sequence"), ("c email NOT NULL", "a type of the project may be a domain with a default"),
          ('c app."Status" NOT NULL', "a qualified type may be a domain with a default"),
          ("c app.text NOT NULL", "a project's type named as a built-in one"),
          ("IF NOT EXISTS c int NOT NULL", "IF NOT EXISTS adds nothing when the column is there"),
          ("c int NOT NULL NO INHERIT", "NO INHERIT says nothing of the rows of a child table"),
      ])],
    ("empty-set-not-null.sql", "ALTER TABLE t ALTER COLUMN b SET NOT NULL;\nCREATE INDEX i ON t (b);\n", [],
     "SET NOT NULL on a column that is there passes on a full table"),
]
folder = os.path.realpath(tempfile.mkdtemp(dir=TMP))
for name, text, _, _ in NEW:
    write(os.path.join(folder, name), text)
write(os.path.join(folder, "strings.ts"), "const a = sql`CREATE TABLE t (id bigint)`;\nconst b = sql`CREATE INDEX i ON t (id)`;\n")
write(os.path.join(folder, "broken.sql"), "CREATE TABLE :SCHEMA.t (id bigint);\nCREATE INDEX i ON :SCHEMA.t (id);\n")
got, p = new_tables(folder, [n for n, _, _, _ in NEW] + ["strings.ts", "broken.sql", "../outside.sql", "missing.sql"])
for name, _, want, why in NEW:
    check("new tables: %s: %s" % (name, why), got is not None and got.get(name, []) == want, (got and got.get(name), p.stderr))
check("new tables: a code file's SQL strings each stand alone (only .sql files are read)", got is not None and "strings.ts" not in got,
      got)
check("new tables: a file the parser cannot read, outside the folder or missing has no span",
      got is not None and not any(k in got for k in ("broken.sql", "../outside.sql", "missing.sql")), got)
p = subprocess.run(["node", ENGINE], cwd=folder, input=json.dumps({"new_tables": ["basic.sql"], "folder": folder}),
                   capture_output=True, text=True, env=ENV, timeout=300)
check("new tables: a statement's span runs to its last line", json.loads(p.stdout or "{}").get("basic.sql", [None, None])[1] == [3, 4],
      p.stdout)

OLDER = [
    ("CREATE TABLE IF NOT EXISTS t (id int);\nCREATE INDEX i ON t (id);\n", [[2, 2, "exists"]], "IF NOT EXISTS"),
    ("CREATE TABLE IF NOT EXISTS t AS SELECT 1 AS id;\nCREATE INDEX i ON t (id);\n", [[2, 2, "exists"]], "IF NOT EXISTS ... AS SELECT"),
    ("CREATE TABLE t (id int);\nCREATE TABLE IF NOT EXISTS t (id int);\nCREATE INDEX i ON t (id);\n", [[3, 3]],
     "IF NOT EXISTS after the file's own CREATE is the new table"),
    ("CREATE TABLE IF NOT EXISTS t (id int);\nALTER TABLE t RENAME TO u;\nCREATE INDEX i ON u (id);\n", [[3, 3, "exists"]], "renamed"),
    ("CREATE TABLE IF NOT EXISTS t (id int);\nCREATE TABLE n (id int);\nCREATE INDEX i ON n (id); CREATE INDEX j ON t (id);\nCREATE INDEX k ON n (id);\n",
     [[4, 4], [3, 3, "exists"], [3, 3, "exists"]], "a line shared with a new table's statement"),
    ("CREATE TABLE IF NOT EXISTS c (id int);\nCREATE TABLE p (id int);\nALTER TABLE c INHERIT p;\nALTER TABLE p ADD UNIQUE (id);\n",
     [[3, 3, "exists"], [4, 4, "exists"]], "a new parent it inherits"),
]
for n, (text, _, _) in enumerate(OLDER):
    write(os.path.join(folder, "older-%d.sql" % n), text)
p = subprocess.run(["node", ENGINE], cwd=folder, input=json.dumps({"new_tables": ["older-%d.sql" % n for n in range(len(OLDER))],
                                                                   "folder": folder}), capture_output=True, text=True, env=ENV, timeout=300)
got = json.loads(p.stdout or "{}")
for n, (_, want, why) in enumerate(OLDER):
    check("new tables: one that may have existed is told apart: %s" % why, got.get("older-%d.sql" % n) == want, got.get("older-%d.sql" % n))


# -- 8 partitioned tables: CREATE INDEX ... ON ONLY, and on a parent the project's .sql files prove partitioned
def parent_spans(files, asked=None, limits=None, seconds=60):
    """The answer for `asked` (all of `files` by default), a project of `files` {name: text} in the folder p of a checkout."""
    top = os.path.realpath(tempfile.mkdtemp(dir=TMP))
    for name, text in files.items():
        write(os.path.join(top, name), text)
    given = {"new_tables": asked or list(files), "folder": top, "project": os.path.join(top, "p"), "seconds": seconds}
    p = subprocess.run(["node", ENGINE], cwd=top, input=json.dumps(given), capture_output=True, text=True,
                       env=dict(ENV, **(limits or {})), timeout=300)
    return json.loads(p.stdout.splitlines()[-1]) if p.returncode == 0 and p.stdout.strip() else p.stderr


IDX = "CREATE INDEX i ON t (b);\n"
PARENT = "CREATE TABLE t (id bigint, b bigint) PARTITION BY RANGE (id);\n"
FK = "ALTER TABLE t ADD CONSTRAINT k FOREIGN KEY (b) REFERENCES u (id);\n"
VALID = "ALTER TABLE t1 VALIDATE CONSTRAINT k;\n"
for why, files, want in [
    ("ON ONLY, with nothing else known", {"p/i.sql": "CREATE INDEX i ON ONLY t (b);\n"}, [[1, 1, "index"]]),
    ("no proof: the alert stays", {"p/i.sql": IDX}, []),
    ("a comment or a name proves nothing", {"p/i.sql": "-- t is partitioned by RANGE (id)\nCREATE INDEX i ON t_partitioned (b);\n"}, []),
    ("PARTITION BY in another migration", {"p/i.sql": IDX, "p/db/a.sql": PARENT}, [[1, 1, "index"]]),
    ("a partition of it in another migration", {"p/i.sql": IDX, "p/a.sql": "CREATE TABLE t1 PARTITION OF t DEFAULT;\n"}, [[1, 1, "index"]]),
    ("ATTACH PARTITION in another migration", {"p/i.sql": IDX, "p/a.sql": "ALTER TABLE t ATTACH PARTITION t1 DEFAULT;\n"},
     [[1, 1, "index"]]),
    ("an index attached to an index says nothing of a table", {"p/i.sql": IDX, "p/a.sql": "ALTER INDEX t ATTACH PARTITION t1;\n"}, []),
    ("ATTACH PARTITION later in the file", {"p/i.sql": IDX + "ALTER TABLE t ATTACH PARTITION t1 DEFAULT;\n"}, [[1, 1, "index"]]),
    ("a partition is no parent", {"p/i.sql": "CREATE INDEX i ON t1 (b);\n", "p/a.sql": PARENT + "CREATE TABLE t1 PARTITION OF t DEFAULT;\n"},
     []),
    ("a child by INHERITS makes no partitioned parent", {"p/i.sql": IDX, "p/a.sql": "CREATE TABLE t1 () INHERITS (t);\n"}, []),
    ("another project of the checkout", {"p/i.sql": IDX, "q/a.sql": PARENT}, []),
    ("another schema", {"p/i.sql": IDX, "p/a.sql": PARENT.replace(" t ", " app.t ")}, []),
    ("the same schema", {"p/i.sql": "CREATE INDEX i ON app.t (b);\n", "p/a.sql": PARENT.replace(" t ", " app.t ")}, [[1, 1, "index"]]),
    ("search_path set where it is created", {"p/i.sql": IDX, "p/a.sql": "SET search_path TO app;\n" + PARENT}, []),
    ("search_path set where it is indexed", {"p/i.sql": "SET search_path TO app;\n" + IDX, "p/a.sql": PARENT}, []),
    ("a plain table of that name too", {"p/i.sql": IDX, "p/a.sql": PARENT, "p/b.sql": "CREATE TABLE t (id bigint);\n"}, []),
    ("a plain table of that name by AS SELECT", {"p/i.sql": IDX, "p/a.sql": PARENT, "p/b.sql": "CREATE TABLE t AS SELECT 1 AS id;\n"}, []),
    ("another table renamed to that name", {"p/i.sql": IDX, "p/a.sql": PARENT, "p/b.sql": "ALTER TABLE u RENAME TO t;\n"}, []),
    ("a file the parser cannot read beside the proof", {"p/i.sql": IDX, "p/a.sql": PARENT, "p/b.sql": "SELECT :VAR.x FROM;;\n"},
     [[1, 1, "index"]]),
    ("a file the parser cannot read that names the table", {"p/i.sql": IDX, "p/a.sql": PARENT, "p/b.sql": "\\set x 1\nDROP TABLE t;\nCREATE TABLE t (b date);\n"}, []),
    ("a file too large to read", {"p/i.sql": IDX, "p/a.sql": PARENT, "p/b.sql": "-" * (5 * 1024 * 1024 + 1)}, []),
    ("a plain table of that name by SELECT INTO", {"p/i.sql": IDX, "p/a.sql": PARENT, "p/b.sql": "SELECT * INTO t FROM u;\n"}, []),
    ("a table of that name from another schema", {"p/i.sql": IDX, "p/a.sql": PARENT, "p/b.sql": "ALTER TABLE s.t SET SCHEMA public;\n"}, []),
    ("a plain table of that name, one of the two qualified", {"p/i.sql": IDX, "p/a.sql": PARENT, "p/b.sql": "CREATE TABLE public.t (id bigint);\n"}, []),
    ("a plain table of that name in another schema, both qualified", {"p/i.sql": "CREATE INDEX i ON app.t (b);\n",
     "p/a.sql": PARENT.replace(" t ", " app.t "), "p/b.sql": "CREATE TABLE old.t (id bigint);\n"}, [[1, 1, "index"]]),
    ("a down migration that drops it", {"p/i.sql": IDX, "p/a.sql": PARENT, "p/a.down.sql": "DROP TABLE t;\n"}, [[1, 1, "index"]]),
    ("a temporary partitioned table", {"p/i.sql": IDX, "p/a.sql": PARENT.replace("CREATE", "CREATE TEMP")}, []),
    ("search_path set by set_config", {"p/i.sql": IDX, "p/a.sql": "SELECT pg_catalog.set_config('search_path', 'audit', false);\n" + PARENT}, []),
    ("another table's index on the same line keeps its alert", {"p/i.sql": "CREATE INDEX i ON ONLY t (b); CREATE INDEX j ON u (b);\n"}, []),
    ("a constraint on the parent is no index", {"p/i.sql": "ALTER TABLE t ADD CONSTRAINT c CHECK (b > 0);\n", "p/a.sql": PARENT}, []),
    ("a new table and its parent index", {"p/i.sql": PARENT + IDX}, [[2, 2]]),
    ("another schema renamed to the table's", {"p/i.sql": "CREATE INDEX i ON app.t (b);\n", "p/a.sql": PARENT.replace(" t ", " app.t "), "p/b.sql": "ALTER SCHEMA app_new RENAME TO app;\n"}, []),
    *[("another schema renamed to the table's, %s" % how, {"p/i.sql": "CREATE INDEX i ON app.t (b);\n", "p/a.sql": PARENT.replace(" t ", " app.t "),
       "p/b.sql": sql}, []) for how, sql in [
           ("a comment between ALTER and SCHEMA", "ALTER /* x */ SCHEMA app_new -- y\n RENAME TO app;\n"),
           ("a comment with a semicolon", "ALTER SCHEMA app_new /* was: old; */ RENAME TO app;\n")]],
    ("another schema renamed to another name", {"p/i.sql": "CREATE INDEX i ON app.t (b);\n", "p/a.sql": PARENT.replace(" t ", " app.t "), "p/b.sql": "ALTER SCHEMA x RENAME TO y;\n"}, [[1, 1, "index"]]),
    ("a schema renamed, the table unqualified", {"p/i.sql": IDX, "p/a.sql": PARENT, "p/b.sql": "ALTER SCHEMA x RENAME TO public;\n"}, []),
    ("a plain table made by CREATE SCHEMA", {"p/i.sql": "CREATE INDEX i ON app.t (b);\n", "p/a.sql": PARENT.replace(" t ", " app.t "), "p/b.sql": "CREATE SCHEMA app CREATE TABLE t (id bigint, b bigint);\n"}, []),
    ("a plain table made by CREATE SCHEMA in another schema", {"p/i.sql": "CREATE INDEX i ON app.t (b);\n", "p/a.sql": PARENT.replace(" t ", " app.t "), "p/b.sql": "CREATE SCHEMA z CREATE TABLE t (id bigint);\n"},
     [[1, 1, "index"]]),
    ("a partitioned table made by CREATE SCHEMA", {"p/i.sql": "CREATE INDEX i ON app.t (b);\n", "p/a.sql": "CREATE SCHEMA app " + PARENT},
     [[1, 1, "index"]]),
    ("a materialized view renamed to that name", {"p/i.sql": IDX, "p/a.sql": PARENT, "p/b.sql": "ALTER MATERIALIZED VIEW v RENAME TO t;\n"}, []),
    ("a materialized view of that name from another schema", {"p/i.sql": IDX, "p/a.sql": PARENT,
     "p/b.sql": "ALTER MATERIALIZED VIEW s.t SET SCHEMA public;\n"}, []),
    ("a column renamed to that name", {"p/i.sql": IDX, "p/a.sql": PARENT, "p/b.sql": "ALTER TABLE u RENAME COLUMN c TO t;\n"}, [[1, 1, "index"]]),
    ("a proof found only in a test fixture", {"p/i.sql": IDX, "p/tests/fixtures/x.sql": PARENT}, []),
    ("a foreign key its partitions have, validated", {"p/i.sql": FK, "p/a.sql": PARENT + VALID}, [[1, 1, "attach"]]),
    ("a foreign key added to each of pg_inherits, validated", {"p/i.sql": FK, "p/a.sql": VALID,
     "p/b.sql": "DO $$ DECLARE p regclass; BEGIN FOR p IN SELECT inhrelid::regclass FROM pg_inherits WHERE inhparent = 't'::regclass LOOP "
     "EXECUTE format('ALTER TABLE %s ADD CONSTRAINT k FOREIGN KEY (b) REFERENCES u (id) NOT VALID', p); END LOOP; END $$;\n"}, [[1, 1, "attach"]]),
    ("pg_inherits joined, its parent named", {"p/i.sql": FK, "p/a.sql": VALID,
     "p/b.sql": "SELECT c.relname FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid WHERE i.inhparent = 't'::regclass;\n"}, [[1, 1, "attach"]]),
    ("pg_inherits names it as a partition", {"p/i.sql": FK, "p/a.sql": VALID, "p/b.sql": "SELECT 1 FROM pg_inherits WHERE inhrelid = 't'::regclass;\n"}, []),
    ("pg_inherits by to_regclass", {"p/i.sql": FK, "p/a.sql": VALID, "p/b.sql": "SELECT 1 FROM pg_inherits WHERE inhparent = to_regclass('t');\n"}, [[1, 1, "attach"]]),
    ("pg_inherits negated", {"p/i.sql": FK, "p/a.sql": VALID, "p/b.sql": "SELECT 1 FROM pg_inherits WHERE NOT (inhparent = 't'::regclass);\n"}, []),
    ("pg_inherits after 150,000 terms", {"p/i.sql": FK, "p/a.sql": VALID, "p/b.sql": "SELECT 1 FROM pg_inherits WHERE " + "true AND " * 150000 + "inhparent = 't'::regclass;\n"}, [[1, 1, "attach"]]),
    ("another relation's inhparent", {"p/i.sql": FK, "p/a.sql": VALID, "p/b.sql": "SELECT 1 FROM pg_inherits i, x WHERE x.inhparent = 't';\n"}, []),
    ("pg_inherits leaves it out", {"p/i.sql": FK, "p/a.sql": VALID, "p/b.sql": "SELECT 1 FROM pg_inherits WHERE inhparent <> 't'::regclass;\n"}, []),
    ("pg_inherits proves no index's table partitioned", {"p/i.sql": IDX, "p/b.sql": "SELECT 1 FROM pg_inherits WHERE inhparent = 't'::regclass;\n"}, []),
    ("a foreign key validated under the same name on an unrelated table", {"p/i.sql": FK, "p/a.sql": "CREATE TABLE t (b int);\n" + VALID}, []),
    ("a foreign key on a table nothing proves partitioned", {"p/i.sql": FK, "p/a.sql": VALID}, []),
    ("a foreign key its partitions have, validated by EXECUTE", {"p/i.sql": FK,
     "p/a.sql": PARENT + "DO $$ DECLARE p text; BEGIN EXECUTE format('ALTER TABLE %I VALIDATE CONSTRAINT k', p); END $$;\n"}, [[1, 1, "attach"]]),
    ("a foreign key validated under another name", {"p/i.sql": FK, "p/a.sql": PARENT + VALID.replace(" k;", " k2;")}, []),
    ("a foreign key validated on the same table", {"p/i.sql": FK, "p/a.sql": PARENT + VALID.replace(" t1 ", " t ")}, []),
    ("a check validated on another table", {"p/i.sql": "ALTER TABLE t ADD CONSTRAINT k CHECK (b > 0);\n", "p/a.sql": PARENT + VALID}, []),
    ("a foreign key beside a check that scans", {"p/i.sql": FK.replace(";", ", ADD CHECK (b > 0);"), "p/a.sql": PARENT + VALID}, []),
    ("a proof found only in a __tests__ folder", {"p/i.sql": IDX, "p/src/__tests__/x.sql": PARENT}, []),
]:
    got = parent_spans(files, ["p/i.sql"])
    check("partitioned: %s" % why, isinstance(got, dict) and got.get("p/i.sql", []) == want, got)
many = {"p/i.sql": "CREATE TABLE n (id bigint);\nCREATE INDEX j ON n (id);\n" + IDX, "p/a.sql": PARENT * 200}
got = parent_spans(many, ["p/i.sql"], {"ERGANA_PATTERN_LIMITS": "400"})
check("partitioned: a project over the limit keeps the file's own new tables and proves no parent",
      got == {"p/i.sql": [[2, 2]]}, got)
heavy = dict({"p/z%d.sql" % i: "-- " + "x" * 4900000 + "\n" for i in range(6)}, **{"p/i.sql": IDX + FK, "p/a.sql": PARENT + VALID})
got = parent_spans(heavy, ["p/i.sql"])
check("partitioned: a project too big to look for validated keys still proves its parents", got == {"p/i.sql": [[1, 1, "index"]]}, got)
got = parent_spans({"p/i.sql": "CREATE TABLE n (id bigint);\nCREATE INDEX j ON n (id);\n" + IDX, "p/a.sql": PARENT}, ["p/i.sql"], seconds=0)
check("partitioned: out of time, the file's own new tables stand and no parent is proven", got == {"p/i.sql": [[2, 2]]}, got)
for why, text in [("schema", "INSERT INTO n VALUES\n" + ",\n".join(["('a schema')"] * 60000) + ";\n"),
                  ("alter schema", "-- " + "alter schema " * 60000 + "\n")]:
    start = pack_checks.time.monotonic()
    got = parent_spans({"p/i.sql": IDX, "p/a.sql": PARENT, "p/b.sql": text}, ["p/i.sql"])
    took = pack_checks.time.monotonic() - start
    check("partitioned: a file that repeats '%s' is read in linear time" % why, got == {"p/i.sql": [[1, 1, "index"]]} and took < 8, (took, got))
asked = []
real_run, pack_checks.run = pack_checks.run, lambda argv, cwd, left, given: asked.append(json.loads(given)) or (0, "{}\n", "", False, False)
one = [{"rule_id": pack_checks.INDEX_RULE, "file": "p/i.sql", "line": 1}]
folder = os.path.realpath(tempfile.mkdtemp(dir=TMP))
write(os.path.join(folder, "p/i.sql"), IDX)
for why, spare, left, want in [("time enough", 2.0, 10, True), ("the parents' time nearly spent", 0.05, 10, False),
                               ("the push's time nearly spent", 2.0, 0.3, False)]:
    pack_checks.PARENTS[0] = spare
    pack_checks.new_table_spans(one, folder, "p", pack_checks.time.monotonic() + left)
    check("partitioned: %s: the project is %s" % (why, "read" if want else "not read, so the file's own answer has its time"),
          ("project" in asked[-1]) is want, asked[-1])
pack_checks.run, pack_checks.PARENTS[0] = real_run, 2.0

print()
if failed:
    print("FAILED: " + ", ".join(failed))
    sys.exit(1)
print("all ok")
shutil.rmtree(TMP, ignore_errors=True)
