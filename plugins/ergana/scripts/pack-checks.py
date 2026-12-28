#!/usr/bin/env python3
"""The checks of the rule packs on, run at the agent's push (DR-0402.D1, DR-0403.D1, DR-0405.D1, DR-0456.D1).

    pack-checks.py      (a JSON object on stdin, a JSON object on stdout; run as python3 -I by ergana-hook.py)
    pack-checks.py folders <top>    (before the push's before_edit: plugin_settings' `rule_packs` on stdin, the
                                     folders of its projects a pack applies to, a JSON list on stdout; or {"packs",
                                     "also", "all"}: with the files about to be committed, or those of every tracked file)
    pack-checks.py pattern -- <file>...   (a Python pattern check, run by this script itself: {"check_id", "rule"}
                                           on stdin, ESLint's JSON shape on stdout, exit 0, 1 or 2 as a coded check)

stdin:  {"top": the checkout the push is in, "session_top": the checkout of the session's own folder,
         "checks": the server's pack_checks, "budget": seconds the checks may take in all,
         "also": files a commit on the push's own command line is about to take, repo-relative (#276): checked as the
         push's, never named as checked}
stdout: {"results": [...], "time_budget_exhausted": bool, "notes": ["not_run", "capped", "unparsed"],
         "changed_lines": bool, only when stdin has "lines": true,
         "unchecked": [{"file", "reason"}...], only when ESLint could not lint a pushed file}
        A passed or failed result carries "checked_files": the sha256 of the repo-relative path of each pushed file that
        every rule of the check read (add_checked), left out when none is proven.
        (unparsed: an SQL check or Squawk skipped pushed files its parser cannot read, such as another dialect's, or a
        function body or a tagged template in one; or a pattern check's rule chooses a pushed dotfile or a file under a
        dot folder, which no pattern engine reads)

Changed lines (DR-0484.D1): the diff of the working tree against the same base as the changed files
(`git -c core.quotePath=false --literal-pathspecs diff -U0 --inter-hunk-context=0 -M --text --no-relative --no-color
--no-ext-diff --no-textconv --src-prefix=a/ --dst-prefix=b/ <base> -- <changed + deleted files>`, 16 MB of output at most) says which lines the push adds or
changes. When that base is not the merge-base D of HEAD with the default branch's remote-tracking ref (origin/HEAD, else
origin/main, origin/master; no local branch, no network), the working tree is diffed against D too and only the lines both
diffs report are changed, so the lines a merge or rebase took from the default branch are not the push's (a path the second
diff does not list is identical to the default branch: no changed line; with no ref, no D, or D the base or its ancestor,
there is no second diff). Listing the deleted files, the ref lookup, the merge-base and ancestry tests and both diffs take
min(10 s, budget / 4) at most together, out of the checks' budget; when any of the second set fails, times out or is cut, the first diff stands alone. A pure deletion marks the lines either side, a
file with no hunk and no rename is all changed, and a finding with no file, no line or a file outside the diff counts
as changed. A finding spans from its line to its end line (ESLint's endLine, Ruff's end_location, an SQL node's last
line) and counts as changed when any of them is. A renamed file has its edited lines changed, none when it has no edit; but
for a check that did not cover its old path (server#3996), it is checked for the first time and all changed. The old path is
judged by the test that picks a check's files (coverage), with the projects of the diff's base: it is not covered under
an ignored folder (dist), with an extension the check does not read, or in no project at all. When that cannot be told it
counts as covered: a project the check's folders do not name (the server names those of the pushed files only), a file
the project's own configuration or the rule itself leaves out, a base that cannot be read in time. A result carries `findings` (changed lines), `older` (the other lines of a changed file) and
`older_count`. When the lines are unknown (no base, git fails, times out or is cut, a quoted path), `changed_lines`
is false and the output is as before: every finding in `findings`, no `older`.

The server's answer is data, never a command: this script alone builds each command line, from the templates
below, one per (tool, result kind) or coded check, with `--` before the file list. A check that names anything
else, or carries any field beyond the known ones (args, argv, options, a path), runs nothing and adds the note
`not_run`. No shell, no npx, no dlx, no `npm exec` without `--no`. Each check runs in its pack's folder (a
folder that resolves outside the checkout runs nothing) on the files the push changes whose nearest package.json is
that folder's (a root's check never takes a nested project's files; a Ruff check gives each .py/.pyi file to the
deepest of the check's own folders that holds it) and nothing else, with
the hook's environment minus every ERGANA_* variable, its output cut at 1 MB, and what is left of the budget
as its time limit. Python 3.9, standard library only.

Tools: ESLint (eslint_json; .js .jsx .ts .tsx .mjs .cjs .vue and .css files, a .css file only where the project's config
lints CSS) with the project's own ESLint: pack-checks/eslint-run.mjs runs only the check's rule_filter rules (all of
the config's when it is empty), and the React, TypeScript and RGAA packs' `ergana/*` wrappers of pack-checks/eslint-ergana.mjs
(one that reads types only on files with a typed config); with an ESLint it cannot drive (no flat config, no ruleFilter, none in node_modules) the folder's package manager runs the command line
and the `ergana/*` rules are not run. A rule that runs on no changed file (unknown, its plugin absent, never turned on)
is `tool_missing`, unless the project's config turns it on only for files the push does not change (with a TypeScript
config, which the runner cannot read, a rule the config defines counts as run) or a parse error makes it `error`; beside
findings it adds a `tool_missing` result for the same check and folder. A file ESLint cannot lint (a parse error, a file
a typed config's type checker cannot find) is not checked, alone: when another file was linted, the check's outcome is
the other files' and an `error` result for the same check and folder stands for the file, which `unchecked` names with
ESLint's message (its absolute path made repo-relative), never a pass. A failed result carries rule_counts, its findings per rule before the cap (the changed ones when split), and
a tool_missing result for rules that did not run names them in unrun_rules (never an `ergana/*` wrapper); Ruff
(ruff_json; `check --output-format json --no-fix --force-exclude`) from the project's own `.venv/bin/ruff`; when a Ruff check
with a rule_filter passes, `ruff check --show-settings --force-exclude -- <file>` (one call per folder of the changed files,
the next file of the folder when Ruff excludes one, until every rule is found) lists the rules the project's configuration
enables, and a rule enabled for no changed file is `tool_missing` (the project's configuration decides its own scope, a per-file ignore included); a call that exits non-zero
(a file the project excludes) or exits 0 with no `linter.rules.enabled` list (another Ruff version's) proves nothing, so a
rule no other call lists is `tool_missing`, and one that
runs out of the time left is `timed_out`; Squawk
(squawk_json; `--reporter json`, the changed .sql files glob-escaped) from `node_modules/.bin/squawk` in the pack's
folder or a parent up to the checkout. Ruff and Squawk are never downloaded or installed: when the file is not there
(a Ruff in Poetry's default cache, pipx or global is not looked for) the check is `tool_missing` and nothing runs. A
parse error the tool reports (a Python syntax error, SQL Squawk cannot parse) is `error`, unless a finding makes the
check `failed`; Squawk's syntax error in some of its files only (psql's :VAR) leaves those files out with the note
`unparsed` and judges the others. Squawk's require-concurrent-index-creation, constraint-missing-not-valid,
disallowed-unique-constraint and adding-field-with-default findings on a statement of a table the same .sql file created before it (IF NOT EXISTS too;
sql-engine.mjs's new_tables) are dropped: that table is empty and nobody else writes to it yet. So are those on a table the file proves empty with ALTER
TABLE ... ADD COLUMN ... NOT NULL that gives no value, which PostgreSQL refuses on a table with rows; a file whose
comments show a part run apart (a way back, a Liquibase changeset) proves nothing. Limits: a real finding is lost on a
table CREATE TABLE IF NOT EXISTS met already there, live and full, on a parent (INHERITS) whose full child table already
had the column, and on a table that a function run by an ALTER TABLE or CREATE INDEX fills or empties. A
require-concurrent-index-creation finding is dropped too where PostgreSQL refuses CONCURRENTLY: CREATE INDEX ... ON ONLY,
and an index on a table the .sql files of the pack's folder prove partitioned (sql-engine.mjs's partitionedTables). With
no proof it stays: a comment or a name is none.

Minimum version (min_version {package, version}, on a check of any kind): a folder whose project is on an older version
of that library is left out of the check, with no result (under_floor). It is read, never run, from the folder up to the
checkout, in package.json and node_modules, or pyproject.toml and .venv for a Python check: the nearest manifest that
names the package lets the check run when its constraint's lower bound is at or above the minimum; else the installed copy
decides; with none, that lower bound does. With neither (catalog:, a tag, a URL, a manifest this Python cannot read), or
with a copy whose version cannot be read, the check runs. Limit: with no copy in the checkout, or one a symlink takes out of it, ^4.1 counts as 4.1 whatever the
lockfile holds.

Pattern checks (kind pattern, engines 1 to 11): a rule of a closed grammar, served as data with its pack, that this plugin's
fixed engine runs: pack-checks/pattern-engine.mjs on JavaScript and TypeScript (with the parser it embeds,
pack-checks/vendor) and on Python (language python, engine 10: pack-checks/python.mjs reads .py and .pyi files with
the embedded @lezer/python parser, blocks call, import, identifier, decorator and attr), pack-checks/vue.mjs on
.vue and .html files (language vue, engine 8: with the embedded
@vue/compiler-dom it reads templates as JSX-shaped elements, scripts as statements and style blocks' element
selectors, DR-0459.D1), this script's `pattern` mode on Python (engine 1, the stdlib ast). valid() checks the whole rule against the
grammar (pattern_ok) and its limits, and refuses an unknown field, an engine it does not run, a regular expression, a
module name or a path: such a check runs nothing (not_run). The rule goes to the engine on stdin, never in the command
line, which stays a template with `--` before the files. A rule of engine 1 compares names of the code only
(identifiers, callees, JSX and template names, CSS element selectors, import sources, directives, file names), never a
literal's value or a comment. From
engine 2 (JavaScript and TypeScript) a rule may also compare a JSX element's class tokens and its parent's and
siblings', each only by exact equality with a closed list of at most MAX_TOKEN_NAMES names (DR-0462.D1). From engine 3
it may also compare a literal or an object key by exact equality with a closed list of at most 20 entries a rule, never
a template with an expression, a concatenation or a comment (DR-0459.D1). From engine 4 it may also read how the Client Component
a JSX tag imports reads the prop an attribute passes it (client_prop: never, or one or two fields of an awaited
record). From engine 5 a class token condition may also name a utility's root (exact equality) and fixed facts of
its bracketed value, and a JSX element may test its nearest ancestor's classes (DR-0464.D1). Engine 6 is the one engine
of language css: pattern-engine.mjs reads the at-rules of .css, .scss and .less files and .vue <style> blocks (stylesheets.mjs)
and compares them only with closed lists of names and yes or no facts (DR-0466.D1). Engine 7 is engine 5 plus, on a JSX element, what it holds between its tags
(children: none or text only) and being an attribute's value, a render prop (attr_value). Engine 8 is the one engine
of language vue (pack-checks/vue.mjs). Engines 9 and 12 are the engines of language sql (12 adds the scopes `earlier` and `transaction`, and reads PL/pgSQL EXECUTE): pack-checks/sql-engine.mjs reads
.sql files and the SQL strings of code files as PostgreSQL's parse tree with the embedded parser, libpg_query 18 (pack-checks/vendor/libpg-query.cjs and
.wasm, DR-0459.D1). A rule names a node type of that tree (report.node), tests its fields (exact equality, a name, present,
a count), looks for nodes inside it (has, lacks, with `same` and `differs` pairs of values) and for others in the file
or the folder (also, unless), and may narrow the files (where); the grammar is in sql-engine.mjs's header. A `differs`
pair holds only when both paths hold a value and none of one is one of the other's; when the engine cannot tell (a value
missing, a list position past the end, a node missing) the test is false, so an unknown never reports. A path may end
in an integer step, a list position (0 the first, -1 the last). `name` reads only name fields (relname, colname,
conname... and `newname`, the new name of a RENAME) and the qualified-name lists of functions, types and domains, never a
literal. A function or DO body in sql or plpgsql is parsed and its statements are searched too; a body in another
language is opaque text (parsed false, no statements). A pushed file the SQL engine cannot parse (another dialect,
psql's :VAR) is skipped with the note `unparsed`, which a SQL or PL/pgSQL body it cannot read gives too, the file's other findings
kept; the check is an error only when none of its files parsed. A
join over the folder that meets a .sql file it cannot read gives the same note, and is refused under a negation. A finding carries the
check's id, the file and
the line, nothing of what matched, but an engine 3 finding does confirm that the file holds one of the rule's listed
values at that line. At most MAX_PATTERN_CHECKS (100) pattern checks run in a push.
"""
import ast
import bisect
import collections
import functools
import glob
import hashlib
import json
import math
import os
import posixpath
import re
import signal
import subprocess
import sys
import threading
import time

MAX_OUTPUT = 1024 * 1024
#: ESLint's JSON carries each failing file's source: its output may be large, and a truncated JSON would pass a failing push.
MAX_STDOUT = 16 * 1024 * 1024
MAX_FILES = 2000
MAX_FINDINGS = 20
#: The findings a check counts at most, as the server accepts (finding_count in its app/connector/tools/rule_packs.py).
MAX_COUNT = 100000
#: The folders a push names at most, as the server keeps (FOLDERS_MAX in the server's app/rule_packs/checks.py).
MAX_FOLDERS = 50
SKIP_DIRS = {"node_modules", ".next", "dist", "out", "coverage", ".vercel"}
LOCKFILES = (("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn"), ("package-lock.json", "npm"))
ESLINT_FLAGS = ["--format", "json", "--max-warnings", "0", "--no-fix"]
#: The Tailwind CSS v4 pack's coded checks (pack-checks/lib/tailwind4.mjs), by the files each reads.
TW_CSS = (".css", ".pcss", ".vue", ".svelte", ".astro")
TW_MARKUP = (".tsx", ".jsx", ".js", ".ts", ".mjs", ".cjs", ".html", ".vue", ".svelte", ".astro")
TW_JS = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".mts", ".cts")
TW_PRE = (".scss", ".sass", ".less", ".styl", ".css", ".vue", ".svelte", ".astro")
CODED = {"tailwind-theme-top-level": TW_CSS,
         "tailwind-keyframes-in-theme": TW_CSS,
         "tailwind-keyframes-outside-theme": TW_CSS,
         "tailwind-theme-inline-references": TW_CSS,
         "tailwind-color-inline-references": TW_CSS,
         "tailwind-breakpoint-units": TW_CSS,
         "tailwind-element-styles-base-layer": TW_CSS,
         "tailwind-dark-variant-directive": TW_CSS,
         "tailwind-variant-stacking": TW_CSS,
         "tailwind-variant-comma-list": TW_CSS,
         "tailwind-utility-nesting": TW_CSS,
         "tailwind-theme-function-dot": TW_CSS,
         "tailwind-theme-function-var": TW_CSS,
         "tailwind-theme-function-media": TW_CSS,
         "tailwind-no-tailwind-directives": TW_CSS,
         "tailwind-theme-vars-unprefixed": TW_CSS,
         "tailwind-isolated-styles-reference": TW_CSS,
         "tailwind-apply-needs-reference": TW_CSS,
         "tailwind-arbitrary-value-spaces": TW_MARKUP + (".css", ".pcss"),
         "tailwind-arbitrary-variant-underscore": TW_MARKUP + (".css", ".pcss"),
         "tailwind-escaped-underscore-string-raw": TW_MARKUP + (".css", ".pcss"),
         "tailwind-ambiguous-variable-type": TW_MARKUP + (".css", ".pcss"),
         "tailwind-grid-object-commas": TW_MARKUP + (".css", ".pcss"),
         "tailwind-peer-before-target": TW_MARKUP,
         "tailwind-child-variant-override": TW_MARKUP,
         "tailwind-container-size-block-units": TW_MARKUP,
         "tailwind-hidden-attribute-display": TW_MARKUP,
         "tailwind-outline-color-base": TW_MARKUP,
         "tailwind-transform-none-reset": TW_MARKUP,
         "tailwind-transition-list-transform": TW_MARKUP,
         "tailwind-no-preprocessor": TW_PRE, "tailwind-no-resolve-config": TW_JS}
