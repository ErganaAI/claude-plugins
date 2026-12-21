// The stylesheet parsers pattern-engine.mjs loads (engine 6, stylesheets.mjs): postcss's CSS parser, postcss-scss's and
// postcss-less's, each (text, options) -> postcss Root, synchronous, throwing CssSyntaxError on text it cannot read.
import css from "postcss/lib/parse";
import scss from "postcss-scss/lib/scss-parse";
import { parse as less } from "postcss-less";

export { css, scss, less };
