// Replaces postcss's previous-map.js (the only module of postcss that reads files): never reached, see no-maps.cjs.
module.exports = class PreviousMap {
  constructor() {
    throw new Error("source maps are not read");
  }
};
