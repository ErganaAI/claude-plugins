# Vendored parsers

`babel-parser.cjs` is `lib/index.js` of `@babel/parser` 7.29.19 (MIT, `LICENSE-babel-parser`), unchanged: the JavaScript and
TypeScript parser of `pattern-engine.mjs`, so a rule pack's pattern checks run with nothing installed on the developer's
machine.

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

# Vendored stylesheet parsers

`stylesheet-parsers.cjs` is one bundle of three parsers, built from `scripts/stylesheet-parsers` (licences, MIT and picocolors' ISC, in
`LICENSE-stylesheet-parsers`): the CSS parser of `postcss` 8.5.35, `postcss-scss` 4.0.9 and `postcss-less` 9.0.0. It exports
`css`, `scss` and `less`, each `(text, options) -> postcss Root`, synchronous, throwing `CssSyntaxError` on text it cannot read.
A rule pack's pattern checks on `.css`, `.scss` and `.less` files run with nothing installed on the developer's machine.

- Built with esbuild 0.28.2 (`bundle`, `platform: node`, `format: cjs`, `target: node16`, no legal comments).
- Size: 172,632 bytes.
- `stylesheet-parsers.cjs` sha256: `0aa6e47d33306c5ad93f12bdc15b03f942716a28fe26ac4917fb1b1580a6c35c` (`tests/stylesheets.test.py` compares the bundle with it)
- It requires only `path` and `url`, and holds no `eval` or `new Function`. Two stubs replace `source-map-js` and postcss's
  `previous-map.js` (the only module that reads files), so a `sourceMappingURL` comment never makes the parser open a file.

Why these parsers: postcss is the standard CSS parser (Stylelint, Tailwind and autoprefixer run on it), and postcss-scss and
postcss-less extend it with SCSS and Less syntax, so the three return the same tree. `postcss-less` 9.0.0 and `postcss-scss`
4.0.9 are linear on inline `//` comments; `postcss-less` 6.0.0 was quadratic on them. The two in the bundle read 200,000 lines of
comments and of rules in under a second each (`tests/stylesheets.test.py` holds them to 5 seconds).

To rebuild the same bytes: `cd scripts/stylesheet-parsers && npm ci && npm run build`, then `npm audit` (it must report no
vulnerability) and the sha256 above. To bump a parser: change its exact version in `package.json`, `npm install`, rebuild, check
`npm audit`, copy the new `LICENSE` files into `LICENSE-stylesheet-parsers`, then update the versions, size and sha256 here and
the sha256 in the test.

## Vue template parser

`vue-compiler-dom.mjs` is `dist/compiler-dom.esm-browser.js` of `@vue/compiler-dom` 3.5.47 (MIT, `LICENSE-vue`),
unchanged: the template parser of `../vue.mjs`, the pattern engine's vue language (.vue single-file components and
.html in-DOM templates, DR-0459.D1). It is one ES module with `@vue/compiler-core` and `@vue/shared` inside and no
import; its only use of a browser is its default HTML entity decoder (`document`), which `vue.mjs` replaces.

