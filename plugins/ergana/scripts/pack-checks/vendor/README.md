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

# Vendored PostgreSQL parser

`libpg-query.cjs` and `libpg-query.wasm` are `wasm/libpg-query.js` and `wasm/libpg-query.wasm` of `libpg-query` 18.3.0
(npm), unchanged: PostgreSQL 18's own parser (libpg_query) compiled to WebAssembly, and its Emscripten loader. They are
the parser `sql-engine.mjs` loads; Node runs the WebAssembly itself, so nothing is installed, compiled or fetched.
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
