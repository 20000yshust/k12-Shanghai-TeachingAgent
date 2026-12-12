import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// 开发时页面在 5173，接口转发给 8000 上的后端，这样页面和接口同源，不用处理跨域。
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": { target: "http://127.0.0.1:8000" },
    },
  },
});
