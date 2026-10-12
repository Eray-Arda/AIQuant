import { fileURLToPath } from "node:url";
import { defineConfig, type Plugin } from "vite";
import react from "@vitejs/plugin-react";
import { createArtifactMiddleware } from "./scripts/artifact-server.mjs";
import { ARTIFACT_BASE } from "./scripts/artifact-paths.mjs";

/**
 * The repository root, derived from THIS file's location rather than from `process.cwd()`.
 *
 * This matters: `npm run dev` runs vite with its working directory set to `ui/`, so a
 * `process.cwd()`-based root would resolve `reports/…` to `ui/reports/…` and every artifact
 * would 404. Resolving relative to the config keeps the server correct no matter where it is
 * launched from, and keeps machine-specific paths out of the tree.
 */
const REPO_ROOT = fileURLToPath(new URL("..", import.meta.url)).replace(/\/$/, "");

/**
 * The artifact middleware serves the repository's committed artifacts to the browser over
 * HTTP. It is deliberately the ONLY network surface this app has: no CDN, no analytics, no
 * third-party calls. See docs/ui.md ("Artifact access") for the read-only guarantee.
 *
 * It is wired into both the dev server and `vite preview` so that `npm run build && npm run
 * preview` exercises exactly the same read path as `npm run dev`.
 */
function artifactServer(): Plugin {
  return {
    name: "aiquant-artifact-server",
    configureServer(server) {
      server.middlewares.use(
        createArtifactMiddleware({
          repoRoot: REPO_ROOT,
          onWarn: (message) => server.config.logger.warn(message),
        }),
      );
      server.config.logger.info(
        `  ➜  artifacts (read-only): ${ARTIFACT_BASE}/reports/** and ${ARTIFACT_BASE}/data/reports/**`,
      );
    },
    configurePreviewServer(server) {
      server.middlewares.use(
        createArtifactMiddleware({
          repoRoot: REPO_ROOT,
          onWarn: (message) => server.config.logger.warn(message),
        }),
      );
    },
  };
}

export default defineConfig({
  plugins: [react(), artifactServer()],
  // Relative base so the static build works from any directory (file:// or a subpath).
  base: "./",
  server: {
    // Local-only by default: this server exposes the repository's report directory.
    host: "127.0.0.1",
    port: 5173,
    strictPort: false,
    fs: { strict: true },
  },
  preview: {
    host: "127.0.0.1",
    port: 4173,
    strictPort: false,
  },
  build: {
    outDir: "dist",
    emptyOutDir: true,
    sourcemap: false,
    target: "es2022",
  },
});
