// Type declarations for Vite import.meta.env
// Add VITE_ environment variables here as needed.

interface ImportMetaEnv {
  /** API origin, e.g. https://api.example.com. Required for production builds. */
  readonly VITE_API_BASE_URL?: string;
  readonly VITE_LEGAL_WORKFLOWS_ENABLED?: string;
  /** LexFlow Connector store pages (Settings → נט המשפט), once the extension is published. */
  readonly VITE_CONNECTOR_CHROME_URL?: string;
  readonly VITE_CONNECTOR_EDGE_URL?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
