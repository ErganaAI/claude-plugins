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
