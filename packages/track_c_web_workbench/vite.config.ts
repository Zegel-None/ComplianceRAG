/// <reference types="vitest/config" />
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv, type Plugin } from "vite";

const BASE = "/workbench/";
const here = path.dirname(fileURLToPath(import.meta.url));
const pdfjsRoot = path.join(here, "node_modules", "pdfjs-dist");
const PDFJS_ASSET_DIRS = ["cmaps", "standard_fonts"] as const;

/** Ship pdf.js CMaps + standard fonts locally (`<base>pdfjs/*`) so CJK PDFs render fully offline. */
function pdfjsOfflineAssets(): Plugin {
  let outDir = path.join(here, "dist");
  return {
    name: "compliancerag-pdfjs-offline-assets",
    configResolved(cfg) {
      outDir = path.resolve(cfg.root, cfg.build.outDir);
    },
    configureServer(server) {
      server.middlewares.use(`${BASE}pdfjs`, (req, res, next) => {
        const rel = decodeURIComponent((req.url ?? "").split("?")[0] ?? "").replace(/^\/+/, "");
        const [dir] = rel.split("/");
        if (!dir || !(PDFJS_ASSET_DIRS as readonly string[]).includes(dir)) return next();
        const base = path.join(pdfjsRoot, dir);
        const file = path.normalize(path.join(pdfjsRoot, rel));
        if (!file.startsWith(base + path.sep) || !fs.existsSync(file)) return next();
        res.setHeader("Content-Type", "application/octet-stream");
        fs.createReadStream(file).pipe(res);
      });
    },
    closeBundle() {
      for (const dir of PDFJS_ASSET_DIRS) {
        fs.cpSync(path.join(pdfjsRoot, dir), path.join(outDir, "pdfjs", dir), { recursive: true });
      }
    },
  };
}

// Workbench is served under /workbench/ (deep links: /workbench/reader?clause_id=...).
// In dev, /api/* is proxied to the local ComplianceRAG service (mock_server.py on :18765 by default).
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  const proxyTarget = env.COMPLIANCE_RAG_DEV_PROXY_TARGET || "http://127.0.0.1:18765";
  return {
    base: BASE,
    plugins: [react(), tailwindcss(), pdfjsOfflineAssets()],
    resolve: {
      alias: {
        "@contracts": path.resolve(here, "../../contracts/ts"),
      },
    },
    server: {
      host: "127.0.0.1",
      port: 5173,
      proxy: { "/api": { target: proxyTarget, changeOrigin: true } },
    },
    build: { outDir: "dist", emptyOutDir: true, sourcemap: false },
    test: {
      environment: "jsdom",
      globals: false,
      setupFiles: ["./src/test/setup.ts"],
      include: ["src/**/*.test.{ts,tsx}"],
      css: false,
    },
  };
});
