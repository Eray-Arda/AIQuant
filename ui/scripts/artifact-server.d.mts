/** Types for `artifact-server.mjs`. */

import type { IncomingMessage, ServerResponse } from "node:http";

export interface ArtifactMiddlewareOptions {
  /** Absolute path to the repository root; requests are resolved relative to it. */
  repoRoot: string;
  onWarn?: (message: string) => void;
}

export declare function createArtifactMiddleware(
  options: ArtifactMiddlewareOptions,
): (req: IncomingMessage, res: ServerResponse, next: (error?: unknown) => void) => void;
