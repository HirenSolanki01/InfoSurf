import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

function extractOrigin(rawUrl) {
  if (!rawUrl || !rawUrl.trim()) return "";
  try {
    return new URL(rawUrl.trim()).origin;
  } catch {
    return "";
  }
}

export default defineConfig(({ command, mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  const apiOrigin = extractOrigin(env.VITE_API_URL);

  const connectSources = ["'self'"];
  if (apiOrigin) {
    connectSources.push(apiOrigin);
  } else if (command === "serve") {
    connectSources.push("http://localhost:8000");
  }
  if (command === "serve") {
    connectSources.push("ws://localhost:*", "ws://127.0.0.1:*");
  }
  const cspConnectSrc = [...new Set(connectSources)].join(" ");

  return {
    plugins: [
      react(),
      {
        name: "infosurf-csp-inject",
        transformIndexHtml(html) {
          return html.replace(/%CSP_CONNECT_SRC%/g, cspConnectSrc);
        },
      },
    ],
    test: {
      environment: "jsdom",
      globals: true,
      setupFiles: "./src/test/setup.js",
      css: false,
    },
  };
});