ESLINT_EXTENSIONS = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue", ".css")
RUFF_FLAGS = ["check", "--output-format", "json", "--no-fix", "--force-exclude"]
RUFF_SETTINGS = ["check", "--show-settings", "--force-exclude", "--"]
RUFF_ENABLED = re.compile(r"^linter\.rules\.enabled = \[\n(.*?)^\]", re.M | re.S)
RUFF_IGNORES = re.compile(r"^linter\.per_file_ignores = \{(\}|.*?^\})", re.M | re.S)
RUFF_CODE = re.compile(r"\(([A-Za-z0-9_-]+)\)\s*,?\s*$", re.M)
RUFF_EXTENSIONS = (".py", ".pyi")
SQUAWK_FLAGS = ["--reporter", "json"]
SQUAWK_EXTENSIONS = (".sql",)
EXTENSIONS = {"eslint": ESLINT_EXTENSIONS, "ruff": RUFF_EXTENSIONS, "squawk": SQUAWK_EXTENSIONS}
#: The tools a check may name, with their one result kind and the file in the project they run from (None: npm exec).
TOOLS = {"eslint": ("eslint_json", None), "ruff": ("ruff_json", os.path.join(".venv", "bin", "ruff")),
         "squawk": ("squawk_json", os.path.join("node_modules", ".bin", "squawk"))}
COMMON_KEYS = {"pack", "check_id", "kind", "result", "folders", "min_version"}
NAME = re.compile(r"[A-Za-z0-9._-]{1,80}")
MISSING = re.compile(r"ERR_PNPM_RECURSIVE_EXEC_FIRST_FAIL|command not found|could not determine executable to run"
                     r"|Cannot find module|MODULE_NOT_FOUND|\bnot found\b", re.I)
HERE = os.path.dirname(os.path.abspath(__file__))


# ---- pattern checks: rules served as data (engine 1), a closed grammar (pattern-engine.mjs's header) ----
#: The pattern engines this plugin runs, and the server's first plugin version for each (app/rule_packs/checks.py).
#: Engine 2 is engine 1 plus class tokens on a JSX element (DR-0462.D1, class-tokens.mjs's header); engine 3 is engine 2
#: plus value matchers (literals, call arguments, object properties) on JavaScript only (V3, DR-0459.D1).
#: Engine 4 is engine 3 plus client_prop on a JSX attribute: how the Client Component the tag imports reads the prop
#: (pattern-engine.mjs's clientProp()). Engine 5 is engine 4 plus a utility's root and its bracketed value's facts,
#: and the ancestor relation (DR-0464.D1, class-tokens.mjs's header). Engine 6 is the one engine of language "css": a
#: stylesheet's at-rules and their fixed facts (DR-0466.D1, pack-checks/stylesheets.mjs's header), on .css, .scss and
#: .less files and the <style> blocks of .vue files.
#: Engine 7 is engine 5 plus children and attr_value on a JSX element: what it holds between its tags and whether it
#: is an attribute's value (pattern-engine.mjs's childrenAre() and attrValues()).
#: Engine 8 is the one engine of language "vue": a .vue single-file component or .html in-DOM template read as
#: JSX-shaped elements, its scripts as statements and its style blocks' element selectors (DR-0459.D1,
#: pack-checks/vue.mjs's header), with jsx's self_closing and the selector matcher on vue only.
#: Engine 9 is the one engine of language "sql": PostgreSQL's parse tree on .sql files and on the SQL strings of JS, TS,
#: Vue, Python, Go, Java, Kotlin, Ruby, PHP and C# files (sql-engine.mjs's header); a rule's files.extensions says which
#: of them a check reads. A push's sql checks run in one engine process (run_sql).
#: Engine 10 is the one engine of language "python": .py and .pyi files on the embedded @lezer/python parser
#: (pack-checks/python.mjs's header), with decorator and attr blocks; a Python rule of engine 1 keeps this script's
#: stdlib ast (pattern mode).
#: Engine 11 is engine 7 plus descendant on a JSX element (an element written between its tags, at any depth) and
#: calls_only on a JSX attribute (an inline function that only calls listed names): pattern-engine.mjs's descends()
#: and callsOnly().
ENGINES = (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12)
CHILDREN = ("none", "text")
FACT_FLAGS = ("has_comma", "has_space", "untyped_variable", "joined_selector")
FACT_LISTS = ("names", "units")
#: Engine 6's facts of an at-rule (stylesheets.mjs's header): yes or no each, and closed lists of names.
CSS_FLAGS = ("has_comma", "animated", "repeats_sibling")
CSS_LISTS = ("names", "modules")
#: The CSS units a `units` fact may list: class-tokens.mjs's UNITS (a closed set, never a word of the code; the tests
#: check both lists are the same).
UNITS = ("px", "em", "rem", "%", "ex", "ch", "lh", "rlh", "cap", "ic", "vh", "vw", "vi", "vb", "vmin", "vmax", "dvh", "dvw",
         "svh", "svw", "lvh", "lvw", "cqw", "cqh", "cqi", "cqb", "cqmin", "cqmax", "cm", "mm", "q", "in", "pt", "pc", "deg",
         "rad", "grad", "turn", "s", "ms", "hz", "khz", "dpi", "dpcm", "dppx", "x", "fr")
CLIENT_PROP = ("unread", "few_fields")
#: Pattern checks a push runs at most: a guard against a served list that would hold the push (R6).
MAX_PATTERN_CHECKS = 100
MAX_RULE_CHARS = 32768
MAX_RULE_DEPTH = 12
MAX_TEXT = 200
MAX_LIST = 200
MAX_ENTRIES = 20  # literals and names in the whole rule, and the length of each list of the value grammar (V1)
MAX_SAFE = 2 ** 53 - 1
#: An sql check's code files outside JS, TS and Vue go to the deepest of its folders that holds them, as Python files do.
SQL_BY_FOLDER = (".py", ".go", ".java", ".kt", ".kts", ".rb", ".php", ".cs")
LANGUAGES = {"js": (".tsx", ".ts", ".jsx", ".js", ".mjs", ".cjs"), "python": (".py", ".pyi"),
             "css": (".css", ".scss", ".less", ".vue"), "vue": (".vue", ".html"),
             "sql": (".sql", ".tsx", ".ts", ".jsx", ".js", ".mjs", ".cjs", ".vue") + SQL_BY_FOLDER}
TEXT_OPS = ("equals", "prefix", "suffix", "contains", "word", "word_prefix")
#: Tuples, not sets: a served value that is a list or a table is refused, never an unhashable crash.
KINDS = {"js": ("none", "true", "false", "string", "function", "local_function_or_import"),
         "python": ("none", "true", "false", "string")}
VALUE_KINDS = ("string", "number", "boolean", "null", "template", "concatenation", "object", "array", "function",
               "identifier", "member", "call")
#: A template's scope (v-for aliases, slot props, the instance's members) is not tracked: no local_function_or_import
#: on vue.
KINDS["vue"] = ("none", "true", "false", "string", "function")
PAIR_DIRS = ("parent_children", "parent", "children")
#: Engine 2's class tokens: names a token condition may list at most, and its variant forms.
MAX_TOKEN_NAMES = 500
TOKEN_VARIANTS = ("none", "any")
CLASS_KEYS = ("classes", "parent", "earlier", "later")
ENGINE_JS = os.path.join(HERE, "pack-checks", "pattern-engine.mjs")
ENGINE_SQL = os.path.join(HERE, "pack-checks", "sql-engine.mjs")
ESLINT_RUN = os.path.join(HERE, "pack-checks", "eslint-run.mjs")


def _text(v):
    return isinstance(v, str) and 0 < len(v) <= MAX_TEXT


def _flag(v):
    return isinstance(v, bool)


def _list(v, item, low=1):
    return isinstance(v, list) and low <= len(v) <= MAX_LIST and all(item(x) for x in v)


def _shape(v, required, optional=()):
    """A dict with every required key and only known keys."""
    return isinstance(v, dict) and set(required) <= set(v) and not set(v) - set(required) - set(optional)


def _str_ok(m, d):
    """A string matcher: a fixed operation on a name, never a regular expression."""
    if d > MAX_RULE_DEPTH or not isinstance(m, dict) or len(m) == 0:
        return False
    keys = set(m) - {"ignore_case"}
    if len(keys) != 1 or ("ignore_case" in m and not _flag(m["ignore_case"])):
        return False
    op = keys.pop()
    v = m[op]
    if op in TEXT_OPS:
        return _text(v)
    if op == "in":
        return _list(v, _text)
    if op == "capitalized":
        return v is True and len(m) == 1
    if op in ("any", "all"):
        return len(m) == 1 and _list(v, lambda x: _str_ok(x, d + 1))
    if op == "not":
        return len(m) == 1 and _str_ok(v, d + 1)
    return False


#: Engine 3's value grammar (pattern-values.mjs's header), accepted only in a rule of engine 3 on JavaScript. VALUES is
#: None when the rule being checked does not allow it, else the count of literals and names so far (V1).
VALUES = None


def _vlist(v):
    return isinstance(v, list) and 1 <= len(v) <= MAX_ENTRIES


def _vcount(n):
    """Count n literals or names against the whole rule's limit."""
    VALUES[0] += n
    return VALUES[0] <= MAX_ENTRIES


def _int(v, low, high):
    return isinstance(v, int) and not isinstance(v, bool) and low <= v <= high


def _literal(v):
    if isinstance(v, str):
        return len(v) <= MAX_TEXT
    if isinstance(v, bool) or v is None:
        return True
    if isinstance(v, int):  # an int is compared as is: math.isfinite on a huge one raises OverflowError
        return abs(v) <= MAX_SAFE
    return isinstance(v, float) and math.isfinite(v) and abs(v) <= MAX_SAFE


def _value_names(v):
    return _vlist(v) and all(_text(x) for x in v) and _vcount(len(v))


def _value(v, d):
    """A value matcher V: a literal, a kind, an object's properties, not, any."""
    if VALUES is None or d > MAX_RULE_DEPTH or not _one(v):
        return False
    (op, a), = v.items()
    if op == "literal":
        return _vlist(a) and all(_literal(x) for x in a) and _vcount(len(a))
    if op == "kind":
        return a in VALUE_KINDS
    if op == "object":
        prop = lambda x: _shape(x, ("name",), ("present", "is")) and _value_names(x["name"]) and _flag(x.get("present", True)) \
            and (x.get("present", True) or "is" not in x) and ("is" not in x or _value(x["is"], d + 1))  # noqa: E731
        return _shape(a, ("props",)) and _vlist(a["props"]) and all(prop(x) for x in a["props"])
    if op == "not":
        return _value(a, d + 1)
    return op == "any" and _vlist(a) and all(_value(x, d + 1) for x in a)


def _args(a):
    """The conditions on a call's arguments G: an index 0-19, present, is."""
    def one(g):
        if not _shape(g, (), ("index", "present", "is")) or ("index" in g and not _int(g["index"], 0, MAX_ENTRIES - 1)) \
                or not _flag(g.get("present", True)) or ("is" in g and not _value(g["is"], 1)):
            return False
        return ("index" in g or "is" in g) and (g.get("present", True) or ("index" in g and "is" not in g))
    return VALUES is not None and _vlist(a) and all(one(g) for g in a)


def _one(v):
    return isinstance(v, dict) and len(v) == 1


def _names(v):
    """A closed list of plain names: exact equality only, never a string matcher (DR-0462.D1)."""
    return isinstance(v, list) and 1 <= len(v) <= MAX_TOKEN_NAMES and all(_text(x) for x in v)


def _some_none(x):
    """{some?, none?}: at least one closed list of names."""
    return _shape(x, (), ("some", "none")) and bool(x) and all(_names(n) for n in x.values())


def _facts_ok(b):
    """Engine 5's facts of a bracketed value B: booleans, and {some?, none?} closed lists of names."""
    return _shape(b, (), FACT_FLAGS + FACT_LISTS) and bool(b) and all(_flag(b[k]) for k in FACT_FLAGS if k in b) \
        and all(_some_none(b[k]) for k in FACT_LISTS if k in b) \
        and all(u in UNITS for u in sum(b.get("units", {}).values(), []))


def _at_ok(a):
    """Engine 6's at-rule matcher {name: [names], enclosing?: {name: [names], present?}, facts?: {has_comma?, names?,
    modules?, animated?, repeats_sibling?}}: closed lists of names and booleans (DR-0466.D1), never a string matcher."""
    if not _shape(a, ("name",), ("enclosing", "facts")):
        return False
    enclosing, facts = a.get("enclosing"), a.get("facts")
    return _names(a["name"]) \
        and (enclosing is None or (_shape(enclosing, ("name",), ("present",)) and _names(enclosing["name"])
                                   and _flag(enclosing.get("present", True)))) \
        and (facts is None or (_shape(facts, (), CSS_FLAGS + CSS_LISTS) and bool(facts) and all(_flag(facts[k]) for k in CSS_FLAGS if k in facts)
                               and all(_some_none(facts[k]) for k in CSS_LISTS if k in facts)))


