// Replaces source-map-js: with no SourceMapConsumer, postcss's Input never builds a PreviousMap, so a stylesheet's
// sourceMappingURL comment never makes the parser open a file.
module.exports = {};
