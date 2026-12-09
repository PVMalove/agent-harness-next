import { fileURLToPath } from "node:url";
import { defineConfig } from "vite";
import { mockupStylesheet } from "./vite.config";

/* The demo of the documentation site: the console SPA over the in-page socket stand-in
   (src/demo), built into site/docs/demo/console with a relative base so the site serves it under
   any path. The production build (vite.config.ts, dist) does not change. */
const DEMO_OUT = fileURLToPath(new URL("../../../site/docs/demo/console", import.meta.url));

export default defineConfig({
  root: fileURLToPath(new URL("./demo", import.meta.url)),
  publicDir: fileURLToPath(new URL("./public", import.meta.url)),
  base: "./",
  esbuild: { jsx: "automatic" },
  plugins: [mockupStylesheet()],
  build: {
    outDir: DEMO_OUT,
    // Only the demo folder is emptied: it holds nothing but this build.
    emptyOutDir: true,
    // Fonts and icons stay files: data: URLs would break font-src 'self'.
    assetsInlineLimit: 0,
    sourcemap: false,
  },
});