def _token_ok(t, eng):
    """A class token condition {utility?, variants?, important?} (and, from engine 5, root?, value?, variant_value?):
    closed lists of names only."""
    if not _shape(t, (), ("utility", "variants", "important") + (("root", "value", "variant_value") if eng >= 5 else ())) or not t:
        return False
    if ("root" in t and not _names(t["root"])) or not all(_facts_ok(t[k]) for k in ("value", "variant_value") if k in t):
        return False
    v = t.get("variants", "none")
    variants_ok = (isinstance(v, str) and v in TOKEN_VARIANTS) or (_one(v) and (
        ("some" in v and _names(v["some"])) or ("exactly" in v and _names(v["exactly"]))))
    return ("utility" not in t or _names(t["utility"])) and variants_ok and _flag(t.get("important", False))


def _classes_ok(v, eng, absent=True):
    """[{token, present?}]: what an element's class tokens hold, or lack. An attr matcher's classes only hold
    (absent=False): the attribute is looked at for what it has, a lacking one is the element's to say."""
    return _list(v, lambda c: _shape(c, ("token",), ("present",)) and _token_ok(c["token"], eng) and _flag(c.get("present", True))
                 and (absent or c.get("present", True)))


def _relation_ok(v, eng, stop=False):
    """parent, earlier, later: {classes, present?}, never another relation (one level, V2); ancestor (engine 5) may
    also have a stop."""
    return _shape(v, ("classes",), ("present",) + (("stop",) if stop else ())) and _classes_ok(v["classes"], eng) \
        and _flag(v.get("present", True)) and ("stop" not in v or _classes_ok(v["stop"], eng))


def _jsx_only(q):
    """A node matcher that matches JSX elements only (`jsx`, or `any` of those): what report.pairs compares."""
    (op, a), = q.items()
    return op == "jsx" or (op == "any" and all(_jsx_only(x) for x in a))


def _node_ok(q, lang, d, eng):
    """A node matcher of the rule's language."""
    if d > MAX_RULE_DEPTH or not _one(q):
        return False
    (op, a), = q.items()
    s = lambda x: _str_ok(x, d + 1)  # noqa: E731
    if op == "any":
        return _list(a, lambda x: _node_ok(x, lang, d + 1, eng))
    if lang == "css":
        return op == "at" and _at_ok(a)
    if lang == "sql":
        return op == "node" and _sql_node_ok(a, d, eng)
    if lang == "python":
        if op == "call":
            kw = lambda k: _shape(k, ("name",), ("present", "value")) and s(k["name"]) and _flag(k.get("present", True)) \
                and k.get("value", "none") in KINDS["python"]  # noqa: E731
            return _shape(a, ("callee",), ("keywords",)) and s(a["callee"]) and ("keywords" not in a or _list(a["keywords"], kw))
        # decorator and attr are engine 10's blocks (python.mjs); engine 1 keeps call, import and identifier.
        if op in ("import", "identifier") or (op in ("decorator", "attr") and eng == 10):
            key = "from" if op == "import" else "name"
            return _shape(a, (key,)) and s(a[key])
        return False
    kinds = KINDS[lang]
    vue = lang == "vue"
    if op == "selector":
        return vue and _shape(a, ("element",), ("scoped",)) and s(a["element"]) and _flag(a.get("scoped", False))
    if op == "call":
        return _shape(a, ("callee",), ("args",)) and s(a["callee"]) and ("args" not in a or _args(a["args"]))
    if op == "property":
        return VALUES is not None and _shape(a, ("name",), ("is",)) and _value_names(a["name"]) and ("is" not in a or _value(a["is"], 1))
    if op == "jsx":
        if not _shape(a, (), ("tag", "tag_last", "tag_import", "attrs", "spread") + (("self_closing",) if vue else ())
                      + (CLASS_KEYS if lang == "js" and eng >= 2 else ())
                      + (("ancestor",) if lang == "js" and eng >= 5 else ())
                      + (("children", "attr_value") if lang == "js" and eng >= 7 else ())
                      + (("descendant",) if lang == "js" and eng >= 11 else ())) \
                or not _flag(a.get("self_closing", False)):
            return False
        if a.get("children", "none") not in CHILDREN or not _flag(a.get("attr_value", True)):
            return False
        if ("classes" in a and not _classes_ok(a["classes"], eng)) \
                or not all(_relation_ok(a[k], eng) for k in ("parent", "earlier", "later") if k in a) \
                or ("ancestor" in a and not _relation_ok(a["ancestor"], eng, stop=True)):
            return False
        inside = a.get("descendant")
        if "descendant" in a and not (_shape(inside, ("node",), ("present",)) and _flag(inside.get("present", True))
                                       and _node_ok(inside["node"], lang, d + 1, eng) and _jsx_only(inside["node"])):
            return False
        attr = lambda x: _shape(x, ("name",), ("present", "value", "value_not", "is") + (("client_prop",) if lang == "js" and eng >= 4 else ())
                                + (("calls_only",) if lang == "js" and eng >= 11 else ())) \
            and s(x["name"]) and ("calls_only" not in x or s(x["calls_only"])) and _flag(x.get("present", True)) and x.get("value", "none") in kinds \
            and x.get("value_not", "none") in kinds and ("is" not in x or _value(x["is"], 1)) \
            and x.get("client_prop", "unread") in CLIENT_PROP  # noqa: E731
        ti = a.get("tag_import")
        return all(s(a[k]) for k in ("tag", "tag_last") if k in a) and _flag(a.get("spread", True)) \
            and (ti is None or (_shape(ti, ("from", "name")) and s(ti["from"]) and s(ti["name"]))) \
            and ("attrs" not in a or _list(a["attrs"], attr))
    if op in ("fragment", "export_from", "heritage"):
        return a == {}
    if op == "attr":
        return _shape(a, (), ("name", "tag", "value", "is") + (("classes",) if lang == "js" and eng >= 5 else ())) \
            and all(s(a[k]) for k in ("name", "tag") if k in a) and a.get("value", "none") in kinds \
            and ("is" not in a or _value(a["is"], 1)) and ("classes" not in a or _classes_ok(a["classes"], eng, absent=False))
    if op == "child":
        return _shape(a, ("value",)) and a["value"] in kinds
    if op == "identifier":
        # A template's scope (v-for aliases, slot props, the instance's members) is not tracked: no free name on vue.
        return _shape(a, ("name",), () if vue else ("free",)) and s(a["name"]) and _flag(a.get("free", False))
    if op == "import":
        return _shape(a, ("from",), ("bindings",)) and s(a["from"]) and _flag(a.get("bindings", False))
    if op == "directive":
        return s(a)
    return False


# ---- the SQL language (sql-engine.mjs's header): nodes of PostgreSQL's parse tree, values by exact equality only ----
#: The fields that hold a name of the code (a table, column, constraint, index, policy, trigger, rule, role, type,
#: option, setting or PL/pgSQL variable): the only ones a string matcher (`name`) may read. Any other value, a
#: literal's included, is compared only by exact equality with the rule's list (DR-0459.D1).
SQL_NAME_FIELDS = ("relname", "schemaname", "catalogname", "colname", "conname", "idxname", "indexname", "policy_name",
                   "trigname", "rulename", "rolename", "typname", "defname", "name", "refname", "accessMethod",
                   "newname")
#: The lists of String nodes that hold a qualified name (a function's, a type's, a domain's): a path ending in
#: [list, "String", "sval"] reads a name too. A string literal (A_Const) is never one of them.
SQL_NAME_LISTS = ("funcname", "names", "defnames", "typeName", "domainname")
#: Positions in the source: a rule never reads them (a literal's length would follow from two of them).
SQL_HIDDEN = ("location", "stmt_location", "stmt_len", "arg_location", "name_location", "payload_location",
              "conninfo_location", "list_start", "list_end", "rexpr_list_start", "rexpr_list_end", "lineno", "cursorpos")
SQL_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
SQL_MAX_PATH = 8
SQL_MAX_COUNT = 100000


def _sql_step(k):
    if isinstance(k, int) and not isinstance(k, bool):  # a list position: 0 first, -1 last
        return True
    return isinstance(k, str) and bool(SQL_KEY.fullmatch(k)) and k not in SQL_HIDDEN and not k.startswith("__") \
        and k not in ("constructor", "prototype")


def _sql_path(v):
    return isinstance(v, list) and 1 <= len(v) <= SQL_MAX_PATH and any(isinstance(k, str) for k in v) \
        and all(_sql_step(k) for k in v)


def _sql_name_path(path):
    """A path ending in a name: a name field, or the String of a name list (position steps aside)."""
    keys = [k for k in path if isinstance(k, str)]
    return keys[-1] in SQL_NAME_FIELDS or (len(keys) >= 3 and keys[-3] in SQL_NAME_LISTS and keys[-2:] == ["String", "sval"])


def _sql_scalar(v):
    return isinstance(v, bool) or (isinstance(v, str) and len(v) <= MAX_TEXT) or (
        isinstance(v, (int, float)) and v == v and abs(v) <= 2 ** 53)


def _sql_field_ok(f, d):
    if not isinstance(f, dict) or not _sql_path(f.get("path")) or len(f) != 2:
        return False
    (op, a), = ((k, v) for k, v in f.items() if k != "path")
    if op == "in":
        return _list(a, _sql_scalar)
    if op == "name":
        return _sql_name_path(f["path"]) and _str_ok(a, d + 1)
    if op == "present":
        return _flag(a)
    if op == "count":
        n = lambda x: isinstance(x, int) and not isinstance(x, bool) and 0 <= x <= SQL_MAX_COUNT  # noqa: E731
        return _shape(a, (), ("min", "max")) and len(a) > 0 and all(n(x) for x in a.values()) \
            and a.get("min", 0) <= a.get("max", SQL_MAX_COUNT)
    return False


def _sql_same_ok(v):
    return _list(v, lambda p: isinstance(p, list) and len(p) == 2 and all(_sql_path(x) for x in p)) and len(v) <= 4


def _sql_node_ok(n, d, eng):
    """The node block of the SQL language: a parse node's type, its fields, and nodes inside it or beside it."""
    if d > MAX_RULE_DEPTH or not _shape(n, ("type",), ("fields", "has", "lacks", "also", "unless")) \
            or not (isinstance(n["type"], str) and SQL_KEY.fullmatch(n["type"])):
        return False
    q = lambda x: _node_ok(x, "sql", d + 1, eng)  # noqa: E731
    # a folder join only outside any negation: a .sql file of the folder the parser cannot read makes it unknown,
    # which a negation would turn into a finding
    outer = _SQL_NEGATED[0]
    # differs only where an unknown (a value missing) cannot report: never under lacks, unless, or a file
    # predicate's lacks or not (_SQL_NEGATED counts those around the node being checked)
    pairs = lambda x: ("differs" not in x or (not _SQL_NEGATED[0] and _sql_same_ok(x["differs"]))) \
        and ("same" not in x or _sql_same_ok(x["same"]))  # noqa: E731
    inner = lambda h: _shape(h, ("match",), ("same", "differs")) and pairs(h) and q(h["match"])  # noqa: E731
    beside = lambda j, scopes: _shape(j, ("match", "scope", "same"), ("differs",)) and j["scope"] in scopes \
        and (j["scope"] != "folder" or not outer) and pairs(j) and q(j["match"])  # noqa: E731
    scopes = ("file", "folder") + (("earlier",) if eng >= 12 else ())
    also = lambda j: beside(j, scopes + (("transaction",) if eng >= 12 else ()))  # noqa: E731
    parts = {"has": inner, "lacks": inner, "also": also, "unless": lambda j: beside(j, scopes)}
    return ("fields" not in n or _list(n["fields"], lambda f: _sql_field_ok(f, d))) \
        and all(k not in n or _negated(k in ("lacks", "unless"), lambda: _list(n[k], parts[k])) for k in parts)


#: How many negations (lacks, unless, not) surround the SQL node being checked: `differs` needs none.
_SQL_NEGATED = [0]


def _negated(yes, check):
    """check(), counted under one more negation when `yes`."""
    _SQL_NEGATED[0] += yes
    try:
        return check()
    finally:
        _SQL_NEGATED[0] -= yes


def _depth(v, low, high):
    return isinstance(v, int) and not isinstance(v, bool) and low <= v <= high


def _file_ok(p, lang, d, eng):
    """A file predicate of the rule's language."""
    if d > MAX_RULE_DEPTH or not _one(p):
        return False
    (op, a), = p.items()
    if op in ("name", "segment"):
        return _str_ok(a, d + 1)
    if op in ("has", "lacks"):
        return _negated(op == "lacks", lambda: _node_ok(a, lang, d + 1, eng))
    if op == "not":
        return _negated(True, lambda: _file_ok(a, lang, d + 1, eng))
    if op in ("all", "any"):
        return _list(a, lambda x: _file_ok(x, lang, d + 1, eng))
    if op == "lang":
        return lang == "css" and _names(a)
    if lang != "js":
        return False
    if op == "modules":
        return _shape(a, ("follow", "depth", "lacks"), ("trusted", "stop")) and a["follow"] in ("rendered", "imported") \
            and _depth(a["depth"], 1, 4) and _node_ok(a["lacks"], lang, d + 1, eng) \
            and ("trusted" not in a or _str_ok(a["trusted"], d + 1)) and ("stop" not in a or _file_ok(a["stop"], lang, d + 1, eng))
    if op == "importers":
        return _shape(a, ("depth", "reaches"), ("through",)) and _depth(a["depth"], 0, 4) \
            and _file_ok(a["reaches"], lang, d + 1, eng) and ("through" not in a or _file_ok(a["through"], lang, d + 1, eng))
    return False


