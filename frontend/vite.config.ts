import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

// https://vitejs.dev/config/
export default defineConfig(({ command, mode }) => {
  // loadEnv also picks up variables already set in process.env (CI / Docker).
  const env = loadEnv(mode, process.cwd(), "");

  // A production bundle must know where the API lives — never fall back to
  // localhost silently.
  if (command === "build" && mode === "production" && !env.VITE_API_BASE_URL?.trim()) {
    throw new Error(
      "VITE_API_BASE_URL is not set. Production builds require the API origin, " +
        "e.g. VITE_API_BASE_URL=https://api.example.com npm run build",
    );
  }

  // Dev only: when VITE_API_BASE_URL is unset the app calls same-origin
  // relative URLs and the dev server proxies them to the backend.
  const devProxyTarget = env.VITE_DEV_PROXY_TARGET || "http://localhost:8000";

  return {
    plugins: [react()],
    resolve: {
      alias: {
        "@": "/src",
      },
    },
    server: {
      port: 5173,
      open: true,
      proxy: env.VITE_API_BASE_URL
        ? undefined
        : {
            "/v1": { target: devProxyTarget, changeOrigin: true, ws: true },
          },
    },
  };
});