- Source: https://registry.npmjs.org/@vue/compiler-dom/-/compiler-dom-3.5.47.tgz
- Tarball integrity (npm's `dist.integrity`): `sha512-FSRyMXkIo+qfYNAUFpPipSvXzsbH7uQ2cIcNIk4/kpcSwoy2osIIrVyuPNG1vW6Anvf6kU8Oib+iYs2hBRoikA==`
- `vue-compiler-dom.mjs` sha256: `ef1494ca873dbce195f8919164a532b8fcf383feee44bbe0c381c29e919f5017` (pinned in `tests/vue-pattern-checks.test.py`)

Why this file: 198 KB, readable, no dependency. `@vue/compiler-sfc` bundles PostCSS, Babel and more (several MB) for
what `vue.mjs` needs of it (the block split, which compiler-dom's `parseMode: "sfc"` does); the CommonJS builds
require `@vue/compiler-core`, `@vue/shared`, `entities` and `@babel/parser` as separate packages.

To bump it: as above, with `npm view @vue/compiler-dom@<version> dist.integrity dist.tarball`, copying
`package/dist/compiler-dom.esm-browser.js` here as `vue-compiler-dom.mjs` and `package/LICENSE` as `LICENSE-vue`, then
checking the advisories for `@vue/compiler-dom`, `@vue/compiler-core` and `@vue/shared`.

## PostgreSQL parser

`libpg-query.cjs` and `libpg-query.wasm` are `wasm/libpg-query.js` and `wasm/libpg-query.wasm` of `libpg-query` 18.3.0
(npm), unchanged: PostgreSQL 18's own parser (libpg_query) compiled to WebAssembly, and its Emscripten loader. They are
the parser `sql-engine.mjs` loads (the engine of the SQL language of pattern checks, engine 9: a rule's blocks `node`, `has`,
`lacks`, `also` and `unless` read PostgreSQL's parse tree; its header holds the grammar); Node runs the WebAssembly itself, so nothing is installed, compiled or fetched.
`LICENSE-libpg-query` holds every notice they carry: the package's MIT licence, libpg_query's BSD-3, the PostgreSQL
licence, xxHash's BSD-2 and upb's BSD-3.

- Source: https://registry.npmjs.org/libpg-query/-/libpg-query-18.3.0.tgz
- Tarball integrity (npm's `dist.integrity`): `sha512-JHoTTsuDC85VBQj74iUo61+k74dNU/ef/s3nTPnld7wX+jPUq8oNrAPi1g+CNtj0TK8YoRTQn9ROPGN4/RGVsQ==`
- Built from https://github.com/constructive-io/libpg_query (a fork of pganalyze/libpg_query), tag `18-constructive`,
  commit `4fcb78670865e86f01ddd8c045572c287882022a` (the package's `x-publish`).
- `libpg-query.cjs` sha256: `51a907f7a5e76317cdb7b0fe4bbe5352d93e0f9239804847bce864266ff1bf78`
- `libpg-query.wasm` sha256: `a25bef317620a7862466edf1fad148bb03b7e1514ff2eedd5032fc591ded4bc0`
  (both the package's own `x-publish.wasmSha256`, pinned in `tests/sql-checks.test.py`)

Why this parser (December 2026, on 727 real migration files: ergana's decision catalogue, cal.com): it is
PostgreSQL's grammar itself, so it reads every file the server reads (53/53, 595/595, about 0.3 ms a file) and parses
PL/pgSQL bodies too. Pure JavaScript parsers did not: `pgsql-ast-parser` 12.0.2 read 5/53 and 524/595,
`node-sql-parser` 5.4.0 (postgresql build) 3/53 and 502/595, and `pg-query-emscripten` 5.1.0 (libpg_query 16 as asm.js,
last released 2024) has a fixed 16 MB heap and puts its input on a 64 KB stack, so it crashes on files above about
60 KB. The cost is 1.7 MB of WebAssembly.

To bump it: `npm view libpg-query@<version> dist.integrity dist.tarball x-publish`, download the tarball, check its sha512
against that integrity (`openssl dgst -sha512 -binary libpg-query.tgz | base64`), copy `package/wasm/libpg-query.js` here
as `libpg-query.cjs` and `package/wasm/libpg-query.wasm` as is, check both sha256 against `x-publish.wasmSha256`,
refresh the notices from the fork's commit (`LICENSE`, `vendor/xxhash`, `vendor/upb`), check the GitHub advisories for
`libpg-query`, then update the version, fork commit and hashes here and in the test. The `.cjs` extension keeps it
CommonJS whatever `package.json` sits above the plugin.

## Python parser

`node_modules/@lezer/{python,lr,common,highlight}` hold `dist/index.cjs`, `package.json` and `LICENSE` (MIT) of each
package's published tarball, unchanged: `../python.mjs` loads `./vendor/node_modules/@lezer/python/dist/index.cjs` by its
path, and that file's own `require("@lezer/lr")` (and `common`, `highlight`) resolves in this `node_modules` first. It is
the parser of the pattern engine's python language (engine 10: a rule's blocks `call`, `import`, `identifier`,
`decorator` and `attr` read the tree; `python.mjs`'s header holds the grammar).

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
standard library's `ast`, which engine 1 still runs (its grammar is the developer's Python version: 3.9 refuses `match`).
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