def pattern_ok(rule):
    """A rule of engines 1 to 5's closed grammar (language js), engine 1's or 10's (language python), or of engine 6's
    (css), 8's (vue) 9's or 12's (sql), within its limits; anything else is never run."""
    global VALUES
    VALUES = None
    try:
        if len(json.dumps(rule)) > MAX_RULE_CHARS:
            return False
    except (TypeError, ValueError, RecursionError):
        return False
    if not _shape(rule, ("engine", "language", "files", "report"), ("where",)) or type(rule["engine"]) is not int \
            or rule["engine"] not in ENGINES or rule["language"] not in tuple(LANGUAGES):
        return False
    lang = rule["language"]
    eng = rule["engine"]
    if (lang == "css") != (eng == 6):  # engine 6 is the css engine, and the only one
        return False
    if (lang == "vue") != (eng == 8):  # engine 8 is the vue engine, and the only one
        return False
    if (lang == "sql") != (eng in (9, 12)):  # the SQL engine: 12 adds order, transactions, EXECUTE's text
        return False
    if eng == 10 and lang != "python":  # engine 10 is the Python engine, and the only one for Python beyond engine 1
        return False
    if eng >= 2 and eng != 10 and lang == "python":  # class tokens are JSX's; a Python rule is engine 1 or 10
        return False
    VALUES = [0] if eng >= 3 and lang == "js" else None
    files = rule["files"]
    if not _shape(files, ("extensions",), ("name",)) or not _list(files["extensions"], lambda e: e in LANGUAGES[lang]) \
            or ("name" in files and not _str_ok(files["name"], 1)):
        return False
    if "where" in rule and not _list(rule["where"], lambda p: _file_ok(p, lang, 1, eng), low=0):
        return False
    report = rule["report"]
    extra = ("once",) if lang == "css" else ("outermost", "once") if lang == "sql" else ("outermost", "once", "pairs")
    if not _shape(report, ("node",), extra) \
            or not _node_ok(report["node"], lang, 1, eng) or not all(_flag(report.get(k, False)) for k in ("outermost", "once")):
        return False
    pairs = report.get("pairs")
    if pairs is not None:
        return lang == "js" and _jsx_only(report["node"]) and _shape(pairs, ("dirs", "name", "segment", "unless_ancestor")) \
            and _list(pairs["dirs"], lambda x: x in PAIR_DIRS) and len(set(pairs["dirs"])) == len(pairs["dirs"]) \
            and _str_ok(pairs["name"], 1) and _str_ok(pairs["segment"], 1) \
            and _shape(pairs["unless_ancestor"], ("name",)) and _str_ok(pairs["unless_ancestor"]["name"], 1)
    return True


# ---- the Python side of the pattern engine: .py rules on the stdlib ast, in its own process ----
PATTERN_FILE_BYTES = 5 * 1024 * 1024
PATTERN_NODES = 20000000
PATTERN_READ_FILES = 20000  # pattern-engine.mjs's MAX_READ_FILES and MAX_READ_BYTES
PATTERN_READ_BYTES = 200 * 1024 * 1024


class Limit(Exception):
    pass


def _matcher(m):
    """A compiled string matcher (pattern-engine.mjs's str())."""
    fold = (lambda s: s.lower()) if m.get("ignore_case") else (lambda s: s)
    op = next(k for k in m if k != "ignore_case")
    v = m[op]
    if op in ("any", "all"):
        parts = [_matcher(x) for x in v]
        return (lambda s: any(p(s) for p in parts)) if op == "any" else (lambda s: all(p(s) for p in parts))
    if op == "not":
        inner = _matcher(v)
        return lambda s: not inner(s)
    if op == "capitalized":
        return lambda s: s[:1].isascii() and s[:1].isupper()
    if op == "in":
        wanted = {fold(x) for x in v}
        return lambda s: fold(s) in wanted
    w = fold(v)
    if op == "equals":
        return lambda s: fold(s) == w
    if op == "prefix":
        return lambda s: fold(s).startswith(w)
    if op == "suffix":
        return lambda s: fold(s).endswith(w)
    if op == "contains":
        return lambda s: w in fold(s)
    lower = lambda c: "a" <= c <= "z"  # noqa: E731
    if op == "word_prefix":
        return lambda s: fold(s).startswith(w) and not lower(s[len(w):len(w) + 1])
    return lambda s: any(not lower(s[i + len(w):i + len(w) + 1]) for i in range(len(s)) if fold(s).startswith(w, i))


def _kind(node):
    if node is None:
        return "none"
    if isinstance(node, ast.Constant):
        if node.value is True:
            return "true"
        if node.value is False:
            return "false"
        if node.value is None:
            return "none"
        if isinstance(node.value, str):
            return "string"
    return "expression"


def _py_query(q):
    """A compiled node matcher: node -> bool."""
    (op, a), = q.items()
    if op == "any":
        parts = [_py_query(x) for x in a]
        return lambda n: any(p(n) for p in parts)
    if op == "call":
        callee = _matcher(a["callee"])
        keywords = [(_matcher(k["name"]), k.get("present", True), k.get("value")) for k in a.get("keywords", [])]

        def call(n):
            if not isinstance(n, ast.Call):
                return False
            f = n.func
            name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
            if not callee(name):
                return False
            for named, present, value in keywords:
                hit = any(k.arg is not None and named(k.arg) and (value is None or _kind(k.value) == value) for k in n.keywords)
                if hit != present:
                    return False
            return True
        return call
    if op == "import":
        source = _matcher(a["from"])
        return lambda n: (isinstance(n, ast.ImportFrom) and source(("." * n.level) + (n.module or ""))) or \
            (isinstance(n, ast.Import) and any(source(x.name) for x in n.names))
    name = _matcher(a["name"])
    return lambda n: isinstance(n, ast.Name) and name(n.id)


def _segments(rel):
    """The folders of a folder-relative path; none at the folder's root (as pattern-engine.mjs)."""
    return [] if rel == "." else rel.split(os.sep)


class _Run:
    def __init__(self, folder):
        self.folder = folder
        self.nodes = 0
        self.read_files = 0
        self.read_bytes = 0
        self.trees = {}

    def tree(self, real):
        if real not in self.trees:
            self.trees[real] = None
            rel = os.path.relpath(real, self.folder)
            if inside(real, self.folder) and real.lower().endswith(LANGUAGES["python"]) and not any(
                    p.startswith(".") for p in rel.split(os.sep)) and os.path.isfile(real) \
                    and os.path.getsize(real) <= PATTERN_FILE_BYTES:
                self.read_files += 1
                self.read_bytes += os.path.getsize(real)
                if self.read_files > PATTERN_READ_FILES or self.read_bytes > PATTERN_READ_BYTES:
                    raise Limit("read limit")
                try:
                    with open(real, "rb") as f:
                        self.trees[real] = ast.parse(f.read(), real)
                except (SyntaxError, ValueError):
                    pass
        return self.trees[real]

    def walk(self, node, visit):
        self.nodes += 1
        if self.nodes > PATTERN_NODES:
            raise Limit("node budget")
        if visit(node) is False:
            return
        for child in ast.iter_child_nodes(node):
            self.walk(child, visit)

    def matches(self, tree, match, outermost=False):
        found = []

        def visit(n):
            if match(n):
                found.append(n)
                return not outermost
            return True
        self.walk(tree, visit)
        return found

    def predicate(self, p):
        (op, a), = p.items()
        if op == "name":
            m = _matcher(a)
            return lambda real: m(os.path.basename(real))
        if op == "segment":
            m = _matcher(a)
            return lambda real: any(m(s) for s in _segments(os.path.relpath(os.path.dirname(real), self.folder)))
        if op in ("has", "lacks"):
            q = _py_query(a)
            want = op == "has"
            return lambda real: self.tree(real) is not None and bool(self.matches(self.tree(real), q)) == want
        if op == "not":
            inner = self.predicate(a)
            return lambda real: not inner(real)
        parts = [self.predicate(x) for x in a]
        return (lambda real: all(x(real) for x in parts)) if op == "all" else (lambda real: any(x(real) for x in parts))


def run_pattern_py(envelope, files):
    """(exit code, ESLint-shaped JSON, stderr line) of a Python rule on the given files, relative to the current folder."""
    rule, check_id = envelope["rule"], envelope["check_id"]
    folder = os.path.realpath(os.getcwd())
    run = _Run(folder)
    name = _matcher(rule["files"]["name"]) if "name" in rule["files"] else (lambda s: True)
    where = [run.predicate(p) for p in rule.get("where", [])]
    match = _py_query(rule["report"]["node"])
    results, unparsed, judged = [], 0, []
    try:
        for i, f in enumerate(files):
            real = os.path.realpath(os.path.join(folder, f))
            rel = os.path.relpath(real, folder)
            if not inside(real, folder) or any(p.startswith(".") for p in rel.split(os.sep)) \
                    or not real.lower().endswith(tuple(rule["files"]["extensions"])) or not name(os.path.basename(real)):
                continue
            tree = run.tree(real)
            if tree is None:
                unparsed += 1
                continue
            judged.append(i)
            if not all(p(real) for p in where):
                continue
            nodes = run.matches(tree, match, rule["report"].get("outermost", False))
            if rule["report"].get("once"):
                nodes = nodes[:1]
            if nodes:
                results.append({"filePath": real, "messages": [{"ruleId": check_id, "severity": 2, "line": n.lineno}
                                                               for n in nodes]})
    except (Limit, RecursionError) as error:
        return 2, "", "capped: %s" % error
    if not results and unparsed:
        return 2, "", "error: %d file(s) the parser cannot read" % unparsed
    return (1 if results else 0), json.dumps(results), "checked: %s" % json.dumps(judged)


def valid(check):
    """The check as this script knows it, or None: only the known fields, a known tool or coded name, its one result
    kind, plain names, a list of folders."""
    if not isinstance(check, dict):
        return None
    kind = check.get("kind")
    if kind == "tool":
        if set(check) - COMMON_KEYS - {"tool", "rule_filter", "by_message"} or not isinstance(check.get("tool"), str) \
                or check["tool"] not in TOOLS \
                or check.get("result") != TOOLS[check["tool"]][0]:
            return None
        rules = check.get("rule_filter", [])
        if not isinstance(rules, list) or len(rules) > 500 or not all(isinstance(r, str) and len(r) <= 120 for r in rules):
            return None
        by_message, cut = check.get("by_message", {}), {r[:80] for r in rules}  # its keys: rule ids cut as the server reads them
        if not isinstance(by_message, dict) or not all(
                r in cut and isinstance(ids, list) and len(ids) <= 500 and all(isinstance(i, str) and NAME.fullmatch(i) for i in ids)
                for r, ids in by_message.items()):
            return None
    elif kind == "coded":
        if set(check) - COMMON_KEYS - {"name"} or check.get("name") not in tuple(CODED) or check.get("result") != "exit_code":
            return None
        rules = []
    elif kind == "pattern":
        if set(check) - COMMON_KEYS - {"engine", "rule"} or type(check.get("engine")) is not int \
                or check.get("result") != "exit_code" or not pattern_ok(check.get("rule")) or check.get("engine") != check["rule"]["engine"]:
            return None
        rules = []
    else:
        return None
    folders = check.get("folders")
    if not isinstance(folders, list) or not folders or len(folders) > 50 or not all(isinstance(f, str) for f in folders):
        return None
    if not all(isinstance(check.get(k), str) and NAME.fullmatch(check[k]) for k in ("pack", "check_id")):
        return None
    if "min_version" in check and not floor_ok(check["min_version"]):
        return None
    return {"kind": kind, "tool": check.get("tool"), "result": check.get("result"), "pack": check["pack"], "check_id": check["check_id"], "folders": folders,
            "name": check.get("name"), "rules": rules, "rule": check.get("rule"),
            "by_message": by_message if kind == "tool" else {}, "min_version": check.get("min_version")}


def inside(path, top):
    return path == top or path.startswith(top + os.sep)


def folder_of(top, folder):
    """The folder's real path when it is a folder of the checkout, else None (absolute, `..`, a symlink out)."""
    if not folder or "\0" in folder or "\\" in folder or os.path.isabs(folder) or ".." in folder.split("/"):
        return None
    real = os.path.realpath(os.path.join(top, folder))
    return real if inside(real, top) and os.path.isdir(real) else None


def find_tool(top, folder, relative, executable=True):
    """The executable `relative` (a path such as .venv/bin/ruff) in `folder` or the nearest parent of it up to the checkout
    `top`, or None; any file with executable False. Its real path may be outside the checkout (a symlinked .venv)."""
    here = folder
    while inside(here, top):
        path = os.path.join(here, relative)
        if os.path.isfile(path) and (not executable or os.access(path, os.X_OK)):
            return path
        if here == top:
            break
        here = os.path.dirname(here)
    return None


# ---- min_version: the version of a library the project is on, read from its manifests and its installed copy ----
PACKAGE = re.compile(r"(?:@[A-Za-z0-9][A-Za-z0-9._-]*/)?[A-Za-z0-9][A-Za-z0-9._-]*")
RELEASE = re.compile(r"[0-9]{1,6}(?:\.[0-9]{1,6}){0,3}")
VERSION = re.compile(r"v?(?:([0-9]+)!)?([0-9]+(?:\.[0-9]+)*)(.*)", re.S)
PY_POST = re.compile(r"[-_.]?(?:post|rev|r)(?:[-_.0-9]|$)|-[0-9]", re.I)
PY_PRE = re.compile(r"[-_.]?(?:a|b|c|rc|alpha|beta|pre|preview|dev)[-_.0-9]", re.I)
COMPARATOR = re.compile(r"(\^|~=|~>|~|={1,3}|!=|>=|<=|>|<)?(.+)")
MAX_SPEC = 200
#: Above every minimum: a nightly build (0.0.0-insiders.abc), or an installed copy whose version cannot be read.
NEWEST = (math.inf,)


def version_key(text, python):
    """The version as a tuple that sorts: a pre-release under its release, or None when it is not a version. Two
    pre-releases of a release are equal, since a minimum is always a release."""
    match = VERSION.fullmatch(text)
    if not match:
        return None
    epoch, release, rest = match.groups()
    numbers = [int(n) for n in release.split(".")]
    while numbers and not numbers[-1]:
        numbers.pop()
    if not numbers:
        return NEWEST
    if not rest or rest[0] == "+" or (python and PY_POST.match(rest)):
        final = 1
    elif PY_PRE.match(rest + "0") if python else rest[0] == "-":
        final = 0
    else:
        return None
    return int(epoch or 0), tuple(numbers), final


def floor_ok(floor):
    return isinstance(floor, dict) and set(floor) == {"package", "version"} and all(isinstance(v, str) for v in floor.values()) \
        and len(floor["package"]) <= MAX_SPEC and PACKAGE.fullmatch(floor["package"]) is not None \
        and RELEASE.fullmatch(floor["version"]) is not None and version_key(floor["version"], False) != NEWEST


def lower_bound(spec, python):
    """The lowest version an npm range, a PEP 440 specifier or a Poetry constraint allows (version_key), or None when it
    gives none (`*`, `>=0`, `<5`, a tag, a URL, catalog:)."""
    if not isinstance(spec, str) or len(spec) > MAX_SPEC:
        return None
    lowest = []
    for part in re.split(r"\|\|?", spec):
        part = re.sub(r"([<>=~^])\s+", r"\1", re.split(r"\s-\s", part)[0])  # `4.1 - 4.5` starts at 4.1
        bounds = []
        for clause in re.split(r"[\s,]+", part.strip(" \t,")):
            match = COMPARATOR.fullmatch(clause)
            if not match:
                return None
            sign, text = match.groups()
            if sign in ("<", "<=", "!="):
                continue
            text = re.sub(r"(?:\.[xX*])+$|-0$", "", text)  # npm's >=4.3.0-0 is 4.3.0 and its pre-releases
            if sign == ">" and not python and re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", text):
                head, dot, last = text.rpartition(".")  # npm's >4.2 is >=4.3.0
                text = head + dot + str(int(last) + 1)
            key = version_key(text, python)
            # from 0 up is any version; a 0.0.0 pre-release is a nightly only when it is the version itself
            if key is None or not text.strip("v0.") or (key == NEWEST and sign not in (None, "=", "==", "===")):
                return None
            bounds.append(key)
        if not bounds:
            return None
        lowest.append(max(bounds))
    return min(lowest)


