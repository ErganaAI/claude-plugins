# Vendored parser

`babel-parser.cjs` is `lib/index.js` of `@babel/parser` 7.29.19 (MIT, `LICENSE-babel-parser`), unchanged: the one module
`pattern-engine.mjs` loads, so a rule pack's pattern checks run with nothing installed on the developer's machine.

- Source: https://registry.npmjs.org/@babel/parser/-/parser-7.29.19.tgz
- Tarball integrity (npm's `dist.integrity`): `sha512-zLFoY8ICIT25yZLAN+y6TwE6B2tCqS0N68EKlsIIaF+7l2uYt10aytozcrz8rd3NIyYSJmDPw1cGmsHj0ePprg==`
- `babel-parser.cjs` sha256: `3a241d43b5ab6f6a4a1cba77e79ffc47f579184b18f8c8fe41457cbd0fd1d796` (pinned in `tests/pack-checks.test.py`)

Why this parser: it parses TSX, TypeScript and JSX in one 531 KB file with no dependency and runs on Node 6 and later.
TypeScript 5.9 (`lib/typescript.js`) is 8.7 MB, TypeScript 7 ships a native binary per platform, and Babel 8 needs
Node 22.18.

To bump it: `npm view @babel/parser@<version> dist.integrity dist.tarball`, download the tarball, check its sha512
against that integrity (`openssl dgst -sha512 -binary parser.tgz | base64`), copy `package/lib/index.js` here as
`babel-parser.cjs` and `package/LICENSE` as `LICENSE-babel-parser`, check the GitHub advisories for `@babel/parser`,
then update the version and both hashes here and the sha256 in the test. The `.cjs` extension keeps it CommonJS
whatever `package.json` sits above the plugin.

# Vendored Python parser

`node_modules/@lezer/{python,lr,common,highlight}` hold `dist/index.cjs`, `package.json` and `LICENSE` (MIT) of each
package's published tarball, unchanged: `python.mjs` loads `./vendor/node_modules/@lezer/python/dist/index.cjs` by its
path, and that file's own `require("@lezer/lr")` (and `common`, `highlight`) resolves in this `node_modules` first.

| Package | Version | Tarball integrity (npm's `dist.integrity`) | `dist/index.cjs` sha256 |
| --- | --- | --- | --- |
| `@lezer/python` | 1.1.22 | `sha512-GWrnkZE2KAHPIcuMXiWlYsqR8yMj/1Nb2zQCeA4KpdmQWoJLPnXAVHRL2sZlJVCsgEfgAuyQF/n2hVmPyn7zEw==` | `fa3d2fbf5133e50dc735faa14746084b08ba73df38d7d4c68da39617095c4ef1` |
| `@lezer/lr` | 1.4.14 | `sha512-f1RBJ41YrcpBXZZyQ29T47mF0QiMlkyPzmAfjejqBIl4pbtsF2lXMVcxI6KR4JjDvT4Jn3Jl2KlQECP74L8r3Q==` | `ae624f4cc7c1deb62b5fbe7848eac742a899b25f6dcc6e69f614811917794369` |
| `@lezer/common` | 1.5.7 | `sha512-3+3PN+M/3xSjrlQz8/wBPOl+JYGJ+G37ZszHfnhphFwj41qPUPxsz4WEic3ZyVpL23rX1qefaGqz0lA7jGUqwg==` | `73df8c26112cd05a8b84366dc04276fe770f66b3292c27d4a3e0a021cafc4490` |
| `@lezer/highlight` | 1.2.5 | `sha512-O1GMVKgtf5YspFaRzpmqkVgMtIk2HG9uMAbH6wdAIdNh3TVzCsch/+cRi+6l2//UGDKe6NB9BW3cvuR5ezMQ0w==` | `85fc7960707870c896961f786778a4ac27098d75f2dd6c4ffd8f6bc25ca0cd2e` |

The sha256 are pinned in `tests/pattern-checks.test.py`, which also checks that the three inner requires resolve here.

Why this parser: it is the smallest maintained pure-JavaScript Python parser (234 KB for the four files, no native
code, no WebAssembly, no syntax newer than the engine's own), MIT, published by the CodeMirror project (last release December 2026), and it
parses current Python (match, `type`, PEP 695 type parameters, f-strings, decorators). Set aside: `web-tree-sitter` with
`tree-sitter-python` (WebAssembly, about 5 MB unpacked for the runtime alone), ANTLR-based parsers such as
`dt-python-parser` (several MB with the ANTLR runtime), `filbert` (unmaintained since 2015, Python 3 subset), and the
standard library's `ast` used until engine 1 (its grammar is the developer's Python version: 3.9 refuses `match`).
Its known gaps, marked as errors on valid Python: a bare `yield` (let through by `python.mjs`), `*` in a subscript
(PEP 646), a starred target in a comprehension, the same quotes nested in an f-string (PEP 701), a parenthesized `with`
target, an empty class pattern (`case X():`), a float with a trailing dot (`2.`), a form feed between statements, a
PEP 614 decorator (`@a[0].b`) and t-strings (3.14): 1 of dispatch's 717 files, 33 of polar's 2783 (templates aside), 12
of 655 standard library files. `python.mjs` also refuses a file where the parser and Python split a literal differently
(an f-string's `\{`, a raw string continued by backslash-newline, an unclosed string, Python 2's `print "x"`). Such a
file is not read at all; a run with no finding and such a file is an error, never a pass.

To bump it: for each package `npm view @lezer/<name>@<version> dist.integrity dist.tarball`, download the tarball, check
its sha512 against that integrity (`openssl dgst -sha512 -binary <name>.tgz | base64`), copy `package/dist/index.cjs`,
`package/package.json` and `package/LICENSE` here, check the GitHub advisories, then update this table and the sha256
in the test; run `tests/pattern-checks.test.py`, whose Python cases pin the tree shapes `python.mjs` reads.
