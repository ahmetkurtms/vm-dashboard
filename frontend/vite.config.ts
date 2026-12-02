import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In development (`npm run dev`) API calls are proxied to the backend on :8000.
// For normal use, `npm run build` and the backend serves frontend/dist itself.
export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy: { "/api": "http://127.0.0.1:8000" } },
  build: { outDir: "dist", emptyOutDir: true },
});
