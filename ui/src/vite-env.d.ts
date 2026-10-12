/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Overrides the artifact base path. Defaults to `/artifacts`. */
  readonly VITE_ARTIFACT_BASE?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