def same_name(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def table(data, *keys):
    """The table at the path `keys` of a manifest, or {}."""
    for key in keys:
        data = data.get(key) if isinstance(data, dict) else None
    return data if isinstance(data, dict) else {}


def npm_specs(data, package):
    """The constraints package.json puts on the package, each a range or None (another package under its name)."""
    for section in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
        if package in table(data, section):
            spec = data[section][package]
            spec = spec.strip() if isinstance(spec, str) else ""
            if spec.startswith("npm:"):
                name, _, spec = spec[4:].rpartition("@")
                spec = spec if name == package else None
            elif spec.startswith("workspace:"):
                spec = spec[10:]
            yield spec


def python_specs(data, package):
    """The constraints pyproject.toml puts on the package: PEP 621 and PEP 735 requirements, uv's, PDM's, Poetry's."""
    lists = [table(data, "project").get("dependencies"), table(data, "tool", "uv").get("dev-dependencies")]
    for groups in (table(data, "project", "optional-dependencies"), table(data, "dependency-groups"),
                   table(data, "tool", "pdm", "dev-dependencies")):
        lists += groups.values()
    for line in (r for one in lists if isinstance(one, list) for r in one if isinstance(r, str)):
        match = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:\[[^\]]*\])?([^;]*)", line)
        if match and same_name(match.group(1)) == same_name(package):
            yield match.group(2).strip(" ()")
    poetry = table(data, "tool", "poetry")
    groups = [poetry] + [g for g in table(poetry, "group").values() if isinstance(g, dict)]
    for entries in [table(g, "dependencies") for g in groups] + [table(poetry, "dev-dependencies")]:
        for name, value in entries.items():
            if same_name(name) == same_name(package):
                for one in value if isinstance(value, list) else [value]:
                    yield one.get("version") if isinstance(one, dict) else one


def folders_up(folder, top):
    while inside(folder, top):
        yield folder
        if folder == top:
            return
        folder = os.path.dirname(folder)


def installed_version(folder, top, package, python, read_manifest):
    """The version_key of the package's nearest installed copy (NEWEST when it cannot be read), or None: no copy, or one a
    symlink takes out of the checkout, which is never read."""
    for here in folders_up(folder, top):
        if not python:
            manifest = os.path.join(here, "node_modules", package, "package.json")
            if not inside(os.path.realpath(manifest), top):
                return None
            if os.path.lexists(manifest):
                data = read_manifest(manifest, top) or {}
                version = data.get("version")
                known = data.get("name") == package and isinstance(version, str) and len(version) <= MAX_SPEC
                return known and version_key(version, False) or NEWEST
            continue
        lib, found = os.path.join(here, ".venv", "lib"), []
        if not inside(os.path.realpath(lib), top):
            return None
        for site in glob.glob(os.path.join(glob.escape(lib), "python*", "site-packages")):
            if not inside(os.path.realpath(site), top):
                return None
            for entry in os.listdir(site):
                name, _, version = entry[:-len(".dist-info")].rpartition("-")
                if entry.endswith(".dist-info") and same_name(name) == same_name(package):
                    found.append(version_key(version, True))
        if found:
            return max(key or NEWEST for key in found)
    return None


@functools.lru_cache(maxsize=None)
def project_versions(folder, top, package, python):
    """(the highest lower bound the nearest manifest naming the package puts on it, whether each of its constraints on it has
    one, the installed copy's version), each version a version_key or None."""
    read_manifest = load_packs()["read_manifest"]
    bounds = []
    for here in folders_up(folder, top):
        path = os.path.join(here, "pyproject.toml" if python else "package.json")
        data = read_manifest(path, top)
        if isinstance(data, dict):
            bounds = [lower_bound(s, python) for s in (python_specs if python else npm_specs)(data, package)]
        elif os.path.lexists(path):  # not readable: it may name the package, so a manifest above it proves nothing
            bounds = [None]
        if bounds:
            break
    return max((b for b in bounds if b is not None), default=None), None not in bounds, \
        installed_version(folder, top, package, python, read_manifest)


def under_floor(check, folder, top):
    """Whether the folder's project is on a version of the check's min_version package older than it. False when the check
    has none, or when the project's version cannot be told."""
    if check["min_version"] is None:
        return False
    try:
        bound, sure, copy = project_versions(folder, top, check["min_version"]["package"], is_python(check))
    except OSError:
        return False
    floor = version_key(check["min_version"]["version"], False)
    if bound is not None and bound >= floor:
        return False
    if copy is not None:
        return copy < floor
    return bound is not None and sure


def child_env():
    return {k: v for k, v in os.environ.items() if not k.upper().startswith("ERGANA")}


def git(top, args, timeout=20):
    try:
        r = subprocess.run(["git", "-C", top] + args, capture_output=True, timeout=timeout, env=child_env())
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def base_of(top):
    """The commit the push starts from: the merge-base of HEAD with the upstream branch, else with the default branch.
    None when there is none."""
    return start_of(top)[1]


def start_of(top):
    """(the ref base_of compares HEAD with, the commit it gives), or (None, None)."""
    ref = git(top, ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}"])
    refs = [ref.decode().strip()] if ref and ref.strip() else []
    if not refs:
        head = git(top, ["symbolic-ref", "--short", "refs/remotes/origin/HEAD"])
        refs = ([head.decode().strip()] if head and head.strip() else []) + ["origin/main", "origin/master", "main", "master"]
    for r in refs:
        found = git(top, ["merge-base", r, "HEAD"])
        if found and found.strip():
            return r, found.decode().strip()
    return None, None


def ignored(name):
    """Whether the file is under a folder no check reads."""
    return bool(SKIP_DIRS & set(name.split("/")))


def changed_files(top, base=False):
    """The files the push changes, repo-relative: between `base` (base_of(top) when not given) and HEAD, deletions left
    out, nothing under the ignored folders. With no base, every tracked file."""
    base = base_of(top) if base is False else base
    raw = git(top, ["diff", "--name-only", "-z", "--diff-filter=ACMRT", base, "HEAD"]) if base else \
        git(top, ["ls-files", "-z"])
    names = sorted(n for n in (raw or b"").decode("utf-8", "replace").split("\0") if n)
    return [n for n in names if not ignored(n)]


def _ranges(spans):
    """Sorted, merged (starts, ends) of inclusive (first, last) spans."""
    starts, ends = [], []
    for a, b in sorted(spans):
        if ends and a <= ends[-1] + 1:
            ends[-1] = max(ends[-1], b)
        else:
            starts.append(a)
            ends.append(b)
    return starts, ends


