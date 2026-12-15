// npm ci && npm run build: bundles entry.mjs into the plugin's vendor/stylesheet-parsers.cjs, source maps stubbed out.
import { build } from "esbuild";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
await build({
  entryPoints: [path.join(here, "entry.mjs")],
  outfile: path.join(here, "..", "..", "plugins", "ergana", "scripts", "pack-checks", "vendor", "stylesheet-parsers.cjs"),
  bundle: true,
  platform: "node",
  format: "cjs",
  target: "node16",
  legalComments: "none",
  plugins: [{
    name: "no-source-maps",
    setup(b) {
      b.onResolve({ filter: /^source-map-js$/ }, () => ({ path: path.join(here, "no-maps.cjs") }));
      b.onResolve({ filter: /\/previous-map(\.js)?$/ }, () => ({ path: path.join(here, "no-previous-map.cjs") }));
    },
  }],
});
