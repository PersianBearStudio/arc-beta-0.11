import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Tauri expects a fixed port and must not clear the screen on error.
export default defineConfig({
  plugins: [react()],
  clearScreen: false,
  // Relative asset URLs so the same build works under /ui/, in the Tauri webview,
  // and from any other mount point without rebuilding.
  base: "./",
  server: {
    port: 1420,
    strictPort: true,
    host: "127.0.0.1",
    watch: { ignored: ["**/src-tauri/**"] },
  },
  build: {
    target: "chrome110",
    sourcemap: false,
    outDir: "dist",
  },
});