HUNK = re.compile(r"@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def parse_changed_lines(text):
    """({path: None (every line) or (starts, ends) of the added or changed lines}, {renamed path: its old path}) of a
    `git diff -U0` text, or None when a path is quoted (the text cannot be read with certainty)."""
    found, moved, name, spans, hunks, renamed = {}, {}, None, [], False, None

    def close():
        if name is not None:
            found[name] = None if not (hunks or renamed) else _ranges(spans)
            if renamed:
                moved[name] = renamed

    for line in text.split("\n"):
        if line.startswith("diff --git "):
            close()
            spans, hunks, renamed, name = [], False, None, None
            rest = line[len("diff --git "):]
            if rest.startswith('"') or ' "' in rest:
                return None
            if rest.startswith("a/"):
                rest = rest[2:]
                n = (len(rest) - 3) // 2
                if n > 0 and rest[n:n + 3] == " b/" and rest[:n] == rest[n + 3:]:
                    name = rest[:n]
        elif line.startswith("@@"):  # a hunk's content lines all start with +, - or a space
            hunks = True
            m = HUNK.match(line)
            if m:
                c, d = int(m.group(1)), int(m.group(2) if m.group(2) is not None else 1)
                spans.append((c, c + d - 1) if d else (c, c + 1))  # a deletion marks the line before and the line after
        elif hunks:
            continue
        elif line.startswith("+++ "):
            target = line[4:].rstrip("\t")
            if target.startswith('"'):
                return None
            name = target[2:] if target.startswith("b/") else None  # /dev/null: a deleted file, nothing to name
        elif line.startswith("rename from "):  # quoted, the "diff --git" line was too
            renamed = line[len("rename from "):]
        elif line.startswith("rename to "):
            target = line[len("rename to "):]
            if target.startswith('"'):
                return None
            name = target
    close()
    return found, moved


def changed_lines(top, base, files, timeout):
    """parse_changed_lines' answer for the lines the push adds or changes since `base`, or None when they
    cannot be known: the diff failed, timed out, was cut at its cap, or names a quoted path."""
    # the working tree against the base: the tools read the working tree, so uncommitted edits count as changed
    argv = ["git", "-C", top, "-c", "core.quotePath=false", "--literal-pathspecs", "diff", "-U0", "--inter-hunk-context=0", "-M",
            "--text", "--no-relative", "--no-color", "--no-ext-diff", "--no-textconv", "--src-prefix=a/", "--dst-prefix=b/",
            base, "--"] + files
    code, out, _err, timed_out, cut = run(argv, top, timeout)
    if code != 0 or timed_out or cut:
        return None
    return parse_changed_lines(out)


def in_changed(finding, lines):
    """Whether a finding (file, line, _end) touches a line the push changed. What cannot be placed counts as changed."""
    path, line = finding.get("file"), finding.get("line")
    if path not in lines or lines[path] is None or line is None:
        return True
    starts, ends = lines[path]
    i = bisect.bisect_right(starts, finding.get("_end") or line) - 1
    return i >= 0 and ends[i] >= line


def load_packs():
    """packs.py beside this script, loaded by its path: `python3 -I` keeps this folder off sys.path."""
    path = os.path.join(HERE, "packs.py")
    scope = {"__name__": "ergana_packs"}
    with open(path, encoding="utf-8") as f:
        exec(compile(f.read(), path, "exec"), scope)  # no __pycache__ in the plugin's folder
    return scope


def nearest_project(top, name, known, project_file="package.json"):
    """The repo-relative folder of the nearest `project_file` above the file `name` within the checkout (`.` for the
    root), or None. `known` maps (file name, folder) of the folders already looked at to whether they hold one."""
    parts = name.split("/")[:-1]
    while True:
        folder = "/".join(parts) or "."
        key = (project_file, folder)
        if key not in known:
            path = os.path.join(top, *parts, project_file)
            known[key] = os.path.isfile(path) and inside(os.path.realpath(path), top)
        if known[key]:
            return folder
        if not parts:
            return None
        parts.pop()


def with_also(top, files, also):
    """`files` and those of `also` (repo-relative) that are there to check, sorted."""
    more = [n for n in also if isinstance(n, str) and not ignored(n) and os.path.isfile(os.path.join(top, n))]
    return sorted(set(files) | set(more))


def names_in(top, args, ends):
    """The set of names git prints with `-z`, or None when it fails or runs out of time."""
    told = git_within(top, args, ends)
    return None if told is None or told[0] != 0 else {n for n in told[1].split("\0") if n}


def once_committed(top, ref, base, files, also, ends):
    """The files the push will change once those of `also` are committed, or None when that cannot be told from here: a new
    file beside a deleted one may be a rename, which git sees only once it is committed, and a file taken out of the index but
    still on disk (`git rm --cached`) may leave the push or come back into it."""
    gone = {n for n in also if not os.path.lexists(os.path.join(top, n))}
    held = names_in(top, ["ls-tree", "-r", "-z", "--name-only", "--full-tree", "HEAD"], ends)
    kept = names_in(top, ["ls-files", "-z", "--full-name"], ends)
    if kept is None or (set(also) & (held or set())) - gone - kept:
        return None
    if base is None:
        return with_also(top, files, also)
    branch = git_within(top, ["symbolic-ref", "--short", "HEAD"], ends)
    if branch is None or (branch[0] == 0 and branch[1].strip() == ref):
        return files if branch else None  # the branch is its own start (no remote yet): a push of it has nothing to compare
    differs = names_in(top, ["diff", "--name-only", "-z", "--no-renames", "--no-relative", base], ends)
    if held is None or differs is None:
        return None
    new = set(also) - gone - held
    if new and not gone:
        for start in (base, trunk_base(top, base, ends)):
            before = names_in(top, ["diff", "--name-only", "-z", "--no-renames", "--diff-filter=D", start, "HEAD"], ends) \
                if start else set()
            if before is None:
                return None
            gone |= before
    if new and gone:
        return None
    # a file the commit brings back to what the base holds is no longer the push's
    return [n for n in with_also(top, files, also) if n not in also or n in new or n in differs and n not in gone]


def project_folders(top, packs, also=(), whole=True):
    """The push's projects, for before_edit's `pack_folders`: for each pack on (`packs`, from plugin_settings'
    `rule_packs`) and each file the push changes, the repo-relative folder of the nearest file the pack's `applies_to`
    names (package.json, pyproject.toml) above it within the checkout (`.` for the root), kept only when the pack
    applies to it, once each, sorted, at most MAX_FOLDERS. Never an absolute path (DR-0314.D1). `also`: files about to be
    committed; not `whole`: which ones is not known, so every tracked file counts."""
    top = os.path.realpath(top)
    shared = load_packs()
    rules = [r for r in map(shared["rule_of"], packs if isinstance(packs, list) else []) if r is not None]
    if not rules:
        return []
    applies = shared["applies"]
    known, found = {}, set()
    for name in with_also(top, changed_files(top) if whole else changed_files(top, None), also):
        for rule in rules:
            folder = nearest_project(top, name, known, rule["file"])
            if folder is not None and applies(top, rule, folder):
                found.add(folder)
    return sorted(found)[:MAX_FOLDERS]


def manager_of(folder, top):
    """The package manager of the folder: the first lockfile found in it or a parent up to the checkout (npm if none)."""
    here = folder
    while inside(here, top):
        for lock, name in LOCKFILES:
            if os.path.isfile(os.path.join(here, lock)):
                return name
        if here == top:
            break
        here = os.path.dirname(here)
    return "npm"


def command(check, manager, files, tool=None):
    """The command line for a check: a template only; no server string reaches it but the files from git. `tool` is the
    path find_tool found for a check that runs a program of the project (Ruff, Squawk); Squawk reads each file argument as
    a glob pattern, so each is escaped."""
    if check["tool"] == "squawk":
        return [tool] + SQUAWK_FLAGS + ["--"] + [glob.escape(f) for f in files]
    if check["tool"] == "ruff":
        return [tool] + RUFF_FLAGS + ["--"] + files
    if check["kind"] == "coded":
        return ["node", os.path.join(HERE, "pack-checks", check["name"] + ".mjs"), "--"] + files
    if check["kind"] == "pattern":
        if check["rule"]["language"] == "python" and check["rule"]["engine"] <= 5:
            return [sys.executable, "-I", os.path.abspath(__file__), "pattern", "--"] + files
        if check["rule"]["language"] == "sql":
            return ["node", ENGINE_SQL, "--"] + files
        return ["node", ENGINE_JS, "--"] + files
    lead = ["npm", "exec", "--no", "--", "eslint"] if manager == "npm" else [manager, "exec", "eslint"]
    return lead + ESLINT_FLAGS + ["--"] + files


def run(argv, cwd, timeout, given=None, cap=MAX_STDOUT):
    """(exit code, stdout, stderr, timed out, cut) of argv in cwd, with no shell, in its own process group, stdout cut at
    `cap` bytes and stderr at 1 MB (cut: whether either was). `given` (bytes) is written to its stdin, else stdin is
    empty. The exit code is None when the program does not exist."""
    try:
        p = subprocess.Popen(argv, cwd=cwd, env=child_env(), stdin=subprocess.DEVNULL if given is None else subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    except OSError:
        return None, "", "", False, False
    if given is not None:
        def feed():
            try:
                p.stdin.write(given)
                p.stdin.close()
            except (OSError, ValueError):
                pass
        threading.Thread(target=feed, daemon=True).start()
    boxes, cuts = ([], []), []

    def pump(stream, box, cap):
        kept = bytearray()
        try:
            while True:
                chunk = stream.read(65536)
                if not chunk:
                    break
                if len(chunk) > cap - len(kept):
                    cuts.append(True)
                if len(kept) < cap:
                    kept += chunk[:cap - len(kept)]
        except (OSError, ValueError):
            pass
        box.append(bytes(kept))

    threads = [threading.Thread(target=pump, args=(s, b, c), daemon=True)
               for s, b, c in ((p.stdout, boxes[0], cap), (p.stderr, boxes[1], MAX_OUTPUT))]
    for t in threads:
        t.start()
    timed_out = False
    try:
        p.wait(timeout=max(timeout, 0.01))
    except subprocess.TimeoutExpired:
        timed_out = True
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            p.kill()
        p.wait()
    for t in threads:
        t.join(2)
    out, err = ((b[0] if b else b"").decode("utf-8", "replace") for b in boxes)
    return p.returncode, out, err, timed_out, bool(cuts)


UNCONFIGURED = "no matching configuration was supplied"


def eslint_entries(data):
    """(entries, not_linted) of an ESLint JSON result: entries are (path, rule id, line, message, fatal, end line), one per message;
    not_linted is True when some file had no configuration (its only message says so: it is left out) and no file was
    linted. None when the data is not that JSON."""
    if not isinstance(data, list):
        return None
    entries, linted, unconfigured = [], 0, 0
    for entry in data:
        if not isinstance(entry, dict) or not isinstance(entry.get("messages"), list):
            continue
        messages = [m for m in entry["messages"] if isinstance(m, dict)]
        if len(messages) == 1 and isinstance(messages[0].get("message"), str) and UNCONFIGURED in messages[0]["message"]:
            # linting CSS is the project's choice (@eslint/css): an unconfigured .css file is left out, never a missing tool
            unconfigured += not str(entry.get("filePath", "")).lower().endswith(".css")
            continue
        linted += 1
        for m in messages:
            entries.append((entry.get("filePath"), m.get("ruleId"), m.get("line"), m.get("message"), m.get("fatal") is True,
                            m.get("endLine")))
    return entries, bool(unconfigured and not linted)


def ruff_entries(data):
    """(entries, False) of Ruff's JSON list: (filename, code, location.row, message, fatal, end_location.row) per entry, fatal (and with no
    rule id, so never a finding) when the code is invalid-syntax or missing. None when the data is not that JSON."""
    if not isinstance(data, list):
        return None
    entries = []
    for entry in data:
        if not isinstance(entry, dict):
            continue
        code = entry.get("code")
        fatal = not isinstance(code, str) or not code or code == "invalid-syntax"
        location, end_location = entry.get("location"), entry.get("end_location")
        entries.append((entry.get("filename"), None if fatal else code,
                        location.get("row") if isinstance(location, dict) else None, entry.get("message"), fatal,
                        end_location.get("row") if isinstance(end_location, dict) else None))
    return entries, False


def squawk_entries(data):
    """(entries, False) of Squawk's JSON list: (file, rule_name, line + 1, message, fatal, None) per entry (Squawk counts lines
    from 0), fatal (and with no rule id, so never a finding) when the rule is syntax-error or missing: "file" for a
    syntax error that names its file, which Squawk then left unread (it reports nothing else of it). None when the data
    is not that JSON."""
    if not isinstance(data, list):
        return None
    entries = []
    for entry in data:
        if not isinstance(entry, dict):
            continue
        rule = entry.get("rule_name")
        fatal = not isinstance(rule, str) or not rule or rule == "syntax-error"
        if rule == "syntax-error" and isinstance(entry.get("file"), str) and entry["file"]:
            fatal = "file"  # that file alone is unread
        line = entry.get("line")
        entries.append((entry.get("file"), None if fatal else rule,
                        line + 1 if isinstance(line, int) and not isinstance(line, bool) else None, entry.get("message"), fatal,
                        None))
    return entries, False


#: One reader per result kind: it maps the tool's output to entries; the rest (path, message, line, filter) is shared.
READERS = {"eslint_json": eslint_entries, "ruff_json": ruff_entries, "squawk_json": squawk_entries}


def names(item_id, message):
    """Whether `message` names the pack item `item_id` as a whole word (the server's _names)."""
    return re.search(r"(?<![\w-])%s(?![\w-])" % re.escape(item_id), message) is not None


def findings_of(kind, text, top, folder, rules, by_message=None):
    """(findings, fatal, not_linted, unread) of a tool's JSON output, or None when the output is not that kind's JSON;
    unread holds the files a parse error of their own left unread, fatal is any other parse error. A finding is
    an entry with a rule id the filter keeps (judge caps them); one of a `by_message` rule (a rule several pack items
    share, which the project's own config may use too) only when its message names one of the rule's items, as the
    server files it. The file is repo-relative, and only when its real path is inside the checkout. Nothing else of the
    output is kept."""
    try:
        read = READERS[kind](json.loads(text))
    except ValueError:
        return None
    if read is None:
        return None
    entries, not_linted = read
    found, fatal, unread = [], False, set()
    for path, rule, line, message, is_fatal, end in entries:
        if is_fatal == "file":
            unread.add(path)
        else:
            fatal = fatal or is_fatal
        if not isinstance(rule, str) or not rule or (rules and rule not in rules):
            continue
        item = {"rule_id": rule[:80], "message": (message if isinstance(message, str) else "")[:200]}
        ids = (by_message or {}).get(item["rule_id"])  # the rule id as the server reads it, cut
        if ids is not None and not any(names(i, item["message"]) for i in ids):
            continue
        if isinstance(path, str) and path:
            real = os.path.realpath(path if os.path.isabs(path) else os.path.join(folder, path))
            if inside(real, top):
                item["file"] = os.path.relpath(real, top).replace(os.sep, "/")
        if isinstance(line, int) and not isinstance(line, bool) and 1 <= line <= 10000000:
            item["line"] = line
            if isinstance(end, int) and not isinstance(end, bool) and line < end <= 10000000:
                item["_end"] = end  # for judge's split by changed lines: never leaves the script
        found.append(item)
    return found, fatal, not_linted, unread


NOT_ENABLED = re.compile(r"^rule not found or not enabled: (.+)$", re.M)
#: The server's bound on a result's unrun_rules (its _RULE_COUNTS_MAX too).
MAX_UNRUN = 500


def eslint_unchecked(text, top, folder):
    """(not checked, any checked) of ESLint's JSON: not checked lists {"file", "reason"} of each linted file with a fatal
    message (a parse error, a file the type checker cannot find), the file repo-relative and its absolute path left out of
    the reason; any checked is whether another linted file had none. ([], False) when the text is not that JSON."""
    try:
        data = json.loads(text)
    except ValueError:
        return [], False
    unchecked, checked = [], False
    for entry in data if isinstance(data, list) else []:
        messages = entry.get("messages") if isinstance(entry, dict) else None
        if not isinstance(messages, list):
            continue
        messages = [m for m in messages if isinstance(m, dict)]
        if len(messages) == 1 and UNCONFIGURED in str(messages[0].get("message")):
            continue  # not linted: eslint_entries leaves it out
        fatal = next((m for m in messages if m.get("fatal") is True), None)
        path = entry.get("filePath")
        if fatal is None:
            checked = True
            continue
        if not isinstance(path, str) or not path:
            continue
        real = os.path.realpath(path if os.path.isabs(path) else os.path.join(folder, path))
        if not inside(real, top):
            continue
        rel = os.path.relpath(real, top).replace(os.sep, "/")
        reason = str(fatal.get("message") or "").replace(path, rel).replace(real, rel)
        unchecked.append({"file": rel, "reason": " ".join(reason.split())[:200]})
    return unchecked, checked


def run_eslint(check, folder, top, files, deadline):
    """(exit code, stdout, stderr, timed out, rules not run) of an ESLint check. With the project's ESLint installed
    (node_modules/.bin/eslint in the folder or a parent, or Yarn PnP's .pnp.cjs), pack-checks/eslint-run.mjs runs only
    the check's rules with it; it answers exit 3 when that ESLint has no flat config or ruleFilter, and the command line
    runs instead, with the whole config, where the `ergana/*` rules (eslint-ergana.mjs) do not exist: they are not run.
    Rules eslint-run.mjs ran on no file are not run too, named on its stderr beside problems (exit 1) or without (exit 2,
    which judge reads as tool_missing)."""
    manager = manager_of(folder, top)
    pnp = manager == "yarn" and find_tool(top, folder, ".pnp.cjs", executable=False)
    lead = ["yarn", "node"] if pnp else ["node"] if find_tool(top, folder, os.path.join("node_modules", ".bin", "eslint")) \
        else None
    if lead:
        code, out, err, timed_out, _cut = run(lead + [ESLINT_RUN, "--"] + files, folder, deadline - time.monotonic(),
                                        json.dumps({"rules": check["rules"]}).encode())
        if code != 3 or timed_out:
            unrun = NOT_ENABLED.search(err) if code in (1, 2) else None  # the rules on stderr, findings or not
            return code, out, err, timed_out, unrun.group(1).split() if unrun else []
    code, out, err, timed_out, _cut = run(command(check, manager, files), folder, deadline - time.monotonic())
    return code, out, err, timed_out, [r for r in check["rules"] if r.startswith("ergana/")]


def ruff_settings(tool, folder, f, deadline, known={}):
    """(exit code, stdout, timed out) of `ruff check --show-settings` for one file, asked once a push."""
    if (folder, f) not in known:
        code, out, _err, timed_out, _cut = run([tool] + RUFF_SETTINGS + [f], folder, deadline - time.monotonic())
        if timed_out:
            return code, out, True
        known[folder, f] = code, out, False
    return known[folder, f]


def ruff_unrun(check, tool, folder, files, deadline):
    """(rules the project's Ruff enables for none of the changed files, timed out) of a Ruff check with a rule_filter whose
    run passed. `ruff check --show-settings --force-exclude -- <file>` (one call per folder of the files, the first file of
    it that Ruff answers for, stopping once every rule is found) lists the rules enabled for that file as
    `linter.rules.enabled`. A call that exits non-zero (a file the project excludes, a configuration Ruff cannot read)
    proves nothing for that file, so the folder's next file is asked; one that exits 0 without that list (another Ruff
    version's output) proves nothing for its folder."""
    unrun = set(check["rules"])
    read = set()
    for f in files:
        if posixpath.dirname(f) in read:
            continue
        code, out, timed_out = ruff_settings(tool, folder, f, deadline)
        if timed_out:
            return unrun, True
        if code != 0:  # not launched, or a file the project excludes
            continue
        read.add(posixpath.dirname(f))
        block = RUFF_ENABLED.search(out)
        if block:
            unrun -= set(RUFF_CODE.findall(block.group(1)))
        if not unrun:
            break
    return unrun, False


#: The line an engine of ours names the files it judged on (checkedLine in pack-checks/lib/files.mjs).
CHECKED = re.compile(r"^checked: (\[[\d, ]*\])$", re.M)
#: A comment that turns a tool's rule off holds one of these words: its alert is hidden, not fixed.
SILENCED = re.compile(rb"eslint|noqa|ruff|squawk", re.I)
MAX_CHECKED = 100
MAX_CHECKED_PATH = 300
#: Seconds a push's proofs may take, after its checks (Ruff showing which files it lints with every rule) and before them
#: (git naming the files not as pushed): past them the other files are not named.
PROOF = 2


def ruff_checked(check, tool, folder, files, deadline):
    """The files Ruff lints with every rule of the filter: none the project excludes, each folder's settings (those of
    one of its files) enabling them all and no per-file ignore naming one."""
    if deadline - time.monotonic() <= 0:
        return []
    code, out, _err, timed_out, cut = run([tool, "check", "--show-files", "--force-exclude", "--"] + files, folder,
                                          deadline - time.monotonic())
    if code != 0 or timed_out or cut:
        return []
    linted = set(out.splitlines())
    held, proven = {}, []
    for f in files:
        if os.path.join(folder, f) not in linted:
            continue
        where = posixpath.dirname(f)
        if where not in held:
            code, out, timed_out = ruff_settings(tool, folder, f, deadline)
            if timed_out:
                break
            enabled, ignores = RUFF_ENABLED.search(out), RUFF_IGNORES.search(out)
            held[where] = code == 0 and bool(enabled and ignores) and "\nlinter.exclude = []\n" in out \
                and set(check["rules"]) <= set(RUFF_CODE.findall(enabled.group(1))) \
                and not set(check["rules"]) & set(RUFF_CODE.findall(ignores.group(1)))
        if held[where]:
            proven.append(f)
    return proven


def judged_files(check, out, err, tool, folder, files, deadline):
    """The files of a finished check that every rule of it read: named by our own engines (CHECKED), proven for Ruff and
    Squawk. Nothing for a tool run with no rule_filter, ESLint's command line or a Squawk configuration, which may
    turn a rule or a file off, nor for a rule split by message: its being on does not say each message still is."""
    if check["by_message"]:
        return []
    if check["kind"] != "tool" or check["tool"] == "eslint":
        said = CHECKED.search(err)
        return [files[i] for i in json.loads(said.group(1)) if i < len(files)] if said else []
    if not check["rules"]:
        return []
    entries = READERS[check["result"]](json.loads(out))[0]
    unread = [path for path, _rule, _line, _message, fatal, _end in entries if fatal]
    if not all(isinstance(path, str) and path for path in unread):
        return []
    unread = {os.path.realpath(os.path.join(folder, path)) for path in unread}
    files = [f for f in files if os.path.realpath(os.path.join(folder, f)) not in unread]
    if check["tool"] == "ruff":
        return ruff_checked(check, tool, folder, files, deadline) if files else []
    here = folder
    while not os.path.lexists(os.path.join(here, ".squawk.toml")):
        if here == os.path.dirname(here):
            return files
        here = os.path.dirname(here)
    return []


def plain_path(path):
    """Whether the server takes `path` as a repo-relative path (its safe_path), in the length a finding's file may have."""
    return bool(path.strip()) and len(path) <= MAX_CHECKED_PATH and not re.match(r"[/~\\]|[A-Za-z]:", path) \
        and min(path) >= " " and ".." not in path.replace("\\", "/").split("/")


def file_hashes(check, files, top, folder, pushed):
    """checked_files: the sha256 of each of `files` as a finding names it (findings_of's `file`), sorted, MAX_CHECKED at
    most. Only files of `pushed`; for a tool, none whose text may turn a rule off (SILENCED)."""
    hashes = set()
    for f in files:
        real = os.path.realpath(os.path.join(folder, f))
        path = os.path.relpath(real, top).replace(os.sep, "/")
        if path not in pushed or not plain_path(path):
            continue
        if check["kind"] == "tool":
            try:
                with open(real, "rb") as source:
                    if SILENCED.search(source.read()):
                        continue
            except OSError:
                continue
        hashes.add(hashlib.sha256(path.encode()).hexdigest())
    return sorted(hashes)[:MAX_CHECKED]


def add_checked(result, check, files, top, folder, pushed):
    """Gives a finished result its checked_files, which let the server read an old alert as fixed: only a pass or a
    failure whose finding lists are whole."""
    if result["outcome"] in ("passed", "failed") and max(result["finding_count"], result.get("older_count", 0)) <= MAX_FINDINGS:
        hashes = file_hashes(check, files, top, folder, pushed)
        if hashes:
            result["checked_files"] = hashes


#: The server's bound on a result's rule_counts entries (_RULE_COUNTS_MAX).
MAX_RULE_COUNTS = 500


def rule_counts(found):
    """{rule_id: findings} of `found`, the MAX_RULE_COUNTS rules with the most first."""
    return dict(collections.Counter(f["rule_id"] for f in found).most_common(MAX_RULE_COUNTS))


def judge(check, code, out, err, top, folder, lines=None, files=(), notes=None, deadline=None):
    """(outcome, findings, finding_count, older, older_count, rule_counts) of a finished run. The count is after the rule
    filter, before the cap, and so is rule_counts (server#4026: {rule_id: findings}, the MAX_RULE_COUNTS rules with the most,
    on a failed result only, else None). With `lines` (lines_for's answer) a failed result's findings are split once, uncapped: the findings and the
    count are those on changed lines, older and older_count the others; older is None when the lines are not known.
    Squawk on `files`: a file it cannot parse (psql's :VAR) adds the note `unparsed` to `notes` and the others are
    judged; the check is an error only when it could read none of them. Its NEW_TABLE_RULES findings on a statement of
    a table the same file created before it, or proves empty, are dropped, and INDEX_RULE's on a partitioned parent
    (new_table_spans, before `deadline`)."""
    def failed(found):
        found = found[:MAX_COUNT]
        if lines is None:
            return "failed", clean(found[:MAX_FINDINGS]), len(found), None, 0, rule_counts(found)
        changed = [f for f in found if in_changed(f, lines)]
        older = [f for f in found if not in_changed(f, lines)]
        return ("failed", clean(changed[:MAX_FINDINGS]), len(changed), clean(older[:MAX_FINDINGS]), len(older),
                rule_counts(changed))

    if code is None or code == 127:
        return "tool_missing", [], 0, None, 0, None
    if check["kind"] in ("coded", "pattern"):
        if code == 0:
            return "passed", [], 0, None, 0, None
        if code == 1:
            read = findings_of("eslint_json", out, top, folder, [])
            found = read[0] if read else []
            if check["kind"] == "pattern":  # the check's id, the file and the line: nothing of what matched
                found = [dict({k: v for k, v in f.items() if k in ("file", "line", "_end")}, rule_id=check["check_id"],
                              message="") for f in found]
            # a crash exits 1 too: never a refusal
            return failed(found) if found else ("error", [], 0, None, 0, None)
        return ("tool_missing" if code == 2 and "tool_missing" in err else "error"), [], 0, None, 0, None
    read = findings_of(check["result"], out, top, folder, check["rules"], check["by_message"]) if code in (0, 1) else None
    if read is not None:
        found, fatal, not_linted, unread = read
        if unread and len(unread) < len(files) and notes is not None:  # some files read: they stand, the others are a note
            notes.append("unparsed")
        elif unread:
            fatal = True
        if found and check["tool"] == "squawk":
            spans = new_table_spans(found, top, folder, deadline)
            found = [f for f in found if not on_new_table(f, spans)]
        if code == 1 and found:
            return failed(found)
        # a parse error is no pass; nothing linted is no tool
        return ("error" if fatal else "tool_missing" if not_linted else "passed"), [], 0, None, 0, None
    return ("tool_missing" if MISSING.search(out + "\n" + err) else "error"), [], 0, None, 0, None


#: Squawk's rules whose finding is false on a table the same file created before the statement (empty, written by no one
#: else yet): the PostgreSQL pack's idx-create-concurrently-production, alter-add-constraint-not-valid,
#: alter-unique-via-concurrent-index and alter-add-column-volatile-default rule on a large live table. The same holds for a
#: table the file proves empty (sql-engine.mjs's provesEmpty). A table made by CREATE TABLE IF NOT EXISTS may have existed,
#: live and full: it counts as new for MAY_EXIST_RULES only (bench: 15 of their alarms there false to 1 true). Squawk's own
#: --assume-in-transaction is not used: it silences prefer-robust-stmts in every file.
INDEX_RULE = "require-concurrent-index-creation"
NEW_TABLE_RULES = (INDEX_RULE, "constraint-missing-not-valid", "disallowed-unique-constraint",
                   "adding-field-with-default")
MAY_EXIST_RULES = NEW_TABLE_RULES[:2]
#: The third element of a span, and the rules it is for; a span without one is for all NEW_TABLE_RULES.
SPAN_RULES = {"index": (INDEX_RULE,), "exists": MAY_EXIST_RULES, "attach": ("constraint-missing-not-valid",)}
#: Seconds a push may spend looking for partitioned parents in its projects, all its checks together: the time is taken from
#: the checks that follow. Past it an index keeps its alert. With less than PARENTS_LEAST left the project is not read:
#: the engine's run is then cut so short that a large pushed file would lose the answer on its own new tables.
PARENTS = [2.0]
PARENTS_LEAST = 0.5
MAY_BE_EMPTY = re.compile(r"\bcreate\b[^;]*?\btable\b|\bnot\s+null\b", re.I)


def new_table_spans(found, top, folder, deadline):
    """{repo-relative file: [[first, last line]...]} of the statements on a table their file created before them
    or proves empty, [first, last line, "exists"] when it may have existed before, and [first, last line, "index"] of a
    CREATE INDEX that cannot be CONCURRENTLY (sql-engine.mjs's new_tables; the .sql files of `folder` prove a table partitioned)
    or "attach" of a foreign key its partitions already have, validated; asked only for the files of MAY_EXIST_RULES findings
    and of the other NEW_TABLE_RULES findings that hold a CREATE ... TABLE or a NOT NULL.
    Empty when the engine fails or runs out of time: every finding then stays."""
    files = sorted({f["file"] for f in found if f.get("rule_id") in NEW_TABLE_RULES and f.get("file")})
    # the rules whose finding the project's other files may prove false
    indexed = {f["file"] for f in found if f.get("rule_id") in MAY_EXIST_RULES and f.get("file")}
    wanted = []
    for f in files:
        try:
            with open(os.path.join(top, f), "rb") as handle:
                if f in indexed or MAY_BE_EMPTY.search(handle.read(5 * 1024 * 1024).decode("utf-8", "replace")):
                    wanted.append(f)
        except OSError:
            pass
    left = (deadline - time.monotonic()) if deadline is not None else 10.0
    if not wanted or left < 0.05:
        return {}
    given = {"new_tables": wanted, "folder": top}
    if indexed and min(left, PARENTS[0]) >= PARENTS_LEAST:
        given.update(project=os.path.join(top, folder), seconds=PARENTS[0])
        left = min(left, 2 * PARENTS[0] + 1)  # one large file may outlast `seconds`
    began = time.monotonic()
    _code, out, _err, _timed_out, _cut = run(["node", ENGINE_SQL], top, min(left, 30.0), json.dumps(given).encode())
    if "project" in given:
        PARENTS[0] -= time.monotonic() - began
    spans = {}
    for line in out.splitlines():  # each line is a whole answer, the last the fullest: a timeout keeps the one before
        try:
            spans = json.loads(line)
        except ValueError:
            break
    return spans if isinstance(spans, dict) else {}


def on_new_table(finding, spans):
    """Whether a NEW_TABLE_RULES finding's line is inside one of its file's new_table_spans that its rule is in."""
    line, mine, rule = finding.get("line"), spans.get(finding.get("file")), finding.get("rule_id")
    return rule in NEW_TABLE_RULES and isinstance(line, int) and isinstance(mine, list) and any(
        isinstance(s, list) and (len(s) == 2 or (len(s) == 3 and rule in SPAN_RULES.get(s[2], ())))
        and all(isinstance(n, int) for n in s[:2]) and s[0] <= line <= s[1] for s in mine)


def clean(findings):
    """The findings without the fields that never leave the script."""
    return [{k: v for k, v in f.items() if k != "_end"} for f in findings]


def deepest(folders, name):
    """The deepest of the repo-relative `folders` (`.` for the root) that holds the file `name`, or None."""
    held = [f for f in folders if f == "." or name.startswith(f + "/")]
    return max(held, key=lambda f: 0 if f == "." else len(f) + 1) if held else None


def budget_seconds(payload):
    budget = payload.get("budget")
    return float(budget) if isinstance(budget, (int, float)) and not isinstance(budget, bool) and budget > 0 else 0.0


def git_within(top, args, ends):
    """(exit code, stdout) of a git call that must finish before the monotonic time `ends`, or None when it cannot
    run, times out or is cut."""
    left = ends - time.monotonic()
    if left <= 0:
        return None
    code, out, _err, timed_out, cut = run(["git", "-C", top] + args, top, left)
    return None if code is None or timed_out or cut else (code, out)


def trunk_base(top, base, ends):
    """The merge-base of HEAD with the default branch's remote-tracking ref (origin/HEAD, else origin/main, origin/master;
    no local branch, no network), or None when there is none, `base` already has it, or git fails or runs out of time."""
    refs = ["origin/main", "origin/master"]
    named = git_within(top, ["symbolic-ref", "--short", "refs/remotes/origin/HEAD"], ends)
    if named is None:
        return None
    if named[0] == 0 and named[1].strip():
        refs.insert(0, named[1].strip())
    for ref in refs:
        found = git_within(top, ["merge-base", ref, "HEAD"], ends)
        if found is None:
            return None
        if found[0] != 0 or not found[1].strip():
            continue  # no such ref, or no common history: the next one
        trunk = found[1].strip()
        if trunk == base:
            return None
        inside = git_within(top, ["merge-base", "--is-ancestor", trunk, base], ends)
        return trunk if inside is not None and inside[0] == 1 else None
    return None


def _intersect(x, y):
    """The (starts, ends) of the lines both (starts, ends) range lists hold."""
    spans, i, j = [], 0, 0
    while i < len(x[0]) and j < len(y[0]):
        first, last = max(x[0][i], y[0][j]), min(x[1][i], y[1][j])
        if first <= last:
            spans.append((first, last))
        if x[1][i] < y[1][j]:
            i += 1
        else:
            j += 1
    return _ranges(spans)


def merged_out(mine, trunk):
    """The lines in both diffs: `mine` (since the push's base) and `trunk` (since the default branch's merge-base). A path
    missing from `trunk` is identical to the default branch: no changed line, never a missing key (it counts as changed)."""
    kept = {}
    for path, a in mine.items():
        b = trunk.get(path, ([], []))
        kept[path] = b if a is None else a if b is None else _intersect(a, b)
    return kept


def projects_at(top, commit, names, ends):
    """nearest_project's `known` for the files `names` as `commit` holds them, or None when git cannot tell in time."""
    folders = {"."}
    for name in names:
        while "/" in name:
            name = posixpath.dirname(name)
            folders.add(name)
    known = {(m, f): posixpath.normpath(posixpath.join(f, m)) for m in ("package.json", "pyproject.toml") for f in folders}
    found = git_within(top, ["--literal-pathspecs", "ls-tree", "-z", "--name-only", commit, "--"] + sorted(known.values()), ends)
    if found is None or found[0] != 0:
        return None
    held = set(found[1].split("\0"))
    return {key: path in held for key, path in known.items()}


def changed_lines_of(top, base, files, budget, capped):
    """[(lines, moved, projects)] of one diff or two, for lines_for: changed_lines for the changed `files` plus the
    deleted ones (a rename's source must be in the diff to be a rename), or None with no base or no way to know. When the push's base is not the default branch's merge-base with HEAD (the
    branch took the default branch in), only the lines that differ from that merge-base too are kept: the lines the
    default branch brought are not the push's. `projects` is projects_at's answer on the old paths.
    Every git call together takes at most min(10 s, budget / 4)."""
    if base is None:
        return None
    ends = time.monotonic() + min(10, budget / 4)
    deleted = []
    if not capped:
        raw = git(top, ["diff", "--name-only", "-z", "--no-renames", "--diff-filter=D", base, "HEAD"],
                  timeout=max(ends - time.monotonic(), 0.01))
        if raw is None:  # failed or timed out: without the deleted files a rename reads as a new file
            return None
        deleted = [n for n in raw.decode("utf-8", "replace").split("\0") if n]
    left = ends - time.monotonic()
    mine = changed_lines(top, base, files + deleted, left) if left > 0 else None
    if mine is None:
        return None
    diffs = [(base, mine)]
    trunk = trunk_base(top, base, ends)
    raw = (0, "") if capped or trunk is None else \
        git_within(top, ["diff", "--name-only", "-z", "--no-renames", "--diff-filter=D", trunk, "HEAD"], ends)
    left = ends - time.monotonic()
    if trunk is not None and raw is not None and raw[0] == 0 and left > 0:
        gone = [n for n in raw[1].split("\0") if n]
        theirs = changed_lines(top, trunk, list(dict.fromkeys(files + deleted + gone)), left)
        if theirs is not None:
            diffs.append((trunk, theirs))
    return [(lines, moved, projects_at(top, commit, moved.values(), ends) if moved else None)
            for commit, (lines, moved) in diffs]


def coverage(check):
    """(the check's repo-relative folders, `.` for the root, and covers(folder, name, home): whether its run in that folder
    takes the file `name`, whose nearest package.json is in `home`), the one test of which files a check covers."""
    # a Python file goes to the deepest of the check's folders that holds it; any other to its nearest package.json
    # (an sql check routes each file as its language's own checks do: JS, TS, Vue and .sql by package.json, the
    # other code files by folder)
    folders = [posixpath.normpath(n).strip("/") or "." for n in check["folders"]]
    python, sql, extensions = is_python(check), is_sql(check), extensions_of(check)

    def covers(folder, name, home):
        return (folder == "." or name.startswith(folder + "/")) and name.lower().endswith(extensions) \
            and (deepest(folders, name) == folder if python or (sql and name.lower().endswith(SQL_BY_FOLDER))
                 else home in (None, folder))
    return folders, covers


def lines_for(check, diffs):
    """{path: None (every line) or (starts, ends)} of the lines changed for this check (changed_lines_of's `diffs`, None
    when not known): a file moved from a path the check did not cover is checked for the first time, all changed.
    Kept on the check: its folders share the answer."""
    if diffs is None or "lines" in check:
        return check.get("lines")
    folders, covers = coverage(check)
    manifests = ("pyproject.toml",) if is_python(check) else ("package.json", "pyproject.toml") if is_sql(check) \
        or check["tool"] == "squawk" else ("package.json",)

    def uncovered(old, projects):
        if ignored(old) or not old.lower().endswith(extensions_of(check)):
            return True
        if projects is None:
            return False
        home = nearest_project("", old, projects)
        # in a project these folders do not name, the pack may be on all the same: not known, so covered
        return not any(covers(f, old, home) for f in folders) \
            and all(nearest_project("", old, projects, m) is None for m in manifests)

    sides = [{path: None if path in moved and uncovered(moved[path], projects) else lines for path, lines in found.items()}
             for found, moved, projects in diffs]
    check["lines"] = sides[0] if len(sides) == 1 else merged_out(*sides)
    return check["lines"]


def dot_file(chosen, folder, name):
    """Whether a rule's `files` choose the file `name` of the folder and it is a dotfile or under a dot folder: no pattern
    engine reads it (lib/files.mjs's dotted()), so the answer says it was not read."""
    real = os.path.realpath(os.path.join(folder, name))
    return any(p.startswith(".") for p in os.path.relpath(real, folder).split(os.sep)) \
        and real.lower().endswith(tuple(chosen["extensions"])) \
        and ("name" not in chosen or _matcher(chosen["name"])(os.path.basename(real)))


def is_python(check):
    return check["tool"] == "ruff" or (check["kind"] == "pattern" and check["rule"]["language"] == "python")


def extensions_of(check):
    """The extensions of the files the check reads."""
    return CODED[check["name"]] if check["kind"] == "coded" else tuple(check["rule"]["files"]["extensions"]) \
        if check["kind"] == "pattern" else EXTENSIONS[check["tool"]]


def is_sql(check):
    return check["kind"] == "pattern" and check["rule"]["language"] == "sql"


def unit_result(check, name):
    return {"pack": check["pack"], "check_id": check["check_id"], "folder": name, "findings": [], "finding_count": 0}


def run_sql(units, top, left, diffs, notes, pushed):
    """(results, timed out) of a push's SQL checks, run in one sql-engine.mjs process (its parser starts once, Q275),
    each judged (and split on lines_for `diffs`) as its own run would be; a check that skipped files its parser cannot read adds
    the note `unparsed`. When the process ends before a check answers, that check is an error (a crash) or timed out,
    and the checks after it run in a new process."""
    deadline = time.monotonic() + left
    results = []
    while units:
        left = deadline - time.monotonic()
        if left < 0.05:
            return results, True
        jobs = [{"check_id": c["check_id"], "rule": c["rule"], "folder": folder, "files": mine} for c, _, folder, mine in units]
        code, out, err, timed_out, _cut = run(["node", ENGINE_SQL], top, left, json.dumps({"jobs": jobs}).encode(),
                                        MAX_STDOUT * len(jobs))
        answered = 0
        for line in out.split("\n")[:-1]:  # the last piece is cut, or empty
            try:
                answer = json.loads(line)
                job_code, job_out, job_err = answer["code"], answer["out"][:MAX_STDOUT], answer["err"][:MAX_OUTPUT]
            except (ValueError, KeyError, TypeError):
                break
            check, name, folder, mine = units[answered]
            result = unit_result(check, name)
            result["outcome"], result["findings"], result["finding_count"], older, older_count, counts = judge(
                check, job_code, job_out, job_err, top, folder, lines_for(check, diffs))
            if counts is not None:
                result["rule_counts"] = counts
            if older is not None:
                result["older"], result["older_count"] = older, older_count
            result["exit_code"] = job_code
            if job_code in (0, 1) and job_err.startswith("skipped: "):
                notes.append("unparsed")
            add_checked(result, check, [mine[i] for i in answer.get("checked", [])], top, folder, pushed)
            results.append(result)
            answered += 1
            if answered == len(units):
                break
        units = units[answered:]
        if not units:
            break
        check, name, folder, _ = units.pop(0)
        result = unit_result(check, name)
        results.append(result)
        if timed_out:
            result["outcome"] = "timed_out"
            return results, True
        if code is None or code == 127:  # no node: no check of the batch can run
            result["outcome"] = "tool_missing"
            results += [dict(unit_result(c, n), outcome="tool_missing") for c, n, _, _ in units]
            return results, False
        result["outcome"] = "error"
        result["exit_code"] = code
    return results, False


def run_all(payload):
    notes, results = [], []
    exhausted = False
    top = os.path.realpath(payload["top"]) if isinstance(payload.get("top"), str) else None
    session = os.path.realpath(payload["session_top"]) if isinstance(payload.get("session_top"), str) else None
    checks = payload.get("checks")
    if not top or top != session or not isinstance(checks, list):
        return {"results": [], "time_budget_exhausted": False, "notes": ["not_run"]}
    budget = payload.get("budget")
    deadline = time.monotonic() + (float(budget) if isinstance(budget, (int, float)) and budget > 0 else 0)
    ref, base = start_of(top)
    also = [n for n in payload["also"] if isinstance(n, str)] if isinstance(payload.get("also"), list) else []
    files = changed_files(top, base)
    if also:
        files = once_committed(top, ref, base, files, also, min(deadline, time.monotonic() + 10))
        if files is None:
            return {"results": [], "time_budget_exhausted": False, "notes": ["partly"]}
    known = {}
    home = {f: nearest_project(top, f, known) for f in files}
    if len(files) > MAX_FILES:
        files = files[:MAX_FILES]
        notes.append("capped")
    diffs = None
    if payload.get("lines") is True and files:
        # its time comes out of the checks' budget, like the base's and the file list's
        diffs = changed_lines_of(top, base, files, budget_seconds(payload), "capped" in notes)
    # the files a result may name as checked: what the push holds, so none whose text on disk is not the pushed one, and
    # none when the base is unknown (every tracked file is then checked, pushed or not)
    dirty = git_within(top, ["diff", "--name-only", "-z", "--no-relative", "HEAD"],
                       min(deadline, time.monotonic() + PROOF)) if base and files else None
    pushed = set(files) - set(dirty[1].split("\0")) - set(also) if dirty and dirty[0] == 0 else set()
    patterns, valid_checks = 0, []
    for raw in checks:
        check = valid(raw)
        if check is not None and check["kind"] == "pattern":
            patterns += 1
            if patterns > MAX_PATTERN_CHECKS:
                check = None
        if check is None:
            notes.append("not_run")
        else:
            valid_checks.append(check)

    def plan(check):
        """The check's (check, folder name, folder, files) units, one a folder with files to check."""
        units = []
        _folders, covers = coverage(check)
        for name in check["folders"]:
            folder = folder_of(top, name)
            name = posixpath.normpath(name) if folder is not None else name
            if folder is None:
                notes.append("not_run")
                continue
            prefix = "" if name.strip("/") in ("", ".") else name.strip("/") + "/"
            here = name.strip("/") or "."
            mine = [f[len(prefix):] for f in files if covers(here, f, home.get(f))]
            mine = [f for f in mine if inside(os.path.realpath(os.path.join(folder, f)), folder)]
            if mine and not under_floor(check, folder, top):
                if check["kind"] == "pattern" and any(dot_file(check["rule"]["files"], folder, f) for f in mine):
                    notes.append("unparsed")
                units.append((check, name.strip("/") or ".", folder, mine))
        return units

    sql_done = False
    unchecked = []  # the files ESLint could not lint, across the checks
    finished = []  # the results whose checked files are named after every check, so a proof takes no check's time
    # each check is planned as it comes, so a slow plan does not eat the first check's time; the sql checks all run in
    # one engine process, at the place of the first
    for check in valid_checks:
        sql = is_sql(check)
        if sql and sql_done:
            continue
        units = [u for c in valid_checks if is_sql(c) for u in plan(c)] if sql else plan(check)
        sql_done = sql_done or sql
        if sql and units:
            left = deadline - time.monotonic()
            if left < 0.05:
                exhausted = True
                break
            done, exhausted = run_sql(units, top, left, diffs, notes, pushed)
            results += done
            if exhausted:
                break
            continue
        for check, name, folder, mine in units:
            left = deadline - time.monotonic()
            if left < 0.05:
                exhausted = True
                break
            result = unit_result(check, name)
            relative = TOOLS.get(check["tool"], (None, None))[1]
            tool = find_tool(top, folder, relative) if relative else None
            if relative and tool is None:
                result["outcome"] = "tool_missing"
                results.append(result)
                continue
            pattern = check["kind"] == "pattern"
            given = json.dumps({"check_id": check["check_id"], "rule": check["rule"]}).encode() if pattern else None
            unrun, more = [], []
            if check["tool"] == "eslint" and check["kind"] == "tool":
                code, out, err, timed_out, unrun = run_eslint(check, folder, top, mine, deadline)
            else:
                code, out, err, timed_out, _cut = run(command(check, manager_of(folder, top), mine, tool), folder, left, given)
            if timed_out:
                result["outcome"] = "timed_out"
                exhausted = True
            else:
                result["outcome"], result["findings"], result["finding_count"], older, older_count, counts = judge(
                    check, code, out, err, top, folder, lines_for(check, diffs), mine, notes, deadline)
                if counts is not None:
                    result["rule_counts"] = counts
                if older is not None:
                    result["older"], result["older_count"] = older, older_count
                if check["tool"] == "ruff" and check["rules"] and result["outcome"] == "passed":
                    # a rule the project's Ruff enables for no changed file did not run, as with ESLint below
                    unrun, timed_out = ruff_unrun(check, tool, folder, mine, deadline)
                    if timed_out:
                        result["outcome"], result["findings"], result["finding_count"] = "timed_out", [], 0
                        result.pop("older", None)
                        result.pop("older_count", None)
                        exhausted = True
                if check["result"] == "eslint_json" and code in (0, 1):
                    # a file ESLint could not lint is not checked, alone: the other files' outcome stands, and the
                    # file's own result is an error, never a pass
                    bad, checked = eslint_unchecked(out, top, folder)
                    if bad and checked:
                        if result["outcome"] == "error":
                            result["outcome"] = "passed"
                        more.append(dict(unit_result(check, name), outcome="error"))
                    unchecked += [u for u in bad if u not in unchecked]
                missing = None
                if unrun and result["outcome"] == "passed":  # a rule that did not run never passes
                    result["outcome"] = "tool_missing"
                    missing = result
                elif unrun and result["outcome"] == "failed":  # nor goes unseen beside findings
                    missing = dict(unit_result(check, name), outcome="tool_missing")
                    more.insert(0, missing)
                elif unrun and result["outcome"] == "tool_missing" and code == 2:  # eslint-run.mjs: none ran
                    missing = result
                # server#4022: the rules the project's tool never enabled, for the server to name; an ergana/* wrapper is
                # the plugin's own, no project setting
                named = sorted({r for r in unrun if not r.startswith("ergana/")})[:MAX_UNRUN]
                if missing is not None and named:
                    missing["unrun_rules"] = named
                if code is not None:
                    result["exit_code"] = code
                if not unrun and pushed and result["outcome"] in ("passed", "failed"):
                    finished.append((result, check, out, err, tool, folder, mine))
            results.append(result)
            results += more
            if exhausted:
                break
        if exhausted:
            break
    ends = min(deadline, time.monotonic() + PROOF)
    for result, check, out, err, tool, folder, mine in finished:
        add_checked(result, check, judged_files(check, out, err, tool, folder, mine, ends), top, folder, pushed)
    answer = {"results": results, "time_budget_exhausted": exhausted, "notes": list(dict.fromkeys(notes))}
    if unchecked:
        answer["unchecked"] = unchecked
    if payload.get("lines") is True:
        answer["changed_lines"] = diffs is not None
    return answer


def main():
    if sys.argv[1:2] == ["pattern"]:
        try:
            envelope = json.loads(sys.stdin.read())
            if not (isinstance(envelope, dict) and pattern_ok(envelope.get("rule")) and envelope["rule"]["language"] == "python"
                    and envelope["rule"]["engine"] <= 5
                    and isinstance(envelope.get("check_id"), str) and NAME.fullmatch(envelope["check_id"])):
                sys.stderr.write("error: not a Python pattern rule\n")
                return 2
            dash = sys.argv.index("--") if "--" in sys.argv else len(sys.argv)
            code, out, err = run_pattern_py(envelope, sys.argv[dash + 1:])
        except Exception as error:  # the engine's own failure is an error, never a pass
            code, out, err = 2, "", "error: %s" % error.__class__.__name__
        sys.stdout.write(out)
        sys.stderr.write(err + ("\n" if err else ""))
        return code
    if sys.argv[1:2] == ["folders"]:
        try:
            given = json.loads(sys.stdin.read())
            folders = project_folders(sys.argv[2], given["packs"], given["also"], not given["all"]) \
                if isinstance(given, dict) else project_folders(sys.argv[2], given)
        except Exception:  # a crash never blocks a push: the server then gets no folder
            folders = []
        sys.stdout.write(json.dumps(folders))
        return 0
    try:
        answer = run_all(json.loads(sys.stdin.read()))
    except Exception:  # a crash never blocks a push: nothing ran
        answer = {"results": [], "time_budget_exhausted": False, "notes": ["not_run"]}
    sys.stdout.write(json.dumps(answer, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
