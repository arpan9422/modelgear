import { fileURLToPath } from "node:url";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: [
      { find: "@", replacement: fileURLToPath(new URL("./src", import.meta.url)) },
      // Colour the common languages only. The full set is 300 files and 10 MB.
      { find: /^shiki$/, replacement: "shiki/bundle/web" },
    ],
  },
  // The Python package ships this folder, so people who install modelgear never need Node.
  build: { outDir: "../src/modelgear/chat/page", emptyOutDir: true, chunkSizeWarningLimit: 1500 },
  server: { proxy: { "/ui": "http://127.0.0.1:8787", "/login": "http://127.0.0.1:8787" } },
});
