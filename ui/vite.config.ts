import { fileURLToPath } from "node:url";
import { defineConfig, type Plugin } from "vite";
import react from "@vitejs/plugin-react";
import { createArtifactMiddleware } from "./scripts/artifact-server.mjs";
import { ARTIFACT_BASE } from "./scripts/artifact-paths.mjs";
// @ts-expect-error — the console's data layer is plain ESM, shared with `node scripts/console-cli.mjs`
import { CONSOLE_BASE, createConsoleService } from "./scripts/console-server.mjs";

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

/**
 * v2: the console's data layer, mounted at the same origin as the app.
 *
 * Only the API is mounted here (`handleApi`), not the whole standalone service: Vite already owns
 * the bundle and the artifact middleware owns `/artifacts`. Mounting it same-origin is what keeps
 * `index.html`'s `connect-src 'self'` Content-Security-Policy unchanged — the console adds a data
 * layer without widening the page's reach.
 *
 * The same object answers both dev and preview, so `npm run build && npm run preview` exercises the
 * identical read path as `npm run dev`, exactly as the artifact middleware does.
 */
function consoleDataLayer(): Plugin {
  const mount = (server: { middlewares: { use: (handler: unknown) => void }; config: { logger: { info: (m: string) => void } } }) => {
    const service = createConsoleService({
      repoRoot: REPO_ROOT,
      onWarn: (message: string) => server.config.logger.info(`[console] ${message}`),
    });
    server.middlewares.use(service.handleApi);
    const paths = service.paths;
    server.config.logger.info(`  ➜  console api (read-only): ${CONSOLE_BASE}  registry=${paths.registryPath}`);
  };
  return {
    name: "aiquant-console-data-layer",
    configureServer(server) {
      mount(server as never);
    },
    configurePreviewServer(server) {
      mount(server as never);
    },
  };
}

export default defineConfig({
  plugins: [react(), artifactServer(), consoleDataLayer()],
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
