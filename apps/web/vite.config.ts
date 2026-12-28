import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

// 开发代理指向本机 API（deploy/dev-services.sh 启动的 uvicorn :8090）
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": { target: "http://127.0.0.1:8090", changeOrigin: true },
    },
  },
  build: {
    outDir: "dist",
    sourcemap: false,
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/setup-tests.ts"],
    css: false,
    globals: true,
  },
});
